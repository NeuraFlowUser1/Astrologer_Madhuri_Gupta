"""P2 on a real database: booking a time under format 3 (plan chunk 02, §6), all invented."""
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import json
import math
import time
from appointment_system.appointment_facts import appointment_facts
from appointment_system.backup.database import INVARIANTS
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .settings_v3_cases import IN_PERSON,provider,service
from .sql_settings_v3 import ABSENT,EPOCH,LOCAL_STARTS,WEB,BookingV3Fixture,booking_profile
from .test_resource_booking import resource_business

HOOKS=('direct_note','self_service','Asha ji','email_budget','hours_and_leave')
SNAPSHOT_KEYS={'id','provider_id','names','enabled','duration_minutes','pricing','required_preparation','name','resource_id',
               'resource_name','provider_names','facts_version','settings_version','meeting','meeting_platform','location',
               'display_duration','amount_paise','questions','currency','promise','promise_digest',
               # 052: her seller details and message language are frozen into the terms.
               'seller','message_language'}
PROMISE={'provider_id':'asha','service_id':'asha-first','payment':'online','amount_paise':60000,'maximum_questions':1,
         'pricing_kind':'fixed','duration_minutes':45,'cancellation':{'rule':'talk','hours':None}}
ROLES={'web':WEB,'staff':'abs_staff','worker':'abs_worker','backup':'abs_backup','maintenance':'abs_maintenance','journal':'abs_journal'}
SOURCE=Path(__file__).parents[1]/'engine/appointment_system/migrations/043_format_3_booking.sql'


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


class FreeTimesSQL(BookingV3Fixture):
    """S10: free times come from her own row, and the answer carries the promise to echo."""

    def test_her_hours_with_grace_and_extra_starts_give_the_times_in_the_v3_shape(self):
        answer=self.available()
        # 048 (C7): the day answer also carries the taken starts and the day's state.
        self.assertEqual(set(answer),{'settings_version','service','promise','date','server_now','slots','taken','day'})
        self.assertEqual((answer['taken'],answer['day']),([],'open'))
        self.assertEqual(answer['settings_version'],3)
        self.assertEqual(answer['service'],{'id':'asha-first','provider_id':'asha','duration_minutes':45,'questions':1,
                                            'amount_paise':60000,'timezone':'Asia/Kolkata'})
        self.assertEqual((answer['promise'],answer['date']),(fingerprint(PROMISE),str(self.day)))
        self.assertEqual(self.local_starts(answer),LOCAL_STARTS)
        for slot in answer['slots']:
            self.assertEqual(datetime.fromisoformat(slot['ends_at'])-datetime.fromisoformat(slot['starts_at']),timedelta(minutes=45))
        for hook in HOOKS:self.assertNotIn(hook,json.dumps(answer,ensure_ascii=False))

    def test_notice_and_horizon_bound_the_days(self):
        self.document['notice_minutes']=10080;self.use(self.document)
        self.assertEqual(self.available()['slots'],[])
        later=self.available(day=self.local_day(8))
        self.assertEqual(self.local_starts(later),LOCAL_STARTS)
        floor=datetime.fromisoformat(later['server_now'])+timedelta(minutes=10080)
        self.assertTrue(all(datetime.fromisoformat(slot['starts_at'])>=floor for slot in later['slots']))
        self.document['notice_minutes']=120;self.use(self.document)
        # Session 3.1 (C11): a window of 21 days is today and the next 20.
        self.assertEqual(self.local_starts(self.available(day=self.local_day(20))),LOCAL_STARTS)
        self.assertEqual(self.available(day=self.local_day(21))['slots'],[])

    def test_the_times_follow_the_documents_timezone(self):
        self.document['timezone']='Asia/Dubai';self.use(self.document)
        day=self.local_day(2,'Asia/Dubai')
        answer=self.available(day=day)
        self.assertEqual(answer['service']['timezone'],'Asia/Dubai')
        self.assertEqual(self.local_starts(answer,'Asia/Dubai'),LOCAL_STARTS)
        self.assertEqual(datetime.fromisoformat(answer['slots'][0]['starts_at']),datetime.fromisoformat(self.at('10:00',day,'Asia/Dubai')))

    def test_per_question_pricing_and_bad_numbers_of_questions(self):
        self.assertEqual(self.available(questions=2),{'code':'service_unavailable'})
        self.document['services'][0]['pricing']={'kind':'per_question','amount_paise':25000,'maximum_questions':3}
        self.use(self.document)
        for questions,amount in ((1,25000),(2,50000),(3,75000)):
            with self.subTest(questions=questions):
                answer=self.available(questions=questions)
                self.assertEqual((answer['service']['questions'],answer['service']['amount_paise']),(questions,amount))
                self.assertEqual(answer['promise'],self.promise())
        for questions in (0,4,11,-1,None):
            with self.subTest(questions=questions):self.assertEqual(self.available(questions=questions),{'code':'service_unavailable'})

    def test_her_close_time_blocks_and_another_providers_does_not(self):
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile())
        # 049/050 and 047: she is bookable only with her own account and, under Google Meet, her calendar.
        self.bookable('bina')
        def close(who):
            self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),"
                        "'Synthetic closure',"+literal(self.at('10:00'))+','+literal(self.at('10:30'))+','+literal(who)+');')
        close('bina')
        self.assertEqual(self.local_starts(self.available()),LOCAL_STARTS)
        self.assertEqual(self.local_starts(self.available('bina-first')),LOCAL_STARTS[1:])
        close('asha')
        self.assertEqual(self.local_starts(self.available()),LOCAL_STARTS[1:])

    def test_an_unknown_service_and_her_missing_row_give_nothing(self):
        self.assertEqual(self.available('nothing-here'),{'code':'service_unavailable'})
        statement="SELECT count(*) FROM appointment_system.resource_schedule_starts(appointment_system.current_business(),{},45,"+literal(str(self.day))+"::date,clock_timestamp());"
        # Session 3.1 (C1): she stops at her window's end, so 11:30 and 12:00 are no longer starts.
        self.assertEqual(self.db.scalar(statement.format("'asha'")),str(len(LOCAL_STARTS)))
        self.assertEqual(self.db.scalar(statement.format("'nobody'")),'0')
        self.fill('asha',booking_profile()|{'hours':[]})
        self.assertEqual(self.db.scalar(statement.format("'asha'")),'0')


class OffSwitchesSQL(BookingV3Fixture):
    """Every switch that touches booking is refused by the database, not only hidden on the page."""

    CASES={
        'her booking off':lambda d:d['providers'][0].update(booking=False),
        'hidden':lambda d:d['providers'][0].update(shown=False),
        'archived':lambda d:d['providers'][0].update(status='archived',shown=False),
        'draft':lambda d:d['providers'][0].update(status='draft',shown=False),
        'service off':lambda d:d['services'][0].update(enabled=False),
    }
    # 051/054 (changed behaviour): with online payment off, for the site or for her, she is still bookable on the
    # direct route (paid at the consultation); the promise says so.
    DIRECT={
        'site online payment off':lambda d:d['site'].update(online_payment=False),
        'her online payment off':lambda d:d['providers'][0]['payment'].update(online=False),
    }

    def test_every_off_switch_closes_availability_and_checkout(self):
        for name,change in list(self.CASES.items())+[('no hours',None)]:
            with self.subTest(name):
                self.use(self.document);self.fill('asha',booking_profile())
                draft=self.draft()
                if change is None:self.fill('asha',booking_profile()|{'hours':[]})
                else:
                    document=deepcopy(self.document);change(document);self.use(document)
                self.assertIsNone(self.promise())
                self.assertEqual(self.available(),{'code':'service_unavailable'})
                self.refused_booking(draft,'service_unavailable')
        for name,change in self.DIRECT.items():
            with self.subTest(name):
                document=deepcopy(self.document);change(document);self.use(document);self.fill('asha',booking_profile())
                self.assertEqual(self.promised()['payment'],'direct')
                self.assertEqual(self.available()['promise'],self.promise())

    def test_the_big_switch_off_answers_booking_disabled(self):
        draft=self.draft();self.assertEqual(self.admit(draft),'pending')
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        self.refused('P0444','booking disabled',"SELECT appointment_system.available_times('asha-first',"+literal(str(self.day))+"::date,1);",role=WEB)
        self.refused('P0444','booking disabled',self.reserve_statement(draft),role=WEB)
        self.refused('P0444','booking disabled','SELECT appointment_system.booking_browsing_open();',role=WEB)
        self.assertEqual(self.bookings(),0)


class CheckoutSQL(BookingV3Fixture):
    def test_a_held_online_booking_freezes_the_terms_and_its_order_uses_the_installation_account(self):
        draft=self.draft()
        answer=self.reserve(draft)
        self.assertEqual(answer['code'],'reserved');self.assertEqual(set(answer),{'code','booking_id'})
        row=self.booking(answer['booking_id'])
        self.assertEqual((row['state'],row['resource_id'],row['payment_method'],row['booking_for'],row['amount_paise'],row['service_id']),
                         ('held','asha','online','self',60000,'asha-first'))
        self.assertEqual(row['policy_version'],fingerprint(self.document))
        self.assertEqual(row['preparation'],{'birth_date':'1990-04-12','birth_time':'06:30','birth_place':'Synthetic town','notes':''})
        snapshot=row['service_snapshot']
        self.assertEqual(set(snapshot),SNAPSHOT_KEYS)
        self.assertEqual({key:snapshot[key] for key in ('id','provider_id','resource_id','name','resource_name','facts_version','settings_version',
                                                        'meeting','meeting_platform','location','display_duration','amount_paise','questions',
                                                        'currency','required_preparation','promise','promise_digest')},
                         {'id':'asha-first','provider_id':'asha','resource_id':'asha','name':'पहली सलाह','resource_name':'आशा जी',
                          'facts_version':2,'settings_version':3,'meeting':'google_meet','meeting_platform':'Google Meet','location':None,
                          'display_duration':True,'amount_paise':60000,'questions':1,'currency':'INR',
                          'required_preparation':['birth_date','birth_time'],'promise':PROMISE,'promise_digest':fingerprint(PROMISE)})
        self.assertEqual(snapshot['provider_names'],{'hi':'आशा जी','en':'Asha ji'})
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_orders;'),'1')
        order=self.db.value('SELECT jsonb_build_object(\'merchant_id\',merchant_id,\'mode\',mode,\'credential_version\',credential_version) '
                            'FROM appointment_system.payment_orders WHERE booking_id='+literal(answer['booking_id'])+';')
        # 049/050: her own account; a test installation takes `test` mode only (049 A5).
        self.assertEqual(order,{'merchant_id':'SyntheticMerchant','mode':'test','credential_version':'fixture'})
        self.assertEqual(self.db.scalar('SELECT resource_id FROM appointment_system.slot_claims WHERE booking_id='+literal(answer['booking_id'])+';'),'asha')
        self.assertEqual(self.db.scalar('SELECT active_checkout_id::text FROM appointment_system.checkout_contexts WHERE id='+literal(draft['context'])+';'),
                         answer['booking_id'])
        self.assertEqual(self.outcome(draft),'committed')
        self.assertEqual(set(self.db.value(INVARIANTS).values()),{0})
        # Her claim covers 10:00-10:55 (the 10-minute buffer after), so 10:30 is gone and 11:00 stays (since session 3.1,
        # C1, she stops at her window's end: no 11:30 or 12:00).
        self.assertEqual(self.local_starts(self.available()),['11:00','11:15'])

    def test_in_person_freezes_the_place_and_someone_else_is_stored(self):
        self.document|={'meeting':'in_person','location':IN_PERSON,'appointment_changes':'legacy_notice'}
        self.use(self.document)
        answer=self.reserve(self.draft(booking_for='other',declaration=True))
        row=self.booking(answer['booking_id'])
        self.assertEqual(row['booking_for'],'other')
        self.assertEqual({key:row['service_snapshot'][key] for key in ('meeting','meeting_platform','location')},
                         {'meeting':'in_person','meeting_platform':'Main office','location':IN_PERSON})

    def test_the_copied_refusals_each_answer_their_own_code(self):
        cases=(('phone missing',{'phone':ABSENT},'invalid_details'),
               ('phone blank',{'phone':''},'invalid_details'),
               ('two questions for a fixed fee',{'questions':2},'invalid_details'),
               ('questions as text',{'questions':'1'},'invalid_details'),
               ('questions as a fraction',{'questions':1.5},'invalid_details'),
               ('questions above ten',{'questions':11},'invalid_details'),
               ('outside her hours',{'starts_at':self.at('13:00')},'time_unavailable'),
               ('off her step',{'starts_at':self.at('10:05')},'time_unavailable'),
               ('beyond the horizon',{'starts_at':self.at('10:00',self.local_day(22))},'time_unavailable'),
               ('a word for a time',{'starts_at':'tomorrow'},'invalid_time'),
               ('no offset',{'starts_at':self.at('10:00')[:-6]},'invalid_time'),
               ('an impossible offset',{'starts_at':self.at('10:00')[:-6]+'+99:00'},'invalid_time'),
               ('an impossible date',{'starts_at':str(self.day)[:5]+'13-40T10:00:00+05:30'},'invalid_time'),
               ('an unknown time zone',{'starts_at':str(self.day)+' 10:00:00 Nowhere/Zone Z'},'invalid_time'),
               ('a required field left blank',{'birth_time':''},'preparation_required'),
               ('no name',{'full_name':' '},'invalid_details'),
               ('a birth date in the future',{'birth_date':str(self.local_day(3))},'invalid_details'),
               ('a birth date that is not text',{'birth_date':19900412},'invalid_details'),
               ('a birth date that is not a day',{'birth_date':'1990-02-30'},'invalid_details'),
               ('a birth time not in hours and minutes',{'birth_time':'6:30'},'invalid_details'),
               ('a birth place too long',{'birth_place':'p'*201},'invalid_details'),
               ('notes too long',{'notes':'n'*4001},'invalid_details'),
               ('notes as null',{'notes':None},'invalid_details'),
               ('a control character in the name',{'full_name':'Synthetic\x07Visitor'},'invalid_details'),
               ('a name too long',{'full_name':'S'*101},'invalid_details'),
               ('an email in the wrong shape',{'email':'not-an-address'},'invalid_details'),
               ('an email too long',{'email':'v'*245+'@example.in'},'invalid_details'),
               ('an unknown service',{'service_id':'nothing-here'},'service_unavailable'),
               ('no promise',{'promise':ABSENT},'invalid_details'),
               ('a short promise',{'promise':'abc'},'invalid_details'),
               ('a promise that is not text',{'promise':7},'invalid_details'),
               ('no person',{'booking_for':ABSENT},'invalid_details'),
               ('an unknown person',{'booking_for':'friend'},'invalid_details'),
               ('an older request version',{'normalization_version':2},'invalid_details'),
               ('version 3.0',{'normalization_version':3.0},'invalid_details'))
        for name,changes,code in cases:
            with self.subTest(name):self.refused_booking(self.draft(**changes),code)

    def test_more_questions_than_the_service_allows(self):
        self.document['services'][0]['pricing']={'kind':'per_question','amount_paise':25000,'maximum_questions':3};self.use(self.document)
        self.refused_booking(self.draft(questions=4),'invalid_details')
        answer=self.reserve(self.draft(questions=3))
        self.assertEqual(self.booking(answer['booking_id'])['amount_paise'],75000)

    def test_payment_needs_the_installation_account(self):
        # 049/050 and C17 (changed behaviour): format 3 pays her own account, matched in the host's ready list; the refusal
        # names her and, while her account is active and unmarked but not listed, her account (for the host-keys mark).
        mine={'merchant_id':'SyntheticMerchant','mode':'test','credential_version':'fixture'}
        draft=self.draft()
        self.assertEqual(self.reserve(draft,account=False),{'code':'payment_not_configured','provider_id':'asha','account':mine})
        self.assertEqual((self.outcome(draft),self.bookings()),('rejected',0))
        draft=self.draft()
        self.assertEqual(self.admit(draft),'pending')
        statement=self.reserve_statement(draft).replace(literal(self.ready()),
                                                        literal([{'provider_id':'asha'}|mine|{'merchant_id':'OtherMerchant'}]))
        self.assertEqual(self.db.value(statement,role=WEB),{'code':'payment_not_configured','provider_id':'asha','account':mine})
        self.assertEqual((self.outcome(draft),self.bookings()),('rejected',0))

    def test_payment_needs_the_installation_account_open_to_visitors(self):
        # 049/050 (changed behaviour): the installation's one account and its opening to visitors (`public_open`) are
        # versions 1 and 2 only; a format 3 checkout is decided by her own account, whatever `public_open` says.
        saved=self.db.scalar('SELECT public_open FROM appointment_system.intake_settings;')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.intake_settings SET public_open='+('true' if saved=='t' else 'false')+';')
        self.db.sql('UPDATE appointment_system.intake_settings SET public_open=false;')
        self.assertEqual(self.reserve(self.draft())['code'],'reserved')

    def test_email_verification_on_needs_a_grant(self):
        self.document|={'booking_verification':{'email':True,'sms':False},'required_contacts':['email','phone']};self.use(self.document)
        self.refused_booking(self.draft(),'invalid_details')
        self.refused_booking(self.draft(email='visitor@example.test'),'verification_required')

    def test_a_replay_answers_the_same_booking_and_a_changed_payload_is_a_conflict(self):
        draft=self.draft();first=self.reserve(draft)
        self.assertEqual(self.reserve(draft,admitted=True),{'code':'existing','booking_id':first['booking_id']})
        draft['payload']['full_name']='Changed Visitor'
        self.assertEqual(self.reserve(draft,admitted=True),{'code':'request_conflict'})
        rejected=self.draft(promise='0'*64);self.reserve(rejected)
        self.assertEqual(self.reserve(rejected,admitted=True),{'code':'request_rejected'})
        self.assertEqual(self.bookings(),1)

    def test_one_open_checkout_per_context(self):
        first=self.draft();self.assertEqual(self.reserve(first)['code'],'reserved')
        # An offered time (session 3.1, C1: 12:00 is no longer one), so only the open checkout refuses it.
        self.refused_booking(self.draft(context=first['context'],start=self.at('11:15')),'checkout_in_progress')
        self.refused_booking(self.draft(start=self.at('10:30')),'time_unavailable')

    def test_a_claim_written_beside_the_window_lock_still_cannot_overlap(self):
        # The uncommitted claim is invisible to the overlap check, so only the exclusion constraint
        # can catch it: the insert waits for it and the violation becomes time_unavailable.
        draft=self.draft();self.assertEqual(self.admit(draft),'pending')
        claim=("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),"
               "'Synthetic closure',"+literal(self.at('10:00'))+','+literal(self.at('10:30'))+",'asha');")
        thread,outcome=self.holding(claim,seconds=3)
        started=time.monotonic()
        answer=self.db.value(self.reserve_statement(draft),role=WEB)
        self.assertGreater(time.monotonic()-started,1)
        self.committed(thread,outcome)
        self.assertEqual(answer,{'code':'time_unavailable'})
        self.assertEqual((self.outcome(draft),self.bookings()),('rejected',0))

    def test_the_notice_is_checked_again_after_the_capacity_lock(self):
        # Her start is minute-aligned, so the notice can be set to end exactly at a coming minute
        # boundary, and the window lock (82178, the UTC day) is held past it: the first check passes
        # before the boundary and only the re-check after the lock can refuse. Takes up to a minute.
        start=datetime.fromisoformat(self.at('10:00'))
        draft=self.draft(start=start.isoformat());self.assertEqual(self.admit(draft),'pending')
        clock='SELECT extract(epoch FROM clock_timestamp());'
        now=float(self.db.scalar(clock));boundary=math.ceil((now+6)/60)*60
        # Every psql call has a 45-second limit (tools/checks/sql_target.py command()), and both the held
        # lock and the waiting checkout last until just past the boundary: wait until it is at most ~20 s
        # away, so neither call can reach that limit, whatever second of the minute the test starts in.
        if boundary-now>25:time.sleep(boundary-now-20)
        self.document['notice_minutes']=int(start.timestamp()-boundary)//60;self.use(self.document)
        day="(("+literal(start.isoformat())+"::timestamptz AT TIME ZONE 'UTC')::date-date '1970-01-01')"
        hold=round(boundary+1.5-float(self.db.scalar(clock)),2)
        thread,outcome=self.holding('SELECT pg_advisory_xact_lock(82178,'+day+');',seconds=hold)
        self.assertLess(time.time(),boundary-1)
        answer=self.db.value(self.reserve_statement(draft),role=WEB)
        self.assertGreater(time.time(),boundary)
        self.committed(thread,outcome)
        self.assertEqual(answer,{'code':'time_unavailable'})
        self.assertEqual((self.outcome(draft),self.bookings()),('rejected',0))

    def test_for_whom_is_required_on_format_3_and_never_changes(self):
        booking=self.reserve(self.draft())['booking_id']
        self.refused('23514','immutable booking person',
                     "UPDATE appointment_system.bookings SET booking_for='other' WHERE id="+literal(booking)+';',role='postgres')
        self.db.sql("UPDATE appointment_system.bookings SET revision=revision WHERE id="+literal(booking)+';')
        self.refused('23514','immutable booking capacity and payment method',
                     "UPDATE appointment_system.bookings SET resource_id='bina' WHERE id="+literal(booking)+';',role='postgres')
        copy=("INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,amount_paise,currency,"
              "starts_at,ends_at,practice_timezone,full_name,phone,hold_expires_at,receipt_expires_at,created_at,activation_epoch,resource_id,booking_for) "
              "SELECT gen_random_uuid(),gen_random_uuid(),context_id,'cancelled',service_id,policy_version,service_snapshot,amount_paise,currency,"
              "starts_at+interval '1 day',ends_at+interval '1 day',practice_timezone,full_name,phone,hold_expires_at,receipt_expires_at+interval '1 day',"
              "created_at,activation_epoch,resource_id,{} FROM appointment_system.bookings WHERE id="+literal(booking)+';')
        self.refused('23514','new row for relation "bookings" violates check constraint "bookings_booking_for_required"',copy.format('NULL'),role='postgres')
        self.refused('23514','new row for relation "bookings" violates check constraint "bookings_booking_for_check"',copy.format("'friend'"),role='postgres')
        self.place_booking('asha',state='cancelled')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.bookings WHERE booking_for IS NULL;'),'1')


class PromiseSQL(BookingV3Fixture):
    """S18: only a change to what this service promises refuses a checkout in flight."""

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile())
        # 049/050 and 047: her colleague is bookable only with her own account and calendar.
        self.bookable('bina')

    def test_a_stale_hash_answers_the_current_promise_and_its_hash_and_the_retry_books(self):
        draft=self.draft(promise='0'*64)
        answer=self.reserve(draft)
        self.assertEqual(answer,{'code':'promise_changed','promise':PROMISE,'promise_digest':fingerprint(PROMISE)})
        self.assertEqual((self.outcome(draft),self.bookings()),('rejected',0))
        retry=self.draft(context=draft['context'],promise=answer['promise_digest'])
        self.assertEqual(self.reserve(retry)['code'],'reserved')

    def test_the_owner_changing_another_providers_fee_never_refuses_her_checkout(self):
        draft=self.draft()
        self.document['services'][1]['pricing']['amount_paise']=90000
        self.assertTrue(self.save(self.document)['saved'])
        self.assertIsNotNone(self.promise('bina','bina-first'))
        self.assertEqual(self.reserve(draft)['code'],'reserved')

    def test_the_owner_changing_her_fee_or_her_rule_refuses_with_the_new_promise(self):
        for change,promise in ((lambda d:d['services'][0]['pricing'].update(amount_paise=70000),PROMISE|{'amount_paise':70000}),
                               (lambda d:d['providers'][0].update(cancellation={'rule':'free_until','hours':24}),
                                PROMISE|{'amount_paise':70000,'cancellation':{'rule':'free_until','hours':24}})):
            with self.subTest(promise=promise):
                draft=self.draft()
                change(self.document);self.assertTrue(self.save(self.document)['saved'])
                answer=self.reserve(draft)
                self.assertEqual(answer,{'code':'promise_changed','promise':promise,'promise_digest':fingerprint(promise)})
                retry=self.draft(context=draft['context'],promise=answer['promise_digest'])
                booked=self.booking(self.reserve(retry)['booking_id'])
                self.assertEqual((booked['amount_paise'],booked['service_snapshot']['promise']),(70000,promise))
                self.db.sql("UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=clock_timestamp();"
                            "UPDATE appointment_system.slot_claims SET released_at=clock_timestamp();"
                            "UPDATE appointment_system.checkout_contexts SET active_checkout_id=NULL;")

    def test_her_contact_line_save_never_refuses_her_checkout(self):
        draft=self.draft()
        profile=booking_profile();profile['contact']['phone']['shown']=True
        self.assertTrue(self.save_profile(profile)['saved'])
        self.assertEqual(self.reserve(draft)['code'],'reserved')


class OptionsSQL(BookingV3Fixture):
    """S3: birth details and "for someone else" are refused once their switch is off."""

    def test_birth_details_off_refuses_birth_fields_and_no_longer_requires_them(self):
        self.document['site']['birth_details']=False;self.use(self.document)
        blank={'birth_date':None,'birth_time':'','birth_place':''}
        for field,value in (('birth_date','1990-04-12'),('birth_time','06:30'),('birth_place','Synthetic town')):
            with self.subTest(field):self.refused_booking(self.draft(**blank|{field:value}),'option_unavailable')
        answer=self.reserve(self.draft(**blank,notes='Synthetic question'))
        snapshot=self.booking(answer['booking_id'])['service_snapshot']
        self.assertEqual(snapshot['required_preparation'],[])

    def test_someone_else_needs_its_switch_and_the_permission_tick(self):
        self.refused_booking(self.draft(booking_for='other'),'invalid_details')
        self.refused_booking(self.draft(booking_for='other',declaration=False),'invalid_details')
        self.refused_booking(self.draft(booking_for='self',declaration=True),'invalid_details')
        self.document['site']['booking_for_someone_else']=False;self.use(self.document)
        self.refused_booking(self.draft(booking_for='other',declaration=True),'option_unavailable')
        self.assertEqual(self.reserve(self.draft())['code'],'reserved')


class OldShapesSQL(BookingV3Fixture):
    """A page from before a move is told to refresh, in both directions of S12's one-way move."""

    def test_a_v1_or_v2_request_on_format_3_must_refresh(self):
        for changes in ({'quote_version':fingerprint(self.document)},{'payment_method':'online'},{'quote_version':None}):
            with self.subTest(changes):self.refused_booking(self.draft(**changes),'upgrade_required')

    def test_a_format_3_request_on_a_v2_document_must_refresh(self):
        promise=self.promise()
        self.use(resource_business(),rows=False)
        self.refused_booking(self.draft(promise=promise),'upgrade_required')

    def test_a_format_3_request_on_a_v1_document_must_refresh(self):
        # Chunk 03 (lane VR): `forget_format_3` now leaves the format 3 twin saved; this test is about a version 1
        # document. Chunk 03 (072, plan J11; changed behaviour, build map row V-3): version 1's `quote_changed` arm left
        # with its checkout entry (073), so a version 1 document's checkout tells the page to refresh, its admission
        # rejected and nothing booked, as a version 2 document's does.
        promise=self.promise();self.forget_to_version_1()
        self.refused_booking(self.draft(promise=promise,service_id='consultation'),'upgrade_required')


class ReadersSQL(BookingV3Fixture):
    """The receipt and the name-and-phone lookup read a format 3 booking as they read v2 (D3)."""

    def test_the_receipt_snapshot_reads_the_frozen_facts(self):
        draft=self.draft();booking=self.reserve(draft)['booking_id']
        receipt=self.db.value('SELECT appointment_system.api_receipt_snapshot('+literal(draft['request'])+');',role=WEB)['booking']
        self.assertEqual(receipt['booking_id'],booking)
        self.assertEqual({key:receipt[key] for key in ('facts_version','resource_id','resource_name','payment_method','amount_due_paise',
                                                       'location','display_duration','service_name','meeting_mode','state','amount_paise')},
                         {'facts_version':2,'resource_id':'asha','resource_name':'आशा जी','payment_method':'online','amount_due_paise':0,
                          'location':None,'display_duration':True,'service_name':'पहली सलाह','meeting_mode':'google_meet','state':'held',
                          'amount_paise':60000})
        # The engine's own reader of these facts accepts them as they are.
        facts=appointment_facts(receipt)
        self.assertEqual((facts['resource_id'],facts['payment_method'],facts['location']),('asha','online',None))
        snapshot=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking)+');')
        self.assertEqual((snapshot['facts_version'],snapshot['resource_name'],snapshot['service_snapshot']['name'],snapshot['questions']),
                         (2,'आशा जी','पहली सलाह',1))

    def test_the_name_and_phone_lookup_lists_and_opens_it(self):
        draft=self.draft();self.reserve(draft)
        epoch=self.db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')
        args=['Synthetic Visitor','+919876543212',epoch,None,None,None,None,None]
        listed=self.db.value('SELECT appointment_system.booking_details('+','.join(literal(x) for x in args)+');',role=WEB)
        self.assertEqual(len(listed['items']),1)
        item=listed['items'][0]
        self.assertEqual({key:item[key] for key in ('request_id','facts_version','resource_id','resource_name','display_duration','service_name','appointment_state')},
                         {'request_id':draft['request'],'facts_version':2,'resource_id':'asha','resource_name':'आशा जी','display_duration':True,
                          'service_name':'पहली सलाह','appointment_state':'held'})
        args[3]=draft['request']
        opened=self.db.value('SELECT appointment_system.booking_details('+','.join(literal(x) for x in args)+');',role=WEB)['booking']
        self.assertEqual((opened['facts_version'],opened['payment_method'],opened['resource_id']),(2,'online','asha'))


class BrowsingSQL(BookingV3Fixture):
    """Plan 2f: the checkout context asks only whether booking may be browsed, for every version."""

    STATEMENT='SELECT appointment_system.booking_browsing_open();'

    def test_it_follows_the_saved_flag_on_every_version(self):
        self.addCleanup(self.db.sql,'UPDATE appointment_system.intake_settings SET schedule_browsing_open=true;')
        self.assertEqual(self.db.scalar(self.STATEMENT,role=WEB),'t')
        self.db.sql('UPDATE appointment_system.intake_settings SET schedule_browsing_open=false;')
        self.assertEqual(self.db.scalar(self.STATEMENT,role=WEB),'f')
        self.db.sql('UPDATE appointment_system.intake_settings SET schedule_browsing_open=true;')
        self.use(resource_business(),rows=False)
        self.assertEqual(self.db.scalar(self.STATEMENT,role=WEB),'t')
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.assertEqual(self.db.scalar(self.STATEMENT,role=WEB),'t')

    def test_a_policy_that_is_not_saved_reads_closed(self):
        self.addCleanup(self.db.sql,'ALTER TABLE appointment_system.intake_settings ENABLE TRIGGER ALL;')
        version=self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.intake_settings SET policy_version='+literal(version)+';')
        self.db.sql("ALTER TABLE appointment_system.intake_settings DISABLE TRIGGER ALL;UPDATE appointment_system.intake_settings SET policy_version='"+'f'*64+"';")
        self.assertEqual(self.db.scalar(self.STATEMENT,role=WEB),'f')


class GrantsSQL(BookingV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for purpose,role in ROLES.items():
            cls.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')

    def privilege(self,role,signature):
        return self.db.scalar('SELECT has_function_privilege('+literal(role)+','+literal('appointment_system.'+signature)+",'EXECUTE');")

    def test_only_the_web_login_runs_the_booking_entries_and_nobody_the_inner_ones(self):
        others=[role for role in ROLES.values() if role!=WEB]+['abs_company']
        for signature in ('booking_browsing_open()','available_times(text,date,integer)','reserve_configured_checkout(uuid,uuid,text,text,jsonb,jsonb)'):
            with self.subTest(signature):
                self.assertEqual(self.privilege(WEB,signature),'t')
                for role in others:self.assertEqual(self.privilege(role,signature),'f',role)
        for signature in ('schedule_starts_from_windows(jsonb,jsonb,integer,date,timestamptz,timestamptz)','booking_terms_v3(jsonb,jsonb,integer,jsonb)',
                          'entry_available_times_v3(text,date,integer)','checkout_details_reason(jsonb,jsonb,jsonb,timestamptz)',
                          'entry_reserve_checkout_v3(uuid,uuid,text,text,jsonb,jsonb)','locked_settings_version()','entry_booking_browsing_open()',
                          'resource_schedule_starts(jsonb,text,integer,date,timestamptz,timestamptz)','public_read_preparation(jsonb,jsonb)'):
            with self.subTest(signature):
                for role in list(ROLES.values())+['abs_company']:self.assertEqual(self.privilege(role,signature),'f',role)
        self.refused('42501','permission denied for function entry_reserve_checkout_v3',
                     "SELECT appointment_system.entry_reserve_checkout_v3(gen_random_uuid(),gen_random_uuid(),repeat('a',64),repeat('b',64),'{}'::jsonb,NULL);",role=WEB)

    def test_every_function_of_this_change_is_closed_to_public_and_definers_pin_their_lookup(self):
        lines=SOURCE.read_text().splitlines()
        created=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE FUNCTION')})
        replaced=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE OR REPLACE FUNCTION')})
        # Session 3.1 (C1) added provider_windows to 043.
        self.assertEqual(created,['booking_browsing_open','booking_terms_v3','checkout_details_reason','entry_available_times_v3',
                                  'entry_booking_browsing_open','entry_reserve_checkout_v3','locked_settings_version','provider_windows',
                                  'schedule_starts_from_windows'])
        self.assertEqual(replaced,['available_times','protect_booking_resource','reserve_configured_checkout','resource_schedule_starts'])
        listed='('+','.join(literal(name) for name in created+replaced)+')'
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                                        "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+" AND a.grantee=0;"),'0')
        definers=self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace "
                               "AND p.proname IN "+listed+" AND p.prosecdef;")
        self.assertEqual(definers,['available_times','booking_browsing_open','entry_available_times_v3','entry_booking_browsing_open',
                                   'entry_reserve_checkout_v3','reserve_configured_checkout','resource_schedule_starts'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+
                                        " AND NOT 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(coalesce(p.proconfig,'{}'));"),'0')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+
                                        " AND pg_get_userbyid(p.proowner)<>'appointment_system_owner';"),'0')
        self.assertNotIn('TO PUBLIC',SOURCE.read_text().upper())
