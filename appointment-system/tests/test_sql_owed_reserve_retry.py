"""P4 O5 review (b) M1's database half (chunk 03, lane T2): Turnstile's verdict sits outside the request's fingerprint,
so a direct booking retried without a verdict, or with `unavailable`, is the same request and answers `existing`, with
nothing booked twice. The Python half is `test_owed_p4_reserve_code`. All invented.
"""
from tools.checks.sql_target import literal
from .sql_settings_v3 import ABSENT
from . import test_sql_owed_checkout_code as checkout_code


class Retry(checkout_code.PhoneCodeFixture):
    turnstile_draft = checkout_code.Checkout.turnstile_draft

    def test_a_booked_request_retried_with_another_verdict_is_existing(self):
        self.change('booking_verification', 'sms', value=False)
        draft = self.turnstile_draft()
        answer = self.reserve(draft, account=False)
        self.assertEqual(answer['code'], 'reserved', answer)
        before = self.bookings()
        for verdict in (ABSENT, 'unavailable', 'verified'):
            with self.subTest(verdict=verdict):
                again = self.turnstile_draft()
                again.update({key: draft[key] for key in ('context', 'request', 'receipt', 'hash')})
                again['payload'] = dict(draft['payload'])
                if verdict is ABSENT:
                    again['payload'].pop('turnstile')
                else:
                    again['payload']['turnstile'] = verdict
                self.assertEqual(self.admit(again), 'committed')
                retried = self.reserve(again, account=False, admitted=True)
                self.assertEqual((retried['code'], retried.get('booking_id')), ('existing', answer['booking_id']), retried)
        self.assertEqual(self.bookings(), before)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.bookings WHERE request_id=' + literal(draft['request']) + ';'), '1')

    def test_a_new_request_still_needs_its_verdict(self):
        self.change('booking_verification', 'sms', value=False)
        self.assertEqual(self.reserve(self.turnstile_draft(verdict=ABSENT), account=False), {'code': 'turnstile_required'})
