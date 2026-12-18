"""A clinic's change policy: the version 2 document's rule as the move reads it, and the installation's public contacts.

Chunk 03 (073, plan section 8; lane V): version 2's bookings, and so staff discretion over a version 2 clinic's past
visits, left the engine; 071 lets nobody move a booking that has started, and a moved booking keeps its own rule
(`test_sql_frozen_rules`). The seven past-visit tests are listed in `E/removed-tests.md` with the tests that keep each
rule. What stays: `validate_business` keeps its version 2 arm for the move's step 6 (plan section 8.2), and the
installation's public contacts are checked by set-up.
"""
import os
import unittest
# Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads format 3 only; version 2's rules are kept by the move's
# reader `tools/format3/legacy.py` (moved unchanged), so this module's version 2 documents are read by it.
from tools.format3 import legacy
from appointment_system.errors import Rejected
from tools.checks.sql_target import literal
from tools.checks.sql_target import SQLTarget
from .test_resource_booking import resource_business
from .fixtures import installation
from .format_3_twin import business_3


@unittest.skipUnless(os.environ.get("BOOKING_SQL_TEST_TARGET"),"Owned isolated SQL target required.")
class ClinicPolicySQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=SQLTarget(os.environ["BOOKING_SQL_TEST_TARGET"]);cls.db.check_owned()

    def test_policy_mode_python_and_database_agree(self):
        for mode in ('staff_discretion','legacy_notice'):
            spec=resource_business();spec['appointment_changes']=mode
            self.assertEqual(legacy.parse(spec),spec)
            self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(spec)+'::jsonb);'),'t')
        for mode in ('unknown',None,True,{},[]):
            spec=resource_business();spec['appointment_changes']=mode
            with self.assertRaises(Rejected):legacy.parse(spec)
            self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(spec)+'::jsonb);'),'f')

    def test_public_contacts_match_database_and_python_validation(self):
        spec=installation();spec['database_targets']['web']['role']='appointment_system_web'
        for contacts,valid in (([{'label':'Doctor A','phone':'+919876543210'}],True),([],False),([{'label':'A','phone':'123'}],False),([{'label':'A','phone':'+919876543210'}]*2,False)):
            spec['public_contacts']=contacts
            # Chunk 03 (072, plan section 8): set-up refuses a version 1 or 2 document, so the installation's public
            # contacts are checked beside the format 3 twin (the rule is the installation's, whatever the document).
            result=self.db.sql('BEGIN;TRUNCATE appointment_system.installation CASCADE;SELECT appointment_system.configure_installation('+literal(spec)+'::jsonb,'+literal(business_3())+'::jsonb,false);ROLLBACK;',check=False)
            self.assertEqual(result.returncode==0,valid,result.stderr)
