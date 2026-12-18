"""P2 on a real database: the staff side under format 3 (plan chunk 03 part A, §6), all invented.

Bookings are real format 3 bookings (checkout, then confirmed as a captured payment would), so their
snapshots carry facts_version 2, settings_version 3 and booking_for as the engine writes them.
"""
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
from uuid import uuid4
import json
import time
from tools.checks.sql_target import literal
from .settings_v3_cases import provider,service
from .sql_settings_v3 import UNSUPPORTED,WEB,BookingV3Fixture,booking_profile
from .test_resource_booking import resource_business

CLIENT='123456789-syntheticclient.apps.googleusercontent.com'
SOURCE=Path(__file__).parents[1]/'engine/appointment_system/migrations/044_format_3_staff.sql'
HOOKS=('direct_note','self_service','Asha ji','email_budget','hours_and_leave')
# Ruling W-R1 (065, changed behaviour): the format 3 policy also carries `read`, the public read's own body.
POLICY_KEYS={'settings_version','server_now','schedule_browsing_open','booking_verification_policy_hash','required_contacts','booking_verification',
             'read'}
DETAIL_KEYS={'appointment_changes','code','claim_id','revision','state','name','service','reference','starts_at','ends_at','can_cancel',
             'can_reschedule','policy_guidance','resource_id','resource_name','payment_method'}
# Her booking page's format 3 facts beside `booking_for` (063 staff_booking_facts, re-made from 060; additive keys of
# the detail). Changed behaviour: no `history` (RD-49), `did_not_take_place` added (RD-50).
FORMAT_3_FACTS={'receipt','contact','people','question','language','did_not_take_place'}
ROLES=('appointment_system_web','abs_staff','abs_worker','abs_backup','abs_maintenance','abs_journal','abs_company')
# Chunk 03 (073, plan section 8; lane V): the plain close (studio_calendar_close, entry_studio_calendar_close and
# close_calendar), the time context and the version 1/2 policy entry are dropped (`test_sql_v12_retired` proves each).
DROPPED_073={'studio_calendar_close','entry_studio_calendar_close','close_calendar','studio_time_context','entry_public_policy'}
STAFF_WRAPPERS=('studio_appointment_cancel','studio_appointment_detail','studio_appointment_reschedule',
                'studio_calendar_list','studio_calendar_close_resource')


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


def instant(value):
    return datetime.fromisoformat(value)


class StaffV3Fixture(BookingV3Fixture):
    """A saved format 3 document, one bookable astrologer and the team signed in through the plug.

    Since 064 the studio and its staff login are gone (`abs_staff` reaches no staff function): every staff function
    is reached as the plug reaches it, by the company login in the owner scope of a lease (plug_actions._staff_call;
    contract docs/room-plug.md §9.1). CompanyFixture's lease (role master) is that session: `self.token` at the
    owner's support place."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Still provisioned, so GrantsSQL can prove the studio's staff login reaches nothing.
        cls.db.scalar("SELECT appointment_system.provision_login('abs_staff','staff');")

    def setUp(self):
        super().setUp()
        self.origin=self.declared['origin'];self.support=self.place
        self.session=self.token
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.checkout_contexts CASCADE;')

    # Calls, as the plug makes them (session, client, place).
    def statement(self,name,*values,session=None,origin=None):
        return ('SELECT appointment_system.'+name+'('+','.join(literal(value) for value in
                (session or self.session,self.client_id,origin or self.support,*values))+');')

    def staff(self,name,*values,role='abs_company',**where):
        return self.db.value(self.statement(name,*values,**where),role=role)

    def detail(self,booking,**where):
        return self.staff('studio_appointment_detail',booking['claim'],**where)

    def move_statement(self,booking,local,*,day=None,revision=1,operation=None,reason='Synthetic move',**where):
        return self.statement('studio_appointment_reschedule',operation or str(uuid4()),booking['claim'],revision,reason,
                              self.at(local,day),**where)

    def move(self,booking,local,*,role='abs_company',**options):
        return self.db.value(self.move_statement(booking,local,**options),role=role)

    def cancel(self,booking,*,revision=1,operation=None,reason='Synthetic cancellation',role='abs_company',**where):
        return self.staff('studio_appointment_cancel',operation or str(uuid4()),booking['claim'],revision,reason,role=role,**where)

    def leave(self,resource,start,end,*,operation=None,reason='Synthetic leave',**where):
        return self.staff('studio_calendar_close_resource',operation or str(uuid4()),reason,start,end,resource,**where)

    # Arranging saved state.
    def add_provider(self,identifier,*,profile=True,**changes):
        """Another astrologer, bookable as she is: her row, her own account and her calendar (049, 047)."""
        self.document['providers'].append(provider(identifier,names=names(identifier.capitalize()),**changes))
        self.document['services'].append(service(identifier+'-first',identifier))
        self.use(self.document)
        if profile:
            self.fill(identifier,booking_profile())
            self.bookable(identifier)

    def team_copy(self,on):
        """The owner's switch for the team's email copy of her notices (053 E6, D-131)."""
        self.document['messages']['team_copy']=on;self.use(self.document)

    def set_provider(self,identifier,**changes):
        for entry in self.document['providers']:
            if entry['id']==identifier:entry.update(changes)
        self.use(self.document)

    def archive(self,identifier='asha'):
        self.set_provider(identifier,status='archived',shown=False)

    def legacy(self):
        self.document.pop('appointment_changes');self.use(self.document)

    def closure(self,provider,start,end):
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),"
                    "'Synthetic closure',"+literal(start)+','+literal(end)+','+literal(provider)+');')

    # Reading what happened.
    def row(self,booking):
        return self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE id='+literal(booking['booking'])+';')

    def claim(self,booking):
        return self.db.value('SELECT to_jsonb(c) FROM appointment_system.slot_claims c WHERE id='+literal(booking['claim'])+';')

    def revision(self,booking):
        return self.row(booking)['revision']

    def jobs(self,booking):
        return self.db.value('SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role,booking_revision) ORDER BY kind,recipient_role,booking_revision),'
                             "'[]'::jsonb) FROM appointment_system.delivery_jobs WHERE booking_id="+literal(booking['booking'])+';')

    def action(self,booking):
        return self.db.value('SELECT to_jsonb(a) FROM appointment_system.staff_appointment_actions a WHERE booking_id='+literal(booking['booking'])+
                             ' ORDER BY revision DESC LIMIT 1;')

    def timed(self,statement,*,role='abs_company'):
        started=time.monotonic()
        answer=self.db.value(statement,role=role)
        return answer,time.monotonic()-started


class ChangeModeSQL(StaffV3Fixture):
    """D3: format 3 keeps both change modes with v2's meaning."""

    def test_the_mode_reads_version_2_and_3_alike(self):
        def mode(spec):return self.db.scalar('SELECT appointment_system.appointment_change_mode('+literal(spec)+'::jsonb);')
        for version in (2,3):
            self.assertEqual(mode({'version':version,'appointment_changes':'staff_discretion'}),'staff_discretion')
            self.assertEqual(mode({'version':version,'appointment_changes':'legacy_notice'}),'legacy_notice')
            self.assertEqual(mode({'version':version}),'legacy_notice')
        self.assertEqual(mode({'version':1,'appointment_changes':'staff_discretion'}),'legacy_notice')
        self.assertEqual(mode({'version':4,'appointment_changes':'staff_discretion'}),'legacy_notice')

    def test_staff_discretion_answers_staff_decision(self):
        booking=self.confirmed()
        answer=self.detail(booking)
        self.assertEqual((answer['appointment_changes'],answer['policy_guidance']),('staff_discretion','staff_decision'))
        cancelled=self.cancel(booking)
        self.assertEqual((cancelled['code'],cancelled['policy_guidance']),('cancelled','staff_decision'))
        self.assertEqual(self.action(booking)['change_policy_mode'],'staff_discretion')

    def test_without_the_key_the_legacy_notice_and_its_24_and_12_hour_guidance(self):
        # 071 (J4): the rule is the booking's own, so the website is legacy before it is booked.
        self.legacy();booking=self.confirmed()
        answer=self.detail(booking)
        self.assertEqual((answer['appointment_changes'],answer['policy_guidance']),('legacy_notice','full_refund_review'))
        for hours,guidance in ((18,'staff_review'),(6,'late_reschedule_review')):
            with self.subTest(hours=hours):
                self.db.sql("UPDATE appointment_system.bookings SET starts_at=clock_timestamp()+interval '"+str(hours)+" hours',"
                            "ends_at=clock_timestamp()+interval '"+str(hours)+" hours 45 minutes' WHERE id="+literal(booking['booking'])+';')
                self.assertEqual(self.detail(booking)['policy_guidance'],guidance)
        cancelled=self.cancel(booking)
        self.assertEqual((cancelled['code'],cancelled['policy_guidance']),('cancelled','late_reschedule_review'))
        self.assertEqual(self.action(booking)['change_policy_mode'],'legacy_notice')


class DetailsSQL(StaffV3Fixture):
    def test_a_format_3_booking_answers_with_her_name_and_for_whom(self):
        mine=self.confirmed()
        other=self.confirmed(start=self.at('11:00'),booking_for='other',declaration=True)
        for booking,whom in ((mine,'self'),(other,'other')):
            with self.subTest(whom):
                answer=self.detail(booking)
                # 081 (chunk 04 B4, B5; request G-4): the booker's lines and the reminder are detail members (null / false here).
                self.assertEqual(set(answer),DETAIL_KEYS|{'booking_for'}|FORMAT_3_FACTS|{'booker_name','relation','age_years','guardian_agreed','reminder'})
                self.assertEqual((answer['language'],answer['contact']['name'],[person['name'] for person in answer['people']]),
                                 ('hi','Synthetic Visitor',['Synthetic Visitor']))
                self.assertEqual({key:answer[key] for key in ('code','state','name','service','resource_id','resource_name','payment_method',
                                                              'booking_for','can_cancel','can_reschedule','revision','claim_id','reference',
                                                              'did_not_take_place')},
                                 {'code':'ok','state':'confirmed','name':'Synthetic Visitor','service':'पहली सलाह','resource_id':'asha',
                                  'resource_name':'आशा जी','payment_method':'online','booking_for':whom,'can_cancel':True,
                                  'can_reschedule':True,'revision':1,'claim_id':booking['claim'],'reference':booking['draft']['request'],
                                  'did_not_take_place':False})
                self.assertEqual(instant(answer['starts_at']),instant(booking['draft']['payload']['starts_at']))

    def test_an_archived_astrologer_can_be_cancelled_but_not_moved(self):
        booking=self.confirmed();self.archive()
        for mode in ('staff_discretion','legacy_notice'):
            with self.subTest(mode):
                if mode=='legacy_notice':self.legacy()
                answer=self.detail(booking)
                self.assertEqual((answer['code'],answer['can_cancel'],answer['can_reschedule']),('ok',True,False))

    def test_a_hidden_astrologer_and_one_with_her_booking_off_can_be_moved(self):
        booking=self.confirmed()
        for changes in ({'shown':False},{'shown':True,'booking':False},{'status':'draft','shown':False}):
            with self.subTest(changes):
                self.set_provider('asha',**changes)
                answer=self.detail(booking)
                self.assertEqual((answer['can_cancel'],answer['can_reschedule']),(True,True))

    def test_a_missing_astrologer_is_like_an_archived_one(self):
        booking=self.confirmed()
        self.document['providers'][0]['id']='other-asha';self.use(self.document)
        self.assertEqual((self.detail(booking)['can_reschedule'],self.move(booking,'11:00')),(False,{'code':'resource_unavailable'}))


class MoveSQL(StaffV3Fixture):
    def test_a_free_start_in_her_hours_moves_the_booking_its_claim_and_queues_the_jobs(self):
        self.team_copy(True)
        booking=self.confirmed()
        answer=self.move(booking,'11:00')
        # Additive (RD-50, D-2): `old_time_closed`, false when the old time lay in no closure.
        self.assertEqual(set(answer),{'code','revision','starts_at','ends_at','old_time_closed'})
        self.assertEqual((answer['code'],answer['revision'],answer['old_time_closed']),('rescheduled',2,False))
        start=instant(self.at('11:00'))
        self.assertEqual((instant(answer['starts_at']),instant(answer['ends_at'])),(start,start+timedelta(minutes=45)))
        row=self.row(booking);claim=self.claim(booking)
        self.assertEqual((instant(row['starts_at']),row['revision'],row['booking_for'],row['resource_id']),(start,2,'self','asha'))
        # The base document keeps no buffer before and ten minutes after.
        self.assertEqual((instant(claim['starts_at']),instant(claim['ends_at']),claim['released_at']),(start,start+timedelta(minutes=55),None))
        action=self.action(booking)
        self.assertEqual((action['action'],action['change_policy_mode'],action['policy_guidance'],action['change_policy_version']),
                         ('reschedule','staff_discretion','staff_decision',self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')))
        # As on v2: the sheets, the meeting moved, and the notice, here routed to her (facts_version 2).
        self.assertEqual(self.jobs(booking),[['booking_ack','agency',2],['booking_ack','resource',2],['booking_calendar','calendar',2],
                                             ['booking_cancelled','calendar',1],['sheet_booking','agency_sheet',2],['sheet_booking','client_sheet',2]])

    def test_outside_her_hours_past_the_horizon_or_with_no_hours_there_is_no_time(self):
        booking=self.confirmed()
        self.assertEqual(self.move(booking,'13:00'),{'code':'time_unavailable'})
        # A window of 21 days is today and the next 20 (session 3.1, C11; resource_schedule_starts, 043).
        self.assertEqual(self.move(booking,'10:00',day=self.local_day(21)),{'code':'time_unavailable'})
        self.assertEqual(self.move(booking,'10:00',day=self.local_day(20))['code'],'rescheduled')
        self.fill('asha',booking_profile()|{'hours':[]})
        self.assertEqual(self.move(booking,'11:00',revision=2),{'code':'time_unavailable'})
        self.assertEqual(self.revision(booking),2)

    def test_her_own_closure_blocks_and_another_astrologers_booking_does_not(self):
        self.add_provider('bina')
        theirs=self.confirmed(start=self.at('11:00'),service_id='bina-first',promise=self.promise('bina','bina-first'))
        self.assertEqual(self.row(theirs)['resource_id'],'bina')
        booking=self.confirmed()
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        # Her claim is now 11:00-11:55 (ten minutes after); her own closure at 10:30 blocks a move there.
        self.closure('asha',self.at('10:30'),self.at('10:45'))
        self.assertEqual(self.move(booking,'10:30',revision=2),{'code':'time_already_reserved'})
        self.assertEqual(self.revision(booking),2)

    def test_an_archived_astrologer_cannot_be_moved_in_either_mode(self):
        booking=self.confirmed();self.archive()
        self.assertEqual(self.move(booking,'11:00'),{'code':'resource_unavailable'})
        self.legacy()
        self.assertEqual(self.move(booking,'11:00'),{'code':'resource_unavailable'})
        self.assertEqual((self.revision(booking),self.action(booking)),(1,None))

    def test_a_hidden_astrologer_and_one_with_her_booking_off_are_still_moved(self):
        booking=self.confirmed()
        self.set_provider('asha',shown=False)
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        self.set_provider('asha',shown=True,booking=False)
        self.assertEqual(self.move(booking,'11:15',revision=2)['code'],'rescheduled')
        self.legacy()
        self.assertEqual(self.move(booking,'10:30',revision=3)['code'],'rescheduled')

    def test_a_stale_revision_a_replay_and_a_changed_replay(self):
        booking=self.confirmed();operation=str(uuid4())
        first=self.move(booking,'11:00',operation=operation)
        self.assertEqual(first['code'],'rescheduled')
        self.assertEqual(self.move(booking,'11:00',operation=operation),first)
        self.assertEqual(self.move(booking,'11:30',operation=operation),{'code':'request_conflict'})
        self.assertEqual(self.move(booking,'11:30'),{'code':'revision_changed'})
        # A replay answers what was saved, even after she is archived.
        self.archive()
        self.assertEqual(self.move(booking,'11:00',operation=operation),first)


class CancelSQL(StaffV3Fixture):
    def test_a_cancel_releases_the_slot_and_records_the_mode(self):
        booking=self.confirmed();operation=str(uuid4())
        answer=self.cancel(booking,operation=operation)
        # Additive (RD-50, D-5): `did_not_take_place`, false for the master's cancel before the start.
        self.assertEqual(answer,{'code':'cancelled','revision':2,'policy_guidance':'staff_decision','did_not_take_place':False})
        self.assertEqual((self.row(booking)['state'],self.claim(booking)['released_at'] is not None),('cancelled',True))
        action=self.action(booking)
        self.assertEqual((action['action'],action['change_policy_mode'],action['before_state']['state'],action['after_state']['state']),
                         ('cancel','staff_discretion','confirmed','cancelled'))
        self.assertEqual(self.cancel(booking,operation=operation),answer)
        self.assertEqual(self.cancel(booking,operation=operation,reason='Another synthetic reason'),{'code':'request_conflict'})
        self.assertEqual(self.cancel(booking,revision=2),{'code':'appointment_unavailable'})
        # The freed time can be booked again.
        self.assertEqual(self.reserve(self.draft())['code'],'reserved')

    def test_an_archived_astrologers_booking_can_be_cancelled(self):
        booking=self.confirmed();self.archive()
        self.assertEqual(self.cancel(booking)['code'],'cancelled')
        self.assertEqual(self.row(booking)['state'],'cancelled')


class MessagesSQL(StaffV3Fixture):
    """Her messages (038:831-855): a format 3 snapshot has facts_version 2, so the studio's notice goes to
    her role, never to the client role, with an agency copy only while the owner's `team_copy` is on (053 E6,
    D-131). Delivery needs her address (P4)."""

    def test_a_move_and_a_cancel_queue_her_copy_and_the_agency_copy_and_no_client_one(self):
        self.team_copy(True)
        booking=self.confirmed()
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        self.assertEqual(self.cancel(booking,revision=2)['code'],'cancelled')
        notices=[job for job in self.jobs(booking) if job[0] in ('booking_ack','booking_cancelled') and job[1]!='calendar']
        self.assertEqual(notices,[['booking_ack','agency',2],['booking_ack','resource',2],['booking_cancelled','agency',3],['booking_cancelled','resource',3]])
        self.assertNotIn('client',[job[1] for job in self.jobs(booking)])

    def test_with_the_team_copy_off_only_her_notice_is_queued(self):
        booking=self.confirmed()
        self.assertEqual(self.move(booking,'11:00')['code'],'rescheduled')
        self.assertEqual(self.cancel(booking,revision=2)['code'],'cancelled')
        notices=[job for job in self.jobs(booking) if job[0] in ('booking_ack','booking_cancelled') and job[1]!='calendar']
        self.assertEqual(notices,[['booking_ack','resource',2],['booking_cancelled','resource',3]])

    def test_a_visitor_with_an_email_is_told_too(self):
        self.team_copy(True)
        booking=self.confirmed(email='visitor@example.test')
        self.assertEqual(self.cancel(booking)['code'],'cancelled')
        roles=[job[1] for job in self.jobs(booking) if job[0]=='booking_cancelled' and job[2]==2]
        self.assertEqual(roles,['agency','customer','resource'])


class ListSQL(StaffV3Fixture):
    def test_bookings_and_closures_name_their_astrologer_even_once_she_is_archived(self):
        self.add_provider('bina')
        booking=self.confirmed()
        self.closure('bina',self.at('11:00'),self.at('11:30'))
        self.archive('asha')
        answer=self.staff('studio_calendar_list',str(self.day),None)
        self.assertEqual((answer['code'],answer['timezone'],answer['next_cursor']),('ok','Asia/Kolkata',None))
        items=sorted(answer['items'],key=lambda item:item['kind'])
        # Changed behaviour (RD-49, RD-50; 063 plug_calendar_item): no closure `reason` for anyone; each item carries
        # `did_not_take_place` and its closure's id and whole range. 081 (chunk 04 B2, B4, B6, C2; request G-4): the booker's name,
        # the age, the payment route and the closure's public part join both items.
        self.assertEqual([set(item) for item in items],[{'id','kind','starts_at','ends_at','name','service','state','did_not_take_place',
                                                         'closure_id','closure_starts_at','closure_ends_at','resource_id','resource_name',
                                                         'booker_name','age_years','payment_method','closure_public'}]*2)
        appointment,closure=items
        self.assertEqual({key:appointment[key] for key in ('id','kind','name','service','state','resource_id','resource_name','did_not_take_place',
                                                           'closure_id','closure_starts_at','closure_ends_at')},
                         {'id':booking['claim'],'kind':'appointment','name':'Synthetic Visitor','service':'पहली सलाह','state':'confirmed',
                          'resource_id':'asha','resource_name':'आशा जी','did_not_take_place':False,'closure_id':None,
                          'closure_starts_at':None,'closure_ends_at':None})
        self.assertEqual({key:closure[key] for key in ('kind','name','service','state','resource_id','resource_name','did_not_take_place',
                                                       'closure_id')},
                         {'kind':'closure','name':None,'service':None,'state':None,'resource_id':'bina','resource_name':'Bina जी',
                          'did_not_take_place':None,'closure_id':None})
        # A closure with no closure action (arranged directly here) is its own whole range.
        self.assertEqual((instant(closure['closure_starts_at']),instant(closure['closure_ends_at'])),
                         (instant(self.at('11:00')),instant(self.at('11:30'))))

    def test_a_closure_follows_the_documents_first_language(self):
        self.closure('asha',self.at('11:00'),self.at('11:30'))
        self.document['languages']=['en','hi'];self.use(self.document)
        items=self.staff('studio_calendar_list',str(self.day),None)['items']
        self.assertEqual([item['resource_name'] for item in items],['Asha ji'])


class CloseTimeSQL(StaffV3Fixture):
    def test_the_plain_close_is_gone_since_073(self):
        # Chunk 03 (073, plan section 8; changed behaviour): the plain close refused every format 3 call
        # (`upgrade_required`) and no login reached it since 064; it served version 1 only and is dropped. Calling it
        # finds nothing, as the database owner too, and nothing is closed.
        start,end=self.at('10:00'),self.at('11:00')
        result=self.db.sql(self.statement('studio_calendar_close',str(uuid4()),'Synthetic closure',start,end),role='postgres',check=False)
        self.assertNotEqual(result.returncode,0);self.assertIn('does not exist',result.stderr)
        result=self.db.sql('SELECT appointment_system.close_calendar(gen_random_uuid(),'+literal('client:synthetic')+
                           ",'Synthetic closure',"+literal(start)+','+literal(end)+');',check=False)
        self.assertNotEqual(result.returncode,0);self.assertIn('does not exist',result.stderr)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE booking_id IS NULL;'),'0')


class LeaveSQL(StaffV3Fixture):
    """D6: time is closed per astrologer; '*' is everyone not archived, a draft included."""

    def setUp(self):
        super().setUp()
        self.add_provider('bina',status='draft',shown=False)
        self.add_provider('chitra',status='archived',shown=False)

    def claims(self,answer):
        return self.db.value('SELECT jsonb_agg(resource_id ORDER BY resource_id) FROM appointment_system.slot_claims WHERE id::text IN (SELECT jsonb_array_elements_text('+
                             literal(answer['claim_ids'])+'::jsonb));')

    def test_one_astrologer_and_everyone_who_is_not_archived(self):
        one=self.leave('asha',self.at('10:00'),self.at('11:00'))
        self.assertEqual((one['code'],one['active'],len(one['claim_ids'])),('closed',True,1))
        self.assertEqual(self.claims(one),['asha'])
        everyone=self.leave('*',self.at('10:00',self.local_day(3)),self.at('11:00',self.local_day(3)))
        self.assertEqual((everyone['code'],len(everyone['claim_ids'])),('closed',2))
        self.assertEqual(self.claims(everyone),['asha','bina'])
        self.assertEqual(self.leave('bina',self.at('10:00'),self.at('11:00'))['code'],'closed')

    def test_an_archived_or_unknown_astrologer_is_refused(self):
        for resource in ('chitra','nobody','default'):
            with self.subTest(resource):
                self.assertEqual(self.leave(resource,self.at('10:00'),self.at('11:00')),{'code':'invalid_resource'})
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE booking_id IS NULL;'),'0')

    def test_a_leave_over_her_booking_closes_the_free_time_keeps_the_booking_and_names_it(self):
        # Changed behaviour (RD-50, D-1; was: her booking refused her leave and everyone's with time_already_reserved).
        booking=self.confirmed();row=self.row(booking);held=self.claim(booking)
        booked=[{'booking_id':booking['booking'],'claim_id':booking['claim'],'reference':booking['draft']['request'],'provider_id':'asha',
                 'starts_at':row['starts_at'],'ends_at':row['ends_at'],'name':'Synthetic Visitor','mobile':row['phone'],'state':'confirmed'}]
        start,end=self.at('10:00'),self.at('11:00')
        # Hers: only the free part after her claim (10:00-10:55, ten minutes after) closes, and her booking is named.
        mine=self.leave('asha',start,end)
        self.assertEqual((mine['code'],mine['active'],self.claims(mine),mine['booked']),('closed',True,['asha'],booked))
        # Everyone's: her time is already booked or closed, so only Bina's whole hour closes; her booking is named again.
        everyone=self.leave('*',start,end)
        self.assertEqual((everyone['code'],everyone['active'],self.claims(everyone),everyone['booked']),('closed',True,['bina'],booked))
        # Bina's own leave: her hour is already closed (no refusal, nothing more closed) and names nobody.
        self.assertEqual(self.leave('bina',start,end),{'code':'closed','active':True,'booked':[],'claim_ids':[]})
        # The booking stays exactly as booked.
        self.assertEqual((self.row(booking),self.claim(booking)),(row,held))

    def test_a_replay_answers_existing_and_a_closure_can_be_reopened(self):
        operation=str(uuid4());start,end=self.at('10:00'),self.at('11:00')
        first=self.leave('*',start,end,operation=operation)
        self.assertEqual(first['code'],'closed')
        replay=self.leave('*',start,end,operation=operation)
        # Additive (RD-50, D-1): the replay recomputes `booked` (nobody is booked here).
        self.assertEqual(replay,{'code':'existing','claim_ids':first['claim_ids'],'active':True,'booked':[]})
        self.assertEqual(self.leave('asha',start,end,operation=operation),{'code':'request_conflict'})
        # Changed behaviour (RD-50, D-3): a claim reopens the whole closure for its own provider only, so everyone's
        # closure stays active until each provider it covers is reopened.
        self.assertEqual(len(first['claim_ids']),2)
        reopened=self.staff('studio_calendar_reopen',str(uuid4()),first['claim_ids'][0],'Synthetic reopening')
        self.assertEqual(reopened['code'],'reopened')
        self.assertEqual(self.leave('*',start,end,operation=operation)['active'],True)
        reopened=self.staff('studio_calendar_reopen',str(uuid4()),first['claim_ids'][1],'Synthetic reopening')
        self.assertEqual(reopened['code'],'reopened')
        self.assertEqual(self.leave('*',start,end,operation=operation)['active'],False)

    def test_a_replay_after_she_is_archived_answers_what_was_saved(self):
        # Review R-1: the answer to a saved leave may be lost; the studio retries after the owner archives her.
        operation=str(uuid4());start,end=self.at('10:00'),self.at('11:00')
        first=self.leave('asha',start,end,operation=operation)
        self.assertEqual((first['code'],self.claims(first)),('closed',['asha']))
        self.archive('asha')
        self.assertEqual(self.leave('asha',start,end,operation=operation),
                         {'code':'existing','claim_ids':first['claim_ids'],'active':True,'booked':[]})
        self.assertEqual(self.leave('chitra',start,end,operation=operation),{'code':'request_conflict'})
        # A new leave for her is refused, and nothing more is closed.
        self.assertEqual(self.leave('asha',self.at('11:00'),self.at('12:00')),{'code':'invalid_resource'})
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE booking_id IS NULL;'),'1')


class TimeContextSQL(StaffV3Fixture):
    def test_the_time_context_is_gone_since_073(self):
        # Chunk 02's security review L2 (068): site.state gives the time zone and today, so nothing calls
        # studio_time_context and no login reached it. Chunk 03 (073, plan section 8; changed behaviour): its version
        # 1/2 arms were all it had left, so it is dropped; the company login's call finds nothing.
        result=self.db.sql(self.statement('studio_time_context'),role='abs_company',check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('does not exist',result.stderr)
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.studio_time_context(text,text,text)') IS NULL;"),'t')

    def test_resolve_time_answers_on_format_3(self):
        # Ruling P-R1 (068, changed behaviour): no action resolves a local time any more (the room converts times with
        # the time zone site.state gives), so the company login no longer reaches studio_resolve_time.
        result=self.db.sql(self.statement('studio_resolve_time','2026-11-03T16:30','Asia/Kolkata'),role='abs_company',
                           check=False)
        self.assertNotEqual(result.returncode,0)
        # Ruling B4-R: 068 drops it (no action and no function body calls it).
        self.assertIn('function appointment_system.studio_resolve_time',result.stderr)
        self.assertIn('does not exist',result.stderr)

    def test_the_owners_support_area_answers_on_format_3(self):
        booking=self.confirmed()
        support={'role':'abs_company','session':self.token,'origin':self.support}
        # Chunk 02's security review L2: the time context is no longer reached (test_no_login_reaches_the_time_context_since_068).
        detail=self.staff('studio_appointment_detail',booking['claim'],**support)
        self.assertEqual((detail['code'],detail['booking_for'],detail['can_reschedule']),('ok','self',True))
        self.assertEqual(self.move(booking,'11:00',role='abs_company',session=self.token,origin=self.support)['code'],'rescheduled')
        self.assertEqual(self.cancel(booking,revision=2,role='abs_company',session=self.token,origin=self.support)['code'],'cancelled')


class PolicySQL(StaffV3Fixture):
    """D8: /api/booking-policy on format 3 answers six keys and never the document."""

    def policy(self):
        return self.db.value('SELECT appointment_system.public_policy();',role=WEB)

    def test_the_format_3_answer_has_exactly_its_six_keys_and_no_hook(self):
        answer=self.policy()
        self.assertEqual(set(answer),POLICY_KEYS)
        self.assertEqual((answer['settings_version'],answer['schedule_browsing_open']),(3,True))
        self.assertEqual((answer['required_contacts'],answer['booking_verification']),(['phone'],{'email':False,'sms':False}))
        self.assertEqual(answer['booking_verification_policy_hash'],
                         self.db.scalar('SELECT appointment_system.verification_policy(appointment_system.current_business());'))
        # W-R1: `read` is the public read (public by design, spec S13); the rest never carries the document, and the
        # document's private members stay out of the read too.
        text=json.dumps({key:value for key,value in answer.items() if key!='read'},ensure_ascii=False)
        for hook in HOOKS+('आशा','providers','services','offers','site','policy"'):self.assertNotIn(hook,text)
        body=self.db.value('SELECT appointment_system.public_read_document();')
        # Ruling T-R (chunk 03, 069; build map 7.1): the read without `site_catalogue` and `reviews`, with the whole read's
        # revision.
        self.assertEqual(answer['read'],{key:value for key,value in body.items() if key not in ('site_catalogue','reviews')}|
                         {'revision':self.db.scalar('SELECT appointment_system.settings_digest('+literal(body)+'::jsonb);')})
        for private in ('self_service','email_budget','hours_and_leave'):self.assertNotIn(private,json.dumps(answer['read'],ensure_ascii=False))

    def test_the_two_keys_and_the_hash_follow_the_saved_document(self):
        before=self.policy()['booking_verification_policy_hash']
        self.document|={'booking_verification':{'email':True,'sms':False},'required_contacts':['email','phone']};self.use(self.document)
        answer=self.policy()
        self.assertEqual((answer['required_contacts'],answer['booking_verification']),(['email','phone'],{'email':True,'sms':False}))
        self.assertNotEqual(answer['booking_verification_policy_hash'],before)
        self.assertEqual(answer['booking_verification_policy_hash'],self.db.scalar('SELECT appointment_system.verification_policy('+
                         literal({'booking_verification':{'email':True,'sms':False},'required_contacts':['email','phone']})+'::jsonb);'))
        self.addCleanup(self.db.sql,'UPDATE appointment_system.intake_settings SET schedule_browsing_open=true;')
        self.db.sql('UPDATE appointment_system.intake_settings SET schedule_browsing_open=false;')
        self.assertIs(self.policy()['schedule_browsing_open'],False)

    def test_the_big_switch_off_refuses_it_as_before(self):
        self.addCleanup(self.db.sql,'UPDATE appointment_system.control_product_state SET enabled=true;')
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        self.refused('P0444','booking disabled','SELECT appointment_system.public_policy();',role=WEB)

    def test_the_document_entry_is_gone_since_073(self):
        # Chunk 03 (073, plan section 8; changed behaviour): the version 1/2 entry (it refused format 3) is dropped.
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.entry_public_policy()') IS NULL;"),'t')

    def test_v1_and_v2_are_refused_since_073(self):
        # Chunk 03 (072, plan J11; changed behaviour): a version 1 or 2 document's whole document is no longer answered
        # (only a 1.x database between the move's steps 5 and 6 holds one, with booking off); with booking on, the
        # policy gives the format 3 entry's own refusal. The old answer is listed in `E/removed-tests.md`.
        for label,document in (('v2',resource_business()),('v1',None)):
            with self.subTest(label):
                if document is None:self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
                else:self.use(document,rows=False)
                self.refused('P0422',UNSUPPORTED,'SELECT appointment_system.public_policy();',role=WEB)


class RemovalsSQL(StaffV3Fixture):
    def test_the_scheduling_snapshot_and_the_format_3_refusal_are_gone(self):
        for signature in ('api_scheduling_snapshot(timestamptz,timestamptz)','entry_api_scheduling_snapshot(timestamptz,timestamptz)','refuse_format_3()'):
            with self.subTest(signature):
                self.assertEqual(self.db.scalar('SELECT to_regprocedure('+literal('appointment_system.'+signature)+') IS NULL;'),'t')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND prosrc ~ 'refuse_format_3\\(\\)';"),'0')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND prosrc ~ 'scheduling_snapshot';"),'0')
        # The email-code enquiry entries keep their own refusal (041; course interests are part B).
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.refuse_format_3_enquiry()') IS NOT NULL;"),'t')
        result=self.db.sql("SELECT appointment_system.api_scheduling_snapshot(clock_timestamp(),clock_timestamp());",role=WEB,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('does not exist',result.stderr)


class GrantsSQL(StaffV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for role,purpose in (('abs_worker','worker'),('abs_backup','backup'),('abs_maintenance','maintenance'),('abs_journal','journal')):
            cls.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')

    def privilege(self,role,signature):
        return self.db.scalar('SELECT has_function_privilege('+literal(role)+','+literal('appointment_system.'+signature)+",'EXECUTE');")

    def test_the_narrow_policy_entry_runs_for_nobody(self):
        for role in ROLES:self.assertEqual(self.privilege(role,'entry_public_policy_v3()'),'f',role)
        self.refused('42501','permission denied for function entry_public_policy_v3','SELECT appointment_system.entry_public_policy_v3();',role=WEB)

    def test_the_remade_entries_keep_their_grants(self):
        # Since 064 (its section 5, the logins' reach): the studio's staff login reaches none of them, the company login
        # every one the plug calls, and nobody the plain close.
        # 071 (build map 14 item 10): asked_by, the optional eighth argument.
        # Chunk 03 (073, plan section 8): the plain close, the time context and entry_public_policy are dropped
        # (DROPPED_073; `test_sql_v12_retired` proves no login reaches anything in their place).
        signatures={'studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text)':('abs_company',),
                    'studio_appointment_detail(text,text,text,uuid)':('abs_company',),
                    'studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamptz)':('abs_company',),
                    'studio_calendar_list(text,text,text,date,uuid)':('abs_company',),
                    # 081 (chunk 04 B6; request G-3/G-4): the close gains its ninth argument, the public part.
                    'studio_calendar_close_resource(text,text,text,uuid,text,timestamptz,timestamptz,text,jsonb)':('abs_company',),
                    'public_policy()':('appointment_system_web',)}
        inner=('appointment_change_mode(jsonb)','entry_studio_appointment_detail(text,text,text,uuid)',
               'entry_studio_appointment_reschedule(text,text,text,uuid,uuid,integer,text,timestamptz)',
               'entry_studio_calendar_list(text,text,text,date,uuid)','locked_settings_version()')
        for signature,allowed in signatures.items():
            for role in ROLES:
                with self.subTest(signature=signature,role=role):
                    self.assertEqual(self.privilege(role,signature),'t' if role in allowed else 'f')
        for signature in inner:
            for role in ROLES:
                with self.subTest(signature=signature,role=role):self.assertEqual(self.privilege(role,signature),'f')

    def test_every_function_of_this_change_is_closed_to_public_and_definers_pin_their_lookup(self):
        lines=SOURCE.read_text().splitlines()
        created=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE FUNCTION')})
        replaced=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE OR REPLACE FUNCTION')})
        self.assertEqual(created,['entry_public_policy_v3'])
        self.assertEqual(replaced,['appointment_change_mode','close_calendar','entry_studio_appointment_detail','entry_studio_appointment_reschedule',
                                   'entry_studio_calendar_close','entry_studio_calendar_list','public_policy','studio_appointment_cancel',
                                   'studio_appointment_detail','studio_appointment_reschedule','studio_calendar_close','studio_calendar_close_resource',
                                   'studio_calendar_list','studio_time_context'])
        # Chunk 03 (073, plan section 8): 044's four plain-close and time-context functions are dropped; the rest stay.
        self.assertEqual(sorted(DROPPED_073&set(created+replaced)),['close_calendar','entry_studio_calendar_close','studio_calendar_close',
                                                                    'studio_time_context'])
        kept=[name for name in created+replaced if name not in DROPPED_073]
        listed='('+','.join(literal(name) for name in kept)+')'
        where="FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                                        "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+" AND a.grantee=0;"),'0')
        self.assertEqual(self.db.value('SELECT jsonb_agg(p.proname ORDER BY p.proname) '+where+' AND NOT p.prosecdef;'),['appointment_change_mode'])
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+" AND p.prosecdef AND NOT 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(coalesce(p.proconfig,'{}'));"),'0')
        self.assertEqual(self.db.value('SELECT jsonb_agg(jsonb_build_array(p.provolatile,p.proconfig)) '+where+" AND p.proname='appointment_change_mode';"),
                         [['i',['search_path=pg_catalog']]])
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+" AND p.proname<>'appointment_change_mode' AND p.provolatile<>'v';"),'0')
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+" AND pg_get_userbyid(p.proowner)<>'appointment_system_owner';"),'0')
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+';'),str(len(kept)))
        self.assertNotIn('TO PUBLIC',SOURCE.read_text().upper())
        self.assertFalse([line for line in lines if line.upper().startswith(('GRANT','ALTER DEFAULT'))])


class LockOrderSQL(StaffV3Fixture):
    def source(self,name):
        return self.db.scalar("SELECT prosrc FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname="+literal(name)+';')

    def test_each_wrapper_takes_the_maintenance_barrier_before_its_caller_check_then_the_settings_locks(self):
        for name in STAFF_WRAPPERS+('public_policy',):
            with self.subTest(name):
                body=self.source(name)
                barrier=body.find('pg_advisory_xact_lock_shared(83124,5)');caller=body.find('require_registered_caller(')
                settings=body.find('locked_settings_version()')
                self.assertTrue(0<=barrier<caller<settings,(barrier,caller,settings))
                self.assertNotIn('83124,4',body[:settings])

    def test_her_row_is_held_after_the_context_and_before_the_capacity_window(self):
        body=self.source('entry_studio_appointment_reschedule')
        order=[body.find(marker) for marker in ('FROM appointment_system.intake_settings','FROM appointment_system.checkout_contexts WHERE id=context FOR UPDATE',
                                               'FROM appointment_system.provider_profiles WHERE provider_id=provider FOR SHARE','lock_capacity_window(',
                                               'FROM appointment_system.bookings WHERE id=booking FOR UPDATE','resource_schedule_starts(')]
        self.assertTrue(all(position>=0 for position in order),order)
        self.assertEqual(order,sorted(order))

    def test_a_staff_call_waits_for_maintenance_and_then_answers(self):
        booking=self.confirmed()
        self.held('SELECT pg_advisory_xact_lock(83124,5);',role='postgres')
        answer,waited=self.timed(self.move_statement(booking,'11:00'))
        self.assertGreater(waited,1)
        self.assertEqual(answer['code'],'rescheduled')
        self.held('SELECT pg_advisory_xact_lock(83124,5);',role='postgres')
        # Chunk 02's security review L2: the read is the booking's own detail (the time context left the logins).
        answer,waited=self.timed(self.statement('studio_appointment_detail',booking['claim']))
        self.assertGreater(waited,1)
        self.assertEqual(answer['code'],'ok')
