"""Native first-installation proof using one owned synthetic database only."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import unittest
import uuid
import psycopg
from psycopg import sql
from tests.fixtures import installation
from tests.format_3_twin import business_3
from tools.checks.sql_target import SQLTarget,ROOT
from appointment_system.settings import Installation,BusinessSettings

from tools import setup
DATABASE='abs_setup_proof'


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'),'Owned isolated SQL target required.')
class SetupSQL(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.target=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);cls.target.check_owned();cls.socket=cls.target.native_socket()
  # Provider-created logins are an input to installation, not a side effect of
  # another test. Prepare them even when this suite is first in a fresh target.
  # Only synthetic fixture names are used in the owned, disconnected container.
  with psycopg.connect(host=cls.socket,dbname='postgres',user='postgres',autocommit=True) as admin:
   for target in installation()['database_targets'].values():
    role=target['role']
    if admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone() is None:
     admin.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(role)))

 def setUp(self):
  with psycopg.connect(host=self.socket,dbname='postgres',user='postgres',autocommit=True) as admin:
   admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(DATABASE)))
   admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(DATABASE)))
  self.connection=self.connect();self.addCleanup(self.connection.close)
  for path in sorted((ROOT/'engine/appointment_system/migrations').glob('[0-9][0-9][0-9]_*.sql')):
   self.connection.execute(path.read_text(),prepare=False)
  self.facts=installation()
  for target in self.facts['database_targets'].values():target['database']=DATABASE
  self.facts['database_targets']['migration']=dict(self.facts['database_targets']['web'],role='postgres',pooling=False)
  # Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads a format 3 document only, so set-up is given one.
  self.installation=Installation.parse(self.facts);self.business=BusinessSettings.parse(business_3())

 def connect(self):return psycopg.connect(host=self.socket,dbname=DATABASE,user='postgres',autocommit=True)

 def test_initialize_is_off_and_replaying_setup_never_resets_current_business_or_mode(self):
  self.assertEqual(setup.initialize(self.connection,self.installation,self.business)['status'],'initialized')
  self.assertIs(self.connection.execute('SELECT enabled FROM appointment_system.control_product_state').fetchone()[0],False)
  self.connection.execute('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true')
  changed=business_3();changed['services'][0]['duration_minutes']=60
  before=self.connection.execute('SELECT policy_version FROM appointment_system.intake_settings').fetchone()[0]
  self.assertEqual(setup.initialize(self.connection,self.installation,BusinessSettings.parse(changed)),{'status':'existing','changed':False})
  self.assertEqual(self.connection.execute('SELECT policy_version FROM appointment_system.intake_settings').fetchone()[0],before)
  self.assertIs(self.connection.execute('SELECT enabled FROM appointment_system.control_product_state').fetchone()[0],True)

 def test_wrong_target_and_foreign_manifest_are_refused_before_mutation(self):
  setup.initialize(self.connection,self.installation,self.business)
  foreign=installation();foreign['installation_id']='22222222-2222-4222-8222-222222222222';foreign['database_targets']=self.facts['database_targets']
  with self.assertRaisesRegex(setup.SetupError,'installation_mismatch'):setup.initialize(self.connection,Installation.parse(foreign),self.business)
  foreign['database_targets']['migration']['database']='not_this_database'
  with self.assertRaisesRegex(setup.SetupError,'owner_required'):setup.initialize(self.connection,Installation.parse(foreign),self.business)

 def test_missing_login_rolls_back_the_whole_registration_and_does_not_create_a_role(self):
  self.facts['database_targets']['journal']['role']='abs_setup_missing_login'
  profile=Installation.parse(self.facts);setup.initialize(self.connection,profile,self.business)
  with self.assertRaisesRegex(setup.SetupError,'login_missing'):setup.register(self.connection,profile)
  self.assertEqual(self.connection.execute('SELECT count(*) FROM appointment_system.caller_logins').fetchone()[0],0)
  self.assertIsNone(self.connection.execute("SELECT 1 FROM pg_roles WHERE rolname='abs_setup_missing_login'").fetchone())

 def test_registration_is_scoped_idempotent_and_cannot_restore_a_revoked_login(self):
  setup.initialize(self.connection,self.installation,self.business)
  first=setup.register(self.connection,self.installation)
  self.assertFalse(first['passwords_changed']);self.assertEqual(setup.register(self.connection,self.installation),first)
  self.connection.execute("UPDATE appointment_system.caller_logins SET enabled=false WHERE purpose='web'")
  with self.assertRaisesRegex(setup.SetupError,'requires_review'):setup.register(self.connection,self.installation)
  self.assertIs(self.connection.execute("SELECT enabled FROM appointment_system.caller_logins WHERE purpose='web'").fetchone()[0],False)

 def test_a_declared_public_read_login_registers_for_that_purpose_alone(self):
  with psycopg.connect(host=self.socket,dbname='postgres',user='postgres',autocommit=True) as admin:
   if admin.execute("SELECT 1 FROM pg_roles WHERE rolname='abs_setup_public_read'").fetchone() is None:
    admin.execute('CREATE ROLE abs_setup_public_read LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
  self.facts['database_targets']['public_read']=dict(self.facts['database_targets']['web'],role='abs_setup_public_read',pooling=True)
  profile=Installation.parse(self.facts);setup.initialize(self.connection,profile,self.business)
  self.assertEqual(setup.register(self.connection,profile)['purposes'][-1],'public_read')
  self.assertEqual(self.connection.execute("SELECT purpose,enabled FROM appointment_system.caller_logins WHERE login_role='abs_setup_public_read'").fetchone(),('public_read',True))
  self.assertEqual(self.connection.execute("SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid JOIN pg_roles l ON l.oid=m.member "
                                           "WHERE l.rolname='abs_setup_public_read'").fetchall(),[('appointment_system_public_read_access',)])

 def identities(self,connection=None):
  return (connection or self.connection).execute("SELECT subject,email,audience,capabilities,enabled FROM appointment_system.control_company_identities "
   "WHERE subject IN ('plug-team','plug-client') ORDER BY subject").fetchall()

 def test_company_enrolment_makes_the_two_plug_identities_once_with_no_password(self):
  setup.initialize(self.connection,self.installation,self.business)
  # 062 already made them for the installation `initialize` configured; enrolment confirms them and changes nothing.
  first=setup.enroll(self.connection,self.installation)
  self.assertEqual((first['status'],first['identities']),('enrolled',['plug-team','plug-client']))
  rows=self.identities();audience='installation:'+self.facts['installation_id']
  self.assertEqual([row[0] for row in rows],['plug-client','plug-team'])
  for row in rows:
   self.assertEqual(row[2:],(audience,['service_controller','obligation_handler'],True))
   self.assertEqual(row[1],self.facts['owners']['agency_email'])
  self.connection.execute("DELETE FROM appointment_system.control_company_identities WHERE subject IN ('plug-team','plug-client')")
  made=setup.enroll(self.connection,self.installation);self.assertEqual((made['status'],made['changed']),('enrolled',True))
  self.assertEqual(self.identities(),rows)
  again=setup.enroll(self.connection,self.installation);self.assertEqual((again['status'],again['changed']),('enrolled',False))
  self.assertEqual(self.connection.execute('SELECT count(*) FROM appointment_system.company_credentials').fetchone()[0],0)
  self.assertEqual(self.connection.execute('SELECT count(*) FROM appointment_system.control_company_sessions').fetchone()[0],0)

 def test_two_company_enrolments_at_once_make_each_identity_once(self):
  setup.initialize(self.connection,self.installation,self.business)
  self.connection.execute("DELETE FROM appointment_system.control_company_identities WHERE subject IN ('plug-team','plug-client')")
  def enroll(index):
   with self.connect() as connection:return setup.enroll(connection,self.installation)['changed']
  with ThreadPoolExecutor(max_workers=2) as workers:outcomes=list(workers.map(enroll,(1,2)))
  self.assertCountEqual(outcomes,[True,False]);self.assertEqual(len(self.identities()),2)

 def test_company_enrolment_needs_the_installed_specification(self):
  with self.assertRaisesRegex(setup.SetupError,'installation_mismatch'):setup.enroll(self.connection,self.installation)
  self.assertEqual(self.identities(),[])

 def worker_release(self):
  return self.connection.execute('SELECT release_digest,active_run,active_until FROM appointment_system.worker_release').fetchall()

 def test_bind_worker_binds_the_installed_release_once_and_leaves_its_own_row_alone(self):
  # 2.0.0-rc.2 (RD-176): without this step a new installation's worker answered release_mismatch at every run.
  with self.assertRaisesRegex(setup.SetupError,'installation_mismatch'):setup.bind_worker(self.connection,self.installation,'a'*64)
  self.assertEqual(self.worker_release(),[])
  setup.initialize(self.connection,self.installation,self.business)
  first=setup.bind_worker(self.connection,self.installation,'a'*64)
  self.assertEqual(first,{'status':'bound','before':'absent','changed':True,'release_digest':'a'*64})
  self.assertEqual(self.worker_release(),[('a'*64,None,None)])
  # The worker's own run would hold the row; binding the same release again must not end it.
  run=uuid.uuid4()
  self.connection.execute("UPDATE appointment_system.worker_release SET active_run=%s,active_until=now()+interval '90 seconds'",(run,))
  again=setup.bind_worker(self.connection,self.installation,'a'*64)
  self.assertEqual(again,{'status':'bound','before':'same','changed':False,'release_digest':'a'*64})
  self.assertEqual(self.worker_release()[0][:2],('a'*64,run))
  moved=setup.bind_worker(self.connection,self.installation,'b'*64)
  self.assertEqual(moved,{'status':'bound','before':'other','changed':True,'release_digest':'b'*64})
  self.assertEqual(self.worker_release(),[('b'*64,None,None)])

 def test_bind_worker_needs_the_schema_owner(self):
  setup.initialize(self.connection,self.installation,self.business)
  web=self.facts['database_targets']['web']['role']
  with self.connect() as other:
   other.execute(sql.SQL('SET SESSION AUTHORIZATION {}').format(sql.Identifier(web)))
   with self.assertRaisesRegex(setup.SetupError,'setup_owner_required'):setup.bind_worker(other,self.installation,'a'*64)
  self.assertEqual(self.worker_release(),[])

if __name__=='__main__':unittest.main(verbosity=2)
