"""Chunk 04 D7 (lane F): `tools/setup.py initialize` approves the five removal policies, as the move tool's step 5 does.

The daily removal after the backup removes nothing under a policy until it is approved (055), so a new installation
approves all five in `initialize`'s own owner transaction, with the standing reference (`tools/privacy.py`). A repeat of
`initialize` changes nothing; a refused `initialize` approves nothing. One owned synthetic database only.
"""
import os
import unittest

import psycopg
from psycopg import sql

from appointment_system.settings import BusinessSettings, Installation
from tests.fixtures import installation
from tests.format_3_twin import business_3
from tools import privacy, setup
from tools.checks.sql_target import ROOT, SQLTarget

DATABASE = 'abs_setup_privacy_proof'


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class InitializeApproves(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.target.check_owned()
        cls.socket = cls.target.native_socket()
        with psycopg.connect(host=cls.socket, dbname='postgres', user='postgres', autocommit=True) as admin:
            for target in installation()['database_targets'].values():
                if admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (target['role'],)).fetchone() is None:
                    admin.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
                                          'NOBYPASSRLS').format(sql.Identifier(target['role'])))

    def setUp(self):
        with psycopg.connect(host=self.socket, dbname='postgres', user='postgres', autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(DATABASE)))
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(DATABASE)))
        self.addCleanup(self.drop)
        self.connection = psycopg.connect(host=self.socket, dbname=DATABASE, user='postgres', autocommit=True)
        self.addCleanup(self.connection.close)
        for path in sorted((ROOT / 'engine/appointment_system/migrations').glob('[0-9][0-9][0-9]_*.sql')):
            self.connection.execute(path.read_text(), prepare=False)
        facts = installation()
        for target in facts['database_targets'].values():
            target['database'] = DATABASE
        facts['database_targets']['migration'] = dict(facts['database_targets']['web'], role='postgres', pooling=False)
        self.facts = facts
        self.installation, self.business = Installation.parse(facts), BusinessSettings.parse(business_3())

    def drop(self):
        self.connection.close()
        with psycopg.connect(host=self.socket, dbname='postgres', user='postgres', autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(DATABASE)))

    def approvals(self):
        return self.connection.execute('SELECT policy_id,approved_by,approved_at FROM '
                                       'appointment_system.control_privacy_policy_approvals ORDER BY policy_id').fetchall()

    def test_initialize_approves_the_five_policies_once_with_the_standing_reference(self):
        self.assertEqual(self.approvals(), [])
        self.assertEqual(setup.initialize(self.connection, self.installation, self.business),
                         {'status': 'initialized', 'booking_enabled': False, 'changed': True})
        approved = self.approvals()
        self.assertEqual([row[0] for row in approved], sorted(privacy.POLICIES))
        self.assertEqual({row[1] for row in approved}, {privacy.STANDING_REFERENCE})
        # The policies' own state (the rows the daily removal reads) answers these five approved, and only these: the
        # older policies of 001 stay as they were.
        state = self.connection.execute('SELECT appointment_system.privacy_policy_state()').fetchone()[0]
        self.assertEqual(sorted(item['policy_id'] for item in state if item['approved_at']), sorted(privacy.POLICIES))
        # A repeat changes nothing, the approvals included.
        self.assertEqual(setup.initialize(self.connection, self.installation, self.business),
                         {'status': 'existing', 'changed': False})
        self.assertEqual(self.approvals(), approved)

    def test_a_refused_initialize_approves_nothing(self):
        foreign = dict(self.facts, database_targets=dict(self.facts['database_targets'], migration=dict(
            self.facts['database_targets']['migration'], database='not_this_database')))
        with self.assertRaisesRegex(setup.SetupError, 'owner_required'):
            setup.initialize(self.connection, Installation.parse(foreign), self.business)
        self.assertEqual(self.approvals(), [])
        self.assertIsNone(self.connection.execute('SELECT specification FROM appointment_system.installation').fetchone())


if __name__ == '__main__':
    unittest.main()
