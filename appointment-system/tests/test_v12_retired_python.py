"""Chunk 03 (plan section 8.1, J10): the hosted application, its installer and the engine's reader serve settings
format 3 alone; the version 1/2 reader lives only in the move's converter (`tools/format3/legacy.py`)."""

import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from appointment_system import configuration
from appointment_system.errors import Rejected
from appointment_system.serialization import canonical
from appointment_system.settings import BusinessSettings
from tools.format3 import legacy
from tools.install.package import PackageError
from .fixtures import business, installation
from .format_3_twin import business_3
from . import test_package
from .test_resource_booking import resource_business


def older_documents():
    return {1: business(), 2: resource_business()}


class HostedRefusal(TestCase):
    def test_the_process_refuses_an_older_document_from_its_files_and_binds_nothing(self):
        for version, document in older_documents().items():
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder, \
                    patch.object(configuration, '_profile', None):
                project = Path(folder) / 'project.json'
                project.write_bytes(canonical(installation()))
                (Path(folder) / 'business-settings.json').write_bytes(canonical(document))
                with self.assertRaises(Rejected) as refused:
                    configuration.load(project)
                self.assertEqual((refused.exception.code, refused.exception.status), ('settings_version_not_supported', 422))
                self.assertIsNone(configuration._profile)
                (Path(folder) / 'business-settings.json').write_bytes(canonical(business_3()))
                self.assertEqual(configuration.load(project).initial_business.version, 3)

    def test_the_engine_reader_names_the_version_and_still_refuses_what_is_no_version(self):
        for version, document in older_documents().items():
            with self.subTest(version=version), self.assertRaises(Rejected) as refused:
                BusinessSettings.parse(document, allow_default=True)
            self.assertEqual((refused.exception.code, refused.exception.status), ('settings_version_not_supported', 422))
        for value in (0, 4, '3', None, True):
            with self.subTest(value=value), self.assertRaises(Rejected) as refused:
                BusinessSettings.parse(business_3() | {'version': value})
            self.assertEqual(refused.exception.fields, ('version',))
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse([])
        self.assertEqual(refused.exception.fields, ('version',))


class InstallerRefusal(TestCase):
    # `test_package`'s own website and release (its tests are not inherited, so they run once, in their module).
    setUp = test_package.PackageTests.setUp
    run_install = test_package.PackageTests.run_install

    def test_a_website_whose_settings_file_is_version_1_or_2_is_not_installed(self):
        path = self.target / 'appointment-settings/business-settings.json'
        for version, document in older_documents().items():
            path.write_text(json.dumps(document))
            with self.subTest(version=version), self.assertRaisesRegex(PackageError, 'Valid project settings'):
                self.run_install()
            self.assertFalse((self.target / 'appointment-system').exists())
        path.write_text(json.dumps(business_3()))
        self.assertEqual(self.run_install()['status'], 'installed')


class MovedReader(TestCase):
    def test_the_move_s_reader_reads_both_older_versions_unchanged_and_nothing_else(self):
        for version, document in older_documents().items():
            with self.subTest(version=version):
                read = legacy.parse(document)
                self.assertEqual(read['version'], version)
                self.assertEqual(read, json.loads(canonical(read)))
        windows = business()
        windows['weekly_windows'] = list(reversed(windows['weekly_windows']))
        self.assertEqual(legacy.parse(windows)['weekly_windows'], legacy.parse(business())['weekly_windows'])
        sms = business()
        sms['booking_verification']['sms'] = True
        for document, field in ((business_3(), 'version'), (sms, 'booking_verification'),
                                (business() | {'meeting': 'in_person'}, 'meeting'), ('not a document', 'version')):
            with self.subTest(field=field), self.assertRaises(Rejected) as refused:
                legacy.parse(document)
            self.assertEqual(refused.exception.fields, (field,))


class KeptConnection(TestCase):
    """MR-13: the migration login's connection, moved unchanged to `tools/install/connections.py` with its two codes."""

    def connect(self, declared, configured):
        from tools.install import connections
        with patch.object(connections, 'configured_installation', return_value=configured), \
                connections.migration_connection('synthetic-dsn', declared) as connection:
            return connection

    def test_it_connects_only_as_the_process_s_own_installation_and_keeps_its_codes(self):
        import psycopg
        from appointment_system.connection import StorageUnavailable
        from appointment_system.settings import Installation
        from tools.install import connections
        facts = installation()
        facts['database_targets']['migration'] = dict(facts['database_targets']['web'], role='abs_migration')
        declared = Installation.parse(facts)
        opened = Mock()
        opened.__enter__ = Mock(return_value='connection')
        opened.__exit__ = Mock(return_value=False)
        with patch.object(connections, 'checked_config', return_value={'host': 'h'}) as checked, \
                patch.object(connections.psycopg, 'connect', return_value=opened) as connect:
            self.assertEqual(self.connect(declared, declared.document), 'connection')
        checked.assert_called_once_with('synthetic-dsn', 'localhost', purpose='migration')
        self.assertEqual({key: connect.call_args.kwargs[key] for key in ('sslmode', 'channel_binding', 'autocommit')},
                         {'sslmode': 'verify-full', 'channel_binding': 'require', 'autocommit': True})
        with self.assertRaises(connections.ConversionError) as refused:
            self.connect(declared, installation())
        self.assertEqual(str(refused.exception), 'conversion_target_identity_mismatch')
        for failure in (StorageUnavailable('down'), psycopg.OperationalError('down')):
            with self.subTest(failure=type(failure).__name__), \
                    patch.object(connections, 'checked_config', side_effect=failure), \
                    self.assertRaises(connections.ConversionError) as refused:
                self.connect(declared, declared.document)
            self.assertEqual(str(refused.exception), 'conversion_connection_unavailable')
        without = Installation.parse(installation())
        with self.assertRaises(connections.ConversionError) as refused:
            self.connect(without, without.document)
        self.assertEqual(str(refused.exception), 'conversion_connection_unavailable')
        self.assertTrue(issubclass(connections.ConversionError, ValueError))


class EveryEmailFollowsTheMode(TestCase):
    def test_the_hosted_sender_follows_the_message_mode_for_every_email(self):
        # Chunk 03 (plan section 8.1, survey row `hosting.py every_email`): every installation 2.0 serves is format 3,
        # so every email (an old booking's 1.x email included) follows the message mode.
        from dataclasses import replace
        from appointment_system import hosting
        from .test_hosting import Hosting
        from .test_mail_contracts import document
        case = Hosting('test_composed_worker_contract_gets_verified_release_and_only_matching_credentials')
        case.setUp()
        self.addCleanup(case.doCleanups)
        with patch.object(hosting, 'replace', wraps=replace) as replaced:
            hosting.create_hosted_application(case.env | {'BOOKING_EMAIL_CONNECTION': json.dumps(document())},
                                              release_digest='a' * 64)
        self.assertEqual([call.kwargs['every_email'] for call in replaced.call_args_list if 'every_email' in call.kwargs],
                         [True])
