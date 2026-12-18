"""Chunk 04 D7: the daily removal after the backup (DPDP: every record kept at least 366 days).

The backup workflow's second job runs `tools/automation/backup.py privacy` after a successful export only, in its own
environment `appointment-privacy-maintenance`: `privacy/runner.py` `run_once` over the five policies with the
maintenance login, the ledger in the installation's Google Drive, and only the counts in the log. Here the ledger is
the synthetic memory store and Google is never called; the database part runs on a real target (`--native-socket`).
"""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import psycopg

from appointment_system.backup.protocol import BackupError
from appointment_system.privacy.ledger import PrivacyError
from appointment_system.privacy.runner import POLICIES
from tools import privacy as privacy_tool
from tools.automation import backup
from . import test_privacy_ledger as journal
from . import test_sql_owed_privacy_days as days_tests
from .owed_privacy import MAINTENANCE, PrivacyFixture

RELEASE = Path(__file__).resolve().parents[1]
WORKFLOW = RELEASE / 'deploy/workflows/appointment-database-backup.yml'
LEDGER = {'folder': 'synthetic-ledger-folder', 'folder_name': 'Synthetic privacy ledger', 'head': 'synthetic-ledger-head',
          'probe': 'synthetic-ledger-probe'}


def key_members(keys):
    return {'encryption': keys.encryption, 'verification': keys.verification, 'active_encryption': keys.active_encryption,
            'signing_id': keys.signing_id, 'signing_seed': keys.signing_seed}


def source(keys, **changes):
    value = {'BOOKING_PRIVACY_LEDGER': json.dumps(LEDGER), 'BOOKING_PRIVACY_LEDGER_KEYS': json.dumps(key_members(keys)),
             'BOOKING_PRIVACY_DRIVE_WRITER': json.dumps({'client_id': 'synthetic.client', 'client_secret': 'synthetic.secret-1',
                                                         'refresh_token': 'synthetic.refresh-1'}),
             'BOOKING_MAINTENANCE_DATABASE_URL': 'host=maintenance.example.test dbname=x user=y password=synthetic.pw-1'}
    value.update(changes)
    return value


class TheJob(unittest.TestCase):
    """The workflow's second job and its separate environment."""

    def test_after_a_successful_export_only_in_its_own_environment(self):
        text = WORKFLOW.read_text()
        jobs = text.split('\n  privacy:\n')
        self.assertEqual(len(jobs), 2)
        export, job = jobs
        self.assertIn('    needs: export\n', job)
        guard = re.search(r'^    if: (.+)$', job, re.M).group(1)
        self.assertTrue(guard.endswith("&& needs.export.result == 'success'"))
        self.assertEqual(guard.replace(" && needs.export.result == 'success'", ''), re.search(r'^    if: (.+)$', export, re.M).group(1))
        self.assertIn('    environment: appointment-privacy-maintenance\n', job)
        self.assertIn('backup.py privacy\n', job)
        # The removal's keys never sit beside the export's, and the export's never reach the removal.
        for name in ('BOOKING_MAINTENANCE_DATABASE_URL', 'BOOKING_PRIVACY_LEDGER_KEYS', 'BOOKING_PRIVACY_DRIVE_WRITER'):
            self.assertNotIn(name, export)
            self.assertIn('secrets.' + name, job)
        for name in ('BOOKING_BACKUP_DATABASE_URL', 'BOOKING_BACKUP_DRIVE_WRITER', 'BOOKING_BACKUP_EXPORT_SIGNING_KEY'):
            self.assertNotIn(name, job)
        self.assertEqual(backup.PRIVATE['privacy'], {'BOOKING_MAINTENANCE_DATABASE_URL', 'BOOKING_PRIVACY_LEDGER',
                                                     'BOOKING_PRIVACY_LEDGER_KEYS', 'BOOKING_PRIVACY_DRIVE_WRITER'})
        for mode in ('export', 'validate', 'retain'):
            self.assertFalse(backup.PRIVATE[mode] & backup.PRIVATE['privacy'] - {'BOOKING_BACKUP_DRIVE_WRITER'}, mode)

    def test_the_duty_refuses_another_duty_s_keys(self):
        keys = journal.synthetic_keys()
        with self.assertRaisesRegex(BackupError, 'wrong_duty_authority'):
            backup.settings(source(keys, BOOKING_BACKUP_DATABASE_URL='host=x'), 'privacy')

    def test_main_runs_the_pass_and_prints_counts_only(self):
        answer = {'removed': {policy: {'erased': 0, 'cancelled': 0, 'skipped': 0} for policy in POLICIES}}
        facts = {'installation_id': '891d05ec-8ab2-4a87-b537-1c30f2b694b6', 'project_id': 'example-practice',
                 'environment': 'test', 'owners': {'client_email': 'practice@example.test'}}
        with patch.object(backup, 'settings', return_value=(None, None)), \
                patch.object(backup, 'verify', return_value={'content_digest': 'a' * 64}), \
                patch.object(backup, 'public_settings', return_value={'owner_email': 'practice@example.test'}), \
                patch.object(backup, 'bounded_file', return_value=b'{}'), \
                patch.object(backup, 'checked_source', return_value=('1', '1', 'a' * 40)) as checked, \
                patch.object(backup, 'installation', return_value=facts), \
                patch.object(backup, 'privacy_pass', return_value=answer) as passed, \
                patch('builtins.print') as printed:
            self.assertEqual(backup.main(['privacy'], {'BOOKING_PROFILE': 'x', 'GITHUB_EVENT_PATH': 'y'}), answer)
        self.assertEqual(checked.call_args.args[3], 'privacy')
        self.assertEqual(passed.call_args.args[1].owner_email, 'practice@example.test')
        self.assertEqual(json.loads(printed.call_args.args[0]), answer)

    def test_the_export_trigger_rules_apply(self):
        environment = {'GITHUB_EVENT_NAME': 'push'}
        with patch.object(backup, 'runner'), self.assertRaisesRegex(BackupError, 'export_trigger_rejected'):
            backup.checked_source(environment, {}, {'repository': 'Owner/Repo', 'cron': '37 1 * * *'}, 'privacy', None)
        with patch.object(backup, 'runner'), self.assertRaisesRegex(BackupError, 'export_trigger_rejected'):
            backup.checked_source({'GITHUB_EVENT_NAME': 'schedule'}, {'schedule': '2 3 * * *'},
                                  {'repository': 'Owner/Repo', 'cron': '37 1 * * *'}, 'privacy', None)


class ThePass(unittest.TestCase):
    """`privacy_pass` itself, with the ledger and the database replaced."""

    def setUp(self):
        self.keys = journal.synthetic_keys()
        self.closed = []

    def storage(self, identity, grant, ledger):
        self.assertEqual((ledger, grant['refresh_token']), (LEDGER, 'synthetic.refresh-1'))
        return journal.MemoryStore(self.keys), lambda: self.closed.append(True)

    def test_settings_are_checked_before_anything_opens(self):
        bad = [{'BOOKING_PRIVACY_LEDGER': '[]'}, {'BOOKING_PRIVACY_LEDGER': json.dumps(LEDGER | {'extra': 1})},
               {'BOOKING_PRIVACY_LEDGER_KEYS': json.dumps({'encryption': {}})},
               {'BOOKING_PRIVACY_LEDGER_KEYS': json.dumps(key_members(self.keys) | {'signing_id': 'other'})},
               {'BOOKING_PRIVACY_DRIVE_WRITER': '[]'}, {'BOOKING_PRIVACY_DRIVE_WRITER': 'not json'}]
        for change in bad:
            with self.subTest(change=change), self.assertRaisesRegex(BackupError, '^privacy_settings_invalid$'):
                backup.privacy_pass(source(self.keys, **change), None, storage=self.fail_storage)
        missing = source(self.keys)
        del missing['BOOKING_PRIVACY_LEDGER']
        with self.assertRaisesRegex(BackupError, '^privacy_settings_invalid$'):
            backup.privacy_pass(missing, None, storage=self.fail_storage)

    def fail_storage(self, *args):
        raise AssertionError('opened before the settings were checked')

    def test_a_privacy_failure_answers_its_code_and_closes_the_ledger(self):
        @contextmanager
        def connect(dsn):
            self.assertIn('maintenance.example.test', dsn)
            yield object()
        with patch('appointment_system.privacy_retention.PrivacyDatabase', lambda connection: connection):
            with patch('appointment_system.privacy.runner.run_once', side_effect=PrivacyError('privacy_storage_unavailable')):
                with self.assertRaisesRegex(BackupError, '^privacy_storage_unavailable$'):
                    backup.privacy_pass(source(self.keys), None, connect=connect, storage=self.storage)
            with patch('appointment_system.privacy.runner.run_once', side_effect=PrivacyError('a private detail')):
                with self.assertRaisesRegex(BackupError, '^privacy_pass_failed$'):
                    backup.privacy_pass(source(self.keys), None, connect=connect, storage=self.storage)
        self.assertEqual(self.closed, [True, True])

    def test_the_maintenance_connection_refuses_another_address(self):
        with self.assertRaisesRegex(BackupError, '^privacy_database_unavailable$'):
            with backup.maintenance('host=foreign.example.test dbname=x user=y password=synthetic.pw-1'):
                pass

    def test_the_drive_ledger_opens_the_installation_s_folder_and_closes_on_failure(self):
        calls = []

        class Drive:
            def __init__(self, identity, grant, folder, folder_name):
                calls.append(('drive', folder, folder_name))

            def close(self):
                calls.append('closed')

        class Store:
            def __init__(self, drive, folder, head, probe, *, folder_name):
                calls.append(('store', folder, head, probe, folder_name))

        with patch('appointment_system.backup.drive.Drive', Drive), patch('appointment_system.privacy.store.DriveStore', Store):
            store, close = backup.drive_ledger(None, {}, LEDGER)
            close()
        self.assertEqual(calls, [('drive', LEDGER['folder'], LEDGER['folder_name']),
                                 ('store', LEDGER['folder'], LEDGER['head'], LEDGER['probe'], LEDGER['folder_name']), 'closed'])
        calls.clear()

        class Refused(Store):
            def __init__(self, *args, **kwargs):
                raise PrivacyError('privacy_folder_invalid')

        with patch('appointment_system.backup.drive.Drive', Drive), patch('appointment_system.privacy.store.DriveStore', Refused):
            with self.assertRaisesRegex(PrivacyError, 'privacy_folder_invalid'):
                backup.drive_ledger(None, {}, LEDGER)
        self.assertEqual(calls[-1], 'closed')


class OnTheDatabase(PrivacyFixture):
    """The pass on a real database: a row past its time removed; a row inside its time and a held row kept."""
    inbox = days_tests.Days.inbox
    email_code = days_tests.Days.email_code
    count = days_tests.Days.count

    def setUp(self):
        super().setUp()
        tables = ('provider_inbox', 'booking_verification_grants', 'booking_verification_challenges')
        self.addCleanup(self.arrange, ';'.join('DELETE FROM appointment_system.' + table for table in tables))

    def connect(self):
        @contextmanager
        def connection(dsn):
            with psycopg.connect(host=self.db.native_socket(), dbname='postgres', user=MAINTENANCE, autocommit=True) as opened:
                yield opened
        return connection

    def test_the_pass_after_the_installer_s_approvals(self):
        # Every policy approved the way the installer and the move tool do it (tools/privacy.py approve-all).
        from uuid import uuid4
        connection = psycopg.connect(host=self.db.native_socket(), dbname='postgres', user='postgres', autocommit=True)
        self.addCleanup(connection.close)
        approved = privacy_tool.approve_all(connection)['approvals']
        self.assertEqual([item['policy_id'] for item in approved], list(privacy_tool.POLICIES))
        self.assertEqual({item['approved_by'] for item in approved}, {privacy_tool.STANDING_REFERENCE})
        self.assertEqual(privacy_tool.approve_all(connection, 'Another reference')['approvals'], approved)
        self.inbox('resend', 'synthetic-account', days_tests.OLD)
        self.inbox('resend', 'synthetic-account', 'NULL')
        self.email_code(str(uuid4()), "clock_timestamp()+interval '5 minutes'")
        keys = journal.synthetic_keys()
        store = journal.MemoryStore(keys)
        answer = backup.privacy_pass(source(keys), None, connect=self.connect(), storage=lambda *a: (store, lambda: None))
        self.assertEqual(set(answer), {'removed'})
        self.assertEqual(set(answer['removed']), set(POLICIES))
        self.assertGreater(answer['removed']['message-traces-v1']['erased'], 0)
        self.assertTrue(all(counts['skipped'] == 0 for counts in answer['removed'].values()))
        self.assertTrue(all(set(counts) == {'erased', 'cancelled', 'skipped'} for counts in answer['removed'].values()))
        self.assertEqual(self.count('provider_inbox', "provider='resend' AND processed_at IS NOT NULL"), 0)
        self.assertEqual(self.count('provider_inbox', "provider='resend' AND processed_at IS NULL"), 1)
        self.assertEqual(self.count('booking_verification_challenges', 'expires_at>clock_timestamp()'), 1)
        # A second pass the same day finds nothing more to remove.
        again = backup.privacy_pass(source(keys), None, connect=self.connect(), storage=lambda *a: (store, lambda: None))
        self.assertTrue(all(counts['erased'] == 0 for counts in again['removed'].values()))


if __name__ == '__main__':
    unittest.main()
