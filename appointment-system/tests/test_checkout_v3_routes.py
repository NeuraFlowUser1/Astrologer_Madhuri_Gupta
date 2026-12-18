"""Format-3 checkout over real HTTP with a stub store: answers, merchant rule, context."""
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.secret_configuration import booking_settings
from .test_application import environment, PublicStore, Reader
from .test_booking_request_v3 import BASE, GOLDEN, PROMISE, v3

DIGEST = 'c' * 64
CURRENT = {'provider_id': 'sudha', 'service_id': 'sudha-kundli', 'payment': 'online', 'amount_paise': 70000,
           'maximum_questions': 1, 'pricing_kind': 'fixed', 'duration_minutes': 45,
           'cancellation': {'rule': 'talk', 'hours': None}}
READY = {'provider_id': 'sudha', 'merchant_id': 'SyntheticMerchant', 'mode': 'test', 'credential_version': 'fixture'}


class CheckoutStore(PublicStore):
    def __init__(self):
        super().__init__()
        self.answer = {'code': 'option_unavailable'}
        self.reserved = []
        self.offered = None

    def reserve(self, context_id, draft, secret, key, expected_merchant=None, *, verification_keys=None):
        self.reserved.append((str(context_id), draft, expected_merchant))
        return self.answer

    def available_times(self, service_id, day, questions=1):
        self.calls.append(('available', service_id, day.isoformat(), questions))
        return self.offered


class FormatThreeRoutes(TestCase):
    def setUp(self):
        self.settings = booking_settings(environment())
        self.store = CheckoutStore()
        app = create_application(self.store, self.settings, verified_client_address=lambda request: '127.0.0.1',
                                 projection_reader=Reader(True))
        self.client = TestClient(app, base_url=installation()['origin'], raise_server_exceptions=False)
        self.headers = {'Origin': installation()['origin'], 'x-booking-receipt': self.settings.receipt_key.issue()}
        # Format 3 (050, C5): a promise request reserves against every provider's ready record, never the one merchant.
        ready = patch('appointment_system.payment_readiness.ready_accounts', Mock(return_value=[READY]))
        self.ready = ready.start()
        self.addCleanup(ready.stop)

    def checkout(self, body):
        created = self.client.post('/api/checkout-context', json={}, headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        return self.client.post('/api/checkout', json=body | {'request_id': str(uuid4())}, headers=self.headers)

    def test_a_changed_promise_answers_409_with_only_the_current_promise_and_its_digest(self):
        self.store.answer = {'code': 'promise_changed', 'promise': CURRENT, 'promise_digest': DIGEST,
                             'booking_id': 'private', 'settings': {'private': True}}
        response = self.checkout(v3())
        self.assertEqual(response.status_code, 409, response.text)
        answer = response.json()
        self.assertEqual(set(answer), {'code', 'message', 'promise', 'promise_digest'})
        self.assertEqual((answer['code'], answer['promise'], answer['promise_digest']), ('promise_changed', CURRENT, DIGEST))
        self.assertNotIn('private', response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        context, draft, expected = self.store.reserved[0]
        self.assertEqual((draft.promise, draft.booking_for, draft.quote_version), (PROMISE, 'self', None))

    def test_a_promise_answer_without_its_object_or_hash_is_never_passed_on(self):
        for broken in ({}, {'promise': CURRENT}, {'promise_digest': DIGEST}, {'promise': None, 'promise_digest': DIGEST},
                       {'promise': 'text', 'promise_digest': DIGEST}, {'promise': CURRENT, 'promise_digest': 'C' * 64},
                       {'promise': CURRENT, 'promise_digest': 'c' * 63}, {'promise': CURRENT, 'promise_digest': 7}):
            with self.subTest(broken=broken):
                self.store.answer = {'code': 'promise_changed'} | broken
                response = self.checkout(v3())
                self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))
                self.assertNotIn('promise', response.json())

    def test_an_option_switched_off_answers_409_without_database_details(self):
        self.store.answer = {'code': 'option_unavailable', 'promise': CURRENT, 'detail': 'private'}
        response = self.checkout(v3(booking_for='other', declaration=True))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(set(response.json()), {'code', 'message'})
        self.assertEqual(response.json()['code'], 'option_unavailable')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(self.store.reserved[0][1].declaration, True)

    def test_v3_requests_use_every_ready_record_and_older_shapes_none(self):
        # Changed behaviour (050, C5): a format 3 promise request is checked against every provider's ready record.
        # Chunk 03 (plan section 8.1): the installation's one merchant left with versions 1 and 2; a request in their
        # shape (a page opened before the move) reserves against none, and the database answers it (`existing` for
        # its committed admission, `upgrade_required` otherwise, 065).
        self.checkout(v3())
        self.ready.assert_called_once()
        self.assertEqual(self.store.reserved[-1][2], [READY])
        for body in (GOLDEN['v2_online'][0], GOLDEN['v1_legacy'][0], GOLDEN['quote_v3_no_email'][0]):
            with self.subTest(body=body.get('payment_method') or body['normalization_version']):
                self.ready.reset_mock()
                self.checkout(body)
                self.ready.assert_not_called()
                self.assertIsNone(self.store.reserved[-1][2])

    def test_the_chosen_meeting_kind_reaches_the_store_and_its_refusals_answer_plainly(self):
        # Chunk 02 (G1): the body's `meeting`; the database judges it (gains section 2).
        self.store.answer = {'code': 'option_unavailable'}
        self.checkout(v3(meeting='phone'))
        self.assertEqual(self.store.reserved[-1][1].meeting, 'phone')
        for code, status in (('meeting_required', 422), ('invalid_request', 422), ('meeting_unavailable', 409)):
            with self.subTest(code=code):
                self.store.answer = {'code': code, 'detail': 'private'}
                response = self.checkout(v3(meeting='google_meet'))
                self.assertEqual((response.status_code, response.json()['code']), (status, code))
                self.assertEqual(set(response.json()), {'code', 'message'})
                self.assertNotIn('private', response.text)
        before = len(self.store.reserved)
        for kind in ('internal', 'video', 3, 'Phone'):
            with self.subTest(kind=kind):
                response = self.checkout(v3(meeting=kind))
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'))
        self.assertEqual(len(self.store.reserved), before)

    def test_a_malformed_v3_request_never_reaches_the_store(self):
        for body in (v3(payment_method='online'), v3(quote_version=BASE['quote_version']), v3(booking_for='other'),
                     v3(normalization_version=2, email='asha@example.in'), v3(declaration=True)):
            with self.subTest(body=body):
                response = self.checkout(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'))
        self.assertEqual(self.store.reserved, [])
        self.ready.assert_not_called()

    def test_the_context_route_asks_only_whether_browsing_is_open(self):
        self.store.public_policy = Mock(side_effect=AssertionError('the document is never read'))
        self.assertEqual(self.client.post('/api/checkout-context', json={}, headers=self.headers).status_code, 200)
        self.store.booking_browsing_open = lambda: False
        response = self.client.post('/api/checkout-context', json={}, headers=self.headers)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'booking_unavailable'))
        self.store.booking_browsing_open = Mock(side_effect=StorageUnavailable('private'))
        response = self.client.post('/api/checkout-context', json={}, headers=self.headers)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))
        self.assertNotIn('private', response.text)
        self.store.public_policy.assert_not_called()
        self.assertEqual(len(self.store.contexts), 1)

    def test_v3_availability_passes_through_and_is_never_cached(self):
        self.store.offered = {'settings_version': 3, 'promise': DIGEST, 'date': '2026-12-01',
                              'server_now': '2026-11-30T10:00:00Z',
                              'service': {'id': 'sudha-kundli', 'provider_id': 'sudha', 'duration_minutes': 45,
                                          'questions': 1, 'amount_paise': 70000, 'timezone': 'Asia/Kolkata'},
                              'slots': [{'starts_at': '2026-12-01T05:00:00Z', 'ends_at': '2026-12-01T05:45:00Z'}]}
        response = self.client.get('/api/availability', params={'service_id': 'sudha-kundli', 'day': '2026-12-01'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), self.store.offered)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertIn(('available', 'sudha-kundli', '2026-12-01', 1), self.store.calls)
        for answer, status in (({'code': 'service_unavailable'}, 422), ({'code': 'booking_disabled'}, 503), (None, 503)):
            with self.subTest(answer=answer):
                self.store.offered = answer
                response = self.client.get('/api/availability', params={'service_id': 'sudha-kundli', 'day': '2026-12-01'})
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers['cache-control'], 'no-store')
