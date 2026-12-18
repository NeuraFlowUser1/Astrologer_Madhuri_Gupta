"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §F4, §F2's HTTP refusal): paying her at the consultation
through the checkout route and the email words, in Python, all invented.

Chunk 03's ledger row P3 F4 (the email and checkout-route parts; the policy, facts and receipt parts are
`test_owed_p3_direct`) and F2's "its 409 through HTTP". The route runs over real HTTP with a strict store port, as
`test_checkout_verification_boundaries.test_clinic_commit_has_no_payment_call_and_survives_failed_wake` does for the
clinic; the emails are made by the real pack code from the converted clinic pack (`test_format3_words`' fixture).
Chunk 04 (RD-89, plan A2): the per-number limit and its `direct_limit_reached` are gone, so the route answers that word
as any unknown outcome (503, nothing passed on).
"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system import message_pack
from appointment_system.access import COOKIE_NAME
from appointment_system.application import create_application
from appointment_system.email_messages import render_message
from appointment_system.resend_email import EmailFailure
from appointment_system.secret_configuration import booking_settings
from tools.format3.convert import convert
from .test_application import Reader, environment
from .test_booking_request_v3 import v3
from .test_format3_words import END, NUMBER, START, case
from .test_owed_p3_direct import NOTE, direct

CLINIC_NOTE = {'en': 'Pay at the reception desk.'}


class DirectCheckoutRoute(TestCase):
    """F4: a committed direct booking answers its receipt with `checkout: null`, wakes the worker, and never touches
    an order or a payment account; a failed wake never turns the committed booking into an error."""

    def setUp(self):
        self.settings = booking_settings(environment())
        self.request_id, self.booking_id = uuid4(), uuid4()
        self.secret = self.settings.receipt_key.issue()
        # Chunk 03 (VP-5): `Store.payment_intake` left the engine (nothing read it), so the store has no such call to refuse.
        self.store = Mock(spec=['consume_limit', 'context_snapshot', 'reserve', 'receipt_snapshot', 'order_intent',
                                'claim_checkout_resume', 'observe_payment', 'save_provider_event'])
        self.store.consume_limit.return_value = {'allowed': True, 'retry_after': 0}
        self.row = direct() | dict(
            request_id=str(self.request_id), booking_id=str(self.booking_id), receipt_format='v1', receipt_key_id='current',
            receipt_digest=self.settings.receipt_key.digest(self.request_id, self.secret),
            receipt_expires_at='2026-10-20T00:00:00Z', receipt_revoked_at=None)
        self.store.receipt_snapshot.side_effect = lambda _: dict(server_now='2026-10-15T00:00:00Z', booking=deepcopy(self.row))
        self.store.reserve.return_value = {'code': 'reserved', 'booking_id': str(self.booking_id)}
        ready = patch('appointment_system.payment_readiness.ready_accounts', Mock(return_value=[]))
        self.ready = ready.start()
        self.addCleanup(ready.stop)
        # Chunk 03 (plan section 8.1): versions 1 and 2's one installation merchant (`expected_merchant`) left the engine,
        # so no route can ask it; the store's `expected_merchant` argument below still proves no account was asked for.
        self.wake = Mock(spec=['publish'])

    def post(self, client, body):
        context_id, token, digest = self.settings.context_key.issue()
        client.cookies.set(COOKIE_NAME, token)
        self.row['context_id'] = str(context_id)
        self.store.context_snapshot.return_value = dict(server_now='2026-10-15T00:00:00Z', context=dict(
            credential_digest=digest, credential_format='v1', credential_key_id='current', expires_at='2026-10-16T00:00:00Z'))
        return client.post('/api/checkout', json=body | {'request_id': str(self.request_id)},
                           headers={'origin': self.settings.origin, 'x-booking-receipt': self.secret})

    def client(self):
        return TestClient(create_application(self.store, self.settings, verified_client_address=lambda _: '127.0.0.1',
                                             projection_reader=Reader(True), payment_accounts=None, wake_publisher=self.wake),
                          base_url=self.settings.origin, raise_server_exceptions=False)

    def test_a_direct_booking_answers_its_receipt_and_no_checkout(self):
        for failing in (False, True):
            self.wake.reset_mock()
            self.wake.publish.side_effect = RuntimeError('Synthetic wake interruption') if failing else None
            for code in ('reserved', 'existing'):
                with self.subTest(code=code, failing_wake=failing), self.client() as client:
                    self.store.reserve.return_value['code'] = code
                    result = self.post(client, v3())
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertIsNone(result.json()['checkout'])
                    receipt = result.json()['receipt']
                    self.assertEqual((receipt['payment_method'], receipt['payment_state'], receipt['appointment_state']),
                                     ('direct', 'due_to_provider', 'confirmed'))
                    self.assertEqual((receipt['amount_due_paise'], receipt['captured_paise'], receipt['hold_expires_at']),
                                     (80000, 0, None))
                    self.assertEqual(result.headers['cache-control'], 'no-store')
            self.assertEqual(self.wake.publish.call_count, 2)
        # No account was asked for, and nothing about an order or a payment ran.
        self.assertEqual(self.store.reserve.call_args.kwargs['expected_merchant'], [])
        for name in ('order_intent', 'claim_checkout_resume', 'observe_payment', 'save_provider_event'):
            getattr(self.store, name).assert_not_called()

    def test_a_receipt_for_another_context_or_booking_is_refused(self):
        for key in ('context_id', 'booking_id'):
            with self.subTest(key=key), self.client() as client:
                self.store.receipt_snapshot.side_effect = lambda _, key=key: dict(
                    server_now='2026-10-15T00:00:00Z', booking=deepcopy(self.row) | {key: str(uuid4())})
                result = self.post(client, v3())
                self.assertNotEqual(result.status_code, 200)
                self.assertNotIn('due_to_provider', result.text)
        self.wake.publish.assert_not_called()

    def test_a_direct_booking_not_yet_confirmed_is_never_answered_as_booked(self):
        self.row.update(state='held')
        with self.client() as client:
            result = self.post(client, v3())
        # A direct booking is confirmed at once (051): a held one is contradictory facts, refused, never a receipt.
        self.assertGreaterEqual(result.status_code, 500)
        self.assertNotIn('receipt', result.text)
        self.wake.publish.assert_not_called()

    def test_the_per_number_limit_s_word_is_gone(self):
        # Chunk 04 (RD-89): no per-number limit, so `direct_limit_reached` is an unknown outcome, nothing of it passed on.
        self.store.reserve.return_value = {'code': 'direct_limit_reached', 'detail': 'private', 'bookings': 2}
        with self.client() as client:
            result = self.post(client, v3())
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()['code'], 'temporarily_unavailable')
        self.assertNotIn('direct_limit_reached', result.text)
        self.assertNotIn('private', result.text)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.store.receipt_snapshot.assert_not_called()
        self.wake.publish.assert_not_called()


def clinic_pack(note=None):
    """The converted clinic pack (its route is direct); with `note`, the direct fee forms carry her note."""
    fixture = case('clinic')
    made = convert(fixture['saved'], fixture['installation'], fixture['facts'], counts=fixture['counts'],
                   provider_login=fixture['provider_login'])
    pack = deepcopy(made.pack)
    if note is not None:
        pack['formats']['en']['forms'].update(note)
        pack['digest'] = message_pack.pack_digest(pack)
    return fixture, message_pack.parse(pack)


def facts(fixture, pay, note=CLINIC_NOTE):
    service = fixture['saved']['services'][0]
    snapshot = {'names': {'en': service['name']}, 'name': service['name'], 'provider_id': 'doctor-one',
                'duration_minutes': service['duration_minutes'], 'settings_version': 3}
    if pay == 'direct':
        snapshot['direct_note'] = note
    booking = {'service_snapshot': snapshot, 'starts_at': START, 'ends_at': END, 'practice_timezone': 'Asia/Kolkata',
               'amount_paise': service['pricing']['amount_paise'], 'booking_number': NUMBER, 'phone': '+919876543210',
               'email': 'customer@example.test', 'full_name': 'Synthetic Customer', 'payment_method': pay}
    return {'format': 3, 'booking': booking, 'contact': {}}


def email(pack, kind, state, data):
    states = message_pack.state_from_key(pack.kind(kind), state)
    values = message_pack.booking_values(pack, data, 'en', 'email', states, kind)
    made = message_pack.render_email(pack, pack.message(kind, 'email', 'en', states), 'en', values, states, kind_id=kind, facts=data)
    return values, made


class DirectEmails(TestCase):
    """F4's email part: the pack's direct state and her frozen note; nothing else changes and nothing names a
    payment detail; the format 1 and 2 renderer refuses a direct booking."""

    def test_the_visitor_and_her_emails_take_the_direct_state(self):
        fixture, pack = clinic_pack()
        for kind, direct_state, online_state in (('booking', 'direct', 'online'), ('cancelled', 'direct', 'online'),
                                                 ('moved', 'direct', 'online'), ('bookingTeacher', 'direct+email', 'email+online'),
                                                 ('cancelledTeacher', 'direct+email', 'email+online')):
            with self.subTest(kind=kind):
                data = facts(fixture, 'direct')
                if kind in ('moved',):
                    data['previous'] = {'starts_at': START, 'ends_at': END}
                _, paid_her = email(pack, kind, direct_state, data)
                _, online = email(pack, kind, online_state, facts(fixture, 'online') | ({'previous': data['previous']}
                                                                                         if 'previous' in data else {}))
                self.assertNotEqual(paid_her['text'], online['text'])
                self.assertIn('No online payment', paid_her['text'])
                self.assertNotIn('No online payment', online['text'])
                self.assertNotIn('{', paid_her['text'])

    def test_her_note_fills_the_direct_fee_forms_only(self):
        fixture, pack = clinic_pack({'feeDirect': '{amount}', 'feeLineDirect': '{amount}. {directNote}', 'feeHerDirect': '{amount}'})
        values, _ = email(pack, 'booking', 'direct', facts(fixture, 'direct'))
        self.assertEqual(values['directNote'], CLINIC_NOTE['en'])
        self.assertEqual(values['feeLine'], values['total'] + '. ' + CLINIC_NOTE['en'])
        online, _ = email(pack, 'booking', 'online', facts(fixture, 'online'))
        self.assertEqual(online['directNote'], '')
        self.assertNotIn(CLINIC_NOTE['en'], online['feeLine'])

    def test_no_email_carries_a_payment_detail(self):
        fixture, pack = clinic_pack({'feeDirect': '{amount}', 'feeLineDirect': '{amount}. {directNote}', 'feeHerDirect': '{amount}'})
        for kind, state in (('booking', 'direct'), ('bookingTeacher', 'direct+email'), ('cancelled', 'direct')):
            with self.subTest(kind=kind):
                _, made = email(pack, kind, state, facts(fixture, 'direct'))
                for text in (made['text'], made['html'], made['subject']):
                    for word in ('UPI', 'upi', 'IFSC', 'account number', 'QR'):
                        self.assertNotIn(word, text)

    def test_the_older_renderer_refuses_a_direct_booking(self):
        job = {'id': str(uuid4()), 'kind': 'booking_ack', 'recipient_role': 'customer', 'destination': 'customer@example.test',
               'payload': {'reference': str(uuid4()), 'service': 'Synthetic consultation', 'starts_at': START, 'ends_at': END,
                           'amount_paise': 80000, 'currency': 'INR', 'practice_timezone': 'Asia/Kolkata', 'meeting': 'google_meet',
                           'facts_version': 2, 'payment_method': 'direct', 'location': None, 'amount_due_paise': 80000,
                           'display_duration': True, 'resource_id': 'asha', 'resource_name': 'Asha ji'}}
        for payload in (job['payload'], job['payload'] | {'payment_method': 'at_clinic', 'direct_note': NOTE},
                        {k: v for k, v in job['payload'].items() if k not in ('facts_version', 'location', 'amount_due_paise',
                                                                               'display_duration', 'resource_id', 'resource_name')}):
            with self.subTest(method=payload['payment_method'], note='direct_note' in payload), self.assertRaises(EmailFailure) as caught:
                render_message(job | {'payload': payload})
            self.assertEqual(caught.exception.args[0] if caught.exception.args else None, 'email_message_invalid')


if __name__ == '__main__':
    import unittest
    unittest.main()
