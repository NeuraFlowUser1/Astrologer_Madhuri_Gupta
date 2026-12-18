"""2.0.0-rc.2 (fix E, the first live move, 18 Dec 2026): Neon's server keeps a column option of its own, `pg_attver`, and
pg_dump writes it (`ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=1);`); the
pinned PostgreSQL 16 refuses it, so every Neon-made 2.0 dump failed its restore check. The restore now leaves out
exactly that statement, alone on its line, from the schema (pre-data) section only, and restores the three sections in
one transaction that stops at the first error. Any other column option, any other unknown option and a pg_attver beside
another option stay, and the server judges them (16 refuses each unknown one). No database here: the container's commands are recorded doubles.
The real restore of a Neon-shaped dump, on PostgreSQL 16 and 18, is `tests/test_sql_backup.py`."""
from io import BytesIO
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from appointment_system.backup import database
from appointment_system.backup.database import NEON_COLUMN_OPTION, without_neon_column_options
from appointment_system.backup.protocol import BackupError

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine/appointment_system/migrations'
NEON = b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=1);'


class TheFilter(unittest.TestCase):
    def test_exactly_neon_s_statement_is_left_out_and_every_other_byte_kept(self):
        schema = b'\n'.join([b'SET statement_timeout = 0;', b'', NEON,
                             b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN starts_at SET (n_distinct=5);',
                             b'ALTER TABLE ONLY appointment_system."odd ""name""" ALTER COLUMN "Col" SET (pg_attver=123456789);',
                             # Review M1: the value is the server's write-ahead log position in bytes, so a long-lived
                             # server writes 10 digits and more; a 64-bit position has at most 20.
                             NEON.replace(b'=1)', b'=1234567890)'), NEON.replace(b'=1)', b'=18446744073709551615)'),
                             b'CREATE TABLE appointment_system.x (id integer);', b''])
        kept, left_out = without_neon_column_options(schema)
        self.assertEqual(left_out, 4)
        self.assertEqual(kept, b'\n'.join([b'SET statement_timeout = 0;', b'',
                                           b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN starts_at SET (n_distinct=5);',
                                           b'CREATE TABLE appointment_system.x (id integer);', b'']))
        self.assertEqual(without_neon_column_options(b''), (b'', 0))
        nothing = b'CREATE TABLE appointment_system.x (id integer);\n'
        self.assertEqual(without_neon_column_options(nothing), (nothing, 0))

    def test_every_other_form_stays_and_so_still_fails_the_restore(self):
        stays = [
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=1, n_distinct=5);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (n_distinct=5, pg_attver=1);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (zz_unknown=6);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=-1);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=123456789012345678901);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=x);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (PG_ATTVER=1);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver = 1);',
            b'ALTER TABLE ONLY public.bookings ALTER COLUMN resource_id SET (pg_attver=1);',
            b'ALTER TABLE appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=1);',
            b'ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id RESET (pg_attver);',
            b' ' + NEON, NEON + b' ', NEON + b'\r', NEON + b' -- note', b'SELECT 1; ' + NEON, NEON + NEON,
            NEON.replace(b'resource_id', b'"unclosed'),
        ]
        for line in stays:
            with self.subTest(line=line):
                self.assertIsNone(NEON_COLUMN_OPTION.fullmatch(line))
                self.assertEqual(without_neon_column_options(line + b'\n'), (line + b'\n', 0))

    def test_only_bytes_are_read(self):
        for value in (NEON.decode(), None, bytearray(NEON), memoryview(NEON)):
            with self.subTest(value=type(value).__name__), self.assertRaisesRegex(BackupError, '^backup_restore_failed$'):
                without_neon_column_options(value)

    def test_no_migration_of_this_package_names_pg_attver(self):
        # So the statement can never be part of a function body or any other text the package itself restores.
        paths = sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
        self.assertGreater(len(paths), 80)
        self.assertEqual([path.name for path in paths if b'pg_attver' in path.read_bytes().lower()], [])


class Recorder:
    """The container's commands: `subprocess.run` and `subprocess.Popen` doubles that record each call in order."""

    def __init__(self, *, copy=0, sections=None, session=0, schema=b''):
        self.calls, self.copy, self.session_exit = [], copy, session
        self.sections = {'pre-data': 0, 'data': 0, 'post-data': 0, **(sections or {})}
        self.schema, self.written = schema, BytesIO()

    def popen(self, args, **kwargs):
        self.calls.append(('popen', args, kwargs))
        process = Mock()
        if 'psql' in args:
            process.stdin = Writer(self.written)
            process.wait.return_value = self.session_exit
        else:
            process.stdin = BytesIO()
            process.wait.return_value = self.copy
        return process

    def run(self, args, **kwargs):
        self.calls.append(('run', args, kwargs))
        if 'pg_restore' in args:
            name = next(arg for arg in args if arg.startswith('--section=')).split('=', 1)[1]
            out = self.schema if name == 'pre-data' else None
            if name != 'pre-data':
                kwargs['stdout'].write(('-- ' + name + '\n').encode())
            return SimpleNamespace(returncode=self.sections[name], stdout=out)
        return SimpleNamespace(returncode=0, stdout=b'')


class Writer(BytesIO):
    """The psql session's input: what reaches it, kept after it is closed."""

    def __init__(self, sink):
        super().__init__()
        self.sink = sink

    def write(self, data):
        return self.sink.write(data)


class TheRestore(unittest.TestCase):
    def load(self, recorder, *, monotonic=None):
        target = database.IsolatedPostgres(16)
        patches = [patch.object(database.subprocess, 'Popen', side_effect=recorder.popen),
                   patch.object(database.subprocess, 'run', side_effect=recorder.run),
                   patch.object(database, 'restore_stream'), patch.object(database, 'stop'),
                   patch.object(database.threading, 'Timer')]
        if monotonic is not None:
            patches.append(patch.object(database.time, 'monotonic', side_effect=monotonic))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return target, target.load(SimpleNamespace())

    def test_the_sections_run_in_order_in_one_session_that_stops_at_the_first_error(self):
        schema = b'CREATE TABLE appointment_system.x (id integer);\n' + NEON + b'\n'
        recorder = Recorder(schema=schema)
        target, left_out = self.load(recorder)
        self.assertEqual(left_out, 1)
        kinds = [(kind, args[args.index(target.name) + 1:]) for kind, args, _ in recorder.calls]
        self.assertEqual(kinds, [
            ('popen', ['sh', '-c', 'umask 077 && cat >' + database.RESTORE_FILE]),
            ('run', ['pg_restore', '--no-owner', '--no-privileges', '--section=pre-data', '--file=-', database.RESTORE_FILE]),
            ('popen', ['psql', '-X', '-q', '-U', 'postgres', '-d', 'appointment_restore', '-v', 'ON_ERROR_STOP=1',
                       '--single-transaction', '--file=-']),
            ('run', ['pg_restore', '--no-owner', '--no-privileges', '--section=data', '--file=-', database.RESTORE_FILE]),
            ('run', ['pg_restore', '--no-owner', '--no-privileges', '--section=post-data', '--file=-', database.RESTORE_FILE]),
            ('run', ['rm', '-f', database.RESTORE_FILE])])
        for kind, args, kwargs in recorder.calls:
            self.assertEqual(args[:3], database.DOCKER)
            # Only the two commands that read their input (the copy and the session) keep it open (`-i`).
            self.assertEqual(args[args.index('exec') + 1:args.index(target.name)],
                             ['-i', '--user', 'postgres'] if kind == 'popen' else ['--user', 'postgres'])
            self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        # The copy and the session read their input; the pre-data section is answered to the tool; data and post-data
        # go straight into the session, after the filtered schema. Rows are never filtered.
        self.assertEqual(recorder.calls[1][2]['stdout'], subprocess.PIPE)
        self.assertEqual(recorder.written.getvalue(),
                         b'CREATE TABLE appointment_system.x (id integer);\n-- data\n-- post-data\n')
        # A schema whose last line was Neon's statement, with no line end after it: the data still start on their own.
        recorder = Recorder(schema=b'CREATE TABLE appointment_system.x (id integer);\n' + NEON)
        self.assertEqual(self.load(recorder)[1], 1)
        self.assertEqual(recorder.written.getvalue(),
                         b'CREATE TABLE appointment_system.x (id integer);\n-- data\n-- post-data\n')
        recorder = Recorder(schema=b'SELECT 1;')
        self.assertEqual(self.load(recorder)[1], 0)
        self.assertEqual(recorder.written.getvalue(), b'SELECT 1;\n-- data\n-- post-data\n')

    def test_a_dump_that_cannot_be_copied_or_read_fails_closed(self):
        for recorder, code in ((Recorder(copy=1), 'backup_restore_failed'),
                               (Recorder(sections={'pre-data': 1}), 'backup_restore_failed'),
                               (Recorder(sections={'data': 1}), 'backup_restore_failed'),
                               (Recorder(sections={'post-data': 1}), 'backup_restore_failed'),
                               (Recorder(session=3), 'backup_restore_failed')):
            with self.subTest(code=code, recorder=vars(recorder)):
                with self.assertRaisesRegex(BackupError, '^' + code + '$'):
                    self.load(recorder)
                # After a failure the dump's copy is not removed on its own: the whole container goes (close()).
                self.assertFalse(any('rm' in args for _, args, _ in recorder.calls))

    def test_a_schema_past_its_bound_or_a_spent_time_budget_fails_closed(self):
        with patch.object(database, 'PRE_DATA_LIMIT', 8), self.assertRaisesRegex(BackupError, '^backup_restore_failed$'):
            self.load(Recorder(schema=b'x' * 9))
        recorder = Recorder()
        # The deadline is set at the start; the pre-data section finds it already spent.
        with self.assertRaisesRegex(BackupError, '^backup_restore_failed$'):
            self.load(recorder, monotonic=[0] + [database.RESTORE_TIMEOUT + 1] * 10)
        self.assertFalse(any('pg_restore' in args for _, args, _ in recorder.calls))

    def test_a_session_that_cannot_start_or_a_tool_that_cannot_run_is_refused(self):
        recorder = Recorder()
        original = recorder.popen

        def popen(args, **kwargs):
            if 'psql' in args:
                raise OSError('private')
            return original(args, **kwargs)
        recorder.popen = popen
        with self.assertRaisesRegex(BackupError, '^backup_restore_command_failed$'):
            self.load(recorder)
        recorder = Recorder()
        recorder.run = Mock(side_effect=subprocess.TimeoutExpired('pg_restore', 1))
        with self.assertRaisesRegex(BackupError, '^backup_restore_failed$'):
            self.load(recorder)

    def test_the_session_is_always_stopped_and_its_timer_cancelled(self):
        recorder = Recorder(sections={'data': 1})
        with self.assertRaises(BackupError):
            self.load(recorder)
        stop = database.stop
        stopped = [call.args[0] for call in stop.call_args_list]
        self.assertEqual(len(stopped), 2)
        database.threading.Timer.return_value.cancel.assert_called()
        self.assertEqual(database.threading.Timer.call_args_list[0].args[0], database.RESTORE_TIMEOUT)

    def test_a_session_input_that_cannot_be_closed_still_ends_the_session(self):
        # psql may have gone already (its first error ends it), so closing its input can fail: the refusal stands.
        recorder = Recorder(sections={'post-data': 1})
        original = recorder.popen

        def popen(args, **kwargs):
            process = original(args, **kwargs)
            if 'psql' in args:
                process.stdin.close = Mock(side_effect=BrokenPipeError('private'))
            return process
        recorder.popen = popen
        with self.assertRaisesRegex(BackupError, '^backup_restore_failed$'):
            self.load(recorder)
        self.assertEqual(len(database.stop.call_args_list), 2)

    def test_the_restore_pattern_names_only_the_package_s_schema(self):
        self.assertIn(b'appointment_system', NEON_COLUMN_OPTION.pattern)
        self.assertTrue(re.fullmatch(rb'.*pg_attver=\[0-9\]\{1,20\}\\\)\;', NEON_COLUMN_OPTION.pattern))


if __name__ == '__main__':
    unittest.main()
