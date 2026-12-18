"""Tests owed by the booking panel register (BP F3, F4, F5; chunk 03, lane T2), as they stand since 2.0.0-rc.2. No
database, no connection.

D-116's rule 2 (one named installation's development build accepted by the set-up tools and the installer) was removed
in 2.0.0-rc.2 with its module (RD-72); its value is refused wherever it is present. F3: `tools/setup.py` — every action
answers `setup_development_hosting_refused` for every form of the value, before any verify or connection, and keeps the
strict check without it. F4: the package's `install()` — the value refused before anything is read or written, the
identity checked first, a development build never installed. F5: every other caller of `verify()` /
`contained_release()` (worker, monitor, `migrate`, `tools/payments.py`, `tools/messages.py`, `tools/privacy.py`, the
plug tool, the projection set-up, the automation monitor, trigger and backup) refuses a development build with the
value present and never connects; `verify()` itself is unchanged. Every identity, host and value is invented.
"""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from appointment_system import runtime, site_purge
from tools.install import package
from tools.install.package import PackageError, build, install, verify
from .fixtures import installation
from .format_3_twin import business_3
from .test_owed_panel_development_hosting import FORMS, HOST, NAME, Layout, facts

RELEASE = Path(__file__).resolve().parents[1]
URL = 'postgresql://abs_owner@' + HOST + ':5432/postgres'


def value(**changes):
    document = {'installation_id': installation()['installation_id'], 'origin': installation()['origin'],
                'database_host': HOST, 'until': 'sealed-release'}
    document.update(changes)
    return json.dumps(document)


def development_release(root):
    """Whether the copy's own manifest names a development build (anything unreadable counts as sealed)."""
    try:
        name = json.loads((Path(root) / 'release.json').read_text()).get('release')
    except (OSError, ValueError, AttributeError):
        return False
    return type(name) is str and re.fullmatch(package.DEVELOPMENT, name) is not None


class Reached(Exception):
    """The tool got as far as opening its database connection."""


def strict_verify(calls):
    def verify_double(root, *, development=False):
        calls.append((root, development))
        if not development and development_release(root):
            raise PackageError('Development builds are never installed, hosted or run against a real database.')
        return {'content_digest': 'e' * 64}
    return verify_double


class SetupRefusesTheValue(unittest.TestCase):
    """F3: `tools/setup.py main`, each action, with the copy's root moved to a project folder."""

    ACTIONS = ('install-schema', 'initialize', 'register-logins', 'enroll-company', 'bind-worker')

    def setUp(self):
        from tools import setup
        self.setup = setup
        self.layout = Layout(self)
        self.verified, self.connections = [], []
        self.document = facts()
        profile = mock.Mock()
        profile.installation.document = self.document

        @contextmanager
        def migration_connection(url, installation_value):
            self.connections.append(url)
            raise Reached()
            yield

        for target, replacement in (('appointment_system.runtime._package_root', lambda: self.layout.root),
                                    ('tools.install.package.verify', strict_verify(self.verified)),
                                    ('appointment_system.configuration.load', mock.Mock(return_value=profile)),
                                    ('tools.install.connections.migration_connection', migration_connection)):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        runtime.contained_release.cache_clear()
        self.addCleanup(runtime.contained_release.cache_clear)
        self.addCleanup(site_purge.configure, {})

    def main(self, action, environment):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.setup.main([action], environment=environment)
        return code, out.getvalue(), err.getvalue()

    def refused(self, action, environment, expected):
        code, out, err = self.main(action, environment)
        self.assertEqual((code, out), (1, ''))
        self.assertEqual(err.splitlines(), [json.dumps({'status': 'failed', 'code': expected})])
        for leaked in (HOST, 'abs_owner', installation()['installation_id'], 'other.example.test'):
            self.assertNotIn(leaked, err)

    def test_without_the_value_each_action_keeps_the_strict_check(self):
        for release, reached in (('2.0.0-dev.4', False), ('2.0.0-rc.3', True)):
            for action in self.ACTIONS:
                with self.subTest(release=release, action=action):
                    self.layout.release(release)
                    self.verified.clear(), self.connections.clear()
                    runtime.contained_release.cache_clear()
                    self.refused(action, {'BOOKING_MIGRATION_DATABASE_URL': URL}, 'setup_failed')
                    self.assertEqual(self.verified, [(self.layout.root, False)])
                    # A sealed copy goes on to its connection; a development build is refused by the strict check.
                    self.assertEqual(self.connections, [URL] if reached else [])

    def test_every_form_of_the_value_is_refused_before_any_verify_or_connection(self):
        cases = dict({name: {NAME: item, 'BOOKING_MIGRATION_DATABASE_URL': URL} for name, item in FORMS.items()},
                     **{'another host': {NAME: value(), 'BOOKING_MIGRATION_DATABASE_URL':
                                         'postgresql://abs_owner@other.example.test/postgres'},
                        'no address': {NAME: value()},
                        'another origin': {NAME: value(origin='https://other.example.test'),
                                           'BOOKING_MIGRATION_DATABASE_URL': URL}})
        for action in self.ACTIONS:
            for release in ('2.0.0-dev.4', '2.0.0-rc.3'):
                for name, environment in cases.items():
                    with self.subTest(action=action, release=release, case=name):
                        self.layout.release(release)
                        self.refused(action, environment, 'setup_development_hosting_refused')
        self.assertEqual((self.verified, self.connections), ([], []))

    def test_the_value_is_read_from_the_process_environment_only_when_none_is_given(self):
        with mock.patch.dict(os.environ, {NAME: value(), 'BOOKING_MIGRATION_DATABASE_URL': URL}):
            self.refused('initialize', None, 'setup_development_hosting_refused')
            self.assertEqual((self.verified, self.connections), ([], []))
            self.refused('initialize', {'BOOKING_MIGRATION_DATABASE_URL': URL}, 'setup_failed')
            self.assertEqual(self.verified, [(self.layout.root, False)])


class PackageRefusesTheValue(unittest.TestCase):
    """F4: `install()` on a real (small) development build and a real Git target."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='owed-panel-install-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / 'master'
        (self.source / 'engine/appointment_system').mkdir(parents=True)
        (self.source / 'engine/appointment_system/application.py').write_text('VALUE=1\n')
        (self.source / 'requirements.txt').write_text('fastapi==0.142.2\n')
        self.release = build(self.source, release='2.0.0-dev.1')
        self.target = self.root / 'client'
        self.target.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.target)], check=True, timeout=30)
        settings = self.target / 'appointment-settings'
        settings.mkdir()
        (settings / 'project.json').write_text(json.dumps(installation()))
        # Chunk 03 (plan section 8.1, J10): the engine reads a format 3 document only, so the installed copy is given one.
        (settings / 'business-settings.json').write_text(json.dumps(business_3()))
        self.identity = dict(expected_root=self.target, installation_id=installation()['installation_id'],
                             project_id=installation()['project_id'])
        self.value = value(database_host='localhost')

    def install(self, environment, **changes):
        return install(self.source, self.target, **(self.identity | changes), environment=environment)

    def installed(self):
        return (self.target / 'appointment-system').exists()

    def test_the_value_is_refused_for_the_installation_it_names_and_nothing_is_verified_or_written(self):
        with mock.patch.object(package, 'verify', side_effect=AssertionError('verified')), \
                mock.patch('psycopg.connect', side_effect=AssertionError('the installer opens no connection')):
            for environment in ({NAME: self.value}, {NAME: self.value, 'UNRELATED': 'x'}):
                for changes in ({}, {'upgrade': True}):
                    with self.subTest(environment=sorted(environment), changes=changes), \
                            self.assertRaisesRegex(PackageError, 'sealed release refuses development hosting'):
                        self.install(environment, **changes)
        self.assertFalse(self.installed())
        self.assertFalse((self.target / package.INTENT).exists())

    def test_without_the_value_the_development_build_is_refused(self):
        for environment in ({}, {'UNRELATED': 'x'}):
            with self.subTest(environment=environment), self.assertRaisesRegex(PackageError, 'Development builds'):
                self.install(environment)
        self.assertFalse(self.installed())

    def test_the_value_is_taken_from_the_process_environment_only_when_none_is_given(self):
        with mock.patch.dict(os.environ, {NAME: self.value}):
            with self.assertRaisesRegex(PackageError, 'Development builds'):
                self.install({})
            with self.assertRaisesRegex(PackageError, 'sealed release'):
                self.install(None)
            self.assertFalse(self.installed())

    def test_every_form_of_the_value_is_refused_before_anything_is_written(self):
        other = '00000000-0000-4000-8000-000000000021'
        cases = dict({name: ({NAME: item}, {}) for name, item in FORMS.items()},
                     **{'another installation id given to the installer': ({NAME: self.value}, {'installation_id': other}),
                        'another host': ({NAME: value()}, {})})
        for name, (environment, changes) in cases.items():
            with self.subTest(case=name), self.assertRaisesRegex(PackageError, 'sealed release'):
                self.install(environment, **changes)
        self.assertFalse(self.installed())
        self.assertFalse((self.target / package.INTENT).exists())

    def test_a_sealed_source_refuses_the_value(self):
        build(self.source, release='2.0.0-rc.1', test_copy=True)
        with self.assertRaisesRegex(PackageError, 'sealed release refuses development hosting'):
            self.install({NAME: self.value})
        self.assertFalse(self.installed())
        # Without the value the sealed copy installs as before.
        self.assertEqual(self.install({})['status'], 'installed')

    def test_an_invalid_identity_is_refused_before_the_value_is_read(self):
        with mock.patch.object(package, 'refuse_development_hosting', side_effect=AssertionError('read too early')):
            for changes in ({'installation_id': 'not-a-uuid'}, {'project_id': 'Bad Project'},
                            {'installation_id': '00000000-0000-0000-0000-000000000000'}):
                with self.subTest(changes=changes), self.assertRaisesRegex(PackageError, 'Explicit project identity'):
                    self.install({NAME: self.value}, **changes)

    def test_a_refusal_names_no_value_host_or_identity(self):
        secret = value(origin='https://secret-origin.example.test', database_host='secret-host.example.test')
        with self.assertRaises(PackageError) as caught:
            self.install({NAME: secret})
        text = str(caught.exception)
        for leaked in ('secret', installation()['installation_id'], 'localhost'):
            self.assertNotIn(leaked, text)


class OtherCallersRefuse(unittest.TestCase):
    """F5: with the value present and naming this installation, every other caller still refuses the development
    build this release is, and never connects."""

    def setUp(self):
        self.assertTrue(development_release(RELEASE), 'this suite runs from a development build')
        self.connections = []

        def blocked(*arguments, **keywords):
            self.connections.append(arguments)
            raise AssertionError('connection attempted')

        for target in ('psycopg.connect', 'socket.create_connection'):
            patcher = mock.patch(target, blocked)
            patcher.start()
            self.addCleanup(patcher.stop)

        @contextmanager
        def migration_connection(*arguments):
            self.connections.append(arguments)
            raise AssertionError('connection attempted')
            yield

        patcher = mock.patch('tools.install.connections.migration_connection', migration_connection)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.environment = {NAME: value(), 'VERCEL': '1', 'VERCEL_ENV': 'production',
                            'BOOKING_MIGRATION_DATABASE_URL': URL, 'BOOKING_MAINTENANCE_DATABASE_URL': URL,
                            'BOOKING_PROFILE': '{}'}
        patcher = mock.patch.dict(os.environ, self.environment)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Every refusal of the contained copy is watched: it must be the strict development refusal.
        self.refusals = []
        original = runtime.contained_release

        def watched():
            try:
                return original()
            except Exception as error:
                self.refusals.append(str(error))
                raise

        watched.cache_clear = original.cache_clear
        original.cache_clear()
        self.addCleanup(original.cache_clear)
        patcher = mock.patch.object(runtime, 'contained_release', watched)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(site_purge.configure, {})

    def quiet(self, call):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            try:
                result = call()
            except SystemExit as exit:
                result = exit
        return result, out.getvalue() + err.getvalue()

    def assert_refused(self, name, call):
        self.refusals.clear()
        try:
            result, output = self.quiet(call)
        except PackageError:
            result, output = 'raised', ''
        self.assertNotIn(result, (0, None), name)
        self.assertEqual(self.refusals, ['Development builds are never installed, hosted or run against a real database.'], name)
        self.assertEqual(self.connections, [], name)
        for leaked in (HOST, 'abs_owner', value()):
            self.assertNotIn(leaked, output, name)

    def test_the_team_tools_refuse_through_the_strict_check(self):
        # Chunk 03 (MR-13): `tools/handover.py` left 2.0 with the hand-over tools, so its case left with it; every kept
        # tool that opens the migration login is still here.
        from tools import initialize_projection, messages, payments, plug, privacy
        cases = {'payments': lambda: payments.main(['state', '--provider', 'asha'], environment=dict(self.environment)),
                 'messages connection': lambda: messages.main(['check', '--channel', 'whatsapp'], environment=dict(self.environment)),
                 # The pack steps' one owner transaction (`_pack_call`), reached after a pack file is read.
                 'messages pack': lambda: messages._pack_call(mock.Mock(step='ids'), dict(self.environment),
                                                              mock.Mock(side_effect=AssertionError('no work'))),
                 'privacy': lambda: privacy.main(['state'], environment=dict(self.environment)),
                 'plug': lambda: plug.main(['status'], environment=dict(self.environment)),
                 'projection set-up': lambda: initialize_projection.main(['--operation', '00000000-0000-4000-8000-000000000031'],
                                                                         environment=dict(self.environment))}
        for name, call in cases.items():
            with self.subTest(tool=name):
                self.assert_refused(name, call)

    def test_the_migration_command_refuses_before_any_connection(self):
        from appointment_system import migrate
        self.refusals.clear()
        result, output = self.quiet(migrate.main)
        self.assertIsInstance(result, SystemExit)
        self.assertIn('Schema installation failed', str(result))
        self.assertEqual(self.refusals, ['Development builds are never installed, hosted or run against a real database.'])
        self.assertEqual(self.connections, [])

    def test_verify_itself_is_unchanged_by_the_value(self):
        with self.assertRaisesRegex(PackageError, 'Development builds'):
            verify(RELEASE)
        self.assertEqual(verify.__kwdefaults__, {'development': False})

    def test_the_automation_steps_refuse(self):
        from tools.automation import backup, monitor, trigger
        from appointment_system.backup.protocol import BackupError
        # The repository steps refuse any private BOOKING_ value outright, this one included.
        with self.assertRaisesRegex(Exception, 'monitor_private_authority_rejected'):
            monitor.run(dict(self.environment))
        with self.assertRaisesRegex(BackupError, 'backup_trigger_private_authority_rejected'):
            trigger.main({NAME: value(), 'BOOKING_PROFILE': '{}'})
        # Their own `verify(ROOT)` is the strict check even with the value in the process environment.
        self.assertEqual(Path(monitor.ROOT), RELEASE)
        self.assertEqual(Path(trigger.ROOT), RELEASE)
        self.assertEqual(Path(backup.ROOT), RELEASE)
        with mock.patch.object(backup, 'settings', return_value=('keys', 'keys')), \
                self.assertRaisesRegex(PackageError, 'Development builds'):
            backup.main(['export'], source={'BOOKING_PROFILE': '{}', NAME: value()})
        self.assertEqual(self.connections, [])


class InstallToolsRefuse(unittest.TestCase):
    """F5 for the installer's own preparation steps: the worker and the monitor stay strict with the value set."""

    def test_worker_and_monitor_preparation_refuse_a_development_copy_with_the_value_present(self):
        from tools.install import monitor, worker
        layout = PackageRefusesTheValue('test_without_the_value_the_development_build_is_refused')
        layout.setUp()
        self.addCleanup(layout.doCleanups)
        build(layout.source, release='2.0.0-rc.1', test_copy=True)
        layout.install({})
        build(layout.target / 'appointment-system', release='2.0.0-dev.1')
        production = installation()
        production['environment'] = 'production'
        (layout.target / 'appointment-settings/project.json').write_text(json.dumps(production))
        config = layout.target / 'wrangler.json'
        config.write_text('{}')
        with mock.patch.dict(os.environ, {NAME: layout.value}):
            with self.assertRaisesRegex(PackageError, 'Development builds'):
                monitor.prepare(layout.target, expected_root=layout.target, repository='example-owner/example-site')
            with self.assertRaisesRegex(PackageError, 'Development builds'):
                worker.prepare(layout.target, config, expected_root=layout.target,
                               expected_digest=hashlib.sha256(b'{}').hexdigest())
        self.assertEqual(config.read_text(), '{}')


if __name__ == '__main__':
    unittest.main()
