"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §F4, F5): paying her at the consultation in Python, all
invented. `payment_policy`, `appointment_facts` with the direct rules, the receipt, and the no-UPI guards.

Chunk 03's ledger rows P3 F4 (the register's `DUE_OUTSIDE` rename: `payment_policy.DUE_OUTSIDE` exists, and
`appointment_facts` keeps its own map `PAID_OUTSIDE`; both are pinned here) and F5 (the Python validators; the SQL
pattern's parity is `test_sql_owed_p3_checkout.NoteRuleSQL`).
"""
import unittest
from copy import deepcopy

from pydantic import ValidationError

from appointment_system.appointment_facts import PAID_OUTSIDE, appointment_facts, direct_note
from appointment_system.models import BookingRequest
from appointment_system.payment_policy import DUE_OUTSIDE, Payment
from appointment_system.receipt_view import receipt_facts
from appointment_system.settings import FORBIDDEN_IN_DIRECT_NOTE

from .test_booking_request_v3 import v3
from .test_clinic_facts import saved

NOTE = {'hi': 'बातचीत से पहले, बुकिंग के बाद बताए तरीके से', 'en': 'Before the conversation, as shown after booking'}
# Each refused: an address sign, a link, a web name, or seven digits (any script, any separators but letters).
REFUSED = ('pay me at asha@bank', 'pay me at asha＠bank', 'pay me at asha﹫bank', 'see http here', 'see HTTPS here', 'see www.example',
           'call 98765 43210', 'call 9-8-7-6-5-4-3', 'call ९८७६५४३', 'call ٩٨٧٦٥٤٣', 'call 98 76 54 3')
ALLOWED = ('Before the conversation, as shown after booking', 'room 12, floor 3', 'call 98 76 54', 'six digits 123456 only',
           '1234 rooms and 567 doors', 'www example')


def direct(**changes):
    """A confirmed format 3 booking paid to her at the consultation, as `receipt_facts` reads it."""
    row = saved() | {'resource_id': 'asha', 'resource_name': 'Asha ji', 'payment_method': 'direct', 'payment_state': 'due_to_provider',
                     'meeting_mode': 'google_meet', 'location': None, 'direct_note': deepcopy(NOTE)}
    return row | changes


def without(row, key='direct_note'):
    return {name: value for name, value in row.items() if name != key}


class PaymentPolicy(unittest.TestCase):
    def test_paid_outside(self):
        self.assertEqual(Payment.DUE_TO_PROVIDER, 'due_to_provider')
        self.assertEqual(DUE_OUTSIDE, (Payment.DUE_AT_CLINIC, Payment.DUE_TO_PROVIDER))
        self.assertEqual(PAID_OUTSIDE, {'at_clinic': 'due_at_clinic', 'direct': 'due_to_provider'})


class DirectFacts(unittest.TestCase):
    """F4: a direct booking's facts are complete and consistent or refused; never completed."""

    def test_a_direct_booking(self):
        facts = appointment_facts(direct())
        self.assertEqual((facts['payment_method'], facts['direct_note'], facts['amount_due_paise']), ('direct', NOTE, 80000))
        cancelled = appointment_facts(direct(state='cancelled', amount_due_paise=0))
        self.assertEqual(cancelled['amount_due_paise'], 0)
        row = direct()
        receipt = receipt_facts({'server_now': '2026-10-15T00:00:00Z', 'booking': row}, row['request_id'])
        self.assertEqual((receipt['payment_state'], receipt['captured_paise'], receipt['hold_expires_at']), ('due_to_provider', 0, None))

    def test_contradictions_are_refused(self):
        cases = {
            'Contradictory payment note.': [saved() | {'direct_note': NOTE}, without(direct())],
            'Contradictory direct payment facts.': [direct(order_state='ready'), direct(payment_state='due_at_clinic'), direct(captured_paise=100),
                                                    direct(refunded_paise=100), direct(state='held'), direct(state='cancelled'),
                                                    direct(amount_due_paise=100), direct(provider_order_id='order_X'),
                                                    direct(attempted_at='2026-10-15T00:00:00Z')],
            'Contradictory online payment facts.': [without(direct(payment_method='online', order_state='ready'))],
            'Unversioned appointment facts.': [{'direct_note': NOTE, 'payment_state': 'due_to_provider'}],
            'Missing appointment facts version.': [{'payment_state': 'due_to_provider'}],
        }
        for message, rows in cases.items():
            for row in rows:
                with self.subTest(message=message, row={k: row.get(k) for k in ('payment_method', 'payment_state', 'state', 'order_state')}):
                    with self.assertRaises(ValueError) as caught:
                        appointment_facts(row)
                    self.assertEqual(str(caught.exception), message)

    def test_her_frozen_note(self):
        self.assertEqual(direct_note(NOTE), NOTE)
        for note in ({}, None, {'fr': 'x'}, {'en': ''}, {'en': 'x' * 81}, {'en': ' padded'}, {'en': 'tab\there'}, {'en': 7}) + tuple(
                {'en': text} for text in REFUSED):
            with self.subTest(note=note), self.assertRaises(ValueError):
                direct_note(note)
        with self.assertRaises(ValueError):
            appointment_facts(direct(direct_note={'en': 'pay me at asha@bank'}))


class NoUpi(unittest.TestCase):
    """F5: no payment detail can ride in a request or in her note."""

    def test_the_note_rule(self):
        for text in REFUSED:
            with self.subTest(refused=text):
                self.assertIsNotNone(FORBIDDEN_IN_DIRECT_NOTE.search(text))
        for text in ALLOWED:
            with self.subTest(allowed=text):
                self.assertIsNone(FORBIDDEN_IN_DIRECT_NOTE.search(text))

    def test_a_request_naming_a_upi_id_is_refused(self):
        BookingRequest.model_validate(v3())
        for extra in ({'upi_id': 'asha@bank'}, {'vpa': 'asha@bank'}, {'payment_details': {'upi_id': 'asha@bank'}}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                BookingRequest.model_validate(v3() | extra)


if __name__ == '__main__':
    unittest.main()
