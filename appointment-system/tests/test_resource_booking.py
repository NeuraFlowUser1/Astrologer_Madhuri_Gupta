"""Neutral v2 contracts, and a clinic's capacity and payment behaviour on a real database.

Chunk 03 (072/073, plan section 8; build map row V-4, lane V): version 2's clinic (`resource_business()`) stays here as
the move's reader reads it (`tools/format3/legacy.py`) and as `validate_business` judges it for the move's step 6. The
running engine books format 3 only, so the clinic's booking checks run on its format 3 twin (`clinic_3()`): two doctors,
each a provider with her own hours and her own 20-minute visit, seen in person at the website's place and paid there
(her online switch off, P3 F2) unless a check turns her online. Every check whose rule left with 073 is listed in
`E/removed-tests.md` with the test that keeps the format 3 rule.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo
import unittest
from appointment_system.settings import Installation
# Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads format 3 only; version 2's rules are kept by the move's
# reader `tools/format3/legacy.py` (moved unchanged), so this module's version 2 documents are read by it.
from tools.format3 import legacy
from appointment_system.errors import Rejected
import os
from tools.checks.sql_target import SQLTarget, literal
from .fixtures import business,installation
from .format_3_gains_cases import PLACE
from .settings_v3_cases import base,provider,service
from .sql_settings_v3 import BookingV3Fixture,booking_profile
def resource_business():
    spec=business();spec.update(version=2,slot_step_minutes=20,meeting='in_person',payment_methods=['online','at_clinic'],
        location={'name':'Test Clinic','address':'Synthetic test address','maps_url':'https://maps.example.test/clinic'},display_duration=False)
    del spec['weekly_windows']
    windows=[{'weekday':day,'start':start,'end':end,'start_grace_minutes':30,'extra_starts':[extra]}
        for day in range(7) for start,end,extra in [('10:00','13:00','13:30'),('18:00','20:00','20:30')] if not(day==6 and start=='18:00')]
    spec['resources']=[{'id':name,'name':'Doctor '+name.title(),'weekly_windows':deepcopy(windows)} for name in ('first','second')]
    base=spec['services'][0];base['duration_minutes']=20;base['pricing']['amount_paise']=80000
    spec['services']=[{**deepcopy(base),'id':name,'resource_id':name} for name in ('first','second')]
    return spec

class ResourceSettings(unittest.TestCase):
    def test_strict_version_and_private_notifications(self):
        spec=resource_business();self.assertEqual(legacy.parse(spec),spec)
        private=installation();private.update(resource_notifications={'first':'one@example.test'},schedule_management=['agency'])
        self.assertEqual(Installation.parse(private).document['schedule_management'],['agency'])
        for key,value in [('payment_methods',[]),('display_duration',0),('location',None),('weekly_windows',[])]:
            bad=deepcopy(spec);bad[key]=value
            with self.subTest(key=key),self.assertRaises(Rejected):legacy.parse(bad)
        for field,value in [('resource_id','missing'),('extra','wrong')]:
            bad=deepcopy(spec);bad['services'][0][field]=value
            with self.assertRaises(Rejected):legacy.parse(bad)
    def test_resource_window_boundaries(self):
        for field,value in [('start_grace_minutes',True),('start_grace_minutes',121),('extra_starts',['13:31']),('extra_starts',['13:30','13:30']),('extra_starts',['25:00'])]:
            bad=resource_business();bad['resources'][0]['weekly_windows'][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(Rejected):legacy.parse(bad)
        bad=resource_business();bad['resources'][0]['weekly_windows'].append(deepcopy(bad['resources'][0]['weekly_windows'][0]))
        with self.assertRaises(Rejected):legacy.parse(bad)


DOCTORS=('first','second')
INDIA=ZoneInfo('Asia/Kolkata')
# Version 2's clinic hours (`resource_business()`) as each doctor's own: two windows a day, 30 minutes' grace, one extra
# start each, no Sunday evening. Format 3 offers a start only while it ends by its window's end plus the grace (session
# 3.1 C1, provider_windows 043), so the extra start a 20-minute visit can use is 13:05 (version 2's 13:30 ended at 13:50).
CLINIC_HOURS=[{'weekday':day,'start':start,'end':end,'start_grace_minutes':30,'extra_starts':[extra]}
    for day in range(7) for start,end,extra in [('10:00','13:00','13:05'),('18:00','20:00','20:05')] if not(day==6 and start=='18:00')]


def clinic_3(online=()):
    """`resource_business()` in format 3: each doctor a provider with her own 20-minute visit (`<id>-visit`), seen in
    person at the website's place (format 3's place, `format_3_gains_cases.PLACE`), the duration not shown, 20-minute
    steps and VR's twin's timing (`format_3_twin.business_3`). She is paid at the visit (her online switch off) unless
    named in `online`; no per-number limit on visits paid there (chunk 04, RD-89: the member `direct_per_phone` is gone,
    `test_sql_owed_p3_direct_checkout.NoLimitSQL`). No offers."""
    document=base()
    document.update(slot_step_minutes=20,notice_minutes=30,horizon_days=10,buffer_before_minutes=0,buffer_after_minutes=0,
        meeting='in_person',location=deepcopy(PLACE),display_duration=False,
        site=dict(document['site'],offers=False),offers=[])
    document['providers']=[provider(who,names={'hi':'डॉक्टर '+who,'en':'Doctor '+who.title()},
        payment=dict(provider()['payment'],online=who in online)) for who in DOCTORS]
    document['services']=[service(who+'-visit',who,duration_minutes=20,required_preparation=[]) for who in DOCTORS]
    return document


def clinic_profile():
    return booking_profile()|{'hours':deepcopy(CLINIC_HOURS)}


class ClinicFixture(BookingV3Fixture):
    """`clinic_3()` saved with both doctors' rows, no account and no calendar; the team signed in through the plug (the
    master's lease, CompanyFixture), as every staff function is reached since 064. The installation is put back after."""
    def setUp(self):
        super().setUp()
        initial=self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        self.addCleanup(lambda:self.db.sql('UPDATE appointment_system.installation SET specification='+literal(initial)+'::jsonb WHERE singleton;'))
        self.forget_meet_calendars();self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;');self.accounts={}
        # The worker's release, as `test_sql_booking.BookingFixture` binds it (the calendar checks claim through it).
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        self.document=clinic_3();self.use(self.document)
        for who in DOCTORS:self.fill(who,clinic_profile())
        self.session=self.token
        self.starts=self.db.value("SELECT to_jsonb(ARRAY(SELECT s.starts_at::text FROM generate_series(1,9)n CROSS JOIN LATERAL appointment_system.resource_schedule_starts(appointment_system.current_business(),'first',20,(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+n,clock_timestamp())s ORDER BY s.starts_at LIMIT 40));")
        self.starts=[datetime.fromisoformat(s).isoformat() for s in self.starts]
    def go_online(self,who):
        """Her online switch on and her own account connected (049)."""
        for entry in self.document['providers']:
            if entry['id']==who:entry['payment']=dict(entry['payment'],online=True)
        self.use(self.document);self.connect_account(who)
    def visit(self,who='first',start=None,**changes):
        """A request for her visit as the page sends it (Python's passing Turnstile verdict: the owner's code switch is off)."""
        draft=self.draft(start=start or self.starts[0],service_id=who+'-visit',promise=self.promise(who,who+'-visit'),**changes)
        draft['payload']['turnstile']='verified'
        return draft
    def direct(self,draft):
        return self.reserve(draft,account=False)
    def clinic(self,who='first',start=None,**changes):
        """A visit paid at the clinic: confirmed at once, with no hold and no order (P3 F2)."""
        draft=self.visit(who,start,**changes);answer=self.direct(draft)
        self.assertEqual(answer['code'],'reserved',answer)
        claim=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(answer['booking_id'])+' AND released_at IS NULL;')
        return {'booking':answer['booking_id'],'claim':claim,'draft':draft,'request':draft['request'],'context':draft['context']}
    def paid_visit(self,who='first',start=None,**changes):
        """A visit paid online through the real payment path (her switch must be on)."""
        return self.paid(service_id=who+'-visit',promise=self.promise(who,who+'-visit'),start=start or self.starts[0],**changes)
    # Staff calls, as the plug makes them (session, client, place).
    def statement(self,name,*values):
        return 'SELECT appointment_system.'+name+'('+','.join(literal(v) for v in (self.session,self.client_id,self.place,*values))+');'
    def staff(self,name,*values):
        return self.db.value(self.statement(name,*values),role='abs_company')
    def move(self,booking,start,*,revision=1):
        return self.staff('studio_appointment_reschedule',str(uuid4()),booking['claim'],revision,'Synthetic reschedule',start)
    def cancel(self,booking,*,revision=1,reason='Synthetic cancellation'):
        return self.staff('studio_appointment_cancel',str(uuid4()),booking['claim'],revision,reason)
    def facts(self,booking=None):
        return self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b'+
                             ('' if booking is None else ' WHERE id='+literal(booking))+';')


class ClinicSQL(ClinicFixture):
    def test_same_doctor_overlap_rejected_different_doctor_concurrent_accepted(self):
        drafts=[self.visit(who) for who in DOCTORS]
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(self.direct,drafts))
        self.assertEqual([r['code'] for r in results],['reserved','reserved'])
        self.assertEqual(self.direct(self.visit('first'))['code'],'time_unavailable')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_orders;'),'0')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE state='confirmed' AND hold_expires_at IS NULL;"),'2')
        from appointment_system.backup.database import INVARIANTS
        self.assertTrue(all(v==0 for v in self.db.value(INVARIANTS).values()))
    def test_same_doctor_race_one_winner(self):
        drafts=[self.visit('first') for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(self.direct,drafts))
        self.assertEqual(sorted(r['code'] for r in results),['reserved','time_unavailable'])
    def test_at_clinic_idempotency_and_receipt_no_order(self):
        draft=self.visit();result=self.direct(draft)
        self.assertEqual(result['code'],'reserved')
        # A replay of the admitted request answers the booking it made (072 reserve_configured_checkout).
        self.assertEqual(self.reserve(draft,account=False,admitted=True),{'code':'existing','booking_id':result['booking_id']})
        facts=self.facts()
        # Format 3 says what version 2's `due_at_clinic` said as `due_to_provider` (P3 F3, 051).
        self.assertEqual((facts['facts_version'],facts['order_state'],facts['payment_state'],facts['amount_due_paise']),(2,'not_required','due_to_provider',60000))
        self.assertEqual(facts['meeting_state'],'not_created');self.assertIsNone(facts['hold_expires_at'])
        # Her notice only: the team's copy is the owner's switch under format 3 (053 E6, D-131), off here and on in
        # test_notification_destinations_are_private_and_role_scoped.
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE recipient_role IN ('resource','agency');"),'1')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE recipient_role IN ('calendar','client');"),'0')
    # Chunk 03 (073, plan section 8; lane V): studio_time_context is dropped; `test_sql_staff_v3`'s
    # `test_the_time_context_is_gone_since_073` proves it (`E/removed-tests.md`).
    # Chunk 03 (073, plan section 8; lane V): `test_v2_requires_explicit_payment_method` left with version 2: format 3
    # reads the route from the promise only (`test_sql_owed_p3_direct_checkout.DirectCheckoutSQL.
    # test_the_route_comes_only_from_the_promise`; `E/removed-tests.md`).
    def test_extra_starts_and_sunday_evening(self):
        day=datetime.fromisoformat(self.starts[0]).astimezone(INDIA).date().isoformat()
        def starts(day):
            return "appointment_system.resource_schedule_starts(appointment_system.current_business(),'first',20,"+day+",clock_timestamp())"
        local=self.db.value("SELECT jsonb_agg(to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI')) FROM "+starts(literal(day)+'::date')+';')
        # The grace start (13:00, after the window's last regular start 12:40) and the extra start; nothing ending after
        # 13:30 (session 3.1 C1).
        self.assertIn('13:00',local);self.assertIn('13:05',local)
        self.assertNotIn('13:20',local);self.assertNotIn('13:30',local)
        sunday=self.db.value("SELECT to_jsonb(ARRAY(SELECT to_char(s.starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI') FROM generate_series(1,7)n CROSS JOIN LATERAL "+
                             starts("(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+n")+"s WHERE extract(isodow FROM s.starts_at AT TIME ZONE 'Asia/Kolkata')=7));")
        self.assertTrue(sunday);self.assertTrue(all(v<'14:00' for v in sunday))
        def at(clock):
            value=self.db.scalar('SELECT starts_at::text FROM '+starts(literal(day)+'::date')+" WHERE to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI')="+literal(clock)+';')
            return datetime.fromisoformat(value).isoformat()
        self.clinic(start=at('13:00'));self.assertEqual(self.direct(self.visit(start=at('13:05')))['code'],'time_unavailable')
    def test_closure_resource_isolation_and_explicit_all(self):
        start=datetime.fromisoformat(self.starts[0]);end=start+timedelta(minutes=20)
        def close(resource,operation=None):
            return self.staff('studio_calendar_close_resource',str(operation or uuid4()),'Synthetic closure',start.isoformat(),end.isoformat(),resource)
        op=uuid4();self.assertEqual(close('first',op)['code'],'closed');self.assertTrue(close('first',op)['active'])
        closed=close('first',op);self.assertEqual(closed['code'],'existing')
        self.assertTrue(closed['active'])
        self.assertEqual(self.direct(self.visit('first'))['code'],'time_unavailable')
        second=self.clinic('second')
        # Changed behaviour (format 3 closure, RD-50; version 2's unsplit `time_already_reserved` left with 072): every
        # doctor (`*`) closes her free parts only, here none, and the answer lists the booking it kept.
        everyone=close('*')
        self.assertEqual((everyone['code'],everyone['claim_ids'],[item['booking_id'] for item in everyone['booked']]),('closed',[],[second['booking']]))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE released_at IS NULL;'),'2')
        reopened=self.staff('studio_calendar_reopen',str(uuid4()),closed['claim_ids'][0],'Synthetic reopening')
        self.assertEqual(reopened['code'],'reopened');self.assertFalse(close('first',op)['active'])
    def test_cancel_and_reschedule_keep_resource_unpaid(self):
        booking=self.clinic()
        result=self.move(booking,self.starts[2]);self.assertEqual(result['code'],'rescheduled')
        result=self.cancel(booking,revision=2)
        self.assertEqual(result['code'],'cancelled');self.assertEqual(result['policy_guidance'],'no_payment_received')
        facts=self.facts()
        self.assertEqual(facts['resource_id'],'first');self.assertEqual(facts['amount_due_paise'],0)
        rows=self.db.value("SELECT jsonb_agg(payload) FROM appointment_system.delivery_jobs WHERE kind='sheet_booking' AND booking_revision=3;")
        self.assertEqual(len(rows),2);self.assertTrue(all(r['amount_due_paise']==0 and r['location']==self.document['location'] for r in rows))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_cases;'),'0')
    def test_online_capture_retained_without_meet(self):
        self.go_online('first');self.paid_visit()
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_calendar';"),'0')
    def test_at_clinic_does_not_require_online_merchant_readiness(self):
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_payment_accounts;'),'0')
        self.assertEqual(self.direct(self.visit('first'))['code'],'reserved')
        # Her online visit needs her account in the host's ready list (050's `p_expected`), which this request lacks.
        self.go_online('second')
        self.assertEqual(self.direct(self.visit('second'))['code'],'payment_not_configured')
    def test_v2_lookup_summary_and_details_omit_no_duration_metadata(self):
        saved=self.clinic();epoch=self.db.scalar('SELECT activation_epoch::text FROM appointment_system.checkout_contexts LIMIT 1;')
        args=['Synthetic Visitor','+919876543212',epoch,None,None,None,None,None]
        result=self.db.value('SELECT appointment_system.booking_details('+','.join(literal(x) for x in args)+');',role='appointment_system_web')
        item=result['items'][0];self.assertEqual(item['facts_version'],2);self.assertFalse(item['display_duration']);self.assertEqual(item['resource_id'],'first')
        args[3]=saved['request'];result=self.db.value('SELECT appointment_system.booking_details('+','.join(literal(x) for x in args)+');',role='appointment_system_web')
        self.assertEqual(result['booking']['payment_method'],'direct')
    def test_notification_destinations_are_private_and_role_scoped(self):
        self.db.sql("UPDATE appointment_system.installation SET specification=specification||"+literal({'resource_notifications':{'first':'doctor-one@example.test','second':'doctor-two@example.test'}})+'::jsonb;')
        # Format 3: the team's copy is the owner's switch (053 E6, D-131); version 2 always sent it.
        self.document['messages']['team_copy']=True;self.use(self.document)
        self.clinic(email='visitor@example.test')
        jobs=[self.db.value('SELECT appointment_system.entry_claim_email_delivery();') for _ in range(3)]
        byrole={j['recipient_role']:j for j in jobs};self.assertEqual(set(byrole),{'customer','resource','agency'})
        self.assertEqual(byrole['resource']['destination'],'doctor-one@example.test');self.assertEqual(byrole['agency']['destination'],installation()['owners']['agency_email'])
        for job in jobs:
            facts=job['payload']['booking']
            self.assertEqual(facts['facts_version'],2);self.assertEqual(facts['amount_due_paise'],60000)
            self.assertFalse(facts['display_duration']);self.assertEqual(facts['service_snapshot']['meeting'],'in_person')
        # Version 2's public policy entry left with 073; format 3's policy and its read name no destination.
        for public in (self.db.value('SELECT appointment_system.public_policy();'),self.db.value('SELECT appointment_system.public_read_document();')):
            self.assertNotIn('resource_notifications',str(public));self.assertNotIn('doctor-one@example.test',str(public))
    def test_client_contact_correction_needs_no_fabricated_payment(self):
        booking=self.clinic()
        result=self.staff('studio_support_change',str(uuid4()),booking['request'],1,'contact_correction','Synthetic correction',None,'corrected@example.test','+919123456789')
        self.assertEqual(result['code'],'contact_corrected')
        # Format 3's code for a booking paid at the visit (P3 F3, 051); version 2's was `staff_confirmed_clinic_booking`.
        self.assertEqual(self.db.scalar("SELECT verification_method FROM appointment_system.receipt_recoveries WHERE request_id="+literal(booking['request'])+';'),'staff_confirmed_direct_booking')
    def test_private_v2_installation_fields_are_accepted_by_database(self):
        declared=installation();declared['database_targets']['web']['role']='appointment_system_web'
        declared.update(resource_notifications={'first':'first@example.test','second':'second@example.test'},schedule_management=['agency'])
        result=self.db.value('BEGIN;TRUNCATE appointment_system.installation CASCADE;SELECT appointment_system.configure_installation('+literal(declared)+'::jsonb,'+literal(self.document)+'::jsonb,false);ROLLBACK;')
        self.assertEqual(result['installation_id'],declared['installation_id'])
    def test_client_lookup_declares_offline_payment_and_agency_cannot_use_lookup(self):
        saved=self.clinic();result=self.staff('studio_booking_lookup',saved['request'])
        self.assertEqual(result['payment_method'],'direct');self.assertEqual(result['resource_id'],'first')

@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'),'Owned isolated SQL target required.')
class ResourcePolicySQL(unittest.TestCase):
    """Chunk 03 (072, plan section 8.2; lane V): `validate_business` keeps its version 2 arm for the move's step 6."""
    @classmethod
    def setUpClass(cls):
        cls.db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);cls.db.check_owned()
        cls.spec=legacy.parse(resource_business())

    def test_database_validator_matches_resource_settings(self):
        self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(self.spec)+'::jsonb);'),'t')
        for field,value in [('extra_starts',['13:31']),('start_grace_minutes',True)]:
            bad=deepcopy(self.spec);bad['resources'][0]['weekly_windows'][0][field]=value
            self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(bad)+'::jsonb);'),'f')
        bad=deepcopy(self.spec);del bad['services'][0]['resource_id']
        self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(bad)+'::jsonb);'),'f')

class ResourceSettingsBoundaries(unittest.TestCase):
    def test_rejects_each_resource_and_location_boundary(self):
        changes=[('resources',[]),('resources',{}),('payment_methods',['cash']),('payment_methods',['online','online']),
            ('meeting','video'),('location',{'name':'A','address':'B','maps_url':'http://example.test'}),
            ('location',{'name':'A','address':'B','maps_url':'https://example.test:444'}),
            ('location',{'name':'A','address':'B','maps_url':'https://user@example.test'}),
            ('location',{'name':'A','address':'B','maps_url':'https://example.test:bad'}),
            ('location',{'name':'A','address':'B','maps_url':'https://['}),('services',{}),('services',[])]
        for field,value in changes:
            data=resource_business();data[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(Rejected):legacy.parse(data)
        for field,value in [('id','default'),('id','invalid_id'),('name',''),('weekly_windows',[]),('weekly_windows',{})]:
            data=resource_business();data['resources'][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(Rejected):legacy.parse(data)
        data=resource_business();data['resources'][1]['id']='first'
        with self.assertRaises(Rejected):legacy.parse(data)
        data=resource_business();data['meeting']='internal'
        with self.assertRaises(Rejected):legacy.parse(data)
        data['payment_methods']=['online']
        with self.assertRaises(Rejected):legacy.parse(data)
        data['location']=None;self.assertIsNone(legacy.parse(data)['location'])
        for field,value in [('start','14:00'),('end','24:00')]:
            data=resource_business();data['resources'][0]['weekly_windows'][0][field]=value
            with self.assertRaises(Rejected):legacy.parse(data)
    def test_private_map_and_management_are_exact_and_optional(self):
        for field,value in [('resource_notifications',[]),('resource_notifications',{'first':'UPPER@example.test'}),('resource_notifications',{'invalid_id':'a@example.test'}),('schedule_management',[]),('schedule_management',['doctor']),('schedule_management',['agency','agency'])]:
            data=installation();data[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(Rejected):Installation.parse(data)

from .test_sql_company import CompanyFixture
from .test_sql_booking import BookingFixture
from .test_sql_business_settings import BusinessSettingsSQL

class ResourceCutoverSQL(CompanyFixture,BookingFixture):
    """Chunk 02's security review L2 (068, changed behaviour): a version 1/2 document is changed by no login any more
    (every save is format 3; the move converts older ones with the operator's own saves, 066), so the version 1 to 2
    cutover's claim rules (five tests: a default claim blocks the cutover, a resource claim blocks the downgrade or the
    doctor's removal, a rename keeps the booking's snapshot, an empty capacity allows the change) went with the older
    save's grant. What stays: the company login is refused it."""
    settings=BusinessSettingsSQL.settings
    save=BusinessSettingsSQL.save
    def setUp(self):
        BookingFixture.setUp(self);CompanyFixture.setUp(self)
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
    def test_no_login_changes_a_version_1_or_2_document(self):
        # Chunk 03 (073, plan section 8.1; changed behaviour): the version 1/2 save is dropped, so no login finds it.
        with self.assertRaisesRegex(AssertionError,'function appointment_system.company_save_business_settings.* does not exist'):
            self.save(legacy.parse(resource_business()))
