"""S12: nothing written for v1 and v2 reads or shows a format 3 document."""
from contextlib import contextmanager
from datetime import datetime,timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock,patch
from uuid import uuid4
import hashlib
import json
import subprocess
import time
from appointment_system.backup import database
from appointment_system.backup.database import INVARIANTS,migration_hashes
from appointment_system.backup.protocol import INVARIANT_NAMES,Identity,invariant_digest
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .plug_fixtures import lease
from .settings_v3_cases import provider,service
from .sql_settings_v3 import UNSUPPORTED,SettingsV3Fixture,booking_profile,full_profile

ROLES={'web':'appointment_system_web','staff':'abs_staff','worker':'abs_worker','backup':'abs_backup',
       'maintenance':'abs_maintenance','journal':'abs_journal'}
SESSION="'"+'a'*64+"','client','https://practice.example.test'"
NOW="clock_timestamp()";LATER="clock_timestamp()+interval '1 hour'";OPERATION="'"+str(uuid4())+"'"
# Nothing public is closed by version any more: available_times and reserve_configured_checkout answer
# format 3 since 043 (tests/test_sql_booking_v3.py); since 044 public_policy answers a narrow format 3
# shape without the document and api_scheduling_snapshot is gone (tests/test_sql_staff_v3.py).
# Ruling W-R1 (065, changed behaviour): the format 3 policy also carries `read`, the public read's own body.
POLICY_KEYS={'settings_version','server_now','schedule_browsing_open','booking_verification_policy_hash','required_contacts','booking_verification',
             'read'}
# The staff entries answer format 3 since 044; an unknown session is refused as a session, not by version.
STUDIO_CALLS=("SELECT appointment_system.studio_appointment_cancel("+SESSION+","+OPERATION+",gen_random_uuid(),1,'Synthetic reason');",
              "SELECT appointment_system.studio_appointment_detail("+SESSION+",gen_random_uuid());",
              "SELECT appointment_system.studio_appointment_reschedule("+SESSION+","+OPERATION+",gen_random_uuid(),1,'Synthetic reason',"+LATER+");",
              "SELECT appointment_system.studio_calendar_close("+SESSION+","+OPERATION+",'Synthetic reason',"+NOW+","+LATER+");",
              "SELECT appointment_system.studio_calendar_close_resource("+SESSION+","+OPERATION+",'Synthetic reason',"+NOW+","+LATER+",'asha');",
              "SELECT appointment_system.studio_calendar_list("+SESSION+",current_date,NULL);",
              "SELECT appointment_system.studio_time_context("+SESSION+");")
HOOKS=('direct_note','self_service','Asha ji','email_budget','hours_and_leave')
# P1-R2: every web entry that admits an enquiry, sends its code or verifies it. A whole valid start
# first, so the refusal is of the action itself and not of a malformed call.
ENQUIRY='SELECT appointment_system.api_start_enquiry('+literal(str(uuid4()))+",repeat('a',64),repeat('b',64),"+\
    literal({'email':'visitor@example.test','name':'Synthetic Visitor','message':'Synthetic question'})+\
    "::jsonb,repeat('c',64),repeat('d',120),repeat('e',64),'receipt-key','code-key');"
ENQUIRY_CALLS=(ENQUIRY,
               "SELECT appointment_system.start_enquiry(gen_random_uuid(),repeat('a',64),repeat('b',64),'{}'::jsonb,repeat('c',64),repeat('d',120),repeat('e',64));",
               "SELECT appointment_system.api_resend_enquiry(gen_random_uuid(),repeat('a',64),gen_random_uuid(),2,repeat('c',64),repeat('d',120),'code-key');",
               "SELECT appointment_system.resend_enquiry(gen_random_uuid(),repeat('a',64),gen_random_uuid(),2,repeat('c',64),repeat('d',120));",
               "SELECT appointment_system.verify_enquiry(gen_random_uuid(),repeat('a',64),1,repeat('c',64));")


class EveryRole(SettingsV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for purpose,role in ROLES.items():
            cls.db.scalar("SELECT appointment_system.provision_login("+literal(role)+","+literal(purpose)+");")


class ClosedSQL(EveryRole):
    def test_the_narrowed_policy_answer_carries_none_of_the_hooks(self):
        result=self.db.sql('SELECT appointment_system.public_policy();',role='appointment_system_web')
        answer=json.loads(result.stdout)
        self.assertEqual((set(answer),answer['settings_version']),(POLICY_KEYS,3))
        # Ruling W-R1 (065, changed behaviour): `read` is the public read itself (its names and its null `direct_note`
        # are public by design, spec S13); everything else of the answer carries none of the hooks, and the private
        # members stay out of the read too.
        rest=json.dumps({key:value for key,value in answer.items() if key!='read'},ensure_ascii=False)
        for hook in HOOKS:self.assertNotIn(hook,rest+result.stderr)
        for private in ('self_service','email_budget','hours_and_leave'):
            self.assertNotIn(private,json.dumps(answer['read'],ensure_ascii=False))
        self.assertEqual(answer['read']['contract'],1)
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.api_scheduling_snapshot(timestamptz,timestamptz)') IS NULL;"),'t')

    def test_no_enquiry_is_admitted_sent_a_code_or_verified_on_format_3_while_the_switch_is_off(self):
        # Changed behaviour (G5, 066): the email-code enquiry is admitted on format 3 while `site.enquiry` is on
        # (tests/test_sql_converted_sites.py); with it off nothing is admitted, sent or verified, as before.
        self.use(self.document|{'site':self.document['site']|{'enquiry':False}},rows=False)
        before=self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;')
        for statement in ENQUIRY_CALLS:
            with self.subTest(statement[:60]):
                self.refused('P0422',UNSUPPORTED,statement,role='appointment_system_web')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;'),before)

    def test_the_same_enquiry_calls_still_answer_before_format_3(self):
        # Before format 3 is a version 1 document (VR's `forget_to_version_1`; `forget_format_3` saves format 3 since chunk 03).
        self.forget_to_version_1();before=self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;')
        started=self.db.sql('BEGIN;'+ENQUIRY+'ROLLBACK;',role='appointment_system_web').stdout.strip()
        self.assertEqual(json.loads(started)['code'],'ok')
        for statement in ENQUIRY_CALLS[1:]:
            with self.subTest(statement[:60]):
                answer=self.db.value(statement,role='appointment_system_web')
                self.assertNotEqual(answer.get('code'),'ok')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;'),before)

    def test_the_public_policy_entry_itself_fails_closed(self):
        # Chunk 03 (lane V, plan 8.1): 073 drops `entry_public_policy` (the version 1/2 policy); the policy a format 3
        # document is served by is `public_policy`'s own, and an older document is refused there (`test_sql_v12_retired`).
        self.refused('42883','function appointment_system.entry_public_policy() does not exist',
                     'SELECT appointment_system.entry_public_policy();',role='postgres')

    def test_each_studio_entry_no_longer_refuses_by_version_for_staff_and_company(self):
        # An unknown session is refused as a session on any version; the format 3 meanings are in test_sql_staff_v3.
        # The company login reaches them only with the owner scope's support marker (the plug's owner-scope actions).
        support="'"+'a'*64+"','client',"+literal(self.declared['origin']+'/company/booking-support')
        # Since 064 the studio's old staff login reaches no function (security review L3), and the whole-day closure is in
        # no login's list (the plug closes time per provider); both are refused before any version is read.
        for statement in STUDIO_CALLS:
            with self.subTest(role='abs_staff',statement=statement[:60]):
                # 073 (chunk 03, lane V): the two dropped ones meet no function; the rest are refused by the grant.
                gone='studio_calendar_close(' in statement or 'studio_time_context(' in statement
                with self.assertRaisesRegex(AssertionError,'does not exist' if gone else 'permission denied'):self.db.value(statement,role='abs_staff')
            with self.subTest(role='abs_company',statement=statement[:60]):
                # Chunk 02's security review L2 (068): the time context is in no login's list either (nothing calls it).
                # Chunk 03 (lane V, plan 8.1): 073 drops both (the whole-day closure and the time context are version 1/2
                # paths), so the company login meets no function at all.
                if 'studio_calendar_close(' in statement or 'studio_time_context(' in statement:
                    with self.assertRaisesRegex(AssertionError,'does not exist'):self.db.value(statement.replace(SESSION,support),role='abs_company')
                else:
                    self.assertEqual(self.db.value(statement.replace(SESSION,support),role='abs_company'),{'code':'access_unavailable'})

    def test_an_agency_session_stays_off_the_booking_address_on_format_3(self):
        self.db.sql("INSERT INTO appointment_system.studio_identities(role,subject) VALUES('agency','synthetic-agency') ON CONFLICT DO NOTHING;")
        subject=self.db.scalar("SELECT subject FROM appointment_system.studio_identities WHERE role='agency';")
        origin=self.declared['origin'];digest='c'*64
        self.db.sql("INSERT INTO appointment_system.studio_sessions(digest,role,subject,client_id,origin,expires_at) VALUES('"+digest+"','agency',"+literal(subject)+",'client',"+literal(origin)+",clock_timestamp()+interval '1 hour');")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.studio_sessions WHERE digest='"+digest+"';")
        statement="SELECT appointment_system.staff_actor('"+digest+"','client',"+literal(origin)+",'booking') IS NULL;"
        self.assertEqual(self.db.scalar(statement),'t')
        # Chunk 03, plan 8.1 (072's staff_actor): the 1.x studio sessions that a version 1 document let in are retired,
        # so it stays off there too (the fixture's `forget_format_3` now saves format 3: lane VR's `forget_to_version_1`).
        self.forget_to_version_1()
        self.assertEqual(self.db.scalar(statement),'t')

    def test_fields_format_3_keeps_with_the_same_meaning_still_answer(self):
        self.assertEqual(self.db.scalar('SELECT appointment_system.current_business()->>\'timezone\';'),'Asia/Kolkata')
        self.assertTrue(self.db.scalar('SELECT appointment_system.verification_policy(appointment_system.current_business());'))
        self.assertEqual(self.settings()['settings'],self.document)
        self.assertEqual(self.db.value('SELECT appointment_system.current_business()->\'email_budget\';')['daily'],200)

    def test_new_functions_run_only_for_the_company_role_and_never_for_public(self):
        names=('company_save_settings(text,text,uuid,bigint,jsonb,text)','save_provider_profile(text,text,uuid,text,bigint,jsonb,text)',
               'company_provider_profile(text,text)')
        for name in names:
            signature='appointment_system.'+name
            self.assertEqual(self.db.scalar("SELECT has_function_privilege('abs_company',"+literal(signature)+",'EXECUTE');"),'t')
            for role in ROLES.values():
                self.assertEqual(self.db.scalar("SELECT has_function_privilege("+literal(role)+","+literal(signature)+",'EXECUTE');"),'f')
            self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE p.oid="+literal(signature)+"::regprocedure AND a.grantee=0;"),'0')
            self.assertEqual(self.db.scalar("SELECT prosecdef AND 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(proconfig) FROM pg_proc WHERE oid="+literal(signature)+"::regprocedure;"),'t')

    def test_every_function_of_this_change_is_closed_to_public(self):
        source=(Path(__file__).parents[1]/'engine/appointment_system/migrations/041_settings_format_3.sql').read_text()
        names=sorted({line.split('appointment_system.')[1].split('(')[0] for line in source.splitlines() if line.startswith('CREATE FUNCTION')})
        self.assertGreater(len(names),25)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN ("+','.join(literal(name) for name in names)+") AND a.grantee=0;"),'0')

    def test_her_rows_are_private_to_the_save_and_readable_only_by_backup(self):
        for table in ('provider_profiles','provider_profile_actions'):
            name=literal('appointment_system.'+table)
            for role in ('appointment_system_web','abs_staff','abs_worker','abs_company','abs_maintenance','abs_journal'):
                self.assertEqual(self.db.scalar("SELECT has_table_privilege("+literal(role)+","+name+",'SELECT,INSERT,UPDATE,DELETE');"),'f')
            self.assertEqual(self.db.scalar("SELECT has_table_privilege('abs_backup',"+name+",'SELECT');"),'t')
            self.assertEqual(self.db.scalar("SELECT has_table_privilege('abs_backup',"+name+",'UPDATE');"),'f')

    def test_her_tables_are_in_the_backed_up_schema_and_the_shipped_inventory(self):
        inventory=json.loads((Path(__file__).parents[1]/'database/relations.json').read_text())
        installed=self.db.value("SELECT jsonb_agg(n.nspname||'.'||c.relname ORDER BY c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='appointment_system' AND c.relkind IN ('r','p') AND NOT c.relispartition;")
        self.assertEqual(sorted(inventory),installed)
        self.assertIn('appointment_system.provider_profiles',inventory)
        self.assertIn('appointment_system.provider_profile_actions',inventory)

    def test_an_action_without_a_reason_can_only_be_format_3(self):
        statement=("INSERT INTO appointment_system.company_configuration_actions(operation_id,actor,expected_revision,configuration_revision,settings_digest,specification,reason,result) "
                   "VALUES(gen_random_uuid(),'test',1,2,'"+'a'*64+"','{\"version\":2}'::jsonb,NULL,'{}'::jsonb);")
        self.refused('23514','new row for relation "company_configuration_actions" violates check constraint "company_configuration_actions_reason_required"',statement,role='postgres')


class CutOverSQL(EveryRole):
    """A first format 3 save in flight: nothing may read the older document past it (S12). Since chunk 03 (plan 8.1, 072)
    that save is the operator's alone, the move's step 6 (tools/install/move.py): its settings and her profile in one
    transaction, as the maintenance login. The older document is a version 1 one (lane VR's `forget_to_version_1`)."""

    def setUp(self):
        super().setUp();self.forget_to_version_1()
        # A checkout admitted on the older document, from a page drawn before the save.
        self.context=self.place_context();self.request=str(uuid4());self.receipt='e'*64
        version=self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')
        self.payload={'request_id':self.request,'full_name':'Synthetic Visitor','email':'visitor@example.test','phone':'+919876543212',
                      'service_id':'consultation','quote_version':version,'starts_at':'2030-01-07T10:00:00+05:30','questions':1,
                      'birth_date':None,'birth_time':'','birth_place':'','notes':''}
        self.fingerprint=fingerprint(self.payload)
        admitted=self.db.scalar('SELECT appointment_system.admit_checkout('+','.join(literal(value) for value in
                                (self.context,self.request,self.receipt,self.fingerprint))+');',role='appointment_system_web')
        self.assertEqual(admitted,'pending')
        # She is bookable the moment the save commits: paid at the consultation, her route needs no account (051, 054),
        # and her calendar is connected for Google Meet (047). The first format 3 save creates her empty row; the same
        # transaction fills her hours.
        self.document['site']['online_payment']=False;self.calendar('asha')
        self.held('SELECT appointment_system.operator_save_settings('+literal(str(uuid4()))+','+literal(self.document)+'::jsonb,NULL);'
                  'SELECT appointment_system.operator_save_profile('+literal(str(uuid4()))+",'asha',"+literal(booking_profile())+
                  "::jsonb,'Settings moved to format 3');",role='abs_maintenance')

    def test_availability_waits_for_the_save_and_then_answers_in_the_v3_shape(self):
        # Without the wait it would answer from the older document; after it, format 3 answers.
        started=time.monotonic()
        answer=self.db.value("SELECT appointment_system.available_times('asha-first',current_date+2,1);",role='appointment_system_web')
        self.assertGreater(time.monotonic()-started,1)
        self.assertEqual((answer['settings_version'],answer['service']['provider_id']),(3,'asha'))
        self.assertTrue(answer['slots'])

    def test_checkout_waits_for_the_save_and_then_tells_the_older_page_to_refresh(self):
        started=time.monotonic()
        answer=self.db.value('SELECT appointment_system.reserve_configured_checkout('+','.join(literal(value) for value in
                             (self.context,self.request,self.receipt,self.fingerprint))+','+literal(self.payload)+'::jsonb,NULL);',
                             role='appointment_system_web')
        self.assertGreater(time.monotonic()-started,1)
        self.assertEqual(answer,{'code':'upgrade_required'})
        self.assertEqual(self.db.scalar('SELECT outcome FROM appointment_system.checkout_admissions WHERE request_id='+literal(self.request)+';'),'rejected')

    def test_an_enquiry_never_waits_for_the_save(self):
        # Unlike booking, enquiries stay off the settings row (M/030): this one, admitted before the
        # save commits, is ordered before it. Rolled back so no row outlives the test.
        started=time.monotonic()
        answer=self.db.sql('BEGIN;'+ENQUIRY+'ROLLBACK;',role='appointment_system_web').stdout.strip()
        self.assertLess(time.monotonic()-started,2)
        self.assertEqual(json.loads(answer)['code'],'ok')

    def test_the_public_policy_waits_for_the_save_and_then_answers_the_narrow_v3_shape(self):
        # 044 takes the settings locks before choosing, so it waits for the v1 to v3 save and then sees it.
        started=time.monotonic()
        answer=self.db.value('SELECT appointment_system.public_policy();',role='appointment_system_web')
        self.assertGreater(time.monotonic()-started,1)
        self.assertEqual((set(answer),answer['settings_version'],answer['required_contacts']),(POLICY_KEYS,3,['phone']))


class StaysOpenSQL(EveryRole):
    """S12's last row: the same keys with the same meaning, so these keep answering on format 3."""

    def setUp(self):
        super().setUp()
        self.document|={'booking_verification':{'email':True,'sms':False},'required_contacts':['email','phone'],
                        'email_budget':{'daily':200,'rolling':1000,'verification_daily':10,'verification_rolling':50}}
        self.use(self.document)
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        # Since 064 these staff functions are reached only as the plug reaches them: the company login, in the owner
        # scope of a lease (plug_actions._staff_call); the studio's own staff login reaches none of them.
        sub=str(uuid4());session,_,client,place=lease(self.db,role='master',sub=sub)
        self.addCleanup(self.db.sql,'DELETE FROM appointment_system.control_company_sessions WHERE token_hash='+literal(session)+';'
                        'DELETE FROM appointment_system.plug_leases WHERE sub='+literal(sub)+';')
        self.staff=literal(session)+','+literal(client)+','+literal(place)

    def policy(self):
        return self.db.scalar('SELECT appointment_system.verification_policy(appointment_system.current_business());')

    def reference(self,booking):
        return self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id='+literal(booking)+';')

    def code_job(self):
        started=self.db.value('SELECT appointment_system.start_booking_verification('+literal(self.place_context())+','+literal(str(uuid4()))+
            ",'visitor@example.test','"+'a'*64+"','"+'e'*100+"','"+'b'*64+"','k1');",role='appointment_system_web')
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.booking_verification_challenges CASCADE;')
        self.assertEqual((started['code'],started['booking_verification_policy_hash']),('ok',self.policy()))
        return started['mail_job_id']

    def test_the_owner_still_reads_her_own_document(self):
        self.assertEqual(self.settings()['settings'],self.document)

    def test_the_month_calendar_still_reads_the_timezone(self):
        answer=self.db.value('SELECT appointment_system.studio_calendar_month('+self.staff+',current_date);',role='abs_company')
        self.assertEqual((answer['code'],answer['timezone']),('ok','Asia/Kolkata'))

    def test_the_verification_policy_is_the_digest_of_the_same_two_keys(self):
        older=self.db.scalar('SELECT appointment_system.verification_policy('+literal({'booking_verification':self.document['booking_verification'],'required_contacts':self.document['required_contacts']})+'::jsonb);')
        self.assertEqual(self.policy(),older)

    def test_the_verification_lock_still_reads_the_email_switch(self):
        context=self.place_context()
        statement='SELECT appointment_system.lock_booking_verification_context('+literal(context)+');'
        self.assertEqual(self.db.value(statement)['policy_digest'],self.policy())
        self.document|={'booking_verification':{'email':False,'sms':False},'required_contacts':['phone']};self.use(self.document)
        self.assertEqual(self.db.value(statement),{'code':'verification_not_required'})

    def test_a_booking_code_job_is_claimed_and_not_suppressed(self):
        job=self.code_job()
        claimed=self.db.value('SELECT appointment_system.claim_booking_code('+literal(job)+');',role='abs_worker')
        self.assertEqual((claimed['id'],claimed['state']),(job,'processing'))
        # A bad cipher stops it just after the check that would suppress an obsolete job.
        statement='SELECT appointment_system.begin_booking_code('+literal(job)+','+literal(claimed['lease_token'])+",'short','"+'c'*64+"','{}'::jsonb);"
        self.assertEqual(self.db.scalar(statement,role='abs_worker'),'')
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.booking_verification_mail WHERE id='+literal(job)+';'),'processing')

    def test_a_booking_snapshot_still_carries_its_verification_policy(self):
        booking=self.place_booking('asha')
        self.assertEqual(self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking)+');')['verification_policy_revision'],self.policy())

    def test_the_booking_lookup_still_reads_whether_an_email_is_required(self):
        reference=self.reference(self.place_booking('asha'))
        answer=self.db.value('SELECT appointment_system.studio_booking_lookup('+self.staff+','+literal(reference)+');',role='abs_company')
        self.assertEqual((answer['code'],answer['contact_email_required']),('ok',True))

    def test_a_support_change_still_reads_whether_an_email_is_required(self):
        reference=self.reference(self.place_booking('asha'))
        def change(email):
            return self.db.value('SELECT appointment_system.studio_support_change('+self.staff+','+literal(str(uuid4()))+','+literal(reference)+
                ",1,'contact_correction','Synthetic correction',NULL,"+literal(email)+",'+919876543219');",role='abs_company')['code']
        self.assertEqual(change(None),'invalid_change')
        self.assertEqual(change('visitor@example.test'),'support_verification_unavailable')

    def test_the_sending_allowance_still_reads_the_email_budget(self):
        self.db.scalar('SELECT appointment_system.configure_mail_connection('+literal({'account_id':'synthetic-team','active_key_id':'k2','retained_keys':['k2'],'legacy_identities':[]})+'::jsonb,20,600);')
        self.addCleanup(self.db.sql,'DELETE FROM appointment_system.mail_connection;')
        statement="SELECT coalesce(appointment_system.reserve_delivery_budget('booking_code',"+literal(self.code_job())+"),'reserved');"
        self.assertEqual(self.db.scalar(statement),'reserved')
        self.document['email_budget']={'daily':0,'rolling':0,'verification_daily':0,'verification_rolling':0};self.use(self.document)
        self.assertEqual(self.db.scalar(statement),'email_budget_unconfigured')


class InvariantSQL(SettingsV3Fixture):
    def counts(self):
        answer=self.db.value(INVARIANTS);self.assertEqual(set(answer),set(INVARIANT_NAMES));return answer

    def test_a_saved_format_3_installation_holds_every_invariant(self):
        self.place_booking('asha',state='cancelled')
        self.assertEqual(set(self.counts().values()),{0})

    def test_a_missing_or_extra_row_breaks_the_pairing_and_older_installations_have_none(self):
        self.db.sql("DELETE FROM appointment_system.provider_profiles WHERE provider_id='asha';")
        self.assertEqual(self.counts()['provider_profile_mismatch'],1)
        self.db.sql("INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('asha','test'),('stray','test');")
        self.assertEqual(self.counts()['provider_profile_mismatch'],1)
        # The older installation is a version 1 one: the fixture's `forget_format_3` saves format 3 since chunk 03 (VR).
        self.forget_to_version_1()
        self.assertEqual(self.counts()['provider_profile_mismatch'],0)
        self.db.sql("INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('stray','test');")
        self.assertEqual(self.counts()['provider_profile_mismatch'],1)

    def test_a_format_3_booking_must_name_a_provider_of_its_document(self):
        self.place_booking('nobody',state='cancelled')
        self.assertEqual(self.counts()['booking_not_on_provider'],1)

    def test_an_older_booking_is_outside_that_invariant(self):
        self.forget_to_version_1()
        self.place_booking('default',state='cancelled')
        self.assertEqual(self.counts()['booking_not_on_provider'],0)

    def test_shown_only_while_active(self):
        self.document['providers'].append(provider('bina',status='archived',shown=True))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document)
        self.assertEqual(self.counts()['provider_shown_not_active'],1)

    def test_the_restore_proof_passes_on_format_3_with_only_the_encryption_step_replaced(self):
        # test_sql_backup proves the same path through the native age tool, when a computer has one.
        self.save_profile(full_profile(),reason='Owner updated her hours')
        ledger=migration_hashes(Path(__file__).parents[1]/'engine/appointment_system/migrations')
        tables=json.loads((Path(__file__).parents[1]/'database/relations.json').read_text())
        counts=dict(zip(tables,map(int,self.db.sql(''.join('SELECT count(*) FROM '+table+';\n' for table in tables)).stdout.split())))
        state=self.db.value('SELECT to_jsonb(p) FROM appointment_system.control_product_state p;')
        scope=Identity(self.declared['installation_id'],self.declared['project_id'],self.declared['environment'],'practice@example.test','a'*64)
        major=int(self.db.scalar('SHOW server_version_num;'))//10000
        self.db.scalar("SELECT appointment_system.provision_login('abs_backup','backup');")
        dump=subprocess.run(['docker','exec','--user','postgres',self.db.name,'pg_dump','-U','abs_backup','-d','postgres','--format=custom',
            '--schema=appointment_system','--no-owner','--no-privileges'],capture_output=True,timeout=45,check=True).stdout
        manifest=dict(version=1,purpose='database-export',**scope.fields(),source_commit='b'*40,source_run='12345',source_attempt='1',
            archive_name='appointment-'+scope.installation_id+'-12345-1.dump.age',archive_sha256=hashlib.sha256(dump).hexdigest(),archive_bytes=len(dump),
            created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),schemas=['appointment_system'],database_contract=2,
            postgres_major=major,migrations=ledger,table_counts=counts,restore_generation=state['restore_generation'],
            generation_sequence=str(state['generation_sequence']))
        @contextmanager
        def plain_archive(*_):yield BytesIO(dump)
        # Every count is one docker exec on this harness; the 30-second count budget is for a real host.
        steady=Mock(monotonic=lambda:0,sleep=time.sleep)
        with patch.object(database,'authenticated_archive',plain_archive),patch.object(database,'time',steady),patch.object(database,'restore_stream',lambda archive,stdin:stdin.write(archive.read())):
            proof=database.validate_archive('unused',scope,manifest,'unused','unused',ledger)
        self.assertEqual(proof,{'migration_count':len(ledger),'invariants_digest':invariant_digest(),'restored_authority':'off_new_generation'})
