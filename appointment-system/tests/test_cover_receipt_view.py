"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `receipt_view.py`'s refusals and edges.

What `test_receipt_copy_boundaries` leaves: an email-copy state whose operation is set but whose revision or id is
not canonical, or whose destination hint is not a masked address, is refused; a saved next-request time is given in
ISO form; the matched facts refuse another booking's row, a missing deadline for an online payment, impossible
amounts, a revision out of range and an unknown meeting mode; a hold past its deadline reads as expired; facts with
no revision or meeting mode carry neither; a receipt with no booking behind it is refused like a wrong secret.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from appointment_system.access import AccessDenied
from appointment_system.receipt_view import email_copy_view, receipt_facts, receipt_view
from appointment_system.secret_configuration import booking_settings
from .test_application import environment
from .test_receipt_copy_boundaries import copy_state


class EmailCopy(TestCase):
    def test_a_requested_copy_needs_its_canonical_id_and_a_revision_in_range(self):
        operation = str(uuid4())
        self.assertEqual(email_copy_view(copy_state(operation))['booking_revision'], 1)
        for change in (dict(booking_revision=0), dict(booking_revision=2147483648), dict(booking_revision=True),
                       dict(booking_revision='1'), dict(operation_id=operation.upper()),
                       dict(operation_id='00000000-0000-0000-0000-000000000000'), dict(operation_id=7)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'identity'):
                email_copy_view(copy_state(operation) | change)

    def test_a_requested_copy_shows_only_a_masked_destination(self):
        for hint in ('customer@example.test', 'c***@', 'c***@example.test ' + 'x', 'c' * 250 + '***@example.test', 7):
            with self.subTest(hint=hint), self.assertRaisesRegex(ValueError, 'destination hint'):
                email_copy_view(copy_state(str(uuid4())) | dict(target_hint=hint))
        self.assertEqual(email_copy_view(copy_state(str(uuid4())) | dict(target_hint=None))['target_hint'], None)

    def test_the_next_request_time_is_given_in_iso_form_and_a_blocked_copy_stays_blocked(self):
        view = email_copy_view(copy_state(str(uuid4())) | dict(next_request_at='2026-12-09T06:30:00+05:30'),
                               sending_ready=False)
        self.assertEqual(view['next_request_at'], '2026-12-09T06:30:00+05:30')
        self.assertEqual((view['can_request'], view['blocked_reason']), (False, 'delivery_pending'))
        self.assertEqual(email_copy_view(copy_state(), sending_ready=True)['can_request'], True)


class Facts(TestCase):
    def setUp(self):
        self.settings = booking_settings(environment())
        self.request = uuid4()
        self.secret = self.settings.receipt_key.issue()
        self.now = datetime.now(timezone.utc)
        now = self.now
        self.snapshot = dict(server_now=now.isoformat(), booking=dict(
            request_id=str(self.request), state='confirmed',
            receipt_digest=self.settings.receipt_key.digest(self.request, self.secret), receipt_format='v1', receipt_key_id='current',
            receipt_expires_at=(now + timedelta(days=2)).isoformat(), receipt_revoked_at=None,
            hold_expires_at=(now + timedelta(minutes=10)).isoformat(), order_state='ready', payment_state='captured',
            attempted_at=(now - timedelta(seconds=5)).isoformat(), provider_order_id='order_synthetic', resolution=None,
            resolved_at=None, service_name='Consultation', amount_paise=210000, currency='INR', captured_paise=210000,
            refunded_paise=0, starts_at=(now + timedelta(days=1)).isoformat(),
            ends_at=(now + timedelta(days=1, minutes=30)).isoformat(), practice_timezone='Asia/Kolkata', booking_revision=1,
            meeting_mode='google_meet', meeting_state='ready', meet_url='https://meet.google.com/abc-defg-hij',
            acknowledgement_state='pending', meeting_email_state='pending'))

    def facts(self, **changes):
        snapshot = deepcopy(self.snapshot)
        snapshot['booking'].update(changes)
        return receipt_facts(snapshot, self.request)

    def test_the_facts_are_only_for_the_matched_booking(self):
        self.assertEqual(self.facts()['request_id'], str(self.request))
        for snapshot in (dict(self.snapshot, booking=None), dict(self.snapshot, booking=[self.snapshot['booking']])):
            with self.subTest(snapshot=type(snapshot['booking'])), self.assertRaisesRegex(ValueError, 'matched'):
                receipt_facts(snapshot, self.request)
        with self.assertRaisesRegex(ValueError, 'matched'):
            receipt_facts(self.snapshot, uuid4())

    def test_an_online_payment_needs_its_reservation_deadline(self):
        with self.assertRaisesRegex(ValueError, 'deadline'):
            self.facts(hold_expires_at=None)

    def test_a_hold_past_its_deadline_reads_as_expired(self):
        past = (self.now - timedelta(seconds=1)).isoformat()
        facts = self.facts(state='held', hold_expires_at=past, payment_state='unobserved', order_state='ready',
                           captured_paise=0, meet_url=None)
        self.assertEqual((facts['appointment_state'], facts['meet_url']), ('expired', None))
        self.assertEqual(self.facts(state='held', hold_expires_at=(self.now + timedelta(minutes=5)).isoformat(),
                                    payment_state='unobserved', captured_paise=0)['appointment_state'], 'held')

    def test_impossible_amounts_revisions_and_meeting_modes_are_refused(self):
        for changes, words in ((dict(refunded_paise=210001), 'amounts'), (dict(captured_paise=True), 'amounts'),
                               (dict(refunded_paise=-1), 'amounts'), (dict(captured_paise='210000'), 'amounts'),
                               (dict(booking_revision=0), 'revision'), (dict(booking_revision=True), 'revision'),
                               (dict(booking_revision=2147483648), 'revision'), (dict(meeting_mode='teleport'), 'meeting mode')):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, words):
                self.facts(**changes)

    def test_facts_without_a_revision_or_meeting_mode_carry_neither(self):
        snapshot = deepcopy(self.snapshot)
        del snapshot['booking']['booking_revision'], snapshot['booking']['meeting_mode']
        facts = receipt_facts(snapshot, self.request)
        self.assertNotIn('booking_revision', facts)
        self.assertNotIn('meeting_mode', facts)
        self.assertEqual(facts['meeting_state'], 'ready')

    def test_a_receipt_with_no_booking_behind_it_is_refused(self):
        for booking in (None, {}):
            with self.subTest(booking=booking), self.assertRaises(AccessDenied):
                receipt_view(dict(self.snapshot, booking=booking), self.request, self.secret, self.settings.receipt_key)

    def view(self, snapshot_changes=None, **changes):
        snapshot = deepcopy(self.snapshot) | dict(snapshot_changes or {})
        snapshot['booking'].update(changes)
        return receipt_view(snapshot, self.request, self.secret, self.settings.receipt_key)

    def test_a_booking_switched_off_points_to_support(self):
        view = self.view({'booking_product_enabled': False})
        self.assertEqual((view['customer_message_code'], view['next_actions']), ('contact_support', ['check_status', 'contact_support']))
        self.assertNotIn('email_copy', view)

    def test_a_reserved_time_never_offers_the_payment_again_from_the_receipt(self):
        view = self.view(state='held', payment_state='unobserved', captured_paise=0, meet_url=None, meeting_state='pending')
        self.assertEqual((view['customer_message_code'], view['next_actions']), ('time_reserved', ['check_payment', 'check_status']))
