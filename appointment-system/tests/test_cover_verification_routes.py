"""The booking email-code routes refuse when they cannot work and never invent an answer.

Without its keys or its mail sender the route says email verification is unavailable before reading the context or
the store; an answer from the database that is not a mapping, or carries a code the route does not know, is treated
as the store being unavailable rather than passed on; a verify call for a challenge the store does not hold is an
access refusal before any digest or grant is made.
"""
import unittest
from unittest.mock import Mock,patch
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from appointment_system import booking_verification
from appointment_system.access import AccessDenied
from appointment_system.connection import StorageUnavailable


class Keys:
    digest_key=Mock(active='k2')
    def __init__(self):self.calls=[]
    def challenge(self,*args):self.calls.append(('challenge',)+args);return 'd'*64,'e1.sealed'
    def digest(self,*args,**kwargs):self.calls.append(('digest',)+args);return 'd'*64
    def issue_grant(self):self.calls.append(('grant',));return 'bv1.k2.'+'g'*43


class VerificationRoutes(unittest.TestCase):
    def setUp(self):
        self.store=Mock(spec=['context_snapshot','start_booking_verification','resend_booking_verification',
                              'booking_verification_metadata','verify_booking_code'])
        self.store.context_snapshot.return_value={'context':None,'server_now':'2026-12-17T05:00:00+00:00'}
        self.keys=Keys();self.deliver=Mock();self.wake=Mock(spec=['publish']);self.context=str(uuid4())
        self.patches=[patch.object(booking_verification,'context_identifier',return_value=self.context),
                      patch.object(booking_verification,'parse_context',return_value=(self.context,'d'*64)),
                      patch.object(booking_verification,'authorize_context',return_value=None)]
        for item in self.patches:item.start();self.addCleanup(item.stop)
        self.body={'operation_id':str(uuid4()),'email':'visitor@example.com'}

    def client(self,*,keys=True,deliver=True):
        app=FastAPI();self.checked=[]
        booking_verification.add_booking_verification_routes(app,self.store,Mock(context_key=object()),
            self.keys if keys else None,lambda request:self.checked.append('browser'),
            lambda request,scope,booking=False:self.checked.append((scope,booking)),self.wake,
            deliver=self.deliver if deliver else None)
        return TestClient(app,raise_server_exceptions=True)

    def test_missing_keys_or_mail_sender_refuse_before_the_context_or_store_is_read(self):
        for keys,deliver in ((False,True),(True,False)):
            with self.subTest(keys=keys,deliver=deliver):
                client=self.client(keys=keys,deliver=deliver)
                with self.assertRaisesRegex(StorageUnavailable,'Email verification is unavailable.'):
                    client.post('/api/booking-verification/start',json=self.body)
                self.assertEqual(self.checked,['browser',('checkout',True)])
        self.store.context_snapshot.assert_not_called();self.store.start_booking_verification.assert_not_called()
        self.assertEqual(self.keys.calls,[]);self.deliver.assert_not_called()

    def test_answers_that_are_not_a_known_outcome_are_never_passed_on(self):
        client=self.client()
        for answer in (None,['ok'],{'code':'something_new'},{'code':None,'state':'awaiting_verification'}):
            with self.subTest(answer=answer):
                self.store.start_booking_verification.return_value=answer
                with self.assertRaises(StorageUnavailable):client.post('/api/booking-verification/start',json=self.body)
        self.wake.publish.assert_not_called();self.deliver.assert_not_called()
        self.store.start_booking_verification.return_value={'code':'please_wait'}
        response=client.post('/api/booking-verification/start',json=self.body)
        self.assertEqual((response.status_code,response.json(),response.headers['retry-after']),(429,{'code':'please_wait'},'60'))

    def test_verify_for_a_challenge_the_store_does_not_hold_is_refused_before_any_digest(self):
        client=self.client();self.store.booking_verification_metadata.return_value=None
        body=self.body|{'challenge_id':str(uuid4()),'generation':1,'code':'123456'}
        with self.assertRaises(AccessDenied):client.post('/api/booking-verification/verify',json=body)
        self.store.booking_verification_metadata.assert_called_once_with(self.context,booking_verification.UUID(body['challenge_id']),
                                                                         'visitor@example.com')
        self.assertEqual(self.keys.calls,[]);self.store.verify_booking_code.assert_not_called()


if __name__=='__main__':
    unittest.main()
