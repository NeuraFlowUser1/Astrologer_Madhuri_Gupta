"""Owed by P4 O5, review (b) M1, M3 and M6 (chunk 03, lane T2), in Python; the database half of M1 is
`test_sql_owed_reserve_retry`. All invented.

M1: Turnstile's verdict is added after the request's fingerprint, so a retry with another verdict, or none, keeps the
same fingerprint and the visitor's token never reaches the database. M3: a direct request's phone grant reaches the
database only as its keyed digest bound to the context (`grant_digest`); without the keys nothing reaches the database
and the answer is "unavailable" (503); `create_application` hands the keys to checkout. M6: `/api/phone-code` is
counted as verification in the request budget.
"""
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from appointment_system import checkout
from appointment_system.application import create_application
from appointment_system.connection import StorageUnavailable
from appointment_system.request_budget import operation_kind
from appointment_system.secret_configuration import booking_settings
from appointment_system.security import request_fingerprint
from appointment_system.storage import Store
from .test_application import Reader, environment
from .test_booking_request_v3 import CONTEXT, SECRET, v3
from .test_owed_p4_phone_code import keys

GRANT = 'ab' * 32


def reserve(draft, **options):
    """The real `Store.reserve` over a recording database port."""
    store, seen = Store.__new__(Store), []

    def call(statement, parameters=(), **_):
        seen.append((statement, parameters))
        return 'pending' if 'admit_checkout' in statement else {'code': 'reserved', 'booking_id': 'synthetic'}
    store._call = call
    receipt = booking_settings(environment()).receipt_key
    return store.reserve(CONTEXT, draft, SECRET, receipt, expected_merchant=None, **options), seen


def sent(seen):
    """(the fingerprint admitted, the payload reserved) of one recorded reserve."""
    (admit, admitted), (statement, parameters) = seen
    assert 'admit_checkout' in admit and 'reserve_configured_checkout' in statement
    assert admitted[3] == parameters[3]
    return admitted[3], parameters[4].obj


class TurnstileOutsideTheFingerprint(TestCase):
    def test_every_verdict_and_none_share_one_fingerprint_and_the_token_never_reaches_sql(self):
        request = str(uuid4())
        draft = v3(request_id=request, turnstile_token='visitor-token-1')
        found = {}
        for verdict in (None, 'verified', 'unavailable'):
            answer, seen = reserve(draft, turnstile=verdict)
            self.assertEqual(answer, {'code': 'reserved', 'booking_id': 'synthetic'})
            fingerprint, payload = sent(seen)
            found[verdict] = fingerprint
            self.assertNotIn('turnstile_token', payload)
            self.assertNotIn('visitor-token-1', repr(seen))
            if verdict is None:
                self.assertNotIn('turnstile', payload)
            else:
                self.assertEqual(payload['turnstile'], verdict)
                # The fingerprint is the payload's without the verdict.
                self.assertEqual(fingerprint, request_fingerprint({key: value for key, value in payload.items() if key != 'turnstile'}))
        self.assertEqual(len(set(found.values())), 1, found)
        # The same request without a token at all is the same request.
        self.assertEqual(sent(reserve(v3(request_id=request), turnstile='verified')[1])[0], found[None])

    def test_a_verdict_the_code_does_not_know_never_reaches_sql(self):
        for verdict in ('refused', 'VERIFIED', ''):
            with self.subTest(verdict=verdict), self.assertRaises(ValueError):
                reserve(v3(), turnstile=verdict)


class GrantAsAKeyedDigest(TestCase):
    def test_the_grant_reaches_sql_only_as_its_digest_bound_to_the_context(self):
        ring = keys()
        answer, seen = reserve(v3(phone_grant=GRANT), phone_code_keys=ring)
        self.assertEqual(answer['code'], 'reserved')
        fingerprint, payload = sent(seen)
        self.assertEqual(payload['phone_grant'], ring.grant_digest(CONTEXT, GRANT))
        self.assertNotEqual(payload['phone_grant'], GRANT)
        self.assertNotIn(GRANT, repr(seen))
        self.assertEqual(fingerprint, request_fingerprint(payload))

    def test_without_the_keys_nothing_reaches_sql(self):
        store = Store.__new__(Store)
        store._call = lambda *_, **__: self.fail('nothing may reach the database')
        with self.assertRaises(StorageUnavailable):
            store.reserve(CONTEXT, v3(phone_grant=GRANT), SECRET, booking_settings(environment()).receipt_key)

    def test_a_request_without_a_grant_needs_no_keys(self):
        _, seen = reserve(v3())
        self.assertNotIn('phone_grant', sent(seen)[1])

    def test_the_application_hands_its_keys_to_checkout(self):
        ring = keys()
        # `create_application` imports the routes from `checkout` when it runs.
        with patch.object(checkout, 'add_checkout_routes', wraps=checkout.add_checkout_routes) as added:
            create_application(object(), booking_settings(environment()), verified_client_address=lambda _: '203.0.113.9',
                               projection_reader=Reader(True), phone_code_keys=ring)
        self.assertTrue(added.called)
        self.assertIs(added.call_args.kwargs['phone_code_keys'], ring)


class PhoneCodeBudget(TestCase):
    def test_the_phone_code_routes_are_verification(self):
        for path in ('/api/phone-code', '/api/phone-code/start', '/api/phone-code/resend', '/api/phone-code/check'):
            self.assertEqual(operation_kind(path), 'verification', path)
        self.assertEqual(operation_kind('/api/phone'), 'site')
