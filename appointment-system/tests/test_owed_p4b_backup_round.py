"""Owed by P4 L5 (register `2026-11-24-v2-p4-end/tests-owed.md` §L5; plan session 3.4 §4.18; chunk 03, lane T2): the backup
round at the Python level, through the real `tools/automation/backup.py` duties. No database, no Drive, no GitHub.

`test_backup_pipeline` covers the pipeline's orchestration with synthetic ciphertext and a scripted restore; what it
lacks, and this module adds, is one whole round: the export duty (`backup.main(['export'])`) capturing a scripted source
database through `database.export_connection` (`snapshot.capture` against the real `relations.json` and migration
ledger) and encrypting the dump with the real `age` binary to a freshly made recipient; a pretend Drive (test_backup_pipeline's
`Storage`) holding the copies; the validation duty decrypting with the real `age` identity and running the stored-backup
check (`check_restored`) against a scripted restored database, with every invariant at zero and each one, the three new
ones included, refusing the copy; the retention duty with the website's setting (`recent`, 30 copies) after 32 dated
proven copies: the two oldest removed, 30 kept. The GitHub values the workflows set are given as the harness's own;
the eligibility check passes a public repository and refuses a private one (whether the event's or the API's answer
says so) before any database, Drive or age work. Skipped when `age` (v1.3.2) is not available
(`BOOKING_AGE_BINARY`, else the user's `~/.local/bin/age`).
"""
import base64
from contextlib import ExitStack, contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from psycopg import sql

from appointment_system.backup import database
from appointment_system.backup.age_stream import restore_stream
from appointment_system.backup.protocol import INVARIANT_NAMES, BackupError, canonical, unique_json
from tools.automation import backup
from tools.automation.eligibility import WORKFLOW
from . import test_backup_pipeline as pipeline_tests
from .backup_fixtures import SCOPE, counting_answer, proven
from . import test_backup_protocol as crypto_tests

RELEASE = Path(__file__).resolve().parents[1]
AGE = os.environ.get('BOOKING_AGE_BINARY') or str(Path.home() / '.local/bin/age')
REPOSITORY = 'ExampleOwner/ExamplePractice'
RUN, ATTEMPT, COMMIT = '500', '1', 'a' * 40
CRON = '37 1 * * *'
DUMP = b'PGDMP synthetic custom-format archive ' + bytes(range(256)) * 64
GENERATION, NEXT_GENERATION = 'f9f99e48-9c93-4c5e-8786-ab58aa81637d', '2b7f0c1e-5d4a-4e8b-9c3f-7a6d5e4c3b2a'
COUNTS = {'appointment_system.installation': 1, 'appointment_system.control_product_state': 1,
          'appointment_system.bookings': 3, 'appointment_system.phone_code_grants': 2, 'appointment_system.message_jobs': 5,
          'appointment_system.receipt_counters': 1}
NEW = ('booking_number_missing', 'receipt_number_out_of_sequence', 'phone_grant_unbound')


def age_available():
    try:
        return subprocess.run([AGE, '--version'], capture_output=True, timeout=5).stdout.strip() == b'v1.3.2'
    except (OSError, subprocess.SubprocessError):
        return False


def new_identity():
    """A fresh age key pair: (recipient, identity text)."""
    made = subprocess.run([str(Path(AGE).with_name('age-keygen'))], capture_output=True, timeout=10, check=True).stdout.decode()
    recipient = next(line.split(': ', 1)[1] for line in made.splitlines() if line.startswith('# public key: '))
    return recipient, made


class Source:
    """The read-only source database `snapshot.capture` reads, answering by statement."""

    def __init__(self, tables, ledger):
        self.tables, self.ledger, self.statements, self.pipelines = tables, ledger, [], 0

    @contextmanager
    def pipeline(self):
        """2.0.0-rc.2 (fix B): capture sends its counts in one pipeline; answering by statement needs nothing more."""
        self.pipelines += 1
        yield

    def execute(self, statement, parameters=None):
        text = statement.as_string(None) if isinstance(statement, sql.Composable) else statement
        self.statements.append(text)
        rows = []
        if text.startswith('SELECT count(*) FROM'):  # first: a table's own name may match the checks below
            name = text.split('FROM ', 1)[1].replace('"', '')
            rows = [(COUNTS.get(name, 0),)]
        elif 'validate_caller' in text:
            rows = [(parameters == (SCOPE.installation_id, SCOPE.environment, 'backup', 1),)]
        elif 'server_version_num' in text:
            rows = [('160009',)]
        elif 'FROM appointment_system.installation' in text:
            rows = [(SCOPE.installation_id, SCOPE.project, SCOPE.environment)]
        elif 'worker_release' in text:
            rows = [(SCOPE.release_digest,)]
        elif 'schema_migrations' in text:
            rows = sorted(self.ledger.items())
        elif 'pg_class' in text:
            rows = sorted(tuple(name.split('.')) for name in self.tables)
        elif 'control_product_state' in text:
            rows = [(GENERATION, 4)]
        elif 'pg_export_snapshot' in text:
            rows = [('00000003-0000001B-1',)]
        return Rows(rows)


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return list(self.rows)


class Dump:
    """pg_dump's process: its output, then a clean exit."""

    def __init__(self):
        self.stdout = io.BytesIO(DUMP)

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0


class Restored:
    """The throwaway restored database: the archive is really decrypted into it; its answers are scripted."""

    def __init__(self, round_):
        self.round = round_

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def load(self, archive):
        received = io.BytesIO()
        restore_stream(archive, received)
        self.round.loaded.append(received.getvalue())

    def query(self, statement):
        answers = self.round.answers
        if 'jsonb_object_agg(version,sha256)' in statement:
            return json.dumps(answers['ledger'])
        if 'jsonb_agg(n.nspname' in statement:
            return json.dumps(answers['names'])
        if 'jsonb_object_agg(t,n)' in statement:  # 2.0.0-rc.2 (fix C): every table's count in one call
            return counting_answer(statement, lambda name: COUNTS.get(name, 0))
        if "'unvalidated_constraints'" in statement:
            self.round.invariant_reads += 1
            return json.dumps(answers['invariants'])
        if 'control_restore_barrier' in statement:
            return json.dumps({'snapshot': {'enabled': False, 'restore_generation': NEXT_GENERATION, 'generation_sequence': '5'}})
        if 'control_snapshot' in statement:
            return json.dumps({'installation_id': SCOPE.installation_id, 'project': SCOPE.project,
                               'environment': SCOPE.environment, 'restore_generation': GENERATION, 'generation_sequence': '4'})
        if 'enabled OR requested_enabled' in statement:
            return 'f'
        return ''


class Drive(pipeline_tests.Storage):
    """The pretend Google Drive: test_backup_pipeline's storage, shared by the three duties, closed after each."""

    def __init__(self):
        super().__init__()
        self.closed = 0

    def close(self):
        self.closed += 1


@unittest.skipUnless(age_available(), 'The pinned age tool (v1.3.2) is required.')
class BackupRound(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.recipient, self.identity = new_identity()
        self.export_private, self.export_public = crypto_tests.signing()
        self.validator_private, self.validator_public = crypto_tests.signing()
        self.repo = {'full_name': REPOSITORY, 'default_branch': 'main', 'visibility': 'public', 'private': False,
                     'archived': False, 'disabled': False, 'fork': False}
        self.api_repo = dict(self.repo)
        self.config = {'version': 1, 'installation_id': SCOPE.installation_id, 'environment': 'test', 'folder': 'synthetic-folder',
                       'folder_name': 'Synthetic backups', 'cron': CRON, 'owner_email': SCOPE.owner_email, 'repository': REPOSITORY,
                       'retention': {'mode': 'recent', 'recent_copies': 30, 'daily_days': 0, 'monthly_months': 0}}
        self.facts = {'installation_id': SCOPE.installation_id, 'project_id': SCOPE.project, 'environment': 'test',
                      'owners': {'client_email': SCOPE.owner_email}}
        self.ledger = database.migration_hashes(RELEASE / 'engine/appointment_system/migrations')
        self.tables = unique_json((RELEASE / 'database/relations.json').read_bytes())
        self.drive = Drive()
        self.loaded, self.invariant_reads, self.sources, self.reads = [], 0, [], []
        self.answers = {'ledger': self.ledger, 'names': self.tables, 'invariants': dict.fromkeys(INVARIANT_NAMES, 0)}

    # The harness: what GitHub, the host and the duties' own secrets would supply.
    def github(self, path, repository, token, client):
        self.reads.append(path)
        self.assertEqual((repository, token), (REPOSITORY, 'synthetic.workflow-value'))
        if path == '':
            return self.api_repo
        self.assertEqual(path, 'actions/runs/' + RUN)
        return {'path': WORKFLOW, 'head_branch': 'main', 'status': 'completed', 'conclusion': 'success', 'event': 'schedule',
                'repository': {'full_name': REPOSITORY}, 'head_repository': {'full_name': REPOSITORY}, 'id': int(RUN),
                'run_attempt': int(ATTEMPT), 'head_sha': COMMIT}

    def environment(self, mode, event):
        (self.root / 'event.json').write_text(json.dumps(event))
        values = {'BOOKING_PROFILE': 'synthetic-profile', 'BOOKING_REPOSITORY': REPOSITORY,
                  'BOOKING_BACKUP_EXPORT_VERIFY_KEYS': canonical({'export': self.export_public}).decode(),
                  'BOOKING_BACKUP_VALIDATION_VERIFY_KEYS': canonical({'validator': self.validator_public}).decode(),
                  'GITHUB_REPOSITORY': REPOSITORY, 'GITHUB_REF': 'refs/heads/main', 'RUNNER_ENVIRONMENT': 'github-hosted',
                  'RUNNER_OS': 'Linux', 'GITHUB_EVENT_PATH': str(self.root / 'event.json'), 'GITHUB_TOKEN': 'synthetic.workflow-value'}
        if mode == 'export':
            values |= {'GITHUB_EVENT_NAME': 'schedule', 'GITHUB_RUN_ID': RUN, 'GITHUB_RUN_ATTEMPT': ATTEMPT, 'GITHUB_SHA': COMMIT,
                       'BOOKING_BACKUP_DATABASE_URL': 'postgresql://backup@source.invalid/synthetic',
                       'BOOKING_BACKUP_DRIVE_WRITER': '{}', 'BOOKING_BACKUP_AGE_RECIPIENT': self.recipient,
                       'BOOKING_BACKUP_EXPORT_SIGNING_KEY': self.export_private, 'BOOKING_BACKUP_EXPORT_KEY_ID': 'export'}
        elif mode == 'validate':
            values |= {'GITHUB_EVENT_NAME': 'workflow_run', 'GITHUB_SHA': 'd' * 40, 'GITHUB_OUTPUT': str(self.root / 'output'),
                       'BOOKING_BACKUP_DRIVE_READER': '{}', 'BOOKING_BACKUP_AGE_IDENTITY': self.identity,
                       'BOOKING_BACKUP_VALIDATION_SIGNING_KEY': self.validator_private,
                       'BOOKING_BACKUP_VALIDATION_KEY_ID': 'validator'}
        else:
            values |= {'GITHUB_EVENT_NAME': 'workflow_run', 'BOOKING_BACKUP_DRIVE_WRITER': '{}',
                       'BOOKING_RESTORE_PROOF': self.proof_value}
        return values

    def duty(self, mode, *, event_repo=None):
        event = {'repository': event_repo or self.repo}
        if mode == 'export':
            event['schedule'] = CRON
        else:
            event['workflow_run'] = {'id': int(RUN)}
        source = self.environment(mode, event)
        argv = [mode, '--age-binary', AGE]
        if mode != 'export':
            argv += ['--source-run', RUN, '--source-attempt', ATTEMPT, '--source-commit', COMMIT]

        def export_age(dsn, identity, ledger, tables, destination, recipient, binary):
            self.assertEqual(dsn, source['BOOKING_BACKUP_DATABASE_URL'])
            connection = Source(self.tables, self.ledger)
            self.sources.append(connection)
            return database.export_connection(connection, identity, ledger, tables, destination, recipient, binary,
                                              dump_factory=lambda snapshot: Dump())

        def drive(identity, grant, folder, folder_name, *, reader=False):
            self.assertEqual((identity, grant, folder), (SCOPE, {}, 'synthetic-folder'))
            self.drive.reader = reader
            return self.drive
        with ExitStack() as stack:
            stack.enter_context(patch.object(backup.os, 'umask'))
            stack.enter_context(patch.object(backup, 'verify', return_value={'content_digest': SCOPE.release_digest}))
            stack.enter_context(patch.object(backup, 'public_settings', return_value=self.config))
            stack.enter_context(patch.object(backup, 'installation', return_value=self.facts))
            stack.enter_context(patch.object(backup, 'github_read', side_effect=self.github))
            stack.enter_context(patch('appointment_system.backup.drive.Drive', side_effect=drive))
            stack.enter_context(patch.object(database, 'export_age', side_effect=export_age))
            stack.enter_context(patch.object(database, 'IsolatedPostgres', side_effect=lambda major: Restored(self)))
            with redirect_stdout(io.StringIO()) as printed:
                result = backup.main(argv, source=source)
        self.printed = printed.getvalue()
        self.assertEqual(json.loads(self.printed), result)
        for secret in (self.identity.splitlines()[-1], self.export_private, self.validator_private):
            self.assertNotIn(secret, self.printed)
        return result

    def older_copies(self, count):
        today = datetime.now(timezone.utc).date()
        runs = []
        for index in range(count):
            run = str(100 + index)
            day = (today - timedelta(days=count - index)).strftime('%Y%m%d')
            for value, body in proven(run, day, self.export_private, self.validator_private):
                self.drive.objects[value['id']] = (value, body)
            runs.append(run)
        return runs  # oldest first

    def export_and_validate(self):
        exported = self.duty('export')
        self.assertEqual(exported, {'stored': True, 'verified': False, 'retention_completed': False})
        validated = self.duty('validate')
        self.assertEqual(validated, {'stored': True, 'verified': True, 'retention_completed': False})
        line = (self.root / 'output').read_text()
        self.assertTrue(line.startswith('restore_proof=') and line.endswith('\n'))
        self.proof_value = line[len('restore_proof='):-1]
        return unique_json(base64.b64decode(self.proof_value))

    def test_the_whole_round(self):
        older = self.older_copies(31)
        signed = self.export_and_validate()
        # The export: every listed table counted, the copy encrypted to the recipient and readable only with its identity.
        source, = self.sources
        self.assertEqual(sum(s.startswith('SELECT count(*)') for s in source.statements), len(self.tables))
        self.assertEqual(source.pipelines, 1)
        archive = self.drive.find('encrypted-backup', RUN, ATTEMPT)
        description = self.drive.find('backup-manifest', RUN, ATTEMPT)
        ciphertext = self.drive.objects[archive['id']][1]
        self.assertTrue(ciphertext.startswith(b'age-encryption.org/v1\n-> X25519 '))
        self.assertNotIn(DUMP[:40], ciphertext)
        manifest = unique_json(self.drive.objects[description['id']][1])['payload']
        self.assertEqual(manifest['table_counts'], {name: COUNTS.get(name, 0) for name in self.tables})
        self.assertEqual((manifest['migrations'], manifest['postgres_major'], manifest['restore_generation']),
                         (self.ledger, 16, GENERATION))
        # The stored-backup check: the real decryption gave the exact dump, and every invariant was read once at zero.
        self.assertEqual(self.loaded, [DUMP])
        self.assertEqual(self.invariant_reads, 1)
        payload = signed['payload']
        self.assertEqual((payload['source_run'], payload['archive_drive_id'], payload['manifest_drive_id']),
                         (RUN, archive['id'], description['id']))
        self.assertEqual(payload['migration_count'], len(self.ledger))
        # Retention: 32 proven copies, the website's 30 kept, the two oldest removed with their three files each.
        result = self.duty('retain')
        self.assertEqual(result, {'stored': True, 'verified': True, 'retention_completed': True, 'removed': 2})
        removed = {'synthetic-' + purpose + '-' + run for run in older[:2]
                   for purpose in ('encrypted-backup', 'backup-manifest', 'backup-restore-proof')}
        self.assertEqual(set(self.drive.removed), removed)
        kept = {value['properties']['sourceRun'] for value, _ in self.drive.objects.values()}
        self.assertEqual(kept, set(older[2:]) | {RUN})
        self.assertEqual(len(kept), 30)
        self.assertEqual(len(self.drive.objects), 90)
        self.assertEqual(self.drive.closed, 3)
        self.assertEqual(self.reads, ['', '', 'actions/runs/' + RUN, '', 'actions/runs/' + RUN])
        # N2: no saved file (the Drive copies, the workflow output) holds a private value.
        saved = b''.join(body for _, body in self.drive.objects.values()) + (self.root / 'output').read_bytes() + canonical(signed)
        for secret in (self.identity.splitlines()[-1], self.export_private, self.validator_private, 'backup@source.invalid'):
            self.assertNotIn(secret.encode(), saved)
        # A second retention run finds 30 and removes nothing more.
        self.assertEqual(self.duty('retain')['removed'], 0)

    def test_thirty_copies_or_fewer_are_all_kept(self):
        self.older_copies(29)
        self.export_and_validate()
        self.assertEqual(self.duty('retain'), {'stored': True, 'verified': True, 'retention_completed': True, 'removed': 0})
        self.assertEqual(self.drive.removed, [])
        self.assertEqual(len(self.drive.objects), 90)

    def test_each_invariant_counting_a_fault_refuses_the_copy(self):
        self.duty('export')
        for name in INVARIANT_NAMES:
            with self.subTest(name=name):
                self.answers['invariants'] = dict.fromkeys(INVARIANT_NAMES, 0) | {name: 1}
                (self.root / 'output').unlink(missing_ok=True)
                with self.assertRaisesRegex(BackupError, 'backup_restored_invariants_failed'):
                    self.duty('validate')
                self.assertFalse((self.root / 'output').exists())
        for name in NEW:
            with self.subTest(missing=name):
                self.answers['invariants'] = {key: 0 for key in INVARIANT_NAMES if key != name}
                with self.assertRaisesRegex(BackupError, 'backup_restored_invariants_failed'):
                    self.duty('validate')
        self.assertEqual(self.drive.uploads, ['encrypted-backup', 'backup-manifest'])
        self.assertEqual(self.drive.removed, [])

    def test_another_identity_cannot_open_the_copy(self):
        self.duty('export')
        _, self.identity = new_identity()
        with self.assertRaisesRegex(BackupError, 'backup_authentication_failed'):
            self.duty('validate')
        self.assertEqual(self.loaded, [])
        self.assertEqual(self.invariant_reads, 0)

    def test_a_private_repository_is_refused_before_any_work(self):
        private = dict(self.repo, visibility='private', private=True)
        for where in ('event', 'api'):
            for mode in ('export', 'validate', 'retain'):
                with self.subTest(where=where, mode=mode):
                    self.proof_value = base64.b64encode(b'{}').decode()
                    self.api_repo = private if where == 'api' else dict(self.repo)
                    with self.assertRaisesRegex(BackupError, 'automation_free_repository_required'):
                        self.duty(mode, event_repo=private if where == 'event' else None)
        self.assertEqual((self.sources, self.drive.objects, self.drive.closed), ([], {}, 0))
        # The same harness with the public repository goes through.
        self.api_repo = dict(self.repo)
        self.assertTrue(self.duty('export')['stored'])
