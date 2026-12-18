"""The version 1/2-shaped booking interface over a format 3 engine (plan chunk 02 section 7): the real browser
coordinator -> HTTP -> native SQL; the policy answer carries the public read (ruling W-R1). Every person, fee and
account is invented; the payment provider and Cloudflare's check are synthetic doubles."""
import hashlib,hmac,json,os,shutil,subprocess,time
from uuid import uuid4
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.payment_configuration import ModeRule
from appointment_system.razorpay import Credentials,order_receipt
from appointment_system.recovery import Accounts
from appointment_system.secret_configuration import booking_settings
from appointment_system.turnstile import VERIFIED
from appointment_system.webhook import WebhookAccount,WebhookRegistry
from tools.checks.sql_target import literal
from .child_stream import ChildLines
from .settings_v3_cases import IN_PERSON
from .sql_public_read import READER,TARGET
from .sql_settings_v3 import BookingV3Fixture
from .sql_store import IsolatedStore
from .test_application import environment,Reader


class Turnstile:
    """Cloudflare's check as a double: one synthetic token passes, keyed by the request id."""
    def __init__(self):self.calls=[]
    def verify(self,token,action,idempotency_key=None):
        self.calls.append((token,action,idempotency_key))
        return VERIFIED if token=='synthetic-token' else None


class BrowserJourneyV3(BookingV3Fixture):
    def setUp(self):
        super().setUp()
        # The read's own login, as the light entry uses it (sql_public_read.PublicReadFixture's arrangement).
        self.addCleanup(self.db.sql,"UPDATE appointment_system.installation SET specification=specification#-'{database_targets,public_read}' "
                        "WHERE singleton;DELETE FROM appointment_system.caller_logins WHERE login_role="+literal(READER)+";")
        self.db.sql("UPDATE appointment_system.installation SET specification=jsonb_set(specification,'{database_targets,public_read}',"+
                    literal(TARGET)+"::jsonb) WHERE singleton;")
        self.db.scalar("SELECT appointment_system.provision_login("+literal(READER)+",'public_read');")
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.operational_incidents;')

    def read(self):
        value=self.db.value('SELECT appointment_system.public_read();',role=READER)
        return value['body']|{'revision':value['revision']}

    def journey(self,shape):
        if shape=='direct':
            # Paid at the consultation, in person, with the phone code switch off: Cloudflare's token instead.
            self.document['providers'][0]['payment']['online']=False
            self.document.update(meeting='in_person',location=IN_PERSON,appointment_changes='legacy_notice')
        self.assertTrue(self.save(self.document,reason='The website moves to payment at the consultation')['saved'])
        settings=booking_settings(environment())
        adapter=Mock();adapter.credentials=Credentials('SyntheticMerchant','test','fixture','rzp_test_demo','synthetic-secret')
        adapter.creation_allowed=True
        # Each run its own payment id: a payment the engine accepted once is never accepted for another order.
        captured=False;order={};paid='pay_'+uuid4().hex[:14]
        def create(identifier,amount,**kwargs):
            nonlocal order
            order={'id':'order_'+identifier[:8],'entity':'order','amount':amount,'currency':'INR','receipt':order_receipt(identifier,'test'),
                   'partial_payment':False,'status':'created','amount_paid':0,'amount_due':amount}
            return dict(order)
        def payments(_):
            items=[{'id':paid,'entity':'payment','order_id':order['id'],'amount':order['amount'],'currency':'INR',
                    'status':'captured','captured':True,'amount_refunded':0}] if captured else []
            return {'entity':'collection','count':len(items),'items':items}
        adapter.create_order.side_effect=create;adapter.order.side_effect=lambda _:dict(order)
        adapter.order_payments.side_effect=payments;adapter.payment.side_effect=lambda _:payments(None)['items'][0]
        accounts=Accounts([adapter],current_versions={('SyntheticMerchant','test'):'fixture'},providers={'SyntheticMerchant':'asha'})
        turnstile=Turnstile()
        app=create_application(IsolatedStore(self.db,'appointment_system_web'),settings,payment_accounts=accounts,
            webhook_account=WebhookRegistry((WebhookAccount('SyntheticMerchant','test',('synthetic-webhook-secret',)),)),
            payment_mode_rule=ModeRule('test',False,'test'),projection_reader=Reader(True),turnstile=turnstile,
            verified_client_address=lambda request:'127.0.0.1')
        client=TestClient(app,base_url=settings.origin);self.addCleanup(client.close)
        node=os.environ.get('BOOKING_NODE_EXECUTABLE') or shutil.which('node')
        self.assertIsNotNone(node,'Node is required for the native browser coordinator proof')
        process=subprocess.Popen([node,str(Path(__file__).with_name('booking-browser-native-v3.mjs'))],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        lines=ChildLines(process.stdout);finished=None;paths=[];answers=[]
        try:
            deadline=time.monotonic()+90
            while time.monotonic()<deadline:
                line=lines.readline(timeout=1)
                if line is None:
                    if process.poll() is not None:break
                    continue
                if not line:break
                row=json.loads(line);path=row['path'];body={};status=200
                if path=='test:settings':body={key:installation()[key] for key in ('installation_id','environment')}|{'shape':shape}
                elif path=='test:date':body={'value':str(self.day)}
                elif path=='test:payment-capture':
                    self.assertEqual(row['order'],order['id']);captured=True
                    body={'razorpay_order_id':order['id'],'razorpay_payment_id':paid,
                          'razorpay_signature':hmac.new(b'synthetic-secret',(order['id']+'|'+paid).encode(),hashlib.sha256).hexdigest()}
                elif path=='test:finished':finished=row['receipt']
                else:
                    self.assertTrue(path.startswith('/api/'),path);headers={'Origin':settings.origin}
                    if row.get('receipt'):headers['X-Booking-Receipt']=row['receipt']
                    response=client.post(path,headers=headers,json=row['body']) if 'body' in row else client.get(path,headers=headers)
                    status=response.status_code;body=response.json()
                    if path=='/api/booking-policy' and status==200:
                        # 065 (ruling W-R1): the engine's own answer carries the read, exactly the read's login's body.
                        self.assertEqual(body.get('read'),self.read())
                paths.append(path);answers.append((path,status,body.get('code') if status>=400 else None))
                process.stdin.write(json.dumps({'id':row['id'],'status':status,'body':body})+'\n');process.stdin.flush()
                if finished is not None:break
            if finished is None and process.poll() is None:process.kill()
            _,error=process.communicate(timeout=10)
            self.assertEqual(process.returncode,0,error[-3000:]+'\n'+json.dumps(answers));self.assertIsNotNone(finished,'The coordinator did not complete its journey')
        finally:
            lines.close()
            if process.poll() is None:process.kill();process.wait()
            for stream in (process.stdin,process.stdout,process.stderr):stream.close()
        # The interface read the policy answer, which carries the read; the browser never calls the read itself.
        self.assertEqual(paths[1],'/api/booking-policy');self.assertNotIn('/api/public-read',paths)
        row=self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b;')
        self.assertEqual(self.bookings(),1)
        self.assertEqual((row['state'],row['resource_id'],row['payment_method'],row['booking_for']),
                         ('confirmed','asha','direct' if shape=='direct' else 'online','self'))
        self.assertEqual(row['service_snapshot']['promise_digest'],self.promise())
        self.assertEqual((finished['booking_number'],finished['request_id']),(row['booking_number'],row['request_id']))
        self.assertEqual(adapter.create_order.call_count,0 if shape=='direct' else 1)
        self.assertEqual([call[0] for call in turnstile.calls],['synthetic-token'] if shape=='direct' else [])
        return finished

    def test_one_provider_paid_online_with_a_numbered_receipt(self):
        receipt=self.journey('online')
        self.assertTrue(receipt['receipt_number'].startswith('AS/'))

    def test_paid_at_the_consultation_with_cloudflare_s_token(self):
        receipt=self.journey('direct')
        self.assertEqual((receipt['payment_method'],receipt['meeting_mode'],receipt['location']),('direct','in_person',IN_PERSON))
