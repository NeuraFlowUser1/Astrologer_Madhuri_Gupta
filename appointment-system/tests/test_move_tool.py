"""The move tool's own rules without a database (tools/install/move.py): refusals, the journal, the swap's resumption,
the names search and the settings files. The whole move on real 1.x databases is tests/test_move_from_1x.py."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tools.install import move as tool
from tools.install.move import MoveError
from tools.install.package import build, canonical

RELEASE = Path(__file__).resolve().parents[1]
OLDER = (RELEASE.parent / '1.0.1-rc.5').resolve()


def tiny_release(folder):
    """A sealed throwaway release (test seal): the smallest package `verify` accepts."""
    (folder / 'engine/appointment_system').mkdir(parents=True)
    (folder / 'engine/appointment_system/application.py').write_text('"""Synthetic."""\n')
    build(folder, release='2.0.0-rc.1', test_copy=True)
    return json.loads((folder / 'release.json').read_text())


class Helpers(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='move-tool-'))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_the_names_search_reports_lines_never_text(self):
        patterns = tool._patterns(['synthetic-team-name'], 'Team@Agency.example.test')
        files = {'a.json': b'{\n "x": "team@agency.example.test"\n}\n', 'b.json': b'Synthetic-Team-Name\nnothing\n',
                 'c.json': b'owner@agency.example.test\n'}
        self.assertEqual(tool.names_search(files, patterns), {'a.json': [2], 'b.json': [1]})
        self.assertEqual(tool._patterns([], ''), [])

    def test_atomic_writes_are_read_back(self):
        path = self.folder / 'file.json'
        tool._write_atomic(path, b'{}\n')
        self.assertEqual(path.read_bytes(), b'{}\n')
        with mock.patch.object(Path, 'read_bytes', return_value=b'other'):
            with self.assertRaisesRegex(MoveError, 'move_write_unverified'):
                tool._write_atomic(path, b'{}\n')

    def test_json_files_are_bounded_and_strict(self):
        path = self.folder / 'x.json'
        path.write_text('{"a": NaN}')
        with self.assertRaisesRegex(MoveError, 'move_file_invalid'):
            tool._read_json(path)
        with self.assertRaisesRegex(MoveError, 'move_file_invalid'):
            tool._read_json(self.folder / 'missing.json')
        path.write_text('{"a": 1}')
        with self.assertRaisesRegex(MoveError, 'move_file_invalid'):
            tool._read_json(path, 3)
        self.assertEqual(tool._read_json(path), {'a': 1})

    def test_the_operator_folder_stays_outside_the_project(self):
        project = self.folder / 'website'
        (project / 'notes').mkdir(parents=True)
        with self.assertRaisesRegex(MoveError, 'inside_project'):
            tool._operator_folder(project / 'notes', project)
        with self.assertRaisesRegex(MoveError, 'inside_project'):
            tool._operator_folder(project, project)
        with self.assertRaisesRegex(MoveError, 'move_operator_folder_invalid'):
            tool._operator_folder(self.folder / 'missing', project)
        (self.folder / 'operator').mkdir()
        self.assertEqual(tool._operator_folder(self.folder / 'operator', project), self.folder / 'operator')

    def test_operation_ids_are_fixed_per_move(self):
        first = tool._operations('7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', ['a', 'b'])
        self.assertEqual(first, tool._operations('7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', ['a', 'b']))
        self.assertEqual(len(set(first.values())), 3)
        self.assertEqual(sorted(first), ['profile:a', 'profile:b', 'settings'])

    def test_the_settings_files_refuse_a_name_and_are_written_once(self):
        project = self.folder / 'website'
        (project / 'appointment-settings').mkdir(parents=True)
        conversion = {'installation_changes': {'committed': {'label': 'Example'}}, 'document': {'version': 3}}
        written = tool._settings(project, conversion, [])
        self.assertEqual(sorted(written), ['appointment-settings/business-settings.json', 'appointment-settings/project.json'])
        self.assertEqual(json.loads((project / 'appointment-settings/project.json').read_text()), {'label': 'Example'})
        self.assertEqual(tool._settings(project, conversion, []), written)
        with self.assertRaisesRegex(MoveError, 'move_names_in_written_files'):
            tool._settings(project, conversion, [re.compile('Example')])
        with self.assertRaisesRegex(MoveError, 'move_settings_missing'):
            tool._settings(self.folder, conversion, [])

    def test_the_automation_files_lose_their_owner_and_repository(self):
        inputs = {'appointment-settings/backup.json': b'{"owner_email": "o@x.test", "repository": "a/b", "cron": "c"}',
                  'appointment-settings/monitor.json': b'{"repository": "a/b", "cron": "d"}'}
        self.assertEqual(tool._automation(inputs), {'backup.json': {'cron': 'c'}, 'monitor.json': {'cron': 'd'}})
        self.assertEqual(tool._automation({}), {})
        for body in (b'not json', b'[]'):
            with self.subTest(body=body), self.assertRaisesRegex(MoveError, 'move_settings_invalid'):
                tool._automation({'appointment-settings/monitor.json': body})
        files = tool.written_files({'installation_changes': {'committed': {}}, 'document': {},
                                    'automation': {'monitor.json': {'cron': 'd'}}})
        self.assertEqual(sorted(files), ['appointment-settings/business-settings.json', 'appointment-settings/monitor.json',
                                         'appointment-settings/project.json'])

    def test_only_the_named_1x_releases_are_accepted(self):
        fake = self.folder / 'old'
        tiny_release(fake)
        with self.assertRaisesRegex(MoveError, 'move_release_not_accepted'):
            tool._old_release(fake)
        value = json.loads((fake / 'release.json').read_text())
        value.update(engine_contract=1, database_contract=1, worker_contract=1,
                     content_digest=next(iter(tool.ACCEPTED)), release=tool.ACCEPTED[next(iter(tool.ACCEPTED))])
        (fake / 'release.json').write_text(json.dumps(value))
        with self.assertRaisesRegex(MoveError, 'move_release_not_accepted'):
            tool._old_release(fake)

    @unittest.skipUnless((OLDER / 'release.json').is_file(), 'The 1.x release beside this one is required.')
    def test_a_sealed_1x_release_is_accepted_and_a_changed_one_refused(self):
        self.assertEqual(tool._old_release(OLDER)['release'], '1.0.1-rc.5')
        copy = self.folder / 'old'
        shutil.copytree(OLDER, copy, ignore=shutil.ignore_patterns('__pycache__'))
        (copy / 'README.md').write_text('changed\n')
        with self.assertRaisesRegex(MoveError, 'move_release_files_differ'):
            tool._old_release(copy)
        (copy / 'README.md').unlink()
        (copy / 'engine' / 'link.py').symlink_to(copy / 'engine' / 'appointment_system' / 'application.py')
        with self.assertRaisesRegex(MoveError, 'move_release_files_differ'):
            tool._old_release(copy)


@unittest.skipUnless((OLDER / 'release.json').is_file(), 'The 1.x release beside this one is required.')
class Swap(unittest.TestCase):
    """Step 3 resumes from each state an interruption can leave."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='move-swap-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        cls.source = cls.folder / 'release'
        cls.release = tiny_release(cls.source)

    def project(self, name):
        root = self.folder / name
        manifest = json.loads((OLDER / 'release.json').read_text())
        for item in list(manifest['files']) + ['release.json']:
            target = root / 'appointment-system' / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(OLDER / item, target)
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        journal = {'move_id': '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a',
                   'rollback': '.appointment-rollbacks/' + manifest['content_digest'] + '-7d1b4a2c'}
        return root, journal

    def test_the_swap_and_its_repeat(self):
        root, journal = self.project('whole')
        self.assertEqual(tool._installed(root, self.release)[0], 'old')
        tool._swap(root, self.source, self.release, journal)
        self.assertEqual(tool._installed(root, self.release)[0], 'new')
        self.assertEqual(tool._old_release(root / journal['rollback'])['release'], '1.0.1-rc.5')
        tool._swap(root, self.source, self.release, journal)
        self.assertEqual(tool._installed(root, self.release)[0], 'new')

    def test_an_interruption_between_the_two_renames_resumes(self):
        root, journal = self.project('between')
        (root / '.appointment-rollbacks').mkdir()
        (root / 'appointment-system').rename(root / journal['rollback'])
        with self.assertRaisesRegex(MoveError, 'move_package_missing'):
            tool._installed(root, self.release)
        tool._swap(root, self.source, self.release, journal)
        self.assertEqual(tool._installed(root, self.release)[0], 'new')

    def test_a_lost_package_and_a_taken_rollback_place_refuse(self):
        root, journal = self.project('lost')
        shutil.rmtree(root / 'appointment-system')
        with self.assertRaisesRegex(MoveError, 'move_package_missing'):
            tool._swap(root, self.source, self.release, journal)
        root, journal = self.project('taken')
        (root / journal['rollback']).mkdir(parents=True)
        with self.assertRaisesRegex(MoveError, 'move_rollback_exists'):
            tool._swap(root, self.source, self.release, journal)
        self.assertEqual(tool._installed(root, self.release)[0], 'old')


class MoveRefusals(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='move-refuse-'))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.source = self.folder / 'release'
        self.release = tiny_release(self.source)
        self.project = self.folder / 'website'
        (self.project / 'appointment-settings').mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.operator = self.folder / 'operator'
        self.operator.mkdir()

    def run_move(self, **changes):
        @contextmanager
        def nothing():
            raise AssertionError('no connection expected')
            yield  # pragma: no cover
        arguments = dict(expected_root=self.project, source=self.source, operator=self.operator,
                         facts=self.folder / 'facts.json', names=[], provider_login='abs_provider',
                         wiring=tool.Wiring(nothing, nothing, None), environment={'BOOKING_TEAM_EMAIL': 'a@b.test'})
        arguments.update(changes)
        return tool.move(self.project, **arguments)

    def test_no_package_a_new_package_and_an_unknown_step(self):
        with self.assertRaisesRegex(MoveError, 'move_package_missing'):
            self.run_move()
        shutil.copytree(self.source, self.project / 'appointment-system')
        with self.assertRaisesRegex(MoveError, 'move_release_not_accepted'):
            self.run_move()
        with self.assertRaisesRegex(MoveError, 'move_step_unknown'):
            self.run_move(stop_after='everything')

    def test_a_journal_for_another_release_refuses(self):
        (self.operator / tool.JOURNAL).write_text(json.dumps({'move': tool.FORMAT, 'to_release': 'a' * 64, 'steps': {}}))
        with self.assertRaisesRegex(MoveError, 'move_journal_differs'):
            self.run_move()
        (self.operator / tool.JOURNAL).write_text(json.dumps({'move': tool.FORMAT, 'steps': {'flown': {}},
                                                              'to_release': self.release['content_digest']}))
        with self.assertRaisesRegex(MoveError, 'move_journal_differs'):
            self.run_move()

    def resumable(self, **changes):
        """A journal whose paths follow the first write's rules (security review L6), with `changes` laid over it."""
        old, move_id = next(iter(tool.ACCEPTED)), '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a'
        journal = {'move': tool.FORMAT, 'move_id': move_id, 'from_release': old,
                   'to_release': self.release['content_digest'], 'project': self.project.name, 'steps': {},
                   'rollback': '.appointment-rollbacks/' + old + '-' + move_id}
        journal.update(changes)
        (self.operator / tool.JOURNAL).write_text(json.dumps(journal))
        return journal

    def test_a_changed_conversion_refuses_to_resume(self):
        # Security review L6: the journal is now a resumable one (its paths are checked before any step), so this
        # test reaches the conversion check it is about.
        (self.operator / 'conversion.json').write_text('{}\n')
        self.resumable(steps={'checked': {'conversion_sha256': 'b' * 64}})
        with self.assertRaisesRegex(MoveError, 'move_conversion_changed'):
            self.run_move()

    def test_a_resumed_journal_s_paths_are_checked_again(self):
        # Security review L6: `rollback` and `move_id` place the swap and its clean-up; a journal that names anything
        # else than its first write would have is refused before any step, and nothing in the project is touched.
        (self.operator / 'conversion.json').write_text('{}\n')
        old, move_id = next(iter(tool.ACCEPTED)), '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a'
        checked = {'checked': {'conversion_sha256': 'b' * 64}}
        for changes in ({'rollback': str(self.folder / 'elsewhere')}, {'rollback': '../outside'},
                        {'rollback': '.appointment-rollbacks/' + old + '-' + move_id + '/..'},
                        {'move_id': '../.git'}, {'move_id': move_id.upper()}, {'move_id': '{' + move_id + '}'},
                        {'move_id': move_id.replace('-', '')}, {'move_id': None}, {'move_id': 7},
                        {'from_release': 'c' * 64, 'rollback': '.appointment-rollbacks/' + 'c' * 64 + '-' + move_id},
                        {'from_release': None}, {'project': 'another-website'}, {'project': None}):
            with self.subTest(changes=changes):
                self.resumable(steps=checked, **changes)
                with self.assertRaisesRegex(MoveError, 'move_journal_differs'):
                    self.run_move()
                # Only the install lock the run takes beside the project's own folders: no rollback or stage folder.
                self.assertLessEqual({path.name for path in self.project.iterdir()},
                                     {'.git', 'appointment-settings', '.appointment-install.lock'})
        self.resumable(steps=checked)
        with self.assertRaisesRegex(MoveError, 'move_conversion_changed'):
            self.run_move()

    def test_a_development_build_and_a_source_inside_the_project_refuse(self):
        from tools.install.package import PackageError
        development = self.folder / 'dev'
        (development / 'engine/appointment_system').mkdir(parents=True)
        (development / 'engine/appointment_system/application.py').write_text('"""Synthetic."""\n')
        build(development, release='2.0.0-dev.1')
        with self.assertRaises(PackageError):
            self.run_move(source=development)
        inside = self.project / 'release'
        shutil.copytree(self.source, inside)
        with self.assertRaisesRegex(MoveError, 'move_source_inside_project'):
            self.run_move(source=inside)

    def test_the_command_prints_one_code(self):
        (self.folder / 'names.json').write_text('"not a list"')
        arguments = [str(self.project), '--expected-root', str(self.project), '--operator-folder', str(self.operator),
                     '--facts', str(self.folder / 'facts.json'), '--names', str(self.folder / 'names.json'),
                     '--provider-login', 'abs_provider']
        with mock.patch('sys.stderr') as error:
            self.assertEqual(tool.main(arguments, {}), 1)
        self.assertIn('move_names_invalid', ''.join(call.args[0] for call in error.write.call_args_list))
        (self.folder / 'names.json').write_text('["synthetic"]')
        with mock.patch('sys.stderr') as error:
            self.assertEqual(tool.main(arguments, {}), 1)
        # Survey review M2 (build map 09, lane M): the start reads the installation itself, so a project without its
        # project file names its own code (it was the loader's generic failure, `move_failed`).
        self.assertIn('move_settings_missing', ''.join(call.args[0] for call in error.write.call_args_list))
        with mock.patch.object(tool, 'declared_installation', side_effect=RuntimeError('anything else')), \
                mock.patch('sys.stderr') as error:
            self.assertEqual(tool.main(arguments, {}), 1)
        self.assertIn('move_failed', ''.join(call.args[0] for call in error.write.call_args_list))

    def test_the_package_backup_runs_inside_the_package_and_refuses_on_failure(self):
        folder = self.folder / 'package'
        folder.mkdir()
        backup = tool.package_backup({'PATH': '/usr/bin:/bin', 'BOOKING_BACKUP_DATABASE_URL': 'x', 'OTHER': 'y'})
        with mock.patch('subprocess.run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout='{"archive": "a.dump.age"}', stderr='')
            self.assertEqual(backup('1.x', folder, self.operator), {'archive': 'a.dump.age'})
            called = run.call_args
            self.assertEqual(called.args[0][-2:], [str(self.operator), '1'])
            self.assertEqual(called.kwargs['cwd'], folder)
            self.assertNotIn('OTHER', called.kwargs['env'])
            self.assertIn('BOOKING_BACKUP_DATABASE_URL', called.kwargs['env'])
            run.return_value = subprocess.CompletedProcess([], 1, stdout='', stderr='secret')
            with self.assertRaisesRegex(MoveError, 'move_backup_failed') as refused:
                backup('2.0', folder, self.operator)
            self.assertEqual(refused.exception.detail, 'backup_child_failed')
            # 2.0.0-rc.2: the package's own code is kept (its last error line); any other text never is.
            run.return_value = subprocess.CompletedProcess(
                [], 1, stdout='', stderr='Traceback secret\n{"code": "backup_restore_failed"}\n')
            with self.assertRaises(MoveError) as refused:
                backup('2.0', folder, self.operator)
            self.assertEqual((str(refused.exception), refused.exception.detail),
                             ('move_backup_failed', 'backup_restore_failed'))
            for stderr in ('{"code": "secret value"}\n', '{"code": "backup_x"}\n{"code": "move_failed"}\n',
                           '{"code": ["backup_restore_failed"]}\n', '["backup_restore_failed"]\n', '', 'backup_restore_failed\n',
                           '{"code": "backup_' + 'a' * 61 + '"}\n', '{"code": "backup_restore_failed\\n"}\n'):
                with self.subTest(stderr=stderr):
                    run.return_value = subprocess.CompletedProcess([], 1, stdout='', stderr=stderr)
                    with self.assertRaises(MoveError) as refused:
                        backup('2.0', folder, self.operator)
                    self.assertEqual(refused.exception.detail, 'backup_child_failed')
            run.return_value = subprocess.CompletedProcess([], 0, stdout='not json', stderr='')
            with self.assertRaises(MoveError) as refused:
                backup('2.0', folder, self.operator)
            self.assertEqual((str(refused.exception), refused.exception.detail), ('move_backup_failed', 'backup_answer_invalid'))

    def test_the_backup_child_prints_only_its_own_code(self):
        # 2.0.0-rc.2: the child's refusal line, run for real. An unloadable project ends with the fixed word; a
        # BackupError with its code; nothing else (an error's text, a traceback, a value) reaches the error stream.
        import sys
        folder = self.folder / 'child'
        (folder / 'package').mkdir(parents=True)
        done = subprocess.run([sys.executable, '-c', tool.BACKUP, str(self.operator), '2'], cwd=folder / 'package',
                              env={'PATH': '/usr/bin:/bin'}, text=True, capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertEqual([json.loads(line) for line in done.stderr.splitlines()], [{'code': 'backup_child_failed'}])
        self.assertEqual(tool._child_code(done.stderr), 'backup_child_failed')
        # A BackupError from the package's own code: its code alone. The package here is a stand-in whose
        # `appointment_system.configuration.load` raises the package's error class with a code, then with a value.
        engine = folder / 'package' / 'appointment_system'
        engine.mkdir()
        (engine / '__init__.py').write_text('')
        for raised, expected in (("BackupError('backup_snapshot_limit')", 'backup_snapshot_limit'),
                                 ("BackupError('postgresql://user:secret@host/db')", 'backup_child_failed'),
                                 ("RuntimeError('backup_snapshot_limit')", 'backup_child_failed')):
            with self.subTest(raised=raised):
                (engine / 'configuration.py').write_text(
                    'class BackupError(Exception):\n    pass\n\ndef installation():\n    return {}\n\n'
                    'def load(path):\n    raise ' + raised + '\n')
                done = subprocess.run([sys.executable, '-c', tool.BACKUP, str(self.operator), '2'],
                                      cwd=folder / 'package', env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(folder / 'package'),
                                                                   'PYTHONDONTWRITEBYTECODE': '1'},
                                      text=True, capture_output=True, timeout=60)
                self.assertEqual((done.returncode, done.stdout), (1, ''))
                self.assertEqual([json.loads(line) for line in done.stderr.splitlines()], [{'code': expected}])
                self.assertNotIn('secret', done.stderr)
        self.assertEqual(tool._child_code('{"code": "backup_snapshot_limit"}'), 'backup_snapshot_limit')

    def test_the_refusal_names_the_backup_s_own_code(self):
        arguments = [str(self.project), '--expected-root', str(self.project), '--operator-folder', str(self.operator),
                     '--facts', str(self.folder / 'facts.json'), '--names', str(self.folder / 'names.json'),
                     '--provider-login', 'abs_provider']
        (self.folder / 'names.json').write_text('["synthetic"]')
        for error, printed in ((MoveError('move_backup_failed', 'backup_restore_failed'),
                                {'status': 'failed', 'code': 'move_backup_failed', 'detail': 'backup_restore_failed'}),
                               (MoveError('move_booking_not_off'), {'status': 'failed', 'code': 'move_booking_not_off'})):
            with self.subTest(code=str(error)), mock.patch.object(tool, 'declared_installation', return_value={}), \
                    mock.patch.object(tool, 'move', side_effect=error), mock.patch('sys.stderr') as stream:
                self.assertEqual(tool.main(arguments, {}), 1)
            self.assertEqual(json.loads(''.join(call.args[0] for call in stream.write.call_args_list).strip()), printed)


class Journal(unittest.TestCase):
    def test_the_record_is_canonical_and_complete(self):
        folder = Path(tempfile.mkdtemp(prefix='move-journal-'))
        self.addCleanup(shutil.rmtree, folder, True)
        journal = {'move': tool.FORMAT, 'steps': {}}
        tool._record(folder, journal, 'checked', {'a': 1})
        self.assertEqual((folder / tool.JOURNAL).read_bytes(), canonical({'move': tool.FORMAT,
                                                                           'steps': {'checked': {'a': 1}}}) + b'\n')
        self.assertEqual(tool._journal(folder)['steps'], {'checked': {'a': 1}})
        self.assertIsNone(tool._journal(folder / 'none') if (folder / 'none').mkdir() is None else None)


if __name__ == '__main__':
    unittest.main()


class Result:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return self.value

    def fetchall(self):
        return self.value or []


class Fake:
    """A scripted connection: the first rule whose text is in the statement answers it."""

    def __init__(self, rules):
        self.rules, self.statements = rules, []

    @contextmanager
    def transaction(self):
        yield

    def execute(self, statement, parameters=None):
        self.statements.append(statement)
        for text, value in self.rules:
            if text in statement:
                return Result(value)
        return Result(None)


FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'conversion' / 'one-provider-meet-five.json'


def rules(saved, stored, **changes):
    found = {'control_product_state': (False, False), 'to_regclass': (True,), 'worker_release': (None, None),
             'EXISTS(SELECT 1 FROM appointment_system.': (False,), 'booking_policies': (saved,),
             'installation WHERE singleton': (stored,), 'GROUP BY 1': [('default', 2)],
             'payment_cases WHERE resolved_at': (1,), 'google_resources r': [('calendar', 'active')],
             'payment_mode END': ('live',)}
    found.update(changes)
    return list(found.items())


@unittest.skipUnless((OLDER / 'release.json').is_file(), 'The 1.x release beside this one is required.')
class FirstSteps(unittest.TestCase):
    """Step 1 and the step-2 re-check against a scripted database."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='move-first-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        cls.source = cls.folder / 'release'
        cls.release = tiny_release(cls.source)
        fixture = json.loads(FIXTURE.read_text())
        from .fixtures import installation
        cls.saved, cls.stored, cls.facts = fixture['saved'], installation(), fixture['facts']

    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix='website-', dir=self.folder))
        manifest = json.loads((OLDER / 'release.json').read_text())
        for item in list(manifest['files']) + ['release.json']:
            target = self.project / 'appointment-system' / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(OLDER / item, target)
        (self.project / 'appointment-settings').mkdir()
        (self.project / 'appointment-settings/project.json').write_text(json.dumps(self.stored))
        (self.project / 'appointment-settings/backup.json').write_text('{"repository": "synthetic-team-name/site"}')
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.operator = Path(tempfile.mkdtemp(prefix='operator-', dir=self.folder))
        (self.operator / 'facts.json').write_text(json.dumps(self.facts))

    def run_move(self, connection, *, team='agency@example.test', stop_after='checked'):
        @contextmanager
        def owner():
            yield connection
        return tool.move(self.project, expected_root=self.project, source=self.source, operator=self.operator,
                         facts=self.operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                         wiring=tool.Wiring(owner, owner, None), environment={'BOOKING_TEAM_EMAIL': team},
                         stop_after=stop_after)

    def test_the_first_step_converts_and_records_and_the_second_rechecks_the_saved_document(self):
        journal = self.run_move(Fake(rules(self.saved, self.stored)))
        self.assertEqual(list(journal['steps']), ['checked'])
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        self.assertEqual(conversion['automation'], {'backup.json': {}})
        self.assertEqual(sorted(conversion['names_in_1x_inputs']), ['appointment-settings/backup.json',
                                                                    'appointment-settings/project.json'])
        self.assertEqual(conversion['report']['counts'], {'upcoming_bookings': {'default': 2}, 'open_reviews': 1,
                                                          'google_resources': {'calendar': 'active'},
                                                          'payment_account': 'adopted_live'})
        changed = dict(self.saved, notice_minutes=self.saved['notice_minutes'] + 5)
        with self.assertRaisesRegex(MoveError, 'move_saved_settings_changed'):
            self.run_move(Fake(rules(changed, self.stored)), stop_after='backed_up')

    def test_booking_on_a_busy_worker_and_a_missing_installation_refuse(self):
        for changes, code in (({'control_product_state': (True, True)}, 'move_booking_not_off'),
                              ({'worker_release': ('run', 'until')}, 'move_worker_busy'),
                              ({'EXISTS(SELECT 1 FROM appointment_system.': (True,)}, 'move_worker_busy'),
                              ({'booking_policies': None}, 'move_installation_missing')):
            with self.subTest(code=code), self.assertRaisesRegex(MoveError, code):
                self.run_move(Fake(rules(self.saved, self.stored, **changes)))
        self.assertFalse((self.operator / tool.JOURNAL).exists())

    def test_the_team_address_must_be_the_stored_one(self):
        with self.assertRaisesRegex(MoveError, 'move_team_email_differs'):
            self.run_move(Fake(rules(self.saved, self.stored)), team='other@example.test')

    def test_a_refused_conversion_lists_its_problems_beside_the_journal(self):
        (self.operator / 'facts.json').write_text(json.dumps({k: v for k, v in self.facts.items() if k != 'offer_word'}))
        with self.assertRaisesRegex(MoveError, 'move_conversion_refused'):
            self.run_move(Fake(rules(self.saved, self.stored)))
        self.assertIn('facts.offer_word is missing.', json.loads((self.operator / 'move-refusal.json').read_text())['problems'])
        with self.assertRaisesRegex(MoveError, 'move_conversion_refused'):
            self.run_move(Fake(rules(dict(self.saved, version=3), self.stored)))

    def test_a_name_in_a_file_to_write_refuses(self):
        stored = dict(self.stored, label='Synthetic-Team-Name Practice')
        with self.assertRaisesRegex(MoveError, 'move_names_in_written_files'):
            self.run_move(Fake(rules(self.saved, stored)))

    def test_a_replacement_the_database_would_refuse_stops_at_the_first_step(self):
        with mock.patch('appointment_system.settings_legacy.installation_replacement',
                        return_value='calendar mappings must match existing resources and preserve saved owners'):
            with self.assertRaisesRegex(MoveError, 'move_calendars_changed'):
                self.run_move(Fake(rules(self.saved, self.stored)))
        with mock.patch('appointment_system.settings_legacy.installation_replacement', return_value='unknown'):
            with self.assertRaisesRegex(MoveError, 'move_installation_invalid'):
                self.run_move(Fake(rules(self.saved, self.stored)))
        self.assertFalse((self.operator / 'conversion.json').exists())

    def test_the_start_reads_the_installation_alone_never_the_1x_document(self):
        """Survey review M2 (build map 09): the command's start parses only `project.json`'s installation; the sibling
        business-settings.json is still the 1.x document on a first run, and 2.0's engine neither parses nor configures
        it. The 1.x document is read only from the database, through the converter."""
        settings = self.project / 'appointment-settings'
        (settings / 'business-settings.json').write_text(json.dumps(self.saved))
        refused = AssertionError('the engine read the 1.x document')
        with mock.patch('appointment_system.settings.BusinessSettings.parse', side_effect=refused), \
                mock.patch('appointment_system.configuration.configure', side_effect=refused):
            declared = tool.declared_installation(self.project, {'BOOKING_TEAM_EMAIL': 'agency@example.test'})
            self.assertEqual((declared['installation_id'], declared['database_targets']),
                             (self.stored['installation_id'], self.stored['database_targets']))
            names = self.operator / 'names.json'
            names.write_text('["synthetic-team-name"]')
            arguments = [str(self.project), '--expected-root', str(self.project), '--operator-folder', str(self.operator),
                         '--facts', str(self.operator / 'facts.json'), '--names', str(names), '--provider-login',
                         'abs_provider', '--stop-after', 'checked']
            with mock.patch.object(tool, 'move', return_value={'steps': {'checked': {}}}) as moved, \
                    mock.patch('sys.stdout') as printed:
                self.assertEqual(tool.main(arguments, {'BOOKING_TEAM_EMAIL': 'agency@example.test'}), 0)
        self.assertEqual(moved.call_args.kwargs['stop_after'], 'checked')
        self.assertIn('"move": "stopped"', ''.join(call.args[0] for call in printed.write.call_args_list))
        # The team's address differing from the file's, a file that is not an installation, a missing or linked file.
        with self.assertRaisesRegex(MoveError, 'move_settings_invalid'):
            tool.declared_installation(self.project, {'BOOKING_TEAM_EMAIL': 'other@example.test'})
        (settings / 'project.json').write_text('{"version": 1}')
        with self.assertRaisesRegex(MoveError, 'move_settings_invalid'):
            tool.declared_installation(self.project, {})
        (settings / 'project.json').unlink()
        with self.assertRaisesRegex(MoveError, 'move_settings_missing'):
            tool.declared_installation(self.project, {})
        (settings / 'project.json').symlink_to(settings / 'business-settings.json')
        with self.assertRaisesRegex(MoveError, 'move_settings_missing'):
            tool.declared_installation(self.project, {})

    def test_a_read_certainly_over_its_limit_stops_at_the_first_step(self):
        """069 and read_budget (build map 7.1): the converted document's read would certainly pass 120,000 bytes."""
        with mock.patch('appointment_system.read_budget.lower_bound', return_value=120_001) as bound:
            with self.assertRaisesRegex(MoveError, 'move_read_too_large'):
                self.run_move(Fake(rules(self.saved, self.stored)))
        self.assertEqual(bound.call_args.args[0]['version'], 3)
        self.assertFalse((self.operator / 'conversion.json').exists())
        with mock.patch('appointment_system.read_budget.lower_bound', return_value=120_000):
            self.assertEqual(list(self.run_move(Fake(rules(self.saved, self.stored)))['steps']), ['checked'])

    def test_a_database_without_the_grants_table_counts_its_resources_as_legacy(self):
        connection = Fake(rules(self.saved, self.stored, **{"to_regclass": (False,), 'google_resources r': [('calendar', 'legacy')]}))
        self.assertEqual(tool._counts(connection, ['default']), {'upcoming_bookings': {'default': 2}, 'open_reviews': 0,
                                                                 'google_resources': {}, 'payment_account': 'adopted_live'})


WRITES = ('INSERT ', 'UPDATE ', 'DELETE ', 'configure_', 'operator_', 'provision_', 'ALTER ', 'CREATE ', 'DROP ')


@unittest.skipUnless((OLDER / 'release.json').is_file(), 'The 1.x release beside this one is required.')
class AccountToAdopt(unittest.TestCase):
    """2.0.0-rc.2 (RD-180, RD-88): a converted website whose kept online route has no 1.x payment account to adopt is
    refused at step 1, read-only, with its own code; step 6 refused it only after step 5's migrations
    (`operator_adopt_site_account`: `invalid_account`), as the clinic's rehearsal B found on 18 Dec 2026."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='move-account-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        cls.source = cls.folder / 'release'
        cls.release = tiny_release(cls.source)
        cls.clinic = json.loads((FIXTURE.parent / 'clinic.json').read_text())
        cls.single = json.loads(FIXTURE.read_text())
        from .fixtures import installation
        cls.single['installation'] = installation()

    def project(self, fixture):
        project = Path(tempfile.mkdtemp(prefix='website-', dir=self.folder))
        manifest = json.loads((OLDER / 'release.json').read_text())
        for item in list(manifest['files']) + ['release.json']:
            target = project / 'appointment-system' / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(OLDER / item, target)
        (project / 'appointment-settings').mkdir()
        (project / 'appointment-settings/project.json').write_text(json.dumps(fixture['installation']))
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        operator = Path(tempfile.mkdtemp(prefix='operator-', dir=self.folder))
        (operator / 'facts.json').write_text(json.dumps(fixture['facts']))
        return project, operator

    def run_move(self, fixture, saved, account):
        project, operator = self.project(fixture)
        upcoming = [(provider, count) for provider, count in fixture['counts']['upcoming_bookings'].items()]
        google = sorted(fixture['counts']['google_resources'].items())
        connection = Fake(rules(saved, fixture['installation'], **{'GROUP BY 1': upcoming, 'google_resources r': google,
                                                                    'payment_cases WHERE resolved_at': (0,),
                                                                    'payment_mode END': (account,)}))

        @contextmanager
        def owner():
            yield connection
        team = fixture['installation']['owners']['agency_email']
        try:
            return tool.move(project, expected_root=project, source=self.source, operator=operator,
                             facts=operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                             wiring=tool.Wiring(owner, owner, None), environment={'BOOKING_TEAM_EMAIL': team},
                             stop_after='checked'), operator, connection
        except MoveError as error:
            error.operator, error.connection = operator, connection
            raise

    def refused(self, fixture, saved):
        with self.assertRaisesRegex(MoveError, '^move_payment_account_missing$') as refused:
            self.run_move(fixture, saved, None)
        operator, connection = refused.exception.operator, refused.exception.connection
        self.assertFalse((operator / 'conversion.json').exists())
        self.assertFalse((operator / tool.JOURNAL).exists())
        self.assertFalse([s for s in connection.statements if any(word in s for word in WRITES)])
        self.assertEqual(sorted(path.name for path in operator.iterdir()), ['facts.json', 'move-refusal.json'])
        problems = json.loads((operator / 'move-refusal.json').read_text())['problems']
        self.assertEqual(len(problems), 1)
        return problems[0]

    def test_a_version_2_website_offering_online_with_no_account_is_refused_at_step_1(self):
        saved = self.clinic['saved']
        self.assertEqual((saved['version'], saved['payment_methods']), (2, ['online', 'at_clinic']))
        problem = self.refused(self.clinic, saved)
        self.assertIn('no payment account to adopt', problem)
        self.assertIn('the website (one account for every provider)', problem)

    def test_a_version_1_website_with_no_account_is_refused_at_step_1_too(self):
        # Version 1 knows one route only (online), so step 6 would adopt for its provider and fail the same way.
        problem = self.refused(self.single, self.single['saved'])
        self.assertIn('online payment route for default,', problem)

    def test_pay_at_the_clinic_only_or_an_account_to_adopt_moves_on(self):
        at_clinic = dict(self.clinic['saved'], payment_methods=['at_clinic'])
        journal, operator, _ = self.run_move(self.clinic, at_clinic, None)
        self.assertEqual(list(journal['steps']), ['checked'])
        conversion = json.loads((operator / 'conversion.json').read_text())
        self.assertEqual(tool._adopt(conversion), [])
        self.assertFalse((operator / 'move-refusal.json').exists())
        for fixture in (self.clinic, self.single):
            with self.subTest(version=fixture['saved']['version']):
                journal, operator, _ = self.run_move(fixture, fixture['saved'], 'test')
                self.assertEqual(list(journal['steps']), ['checked'])
                conversion = json.loads((operator / 'conversion.json').read_text())
                self.assertEqual(conversion['report']['counts']['payment_account'], 'adopted_test')
                self.assertTrue(tool._adopt(conversion))


class StepSix(unittest.TestCase):
    """Step 6: the worker bound on the owner login; the replacement and the saves in one maintenance transaction."""
    conversion = {'document': {'providers': [{'id': 'default', 'payment': {'online': True}}]},
                  'profiles': {'default': {}}, 'pack': {'digest': 'd'}, 'stored_before': {'a': 1}, 'stored_after': {'a': 2}}

    def test_the_worker_is_bound_once(self):
        connection = Fake([('release_digest FROM', ('e' * 64,))])
        self.assertEqual(tool._bind_worker(connection, 'f' * 64), 'bound')
        self.assertTrue(any('configure_worker_release' in s for s in connection.statements))
        connection = Fake([('release_digest FROM', ('f' * 64,))])
        self.assertEqual(tool._bind_worker(connection, 'f' * 64), 'existing')
        self.assertFalse(any('configure_worker_release' in s for s in connection.statements))

    def test_the_replacement_comes_first_in_the_one_transaction(self):
        connection = Fake([('operator_replace_installation', ({'installation_id': 'x', 'replaced': True},)),
                           ('operator_number_open_bookings', ({'numbered': 2},)), ('operator_', ({'saved': True},))])
        answer = tool._convert(connection, self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', ['default'])
        self.assertEqual((answer['installation'], answer['numbered']), ('replaced', 2))
        self.assertIn('operator_replace_installation', connection.statements[0])
        # 069 (build map 7.2): the numbering is the transaction's last statement, after the adoptions.
        self.assertEqual([s.split('(')[0].split('.')[-1] for s in connection.statements],
                         ['operator_replace_installation', 'operator_save_settings', 'operator_save_profile',
                          'operator_save_pack', 'operator_adopt_site_account', 'operator_number_open_bookings'])
        self.assertIn('numbers', answer['saved'])
        self.assertFalse(any('UPDATE appointment_system.installation' in s for s in connection.statements))
        again = Fake([('operator_replace_installation', ({'installation_id': 'x', 'replaced': False},)),
                      ('operator_number_open_bookings', ({'numbered': 0},)), ('operator_', ({'saved': True},))])
        self.assertEqual(tool._convert(again, self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', [])['installation'],
                         'existing')

    def test_the_database_s_refusals_become_the_move_s_codes(self):
        import psycopg

        class Error(psycopg.Error):
            def __init__(self, message):
                super().__init__(message)
                self._message = message

            @property
            def diag(self):
                return type('Diag', (), {'message_primary': self._message})()

        class Refusing(Fake):
            def __init__(self, message):
                super().__init__([])
                self.message = message

            def execute(self, statement, parameters=None):
                raise Error(self.message)
        for message, code in sorted(tool.REPLACEMENT.items()):
            with self.subTest(code=code), self.assertRaisesRegex(MoveError, code):
                tool._convert(Refusing(message), self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', [])
        with self.assertRaises(psycopg.Error):
            tool._convert(Refusing('something else'), self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', [])

        class RefusingSaves(Fake):
            """The replacement passes; a save (the settings, or a profile) is refused."""
            def __init__(self, message, statement):
                super().__init__([('operator_replace_installation', ({'replaced': True},)), ('operator_', ({'saved': True},))])
                self.message, self.statement = message, statement

            def execute(self, statement, parameters=None):
                if self.statement in statement:
                    raise Error(self.message)
                return super().execute(statement, parameters)
        for statement in ('operator_save_settings', 'operator_save_profile'):
            for message, code in sorted(tool.SAVES.items()):
                with self.subTest(statement=statement, code=code), self.assertRaisesRegex(MoveError, code):
                    tool._convert(RefusingSaves(message, statement), self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', [])
            with self.subTest(statement=statement), self.assertRaises(psycopg.Error):
                tool._convert(RefusingSaves('something else', statement), self.conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', [])

    def test_a_step_6_resumed_after_its_commit_records_the_numbered_bookings(self):
        connection = Fake([('release_digest FROM', ('f' * 64,)), ('current_business', (self.conversion['document'],)),
                           ('booking_number IS NOT NULL', (2,))])

        @contextmanager
        def owner():
            yield connection
        answer = tool._step('converted', None, None, {'content_digest': 'f' * 64}, None, {'move_id': 'm'}, self.conversion,
                            None, tool.Wiring(owner, None, None))
        self.assertEqual(answer, {'worker': 'existing', 'settings': 'existing', 'numbered': 2})
        self.assertFalse(any('operator_' in statement for statement in connection.statements))

    def test_the_declared_login_comes_from_the_installation_read_at_the_start(self):
        target = {'host': 'db.example.test'}
        with mock.patch('psycopg.connect') as connect, \
                mock.patch('appointment_system.connection.judged_config', return_value={}) as judged:
            connect.return_value.__enter__.return_value = 'connection'
            with tool._connection({'database_targets': {'migration': target}}, 'postgresql://x',
                                  'migration') as connection:
                self.assertEqual(connection, 'connection')
        judged.assert_called_once_with('postgresql://x', target, purpose='migration')
        self.assertEqual((connect.call_args.kwargs['sslmode'], connect.call_args.kwargs['channel_binding']),
                         ('verify-full', 'require'))

    def test_the_declared_login_connects_with_no_installation_bound_to_the_process(self):
        # 2.0.0-rc.2 (the first live move, 18 Dec 2026): the move binds no installation (its business document is still 1.x's),
        # so judging the login against the process's installation refused every real run at step 1 (move_failed).
        target = {'host': 'ep-synthetic.example.test', 'database': 'neondb', 'role': 'migration_login', 'port': 5432,
                  'pooling': False}
        address = ('host=ep-synthetic.example.test port=5432 dbname=neondb user=migration_login password=synthetic '
                   'sslmode=verify-full channel_binding=require')
        from appointment_system import configuration
        from appointment_system.connection import StorageUnavailable
        with mock.patch.object(configuration, '_profile', None), mock.patch('psycopg.connect') as connect:
            with self.assertRaises(Exception):
                configuration.installation()
            connect.return_value.__enter__.return_value = 'connection'
            with tool._connection({'database_targets': {'migration': target}}, address, 'migration') as connection:
                self.assertEqual(connection, 'connection')
        self.assertEqual((connect.call_args.kwargs['host'], connect.call_args.kwargs['user'],
                          connect.call_args.kwargs['dbname'], connect.call_args.kwargs['autocommit']),
                         ('ep-synthetic.example.test', 'migration_login', 'neondb', True))
        # Every rule still holds against the declared target: another host, database, login, port, a pooled address
        # for the owner's work, a missing password, a weaker TLS mode; each refused before any connection.
        for wrong in (dict(target, host='other.example.test'), dict(target, database='other'), dict(target, role='other'),
                      dict(target, port=6543), dict(target, pooling=True), {k: v for k, v in target.items() if k != 'port'}):
            with self.subTest(target=wrong), mock.patch.object(configuration, '_profile', None), \
                    mock.patch('psycopg.connect') as connect:
                with self.assertRaises(StorageUnavailable):
                    with tool._connection({'database_targets': {'migration': wrong}}, address, 'migration'):
                        pass
                connect.assert_not_called()
        for wrong in (address.replace(' password=synthetic', ''), address.replace('verify-full', 'prefer'),
                      address + ' options=-csearch_path=x', ''):
            with self.subTest(address=wrong), mock.patch.object(configuration, '_profile', None), \
                    mock.patch('psycopg.connect') as connect:
                with self.assertRaises(StorageUnavailable):
                    with tool._connection({'database_targets': {'migration': target}}, wrong, 'migration'):
                        pass
                connect.assert_not_called()

    def test_the_numbered_bookings_are_counted_once_step_6_has_committed(self):
        connection = Fake([('booking_number IS NOT NULL', (3,))])
        self.assertEqual(tool._numbered(connection), 3)
        self.assertIn("settings_version' IS DISTINCT FROM '3'", connection.statements[0])


class UnsafeFiles(unittest.TestCase):
    def test_a_linked_settings_file_and_a_linked_rollback_folder_refuse(self):
        folder = Path(tempfile.mkdtemp(prefix='move-unsafe-'))
        self.addCleanup(shutil.rmtree, folder, True)
        project = folder / 'website'
        (project / 'appointment-settings').mkdir(parents=True)
        (folder / 'elsewhere.json').write_text('{}')
        (project / 'appointment-settings/project.json').symlink_to(folder / 'elsewhere.json')
        conversion = {'installation_changes': {'committed': {}}, 'document': {}}
        with self.assertRaisesRegex(MoveError, 'move_settings_unsafe'):
            tool._settings(project, conversion, [])
        (folder / 'away').mkdir()
        (project / '.appointment-rollbacks').symlink_to(folder / 'away', target_is_directory=True)
        with self.assertRaisesRegex(MoveError, 'move_rollback_unsafe'):
            tool._swap(project, folder, {}, {'rollback': '.appointment-rollbacks/x', 'move_id': 'y' * 8})
