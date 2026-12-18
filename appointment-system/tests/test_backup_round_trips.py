"""2.0.0-rc.2 (the first live move, 18 Dec 2026): the backup's budgets no longer grow with one round trip per table, and
the dump has the time it needs.

Fix B: the export counted each table with one round trip inside a 30-second budget, and refused (backup_snapshot_limit)
from about a 0.22-second round trip with 2.0's 122 tables, the distance from GitHub's runners to the Singapore databases;
the counts now go in one pipeline, each still its own statement inside the one snapshot. Fix C: the restore check counted
each table with one container call inside another 30-second budget (about 0.4 s each under load); it now counts every
table in one call and still compares each count exactly. Fix D: the pinned dump image is fetched before the snapshot,
with its own limit; the dump's timer is 600 seconds, the snapshot's idle limit 660, the export job's 15 minutes. Both
round trips are simulated on a clock that each round trip or call advances."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from appointment_system.backup import database, snapshot
from appointment_system.backup.protocol import BackupError
from .backup_fixtures import counted_tables

RELEASE = Path(__file__).resolve().parents[1]
TABLES = ['appointment_system.control_product_state', 'appointment_system.installation'] + [
    'appointment_system.table_%03d' % n for n in range(120)]
ONE_TABLE = re.compile(r"SET statement_timeout='3s'; SELECT count\(\*\) FROM \"([a-z_]+)\"\.\"([a-z0-9_]+)\"")
IDENTITY = SimpleNamespace(installation_id='11111111-1111-4111-8111-111111111111', project='synthetic',
                           environment='test', release_digest='a' * 64)


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


class Source:
    """A source connection a quarter second away: every round trip advances the clock; a pipeline is one round trip."""
    RTT = 0.25

    def __init__(self, clock):
        self.clock, self.piped, self.statements, self.sent = clock, None, [], []

    @contextmanager
    def pipeline(self):
        self.piped = []
        yield
        self.sent.append(self.piped)
        self.piped = None
        self.clock.now += self.RTT

    def execute(self, statement, parameters=None):
        text = statement if isinstance(statement, str) else statement.as_string(None)
        self.statements.append(text)
        if self.piped is None:
            self.clock.now += self.RTT
        else:
            self.piped.append(text)
        if text.startswith('SELECT count(*) FROM'):
            row = (7,)
        elif 'validate_caller' in text:
            row = (True,)
        elif 'server_version_num' in text:
            row = ('160015',)
        elif 'FROM appointment_system.installation WHERE singleton' in text:
            row = (IDENTITY.installation_id, IDENTITY.project, IDENTITY.environment)
        elif 'worker_release' in text:
            row = (IDENTITY.release_digest,)
        elif 'schema_migrations' in text:
            return SimpleNamespace(fetchall=lambda: [('001_initial_schema.sql', 'b' * 64)])
        elif 'FROM pg_class' in text:
            return SimpleNamespace(fetchall=lambda: sorted(tuple(t.split('.')) for t in TABLES))
        elif 'control_product_state' in text:
            row = ('22222222-2222-4222-8222-222222222222', 3)
        elif 'pg_export_snapshot' in text:
            row = ('00000003-00000002-1',)
        else:
            row = (None,)
        return SimpleNamespace(fetchone=lambda: row)


class ExportCounts(unittest.TestCase):
    def capture(self, clock, source):
        with patch.object(snapshot, 'time', clock):
            return snapshot.capture(source, IDENTITY, {'001_initial_schema.sql': 'b' * 64}, TABLES)

    def test_122_tables_at_a_quarter_second_round_trip_fit_the_budget_and_every_count_is_the_snapshot_s(self):
        clock = Clock()
        source = Source(clock)
        facts = self.capture(clock, source)
        self.assertEqual(facts['table_counts'], dict.fromkeys(TABLES, 7))
        self.assertLess(clock.now, 30)
        # One pipeline: each table's own count statement, every table once, nothing else in it.
        self.assertEqual(source.sent, [['SELECT count(*) FROM "%s"."%s"' % tuple(t.split('.')) for t in sorted(TABLES)]])
        # The snapshot's own limits are set before anything is read; its idle limit outlives the dump's timer.
        self.assertEqual(source.statements[:4], ['SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY',
                                                 "SET LOCAL statement_timeout='3s'", "SET LOCAL lock_timeout='2s'",
                                                 "SET LOCAL idle_in_transaction_session_timeout='660s'"])
        self.assertGreater(660, database.DUMP_TIMEOUT)

    def test_counts_past_the_budget_still_stop_the_capture(self):
        clock = Clock()
        source = Source(clock)
        source.RTT = 2.8  # ten round trips before the pipeline, then the pipeline's: past 30 seconds
        with self.assertRaisesRegex(BackupError, '^backup_snapshot_limit$'):
            self.capture(clock, source)
        # The limit is judged once the counts are back; the snapshot is never exported.
        self.assertFalse(any('pg_export_snapshot' in s for s in source.statements))


class RestoredCounts(unittest.TestCase):
    def counted(self, counts):
        clock, calls = Clock(), []

        def query(statement):
            calls.append(statement)
            clock.now += 0.4  # one container call under load (the move proof's own measurement)
            if 'schema_migrations' in statement:
                return '{}'
            if 'jsonb_agg(n.nspname' in statement:
                return json.dumps(TABLES)
            if 'jsonb_object_agg(t,n)' in statement:
                return json.dumps({table: counts[table] for table in counted_tables(statement) if table in counts})
            single = ONE_TABLE.fullmatch(statement)  # 2.0.0-rc.1's one call per table
            if single:
                return str(counts[single.group(1) + '.' + single.group(2)])
            self.assertEqual(statement, database.INVARIANTS)
            raise _Stop()  # the invariants call follows the counting
        manifest = {'table_counts': dict.fromkeys(TABLES, 7)}
        with patch.object(database, 'time', clock), patch.object(database, 'unique_json', side_effect=json.loads):
            try:
                database.check_restored(SimpleNamespace(query=query), None, manifest, {})
            except _Stop:
                pass
        return calls, clock

    def test_122_tables_are_counted_in_one_container_call_within_the_budget(self):
        calls, clock = self.counted(dict.fromkeys(TABLES, 7))
        counting = [c for c in calls if 'jsonb_object_agg(t,n)' in c or ONE_TABLE.fullmatch(c)]
        self.assertEqual(len(counting), 1)
        self.assertEqual(sorted(counted_tables(counting[0])), sorted(TABLES))
        self.assertLess(clock.now, 30)

    def test_a_restored_count_that_differs_is_missing_or_is_not_a_whole_number_still_refuses(self):
        for change in ({'appointment_system.table_050': 6}, {'appointment_system.table_050': None},
                       {'appointment_system.table_050': '7'}, {'appointment_system.table_050': 7.0},
                       {'appointment_system.table_050': True}):
            counts = dict.fromkeys(TABLES, 7) | change
            if change['appointment_system.table_050'] is None:
                del counts['appointment_system.table_050']
            with self.subTest(change=change), self.assertRaisesRegex(BackupError, '^backup_restore_counts_mismatch$'):
                self.counted(counts)

    def test_an_answer_that_is_not_one_object_of_the_manifest_s_tables_refuses(self):
        for answer in ('[]', 'null', '7', json.dumps(dict.fromkeys(TABLES + ['appointment_system.extra'], 7))):
            def query(statement, answer=answer):
                if 'schema_migrations' in statement:
                    return '{}'
                if 'jsonb_agg(n.nspname' in statement:
                    return json.dumps(TABLES)
                return answer
            with self.subTest(answer=answer[:40]), patch.object(database, 'unique_json', side_effect=json.loads), \
                    self.assertRaisesRegex(BackupError, '^backup_restore_counts_mismatch$'):
                database.check_restored(SimpleNamespace(query=query), None, {'table_counts': dict.fromkeys(TABLES, 7)}, {})


class _Stop(Exception):
    pass


class DumpBudgets(unittest.TestCase):
    """Fix D: the image is fetched before the snapshot, with its own limit; the dump and the job have their time."""

    def test_the_pinned_image_already_here_is_not_fetched_again(self):
        with patch.object(database.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(database.pull_image(16), 'present')
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], database.DOCKER + ['image', 'inspect', database.IMAGES[16]])

    def test_a_missing_image_is_fetched_by_its_digest_with_its_own_limit(self):
        answers = [SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]
        with patch.object(database.subprocess, 'run', side_effect=answers) as run:
            self.assertEqual(database.pull_image(18), 'pulled')
        self.assertEqual(run.call_args.args[0], database.DOCKER + ['pull', '--quiet', database.IMAGES[18]])
        self.assertEqual(run.call_args.kwargs['timeout'], database.PULL_TIMEOUT)
        self.assertEqual(database.PULL_TIMEOUT, 300)
        self.assertTrue(re.fullmatch(r'postgres@sha256:[0-9a-f]{64}', database.IMAGES[18]))
        for call in run.call_args_list:
            self.assertEqual((call.kwargs['stdout'], call.kwargs['stderr']), (subprocess.DEVNULL, subprocess.DEVNULL))
            self.assertEqual(call.kwargs['env'], database.SAFE_ENV())

    def test_an_image_that_cannot_be_fetched_refuses_with_its_own_code(self):
        for failure in ([SimpleNamespace(returncode=1), SimpleNamespace(returncode=1)],
                        [SimpleNamespace(returncode=1), subprocess.TimeoutExpired('docker', 300)],
                        OSError('private'), subprocess.TimeoutExpired('docker', 30)):
            with self.subTest(failure=failure), patch.object(database.subprocess, 'run', side_effect=failure), \
                    self.assertRaisesRegex(BackupError, '^backup_dump_image_unavailable$'):
                database.pull_image(16)
        for major in (17, '16', True, None, 16.0):
            with self.subTest(major=major), patch.object(database.subprocess, 'run') as run, \
                    self.assertRaisesRegex(BackupError, '^backup_dump_tool_invalid$'):
                database.pull_image(major)
            run.assert_not_called()

    def source(self, order, major=160004):
        connection = Mock()
        connection.info.server_version = major

        @contextmanager
        def transaction():
            order.append('transaction')
            yield
        connection.transaction = transaction
        connected = Mock()
        connected.__enter__ = Mock(return_value=connection)
        connected.__exit__ = Mock(return_value=False)
        return connected

    def test_the_fetch_runs_once_the_source_is_open_and_before_its_snapshot(self):
        target = {'host': 'db.example.test'}
        for major, expected in ((160004, 16), (180001, 18)):
            order = []
            with self.subTest(major=major), patch.object(database, 'installation', return_value={'database_targets': {'backup': target}}), \
                    patch.object(database, 'checked_config', return_value={}), \
                    patch.object(database.psycopg, 'connect', return_value=self.source(order, major)):
                with database.source_connection('synthetic', before=lambda value: order.append(('before', value))):
                    order.append('inside')
            self.assertEqual(order, [('before', expected), 'transaction', 'inside'])
        # A refused fetch ends the export before any snapshot, with the fetch's own code.
        order = []

        def refuse(major):
            raise BackupError('backup_dump_image_unavailable')
        with patch.object(database, 'installation', return_value={'database_targets': {'backup': target}}), \
                patch.object(database, 'checked_config', return_value={}), \
                patch.object(database.psycopg, 'connect', return_value=self.source(order)), \
                self.assertRaisesRegex(BackupError, '^backup_dump_image_unavailable$'):
            with database.source_connection('synthetic', before=refuse):
                self.fail('the snapshot was opened')
        self.assertEqual(order, [])

    def test_the_dump_has_600_seconds(self):
        self.assertEqual(database.DUMP_TIMEOUT, 600)
        process = Mock()
        process.stdout = __import__('io').BytesIO(b'synthetic')
        process.wait.return_value = 0
        with patch.object(database, 'capture', return_value={'snapshot': 'synthetic'}), patch.object(database, 'encrypt'), \
                patch.object(database, 'stop'), patch.object(database.threading, 'Timer') as timer:
            database.export_connection(None, None, {}, [], 'destination', 'synthetic', 'synthetic', dump_factory=lambda _: process)
        self.assertEqual(timer.call_args.args[0], 600)

    def test_the_export_job_has_15_minutes_and_the_removal_job_keeps_8(self):
        text = (RELEASE / 'deploy/workflows/appointment-database-backup.yml').read_text()
        jobs = dict(re.findall(r'(?ms)^  ([a-z_-]+):\n(.*?)(?=^  [a-z_-]+:\n|\Z)', text.split('\njobs:\n', 1)[1]))
        self.assertEqual(sorted(jobs), ['export', 'privacy'])
        self.assertEqual(re.findall(r'(?m)^    timeout-minutes: ([0-9]+)$', jobs['export']), ['15'])
        self.assertEqual(re.findall(r'(?m)^    timeout-minutes: ([0-9]+)$', jobs['privacy']), ['8'])


if __name__ == '__main__':
    unittest.main()
