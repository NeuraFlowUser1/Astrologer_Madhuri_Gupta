"""The plug's operator tool, `tools/plug.py` (contract §23): its checks, its one-line answers, the whole-store shut,
the worker ring, and every step against migrations 061 and 062 on an owned target. People, keys and passwords live only
in the room (RD-48), so the tool has no step that adds or removes anyone."""
from contextlib import contextmanager
import io
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock
from uuid import UUID, uuid4

import psycopg

from tools import plug
from tools.checks.sql_target import literal
from tools.plug import PlugToolError
from .test_sql_plug_leases import PlugFixture


class Recording:
    """A connection that answers each statement from a list and records what it was given."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def execute(self, statement, parameters=()):
        self.calls.append((statement, parameters))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return types.SimpleNamespace(fetchone=lambda: (answer,))


class Failure(Exception):
    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def args(*argv):
    return plug.parser().parse_args(list(argv))


class Steps_(unittest.TestCase):
    """Every step's checks, made before any connection, and its one-line answer."""

    def run_step(self, argv, *answers, stdin=None, wake=None):
        connection = Recording(*answers)

        @contextmanager
        def site(source):
            yield connection, 'example-practice'
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            status = plug.run(args(*argv), {}, site=site, wake=wake or (lambda source: 'not_configured'), stdin=stdin)
        return status, [json.loads(line) for line in out.getvalue().splitlines()], connection.calls

    def refused(self, argv, code):
        with self.assertRaises(PlugToolError) as caught:
            plug._work(args(*argv))
        self.assertEqual(caught.exception.code, code)

    def test_argument_checks(self):
        cases = [(('shut', '--reason', ''), 'plug_reason_invalid'), (('shut', '--reason', 'a\x07b'), 'plug_reason_invalid'),
                 (('reopen', '--reason', 'x' * 501), 'plug_reason_invalid'),
                 (('booking-off',), 'plug_reason_required'), (('booking-off', '--reason', 'Stop'), 'plug_reason_invalid'),
                 (('booking-on', '--operation', 'x'), 'plug_operation_invalid'),
                 (('booking-on', '--operation', str(UUID(int=0))), 'plug_operation_invalid'),
                 (('limits', '--reads', '0', '--writes', '1', '--hourly', '1'), 'plug_limits_invalid'),
                 (('limits', '--reads', '1', '--writes', '601', '--hourly', '1'), 'plug_limits_invalid'),
                 (('limits',), 'plug_limits_invalid')]
        for argv, code in cases:
            with self.subTest(argv=argv):
                self.refused(argv, code)

    def test_only_the_shut_reopen_status_booking_and_limits_steps(self):
        """RD-48: the key, people, sign-in rule and cool-off steps are gone with what they changed."""
        self.assertEqual(plug.STEPS, ('shut', 'reopen', 'status', 'booking-off', 'booking-on', 'limits'))
        for argv in (('add-key', 'x.json'), ('remove-key', 'ab' * 32), ('reconcile-keys', 'x.json'), ('policy',),
                     ('cool-off', '15'), ('status', 'extra'), ('shut', '--person', str(uuid4()))):
            with self.subTest(argv=argv), mock.patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                args(*argv)

    def test_answers_are_one_line_with_no_address(self):
        for argv, statement, parameters in (
                (('shut',), 'plug_operator_shut', ('Shut by the operator tool',)),
                (('status',), 'plug_operator_status', ()),
                (('limits', '--reads', '60', '--writes', '6', '--hourly', '300'), 'plug_operator_limits', (60, 6, 300))):
            with self.subTest(step=argv[0]):
                status, lines, calls = self.run_step(argv, {'code': 'ok'})
                self.assertEqual((status, lines, calls[0][1]),
                                 (0, [{'project': 'example-practice', 'step': argv[0], 'code': 'ok'}], parameters))
                self.assertIn('appointment_system.' + statement + '(', calls[0][0])

    def test_reopen_waits_for_the_rotation(self):
        """Security review H2: the database refuses to reopen until the room's keys were replaced."""
        status, lines, calls = self.run_step(('reopen', '--reason', 'Checked'), {'code': 'reopened', 'was_shut': True})
        self.assertEqual((status, lines[0]['code'], calls[0][1]), (0, 'reopened', ('Checked',)))
        for answer, code in (({'code': 'rotation_required'}, 'plug_rotation_required'),
                             ({'code': 'Not words!'}, 'plug_answer_invalid')):
            with self.subTest(code=code), self.assertRaises(PlugToolError) as caught:
                self.run_step(('reopen',), answer)
            self.assertEqual(caught.exception.code, code)

    def test_the_booking_switch_rings_the_worker_after_the_change(self):
        receipt = {'receipt': {'requested_enabled': False}, 'progress': 'accepted', 'current': {}}
        rang = []
        status, lines, calls = self.run_step(('booking-off', '--reason', 'Emergency stop'), receipt,
                                             wake=lambda source: rang.append(1) or 'sent')
        self.assertEqual((status, rang), (0, [1]))
        self.assertEqual({k: v for k, v in lines[0].items() if k != 'operation_id'},
                         {'project': 'example-practice', 'step': 'booking-off', 'code': 'switched',
                          'requested_enabled': False, 'progress': 'accepted', 'ring': 'sent'})
        self.assertEqual(calls[0][1][1:], (False, 'Emergency stop'))
        operation = str(uuid4())
        _, lines, calls = self.run_step(('booking-on', '--operation', operation),
                                        {**receipt, 'receipt': {'requested_enabled': True}})
        self.assertEqual((lines[0]['operation_id'], calls[0][1]),
                         (operation, (UUID(operation), True, 'Booking switched on by the operator tool')))
        for answer in ({'code': 'x'}, None):
            with self.subTest(answer=answer), self.assertRaises(PlugToolError) as caught:
                self.run_step(('booking-on',), answer)
            self.assertEqual(caught.exception.code, 'plug_answer_invalid')

    def test_database_refusals_become_the_tool_s_codes(self):
        for sqlstate, code in (('P0422', 'plug_request_invalid'), ('P0409', 'plug_state_changed'),
                               ('42501', 'plug_login_refused'), ('42883', 'plug_not_installed'),
                               ('P0503', 'plug_database_busy'), ('XX000', 'plug_failed')):
            for argv in (('status',), ('booking-on',)):
                with self.subTest(sqlstate=sqlstate, step=argv[0]), self.assertRaises(PlugToolError) as caught:
                    self.run_step(argv, Failure(sqlstate))
                self.assertEqual(caught.exception.code, code)
        for answer in (None, [], {'code': 5}):
            with self.subTest(answer=answer), self.assertRaises(PlugToolError) as caught:
                self.run_step(('status',), answer)
            self.assertEqual(caught.exception.code, 'plug_answer_invalid')

    def test_shut_all_reads_addresses_only_from_a_pipe(self):
        good = 'host=db.example.test dbname=postgres user=abs_migration password=x sslmode=verify-full'
        other = good.replace('db.', 'db2.')
        broken = good.replace('db.', 'db3.')
        opened = []

        @contextmanager
        def address(value):
            opened.append(value)
            if value == broken:
                raise PlugToolError('plug_connection_unavailable')
            yield Recording({'code': 'shut', 'leases_ended': 2}), 'site-' + str(len(opened))
        stdin = io.StringIO(good + '\n\n' + other + '\n' + broken + '\n')
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            status = plug.run(args('shut', '--all', '--reason', 'Room broken into'), {}, address=address, stdin=stdin)
        self.assertEqual((status, opened), (1, [good, other, broken]))
        self.assertEqual([json.loads(line) for line in out.getvalue().splitlines()],
                         [{'step': 'shut', 'site': 1, 'project': 'site-1', 'code': 'shut', 'leases_ended': 2},
                          {'step': 'shut', 'site': 2, 'project': 'site-2', 'code': 'shut', 'leases_ended': 2}])
        self.assertEqual(json.loads(err.getvalue()), {'step': 'shut', 'site': 3, 'status': 'failed',
                                                      'code': 'plug_connection_unavailable'})
        self.assertNotIn('password', out.getvalue() + err.getvalue())
        terminal = io.StringIO('x')
        terminal.isatty = lambda: True
        for stream, code in ((terminal, 'plug_addresses_from_pipe_required'), (io.StringIO(''), 'plug_addresses_invalid'),
                             (io.StringIO('a\na\n'), 'plug_addresses_invalid')):
            with self.subTest(code=code), self.assertRaises(PlugToolError) as caught:
                plug.run(args('shut', '--all'), {}, address=address, stdin=stream)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(PlugToolError) as caught:
            plug.run(args('status', '--all'), {}, address=address, stdin=io.StringIO(good))
        self.assertEqual(caught.exception.code, 'plug_all_only_for_shut')


class Reaching(unittest.TestCase):
    """The connection guards and the worker ring, without any real network."""

    def test_store_addresses(self):
        good = 'host=db.example.test port=5432 dbname=postgres user=abs_migration password=x sslmode=verify-full'
        self.assertEqual(plug.address_config(good)['host'], 'db.example.test')
        self.assertEqual(plug.address_config('postgresql://u:p@db.example.test/postgres')['user'], 'u')
        for bad in (good + ' options=-csearch_path=x', good.replace('password=x ', ''), good.replace('verify-full', 'disable'),
                    good + ' channel_binding=disable', 'host=db.example.test', '=not an address', 'dbname=x user=y password=z'):
            with self.subTest(bad=bad[-30:]), self.assertRaises(PlugToolError) as caught:
                plug.address_config(bad)
            self.assertEqual(caught.exception.code, 'plug_address_invalid')

    def test_open_address(self):
        good = 'host=db.example.test dbname=postgres user=abs_migration password=x'

        class Connection:
            def __init__(self, project):
                self.project, self.statements = project, []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            @contextmanager
            def transaction(self):
                yield

            def execute(self, statement, parameters=()):
                self.statements.append(statement)
                return types.SimpleNamespace(fetchone=lambda: (self.project,) if self.project else None)
        made = []
        with mock.patch('psycopg.connect', lambda **config: made.append(config) or Connection('example-practice')):
            with plug.open_address(good) as (connection, project):
                self.assertEqual(project, 'example-practice')
        self.assertEqual((made[0]['sslmode'], made[0]['channel_binding'], made[0]['autocommit']),
                         ('verify-full', 'require', True))
        with mock.patch('psycopg.connect', lambda **config: Connection(None)):
            with plug.open_address(good) as (connection, project):
                self.assertIsNone(project)

        def refused(**config):
            raise psycopg.OperationalError('no')
        with mock.patch('psycopg.connect', refused), self.assertRaises(PlugToolError) as caught:
            with plug.open_address(good):
                pass
        self.assertEqual(caught.exception.code, 'plug_connection_unavailable')

    def test_open_site_uses_the_team_tools_owner_guard(self):
        events = []

        @contextmanager
        def migration_connection(address, installation):
            events.append(('connect', address))
            yield 'connection'

        @contextmanager
        def owner(connection, installation):
            events.append(('owner', connection))
            yield
        profile = types.SimpleNamespace(installation=types.SimpleNamespace(document={'project_id': 'example-practice'}))
        with mock.patch('appointment_system.runtime.contained_release', return_value=(Path('/x/release'), 'd')), \
                mock.patch('appointment_system.configuration.load', return_value=profile), \
                mock.patch('appointment_system.site_purge.configure', lambda source: events.append(('purge',))), \
                mock.patch('tools.install.connections.migration_connection', migration_connection), \
                mock.patch('tools.setup.owner', owner), \
                mock.patch('tools.setup.installed', lambda connection, installation: events.append(('installed',))):
            source = {plug.DATABASE: 'synthetic address'}
            with plug.open_site(source) as (connection, project):
                self.assertEqual((connection, project), ('connection', 'example-practice'))
            self.assertNotIn(plug.DATABASE, source)
        self.assertEqual(events, [('purge',), ('connect', 'synthetic address'), ('owner', 'connection'), ('installed',)])

    def test_hidden_prompt_needs_a_private_terminal(self):
        with mock.patch('sys.stdin', io.StringIO()), self.assertRaises(PlugToolError) as caught:
            plug.hidden('x')
        self.assertEqual(caught.exception.code, 'plug_private_terminal_required')
        terminal = io.StringIO()
        terminal.isatty = lambda: True
        with mock.patch('sys.stdin', terminal), mock.patch('getpass.getpass', return_value='typed'):
            self.assertEqual(plug.hidden('x'), 'typed')

        def warns(prompt):
            import getpass
            import warnings
            warnings.warn('echo', getpass.GetPassWarning)
        with mock.patch('sys.stdin', terminal), mock.patch('getpass.getpass', warns), \
                self.assertRaises(PlugToolError) as caught:
            plug.hidden('x')
        self.assertEqual(caught.exception.code, 'plug_private_terminal_required')

    def test_the_worker_ring(self):
        self.assertEqual(plug.ring({}), 'not_configured')
        source = {plug.WAKE_KEY: 'k' * 40}
        published = types.SimpleNamespace(publish=lambda: True)
        fake = types.SimpleNamespace(WakePublisher=lambda url, key: published)
        with mock.patch.dict(sys.modules, {'appointment_system.wake': fake}), \
                mock.patch('appointment_system.configuration.worker_origin', return_value='https://worker.example.test'):
            self.assertEqual(plug.ring(source), 'sent')
            self.assertNotIn(plug.WAKE_KEY, source)
            published.publish = lambda: False
            self.assertEqual(plug.ring({plug.WAKE_KEY: 'k' * 40}), 'failed')

            def broken(url, key):
                raise ValueError('Dedicated Practice wake address required.')
            fake.WakePublisher = broken
            self.assertEqual(plug.ring({plug.WAKE_KEY: 'k' * 40}), 'failed')

    def test_main_prints_one_failure_line(self):
        for error, code in ((PlugToolError('plug_reason_invalid'), 'plug_reason_invalid'),
                            (type('SetupError', (Exception,), {})('setup_owner_required'), 'setup_owner_required'),
                            (type('ConversionError', (Exception,), {})('Not words!'), 'plug_failed'),
                            (RuntimeError('anything'), 'plug_failed')):
            err = io.StringIO()
            with self.subTest(code=code), mock.patch('tools.plug.run', side_effect=error), mock.patch('sys.stderr', err):
                self.assertEqual(plug.main(['status'], environment={'BOOKING_MIGRATION_DATABASE_URL': 'x'}), 1)
            self.assertEqual(json.loads(err.getvalue()), {'status': 'failed', 'step': 'status', 'code': code})
        err = io.StringIO()
        with mock.patch('tools.plug.run', side_effect=KeyboardInterrupt), mock.patch('sys.stderr', err):
            self.assertEqual(plug.main(['status'], environment={}), 1)
        self.assertEqual(err.getvalue(), 'Plug step cancelled.\n')
        out = io.StringIO()
        with mock.patch('tools.plug.run', return_value=0), mock.patch('sys.stdout', out):
            self.assertEqual(plug.main(['status'], environment={}), 0)


class Maintenance:
    """The maintenance login on the owned target, as a psycopg-like connection: each statement in its own
    transaction, its parameters written as literals, a refusal raised with its SQLSTATE."""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def written(value):
        if value is None:
            return 'NULL'
        if isinstance(value, bool):
            return 'true' if value else 'false'
        if isinstance(value, UUID):
            return literal(str(value)) + '::uuid'
        if isinstance(value, bytes):
            return "'\\x" + value.hex() + "'::bytea"
        if isinstance(value, list):
            kind = 'uuid[]' if value and isinstance(value[0], UUID) else 'text[]'
            return ('ARRAY[' + ','.join(literal(str(item)) for item in value) + ']::' + kind) if value else "'{}'::" + kind
        return literal(value)

    def execute(self, statement, parameters=()):
        parts = statement.split('%s')
        text = parts[0] + ''.join(self.written(value) + part for value, part in zip(parameters, parts[1:]))
        result = self.db.sql('\\set VERBOSITY verbose\n' + text + ';', role='abs_maintenance', check=False)
        if result.returncode:
            found = re.search(r'ERROR:\s+([0-9A-Z]{5}):', result.stderr)
            raise Failure(found.group(1) if found else 'XX000')
        value = json.loads(result.stdout.strip())
        return types.SimpleNamespace(fetchone=lambda: (value,))


class AgainstTheDatabase(PlugFixture):
    """Each step through the real functions, under the maintenance login."""

    def step(self, *argv, wake=None):
        connection = Maintenance(self.db)

        @contextmanager
        def site(source):
            yield connection, 'example-practice'
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.assertEqual(plug.run(args(*argv), {}, site=site, wake=wake or (lambda source: 'not_configured')), 0)
        return json.loads(out.getvalue())

    def test_shut_reopen_and_status(self):
        self.open()
        status = self.step('status')
        self.assertEqual((status['shut'], status['leases_alive'], status['recent'][0]['action']), (False, 1, 'bookings.range'))
        self.assertEqual(set(status), {'project', 'step', 'code', 'identities', 'shut', 'shut_at', 'shut_by',
                                       'restored_at', 'sessions_after', 'rotation', 'rotation_due_since',
                                       'room_keys_at_shut', 'room_keys_seen', 'room_keys_seen_at', 'limits',
                                       'leases_alive', 'recent'})
        self.assertNotIn(self.owner, json.dumps(status))
        old, new = 'A' * 43, 'B' * 43
        self.db.sql('UPDATE appointment_system.plug_state SET seen_kids=NULL,seen_kids_at=NULL,shut_kids=NULL,'
                    'rotation_due_since=NULL;')
        self.db.sql('SELECT appointment_system.plug_note_kids(ARRAY[' + literal(old) + ']);')
        self.assertEqual(self.step('shut', '--reason', 'Synthetic shut')['leases_ended'], 1)
        status = self.step('status')
        self.assertEqual((status['shut'], status['shut_by'], status['rotation'], status['room_keys_at_shut']),
                         (True, 'operator', 'required', [old]))
        self.assertIsNotNone(status['sessions_after'])
        with self.assertRaises(PlugToolError) as caught:
            self.step('reopen')
        self.assertEqual(caught.exception.code, 'plug_rotation_required')
        self.db.sql('SELECT appointment_system.plug_note_kids(ARRAY[' + literal(new) + ']);')
        self.assertEqual(self.step('status')['rotation'], 'recorded')
        self.assertEqual(self.step('reopen')['code'], 'reopened')
        status = self.step('status')
        self.assertEqual((status['shut'], status['rotation']), (False, 'not_needed'))

    def test_limits_and_the_booking_switch(self):
        self.assertEqual(self.step('limits', '--reads', '30', '--writes', '3', '--hourly', '90')['reads_per_minute'], 30)
        self.assertEqual(self.step('status')['limits'], {'reads_per_minute': 30, 'writes_per_minute': 3,
                                                         'requests_per_hour': 90})
        self.db.sql('UPDATE appointment_system.control_product_state SET winning_operation=NULL;'
                    'DELETE FROM appointment_system.control_command_progress;'
                    'DELETE FROM appointment_system.control_publications; DELETE FROM appointment_system.control_operations;')
        off = self.step('booking-off', '--reason', 'Synthetic emergency stop', wake=lambda source: 'sent')
        self.assertEqual((off['code'], off['requested_enabled'], off['progress'], off['ring']),
                         ('switched', False, 'accepted', 'sent'))
        again = self.step('booking-off', '--reason', 'Synthetic emergency stop', '--operation', off['operation_id'])
        self.assertEqual(again['operation_id'], off['operation_id'])
        with self.assertRaises(PlugToolError) as caught:
            self.step('booking-on', '--operation', off['operation_id'])
        self.assertEqual(caught.exception.code, 'plug_state_changed')
        self.assertTrue(self.step('booking-on')['requested_enabled'])
        with self.assertRaises(PlugToolError) as caught:
            plug.Steps(Maintenance(self.db)).limits(0, 1, 1)
        self.assertEqual(caught.exception.code, 'plug_request_invalid')


if __name__ == '__main__':
    unittest.main()
