"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `tools/checks/sql_target.py` on its own target.

The tool every database module's run starts with: only declared targets; `literal` writes only text, JSON, bounded
integers, booleans and null; the core-file limit is read from `docker inspect`; a delegated proof hands its lock to a
child and takes it back; a stopped owned container is restarted, not rebuilt; a reset with the native socket answers
ready with every migration applied and the socket folder owned; a target holding a migration this release does not
know, or a changed one, is refused until it is rebuilt; an orphaned socket folder made for this target is handed back
and deleted, one made for another target is left alone; `--stop` removes the container and its socket folder. Each
test leaves the target reset and ready, as the next module expects. Needs `BOOKING_SQL_TEST_TARGET`.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.checks import sql_target as tool
from tools.checks.sql_target import IMAGES, LABEL, SQLTarget, literal


class Literals(unittest.TestCase):
    def test_only_text_json_bounded_integers_booleans_and_null(self):
        self.assertEqual([literal(v) for v in (None, True, False, 7, -9223372036854775808, "it's", {'a': [1]}, ['é'])],
                         ['NULL', 'true', 'false', '7', '-9223372036854775808', "'it''s'", '\'{"a":[1]}\'', "'[\"é\"]'"])
        for value in (9223372036854775808, 1.5, b'x', object()):
            with self.subTest(value=repr(value)), self.assertRaisesRegex(ValueError, 'Test literals'):
                literal(value)

    def test_the_core_limit_is_read_from_the_inspection(self):
        made = json.dumps([{'HostConfig': {'Ulimits': [{'Name': 'core', 'Soft': 1, 'Hard': 1}]}}])
        self.assertTrue(tool.core_limited(made))
        for inspected in (json.dumps([{'HostConfig': {'Ulimits': None}}]), json.dumps([{'HostConfig': {'Ulimits': [
                {'Name': 'core', 'Soft': 0, 'Hard': 1}]}}]), '[]', 'not json', json.dumps([{'HostConfig': 7}])):
            with self.subTest(inspected=inspected):
                self.assertFalse(tool.core_limited(inspected))

    def test_only_declared_targets(self):
        with self.assertRaisesRegex(ValueError, 'declared isolated targets'):
            SQLTarget('production-database')
        with self.assertRaisesRegex(ValueError, 'declared isolated proof'):
            with tool.delegated_proof('production-database'):
                pass


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class Target(unittest.TestCase):
    def setUp(self):
        self.name = os.environ['BOOKING_SQL_TEST_TARGET']
        self.target = SQLTarget(self.name)
        self.addCleanup(self.ready)

    def ready(self):
        """The state every database module expects: freshly reset, native socket, all migrations."""
        self.run_main(self.name, '--reset', '--native-socket')

    def run_main(self, *arguments):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            tool.main(list(arguments))
        return json.loads(printed.getvalue())

    def migrations(self):
        return len(list((tool.ROOT / 'engine/appointment_system/migrations').glob('[0-9][0-9][0-9]_*.sql')))

    def test_a_reset_with_the_native_socket_is_ready_with_every_migration(self):
        answer = self.run_main(self.name, '--reset', '--native-socket')
        self.assertEqual(answer, {'target': self.name, 'migrations': self.migrations(), 'network': 'none', 'status': 'ready'})
        socket = Path(self.target.native_socket())
        self.assertEqual((socket.parent, (socket / 'proof-target').read_text()), (Path('/tmp'), LABEL + '\n' + self.name + '\n'))
        self.assertEqual(self.target.migrate(), self.migrations(), 'a second pass applies nothing new')
        self.assertEqual(self.target.scalar('SELECT count(*) FROM appointment_system.schema_migrations;'), str(self.migrations()))

    def test_a_stopped_owned_container_is_restarted_not_rebuilt(self):
        def inspected():
            return tool.command(['inspect', '--format', '{{.Id}} {{.State.StartedAt}}', self.name]).stdout.split()
        made, first_start = inspected()
        socket = self.target.native_socket()
        self.assertEqual(tool.command(['stop', self.name]).returncode, 0)
        self.assertEqual(self.run_main(self.name)['status'], 'ready')
        again, second_start = inspected()
        self.assertEqual(again, made, 'the same container, started again')
        self.assertNotEqual(second_start, first_start)
        self.assertEqual(self.target.native_socket(), socket, 'with its own socket folder')
        self.assertEqual(self.target.scalar('SELECT count(*) FROM appointment_system.schema_migrations;'), str(self.migrations()))

    def test_an_unknown_or_changed_migration_is_refused_until_rebuilt(self):
        self.target.sql("INSERT INTO appointment_system.schema_migrations(version,sha256) VALUES ('999_unknown.sql','" + 'a' * 64 + "');")
        with self.assertRaisesRegex(AssertionError, 'unknown migrations'):
            self.target.migrate()
        self.ready()
        self.target.sql("UPDATE appointment_system.schema_migrations SET sha256='" + 'b' * 64 + "' "
                        "WHERE version='001_initial_schema.sql';")
        with self.assertRaisesRegex(AssertionError, 'Applied migration changed'):
            self.target.migrate()

    def test_an_orphaned_socket_folder_of_this_target_is_handed_back_and_deleted(self):
        mine = Path(tempfile.mkdtemp(prefix='abs-native-socket-', dir='/tmp'))
        other = Path(tempfile.mkdtemp(prefix='abs-native-socket-', dir='/tmp'))
        self.addCleanup(shutil.rmtree, other, True)
        self.addCleanup(shutil.rmtree, mine, True)
        (mine / 'proof-target').write_text(LABEL + '\n' + self.name + '\n')
        # This lane's twin target (never another lane's, whose own sweep would take the folder).
        another = self.name[:-4] + ('pg18' if self.name.endswith('pg16') else 'pg16')
        self.assertIn(another, IMAGES)
        (other / 'proof-target').write_text(LABEL + '\n' + another + '\n')
        live = self.target.native_socket()
        self.assertEqual(self.target.sweep_orphan_sockets(), [str(mine)])
        self.assertFalse(mine.exists())
        self.assertTrue(other.is_dir())
        self.assertTrue(Path(live).is_dir(), 'the live container keeps its own folder')

    def test_stop_removes_the_container_and_its_socket_folder(self):
        socket = Path(self.target.native_socket())
        self.assertEqual(self.run_main(self.name, '--stop'), {'target': self.name, 'status': 'removed'})
        self.assertFalse(socket.exists())
        self.assertNotEqual(tool.command(['inspect', self.name]).returncode, 0)
        self.assertNotIn(self.name, tool._PROOF_LOCKS)
        with self.assertRaisesRegex(ValueError, 'proof lock is not held'):
            self.target.sweep_orphan_sockets()
        self.target = SQLTarget(self.name)

    def test_a_delegated_proof_hands_the_lock_over_and_takes_it_back(self):
        held = tool._PROOF_LOCKS[self.name]
        with tool.delegated_proof(self.name):
            self.assertNotIn(self.name, tool._PROOF_LOCKS)
            self.assertTrue(held.closed)
        self.assertIn(self.name, tool._PROOF_LOCKS)
        self.assertFalse(tool._PROOF_LOCKS[self.name].closed)

    def test_a_socket_that_is_missing_or_not_owned_is_refused(self):
        self.run_main(self.name, '--reset')
        with self.assertRaisesRegex(ValueError, 'native proof socket is missing'):
            self.target.native_socket()
        with self.assertRaisesRegex(ValueError, 'Unknown isolated role'):
            self.target.sql('SELECT 1;', role='intruder')
        self.assertNotEqual(self.target.sql('SELECT nonsense;', check=False).returncode, 0)


if __name__ == '__main__':
    unittest.main()
