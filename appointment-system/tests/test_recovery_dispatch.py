"""Worker dispatch preserves lane identity, failure state and independent keys."""
import base64
import os
import re
import time
from pathlib import Path
from unittest import TestCase,skipUnless
from unittest.mock import Mock,call,patch
from uuid import UUID,uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from appointment_system import recovery_contract as contract
from appointment_system.configuration import installation
from appointment_system.worker_access import WorkerKey
from appointment_system.worker_authority import current
from tools.checks.sql_target import SQLTarget,literal

RELEASE='a'*64
# The worker's own lane list (`worker/recovery.mjs`), found from this file's place.
WORKER=Path(__file__).resolve().parents[1]/'worker'/'recovery.mjs'


def worker_lanes():
    match=re.search(r'export const LANES=Object\.freeze\(\[([^\]]*)\]\)',WORKER.read_text())
    return tuple(re.findall(r"'([a-z_]+)'",match.group(1)))


class RecoveryDispatch(TestCase):
    def setUp(self):
        self.store=Mock();self.options={name:Mock() for name in ('sender','code_keys','contact_keys','google','accounts','publisher')}
        self.options['publisher'].return_value={'processed':1}
        # Format 3's payment lane first scans the active provider accounts (P3, C17, `recovery_contract.payment_turn`);
        # a website without any answers an empty list. Setting an answer records no call.
        self.store.active_provider_payment_accounts.return_value=[]
        self.store.claim_provider_payment_check.return_value=None

    def call(self,lane,resource,**changes):
        return contract.operation(self.store,lane,resource,**(self.options|changes))

    def test_each_resource_uses_its_own_delivery_path(self):
        cases=[('verification_email','booking_code','booking_verification_delivery.run_booking_code_once',('sender','code_keys'),{}),
          ('verification_email','enquiry_code','contact_delivery.run_contact_email_once',('sender','contact_keys'),{'kind':'verification'}),
          # Chunk 04 B3/B5 (request M-5): the booking email lane takes the message lanes' link ring (none here).
          ('notification_email','booking','email_delivery.run_email_delivery_once',('sender',),{'link_keys':None}),
          ('notification_email','enquiry','contact_delivery.run_contact_email_once',('sender','contact_keys'),{'kind':'notification'}),
          ('payment_events','inbox','recovery.run_payment_event_once',('accounts',),{'source':'inbox'}),
          ('payment','order','recovery.run_payment_recovery_once',('accounts',),{})]
        for lane,resource,path,names,kwargs in cases:
            with self.subTest(lane=lane,resource=resource),patch('appointment_system.'+path,return_value={'processed':1}) as action:
                self.assertEqual(self.call(lane,resource),{'processed':1})
                action.assert_called_once_with(self.store,*(self.options[name] for name in names),**kwargs)

    def test_the_booking_email_lane_takes_the_message_lanes_link_ring(self):
        # Chunk 04 B3/B5 (request M-5): a visitor email whose words use `{link}` needs the private link's ring.
        ring=object()
        for messages,expected in ((Mock(link_keys=ring),ring),(Mock(spec=[]),None),(None,None)):
            with self.subTest(expected=expected),patch('appointment_system.email_delivery.run_email_delivery_once',
                                                       return_value={'processed':1}) as action:
                self.assertEqual(self.call('notification_email','booking',messages=messages),{'processed':1})
                action.assert_called_once_with(self.store,self.options['sender'],link_keys=expected)

    def test_missing_provider_authority_does_not_dispatch(self):
        cases=[('verification_email','booking_code','sender'),('verification_email','booking_code','code_keys'),
          ('verification_email','enquiry_code','contact_keys'),('notification_email','booking','sender'),
          ('notification_email','enquiry','contact_keys'),('payment_events','inbox','accounts'),
          ('booking_records','calendar','google'),('enquiry_records','client_sheet','google'),('control_publication','display','publisher'),
          ('verification_sms','code','messages'),('messages','message','messages')]
        for lane,resource,name in cases:
            with self.subTest(lane=lane,name=name),self.assertRaises(ValueError):self.call(lane,resource,**{name:None})
        self.assertEqual(self.store.mock_calls,[])

    def test_without_host_payment_accounts_the_payment_lane_still_runs_its_provider_part(self):
        # Changed by P3's C17/C18 (`recovery_contract.payment_turn` docstring): with no host accounts every active
        # provider account is missing, so the scan and one due re-check still run; with nothing processed the turn
        # then fails as before (`payment_connection_unavailable`). Order recovery is never called without accounts.
        with patch('appointment_system.recovery.run_payment_recovery_once') as recovery,\
                self.assertRaisesRegex(ValueError,'payment_connection_unavailable'):
            self.call('payment','order',accounts=None)
        recovery.assert_not_called()
        self.assertEqual(self.store.mock_calls,[call.active_provider_payment_accounts(),call.claim_provider_payment_check()])

    def test_the_payment_turn_scans_then_recovers_then_rechecks_only_when_idle(self):
        # P3 (plan §4.5): 1. the host-keys scan; 2. one saved order's recovery; 3. only if recovery claimed nothing,
        # one claimed re-check of a marked account.
        for recovered,checked,expected,steps in (
                ({'processed':1},{'processed':1},{'processed':1},['scan','recovery']),
                ({'processed':0,'retry':True},{'processed':1},{'processed':0,'retry':True},['scan','recovery']),
                ({'processed':0},{'processed':1,'retry':False},{'processed':1,'retry':False},['scan','recovery','check']),
                ({'processed':0},{'processed':0},{'processed':0},['scan','recovery','check'])):
            with self.subTest(recovered=recovered,checked=checked):
                order=Mock()
                with patch('appointment_system.provider_payments.scan_host_keys',side_effect=lambda *a,**k:order.scan(*a,**k)),\
                        patch('appointment_system.recovery.run_payment_recovery_once',side_effect=lambda *a,**k:order.recovery(*a,**k)),\
                        patch('appointment_system.provider_payments.run_provider_check_once',side_effect=lambda *a,**k:order.check(*a,**k)):
                    order.recovery.return_value=recovered;order.check.return_value=checked
                    rule=Mock()
                    self.assertEqual(self.call('payment','order',webhook='hook',mode_rule=rule),expected)
                self.assertEqual([c[0] for c in order.mock_calls],steps)
                self.assertEqual(order.scan.call_args,call(self.store,self.options['accounts'],'hook',mode_rule=rule))
                self.assertEqual(order.recovery.call_args,call(self.store,self.options['accounts']))
                if 'check' in steps:
                    self.assertEqual(order.check.call_args,call(self.store,self.options['accounts'],'hook',mode_rule=rule))
        # Without host accounts a re-check that processed one account is the turn's work: no failure.
        with patch('appointment_system.provider_payments.scan_host_keys'),\
                patch('appointment_system.provider_payments.run_provider_check_once',return_value={'processed':1,'retry':False}):
            self.assertEqual(self.call('payment','order',accounts=None),{'processed':1,'retry':False})

    def test_each_email_event_keeps_its_resource(self):
        for resource,name in [('booking','reconcile_email_event'),('enquiry','reconcile_enquiry_email_event'),('verification','reconcile_booking_code_email_event')]:
            for available in (False,True):
                self.store.reset_mock();getattr(self.store,name).return_value=available
                self.assertEqual(self.call('email_events',resource),{'processed':int(available)})
                getattr(self.store,name).assert_called_once_with();self.assertEqual(len(self.store.mock_calls),1)
        with self.assertRaises(KeyError):self.call('email_events','unknown')

    def test_sheet_projection_runs_before_delivery_and_prevents_duplicate_work(self):
        for lane,audience,path in [('booking_records','booking','google_delivery.run_google_delivery_once'),('enquiry_records','enquiry','contact_delivery.run_contact_google_once')]:
            for resource in ('client_sheet','agency_sheet'):
                with self.subTest(lane=lane,resource=resource),patch('appointment_system.sheet_projection.run_projection_once',return_value={'processed':1}) as projection,patch('appointment_system.'+path,return_value={'processed':0}) as delivery:
                    self.assertEqual(self.call(lane,resource),{'processed':1});delivery.assert_not_called()
                    projection.assert_called_once_with(self.store,self.options['google'],audience,resource)
                    projection.return_value=None
                    self.assertEqual(self.call(lane,resource),{'processed':0})
                    # Her Google event's guest follows the message mode (review (a) A6): the booking lane passes the
                    # connection's mode, none without a message connection; the enquiry lane takes none.
                    delivery.assert_called_once_with(self.store,self.options['google'],resource=resource,
                                                     **({'message_mode':None} if lane=='booking_records' else {}))
        with patch('appointment_system.google_delivery.run_google_delivery_once',return_value={'processed':1}) as delivery:
            self.assertEqual(self.call('booking_records','calendar'),{'processed':1})
            delivery.assert_called_once_with(self.store,self.options['google'],resource='calendar',message_mode=None)
        with patch('appointment_system.sheet_projection.run_projection_once',return_value=None),\
                patch('appointment_system.google_delivery.run_google_delivery_once',return_value={'processed':1}) as delivery:
            self.assertEqual(self.call('booking_records','calendar',messages=Mock(mode='synthetic-mode')),{'processed':1})
            delivery.assert_called_once_with(self.store,self.options['google'],resource='calendar',message_mode='synthetic-mode')

    def test_the_two_message_lanes_dispatch_to_the_message_worker(self):
        # P4 A7 and G7: lanes 10 and 11 (`verification_sms`: the phone code; `messages`: every other WhatsApp, SMS
        # and team email) run one message job each with the message connection.
        messages=Mock()
        for lane,resource in (('verification_sms','code'),('messages','message')):
            with self.subTest(lane=lane),patch('appointment_system.message_delivery.run_message_job_once',return_value={'processed':1}) as job:
                self.assertEqual(self.call(lane,resource,messages=messages),{'processed':1})
                job.assert_called_once_with(self.store,lane,messages)
        self.assertEqual(self.store.mock_calls,[])

    def test_the_python_and_worker_lane_lists_are_the_same_eleven(self):
        # P4 A7: one list of 11 lanes, in one order, in the Python contract and in the worker (`worker/recovery.mjs`),
        # whose plan check bounds the cursor by it (0-10).
        self.assertEqual(len(contract.LANES),11);self.assertEqual(len(set(contract.LANES)),11)
        self.assertEqual(worker_lanes(),contract.LANES)
        self.assertEqual(contract.LANES[-2:],('verification_sms','messages'))
        self.assertIn('!count(value.cursor,LANES.length-1)',WORKER.read_text())

    def test_maintenance_and_publication_remain_separate(self):
        self.assertEqual(self.call('control_publication','display'),{'processed':1});self.assertEqual(self.store.mock_calls,[])
        self.options['publisher'].assert_called_once_with()
        self.store.cleanup_temporary_records.return_value={'processed':1}
        self.assertEqual(self.call('maintenance','temporary'),{'processed':1});self.store.expire_enquiry_codes.assert_called_once_with()
        for result in (None,{}, {'processed':True},{'processed':2}):
            self.store.cleanup_temporary_records.return_value=result
            with self.subTest(result=result),self.assertRaisesRegex(ValueError,'maintenance_result_invalid'):self.call('maintenance','temporary')

class RecoveryRoutes(TestCase):
    def setUp(self):
        self.store=Mock();self.run=str(uuid4());self.generation=str(uuid4());self.lease=str(uuid4())
        self.runtime=contract.RecoveryRuntime(RELEASE);self.body=contract.TurnInput(run_id=self.run,generation=self.generation,release_digest=RELEASE)
        self.keys={name:WorkerKey(base64.urlsafe_b64encode(bytes([n])*32).decode()) for name,n in [('recovery',1),('email',2),('google',3)]}
        self.store.claim_recovery_turn.return_value={'code':'ok','resource':'booking','lease_token':self.lease}
        self.store.complete_recovery_turn.side_effect=lambda run,lane,lease,generation,release,processed,retry,attention:self.ack(lane,processed=processed,attention=attention)
        self.client=self.client_for()

    def ack(self,lane,**changes):
        f=installation()
        return dict(contract=1,application=f['project_id'],environment=f['environment'],installation_id=f['installation_id'],
            generation=self.generation,release_digest=RELEASE,run_id=self.run,lane=lane,code='evaluated-empty',evaluated_at=1,
            processed=0,remaining_due=0,next_due_at=None,attention=False)|changes

    def client_for(self,**changes):
        app=FastAPI();arguments=dict(recovery_key=self.keys['recovery'],email_key=self.keys['email'],google_key=self.keys['google'],
          sender=None,code_keys=None,contact_keys=None,google=None,accounts=None,publisher=None)|changes
        runtime=arguments.pop('runtime',self.runtime)
        contract.add_routes(app,self.store,runtime,**arguments)
        return TestClient(app,base_url=installation()['origin'])

    def post(self,lane,body=None,key='recovery',client=None):
        headers={'Authorization':'Bearer '+self.keys[key].value}
        return (client or self.client).post('/api/internal/worker/'+lane,json=body or self.body.model_dump(),headers=headers)

    def test_each_lane_requires_the_right_independent_key_and_carries_authority(self):
        def operation(store,lane,resource,**kwargs):
            self.assertEqual(current().parameters(),(self.run,lane,self.generation,RELEASE,self.lease));return {'processed':0}
        with patch.object(contract,'operation',side_effect=operation):
            for lane in contract.LANES:
                expected='email' if lane in ('verification_email','notification_email','email_events') else 'google' if lane in ('booking_records','enquiry_records') else 'recovery'
                for key in self.keys:
                    self.store.claim_recovery_turn.reset_mock();response=self.post(lane,key=key)
                    self.assertEqual(response.status_code,200 if key==expected else 401,response.text)
                    if key!=expected:self.store.claim_recovery_turn.assert_not_called()
                self.assertIsNone(current())

    def test_unavailable_invalid_or_old_authority_does_not_claim_work(self):
        for client in (self.client_for(runtime=None),self.client_for(recovery_key=None)):
            self.assertEqual(self.post('payment',client=client).status_code,503)
        for body in (self.body.model_dump()|{'run_id':'invalid'},self.body.model_dump()|{'generation':str(uuid4()).upper()},self.body.model_dump()|{'run_id':str(UUID(int=0))}):
            self.assertEqual(self.post('payment',body).status_code,422)
        self.assertEqual(self.post('payment',self.body.model_dump()|{'release_digest':'b'*64}).status_code,409)
        self.store.claim_recovery_turn.assert_not_called()
        for digest in (None,True,'a'*63,'A'*64):
            with self.assertRaises(ValueError):contract.RecoveryRuntime(digest)

    def test_plan_end_and_rejected_claim_preserve_database_response(self):
        plan={'run_id':self.run,'release_digest':RELEASE,'scheduled_at':1}
        self.store.begin_recovery_run.return_value={'run_id':self.run,'lanes':[]}
        self.assertEqual(self.post('plan',plan).json(),{'run_id':self.run,'lanes':[]})
        self.store.begin_recovery_run.return_value={'code':'run_busy'}
        self.assertEqual(self.post('plan',plan).status_code,409)
        self.store.end_recovery_run.return_value={'ended':True}
        self.assertEqual(self.post('end',{'run_id':self.run,'release_digest':RELEASE}).json(),{'ended':True})
        for chosen,expected in [({'code':'lease_busy'},'lease_busy'),({},'turn_unavailable')]:
            self.store.claim_recovery_turn.return_value=chosen
            with patch.object(contract,'operation') as operation:
                response=self.post('payment');self.assertEqual(response.status_code,409);self.assertEqual(response.json()['code'],expected);operation.assert_not_called()

    def test_retry_attention_and_saved_facts_survive_failed_turns(self):
        for result,retry,attention in [({'processed':1},False,False),({'processed':0,'state':'waiting'},True,False),
          ({'processed':1,'deferred':True},True,False),({'processed':1,'state':'attention'},False,True),({'processed':1,'attention':True},False,True)]:
            with patch.object(contract,'operation',return_value=result):
                self.assertEqual(self.post('payment').status_code,200)
                self.store.complete_recovery_turn.assert_called_with(self.run,'payment',self.lease,self.generation,RELEASE,result['processed'],retry,attention)
        for result in (None,{}, {'processed':True},{'processed':2},{'processed':0,'retry':1},{'processed':0,'attention':'yes'}):
            with self.subTest(result=result),patch.object(contract,'operation',return_value=result):
                with self.assertRaisesRegex(ValueError,'worker_result_invalid'):self.post('payment')
                self.store.complete_recovery_turn.assert_called_with(self.run,'payment',self.lease,self.generation,RELEASE,0,True,True)
                self.assertIsNone(current())
        self.store.complete_recovery_turn.side_effect=RuntimeError('secondary diagnostic failure')
        with patch.object(contract,'operation',side_effect=ValueError('original failure')):
            with self.assertRaisesRegex(ValueError,'original failure'):self.post('payment')
        self.assertIsNone(current())

    def test_malformed_or_foreign_acknowledgement_never_reports_completion(self):
        good=self.ack('payment');self.assertEqual(contract.checked_ack(good,self.body,'payment',self.runtime),good)
        invalid={'contract':True,'application':'other','environment':'other','installation_id':str(uuid4()),'release_digest':'b'*64,
          'run_id':str(uuid4()),'generation':str(uuid4()),'lane':'email_events','code':'invented','processed':True,
          'evaluated_at':-1,'remaining_due':10001,'next_due_at':True,'attention':1}
        for name,value in invalid.items():
            with self.subTest(field=name),self.assertRaisesRegex(ValueError,'worker_result_invalid'):
                contract.checked_ack(good|{name:value},self.body,'payment',self.runtime)
        with self.assertRaises(ValueError):contract.checked_ack({},self.body,'payment',self.runtime)
        self.assertEqual(contract.checked_ack(good|{'next_due_at':1},self.body,'payment',self.runtime)['next_due_at'],1)
        self.store.complete_recovery_turn.side_effect=None;self.store.complete_recovery_turn.return_value=good|{'application':'other'}
        with patch.object(contract,'operation',return_value={'processed':1}),self.assertRaisesRegex(ValueError,'worker_result_invalid'):self.post('payment')
        self.assertEqual(self.store.complete_recovery_turn.call_count,2)


@skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'),'Owned isolated SQL target required.')
class RecoveryLanesSQL(TestCase):
    """P4 G7, the database half of the worker contract (053:1750, 053:1788): the same 11 lanes, the plan's cursor
    moving on `%11`, the two message lanes' choices `code` and `message`, and one whole turn on each of them."""

    @classmethod
    def setUpClass(cls):
        from .sql_store import IsolatedStore
        from appointment_system import configuration
        cls.db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);cls.db.check_owned()
        # The worker's functions need only an installation and the worker login. An installation already saved by an
        # earlier module is kept as it is (saving another document over it could be refused); a fresh target gets
        # this process's own declared profile, as the shared SQL fixtures do.
        if cls.db.scalar('SELECT count(*) FROM appointment_system.installation;')=='0':
            declared=installation();declared['database_targets']['web']['role']='appointment_system_web'
            cls.db.value('SELECT appointment_system.configure_installation('+literal(declared)+'::jsonb,'
                         +literal(configuration.business())+'::jsonb,true);')
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")
        cls.worker=IsolatedStore(cls.db,'abs_worker')

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.worker_runs CASCADE;UPDATE appointment_system.worker_lane_turns SET next_resource=0;')
        self.db.scalar('SELECT appointment_system.configure_worker_release('+literal(RELEASE)+');')
        self.db.sql('UPDATE appointment_system.worker_release SET next_cursor=0,active_run=NULL,active_until=NULL;')

    def plan(self):
        plan=self.worker.begin_recovery_run(str(uuid4()),RELEASE,int(time.time()*1000))
        self.assertNotIn('code',plan,plan)
        return plan

    def open(self,plan):
        # Keep the plan's run live as one with due work would (the claim needs a live run), whatever work is due.
        self.db.sql('UPDATE appointment_system.worker_release SET active_run='+literal(plan['run_id'])
                    +",active_until=clock_timestamp()+interval '60 seconds';")

    def test_the_database_has_the_same_eleven_lanes(self):
        lanes=self.db.value('SELECT jsonb_agg(lane ORDER BY lane) FROM appointment_system.worker_lane_turns;')
        self.assertEqual(lanes,sorted(contract.LANES))
        self.assertEqual(set(self.plan()['lanes']),set(contract.LANES))

    def test_the_plan_cursor_moves_on_modulo_eleven(self):
        cursors=[]
        for _ in range(12):
            cursors.append(self.plan()['cursor'])
            self.db.sql('UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL;')
        self.assertEqual(cursors,[0,1,2,3,4,5,6,7,8,9,10,0])

    def test_each_message_lane_offers_its_one_resource_and_completes_one_whole_turn(self):
        plan=self.plan();self.open(plan)
        for lane,resource in (('verification_sms','code'),('messages','message')):
            with self.subTest(lane=lane):
                chosen=self.worker.claim_recovery_turn(plan['run_id'],lane,plan['generation'],RELEASE)
                self.assertEqual((chosen['code'],chosen['resource']),('ok',resource))
                self.assertEqual(self.worker.claim_recovery_turn(plan['run_id'],lane,plan['generation'],RELEASE),
                                 {'code':'turn_repeated'})
                ack=self.worker.complete_recovery_turn(plan['run_id'],lane,chosen['lease_token'],plan['generation'],RELEASE,0,False,False)
                self.assertEqual(set(ack),contract.ACK_FIELDS)
                self.assertEqual((ack['lane'],ack['code'],ack['processed']),(lane,'evaluated-empty',0))
                self.assertEqual(contract.checked_ack(ack,contract.TurnInput(run_id=plan['run_id'],generation=plan['generation'],
                                 release_digest=RELEASE),lane,contract.RecoveryRuntime(RELEASE)),ack)
        self.assertEqual(self.worker.claim_recovery_turn(plan['run_id'],'invented',plan['generation'],RELEASE),{'code':'lane_invalid'})
