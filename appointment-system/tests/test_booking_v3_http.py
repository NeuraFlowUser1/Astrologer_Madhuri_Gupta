"""Format 3 booking end to end: the real application over HTTP and a real database (plan chunk 02 §6).

Every person, fee and account is invented; the payment provider is a synthetic double.
"""
from unittest.mock import Mock
from uuid import uuid4
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.payment_configuration import ModeRule
from appointment_system.razorpay import Credentials,order_receipt
from appointment_system.recovery import Accounts
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import fingerprint
from appointment_system.webhook import WebhookAccount,WebhookRegistry
from tools.checks.sql_target import literal
from .sql_settings_v3 import LOCAL_STARTS,WEB,BookingV3Fixture
from .sql_store import IsolatedStore
from .test_application import environment,Reader

FEE=65000


class BookingV3HTTP(BookingV3Fixture):
    def setUp(self):
        super().setUp()
        # The owner's own save, so the document the visitor books under is a saved one.
        self.document['services'][0]['pricing']['amount_paise']=FEE
        self.assertTrue(self.save(self.document)['saved'])
        self.booking_settings=booking_settings(environment())
        # Her own account (049, 050): a test installation takes `test` keys only (C3), and the host's ready list names her
        # record only while its notices can be authenticated and its key may create orders (payment_readiness).
        self.adapter=Mock();self.adapter.credentials=Credentials('SyntheticMerchant','test','fixture','rzp_test_demo','synthetic-secret')
        self.adapter.creation_allowed=True
        self.orders={}
        def create(identifier,amount,**kwargs):
            self.orders[identifier]={'id':'order_'+identifier[:8],'entity':'order','amount':amount,'currency':'INR',
                                     'receipt':order_receipt(identifier,'test'),'partial_payment':False,'status':'created',
                                     'amount_paid':0,'amount_due':amount}
            return dict(self.orders[identifier])
        self.adapter.create_order.side_effect=create
        self.adapter.order.side_effect=lambda order_id:next(dict(o) for o in self.orders.values() if o['id']==order_id)
        self.adapter.order_payments.return_value={'entity':'collection','count':0,'items':[]}
        accounts=Accounts([self.adapter],current_versions={('SyntheticMerchant','test'):'fixture'},providers={'SyntheticMerchant':'asha'})
        app=create_application(IsolatedStore(self.db,WEB),self.booking_settings,payment_accounts=accounts,
            webhook_account=WebhookRegistry((WebhookAccount('SyntheticMerchant','test',('synthetic-webhook-secret',)),)),
            payment_mode_rule=ModeRule('test',False,'test'),
            projection_reader=Reader(True),verified_client_address=lambda request:'127.0.0.1')
        self.client=TestClient(app,base_url=self.booking_settings.origin);self.addCleanup(self.client.close)
        # A 503 here records an operational incident; none may outlive the module (order-independence).
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.operational_incidents;')
        self.headers={'Origin':self.booking_settings.origin,'x-booking-receipt':self.booking_settings.receipt_key.issue()}

    def times(self):
        response=self.client.get('/api/availability',params={'service_id':'asha-first','day':str(self.day),'questions':1})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.headers['cache-control'],'no-store')
        return response.json()

    def open_context(self):
        response=self.client.post('/api/checkout-context',json={},headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        return response

    def body(self,offered,**changes):
        """The request a format 3 page builds from the free-times answer."""
        body={'request_id':str(uuid4()),'full_name':'Synthetic Visitor','phone':'+919876543212','service_id':'asha-first',
              'starts_at':offered['slots'][0]['starts_at'],'questions':1,'birth_date':'1990-04-12','birth_time':'06:30',
              'birth_place':'Synthetic town','notes':'','normalization_version':3,'promise':offered['promise'],'booking_for':'self',
              'language':'hi'}
        return {key:value for key,value in (body|changes).items() if value is not None}

    def checkout(self,body):
        response=self.client.post('/api/checkout',json=body,headers=self.headers)
        self.assertEqual(response.headers.get('cache-control'),'no-store',response.headers)
        return response

    def admission(self,request_id):
        return self.db.scalar('SELECT outcome FROM appointment_system.checkout_admissions WHERE request_id='+literal(request_id)+';')

    def held(self,response,body):
        self.assertEqual(response.status_code,200,response.text)
        answer=response.json()
        self.assertEqual((answer['receipt']['request_id'],answer['receipt']['appointment_state']),(body['request_id'],'held'))
        row=self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE request_id='+literal(body['request_id'])+';')
        self.assertEqual((row['state'],row['resource_id'],row['payment_method'],row['booking_for'],row['amount_paise']),
                         ('held','asha','online','self',FEE))
        self.assertEqual(row['service_snapshot']['promise_digest'],body['promise'])
        # The order's own mode since 056 (plan session-2-3 §4.1), so the panel takes a practice key only for a practice order.
        self.assertEqual(answer['checkout'],{'key_id':'rzp_test_demo','order_id':self.orders[row['id']]['id'],
                                             'amount_paise':FEE,'currency':'INR','mode':'test','email_optional':True})
        self.assertEqual(self.admission(body['request_id']),'committed')
        return row

    def test_free_times_then_a_held_online_booking_under_the_saved_document(self):
        offered=self.times()
        self.assertEqual(offered['settings_version'],3)
        self.assertEqual(offered['service'],{'id':'asha-first','provider_id':'asha','duration_minutes':45,'questions':1,
                                             'amount_paise':FEE,'timezone':'Asia/Kolkata'})
        self.assertEqual(offered['promise'],self.promise())
        self.assertEqual(self.local_starts(offered),LOCAL_STARTS)
        self.open_context()
        body=self.body(offered)
        row=self.held(self.checkout(body),body)
        self.assertEqual(row['service_snapshot']['promise'],self.promised())
        self.assertEqual(self.adapter.create_order.call_count,1)
        # The held time is gone from the next answer.
        self.assertNotIn(body['starts_at'],[slot['starts_at'] for slot in self.times()['slots']])

    def test_a_stale_promise_answers_the_current_one_and_its_hash_and_the_resubmission_books(self):
        offered=self.times();self.open_context()
        stale=self.body(offered,promise='0'*64)
        response=self.checkout(stale)
        self.assertEqual(response.status_code,409,response.text)
        answer=response.json()
        self.assertEqual(set(answer),{'code','message','promise','promise_digest'})
        self.assertEqual((answer['code'],answer['promise'],answer['promise_digest']),('promise_changed',self.promised(),self.promise()))
        self.assertEqual(answer['promise_digest'],fingerprint(answer['promise']))
        self.assertEqual((self.admission(stale['request_id']),self.bookings()),('rejected',0))
        # The panel resubmits with the digest it was given and a new request id, without another read.
        again=stale|{'request_id':str(uuid4()),'promise':answer['promise_digest']}
        self.held(self.checkout(again),again)
        self.adapter.create_order.assert_called_once()

    def test_the_old_request_id_cannot_be_reused_after_a_changed_promise(self):
        offered=self.times();self.open_context()
        stale=self.body(offered,promise='0'*64)
        self.assertEqual(self.checkout(stale).json()['code'],'promise_changed')
        response=self.checkout(stale|{'promise':self.promise()})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(response.json()['code'],'request_conflict')
        self.assertEqual(self.bookings(),0)

    def test_for_someone_else_with_its_switch_off_is_refused(self):
        self.document['site']['booking_for_someone_else']=False
        self.assertTrue(self.save(self.document)['saved'])
        offered=self.times();self.open_context()
        body=self.body(offered,booking_for='other',declaration=True)
        response=self.checkout(body)
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(set(response.json()),{'code','message'})
        self.assertEqual(response.json()['code'],'option_unavailable')
        self.assertEqual((self.admission(body['request_id']),self.bookings()),('rejected',0))
        self.adapter.create_order.assert_not_called()

    def test_a_quote_version_request_on_format_3_must_refresh(self):
        offered=self.times();self.open_context()
        # A page from before format 3 sends a quote and none of the promise, the person or the page's language (054).
        body=self.body(offered,promise=None,booking_for=None,language=None)|{'quote_version':fingerprint(self.document)}
        response=self.checkout(body)
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(response.json()['code'],'upgrade_required')
        self.assertEqual((self.admission(body['request_id']),self.bookings()),('rejected',0))

    def test_the_checkout_context_follows_the_browsing_switch(self):
        self.addCleanup(self.db.sql,'UPDATE appointment_system.intake_settings SET schedule_browsing_open=true;')
        self.db.sql('UPDATE appointment_system.intake_settings SET schedule_browsing_open=false;')
        response=self.client.post('/api/checkout-context',json={},headers=self.headers)
        self.assertEqual(response.status_code,503,response.text)
        self.assertEqual(response.json()['code'],'booking_unavailable')
        self.assertNotIn('set-cookie',response.headers)
        self.db.sql('UPDATE appointment_system.intake_settings SET schedule_browsing_open=true;')
        self.assertIn('set-cookie',self.open_context().headers)
