"""P2 on a real database: Google Meet on her own calendar under format 3 (plan chunk 04 part A, §6), all invented.

Migration 046: the private calendar map names providers on format 3 (A1a), the delivery finish refuses
a format 3 Meet outcome without her declared calendar (A1b) and the owner's Google status names her
from the saved document (A1c). Bookings are real format 3 bookings confirmed through the real payment
path (BookingV3Fixture.paid()), so the confirmation queues its jobs as it does for a visitor.
"""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
import json
import re
import unittest
from psycopg.types.json import Jsonb
from appointment_system.google_oauth import RESOURCE_SCOPES
# Chunk 03 (J10, lane VP): the engine refuses a version 1 or 2 document; its reader moved, unchanged, to tools/format3/legacy.py.
from tools.format3 import legacy
from tools.checks.sql_target import literal
from appointment_system.serialization import fingerprint
from .fixtures import business
from .settings_v3_cases import IN_PERSON,provider
from .sql_store import IsolatedStore
from .test_resource_booking import resource_business
from .test_sql_staff_v3 import CLIENT,ROLES,StaffV3Fixture

MIGRATIONS=Path(__file__).parents[1]/'engine/appointment_system/migrations'
SOURCE=MIGRATIONS/'046_format_3_meet.sql'
MEET='https://meet.google.com/abc-defg-hij'
# Her notification addresses, as an installation declares them before any map (decision D3).
NOTIFY={name:name+'@example.test' for name in ('asha','bina','cara','dina','zed')}
STATUS_KEYS={'resource','connected','reconnect_required','spreadsheet_id'}
FAULTS=(('an unknown provider',{'dora':'dora@example.test'},{'dora':'dora@example.test'}),
        ('an address in capitals',{'asha':'Asha@example.test'},{'asha':'Asha@example.test'}),
        ('an address other than her notification address',{'asha':'asha@example.test'},{'asha':'other@example.test'}),
        ('two providers on one address',{'asha':'asha@example.test','bina':'asha@example.test'},{'asha':'asha@example.test','bina':'asha@example.test'}))


class MeetV3Fixture(StaffV3Fixture):
    """A saved format 3 document (meeting google_meet), her notification address declared, no map yet,
    a worker and a signed-in studio owner. The installation is put back after every test."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        self.initial=self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        self.addCleanup(self.forget_calendars)
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_resources,appointment_system.google_resource_grants CASCADE;')
        self.install(NOTIFY)
        self.worker=IsolatedStore(self.db,'abs_worker');self.company=IsolatedStore(self.db,'abs_company')

    def paid(self,**changes):
        """Under google_meet she is bookable only with her calendar connected (047, 054 public_read_provider_ready), which
        this module's set-up removes: it is arranged for the checkout and removed again unless the test had set it up,
        so every test still starts its Google state from nothing."""
        present=self.db.scalar("SELECT count(*) FROM appointment_system.google_resources WHERE resource='calendar_asha';")=='1'
        if not present:self.calendar('asha')
        try:return super().paid(**changes)
        finally:
            if not present:
                self.db.sql("DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';"
                            "DELETE FROM appointment_system.google_resource_grants WHERE owner_role='doctor-asha';")

    def forget_calendars(self):
        """Exactly what this module adds: her resources, their attempts and links, doctor grants, the map."""
        self.db.sql("DELETE FROM appointment_system.google_resource_owner_links WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resource_attempts WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resources WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resource_grants WHERE owner_role ~ '^doctor-';"
                    'UPDATE appointment_system.installation SET specification='+literal(self.initial)+'::jsonb WHERE singleton;')

    # Arranging the installation directly (the owner's set-up step has its own tests below).
    def install(self,notifications,calendars=None):
        spec=self.initial|{'resource_notifications':notifications}|({} if calendars is None else {'resource_calendars':calendars})
        self.db.sql('UPDATE appointment_system.installation SET specification='+literal(spec)+'::jsonb WHERE singleton;')

    def declare(self,*providers):
        self.install(NOTIFY,{name:NOTIFY[name] for name in providers})

    def installed(self):
        return self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')

    def map_statement(self,calendars,expected=None):
        expected=expected or self.db.scalar('SELECT appointment_system.settings_digest(specification) FROM appointment_system.installation WHERE singleton;')
        return 'SELECT appointment_system.configure_resource_calendars('+literal(expected)+','+literal(calendars)+'::jsonb);'

    def closed(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')

    def opened(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true;')

    def valid(self,calendars,document,notifications=None):
        manifest=self.initial|{'resource_notifications':NOTIFY if notifications is None else notifications,'resource_calendars':calendars}
        return self.db.scalar('SELECT appointment_system.resource_calendar_map_valid('+literal(manifest)+'::jsonb,'+literal(document)+'::jsonb);')

    def with_providers(self):
        """The saved document with a draft and an archived provider beside her."""
        self.document['providers']+=[provider('bina',status='draft',shown=False),provider('cara',status='archived',shown=False)]
        self.use(self.document)
        return self.document

    # The worker's side.
    def calendar_job(self,booking,kind,revision):
        return self.db.scalar("SELECT id::text FROM appointment_system.delivery_jobs WHERE recipient_role='calendar' AND booking_id="+
                              literal(booking['booking'])+' AND kind='+literal(kind)+' AND booking_revision='+str(revision)+';')

    def take(self,booking,kind='booking_calendar',revision=1):
        """Claims exactly this job through the real lane: every other calendar job waits a day."""
        target=self.calendar_job(booking,kind,revision)
        self.assertIsNotNone(target,(kind,revision))
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()+interval '1 day' WHERE recipient_role='calendar' AND id<>"+
                    literal(target)+" AND state IN ('pending','retry_wait');")
        job=self.worker.claim_google_delivery('calendar')
        self.assertEqual((job['id'],job['kind'],job['booking_revision']),(target,kind,revision))
        return job

    def event(self,job):
        return self.db.scalar('SELECT appointment_system.calendar_event_identity(id,'+str(job['booking_revision'])+',calendar_protocol) '
                              'FROM appointment_system.bookings WHERE id='+literal(job['booking_id'])+';')

    def deliver(self,job,state,*,meet=None,error=None):
        provider_id=self.event(job) if job['kind']=='booking_calendar' and state in ('done','waiting') else None
        return self.worker.finish_google_delivery(job,state,provider_id,meet if meet is not None else (MEET if state=='done' and job['kind']=='booking_calendar' else None),error,15)

    def tamper(self,job,**paths):
        """Changes the claimed job's frozen snapshot, as only the schema owner could."""
        for path,value in paths.items():
            self.db.sql('UPDATE appointment_system.delivery_jobs SET payload=jsonb_set(payload,'+literal('{'+path.replace('__',',')+'}')+','+
                        literal(json.dumps(value))+'::jsonb) WHERE id='+literal(job['id'])+';')

    def written(self,booking):
        """Everything a finish can write for this booking."""
        return self.db.value('SELECT jsonb_build_object(\'jobs\',(SELECT jsonb_agg(to_jsonb(d) ORDER BY d.id) FROM appointment_system.delivery_jobs d WHERE d.booking_id='+
                             literal(booking['booking'])+'),\'meetings\',(SELECT jsonb_agg(to_jsonb(m) ORDER BY m.booking_revision) FROM appointment_system.meeting_events m WHERE m.booking_id='+
                             literal(booking['booking'])+'));')

    def job_row(self,identifier):
        return self.db.value('SELECT to_jsonb(d) FROM appointment_system.delivery_jobs d WHERE id='+literal(identifier)+';')

    def meetings(self,booking):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(booking_revision,state,meet_url) ORDER BY booking_revision),'[]'::jsonb) "
                             'FROM appointment_system.meeting_events WHERE booking_id='+literal(booking['booking'])+';')

    # The owner's Google page.
    def resources(self,*names):
        owners={'calendar':'practice@example.test','client_sheet':'practice@example.test','agency_sheet':'agency@example.test'}
        metadata={name:dict(owner_email=owners.get(name) or NOTIFY[name[9:]],active_client=CLIENT,retained_clients=[CLIENT]) for name in names}
        self.assertEqual(self.db.scalar('SELECT appointment_system.configure_google_resources('+literal(metadata)+'::jsonb);'),'t')

    def google_status(self,authority='company'):
        if authority=='company':
            return self.company._call('SELECT appointment_system.resource_connection_status(%s,%s,%s)',('company',self.token,CLIENT))
        return IsolatedStore(self.db,'abs_staff')._call('SELECT appointment_system.resource_connection_status(%s,%s,%s)',('staff',self.session,CLIENT))

    def connect(self,name):
        """Her one-time consent through the owner's real routes: start, consume, stage, finish."""
        attempt,grant,state,browser=str(uuid4()),str(uuid4()),uuid4().hex*2,uuid4().hex*2
        # Since 064 no login calls start_resource_consent (the plug starts consents through its connection link): the attempt
        # is recorded as that start records it; consume, stage and finish run as the company login, as before.
        self.assertIsNotNone(self.db.value('SELECT appointment_system.start_resource_consent('+','.join(literal(value) for value in
            ('company',self.token,self.csrf,CLIENT,attempt,'calendar_'+name,state,browser,'encrypted-attempt'*20,grant,CLIENT))+');'))
        self.assertEqual(self.company._call('SELECT appointment_system.consume_resource_consent(%s,%s,%s)',('company',state,browser))['resource'],'calendar_'+name)
        self.assertTrue(self.company._call('SELECT appointment_system.stage_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)',
            ('company',attempt,state,'synthetic-'+name,NOTIFY[name],'encrypted-grant'*20,Jsonb(sorted(RESOURCE_SCOPES['calendar'])),None)))
        return self.company._call('SELECT appointment_system.finish_resource_consent(%s,%s,%s,%s)',('company',self.token,self.csrf,attempt))


class MapSQL(MeetV3Fixture):
    """A1a: on format 3 the map names providers; each fault refuses; version 2 keeps its rule."""

    def test_the_map_names_providers_of_any_status_and_any_meeting_kind(self):
        document=self.with_providers()
        everyone={name:NOTIFY[name] for name in ('asha','bina','cara')}
        self.assertEqual(self.valid(everyone,document),'t')
        self.assertEqual(self.valid({},document),'t')
        for meeting in ({'meeting':'in_person','location':IN_PERSON},{'meeting':'internal'}):
            with self.subTest(meeting=meeting['meeting']):self.assertEqual(self.valid(everyone,document|meeting),'t')
        for label,calendars,notifications in FAULTS:
            with self.subTest(fault=label):
                self.assertEqual(self.valid(calendars,document,NOTIFY|notifications),'f')
        self.assertEqual(self.valid({'asha':NOTIFY['asha']},document,{}),'f')
        self.assertEqual(self.valid({'asha':NOTIFY['asha']},document|{'providers':{'asha':{}}}),'f')

    def test_version_2_keeps_its_rule_and_version_1_never_has_a_map(self):
        doctors={'first':'first@example.test','second':'second@example.test'}
        notifications=NOTIFY|doctors
        clinic=legacy.parse(resource_business())
        self.assertEqual(self.valid(doctors,clinic,notifications),'t')
        self.assertEqual(self.valid({'asha':NOTIFY['asha']},clinic,notifications),'f')
        self.assertEqual(self.valid(doctors,clinic|{'meeting':'google_meet'},notifications),'f')
        self.assertEqual(self.valid(doctors,clinic|{'version':3},notifications),'f')
        self.assertEqual(self.valid({'asha':NOTIFY['asha']},{'version':1,'providers':self.document['providers']}),'f')

    def test_set_up_accepts_a_map_of_active_draft_and_archived_providers_and_refuses_each_fault(self):
        document=self.with_providers()
        everyone={name:NOTIFY[name] for name in ('asha','bina','cara')}
        def fresh(notifications,calendars):
            manifest=self.initial|{'resource_notifications':notifications,'resource_calendars':calendars}
            return ('BEGIN;UPDATE appointment_system.installation SET specification='+literal(manifest)+'::jsonb WHERE singleton;'
                    # Her payment account (049) refers to her row and is kept against deletes: truncated with it, inside the
                    # rolled-back transaction.
                    'TRUNCATE appointment_system.provider_payment_accounts CASCADE;'
                    'DELETE FROM appointment_system.provider_profile_actions;DELETE FROM appointment_system.provider_profiles;DELETE FROM appointment_system.intake_settings;'
                    'SELECT appointment_system.configure_installation('+literal(manifest)+'::jsonb,'+literal(document)+"::jsonb,true)->>'policy_version';ROLLBACK;")
        self.assertRegex(self.db.sql(fresh(NOTIFY,everyone)).stdout.split()[-1],'^[a-f0-9]{64}$')
        for label,calendars,notifications in FAULTS:
            with self.subTest(fault=label):
                self.refused('23514','invalid installation settings',fresh(NOTIFY|notifications,calendars),role='postgres')
        self.assertEqual(self.installed(),self.initial|{'resource_notifications':NOTIFY})

    def test_the_owner_set_up_step_maps_saved_providers_refreshes_the_read_and_keeps_saved_owners(self):
        self.with_providers()
        everyone={name:NOTIFY[name] for name in ('asha','bina','cara')}
        self.refused('P0409','booking must be closed',self.map_statement(everyone),role='postgres')
        self.closed()
        for label,calendars,notifications in FAULTS:
            with self.subTest(fault=label):
                self.install(NOTIFY|notifications)
                self.refused('P0422','calendar mappings must match existing resources and preserve saved owners',self.map_statement(calendars),role='postgres')
        self.install(NOTIFY)
        self.db.sql("UPDATE appointment_system.public_read_state SET revision=repeat('0',64),changed_at='2000-01-01';")
        answer=self.db.value(self.map_statement({'asha':NOTIFY['asha']}))
        self.assertEqual(answer['resource_calendars'],{'asha':NOTIFY['asha']})
        stored=self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')
        self.assertEqual(stored,self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.public_read_document());'))
        self.assertNotEqual(stored,'0'*64)
        # G1b (065, gains section 3; changed behaviour): an entry added here names an active or draft provider, so the
        # archived cara is refused as a new entry; saved entries stay while their provider is listed.
        self.refused('P0422','calendar mappings must match existing resources and preserve saved owners',self.map_statement(everyone),role='postgres')
        working={name:NOTIFY[name] for name in ('asha','bina')}
        self.assertEqual(self.db.value(self.map_statement(working))['resource_calendars'],working)
        self.assertEqual(self.installed()['resource_calendars'],working)
        self.refused('P0422','calendar mappings must match existing resources and preserve saved owners',
                     self.map_statement({'bina':NOTIFY['bina']}),role='postgres')
        for role in ('appointment_system_web','abs_worker','abs_staff','abs_company'):
            with self.subTest(role=role):self.refused('42501','permission denied',self.map_statement(everyone),role=role)

    def test_the_format_3_save_keeps_a_map_and_the_older_save_keeps_version_2s_rule(self):
        self.with_providers();self.declare('asha','bina','cara')
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.assertTrue(self.save(changed)['saved'])
        self.install(NOTIFY|{'dora':'dora@example.test'},{'asha':NOTIFY['asha'],'dora':'dora@example.test'})
        changed['notice_minutes']=65
        self.refused('P0422','calendar resources must remain declared',self.save_statement(changed))
        self.declare('asha')
        clinic=legacy.parse(resource_business())
        older=('SELECT appointment_system.company_save_business_settings('+literal(self.token)+','+literal(self.csrf)+','+literal(str(uuid4()))+','+
               self.settings()['revision']+','+literal(clinic)+"::jsonb,'Older format change');")
        # Chunk 02's security review L2 (068): the version 1/2 save left the company login. Chunk 03 (073, plan section
        # 8.1; changed behaviour): it is dropped, so the call finds no such function.
        self.refused('42883','function appointment_system.company_save_business_settings',older)

    def test_an_astrologer_added_after_installation_is_mapped_connected_and_labelled(self):
        # The installation ran with the older document; she arrives by the owner's own save.
        self.document['providers'].append(provider('dina',status='draft',shown=False,names={'hi':'दीना जी','en':'Dina ji'}))
        self.assertTrue(self.save(self.document)['saved'])
        self.closed()
        self.assertEqual(self.db.value(self.map_statement({'dina':NOTIFY['dina']}))['resource_calendars'],{'dina':NOTIFY['dina']})
        self.opened()
        self.resources('calendar_dina')
        self.assertEqual(self.connect('dina')['code'],'saved')
        grant=self.db.value("SELECT jsonb_build_array(g.owner_role,g.owner_email,g.resources) FROM appointment_system.google_resources r "
                            "JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id WHERE r.resource='calendar_dina';")
        self.assertEqual(grant,['doctor-dina',NOTIFY['dina'],['calendar_dina']])
        self.assertEqual(self.google_status(),[{'resource':'calendar_dina','connected':True,'reconnect_required':False,'spreadsheet_id':None,
                                         'provider_id':'dina','names':{'hi':'दीना जी','en':'Dina ji'}}])


class JobsSQL(MeetV3Fixture):
    """Confirmation, staff move, staff cancel and the owner's contact correction queue her Meet jobs."""

    def jobs_of(self,booking,kind):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(booking_revision,state,payload) ORDER BY booking_revision),'[]'::jsonb) "
                             'FROM appointment_system.delivery_jobs WHERE recipient_role=\'calendar\' AND kind='+literal(kind)+' AND booking_id='+literal(booking['booking'])+';')

    def test_confirmation_queues_one_meet_job_whose_claim_carries_her_snapshot(self):
        self.declare('asha')
        booking=self.paid()
        self.assertEqual([item[:2] for item in self.jobs_of(booking,'booking_calendar')],[[1,'pending']])
        self.assertEqual(self.jobs_of(booking,'booking_cancelled'),[])
        job=self.take(booking)
        payload=job['payload']
        self.assertEqual((payload['resource_id'],payload['service_snapshot']['resource_id'],payload['service_snapshot']['settings_version'],
                          payload['service_snapshot']['meeting'],payload['revision']),('asha','asha',3,'google_meet',1))
        self.assertEqual((payload['practice_timezone'],payload['calendar_protocol']),('Asia/Kolkata',self.row(booking)['calendar_protocol']))

    def test_a_staff_move_queues_her_cleanup_with_the_old_snapshot_and_a_new_meet(self):
        booking=self.paid();before=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking['booking'])+');')
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        cleanup=self.jobs_of(booking,'booking_cancelled')
        self.assertEqual([item[:2] for item in cleanup],[[1,'pending']])
        self.assertEqual(cleanup[0][2],before)
        created=self.jobs_of(booking,'booking_calendar')
        self.assertEqual([item[:2] for item in created],[[1,'pending'],[2,'pending']])
        self.assertEqual((created[1][2]['revision'],created[1][2]['service_snapshot']['settings_version'],created[1][2]['resource_id']),(2,3,'asha'))
        self.assertNotEqual(created[1][2]['starts_at'],before['starts_at'])

    def test_a_staff_cancel_queues_her_cleanup_and_suppresses_the_unsent_meet(self):
        booking=self.paid();before=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking['booking'])+');')
        self.assertEqual(self.cancel(booking)['code'],'cancelled')
        self.assertEqual(self.jobs_of(booking,'booking_cancelled'),[[1,'pending',before]])
        self.assertEqual([item[:2] for item in self.jobs_of(booking,'booking_calendar')],[[1,'suppressed']])
        self.assertEqual(self.job_row(self.calendar_job(booking,'booking_calendar',1))['last_error_code'],'appointment_cancelled')

    def test_a_contact_correction_replaces_her_meet_with_the_corrected_guest(self):
        booking=self.paid();before=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking['booking'])+');')
        self.assertIsNone(before['email'])
        answer=self.staff('studio_support_change',str(uuid4()),booking['draft']['request'],1,'contact_correction','Synthetic correction',
                          'pay_synthetic','corrected@example.test','+919876543299')
        self.assertEqual((answer['code'],answer['revision']),('contact_corrected',2))
        self.assertEqual(self.jobs_of(booking,'booking_cancelled'),[[1,'pending',before]])
        created=self.jobs_of(booking,'booking_calendar')
        self.assertEqual([item[:2] for item in created],[[1,'pending'],[2,'pending']])
        self.assertEqual((created[1][2]['email'],created[1][2]['phone'],created[1][2]['revision'],created[1][2]['resource_id'],
                          created[1][2]['service_snapshot']['settings_version']),('corrected@example.test','+919876543299',2,'asha',3))


class FinishSQL(MeetV3Fixture):
    """A1b: a format 3 Meet outcome is recorded only with her declared calendar."""

    def test_done_on_her_calendar_records_the_link_the_sheet_rows_and_the_email_only_when_given(self):
        self.declare('asha')
        # 053 (C8): a format 3 confirmation carries the link itself, so no booking_details email is queued, with or without email.
        for start,email,details in (('10:00',None,0),('11:00','visitor@example.test',0)):
            with self.subTest(email=email):
                changes={'email':email} if email else {}
                booking=self.paid(start=self.at(start),order='order_'+start[:2],payment='pay_'+start[:2],**changes)
                job=self.take(booking)
                self.assertTrue(self.deliver(job,'done'))
                self.assertEqual(self.meetings(booking),[[1,'ready',MEET]])
                self.assertEqual(self.job_row(job['id'])['state'],'completed')
                self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE event_key='meeting-ready' AND booking_id="+literal(booking['booking'])+';'),'2')
                self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_details' AND booking_id="+literal(booking['booking'])+';'),str(details))

    def scenario(self,kind,state):
        """A claimed job of `kind` that `state` would finish with her calendar declared."""
        booking=self.paid()
        if kind=='booking_calendar':
            job=self.take(booking)
            if state=='obsolete':self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        else:
            self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
            job=self.take(booking,'booking_cancelled')
        return booking,job

    def refusals(self,kind,state,accepted=True):
        """No map entry, then a job resource that is not hers: false and nothing written; then hers."""
        self.install(NOTIFY)
        booking,job=self.scenario(kind,state)
        before=self.written(booking)
        self.assertFalse(self.deliver(job,state),'no map entry')
        self.assertEqual(self.written(booking),before)
        self.declare('bina')
        self.assertFalse(self.deliver(job,state),'no map entry for her')
        self.assertEqual(self.written(booking),before)
        self.declare('asha','bina')
        self.tamper(job,resource_id='bina')
        before=self.written(booking)
        self.assertFalse(self.deliver(job,state),'another resource')
        self.assertEqual(self.written(booking),before)
        self.tamper(job,service_snapshot__resource_id='bina')
        before=self.written(booking)
        self.assertFalse(self.deliver(job,state),'another resource than the booking')
        self.assertEqual(self.written(booking),before)
        self.tamper(job,resource_id='asha',service_snapshot__resource_id='asha')
        before=self.written(booking)
        self.assertEqual(self.deliver(job,state),accepted)
        if accepted:self.assertNotEqual(self.job_row(job['id'])['state'],'processing')
        else:self.assertEqual(self.written(booking),before)
        return booking,job

    def test_done_of_a_create_needs_her_calendar(self):
        booking,_=self.refusals('booking_calendar','done')
        self.assertEqual(self.meetings(booking),[[1,'ready',MEET]])

    def test_waiting_of_a_create_needs_her_calendar(self):
        booking,job=self.refusals('booking_calendar','waiting')
        self.assertEqual((self.meetings(booking),self.job_row(job['id'])['state']),([[1,'waiting',None]],'retry_wait'))

    def test_obsolete_of_a_create_needs_her_calendar(self):
        _,job=self.refusals('booking_calendar','obsolete')
        self.assertEqual(self.job_row(job['id'])['state'],'suppressed')

    def test_done_of_a_cleanup_needs_her_calendar(self):
        _,job=self.refusals('booking_cancelled','done')
        self.assertEqual(self.job_row(job['id'])['state'],'completed')

    def test_waiting_of_a_cleanup_needs_her_calendar(self):
        _,job=self.refusals('booking_cancelled','waiting')
        self.assertEqual(self.job_row(job['id'])['state'],'retry_wait')

    def test_obsolete_of_a_cleanup_needs_her_calendar_and_stays_refused_with_it(self):
        # 040 already refuses `obsolete` for a cleanup; the guard answers first and the same.
        self.refusals('booking_cancelled','obsolete',accepted=False)

    def policy_of(self,booking):
        return self.db.scalar("SELECT p.specification->>'version' FROM appointment_system.bookings b JOIN appointment_system.booking_policies p "
                              'ON p.version=b.policy_version WHERE b.id='+literal(booking['booking'])+';')

    def test_either_the_saved_policy_or_the_snapshot_alone_marks_format_3(self):
        self.install(NOTIFY)
        # Chunk 03 (lane V): version 1's policy row, kept as a moved 1.x website keeps it. VR's `forget_format_3` no longer
        # saves version 1's document, so this check found that row only when an earlier module had left it.
        document=business();older=fingerprint(document)
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('+literal(older)+','+
                    literal(document)+'::jsonb) ON CONFLICT DO NOTHING;')
        self.assertIsNotNone(older)
        claimed=[]
        for start,only in (('10:00','the saved policy'),('11:00','the snapshot')):
            with self.subTest(only=only):
                booking=self.paid(start=self.at(start),order='order_'+start[:2],payment='pay_'+start[:2]);job=self.take(booking)
                if only=='the saved policy':
                    self.db.sql("UPDATE appointment_system.delivery_jobs SET payload=payload#-'{service_snapshot,settings_version}' WHERE id="+literal(job['id'])+';')
                    self.assertEqual(self.policy_of(booking),'3')
                else:
                    self.db.sql('UPDATE appointment_system.bookings SET policy_version='+literal(older)+' WHERE id='+literal(booking['booking'])+';')
                    self.assertEqual((self.policy_of(booking),self.job_row(job['id'])['payload']['service_snapshot']['settings_version']),('1',3))
                before=self.written(booking)
                for state in ('done','waiting'):
                    self.assertFalse(self.deliver(job,state),state)
                    self.assertEqual(self.written(booking),before)
                claimed.append((booking,job))
        self.declare('asha')
        for booking,job in claimed:
            self.assertTrue(self.deliver(job,'done'))
            self.assertEqual(self.meetings(booking),[[1,'ready',MEET]])

    def test_attention_and_failed_are_recorded_without_her_calendar(self):
        self.install(NOTIFY)
        booking=self.paid();job=self.take(booking)
        self.assertTrue(self.deliver(job,'failed',error='google_connection_unavailable'))
        row=self.job_row(job['id'])
        self.assertEqual((row['state'],row['last_error_code'],row['lease_token']),('retry_wait','google_connection_unavailable',None))
        self.db.sql('UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp() WHERE id='+literal(job['id'])+';')
        job=self.take(booking)
        self.assertTrue(self.deliver(job,'attention',error='google_calendar_binding_invalid'))
        row=self.job_row(job['id'])
        self.assertEqual((row['state'],row['last_error_code']),('needs_review','google_calendar_binding_invalid'))
        self.assertEqual(self.meetings(booking),[])

    def test_a_create_finished_after_a_move_requeues_her_cleanup(self):
        self.declare('asha')
        booking=self.paid();create=self.take(booking)
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        cleanup=self.take(booking,'booking_cancelled')
        self.assertTrue(self.deliver(cleanup,'done'))
        self.assertEqual(self.job_row(cleanup['id'])['state'],'completed')
        self.assertTrue(self.deliver(create,'done'))
        self.assertEqual(self.job_row(create['id'])['state'],'suppressed')
        self.assertEqual(self.meetings(booking),[[1,'ready',MEET]])
        again=self.job_row(cleanup['id'])
        self.assertEqual((again['state'],again['lease_token']),('pending',None))
        again=self.take(booking,'booking_cancelled')
        self.assertEqual(again['id'],cleanup['id'])
        self.assertTrue(self.deliver(again,'done'))
        self.assertEqual(self.meetings(booking),[[1,'cancelled',None]])


class StatusSQL(MeetV3Fixture):
    """A1c: the owner's status names her from the saved document; staff see no calendar of hers."""

    def test_the_owner_sees_her_id_and_saved_names_and_every_other_item_is_unchanged(self):
        self.declare('asha','zed')
        self.resources('calendar','client_sheet','agency_sheet','calendar_asha','calendar_zed')
        items={item['resource']:item for item in self.google_status()}
        self.assertEqual(sorted(items),['agency_sheet','calendar','calendar_asha','calendar_zed','client_sheet'])
        for name in ('agency_sheet','calendar','client_sheet'):
            with self.subTest(resource=name):self.assertEqual(set(items[name]),STATUS_KEYS)
        self.assertEqual(items['calendar_asha'],{'resource':'calendar_asha','connected':False,'reconnect_required':False,'spreadsheet_id':None,
                                                 'provider_id':'asha','names':{'hi':'आशा जी','en':'Asha ji'}})
        self.assertEqual((items['calendar_zed']['provider_id'],items['calendar_zed']['names']),('zed',None))
        self.document['providers'][0]['names']={'hi':'आशा देवी','en':'Asha Devi'};self.use(self.document)
        self.assertEqual({item['resource']:item.get('names') for item in self.google_status()}['calendar_asha'],{'hi':'आशा देवी','en':'Asha Devi'})
        # 064 section 5: the studio's staff login reaches no staff function any more (its sign-in is gone).
        self.refused('42501','permission denied for function resource_connection_status',
                     'SELECT appointment_system.resource_connection_status('+literal('staff')+','+literal(self.session)+','+literal(CLIENT)+');',
                     role='abs_staff')

    def test_under_an_older_document_every_item_is_as_before(self):
        self.declare('asha')
        self.resources('calendar','client_sheet','calendar_asha')
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.assertTrue(all(set(item)==STATUS_KEYS for item in self.google_status()))
        self.assertEqual([item['resource'] for item in self.google_status()],['calendar','calendar_asha','client_sheet'])


class InPersonSQL(MeetV3Fixture):
    """D15: with `in_person` and a map naming her, the 040 triggers queue her private copy on format 3."""

    def test_confirmation_queues_her_private_copy_and_a_move_its_cleanup(self):
        self.document|={'meeting':'in_person','location':IN_PERSON,'appointment_changes':'legacy_notice'};self.use(self.document)
        self.declare('asha')
        booking=self.paid()
        self.assertEqual([item for item in self.jobs(booking) if item[1]=='calendar'],[['booking_calendar','calendar',1]])
        before=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking['booking'])+');')
        job=self.take(booking)
        self.assertEqual((job['payload']['service_snapshot']['meeting'],job['payload']['resource_id']),('in_person','asha'))
        self.assertTrue(self.worker.finish_google_delivery(job,'done',self.event(job),None,None,15))
        self.assertEqual(self.meetings(booking),[])
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        calendar=[item for item in self.jobs(booking) if item[1]=='calendar']
        self.assertEqual(calendar,[['booking_calendar','calendar',1],['booking_calendar','calendar',2],['booking_cancelled','calendar',1]])
        self.assertEqual(self.db.value("SELECT payload FROM appointment_system.delivery_jobs WHERE kind='booking_cancelled' AND recipient_role='calendar' AND booking_id="+
                                       literal(booking['booking'])+';'),before)

    def test_without_her_map_entry_nothing_is_queued_for_in_person(self):
        self.document|={'meeting':'in_person','location':IN_PERSON,'appointment_changes':'legacy_notice'};self.use(self.document)
        booking=self.paid()
        self.assertEqual([item for item in self.jobs(booking) if item[1]=='calendar'],[])


class GrantsSQL(MeetV3Fixture):
    """Every function of 046 keeps its grants, owner and attributes, and none runs for PUBLIC."""

    FUNCTIONS={'resource_calendar_map_valid(jsonb,jsonb)':(),
               'entry_finish_google_delivery(uuid,uuid,text,text,text,text,integer)':(),
               # 064 section 5 revoked every staff function from the studio's staff login (its sign-in is gone).
               'resource_connection_status(text,text,text)':('abs_company',),
               'finish_google_delivery(uuid,uuid,text,text,text,text,integer)':('abs_worker',)}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for role,purpose in (('abs_backup','backup'),('abs_maintenance','maintenance'),('abs_journal','journal')):
            cls.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')

    def privilege(self,role,signature):
        return self.db.scalar('SELECT has_function_privilege('+literal(role)+','+literal('appointment_system.'+signature)+",'EXECUTE');")

    def test_each_function_runs_only_for_the_roles_it_did_before(self):
        for signature,allowed in self.FUNCTIONS.items():
            for role in ROLES:
                with self.subTest(signature=signature,role=role):
                    self.assertEqual(self.privilege(role,signature),'t' if role in allowed else 'f')
        self.refused('42501','permission denied for function entry_finish_google_delivery',
                     'SELECT appointment_system.entry_finish_google_delivery(gen_random_uuid(),gen_random_uuid(),\'done\',NULL,NULL,NULL,15);',role='abs_worker')
        self.refused('42501','permission denied for function resource_connection_status',
                     "SELECT appointment_system.resource_connection_status('company',repeat('a',64),NULL);",role='appointment_system_web')

    def test_the_functions_are_closed_to_public_owned_by_the_schema_and_keep_their_attributes(self):
        lines=SOURCE.read_text().splitlines()
        self.assertFalse([line for line in lines if line.startswith('CREATE FUNCTION')])
        replaced=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE OR REPLACE FUNCTION')})
        self.assertEqual(replaced,['entry_finish_google_delivery','resource_calendar_map_valid','resource_connection_status'])
        for name in replaced:
            self.assertEqual(len([line for line in lines if line.startswith('REVOKE ALL ON FUNCTION appointment_system.'+name+'(') and line.endswith(' FROM PUBLIC;')]),1,name)
        self.assertNotIn('TO PUBLIC',SOURCE.read_text().upper())
        self.assertFalse([line for line in lines if line.upper().startswith(('GRANT','ALTER DEFAULT'))])
        listed='('+','.join(literal(name) for name in replaced)+')'
        where="FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                                        "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+" AND a.grantee=0;"),'0')
        self.assertEqual(self.db.value('SELECT jsonb_object_agg(p.proname,jsonb_build_array(p.prosecdef,p.provolatile,p.proconfig,pg_get_userbyid(p.proowner))) '+where+';'),
                         {'resource_calendar_map_valid':[False,'i',['search_path=pg_catalog, appointment_system, pg_temp'],'appointment_system_owner'],
                          'entry_finish_google_delivery':[True,'v',['search_path=pg_catalog, appointment_system, pg_temp'],'appointment_system_owner'],
                          'resource_connection_status':[True,'v',['search_path=pg_catalog, appointment_system, pg_temp'],'appointment_system_owner']})


def definition(name,text):
    """The last definition of a function in a migration's text, from CREATE to its closing quote."""
    starts=[match.start() for match in re.finditer(r'^CREATE (OR REPLACE )?FUNCTION appointment_system\.'+name+r'\(',text,re.M)]
    if not starts:return None
    tag=re.search(r'AS (\$[a-z_]*\$)',text[starts[-1]:]).group(1)
    opened=text.index(tag,starts[-1])
    return text[starts[-1]:text.index(tag,opened+len(tag))+len(tag)]


class CopiedBodiesSource(unittest.TestCase):
    """Risk 2: each re-made body is its latest copy, byte for byte, except the stated change."""

    CHANGES={
        'resource_calendar_map_valid':('041_settings_format_3.sql',[
            (" IF p_business->'version'='3'::jsonb THEN\n  IF jsonb_typeof(p_business->'providers') IS DISTINCT FROM 'array' THEN RETURN false;END IF;\n ELSIF p_business->'version' IS DISTINCT FROM '2'::jsonb",
             " IF p_business->'version'='3'::jsonb THEN\n  RAISE EXCEPTION USING ERRCODE='P0422',MESSAGE='settings version not supported here'; END IF;\n IF p_business->'version' IS DISTINCT FROM '2'::jsonb"),
            ("jsonb_array_elements(CASE WHEN p_business->'version'='3'::jsonb THEN p_business->'providers' ELSE p_business->'resources' END) r",
             "jsonb_array_elements(p_business->'resources') r")]),
        'entry_finish_google_delivery':('040_private_resource_calendars.sql',[
            ("    IF j.kind<>'sheet_booking' AND NOT in_person AND p_state IN ('done','waiting','obsolete')\n"
             "      AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb\n"
             "       OR EXISTS(SELECT 1 FROM appointment_system.booking_policies WHERE version=b.policy_version AND specification->'version'='3'::jsonb))\n"
             "      AND (j.payload->>'resource_id' IS DISTINCT FROM j.payload#>>'{service_snapshot,resource_id}'\n"
             "       OR j.payload->>'resource_id' IS DISTINCT FROM b.resource_id\n"
             "       OR appointment_system.google_resource_owner('calendar_'||(j.payload->>'resource_id')) IS NULL) THEN RETURN false;END IF;\n",'')]),
        'resource_connection_status':('001_initial_schema.sql',[
            ('CREATE OR REPLACE FUNCTION','CREATE FUNCTION'),
            ("  ||CASE WHEN r.resource ~ '^calendar_' AND appointment_system.current_business()->'version'='3'::jsonb THEN jsonb_build_object('provider_id',substr(r.resource,10),\n"
             "   'names',(SELECT p->'names' FROM jsonb_array_elements(appointment_system.current_business()->'providers') p WHERE p->>'id'=substr(r.resource,10))) ELSE '{}'::jsonb END\n",'')])}

    def test_each_body_is_its_latest_copy_with_only_the_stated_change(self):
        remade=SOURCE.read_text()
        for name,(source,changes) in self.CHANGES.items():
            with self.subTest(function=name):
                # The latest copy before 046 (053, 063 and 065 re-make these bodies again later, each with its own check).
                latest=[path.name for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
                        if path.name<SOURCE.name and definition(name,path.read_text())]
                self.assertEqual(latest[-1],source)
                body=definition(name,remade)
                for new,old in changes:
                    self.assertEqual(body.count(new),1,new[:60]);body=body.replace(new,old)
                self.assertEqual(body,definition(name,(MIGRATIONS/source).read_text()))
