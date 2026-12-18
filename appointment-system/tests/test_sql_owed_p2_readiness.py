"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §B, §L S1, §M): her readiness for a Google Meet, all invented.

Chunk 03's ledger rows P2 B1-B7, L S1.2-S1.6 and M1 (`E/ledger.md`), written against the running definitions:
`meeting_ready` and `public_read_provider_ready` (065), `public_read_provider` (065), `finish_resource_consent`,
`finish_google_resource_refresh` and `mark_expired_calendar_connections` (065), the maintenance wrapper
`cleanup_temporary_records` (047) and the due view `recovery_due_work` (065). Her calendar grant is arranged directly
(`SettingsV3Fixture.calendar`) unless a test is about the consent itself, which then runs the owner's real routes.
"""
import json
import subprocess
from pathlib import Path
import time
from uuid import uuid4
from appointment_system.google_oauth import RESOURCE_SCOPES
from appointment_system.recovery_contract import operation
from tools.checks.sql_target import literal
from .settings_v3_cases import IN_PERSON,provider,service
from .sql_public_read import SIGNAL,PublicReadFixture
from .sql_settings_v3 import GOOGLE_CLIENT,LOCAL_STARTS,WEB,BookingV3Fixture,booking_profile
from .sql_store import IsolatedStore
from .test_sql_meet_v3 import CLIENT,NOTIFY,MeetV3Fixture

RELEASE='a'*64
# Every code a refresh may end with (finish_google_resource_refresh, 065). Each but the passing failure closes her.
NOT_READY=('google_reconnect_required','google_account_mismatch','google_permissions_mismatch','google_token_invalid',
           'google_saved_grant_invalid')
# The codes a refresh can be claimed under (a grant marked google_reconnect_required is never claimed again).
RETRIED=('google_account_mismatch','google_permissions_mismatch','google_token_invalid','google_saved_grant_invalid')
SCOPES=sorted(RESOURCE_SCOPES['calendar'])
TALK={'rule':'talk','hours':None}


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


class GrantFixture(PublicReadFixture):
    """The read's login, her account and her calendar (PublicReadFixture), a worker login and helpers for her grant."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.db.scalar('SELECT appointment_system.configure_worker_release('+literal(RELEASE)+');')
        self.worker=IsolatedStore(self.db,'abs_worker')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def grant(self,resource='calendar_asha'):
        return self.db.scalar('SELECT grant_id::text FROM appointment_system.google_resources WHERE resource='+literal(resource)+';') or None

    def grant_row(self,resource='calendar_asha'):
        return self.db.value('SELECT to_jsonb(g) FROM appointment_system.google_resources r JOIN appointment_system.google_resource_grants g '
                             'ON g.id=r.grant_id WHERE r.resource='+literal(resource)+';')

    def set_grant(self,assignments,resource='calendar_asha'):
        """Arranges her current grant directly, as only the schema owner could."""
        self.db.sql('UPDATE appointment_system.google_resource_grants SET '+assignments+' WHERE id=(SELECT grant_id FROM '
                    'appointment_system.google_resources WHERE resource='+literal(resource)+');')

    def sheet(self):
        """The practice's own Sheet with a current grant (a resource that never belongs to a provider)."""
        grant=str(uuid4())
        self.db.sql("DELETE FROM appointment_system.google_resources WHERE resource='client_sheet';"
                    'INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,'
                    "encrypted_grant,grant_format) VALUES("+literal(grant)+",'client','practice@example.test','synthetic-practice',"+
                    literal(GOOGLE_CLIENT)+",ARRAY['client_sheet'],"+literal(sorted(RESOURCE_SCOPES['client_sheet']))+'::jsonb,'+
                    literal('synthetic-encrypted'*20)+",'v2');"
                    "INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,grant_id) VALUES("
                    "'client_sheet','practice@example.test',"+literal(GOOGLE_CLIENT)+',ARRAY['+literal(GOOGLE_CLIENT)+'],'+literal(grant)+');')
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.google_resources WHERE resource='client_sheet';"
                        'DELETE FROM appointment_system.google_resource_grants WHERE id='+literal(grant)+';')
        return grant

    def claim(self,resource='calendar_asha'):
        saved=self.worker.claim_google_resource_refresh(resource)
        self.assertIsInstance(saved,dict);self.assertIn('lease',saved,saved)
        return saved

    def finish_statement(self,saved,*,error=None,expires="clock_timestamp()+interval '1 hour'"):
        """The worker's finish of a claimed refresh: an error, or a new encrypted grant valid until `expires`."""
        values=[literal(saved['resource']),literal(saved['grant_id']),str(saved['revision']),str(saved['resource_revision']),
                literal(saved['lease'])]
        if error is None:values+=[literal('synthetic-refreshed'*10),expires,literal(sorted(saved['scopes']))+'::jsonb','NULL']
        else:values+=['NULL','NULL','NULL',literal(error)]
        return 'SELECT appointment_system.finish_google_resource_refresh('+','.join(values)+');'

    def booking_of(self,identifier='asha'):
        return self.provider(identifier)['booking']

    def closed(self,identifier='asha'):
        """The read says she cannot be booked: no route, the talk rule, no promise on any service; checkout agrees."""
        item=self.provider(identifier)
        self.assertIs(item['booking'],False)
        self.assertEqual((item['payment'],item['direct_note'],item['cancellation']),(None,None,TALK))
        self.assertTrue(item['services'])
        self.assertEqual({entry['promise'] for entry in item['services']},{None})
        self.assertIsNone(self.db.value('SELECT appointment_system.booking_promise('+literal(identifier)+','+literal(identifier+'-first')+');'))

    def opened(self,identifier='asha'):
        item=self.provider(identifier)
        self.assertIs(item['booking'],True)
        self.assertEqual(item['payment'],'online')
        self.assertTrue(all(entry['promise'] for entry in item['services']))


class ReadinessReadSQL(GrantFixture):
    """B1: her `booking` in the read follows her calendar grant, state by state."""

    def test_she_is_closed_without_a_current_grant_in_every_state(self):
        cases={'no resource row':"DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';",
               'a row with no grant':"UPDATE appointment_system.google_resources SET grant_id=NULL WHERE resource='calendar_asha';",
               'a revoked grant':None}
        cases.update({code:None for code in NOT_READY})
        for label,statement in cases.items():
            with self.subTest(state=label):
                self.calendar('asha');self.opened()
                if statement is not None:self.db.sql(statement)
                elif label=='a revoked grant':self.set_grant('revoked_at=clock_timestamp()')
                else:self.set_grant('last_error_code='+literal(label))
                self.closed()

    def test_she_is_open_with_a_current_grant_and_after_only_a_passing_failure(self):
        self.calendar('asha');self.opened()
        self.set_grant("last_error_code='google_request_failed'")
        self.opened()
        # An expired grant not yet marked by the maintenance turn still reads current (the marking closes it, B5).
        self.set_grant("grant_expires_at=clock_timestamp()-interval '1 second'")
        self.opened()

    def test_a_meeting_that_is_not_google_meet_needs_no_calendar(self):
        self.forget_meet_calendars()
        self.closed()
        for change in ({'meeting':'internal'},{'meeting':'in_person','location':IN_PERSON}):
            with self.subTest(meeting=change['meeting']):
                self.use(self.document|change,rows=False)
                self.opened()
                self.assertIsNotNone(self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');"))

    def test_another_astrologer_is_judged_on_her_own_grant_alone(self):
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile());self.bookable('bina')
        self.opened('asha');self.opened('bina')
        self.set_grant("last_error_code='google_token_invalid'",'calendar_bina')
        self.opened('asha');self.closed('bina')
        self.set_grant('revoked_at=clock_timestamp()','calendar_asha')
        self.closed('asha');self.closed('bina')


class ReadinessLeaveOutSQL(GrantFixture):
    """B2: nothing of her grant, her readiness or her account ever appears in the read, whatever its state."""

    def test_no_grant_account_or_readiness_detail_in_any_state(self):
        for state in (None,'google_request_failed')+NOT_READY:
            with self.subTest(state=state):
                self.calendar('asha')
                if state is not None:self.set_grant('last_error_code='+literal(state))
                row=self.grant_row();text=self.text()
                for mark in (row['id'],row['subject'],row['client_id'],row['owner_email'],row['owner_role'],'calendar_asha',
                             'meeting_ready','grant','reconnect','google_request','google_account','google_permissions','google_token','google_saved','SyntheticMerchant','credential','merchant','fixture',
                             'problem','synthetic-encrypted'):
                    self.assertNotIn(mark,text)


class ReadinessBookingSQL(BookingV3Fixture):
    """B3: while she is not ready her free times and her checkout answer service_unavailable; another stays bookable."""

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile());self.bookable('bina')
        self.ready_accounts=self.ready()

    def not_ready(self,code):
        self.db.sql('UPDATE appointment_system.google_resource_grants SET last_error_code='+literal(code)+
                    " WHERE id=(SELECT grant_id FROM appointment_system.google_resources WHERE resource='calendar_asha');")

    def test_free_times_and_checkout_refuse_her_and_keep_another(self):
        for code in NOT_READY:
            with self.subTest(code=code):
                self.calendar('asha')
                self.assertEqual(self.local_starts(self.available()),LOCAL_STARTS)
                # The page drew her times while she was ready, then her calendar stopped.
                draft=self.draft(start=self.at('10:00'))
                self.not_ready(code)
                self.assertEqual(self.available(),{'code':'service_unavailable'})
                self.refused_booking(draft,'service_unavailable')
                self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE resource_id=\'asha\';'),'0')
                self.assertEqual(self.local_starts(self.available('bina-first')),LOCAL_STARTS)
        other=self.draft(start=self.at('10:30'),service_id='bina-first',promise=self.promise('bina','bina-first'))
        answer=self.reserve(other)
        self.assertEqual(answer['code'],'reserved',answer)
        self.assertEqual(self.booking(answer['booking_id'])['resource_id'],'bina')


class ConsentRefreshSQL(MeetV3Fixture,PublicReadFixture):
    """B4: every writer of her readiness refreshes the read last (the stored revision and the after-commit signal).

    Consents run through the owner's real routes (start as the plug records it, consume, stage, finish)."""

    def setUp(self):
        super().setUp()
        self.declare('asha');self.resources('calendar_asha')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def prepared(self,name='asha'):
        """Her consent started, consumed and staged; returns the finish, as the company login calls it."""
        attempt,grant,state,browser=str(uuid4()),str(uuid4()),uuid4().hex*2,uuid4().hex*2
        self.assertIsNotNone(self.db.value('SELECT appointment_system.start_resource_consent('+','.join(literal(value) for value in
            ('company',self.token,self.csrf,CLIENT,attempt,'calendar_'+name,state,browser,'encrypted-attempt'*20,grant,CLIENT))+');'))
        self.assertEqual(self.company._call('SELECT appointment_system.consume_resource_consent(%s,%s,%s)',('company',state,browser))['resource'],
                         'calendar_'+name)
        from psycopg.types.json import Jsonb
        self.assertTrue(self.company._call('SELECT appointment_system.stage_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)',
            ('company',attempt,state,'synthetic-'+name,NOTIFY[name],'encrypted-grant'*20,Jsonb(SCOPES),None)))
        return ('SELECT appointment_system.finish_resource_consent('+literal('company')+','+literal(self.token)+','+literal(self.csrf)+','+
                literal(attempt)+');')

    def grant_of(self,name='asha'):
        return self.db.scalar("SELECT grant_id::text FROM appointment_system.google_resources WHERE resource="+literal('calendar_'+name)+';') or None

    def test_a_finished_consent_refreshes_with_booking_on_and_with_booking_off(self):
        for enabled in (True,False):
            with self.subTest(booking=enabled):
                self.forget_calendars();self.declare('asha');self.resources('calendar_asha')
                self.db.sql('UPDATE appointment_system.control_product_state SET enabled='+('true' if enabled else 'false')+';')
                self.addCleanup(self.db.sql,'UPDATE appointment_system.control_product_state SET enabled=true;')
                statement=self.prepared();self.stale()
                signal=self.signalled(statement)
                self.assertEqual((signal,self.stored()),(self.fresh(),self.fresh()))
                self.assertIsNotNone(self.grant_of())
                self.assertIs(self.provider()['booking'],enabled)

    def test_a_refresh_that_closes_her_and_the_next_consent_both_refresh(self):
        self.assertEqual(self.db.value(self.prepared())['code'],'saved')
        self.assertIs(self.provider()['booking'],True)
        worker=IsolatedStore(self.db,'abs_worker')
        saved=worker.claim_google_resource_refresh('calendar_asha');self.assertIn('lease',saved)
        self.stale()
        finish=('SELECT appointment_system.finish_google_resource_refresh('+','.join((literal(saved['resource']),literal(saved['grant_id']),
                str(saved['revision']),str(saved['resource_revision']),literal(saved['lease'])))+",NULL,NULL,NULL,'google_reconnect_required');")
        self.assertEqual((self.signalled(finish,role='abs_worker'),self.stored()),(self.fresh(),self.fresh()))
        self.assertIs(self.provider()['booking'],False)
        statement=self.prepared();self.stale()
        self.assertEqual((self.signalled(statement),self.stored()),(self.fresh(),self.fresh()))
        self.assertIs(self.provider()['booking'],True)

    def test_a_passing_failure_and_a_sheet_never_refresh(self):
        self.assertEqual(self.db.value(self.prepared())['code'],'saved')
        worker=IsolatedStore(self.db,'abs_worker')
        saved=worker.claim_google_resource_refresh('calendar_asha');self.stale()
        finish=('SELECT appointment_system.finish_google_resource_refresh('+','.join((literal(saved['resource']),literal(saved['grant_id']),
                str(saved['revision']),str(saved['resource_revision']),literal(saved['lease'])))+",NULL,NULL,NULL,'google_request_failed');")
        self.assertIsNone(self.signalled(finish,role='abs_worker'))
        self.assertEqual(self.stored(),'0'*64)
        self.assertIs(self.provider()['booking'],True)


class SheetAndRefreshSQL(GrantFixture):
    """M1 (review I1) and L S1.4: the marking matrix of a refresh's outcome, for her calendar and for a Sheet."""

    def outcome(self,resource,before,ending):
        """Sets the grant's code before the claim, finishes with `ending`; answers (signal, stored revision, code after)."""
        self.set_grant('last_error_code='+('NULL' if before is None else literal(before))+',refresh_lease=NULL,refresh_lease_until=NULL',resource)
        saved=self.claim(resource);self.stale()
        signal=self.signalled(self.finish_statement(saved,error=ending),role='abs_worker')
        return signal,self.stored(),self.grant_row(resource)['last_error_code']

    def test_her_calendar(self):
        for before in RETRIED:
            with self.subTest(before=before,ending='google_request_failed'):
                self.calendar('asha')
                self.assertEqual(self.outcome('calendar_asha',before,'google_request_failed'),(None,'0'*64,before))
                self.closed()
            with self.subTest(before=before,ending='success'):
                self.calendar('asha')
                signal,stored,code=self.outcome('calendar_asha',before,None)
                self.assertEqual((signal,stored,code),(self.fresh(),self.fresh(),None))
                self.opened()
        for before in (None,'google_request_failed'):
            with self.subTest(before=before,ending='google_request_failed'):
                self.calendar('asha')
                self.assertEqual(self.outcome('calendar_asha',before,'google_request_failed'),(None,'0'*64,'google_request_failed'))
                self.opened()
            for ending in NOT_READY:
                with self.subTest(before=before,ending=ending):
                    self.calendar('asha')
                    signal,stored,code=self.outcome('calendar_asha',before,ending)
                    self.assertEqual((signal,stored,code),(self.fresh(),self.fresh(),ending))
                    self.closed()
            with self.subTest(before=before,ending='success'):
                self.calendar('asha')
                # A success on a ready grant changes nothing the read shows, so nothing is refreshed.
                self.assertEqual(self.outcome('calendar_asha',before,None),(None,'0'*64,None))
                self.opened()

    def test_a_sheet_never_refreshes(self):
        self.sheet()
        for before in (None,'google_request_failed')+RETRIED:
            for ending in (None,'google_request_failed')+NOT_READY:
                with self.subTest(before=before,ending=ending):
                    # A Sheet takes the outcome as it is (the kept code is a provider calendar's rule) and never refreshes.
                    self.assertEqual(self.outcome('client_sheet',before,ending),(None,'0'*64,ending))
                    self.opened()


class ExpiryPlanSQL(GrantFixture):
    """B5, L S1.2, L S1.3, L S1.5: her grant's expiry is due work of the worker's maintenance lane, and nothing else."""

    def setUp(self):
        super().setUp()
        # Nothing else of the maintenance lane is due (RecoverySQL's own clean start).
        self.db.sql('TRUNCATE appointment_system.enquiries CASCADE;TRUNCATE appointment_system.google_attempts CASCADE;'
                    'TRUNCATE appointment_system.studio_sessions CASCADE;TRUNCATE appointment_system.request_limits;'
                    'TRUNCATE appointment_system.worker_runs CASCADE;UPDATE appointment_system.worker_release SET next_cursor=0,'
                    'active_run=NULL,active_until=NULL;')

    def plan(self):
        """A new run's plan, as the worker's timer begins one (the earlier run is over)."""
        self.db.sql('UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL;')
        plan=self.worker.begin_recovery_run(str(uuid4()),RELEASE,int(time.time()*1000))
        self.assertIn('lanes',plan,plan)
        return plan

    def expiry_ms(self):
        return int(self.db.scalar("SELECT floor(extract(epoch FROM grant_expires_at)*1000)::bigint FROM appointment_system.google_resource_grants "
                                  "WHERE id="+literal(self.grant())+';'))

    def maintenance_due(self):
        return self.db.value("SELECT coalesce(jsonb_agg(floor(extract(epoch FROM due)*1000)::bigint ORDER BY due),'[]'::jsonb) "
                             "FROM appointment_system.recovery_due_work WHERE lane='maintenance' AND due IS NOT NULL;")

    def turn(self,plan):
        """The maintenance lane's turn, through the worker's real lane code (recovery_contract.operation)."""
        claimed=self.worker.claim_recovery_turn(plan['run_id'],'maintenance',plan['generation'],plan['release_digest'])
        self.assertIn('lease_token',claimed,claimed)
        result=operation(self.worker,'maintenance','temporary',sender=None,code_keys=None,contact_keys=None,google=None,accounts=None,
                         publisher=None)
        return result

    def test_the_plan_lists_her_expiry_marks_it_on_the_turn_and_then_rests(self):
        self.set_grant("grant_expires_at=date_trunc('milliseconds',clock_timestamp())+interval '1 hour'")
        plan=self.plan()['lanes']['maintenance']
        self.assertEqual((plan['remaining_due'],plan['next_due_at']),(0,self.expiry_ms()))
        self.set_grant("grant_expires_at=date_trunc('milliseconds',clock_timestamp())-interval '1 second'")
        plan=self.plan()
        self.assertEqual((plan['lanes']['maintenance']['remaining_due'],plan['lanes']['maintenance']['next_due_at']),(1,self.expiry_ms()))
        self.opened();self.stale()
        result=self.turn(plan)
        # Nothing of the entry's own was due, so its answer is "nothing processed"; the marking is not a unit of work.
        self.assertEqual(result['processed'],0)
        self.assertEqual(self.grant_row()['last_error_code'],'google_reconnect_required')
        self.assertEqual(self.stored(),self.fresh())
        self.closed()
        plan=self.plan()['lanes']['maintenance']
        self.assertEqual((plan['remaining_due'],plan['next_due_at']),(0,None))
        self.assertEqual(self.maintenance_due(),[])
        # A second turn changes nothing.
        before=self.grant_row();self.stale()
        self.assertEqual(int(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();')),0)
        self.assertEqual((self.grant_row(),self.stored()),(before,'0'*64))

    def test_the_quiet_timer_on_the_real_plan_hints_at_her_expiry_and_runs_when_due(self):
        """L S1.5 (the timer half): the worker's own `summarise` and `decide` (worker/quiet-timer.mjs), run by Node on
        the plan this database answers, with nothing else due before her expiry: idle while the expiry is more than a tick away, one hint
        for the expiry itself inside the tick, a run once it is within the grace, and a turn then marks her grant."""
        # Her expiry inside the timer's own period, so it is the plan's first due whatever the control lane reports (before
        # 074 it reported a due 900 s ahead even with nothing to publish; `notes-t1.md` §3.1).
        self.set_grant("grant_expires_at=date_trunc('milliseconds',clock_timestamp())+interval '5 minutes'")
        plan=self.plan()
        expiry=self.expiry_ms()
        self.assertEqual(plan['lanes']['maintenance'],{'remaining_due':0,'next_due_at':expiry})
        self.assertEqual([lane for lane,item in plan['lanes'].items() if item['next_due_at'] is not None and item['next_due_at']<=expiry],
                         ['maintenance'])
        period,grace,follow=900000,60000,15000
        moments={'early':expiry-period-60000,'inside the tick':expiry-600000,'within the grace':expiry-grace,'late':expiry+1000}
        script=("import {summarise,decide} from "+json.dumps((Path(__file__).parents[1]/'worker/quiet-timer.mjs').as_uri())+";"
                "const input=JSON.parse(process.argv[1]),plan=input.plan,digest=plan.release_digest;"
                "const result={plan,acknowledgements:{},attempted:[],final:null,complete:true,healthy:!plan.attention};"
                "const view=summarise(null,result,{startedAt:plan.evaluated_at,now:plan.evaluated_at,planAt:plan.evaluated_at,digest});"
                "const marks={wake_pending_at:null,last_tick_at:null,hint_at:null};"
                "process.stdout.write(JSON.stringify(Object.fromEntries(Object.entries(input.moments).map(([k,now])=>"
                "[k,decide(view,marks,null,now,digest)]))));")
        ran=subprocess.run(['node','--input-type=module','-e',script,json.dumps({'plan':plan,'moments':moments})],
                           capture_output=True,text=True,timeout=60)
        self.assertEqual(ran.returncode,0,ran.stderr[-800:])
        decided=json.loads(ran.stdout)
        self.assertEqual(decided['early'],{'run':False,'reason':'idle'})
        self.assertEqual(decided['inside the tick'],{'run':False,'reason':'hint','hint_at':expiry})
        self.assertGreater(expiry,moments['inside the tick']+follow)
        self.assertEqual(decided['within the grace'],{'run':True,'reason':'due'})
        self.assertEqual(decided['late'],{'run':True,'reason':'due'})
        # When it runs, the maintenance turn marks her grant.
        self.set_grant("grant_expires_at=date_trunc('milliseconds',clock_timestamp())-interval '1 second'")
        due=self.plan()
        self.assertEqual(due['lanes']['maintenance']['remaining_due'],1)
        self.turn(due)
        self.assertEqual(self.grant_row()['last_error_code'],'google_reconnect_required')

    def test_only_her_expired_current_unmarked_calendar_grant_is_taken(self):
        self.sheet()
        self.set_grant("grant_expires_at=clock_timestamp()-interval '1 second'",'client_sheet')
        cases=(('not yet expired',"grant_expires_at=clock_timestamp()+interval '1 hour'",None),
               ('already marked',"grant_expires_at=clock_timestamp()-interval '1 second',last_error_code='google_reconnect_required'",
                'google_reconnect_required'),
               ('revoked',"grant_expires_at=clock_timestamp()-interval '1 second',revoked_at=clock_timestamp()",None))
        for label,assignments,code in cases:
            with self.subTest(case=label):
                self.calendar('asha');self.set_grant(assignments);before=self.grant_row()
                self.assertEqual(int(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();')),0)
                self.assertEqual(self.grant_row(),before)
                self.assertEqual(before['last_error_code'],code)
        self.assertIsNone(self.grant_row('client_sheet')['last_error_code'])
        # The Sheet's expiry is never the maintenance lane's due work either.
        self.calendar('asha')
        self.assertEqual(self.maintenance_due(),[])

    def test_a_leased_grant_is_skipped_due_at_the_lease_end_and_taken_after_it(self):
        """L S1.2."""
        saved=self.claim()
        self.set_grant("grant_expires_at=clock_timestamp()-interval '1 second'")
        lease_end=int(self.db.scalar("SELECT floor(extract(epoch FROM refresh_lease_until)*1000)::bigint FROM appointment_system.google_resource_grants "
                                     "WHERE id="+literal(saved['grant_id'])+';'))
        self.assertEqual(int(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();')),0)
        self.assertIsNone(self.grant_row()['last_error_code'])
        self.assertEqual(self.maintenance_due(),[lease_end])
        self.set_grant("refresh_lease_until=clock_timestamp()-interval '1 second'")
        self.assertEqual(int(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();')),1)
        self.assertEqual(self.grant_row()['last_error_code'],'google_reconnect_required')
        self.closed()

    def test_a_passing_failure_on_an_expired_grant_leaves_her_open_until_the_next_turn(self):
        """L S1.3: the refresh was claimed before the expiry and ends google_request_failed after it."""
        saved=self.claim()
        self.set_grant("grant_expires_at=clock_timestamp()-interval '1 second'")
        self.stale()
        self.assertIsNone(self.signalled(self.finish_statement(saved,error='google_request_failed'),role='abs_worker'))
        self.assertEqual(self.grant_row()['last_error_code'],'google_request_failed')
        self.opened()
        # Due again at once (its expiry has passed and no lease is left), so the very next turn closes her.
        expiry=int(self.db.scalar("SELECT floor(extract(epoch FROM grant_expires_at)*1000)::bigint FROM appointment_system.google_resource_grants "
                                  'WHERE id='+literal(saved['grant_id'])+';'))
        self.assertEqual(self.maintenance_due(),[expiry])
        self.assertLessEqual(expiry,int(time.time()*1000))
        plan=self.plan();self.assertEqual(plan['lanes']['maintenance']['remaining_due'],1)
        self.turn(plan)
        self.assertEqual(self.grant_row()['last_error_code'],'google_reconnect_required')
        self.assertEqual(self.stored(),self.fresh())
        self.closed()

    def test_the_wrapper_answers_exactly_what_its_entry_answers_and_marks_after_it(self):
        """L S1.5 (the wrapper's half): `processed` is the entry's own 0 or 1, whatever the marking did."""
        stale_limit=("INSERT INTO appointment_system.request_limits(scope,key_digest,window_start,expires_at,attempts) VALUES('availability',"
                     +literal('d'*64)+",clock_timestamp()-interval '3 days',clock_timestamp()-interval '2 days',1);")
        for limit in (False,True):
            for expired in (False,True):
                with self.subTest(limit=limit,expired=expired):
                    self.db.sql('TRUNCATE appointment_system.request_limits;'+(stale_limit if limit else ''))
                    self.calendar('asha')
                    if expired:self.set_grant("grant_expires_at=clock_timestamp()-interval '1 second'")
                    # The entry alone, on the same rows, in a transaction that is rolled back.
                    alone=json.loads(self.db.sql('BEGIN;SELECT appointment_system.entry_cleanup_temporary_records();ROLLBACK;').stdout.strip())
                    answer=self.worker.cleanup_temporary_records()
                    self.assertEqual(answer,alone)
                    self.assertEqual(answer['processed'],1 if limit else 0)
                    self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.request_limits;'),'0')
                    self.assertEqual(self.grant_row()['last_error_code'],'google_reconnect_required' if expired else None)
        source=self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.cleanup_temporary_records()'::regprocedure;")
        self.assertLess(source.index('require_registered_caller'),source.index('entry_cleanup_temporary_records'))
        self.assertLess(source.index('entry_cleanup_temporary_records'),source.index('mark_expired_calendar_connections'))


class RevisionSQL(GrantFixture):
    """L S1.6: the read's revision moves for what the read shows and stays for what it does not."""

    def moved(self,change):
        before=self.stored();change();self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.stored(),self.fresh())
        return self.stored()!=before

    def profile(self,**changes):
        def apply():
            profile=booking_profile()
            for key,value in changes.items():
                if key=='hours':profile['hours']=value
                elif key=='phone':profile['contact']['phone']=value
            self.fill('asha',profile)
        return apply

    def timing(self,**values):
        def apply():
            self.document['providers'][0]['timing']={'notice_minutes':None,'horizon_days':None,'buffer_after_minutes':None}|values
            self.use(self.document,rows=False)
        return apply

    def test_what_moves_it_and_what_does_not(self):
        self.fill('asha',booking_profile());self.db.scalar('SELECT appointment_system.refresh_public_read();')
        week=booking_profile()['hours']
        moves={'her stop time':self.profile(hours=[window|{'end':'12:30'} for window in week]),
               'her second number':self.profile(phone={'shown':True,'value':'+919876543211','second':'+919876543219'}),
               'her phone line shown':self.profile(phone={'shown':True,'value':'+919876543211'}),
               'her own notice':self.timing(notice_minutes=240),
               'her own window':self.timing(horizon_days=7)}
        stays={'her grace':self.profile(hours=[window|{'start_grace_minutes':20} for window in week]),
               'her extra starts':self.profile(hours=[window|{'extra_starts':['11:20']} for window in week]),
               'her own gap':self.timing(buffer_after_minutes=25)}
        for label,change in moves.items():
            with self.subTest(moves=label):
                self.fill('asha',booking_profile());self.document['providers'][0].pop('timing',None);self.use(self.document,rows=False)
                self.db.scalar('SELECT appointment_system.refresh_public_read();')
                self.assertTrue(self.moved(change))
        for label,change in stays.items():
            with self.subTest(stays=label):
                self.fill('asha',booking_profile());self.document['providers'][0].pop('timing',None);self.use(self.document,rows=False)
                self.db.scalar('SELECT appointment_system.refresh_public_read();')
                self.assertFalse(self.moved(change))


class RaceSQL(ConsentRefreshSQL):
    """B6: writers of her readiness against each other, each in both orders: no deadlock, the stored revision current."""

    def expire(self):
        self.db.sql("UPDATE appointment_system.google_resource_grants SET grant_expires_at=clock_timestamp()-interval '1 second' "
                    "WHERE id=(SELECT grant_id FROM appointment_system.google_resources WHERE resource='calendar_asha');")

    def marking(self):
        return 'SELECT appointment_system.cleanup_temporary_records();'

    def both(self,first,second,*,first_role,second_role):
        thread,outcome=self.holding(first,role=first_role)
        self.db.sql(second,role=second_role)
        self.committed(thread,outcome)
        self.assertEqual(self.stored(),self.fresh())

    def test_an_owner_save_against_a_consent_finish(self):
        for held in ('save','consent'):
            with self.subTest(held=held):
                self.forget_calendars();self.declare('asha');self.resources('calendar_asha')
                finish=self.prepared()
                self.document['services'][0]['pricing']['amount_paise']+=1000
                save=self.save_statement(self.document)
                pair=((save,'abs_company'),(finish,'abs_company'))
                if held=='consent':pair=pair[::-1]
                self.both(pair[0][0],pair[1][0],first_role=pair[0][1],second_role=pair[1][1])
                self.assertIsNotNone(self.grant_of())
                self.assertEqual(self.settings()['settings']['services'][0]['pricing']['amount_paise'],self.document['services'][0]['pricing']['amount_paise'])

    def test_the_marking_against_a_consent_finish(self):
        for held in ('marking','consent'):
            with self.subTest(held=held):
                self.forget_calendars();self.declare('asha');self.resources('calendar_asha')
                self.assertEqual(self.db.value(self.prepared())['code'],'saved')
                old=self.grant_of();self.expire()
                finish=self.prepared()
                pair=((self.marking(),'abs_worker'),(finish,'abs_company'))
                if held=='consent':pair=pair[::-1]
                self.both(pair[0][0],pair[1][0],first_role=pair[0][1],second_role=pair[1][1])
                self.assertNotEqual(self.grant_of(),old)
                # Her new consent is current whichever ran first; the old grant is marked only if the marking reached it first.
                self.assertIs(self.provider()['booking'],True)

    def test_the_marking_against_a_refresh_finish(self):
        worker=IsolatedStore(self.db,'abs_worker')
        for held in ('marking','refresh'):
            with self.subTest(held=held):
                self.forget_calendars();self.declare('asha');self.resources('calendar_asha')
                self.assertEqual(self.db.value(self.prepared())['code'],'saved')
                saved=worker.claim_google_resource_refresh('calendar_asha');self.assertIn('lease',saved)
                self.expire()
                # The lease still runs, so the marking skips her; the refresh ends with a closing code.
                finish=('SELECT appointment_system.finish_google_resource_refresh('+','.join((literal(saved['resource']),literal(saved['grant_id']),
                        str(saved['revision']),str(saved['resource_revision']),literal(saved['lease'])))+",NULL,NULL,NULL,'google_token_invalid');")
                pair=((self.marking(),'abs_worker'),(finish,'abs_worker'))
                if held=='refresh':pair=pair[::-1]
                self.both(pair[0][0],pair[1][0],first_role=pair[0][1],second_role=pair[1][1])
                self.assertIn(self.db.scalar("SELECT last_error_code FROM appointment_system.google_resource_grants WHERE id="+literal(saved['grant_id'])+';'),
                              ('google_token_invalid','google_reconnect_required'))
                self.assertIs(self.provider()['booking'],False)

    def test_a_refresh_outcome_against_a_checkout(self):
        worker=IsolatedStore(self.db,'abs_worker')
        for held in ('checkout','refresh'):
            with self.subTest(held=held):
                self.forget_calendars();self.declare('asha');self.resources('calendar_asha')
                self.assertEqual(self.db.value(self.prepared())['code'],'saved')
                saved=worker.claim_google_resource_refresh('calendar_asha');self.assertIn('lease',saved)
                finish=('SELECT appointment_system.finish_google_resource_refresh('+','.join((literal(saved['resource']),literal(saved['grant_id']),
                        str(saved['revision']),str(saved['resource_revision']),literal(saved['lease'])))+",NULL,NULL,NULL,'google_token_invalid');")
                draft=self.draft(start=self.at('10:00'));self.assertEqual(self.admit(draft),'pending')
                pair=((self.reserve_statement(draft),WEB),(finish,'abs_worker'))
                if held=='refresh':pair=pair[::-1]
                self.both(pair[0][0],pair[1][0],first_role=pair[0][1],second_role=pair[1][1])
                self.assertIn(self.outcome(draft),('committed','rejected'))
                self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')


class GrantsSQL(GrantFixture):
    """B7: owners, EXECUTE closed to PUBLIC, the marking granted to no login, and the read's helpers STABLE."""

    FUNCTIONS=('finish_resource_consent(text,text,text,uuid)',
               'finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text)',
               'mark_expired_calendar_connections()','cleanup_temporary_records()','provider_calendar_resource(text)',
               'calendar_provider(text)','meeting_ready(text,text)','public_read_provider_ready(jsonb,text)',
               'public_read_bookable(jsonb,boolean,jsonb,jsonb)','public_read_promise(jsonb,boolean,jsonb,jsonb,jsonb)',
               'public_read_provider(jsonb,boolean,jsonb,jsonb,jsonb)','public_read_body(jsonb,boolean,jsonb,boolean)')

    def facts(self,signature):
        return self.db.value("SELECT jsonb_build_object('owner',pg_get_userbyid(p.proowner),'volatility',p.provolatile,'definer',p.prosecdef,"
                             "'public',has_function_privilege('public',p.oid,'EXECUTE'),'grantees',(SELECT coalesce(jsonb_agg(DISTINCT "
                             "pg_get_userbyid(a.grantee) ORDER BY pg_get_userbyid(a.grantee)),'[]'::jsonb) FROM aclexplode(p.proacl) a "
                             "WHERE a.privilege_type='EXECUTE' AND a.grantee<>p.proowner)) FROM pg_proc p WHERE p.oid="+
                             literal('appointment_system.'+signature)+'::regprocedure;')

    def test_owners_and_public(self):
        for signature in self.FUNCTIONS:
            with self.subTest(function=signature):
                facts=self.facts(signature)
                self.assertEqual(facts['owner'],'appointment_system_owner')
                self.assertFalse(facts['public'])

    def test_the_marking_reaches_no_login_and_runs_inside_the_worker_wrapper_only(self):
        self.assertEqual(self.facts('mark_expired_calendar_connections()')['grantees'],[])
        self.assertEqual(self.facts('cleanup_temporary_records()')['grantees'],['appointment_system_worker_access'])
        for role in ('abs_worker','abs_company',WEB,'abs_staff'):
            with self.subTest(role=role):
                result=self.db.sql('SELECT appointment_system.mark_expired_calendar_connections();',role=role,check=False)
                self.assertNotEqual(result.returncode,0)
                self.assertIn('permission denied',result.stderr)
        self.assertEqual(self.facts('finish_resource_consent(text,text,text,uuid)')['grantees'],['appointment_system_company_access'])
        self.assertEqual(self.facts('finish_google_resource_refresh(text,uuid,bigint,bigint,uuid,text,timestamp with time zone,jsonb,text)')['grantees'],
                         ['appointment_system_company_access','appointment_system_worker_access'])

    def test_the_read_s_helpers_are_stable(self):
        for signature in ('meeting_ready(text,text)','public_read_provider_ready(jsonb,text)','public_read_bookable(jsonb,boolean,jsonb,jsonb)',
                          'public_read_promise(jsonb,boolean,jsonb,jsonb,jsonb)','public_read_provider(jsonb,boolean,jsonb,jsonb,jsonb)',
                          'public_read_body(jsonb,boolean,jsonb,boolean)','calendar_provider(text)'):
            with self.subTest(function=signature):self.assertEqual(self.facts(signature)['volatility'],'s')
        self.assertEqual(self.facts('provider_calendar_resource(text)')['volatility'],'i')
