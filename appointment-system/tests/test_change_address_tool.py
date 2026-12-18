"""Chunk 04 item D3 in Python: the twin of migration 082's `operator_change_address`
(`appointment_system.address_change`) against the shared vectors, and `tools/setup.py change-address`: its checks before
the database, its one maintenance transaction, its refusals, the project file it rewrites and the list it prints. The
database itself is never reached here (`test_sql_change_address` runs the function); all invented."""
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psycopg

from appointment_system import address_change as twin
from appointment_system import site_purge
from appointment_system.settings import BusinessSettings, Installation
from tools import setup

from .change_of_address_cases import FILE, build, write
from .fixtures import installation
from .format_3_twin import business_3

VECTORS = json.loads(FILE.read_text(encoding='utf-8'))
MOVED = 'https://moved.example.test'
ALIAS = 'https://www.moved.example.test'
OLD = installation()['origin']
MAINTENANCE_DSN = 'host=localhost port=5432 dbname=postgres user=abs_maintenance password=synthetic sslmode=require'


class Refusal(psycopg.Error):
    """A database refusal carrying its primary message, as psycopg's errors do (`diag.message_primary`)."""
    diag = None

    def __init__(self, message):
        super().__init__(message)
        self.diag = SimpleNamespace(message_primary=message)


class Connection:
    """The maintenance connection: one transaction, the function's answer (or its refusal), and the read revision."""

    def __init__(self, answer=None, refusal=None):
        self.answer, self.refusal, self.statements, self.transactions = answer, refusal, [], 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    @contextmanager
    def transaction(self):
        self.transactions += 1
        yield

    def execute(self, statement, values=None):
        self.statements.append((statement, values))
        if 'operator_change_address' in statement:
            if self.refusal is not None:
                raise self.refusal
            return SimpleNamespace(fetchone=lambda: (self.answer,))
        if statement == site_purge.SETTING:
            return SimpleNamespace(fetchone=lambda: ('a' * 64,))
        return None


def changed_answer(changed=True):
    return {'installation_id': installation()['installation_id'], 'changed': changed, 'origin': MOVED}


class Project:
    """A project folder with its committed project file, as the installer leaves it (RD-41: no team address)."""

    def __init__(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.file = self.root / 'appointment-settings' / 'project.json'
        self.file.parent.mkdir()
        committed = installation()
        del committed['owners']['agency_email']
        self.committed = committed
        self.file.write_text(json.dumps(committed))

    def document(self):
        return json.loads(self.file.read_text(encoding='utf-8'))


class TwinVectors(unittest.TestCase):
    def test_the_vectors_file_is_what_its_builder_makes(self):
        self.assertEqual(VECTORS, json.loads(json.dumps(build())))
        with tempfile.TemporaryDirectory() as folder:
            made = Path(folder) / 'change-of-address' / 'cases.json'
            write(made)
            self.assertEqual(made.read_bytes(), FILE.read_bytes())

    def test_every_shared_vector_gets_its_answer_from_the_twin(self):
        for case in VECTORS['cases']:
            with self.subTest(case['name']):
                self.assertEqual(twin.address_change(VECTORS['stored'], case['old'], case['origin'], case['aliases']),
                                 case['python'])
                self.assertEqual(case['python'] != case['sql'], 'note' in case)

    def test_the_twin_s_other_answers(self):
        stored = VECTORS['stored']
        self.assertEqual(twin.address_change(None, stored, MOVED, []), twin.MISSING)
        self.assertEqual(twin.address_change(stored, 'not a copy', MOVED, []), twin.INVALID)
        self.assertEqual(twin.address_change(stored, stored, 42, []), twin.INVALID)
        self.assertEqual(twin.address_change(stored, stored, MOVED, ('https://www.moved.example.test',)), twin.INVALID)

    def test_the_new_copy_changes_only_the_address_and_leaves_the_old_alone(self):
        old = installation()
        new = twin.changed(old, MOVED, [ALIAS])
        self.assertEqual(new, old | {'origin': MOVED, 'aliases': [ALIAS]})
        self.assertEqual(old, installation())


class FollowList(unittest.TestCase):
    def test_every_follower_carries_the_new_address(self):
        listed = setup.follow_list(OLD, MOVED, [ALIAS])
        # 2.0.0-rc.2 (RD-72): D-116's value left with its relaxation, so it no longer follows the address.
        self.assertEqual(len(listed), 15)
        self.assertFalse([line for line in listed if 'BOOKING_DEVELOPMENT_HOSTING' in line or '"origin"' in line])
        for name in ('PUBLIC_READ_ORIGIN = ' + MOVED, 'SITE_URL = ' + MOVED, 'BOOKING_SITE_PURGE_URL = ' + MOVED + '/site/clear-pages',
                     "BOOKING_PUBLIC_ORIGIN = " + MOVED, MOVED + '/api/webhooks/razorpay', MOVED + '/api/webhooks/resend',
                     MOVED + '/api/company/resources/callback', MOVED + '/api/webhooks/msg91', 'site = ' + MOVED,
                     "Turnstile's hostnames: moved.example.test, www.moved.example.test",
                     "URL whitelist: moved.example.test, www.moved.example.test", 'keep practice.example.test',
                     'answers 308', "the room's record of this website: " + MOVED):
            with self.subTest(name):
                self.assertEqual(sum(name in line for line in listed), 1, name)

    def test_the_page_clearing_address_keeps_its_own_path_on_the_old_address(self):
        self.assertIn('BOOKING_SITE_PURGE_URL = ' + MOVED + '/hooks/clear',
                      setup.follow_list(OLD, MOVED, [], OLD + '/hooks/clear'))
        # Not on the old address (or not set): the documented path.
        for given in ('https://elsewhere.example.test/hooks/clear', OLD, ''):
            with self.subTest(given=given):
                self.assertIn('BOOKING_SITE_PURGE_URL = ' + MOVED + setup.PURGE_PATH, setup.follow_list(OLD, MOVED, [], given))


class ProjectFile(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.folder.cleanup)

    def test_only_the_address_and_the_aliases_change_and_again_nothing_is_written(self):
        self.assertIs(setup._rewrite(self.project.file, MOVED, [ALIAS]), True)
        self.assertEqual(self.project.document(), self.project.committed | {'origin': MOVED, 'aliases': [ALIAS]})
        self.assertNotIn('agency_email', self.project.document()['owners'])
        text = self.project.file.read_text(encoding='utf-8')
        self.assertTrue(text.endswith('}\n') and text.startswith('{\n  "aliases"'))
        before = self.project.file.stat().st_mtime_ns
        self.assertIs(setup._rewrite(self.project.file, MOVED, [ALIAS]), False)
        self.assertEqual(self.project.file.stat().st_mtime_ns, before)
        self.assertEqual(sorted(path.name for path in self.project.file.parent.iterdir()), ['project.json'])

    def test_a_write_that_does_not_read_back_is_refused_and_leaves_no_temporary_file(self):
        with patch('tools.setup.os.replace'), self.assertRaisesRegex(setup.SetupError, 'setup_project_file_unverified'):
            setup._rewrite(self.project.file, MOVED, [])
        self.assertEqual(self.project.document(), self.project.committed)
        self.assertEqual(sorted(path.name for path in self.project.file.parent.iterdir()), ['project.json'])


class ChangeAddress(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.folder.cleanup)
        self.installation = Installation.parse(installation())

    def change(self, connection, origin=MOVED, aliases=(ALIAS,), **options):
        return setup.change_address(connection, self.installation, self.project.file, origin, list(aliases), **options)

    def test_the_change_runs_in_one_transaction_then_clears_the_pages_then_rewrites_the_file(self):
        connection = Connection(changed_answer())
        with patch.object(site_purge, '_caller', object()), patch.object(site_purge, 'committed') as committed:
            result = self.change(connection, purge_url=OLD + '/site/clear-pages')
        self.assertEqual(connection.transactions, 1)
        statement, values = connection.statements[1]
        self.assertEqual(statement, 'SELECT appointment_system.operator_change_address(%s,%s,%s)')
        self.assertEqual((values[0].obj, values[1], values[2].obj), (installation(), MOVED, [ALIAS]))
        self.assertIn("lock_timeout='2s'", connection.statements[0][0])
        committed.assert_called_once_with('a' * 64)
        self.assertEqual({key: result[key] for key in ('status', 'changed', 'origin', 'aliases', 'project_file_written')},
                         {'status': 'address_changed', 'changed': True, 'origin': MOVED, 'aliases': [ALIAS],
                          'project_file_written': True})
        self.assertEqual(result['follow'], setup.follow_list(OLD, MOVED, [ALIAS], OLD + '/site/clear-pages'))
        self.assertEqual(self.project.document()['origin'], MOVED)

    def test_the_same_change_again_answers_unchanged_and_still_lists_the_followers(self):
        self.change(Connection(changed_answer()))
        result = self.change(Connection(changed_answer(False)))
        self.assertEqual((result['status'], result['changed'], result['project_file_written']), ('address_unchanged', False, False))
        self.assertEqual(len(result['follow']), 15)

    def test_an_invalid_address_is_refused_before_the_database(self):
        for origin, aliases in (('http://moved.example.test', ()), (MOVED, (MOVED,)), (MOVED.upper(), ())):
            with self.subTest(origin=origin, aliases=aliases):
                connection = Connection(changed_answer())
                with self.assertRaisesRegex(setup.SetupError, '^setup_address_invalid$'):
                    self.change(connection, origin, aliases)
                self.assertEqual(connection.statements, [])
        self.assertEqual(self.project.document(), self.project.committed)

    def test_each_database_refusal_has_its_code_and_nothing_is_written(self):
        for message, code in setup.ADDRESS_REFUSALS.items():
            with self.subTest(message):
                with self.assertRaisesRegex(setup.SetupError, '^' + code + '$'):
                    self.change(Connection(refusal=Refusal(message)))
        self.assertEqual(self.project.document(), self.project.committed)

    def test_any_other_database_error_is_not_dressed_as_a_refusal(self):
        with self.assertRaises(Refusal):
            self.change(Connection(refusal=Refusal('could not serialize access')))
        self.assertEqual(self.project.document(), self.project.committed)


class MaintenanceConnection(unittest.TestCase):
    def setUp(self):
        self.installation = Installation.parse(installation())

    def test_it_connects_as_the_declared_maintenance_login_with_the_engines_tls(self):
        connection = Connection()
        with patch('psycopg.connect', return_value=connection) as connect:
            with setup.maintenance_connection(MAINTENANCE_DSN, self.installation) as given:
                self.assertIs(given, connection)
                self.assertIs(connection.closed, False)
        self.assertIs(connection.closed, True)
        options = connect.call_args.kwargs
        self.assertEqual({key: options[key] for key in ('host', 'dbname', 'user', 'sslmode', 'channel_binding', 'autocommit')},
                         {'host': 'localhost', 'dbname': 'postgres', 'user': 'abs_maintenance', 'sslmode': 'verify-full',
                          'channel_binding': 'require', 'autocommit': True})

    def test_another_installation_a_missing_target_and_a_bad_address_are_refused(self):
        other = installation() | {'installation_id': '5c2e9a71-4b3d-4f8e-a6c1-2d7b9e0f3a48'}
        with self.assertRaisesRegex(setup.SetupError, 'setup_installation_mismatch'):
            with setup.maintenance_connection(MAINTENANCE_DSN, Installation.parse(other)):
                self.fail('connected')
        without = installation()
        del without['database_targets']['maintenance']
        with patch('appointment_system.configuration.installation', return_value=Installation.parse(without).document):
            with self.assertRaisesRegex(setup.SetupError, 'setup_target_invalid'):
                with setup.maintenance_connection(MAINTENANCE_DSN, Installation.parse(without)):
                    self.fail('connected')
        with patch('psycopg.connect') as connect:
            with self.assertRaisesRegex(setup.SetupError, 'setup_connection_unavailable'):
                with setup.maintenance_connection(MAINTENANCE_DSN.replace('abs_maintenance', 'someone_else'), self.installation):
                    self.fail('connected')
            connect.assert_not_called()
        with patch('psycopg.connect', side_effect=psycopg.OperationalError('synthetic-private-refusal')):
            with self.assertRaisesRegex(setup.SetupError, '^setup_connection_unavailable$'):
                with setup.maintenance_connection(MAINTENANCE_DSN, self.installation):
                    self.fail('connected')


class Command(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.folder.cleanup)
        self.profile = SimpleNamespace(installation=Installation.parse(installation()),
                                       initial_business=BusinessSettings.parse(business_3()))

    def run_main(self, argv, environment, connection):
        with ExitStack() as stack:
            release = stack.enter_context(patch('appointment_system.runtime.operator_release',
                                                return_value=(self.project.root / 'appointment-system', 'a' * 64)))
            stack.enter_context(patch('appointment_system.configuration.load', return_value=self.profile))
            opened = stack.enter_context(patch('tools.setup.maintenance_connection', return_value=nullcontext(connection)))
            migration = stack.enter_context(patch('tools.install.connections.migration_connection'))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            errors = stack.enter_context(redirect_stderr(io.StringIO()))
            code = setup.main(argv, environment)
            migration.assert_not_called()
            return code, output.getvalue(), errors.getvalue(), release, opened

    def test_change_address_uses_the_maintenance_login_and_prints_the_followers(self):
        environment = {'BOOKING_MAINTENANCE_DATABASE_URL': 'synthetic-private-maintenance', 'BOOKING_SITE_PURGE_URL': OLD + '/site/clear-pages'}
        code, output, errors, release, opened = self.run_main(['change-address', '--origin', MOVED, '--alias', ALIAS],
                                                              environment, Connection(changed_answer()))
        self.assertEqual((code, errors), (0, ''))
        release.assert_called_once_with(environment)
        opened.assert_called_once_with('synthetic-private-maintenance', self.profile.installation)
        printed = json.loads(output)
        self.assertEqual((printed['project'], printed['action'], printed['status'], printed['aliases']),
                         ('example-practice', 'change-address', 'address_changed', [ALIAS]))
        self.assertEqual(printed['follow'], setup.follow_list(OLD, MOVED, [ALIAS], OLD + '/site/clear-pages'))
        self.assertNotIn('synthetic-private-maintenance', output)
        self.assertEqual(self.project.document()['aliases'], [ALIAS])

    def test_a_refusal_prints_its_code_only(self):
        code, output, errors, _, _ = self.run_main(['change-address', '--origin', MOVED], {},
                                                   Connection(refusal=Refusal('installation changed')))
        self.assertEqual((code, output, json.loads(errors)), (1, '', {'status': 'failed', 'code': 'setup_installation_changed'}))

    def test_the_address_options_belong_to_change_address_alone(self):
        for argv in (['change-address'], ['change-address', '--alias', ALIAS], ['initialize', '--origin', MOVED],
                     ['enroll-company', '--alias', ALIAS]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                setup.main(argv, environment={})
            self.assertIn('change-address', errors.getvalue())


if __name__ == '__main__':
    unittest.main(verbosity=2)
