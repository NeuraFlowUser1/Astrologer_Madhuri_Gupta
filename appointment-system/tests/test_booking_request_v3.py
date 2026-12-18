"""Format-3 booking requests: the promise contract, and unchanged v1/v2 fingerprints.

The golden values were computed with the code of `abs-2.0` at `338d832`, before
format 3 checkout existed (evidence notes of 14 November 2026). They prove that a
v1 or v2 retry still binds to exactly the hash it was first admitted with.
"""
from unittest import TestCase
from uuid import uuid4

from pydantic import ValidationError

from appointment_system.models import BookingInput, BookingRequest
from appointment_system.secret_configuration import booking_settings
from appointment_system.security import request_fingerprint
from appointment_system.storage import Store
from .test_application import environment

PROMISE = 'b' * 64
QUOTE = 'a' * 64
SECRET = 'r1.current.' + 'A' * 43
CONTEXT = '5b0f6a9e-1111-4222-8333-944455556666'
BASE = {'request_id': '6f1c2b0e-3d4a-4c5b-9e8f-0a1b2c3d4e5f', 'full_name': 'Asha Verma', 'phone': '+919876543210',
        'service_id': 'kundli-reading', 'quote_version': QUOTE, 'starts_at': '2026-12-01T10:30:00+05:30', 'questions': 1,
        'birth_date': '1990-04-15', 'birth_time': '06:45', 'birth_place': 'Varanasi', 'notes': 'First consultation.'}
GOLDEN = {
    'v2_online': (dict(BASE, email='Asha.Verma@Example.in', normalization_version=2, payment_method='online'),
                  'e1695f43af48b82b987462dce7ad0e420069aede01f8d5bba9c01bfab2d1f5b9'),
    'v1_legacy': (dict(BASE, email='Asha.Verma@Example.in', normalization_version=1),
                  'cd30bf4364cbb80acaffee9258fe6779b20683d95ff4f2b10d7753b8c8481795'),
    'quote_v3_no_email': (dict(BASE, normalization_version=3),
                          '21ac3f15764faf9a8bcab1464f63d5ae2a5ea43915c9cb565ca1958c8f2fb44d'),
}


def v3(**changes):
    # A format 3 page names its language (052/054 request model; chunk 02's net repair, changed behaviour).
    body = {key: value for key, value in BASE.items() if key != 'quote_version'}
    return body | {'normalization_version': 3, 'promise': PROMISE, 'booking_for': 'self', 'language': 'hi'} | changes


def reserved(draft):
    """Run the real `Store.reserve` with a recording database port."""
    store, seen = Store.__new__(Store), []
    def call(statement, parameters=(), **kwargs):
        seen.append((statement, parameters))
        return 'pending' if 'admit_checkout' in statement else {'code': 'reserved', 'booking_id': 'synthetic'}
    store._call = call
    keys = booking_settings(environment()).receipt_key
    result = store.reserve(CONTEXT, draft, SECRET, keys, expected_merchant={'merchant_id': 'synthetic'})
    return result, seen


class PromiseContract(TestCase):
    def test_a_v3_request_for_self_or_for_someone_else_is_accepted(self):
        mine = BookingRequest.model_validate(v3())
        self.assertEqual((mine.promise, mine.booking_for, mine.declaration, mine.quote_version), (PROMISE, 'self', None, None))
        theirs = BookingRequest.model_validate(v3(booking_for='other', declaration=True))
        self.assertEqual((theirs.booking_for, theirs.declaration), ('other', True))
        self.assertIsNone(BookingRequest.model_validate(v3(email='')).email)
        self.assertEqual(BookingRequest.model_validate(v3(email='Asha@Example.in')).email, 'Asha@example.in')

    def test_exactly_one_of_quote_and_promise(self):
        for body in (v3(quote_version=QUOTE), {key: value for key, value in v3().items() if key != 'promise'},
                     v3(promise=None)):
            with self.subTest(body=sorted(body)), self.assertRaises(ValidationError):
                BookingRequest.model_validate(body)

    def test_a_promise_needs_version_3_and_no_payment_method(self):
        for changes in ({'normalization_version': 2, 'email': 'a@example.in'},
                        {'normalization_version': 1, 'email': 'a@example.in'},
                        {'payment_method': 'online'}, {'payment_method': 'at_clinic'}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v3(**changes))

    def test_who_the_consultation_is_for_and_the_permission_tick(self):
        for changes in ({'booking_for': None}, {'booking_for': 'someone'}, {'booking_for': 'Self'},
                        {'booking_for': 'other'}, {'booking_for': 'other', 'declaration': None},
                        {'booking_for': 'self', 'declaration': True}, {'booking_for': 'other', 'declaration': False},
                        {'booking_for': 'other', 'declaration': 1}, {'booking_for': 'other', 'declaration': 1.0},
                        {'booking_for': 'other', 'declaration': 'true'}, {'booking_for': 'other', 'declaration': []}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v3(**changes))
        body = v3()
        body.pop('booking_for')
        with self.assertRaises(ValidationError):
            BookingRequest.model_validate(body)

    def test_the_promise_is_a_lowercase_64_hex_hash(self):
        for value in ('B' * 64, 'b' * 63, 'b' * 65, 'g' * 64, '', 7):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v3(promise=value))

    def test_quote_requests_take_no_v3_options(self):
        v2 = GOLDEN['v2_online'][0]
        for changes in ({'booking_for': 'self'}, {'booking_for': 'other'}, {'declaration': True},
                        {'booking_for': 'other', 'declaration': True}, {'quote_version': 'A' * 64}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v2 | changes)
        self.assertEqual(BookingRequest.model_validate(v2 | {'booking_for': None, 'declaration': None}).quote_version, QUOTE)

    def test_existing_rules_still_hold_for_v3(self):
        for changes in ({'verification_grant': 'grant'}, {'unknown': 1}, {'questions': '2'}, {'normalization_version': '3'},
                        {'starts_at': '2026-12-01T10:30:00'}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v3(**changes))

    def test_booking_input_still_requires_its_quote(self):
        body = {key: value for key, value in BASE.items() if key != 'quote_version'} | {'email': 'a@example.in'}
        with self.assertRaises(ValidationError):
            BookingInput.model_validate(body)
        self.assertEqual(BookingInput.model_validate(body | {'quote_version': QUOTE}).quote_version, QUOTE)


class Fingerprints(TestCase):
    def test_v1_and_v2_fingerprints_are_byte_identical_to_the_golden_values(self):
        for name, (draft, golden) in GOLDEN.items():
            with self.subTest(name=name):
                result, seen = reserved(draft)
                self.assertEqual(result, {'code': 'reserved', 'booking_id': 'synthetic'})
                admission, reservation = seen
                self.assertIn('admit_checkout', admission[0])
                self.assertEqual(admission[1][3], golden)
                payload = reservation[1][4].obj
                self.assertEqual(request_fingerprint(payload), golden)
                for absent in ('promise', 'booking_for', 'declaration'):
                    self.assertNotIn(absent, payload)
                self.assertEqual(payload['quote_version'], QUOTE)
                self.assertEqual(reservation[1][5].obj, {'merchant_id': 'synthetic'})

    def test_a_v3_payload_carries_the_promise_and_only_the_options_it_uses(self):
        _, seen = reserved(v3())
        payload = seen[1][1][4].obj
        self.assertEqual((payload['promise'], payload['booking_for'], payload['normalization_version']), (PROMISE, 'self', 3))
        for absent in ('quote_version', 'payment_method', 'declaration'):
            self.assertNotIn(absent, payload)
        self.assertIsNone(payload['email'])
        self.assertEqual(seen[0][1][3], request_fingerprint(payload))
        _, seen = reserved(v3(booking_for='other', declaration=True))
        other = seen[1][1][4].obj
        self.assertEqual((other['booking_for'], other['declaration']), ('other', True))
        self.assertNotEqual(seen[0][1][3], request_fingerprint(payload))

    def test_a_refused_admission_never_reaches_the_reservation(self):
        store, seen = Store.__new__(Store), []
        store._call = lambda statement, parameters=(), **kwargs: seen.append(statement) or 'rate_limited'
        result = store.reserve(CONTEXT, v3(request_id=str(uuid4())), SECRET, booking_settings(environment()).receipt_key)
        self.assertEqual((result, len(seen)), ({'code': 'rate_limited'}, 1))

    def test_the_browsing_check_is_one_boolean_entry_call(self):
        store, seen = Store.__new__(Store), []
        store._call = lambda statement, parameters=(), **kwargs: seen.append((statement, parameters)) or True
        self.assertIs(store.booking_browsing_open(), True)
        self.assertEqual(seen, [('SELECT appointment_system.booking_browsing_open()', ())])
