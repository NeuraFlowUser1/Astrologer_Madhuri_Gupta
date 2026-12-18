"""Tests owed by P4 J4, J6 (its Python half), J7 and O6 (its Python half) (chunk 03, lane T2). No database.

J4: `checkout.py`'s answer map over real HTTP: every code the database may answer has its own status and message,
`phone_code_required` and `turnstile_required` 409, `turnstile_unavailable` 503; nothing
else of the database's answer passes through; an unknown code is `StorageUnavailable` (503). Chunk 04: the per-number
limit's `direct_limit_reached` is gone (RD-89, so it is an unknown code now), and `payment_choice_required` (RD-88) and
`guardian_required` (RD-79) are 422. J7: the contact
correction's request model (`contact_correction.SupportChange`). J6: a direct booking's correction needs no payment id,
an online one keeps its rule (the plug's owner and provider paths are `test_plug_actions` / `test_plug_staff_own`'s).
O6: `appointment_facts.RECEIPT_NUMBER` past 9999 and the 17-character receipt through a pack's `receipt` gap. The SQL
halves are `test_sql_owed_*`'s.
"""
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from appointment_system import appointment_facts as af, message_pack as mp
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.contact_correction import SupportChange
from appointment_system.secret_configuration import booking_settings
from . import owed_message_pack as packs
from . import test_checkout_v3_routes as routes
from .owed_facts import seller
from .test_application import environment
from .test_booking_request_v3 import v3

# The statuses the visitor's page reads (contract: 422 her input, 503 try later, 429 wait, 409 everything else).
STATUS = {'payment_not_configured': 503, 'upgrade_required': 409, 'payment_method_unavailable': 409,
          'request_conflict': 409, 'request_rejected': 409, 'checkout_in_progress': 409, 'intake_closed': 409,
          'quote_changed': 409, 'option_unavailable': 409, 'verification_required': 409, 'invalid_details': 422,
          'preparation_required': 422, 'service_unavailable': 409, 'invalid_time': 409, 'time_unavailable': 409,
          'context_expired': 409, 'rate_limited': 429, 'phone_code_required': 409,
          'turnstile_required': 409, 'turnstile_unavailable': 503, 'meeting_required': 422,
          'meeting_unavailable': 409, 'invalid_request': 422,
          # Chunk 04: the route when both are offered (A1, RD-88) and a child's booking (B4, RD-79).
          'payment_choice_required': 422, 'guardian_required': 422}
WORDS = {'phone_code_required': 'Please confirm your mobile number with the code we send you.',
         'turnstile_required': 'Please complete the check on this page and try again.',
         'turnstile_unavailable': 'We could not complete the check just now. Please try again shortly.',
         'payment_choice_required': 'Choose how you want to pay.',
         'guardian_required': 'A parent or guardian must book for a child and agree.'}


class AnyStore(routes.CheckoutStore):
    """`reserve` as `storage.Store.reserve` is called for a format 3 request (the code's and Turnstile's keywords)."""

    def reserve(self, context_id, draft, secret, key, expected_merchant=None, **keys):
        self.reserved.append((str(context_id), draft, expected_merchant, keys))
        return self.answer


class AnswerMap(unittest.TestCase):
    def setUp(self):
        self.settings = booking_settings(environment())
        self.store = AnyStore()
        app = create_application(self.store, self.settings, verified_client_address=lambda request: '127.0.0.1',
                                 projection_reader=routes.Reader(True))
        self.client = TestClient(app, base_url=installation()['origin'], raise_server_exceptions=False)
        self.headers = {'Origin': installation()['origin'], 'x-booking-receipt': self.settings.receipt_key.issue()}
        # Chunk 03 (plan section 8.1): versions 1 and 2's one installation merchant (`expected_merchant`) left the engine;
        # a format 3 checkout reads only her ready accounts.
        patcher = patch('appointment_system.payment_readiness.ready_accounts', Mock(return_value=[routes.READY]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def checkout(self, body):
        created = self.client.post('/api/checkout-context', json={}, headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        return self.client.post('/api/checkout', json=body | {'request_id': str(uuid4())}, headers=self.headers)

    def test_every_refusal_has_its_status_and_its_words_and_nothing_else(self):
        for code, status in STATUS.items():
            if code == 'payment_not_configured':
                continue  # its own test (the missing-keys mark); the status is checked there
            with self.subTest(code=code):
                self.store.answer = {'code': code, 'booking_id': 'private-id', 'phone': '+919876543210', 'grant': 'g' * 64}
                response = self.checkout(v3())
                self.assertEqual(response.status_code, status, response.text)
                answer = response.json()
                self.assertEqual(set(answer), {'code', 'message'})
                self.assertEqual(answer['code'], code)
                self.assertTrue(answer['message'].endswith('.'))
                for private in ('private-id', '+919876543210', 'g' * 64):
                    self.assertNotIn(private, response.text)
                if code in WORDS:
                    self.assertEqual(answer['message'], WORDS[code])

    def test_the_code_s_and_turnstile_s_three_answers(self):
        # Chunk 04 (RD-89): the fourth, the per-number limit's `direct_limit_reached`, is gone (`test_an_unknown_...`).
        for code, status in (('phone_code_required', 409), ('turnstile_required', 409), ('turnstile_unavailable', 503)):
            self.store.answer = {'code': code}
            response = self.checkout(v3())
            self.assertEqual((response.status_code, response.json()['code']), (status, code))

    def test_an_unknown_or_missing_code_is_never_passed_on(self):
        # Chunk 04 (RD-89): `direct_limit_reached` is no longer a code of the checkout.
        for answer in ({'code': 'phone_code_wrong'}, {'code': 'turnstile'}, {'code': None}, {}, {'code': 7},
                       {'code': 'direct_limit_reached'}):
            with self.subTest(answer=answer):
                self.store.answer = answer
                response = self.checkout(v3())
                self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))
                self.assertNotIn('phone_code_wrong', response.text)


class Correction(unittest.TestCase):
    """J7: the contact correction's request model. Its email is pydantic's `EmailStr`, which refuses reserved names,
    so these bodies use example.com (RD-62's exception)."""

    def body(self, **changes):
        value = {'operation_id': str(uuid4()), 'reference': str(uuid4()), 'expected_revision': 1,
                 'action': 'contact_correction', 'reason': 'Corrected after a call', 'verification_confirmed': True,
                 'verified_payment_id': 'pay_Synthetic1', 'email': 'visitor@example.com', 'phone': '+91 98765 43210'}
        value.update(changes)
        return {key: item for key, item in value.items() if item is not ...}

    def refused(self, **changes):
        with self.assertRaises(ValidationError):
            SupportChange.model_validate(self.body(**changes))

    def test_a_correction(self):
        change = SupportChange.model_validate(self.body())
        self.assertEqual((change.phone, change.email, change.verified_payment_id), ('+919876543210', 'visitor@example.com',
                                                                                    'pay_Synthetic1'))
        self.assertEqual(change.reason, 'Corrected after a call')

    def test_j6_a_direct_booking_names_no_payment_and_its_email_may_be_left_out(self):
        for changes in ({'verified_payment_id': ...}, {'verified_payment_id': None}, {'email': ...}, {'email': None}):
            with self.subTest(changes=changes):
                change = SupportChange.model_validate(self.body(**changes))
                self.assertEqual(change.phone, '+919876543210')

    def test_refusals(self):
        for changes in ({'verification_confirmed': False}, {'verification_confirmed': 1}, {'verification_confirmed': 'true'},
                        {'verification_confirmed': ...}, {'phone': ...}, {'phone': None}, {'phone': ''},
                        {'phone': '9876543210'}, {'phone': '+999123456789'}, {'phone': '+911123456789'},
                        {'phone': '+919876543210 ext. 4'}, {'phone': '+' + '9' * 32},
                        {'verified_payment_id': 'pay_'}, {'verified_payment_id': 'order_Synthetic1'},
                        {'verified_payment_id': 'pay_' + 'a' * 65}, {'verified_payment_id': 'pay_a-b'},
                        {'email': 'not an address'}, {'email': 'a' * 250 + '@example.com'}, {'email': 'visitor@example.test'},
                        {'expected_revision': 0}, {'expected_revision': 2147483647}, {'expected_revision': '1'},
                        {'expected_revision': 1.0}, {'action': 'contact_change'}, {'reason': 'x'},
                        {'reason': 'two\nlines'}, {'reason': 'x' * 501}, {'reference': 'BK-1'}, {'operation_id': 'x'},
                        {'extra': 1}):
            with self.subTest(changes=changes):
                self.refused(**changes)

    def test_the_reason_is_trimmed_and_the_payment_id_s_alphabet(self):
        change = SupportChange.model_validate(self.body(reason='  Corrected  ', verified_payment_id='pay_' + 'Ab9' * 21 + 'Z'))
        self.assertEqual(change.reason, 'Corrected')
        self.assertEqual(len(change.verified_payment_id), 68)


def facts_row(receipt, **changes):
    row = {'booking_number': '48271953', 'receipt_number': receipt, 'seller': seller(), 'payment_method': 'online',
           'payment_state': 'paid', 'service_id': 'first-consultation', 'paid_at': '2026-12-10T10:00:00+05:30',
           'payment_reference': 'pay_Synthetic1', 'cancelled_at': None, 'state': 'confirmed'}
    row.update(changes)
    return row


class Receipts(unittest.TestCase):
    """O6 (review (b) M4/S1): 052's pattern, read back by Python."""

    def test_numbers_past_9999(self):
        for receipt in ('AS/26-27/0001', 'AS/26-27/0999', 'AS/26-27/9999', 'AS/26-27/10000', 'AS/26-27/99999',
                        'AS/26-27/100000', 'AS/26-27/999999'):
            with self.subTest(receipt=receipt):
                self.assertEqual(af.booking_facts(facts_row(receipt))['receipt_number'], receipt)
        longest = 'ABCD/26-27/999999'
        self.assertEqual(len(longest), 17)
        self.assertEqual(af.booking_facts(facts_row(longest, seller=seller(receipt_prefix='ABCD')))['receipt_number'], longest)

    def test_refused_receipts(self):
        for receipt in ('AS/26-27/1', 'AS/26-27/001', 'AS/26-27/01000', 'AS/26-27/00001', 'AS/26-27/1000000',
                        'AS/26-27/0000000', 'AS/2026-27/0001', 'AS/26-27/0001\n', 'as/26-27/0001', 'ABCDE/26-27/0001',
                        'AS/26-27/１２３４', 7, ''):
            with self.subTest(receipt=receipt):
                with self.assertRaises(ValueError):
                    af.booking_facts(facts_row(receipt))
        with self.assertRaises(ValueError):  # another prefix than hers
            af.booking_facts(facts_row('BS/26-27/10000'))
        with self.assertRaises(ValueError):  # never a direct booking's
            af.booking_facts(facts_row('AS/26-27/10000', payment_method='direct', payment_state='due_to_provider',
                                       paid_at=None, payment_reference=None))

    def test_the_17_character_receipt_fits_the_pack_s_gap_whole(self):
        pack = mp.parse(packs.build())
        self.assertEqual(pack.vars['receipt'].len, 17)
        longest = 'ABCD/26-27/999999'
        for channel in ('wa', 'sms', 'other'):
            self.assertEqual(mp.prep(pack, {'receipt': longest}, channel, 'en', {})['receipt'], longest)
        # One more character would be cut: the gap is exactly the longest receipt.
        self.assertNotEqual(mp.prep(pack, {'receipt': longest + '9'}, 'other', 'en', {})['receipt'], longest + '9')


if __name__ == '__main__':
    unittest.main()
