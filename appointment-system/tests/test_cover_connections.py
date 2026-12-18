"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `tools/install/connections.py` (MR-13).

The operator tools' one way to the database as the migration login: only for the installation this process is
configured for, only through the declared target's checked settings, always TLS with full verification, channel
binding, autocommit and no prepared statements, and every failure reduced to one of two fixed codes that carry no
address, password or database text.
"""
from contextlib import contextmanager
import unittest
from unittest import mock

import psycopg

from appointment_system.connection import StorageUnavailable
from tools.install import connections

DOCUMENT = {'installation_id': 'synthetic', 'database_targets': {'migration': {'host': 'db.example.test'}}}
DSN = 'postgresql://owner:synthetic.secret-0001@db.example.test/postgres?sslmode=require'


class Installation:
    def __init__(self, document):
        self.document = document


class MigrationConnection(unittest.TestCase):
    def setUp(self):
        self.opened = []
        self.connection = object()

        @contextmanager
        def connect(**config):
            self.opened.append(config)
            yield self.connection
        self.connect = connect

    def enter(self, *, configured=DOCUMENT, document=DOCUMENT, checked=None, connect=None):
        checked = checked if checked is not None else mock.Mock(return_value={'host': 'db.example.test', 'user': 'owner'})
        with mock.patch.object(connections, 'configured_installation', return_value=configured), \
                mock.patch.object(connections, 'checked_config', checked), \
                mock.patch.object(connections.psycopg, 'connect', connect or self.connect):
            with connections.migration_connection(DSN, Installation(document)) as connection:
                return connection, checked

    def test_the_named_installation_connects_with_full_tls_and_autocommit(self):
        connection, checked = self.enter()
        self.assertIs(connection, self.connection)
        checked.assert_called_once_with(DSN, 'db.example.test', purpose='migration')
        config = self.opened[0]
        self.assertEqual({key: config[key] for key in ('host', 'user', 'sslmode', 'channel_binding', 'connect_timeout',
                                                      'prepare_threshold', 'autocommit')},
                         {'host': 'db.example.test', 'user': 'owner', 'sslmode': 'verify-full', 'channel_binding': 'require',
                          'connect_timeout': 3, 'prepare_threshold': None, 'autocommit': True})
        self.assertEqual(config['sslrootcert'], connections.certifi.where())

    def test_another_installation_is_refused_before_anything_is_read(self):
        checked = mock.Mock()
        with self.assertRaises(connections.ConversionError) as caught:
            self.enter(configured=dict(DOCUMENT, installation_id='another'), checked=checked)
        self.assertEqual(str(caught.exception), 'conversion_target_identity_mismatch')
        checked.assert_not_called()
        self.assertEqual(self.opened, [])

    def test_every_connection_failure_is_one_fixed_code_without_the_address(self):
        def refused(**config):
            raise psycopg.OperationalError('could not connect to ' + DSN)
        cases = {'checked settings refused': dict(checked=mock.Mock(side_effect=StorageUnavailable('declared connection'))),
                 'the database cannot be reached': dict(connect=refused),
                 'no migration target declared': dict(document={'installation_id': 'synthetic', 'database_targets': {}},
                                                      configured={'installation_id': 'synthetic', 'database_targets': {}})}
        for name, keywords in cases.items():
            with self.subTest(name=name), self.assertRaises(connections.ConversionError) as caught:
                self.enter(**keywords)
            self.assertEqual(str(caught.exception), 'conversion_connection_unavailable')
            self.assertIsNone(caught.exception.__cause__)
            self.assertNotIn('synthetic.secret', repr(caught.exception))

    def test_a_failure_inside_the_block_is_not_turned_into_a_connection_code(self):
        with mock.patch.object(connections, 'configured_installation', return_value=DOCUMENT), \
                mock.patch.object(connections, 'checked_config', return_value={}), \
                mock.patch.object(connections.psycopg, 'connect', self.connect):
            with self.assertRaisesRegex(RuntimeError, 'the step failed'):
                with connections.migration_connection(DSN, Installation(DOCUMENT)):
                    raise RuntimeError('the step failed')
            with self.assertRaises(connections.ConversionError) as caught:
                with connections.migration_connection(DSN, Installation(DOCUMENT)):
                    raise psycopg.errors.QueryCanceled('statement timeout')
        # A database error raised by the step itself is reduced to the same fixed code, its text dropped.
        self.assertEqual(str(caught.exception), 'conversion_connection_unavailable')


if __name__ == '__main__':
    unittest.main()
