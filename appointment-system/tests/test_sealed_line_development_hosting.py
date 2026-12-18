"""Plan chunk 07 section 6.8 (RD-72; the outsider's M-2), as it stands since 2.0.0-rc.2: D-116's value is refused
wherever it is present, for any copy, on every line: every hosted entry (`runtime.hosted_release`), the set-up tools
(`runtime.operator_release`), the hosting preparation and export (`tools/install/host.py`, `tools/install/source.py`)
and the installer (`package.install`), which therefore never installs or hosts a development build.

Until 2.0.0-rc.1 the refusal came from the sealed line (`package.LINE`); 2.0.0-rc.2 removed D-116's relaxation, so it
no longer depends on the line: each test runs on both lines, exactly as `package.LINE` can be set. The deliberate break
removes the one refusal (`refuse_development_hosting` patched to do nothing) and sees the same calls go on to the
copy's own check, so the refusals above come from that guard and nothing else. No network, no database; every
identity, host and value is invented.
"""
import json
import unittest
from unittest import mock

from appointment_system import runtime
from tools.install import host, package, source
from . import test_host_source as hosting_source
from . import test_owed_panel_operator as operator_tests
from .test_owed_panel_development_hosting import FORMS, HOST, NAME, PRODUCTION, Layout, value

URL = 'postgresql://owner@' + HOST + '/postgres'
LINES = ('sealed', 'development')


def line(name):
    return mock.patch.object(package, 'LINE', name)


class Entries(unittest.TestCase):
    """The hosted entries and the set-up tools (`runtime.py`), the release root moved to a project folder."""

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

    def test_every_hosted_entry_and_set_up_tool_refuses_before_verifying_on_both_lines(self):
        for name in LINES:
            for form, item in FORMS.items():
                with self.subTest(line=name, form=form), line(name):
                    with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                        runtime.hosted_release(self.layout.file, {NAME: item, **PRODUCTION})
                    with self.assertRaisesRegex(package.DevelopmentHostingRefused, 'sealed release'):
                        runtime.operator_release({NAME: item, 'BOOKING_MIGRATION_DATABASE_URL': URL})
        self.verify.assert_not_called()
        self.assertEqual(runtime._hosted.cache_info().currsize, 0)
        # Without the value each binding is the copy's own strict check, as before.
        self.assertEqual(runtime.hosted_release(self.layout.file, dict(PRODUCTION)), (self.layout.root, 'd' * 64))
        self.assertEqual(runtime.operator_release({'BOOKING_MIGRATION_DATABASE_URL': URL}), (self.layout.root, 'd' * 64))
        self.assertEqual(self.verify.call_args_list, [mock.call(self.layout.root), mock.call(self.layout.root)])

    def test_the_deliberate_break_without_the_guard_the_value_reaches_the_copy_s_check(self):
        with mock.patch.object(package, 'refuse_development_hosting', return_value=None):
            self.assertEqual(runtime.hosted_release(self.layout.file, {NAME: value(), **PRODUCTION}),
                             (self.layout.root, 'd' * 64))
            self.assertEqual(runtime.operator_release({NAME: value()}), (self.layout.root, 'd' * 64))
        self.assertEqual(self.verify.call_count, 2)


class Preparation(unittest.TestCase):
    """`tools/install/host.py` prepare and `tools/install/source.py` prepare on a real installed project."""

    setUp = hosting_source.HostingSource.setUp
    save = hosting_source.HostingSource.save

    def test_the_hosting_preparation_and_export_refuse_on_both_lines_and_write_nothing(self):
        entries = sorted(path.name for path in (self.project / 'api').iterdir())
        for name in LINES:
            for form, item in FORMS.items():
                with self.subTest(line=name, form=form), line(name):
                    with self.assertRaisesRegex(package.PackageError, 'sealed release'):
                        host.prepare(self.project, expected_root=self.project, environment={NAME: item})
                    with self.assertRaisesRegex(package.PackageError, 'sealed release'):
                        source.prepare(self.project, expected_root=self.project, environment={NAME: item})
        self.assertEqual(sorted(path.name for path in (self.project / 'api').iterdir()), entries)
        self.assertEqual(self.created, [])
        # Without the value both work as before, and the process environment is read when none is given.
        self.assertEqual(host.prepare(self.project, expected_root=self.project, environment={})['status'], 'existing')
        with mock.patch.dict(host.os.environ, {NAME: value()}), \
                self.assertRaisesRegex(package.PackageError, 'sealed release'):
            host.prepare(self.project, expected_root=self.project)
        with mock.patch.dict(source.os.environ, {NAME: value()}), \
                self.assertRaisesRegex(package.PackageError, 'sealed release'):
            source.prepare(self.project, expected_root=self.project)
        self.assertEqual(self.created, [])

    def test_the_deliberate_break_without_the_guard_the_export_goes_on(self):
        with mock.patch.object(source, 'refuse_development_hosting', return_value=None):
            report = source.prepare(self.project, expected_root=self.project, environment={NAME: value()})
        self.assertFalse(report['deployed'])


class Installer(unittest.TestCase):
    """`install()` on a real (small) development build and a real Git target (`test_owed_panel_operator`'s fixture)."""

    setUp = operator_tests.PackageRefusesTheValue.setUp
    install = operator_tests.PackageRefusesTheValue.install
    installed = operator_tests.PackageRefusesTheValue.installed

    def test_no_line_installs_a_development_build_and_the_value_is_refused_first(self):
        for name in LINES:
            with self.subTest(line=name), line(name):
                for environment in ({NAME: self.value}, {NAME: ''}):
                    with self.assertRaisesRegex(package.PackageError, 'sealed release'):
                        self.install(environment)
                with self.assertRaisesRegex(package.PackageError, 'Development builds'):
                    self.install({})
                self.assertFalse(self.installed())
                self.assertFalse((self.target / package.INTENT).exists())

    def test_a_sealed_copy_installs_without_the_value_and_is_refused_with_it(self):
        package.build(self.source, release='2.0.0-rc.2', test_copy=True)
        with self.assertRaisesRegex(package.PackageError, 'sealed release'):
            self.install({NAME: self.value})
        self.assertFalse(self.installed())
        self.assertEqual(self.install({})['status'], 'installed')
        self.assertEqual(json.loads((self.target / 'appointment-system/release.json').read_text())['release'],
                         '2.0.0-rc.2')


if __name__ == '__main__':
    unittest.main()
