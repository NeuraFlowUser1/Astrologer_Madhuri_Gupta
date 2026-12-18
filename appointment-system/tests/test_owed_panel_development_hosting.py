"""Tests owed by the booking panel register (BP F1, F2 and K6's seal tripwire; chunk 03, lane T2), as they stand since
2.0.0-rc.2. No database.

D-116's relaxation (`development_hosting.py`, which let one named installation host and install a development build)
was removed in 2.0.0-rc.2 (RD-72); F1's matrices of that module's branches left with it. What stays is the value's
refusal (`tools/install/package.refuse_development_hosting`): F1 now proves it for every form of the value, on both
lines; F2 proves `runtime.py`'s `hosted_release` (the strict check, bound once per process, every refusal before any
verify and never cached), `operator_release`, and `create_application` wrapping the page-clearing call only when it
is configured; K6's seal tripwire proves that no binding in `runtime.py` asks for a development build any more.
Every identity, host and value is invented.
"""
import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from appointment_system import runtime, site_purge
from tools.install import package
from .fixtures import installation

RELEASE = Path(__file__).resolve().parents[1]
DEVELOPMENT = '2.0.0-dev.4'
SEALED = '2.0.0-rc.2'
HOST = 'db.example.test'
PRODUCTION = {'VERCEL': '1', 'VERCEL_ENV': 'production'}
NAME = package.DEVELOPMENT_HOSTING


def facts(**changes):
    value = installation()
    value['environment'] = 'production'
    for target in value['database_targets'].values():
        target['host'] = HOST
    value.update(changes)
    return value


def document(**changes):
    value = {'installation_id': installation()['installation_id'], 'origin': installation()['origin'],
             'database_host': HOST, 'until': 'sealed-release'}
    value.update(changes)
    return value


def value(**changes):
    """The value exactly as D-116 once accepted it for this installation; nothing accepts it now."""
    return json.dumps(document(**changes))


class Layout:
    """A project folder: `appointment-system/release.json` and `appointment-settings/project.json`."""

    def __init__(self, test, release=DEVELOPMENT, project=None):
        temporary = tempfile.TemporaryDirectory(prefix='owed-panel-dev-')
        test.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve() / 'client'
        self.root = self.project / 'appointment-system'
        self.root.mkdir(parents=True)
        self.settings = self.project / 'appointment-settings'
        self.settings.mkdir()
        self.file = self.settings / 'project.json'
        self.release(release)
        self.write(facts() if project is None else project)

    def release(self, name):
        (self.root / 'release.json').write_text(json.dumps({'release': name}))

    def write(self, data):
        self.file.write_text(json.dumps(data))


# Every form the value can take: D-116's exact shape for this installation, another installation, malformed, empty.
FORMS = {'matching': value(), 'another installation': value(installation_id='00000000-0000-4000-8000-000000000005'),
         'malformed': '{', 'empty': '', 'not json': 'anything'}


class Refusal(unittest.TestCase):
    """F1 since 2.0.0-rc.2: the value is refused whenever it is present, in any form, on either line."""

    def test_every_form_of_the_value_is_refused_on_both_lines(self):
        for line in ('sealed', 'development'):
            for name, item in FORMS.items():
                with self.subTest(line=line, form=name), mock.patch.object(package, 'LINE', line), \
                        self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                    package.refuse_development_hosting({NAME: item, **PRODUCTION})

    def test_without_the_value_nothing_is_refused(self):
        for environment in ({}, dict(PRODUCTION), {'UNRELATED': value()}, {NAME.lower(): value()}):
            with self.subTest(environment=sorted(environment)):
                self.assertIsNone(package.refuse_development_hosting(environment))

    def test_the_refusal_is_a_package_refusal_that_names_no_value_host_or_identity(self):
        secret = value(origin='https://secret-origin.example.test', database_host='secret-host.example.test')
        with self.assertRaises(package.PackageError) as caught:
            package.refuse_development_hosting({NAME: secret})
        self.assertIsInstance(caught.exception, package.DevelopmentHostingRefused)
        text = str(caught.exception) + repr(caught.exception)
        for leaked in ('secret', HOST, installation()['installation_id'], 'origin'):
            self.assertNotIn(leaked, text)

    def test_the_module_that_named_the_relaxation_is_gone(self):
        self.assertFalse((RELEASE / 'engine/appointment_system/development_hosting.py').exists())
        with self.assertRaises(ImportError):
            __import__('appointment_system.development_hosting')


class RuntimeBinding(unittest.TestCase):
    """`runtime.py` (F2) with the release root moved to a project folder; `verify` is a recorded double."""

    def setUp(self):
        self.layout = Layout(self)
        self.verify = mock.Mock(return_value={'content_digest': 'd' * 64})
        for target, replacement in (('appointment_system.runtime._package_root', lambda: self.layout.root),
                                    ('tools.install.package.verify', self.verify)):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        runtime._hosted.cache_clear()
        runtime.contained_release.cache_clear()
        self.addCleanup(runtime._hosted.cache_clear)
        self.addCleanup(runtime.contained_release.cache_clear)

    def test_without_the_value_the_binding_is_the_strict_check(self):
        self.assertEqual(runtime.hosted_release(self.layout.file, dict(PRODUCTION)), (self.layout.root, 'd' * 64))
        self.verify.assert_called_once_with(self.layout.root)

    def test_the_binding_is_made_once_per_process_for_its_own_project_file(self):
        first = runtime.hosted_release(self.layout.file, {**PRODUCTION, 'UNRELATED': 'x'})
        # The file is not read again: a later change is not seen by this process.
        self.layout.write(facts(origin='https://other.example.test'))
        self.assertEqual(runtime.hosted_release(self.layout.file, {'UNRELATED': 'y'}), first)
        self.assertEqual(self.verify.call_count, 1)

    def test_refusals_are_never_cached_and_never_verify(self):
        for release in (DEVELOPMENT, SEALED):
            for name, item in FORMS.items():
                with self.subTest(release=release, form=name):
                    self.layout.release(release)
                    for _ in range(2):
                        with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                            runtime.hosted_release(self.layout.file, {NAME: item, **PRODUCTION})
        self.verify.assert_not_called()
        self.assertEqual(runtime._hosted.cache_info().currsize, 0)
        # A binding already made does not answer a later call that carries the value.
        runtime.hosted_release(self.layout.file, dict(PRODUCTION))
        with self.assertRaises(package.DevelopmentHostingRefused):
            runtime.hosted_release(self.layout.file, {NAME: value(), **PRODUCTION})

    def test_only_its_own_project_file_is_bound(self):
        other = self.layout.project / 'other.json'
        other.write_text(json.dumps(facts()))
        with self.assertRaisesRegex(ValueError, 'its own project settings'):
            runtime.hosted_release(other, dict(PRODUCTION))
        self.verify.assert_not_called()

    def test_operator_release_is_the_strict_check_without_the_value(self):
        self.assertEqual(runtime.operator_release({'BOOKING_MIGRATION_DATABASE_URL': 'host=' + HOST}),
                         (self.layout.root, 'd' * 64))
        self.verify.assert_called_once_with(self.layout.root)

    def test_operator_release_refuses_the_value_in_every_form(self):
        for release in (DEVELOPMENT, SEALED):
            for name, item in FORMS.items():
                with self.subTest(release=release, form=name), \
                        self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                    self.layout.release(release)
                    runtime.operator_release({NAME: item, 'BOOKING_MIGRATION_DATABASE_URL': 'host=' + HOST})
        self.verify.assert_not_called()


class CreateApplication(unittest.TestCase):
    """`create_application` binds, re-checks, configures the clearing call and wraps only when it is on."""

    PURGE = {'BOOKING_SITE_PURGE_URL': installation()['origin'] + '/api/clear-pages',
             'BOOKING_SITE_PURGE_KEY': 'K' * 43}

    def setUp(self):
        RuntimeBinding.setUp(self)
        self.document = facts()
        self.load = mock.Mock(side_effect=lambda path: mock.Mock(installation=mock.Mock(document=self.document)))
        self.application = mock.Mock(name='hosted application')
        self.hosted = mock.Mock(return_value=self.application)
        for target, replacement in (('appointment_system.configuration.load', self.load),
                                    ('appointment_system.hosting.create_hosted_application', self.hosted)):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(site_purge.configure, {})

    def test_without_the_clearing_values_the_application_is_returned_unwrapped(self):
        self.assertIs(runtime.create_application(self.layout.file, {}), self.application)
        self.load.assert_called_once_with(self.layout.file)
        self.assertEqual(self.hosted.call_args.kwargs, {'release_digest': 'd' * 64})
        self.assertEqual(site_purge.evidence(), {'declared': False, 'usable': False})

    def test_a_declared_but_unusable_clearing_call_is_not_wrapped(self):
        environment = {'BOOKING_SITE_PURGE_URL': 'https://other.example.test/api/clear-pages', 'BOOKING_SITE_PURGE_KEY': 'K' * 43}
        self.assertIs(runtime.create_application(self.layout.file, environment), self.application)
        self.assertEqual(site_purge.evidence(), {'declared': True, 'usable': False})

    def test_with_both_values_the_application_is_wrapped_after_the_answer(self):
        wrapped = runtime.create_application(self.layout.file, dict(self.PURGE))
        self.assertIsInstance(wrapped, site_purge.AfterResponse)
        self.assertIs(wrapped.app, self.application)
        self.assertIs(wrapped.caller, site_purge.current())
        self.assertEqual(site_purge.evidence(), {'declared': True, 'usable': True})

    def test_the_value_is_refused_before_anything_starts(self):
        # 2.0.0-rc.2 (RD-72): D-116's rule one is gone; with the value present nothing is verified, loaded or started.
        for item in (value(), '', 'anything'):
            with self.subTest(item=item), self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                runtime.create_application(self.layout.file, {NAME: item, **PRODUCTION})
        self.verify.assert_not_called()
        self.load.assert_not_called()
        self.hosted.assert_not_called()
        self.assertEqual(site_purge.evidence(), {'declared': False, 'usable': False})


def functions(path):
    tree = ast.parse(path.read_text())
    return {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def calls(node, name):
    return [item for item in ast.walk(node) if isinstance(item, ast.Call)
            and getattr(item.func, 'id', getattr(item.func, 'attr', None)) == name]


class SealTripwire(unittest.TestCase):
    """K6, review (b), since 2.0.0-rc.2: no binding in `runtime.py` asks `verify` for a development build, and the
    value's refusal comes before every binding."""

    def test_every_binding_is_the_strict_check_and_refuses_the_value_first(self):
        found = functions(RELEASE / 'engine/appointment_system/runtime.py')
        for name, node in found.items():
            for call in calls(node, 'verify'):
                self.assertEqual((len(call.args), call.keywords), (1, []), name)
        self.assertEqual([ast.unparse(call) for call in calls(found['contained_release'], 'verify')], ['verify(root)'])
        self.assertEqual([ast.unparse(call) for call in calls(found['_hosted'], 'verify')], ['verify(root)'])
        for name, binding in (('hosted_release', '_hosted'), ('operator_release', 'contained_release')):
            node = found[name]
            self.assertEqual([ast.unparse(call) for call in calls(node, 'refuse_development_hosting')],
                             ['refuse_development_hosting(environment)'], name)
            self.assertLess(calls(node, 'refuse_development_hosting')[0].lineno, calls(node, binding)[0].lineno, name)
        self.assertEqual(calls(found['create_application'], 'hosted_release')[0].lineno,
                         min(call.lineno for call in ast.walk(found['create_application']) if isinstance(call, ast.Call)))

    def test_only_the_named_callers_reach_the_bindings_and_the_refusal(self):
        users = {}
        for folder in ('engine', 'tools'):
            for path in sorted((RELEASE / folder).rglob('*.py')):
                tree = ast.parse(path.read_text())
                names = {getattr(node.func, 'id', getattr(node.func, 'attr', None))
                         for node in ast.walk(tree) if isinstance(node, ast.Call)}
                for rule in ('hosted_release', 'operator_release', 'refuse_development_hosting', 'hosted_binding',
                             'operator_development', 'development_install', 'hosted_allowed', 'operator_allowed'):
                    if rule in names:
                        users.setdefault(rule, []).append(path.relative_to(RELEASE).as_posix())
        self.assertEqual(users, {
            'hosted_release': ['engine/appointment_system/public_read.py', 'engine/appointment_system/runtime.py'],
            'operator_release': ['tools/initialize_profiles.py', 'tools/setup.py'],
            'refuse_development_hosting': ['engine/appointment_system/runtime.py', 'tools/install/host.py',
                                           'tools/install/package.py', 'tools/install/source.py'],
        })


if __name__ == '__main__':
    unittest.main()
