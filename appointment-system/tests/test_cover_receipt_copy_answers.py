"""The email-details route's remaining answers: lost access, a refusal that carries the copy state, and no wake-up.

When the database says the receipt no longer opens the booking, the visitor gets the same access refusal as any other
receipt failure; a definite refusal that carries the copy's state passes on only its safe projection, and a state
that does not project safely is reported as still pending; an accepted copy is answered the same way when the
installation has no wake-up publisher.
"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from . import test_receipt_copy_boundaries as base


class ReceiptCopyAnswers(TestCase):
    setUp=base.ReceiptCopyBoundaries.setUp
    tearDown=base.ReceiptCopyBoundaries.tearDown
    post=base.ReceiptCopyBoundaries.post

    def test_lost_access_reported_by_the_database_is_the_ordinary_receipt_refusal(self):
        self.store.request_receipt_copy.return_value={'code':'access_unavailable','private':'must not escape'}
        r=self.post();self.assertEqual(r.status_code,403);self.assertNotIn('private',r.text)
        self.wake.publish.assert_not_called()

    def test_a_refusal_carrying_the_copy_state_passes_only_its_safe_projection(self):
        state=base.copy_state(str(self.operation))
        self.store.request_receipt_copy.return_value={'code':'copy_cooldown','retry_after':90,'email_copy':state,'private':'x'}
        r=self.post();self.assertEqual((r.status_code,r.headers.get('Retry-After')),(429,'90'))
        self.assertEqual(r.json(),{'code':'copy_cooldown','email_copy':base.email_copy_view(state)})
        for broken in (state|{'target_hint':'visitor@example.test'},state|{'extra':'x'},None):
            with self.subTest(broken=str(broken)[:30]):
                self.store.request_receipt_copy.return_value={'code':'copy_pending','email_copy':broken}
                r=self.post();self.assertEqual((r.status_code,r.json()),(503,{'code':'request_pending'}))
                self.assertNotIn('visitor@example.test',r.text)
        self.wake.publish.assert_not_called()

    def test_an_accepted_copy_needs_no_wake_up_publisher(self):
        self.client.close()
        self.client=TestClient(create_application(self.store,self.settings,verified_client_address=lambda _:'127.0.0.1',
            projection_reader=self.reader,email_sender=Mock(),wake_publisher=None),base_url=self.settings.origin)
        accepted=deepcopy(self.store.request_receipt_copy.return_value)
        r=self.post();self.assertEqual(r.status_code,200)
        self.assertEqual(r.json(),{key:value for key,value in accepted.items() if key!='private'}|
                         {'email_copy':base.email_copy_view(accepted['email_copy'])})
        self.wake.publish.assert_not_called()
