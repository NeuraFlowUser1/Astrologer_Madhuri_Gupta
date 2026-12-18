"""RD-41 (chunk 02 plan section 9.1): the team's address leaves the committed project file.

One loader (`configuration.with_team_email`, used by `configuration.load`) supplies `owners.agency_email` from the
protected hosting value BOOKING_TEAM_EMAIL before parsing; a file that still names it is used as it is; a value that
differs from the file refuses. The package check and the installers read the project file through it, and the bootstrap
document of a moved one-provider website (listing `default`) loads (G2, CR-M9).
"""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from appointment_system import configuration
from appointment_system.configuration import with_team_email
from appointment_system.settings import BusinessSettings, Installation

from .fixtures import installation

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'


def committed():
    document = installation()
    document['owners'] = {'client_email': document['owners']['client_email']}
    return document


class TeamEmail(unittest.TestCase):
    def test_a_file_without_the_address_gets_it_from_the_hosting_value(self):
        supplied = with_team_email(committed(), {'BOOKING_TEAM_EMAIL': 'agency@example.test'})
        self.assertEqual(Installation.parse(supplied).document, Installation.parse(installation()).document)
        with self.assertRaisesRegex(ValueError, 'BOOKING_TEAM_EMAIL'):
            with_team_email(committed(), {})
        with mock.patch.dict('os.environ', {'BOOKING_TEAM_EMAIL': 'agency@example.test'}):
            self.assertEqual(with_team_email(committed())['owners']['agency_email'], 'agency@example.test')

    def test_a_file_that_names_it_is_used_as_it_is_and_a_different_value_refuses(self):
        self.assertEqual(with_team_email(installation(), {}), installation())
        self.assertEqual(with_team_email(installation(), {'BOOKING_TEAM_EMAIL': 'Agency@Example.test'}), installation())
        with self.assertRaisesRegex(ValueError, 'differs'):
            with_team_email(installation(), {'BOOKING_TEAM_EMAIL': 'other@example.test'})
        odd = installation()
        odd['owners']['agency_email'] = 7
        with self.assertRaisesRegex(ValueError, 'differs'):
            with_team_email(odd, {'BOOKING_TEAM_EMAIL': 'agency@example.test'})

    def test_anything_else_is_left_to_the_parser(self):
        for document in ([], {'owners': []}, {}):
            self.assertIs(with_team_email(document, {'BOOKING_TEAM_EMAIL': 'agency@example.test'}), document)

    def test_the_loader_loads_a_moved_website_s_files(self):
        fixture = json.loads((FIXTURES / 'one-provider-meet-five.json').read_text())
        from tools.format3.convert import convert
        made = convert(fixture['saved'], installation(), fixture['facts'], counts=fixture['counts'],
                       provider_login='abs_provider')
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / 'appointment-settings'
            settings.mkdir()
            (settings / 'project.json').write_text(json.dumps(made.installation_changes['committed']))
            (settings / 'business-settings.json').write_text(json.dumps(made.document))
            with mock.patch.object(configuration, '_profile', None):
                profile = configuration.load(settings / 'project.json', {'BOOKING_TEAM_EMAIL': 'agency@example.test'})
                self.assertEqual(profile.installation.document['owners']['agency_email'], 'agency@example.test')
                self.assertEqual(profile.initial_business.document, made.document)
            with mock.patch.object(configuration, '_profile', None), self.assertRaises(ValueError):
                configuration.load(settings / 'project.json', {})


class PackageCheck(unittest.TestCase):
    """`tools/install/package.py`'s own check of the settings files reads through the loader and allows `default`."""

    def test_an_installed_copy_of_a_moved_website_installs_with_the_hosting_value(self):
        from tools.install.package import PackageError, build, install
        fixture = json.loads((FIXTURES / 'one-provider-meet-five.json').read_text())
        from tools.format3.convert import convert
        made = convert(fixture['saved'], installation(), fixture['facts'], counts=fixture['counts'],
                       provider_login='abs_provider')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'release'
            (source / 'engine/appointment_system').mkdir(parents=True)
            (source / 'engine/appointment_system/application.py').write_text('"""Synthetic."""\n')
            build(source, release='2.0.0-rc.1', test_copy=True)
            project = root / 'website'
            (project / 'appointment-settings').mkdir(parents=True)
            subprocess.run(['git', 'init', '-q', str(project)], check=True)
            (project / 'appointment-settings/project.json').write_text(json.dumps(made.installation_changes['committed']))
            (project / 'appointment-settings/business-settings.json').write_text(json.dumps(made.document))
            identity = made.installation_changes['committed']
            with mock.patch.dict('os.environ', {}, clear=False):
                import os
                os.environ.pop('BOOKING_TEAM_EMAIL', None)
                with self.assertRaisesRegex(PackageError, 'Valid project settings are required'):
                    install(source, project, expected_root=project, installation_id=identity['installation_id'],
                            project_id=identity['project_id'])
            with mock.patch.dict('os.environ', {'BOOKING_TEAM_EMAIL': 'agency@example.test'}):
                result = install(source, project, expected_root=project, installation_id=identity['installation_id'],
                                 project_id=identity['project_id'])
            self.assertEqual(result['status'], 'installed')
            self.assertTrue(BusinessSettings.parse(made.document, allow_default=True))


class Installers(unittest.TestCase):
    """The monitor installer reads the project file through the loader (the other installers share the one line)."""

    def test_the_monitor_installer_needs_the_hosting_value_for_a_moved_file(self):
        from tools.install import monitor
        from tools.install.package import PackageError
        document = committed()
        document['environment'] = 'production'
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            with mock.patch.object(monitor, 'git_root', return_value=project), \
                    mock.patch.object(monitor, 'locked'), mock.patch.object(monitor, 'verify', return_value={}):
                (project / 'appointment-settings').mkdir()
                (project / 'appointment-settings/project.json').write_text(json.dumps(document))
                with mock.patch.dict('os.environ', {}, clear=False):
                    import os
                    os.environ.pop('BOOKING_TEAM_EMAIL', None)
                    with self.assertRaises(ValueError):
                        monitor.prepare(project, expected_root=project, repository='ExampleOwner/Practice')
                with mock.patch.dict('os.environ', {'BOOKING_TEAM_EMAIL': 'agency@example.test'}), \
                        self.assertRaisesRegex(PackageError, 'monitoring workflow is missing'):
                    monitor.prepare(project, expected_root=project, repository='ExampleOwner/Practice')



class BackupSettings(unittest.TestCase):
    def test_a_moved_project_file_needs_the_team_address_for_the_backup(self):
        from appointment_system.backup.protocol import BackupError
        from tools.automation import backup
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / 'appointment-settings'
            settings.mkdir()
            (settings / 'project.json').write_text(json.dumps(committed()))
            with mock.patch.object(backup, 'ROOT', root / 'appointment-system'), \
                    mock.patch.object(configuration, '_profile', None), \
                    self.assertRaisesRegex(BackupError, 'backup_public_settings_invalid'):
                backup.public_settings(settings / 'project.json', {'BOOKING_REPOSITORY': 'ExampleOwner/Practice'})


if __name__ == '__main__':
    unittest.main()
