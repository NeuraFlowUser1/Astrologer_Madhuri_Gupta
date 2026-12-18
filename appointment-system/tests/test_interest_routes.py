"""POST /api/interest/start over real HTTP with a stub store: codes, keys, receipt and privacy (chunk 03 Part B).

No database and no provider: the stub store records what the route sends to `start_interest`, the call
that 053's `api_start_interest` answers, and a stub Turnstile check records what the route asks it. Since
plan session 3.4 (C19, §4.10, §4.14) the request carries the page's `language` and a Turnstile token, and the
route checks the token before anything is admitted (P4 H5). All values are invented.
"""
import unittest
from uuid import UUID,uuid4
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.contact import interest_payload,InterestInput
from appointment_system.contact_routes import InterestRequest,interest_request_payload
from appointment_system.turnstile import VERIFIED,REFUSED,UNAVAILABLE
from appointment_system.secret_configuration import booking_settings
from .test_application import PublicStore,environment
from .test_contact_protection import keys
from .test_interest_input import body,G1_SUBJECT,G1_MESSAGE

ERRORS={'enquiry_closed':409,'offer_unavailable':409,'request_conflict':409,'contact_unavailable':503,
        'invalid_request':422,'please_wait':429}


def page_body(**changes):
    """An interest as the page sends it since session 3.4: `body()`'s fields, the page's language and a token."""
    return body(**({'language':'hi','turnstile_token':'synthetic.turnstile-token'}|changes))


class InterestStore(PublicStore):
    def __init__(self):
        super().__init__();self.started=[];self.marks=[];self.protection=None;self.answer=None
    def enquiry_protection(self,request_id):
        self.calls.append(('protection',str(request_id)));return self.protection
    def start_interest(self,*arguments,turnstile=None):
        self.started.append(arguments);self.marks.append(turnstile)
        if isinstance(self.answer,Exception):raise self.answer
        return self.answer if self.answer is not None else {
            'code':'ok','request_id':str(arguments[0]),'state':'received','generation':0,'sends_remaining':3,
            'server_now':'2026-11-15T10:00:00Z','code_expires_at':'2026-11-15T10:00:00Z',
            'resend_after':'2026-11-15T10:00:00Z','verification_delivery':'unavailable'}


class Publisher:
    def __init__(self):self.published=0
    def publish(self):self.published+=1


class Turnstile:
    """Answers one fixed verdict and records each check (token, action, idempotency key)."""
    def __init__(self,verdict=VERIFIED):self.verdict=verdict;self.checks=[]
    def verify(self,token,action,*,idempotency_key):
        self.checks.append((token,action,idempotency_key));return self.verdict


class InterestRoute(unittest.TestCase):
    def application(self,*,ready=True,secrets=...,turnstile=...):
        self.store=InterestStore();self.publisher=Publisher()
        self.turnstile=Turnstile() if turnstile is ... else turnstile
        self.secrets=keys() if secrets is ... else secrets
        app=create_application(self.store,booking_settings(environment()),verified_client_address=lambda request:'127.0.0.1',
            contact_secrets=self.secrets,contact_delivery_ready=ready,wake_publisher=self.publisher,turnstile=self.turnstile)
        return TestClient(app,base_url=installation()['origin'],raise_server_exceptions=False)

    def setUp(self):
        self.client=self.application()
        self.token=self.secrets.receipt_keys.issue()
        self.headers={'Origin':installation()['origin'],'X-Enquiry-Receipt':self.token}

    def send(self,value=None,headers=None):
        return self.client.post('/api/interest/start',json=page_body() if value is None else value,
                                headers=self.headers if headers is None else headers)

    def test_a_received_interest_answers_only_code_reference_and_state(self):
        value=page_body(request_id=str(uuid4()))
        response=self.send(value)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json(),{'code':'ok','request_id':value['request_id'],'state':'received'})
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(self.publisher.published,1)
        self.assertIn(('limit','contact_start'),self.store.calls)
        [(request,receipt,fingerprint,payload,phone_key,email_key,receipt_key)]=self.store.started
        expected,expected_fingerprint=interest_request_payload(InterestRequest(**value))
        self.assertEqual(str(request),value['request_id'])
        self.assertEqual(payload,expected);self.assertEqual(fingerprint,expected_fingerprint)
        # 045's fourteen stored keys and the page's language (053's fifteenth); the token is never stored.
        stored,_=interest_payload(InterestInput(**{k:v for k,v in value.items() if k not in ('language','turnstile_token')}))
        self.assertEqual(payload,stored|{'language':'hi'});self.assertEqual(len(payload),15)
        self.assertNotIn('synthetic.turnstile-token',repr(self.store.started))
        self.assertEqual(self.store.marks,[VERIFIED])
        self.assertEqual(self.turnstile.checks,[('synthetic.turnstile-token','interest',UUID(value['request_id']))])
        self.assertEqual((payload['subject'],payload['message']),(G1_SUBJECT,G1_MESSAGE))
        self.assertEqual(receipt,self.secrets.receipt(request,self.token,key_id='k2'))
        self.assertNotEqual(receipt,self.token)
        self.assertEqual(phone_key,self.secrets.digest('phone-quota','+919876543210'))
        self.assertEqual(email_key,self.secrets.digest('email-quota','asha.verma@example.in'))
        self.assertEqual(receipt_key,'k2')

    def test_a_hinglish_page_s_interest_keeps_its_language(self):
        # Chunk 04 (B1, RD-95; request W-6): `hi-Latn` (Hindi in Latin letters) is a page language beside the two.
        value=page_body(language='hi-Latn',request_id=str(uuid4()))
        response=self.send(value)
        self.assertEqual(response.status_code,200,response.text)
        [(_,_,fingerprint,payload,_,_,_)]=self.store.started
        self.assertEqual(payload['language'],'hi-Latn')
        self.assertEqual((payload,fingerprint),interest_request_payload(InterestRequest(**value)))

    def test_without_an_email_the_email_key_is_none(self):
        for email in ('','  ',None,...):
            with self.subTest(email=email):
                self.store.started.clear()
                self.assertEqual(self.send(page_body(email=email)).status_code,200)
                [arguments]=self.store.started
                self.assertEqual(arguments[3]['email'],'')
                self.assertIsNone(arguments[5])
                self.assertEqual(arguments[4],self.secrets.digest('phone-quota','+919876543210'))

    def test_the_email_quota_key_ignores_letter_case(self):
        self.send(page_body(email='Asha.Verma@Example.IN'))
        [arguments]=self.store.started
        self.assertEqual(arguments[5],self.secrets.digest('email-quota',arguments[3]['email'].casefold()))
        self.assertEqual(arguments[5],self.secrets.digest('email-quota','asha.verma@example.in'))

    def test_a_replay_uses_the_saved_receipt_protection(self):
        self.store.protection={'receipt_format':'v1','receipt_key_id':'k1'}
        older=keys(active='k1').receipt_keys.issue()
        response=self.send(headers=self.headers|{'X-Enquiry-Receipt':older})
        self.assertEqual(response.status_code,200)
        [arguments]=self.store.started
        self.assertEqual(arguments[1],self.secrets.receipt(arguments[0],older,key_id='k1'))
        self.assertEqual(arguments[6],'k1')

    def test_each_refusal_code_has_its_status_and_carries_only_the_code(self):
        for code,status in ERRORS.items():
            with self.subTest(code=code):
                self.store.answer={'code':code,'request_id':str(uuid4()),'payload':{'phone':'+919876543210'}}
                before=self.publisher.published
                response=self.send()
                self.assertEqual(response.status_code,status)
                self.assertEqual(response.json(),{'code':code})
                self.assertEqual(response.headers['cache-control'],'no-store')
                self.assertEqual(response.headers.get('retry-after'),'60' if status==429 else None)
                self.assertEqual(self.publisher.published,before)

    def test_access_unavailable_from_the_database_is_a_refused_receipt(self):
        self.store.answer={'code':'access_unavailable'}
        response=self.send()
        self.assertEqual(response.status_code,403)
        self.assertEqual(response.json()['code'],'access_unavailable')

    def test_an_unknown_or_malformed_database_answer_is_unavailable(self):
        reference=page_body()['request_id']
        for answer in ('ok',[],{'code':'invented'},{'code':'ok'},{'code':'ok','request_id':reference,'state':'expired'},
                       {'code':'ok','request_id':'invalid','state':'received'},
                       {'code':'ok','request_id':str(uuid4()),'state':'received'},
                       {'code':'verification_limit'}):
            with self.subTest(answer=answer):
                self.store.answer=answer
                response=self.send()
                self.assertEqual(response.status_code,503)
                self.assertEqual(response.json()['code'],'temporarily_unavailable')
                self.assertEqual(response.headers['cache-control'],'no-store')

    def test_a_database_failure_is_unavailable(self):
        from appointment_system.connection import StorageUnavailable
        self.store.answer=StorageUnavailable('synthetic')
        response=self.send()
        self.assertEqual(response.status_code,503);self.assertEqual(self.publisher.published,0)

    def test_delivery_not_ready_refuses_before_the_store(self):
        self.client=self.application(ready=False)
        response=self.send(headers={'Origin':installation()['origin'],'X-Enquiry-Receipt':self.secrets.receipt_keys.issue()})
        self.assertEqual(response.status_code,503)
        self.assertEqual(self.store.started,[])

    def test_unconfigured_protection_refuses_before_the_store(self):
        self.client=self.application(secrets=None)
        response=self.send(headers={'Origin':installation()['origin'],'X-Enquiry-Receipt':'q1.k2.x'})
        self.assertEqual(response.status_code,503)
        self.assertEqual(self.store.started,[])

    def test_the_receipt_header_and_the_site_origin_are_required(self):
        for headers in ({'Origin':installation()['origin']},
                        {'Origin':installation()['origin'],'X-Enquiry-Receipt':'not-a-receipt'},
                        {'Origin':'https://elsewhere.example','X-Enquiry-Receipt':self.token},
                        {'X-Enquiry-Receipt':self.token}):
            with self.subTest(headers=headers):
                response=self.send(headers=headers)
                self.assertEqual(response.status_code,403)
                self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(self.store.started,[])

    def test_a_malformed_request_never_reaches_the_store_or_uses_a_quota(self):
        # Session 3.4 adds: the language must be one of the page's two, the token is bounded text when sent, and a
        # visitor-sent verdict (`turnstile`) is no field (P4 H5).
        for changes in ({'teacher_id':...},{'offer_id':None},{'phone':''},{'email':'bad'},{'topics':['t']*7},
                        {'note':'a\tb'},{'name':'A\tB'},{'consent':False},{'consent':1},{'subject':G1_SUBJECT},
                        {'language':...},{'language':'fr'},{'language':'hi-latn'},{'language':'hi_Latn'},
                        {'turnstile_token':''},{'turnstile_token':'t'*2049},
                        {'turnstile':'verified'}):
            with self.subTest(changes=changes):
                self.store.calls.clear()
                value=page_body(**changes) if 'subject' not in changes and 'turnstile' not in changes else page_body()|changes
                response=self.send(value)
                self.assertEqual(response.status_code,422)
                self.assertEqual(response.json()['code'],'invalid_request')
                self.assertNotIn('Asha',response.text)
                self.assertEqual(self.store.calls,[])
        self.assertEqual(self.store.started,[]);self.assertEqual(self.turnstile.checks,[])

    def test_turnstile_is_checked_before_admission(self):
        # P4 H5: no check on the host → 503; no token → 409; a token that does not pass → 409; a check that cannot be
        # made → 503. In every case nothing is admitted, nothing is published and the token is not judged twice.
        cases=((None,{},503,'turnstile_unavailable',0),(Turnstile(),{'turnstile_token':...},409,'turnstile_required',0),
               (Turnstile(REFUSED),{},409,'turnstile_required',1),(Turnstile(UNAVAILABLE),{},503,'turnstile_unavailable',1),
               (Turnstile('something-else'),{},409,'turnstile_required',1))
        for turnstile,changes,status,code,checks in cases:
            with self.subTest(code=code,verdict=getattr(turnstile,'verdict',None)):
                self.client=self.application(turnstile=turnstile)
                value=page_body(request_id=str(uuid4()),**changes)
                response=self.send(value,headers={'Origin':installation()['origin'],'X-Enquiry-Receipt':self.secrets.receipt_keys.issue()})
                self.assertEqual((response.status_code,response.json()),(status,{'code':code}))
                self.assertEqual(response.headers['cache-control'],'no-store')
                self.assertEqual(self.store.started,[]);self.assertEqual(self.publisher.published,0)
                if turnstile is not None:
                    self.assertEqual(len(turnstile.checks),checks)
                    for token,action,key in turnstile.checks:
                        self.assertEqual((token,action,key),('synthetic.turnstile-token','interest',UUID(value['request_id'])))

    def test_the_turnstile_check_comes_after_the_receipt_and_delivery_checks(self):
        self.client=self.application(ready=False)
        self.assertEqual(self.send(headers={'Origin':installation()['origin'],
                                            'X-Enquiry-Receipt':self.secrets.receipt_keys.issue()}).status_code,503)
        self.assertEqual(self.turnstile.checks,[])
        self.client=self.application()
        self.assertEqual(self.send(headers={'Origin':installation()['origin'],'X-Enquiry-Receipt':'not-a-receipt'}).status_code,403)
        self.assertEqual(self.turnstile.checks,[]);self.assertEqual(self.store.started,[])

    def test_the_email_code_enquiry_route_is_unchanged_and_separate(self):
        response=self.client.post('/api/contact/start',json=body(),headers=self.headers)
        self.assertEqual(response.status_code,422)
        self.assertEqual(self.store.started,[])
