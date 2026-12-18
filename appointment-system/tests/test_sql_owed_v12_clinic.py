"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §F6; chunk 03's pass 2, after 073): version 2's
pay-at-the-clinic (`at_clinic`) reads unchanged on an old clinic booking. All invented.

The ledger's pass 2 (a permanent reader, survey §6 A): `at_clinic` exists only on clinic rows 1.x made, and 2.0 keeps
reading them (`appointment_facts.PAID_OUTSIDE`, `checkout.py`'s paid-outside branch, `render_message`). Golden on the
shared old-row fixture (`tests/old_rows.py`): two clinic bookings as the hand-over imported them, one confirmed and one
cancelled, on a database whose saved document is format 3. Their service snapshots are what 1.x's version 2 checkout
froze (038:245 `service_quote`: the service, the `facts_version` 2 facts, the quote) from the neutral version 2 clinic
document `tests/fixtures/conversion/clinic.json`. Through the running code: the receipt facts and their codes
(`booking_receipt_facts`, then `appointment_facts` and `receipt_facts`), and each booking's email as the running claim
builds and `render_message` writes it, word for word.
"""
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

from appointment_system.appointment_facts import PAID_OUTSIDE, appointment_facts
from appointment_system.email_messages import render_message
from appointment_system.receipt_view import receipt_facts
from tools.checks.sql_target import SQLTarget
from . import old_rows

CLINIC = json.loads((Path(__file__).resolve().parent / 'fixtures' / 'conversion' / 'clinic.json').read_text())['saved']
LOCATION = {'name': 'Example Clinic', 'address': '4 Sample Street, Example Town 400001',
            'maps_url': 'https://maps.example.test/clinic'}
CONTACTS = {'public_contacts': [{'label': 'Doctor One', 'phone': '+919800000021'}]}


def clinic_snapshot():
    """038:245: the version 2 service, its facts and the quote, as 1.x froze them into the booking."""
    service = dict(CLINIC['services'][0])
    service |= {'facts_version': 2, 'resource_name': CLINIC['resources'][0]['name'],
                'payment_methods': CLINIC['payment_methods'], 'location': CLINIC['location'],
                'display_duration': CLINIC['display_duration']}
    return service | {'amount_paise': 80000, 'questions': 1, 'currency': 'INR', 'meeting': 'in_person',
                      'meeting_platform': CLINIC['location']['name']}


def clinic_bookings():
    """The two bookings' rows in insert order (one policy, then each booking's context, admission, booking and slot)."""
    version = hashlib.sha256(old_rows._canonical(CLINIC)).hexdigest()
    tables = {'booking_policies': [{'version': version, 'specification': CLINIC}], 'checkout_contexts': [],
              'checkout_admissions': [], 'bookings': [], 'slot_claims': []}
    ids = {}
    for number, state in enumerate(('confirmed', 'cancelled')):
        booking, rows = old_rows.historical_booking()
        rows = dict(rows)
        context, admission, row, claim = (rows[name][0] for name in ('checkout_contexts', 'checkout_admissions', 'bookings',
                                                                     'slot_claims'))
        context['credential_digest'] = '%x' % (10 + number) * 64
        starts, ends = '2031-04-0%dT10:30:00+00:00' % (4 + number), '2031-04-0%dT10:50:00+00:00' % (4 + number)
        row.update(policy_version=version, service_id='visit-one', service_snapshot=clinic_snapshot(), amount_paise=80000,
                   payment_method='at_clinic', hold_expires_at=None, resource_id='doctor-one', state=state,
                   starts_at=starts, ends_at=ends, original_starts_at=starts, preparation={})
        claim.update(resource_id='doctor-one', starts_at=starts, ends_at=ends)
        if state == 'cancelled':
            row['cancelled_at'] = claim['released_at'] = '2026-10-02T10:00:00+00:00'
        for name, value in (('checkout_contexts', context), ('checkout_admissions', admission), ('bookings', row),
                            ('slot_claims', claim)):
            tables[name].append(value)
        ids[state] = (booking, row['request_id'])
    return ids, list(tables.items())


class OldClinicBookingSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.template = old_rows.template(cls.target, 'abs_t1clinic')
        cls.addClassCleanup(old_rows.drop, cls.target, cls.template)

    def setUp(self):
        name = old_rows.database(self.target, self.template, 'abs_t1clinic')
        self.addCleanup(old_rows.drop, self.target, name)
        self.connection = psycopg.connect(host=self.target.native_socket(), dbname=name, user='postgres', autocommit=True)
        self.addCleanup(self.connection.close)
        old_rows.retained_source(self.connection)
        self.ids, imported = clinic_bookings()
        old_rows.hand_over(self.connection, imported, {})
        self.connection.execute('SELECT appointment_system.configure_worker_release(%s)', ('a' * 64,))

    def one(self, statement, parameters=()):
        return self.connection.execute(statement, parameters).fetchone()[0]

    def facts(self, state):
        return self.one('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                        'WHERE b.id=%s', (self.ids[state][0],))

    def email(self, state, kind):
        """The booking's customer email, as 1.x queued it (no payload) and the running claim fills it."""
        self.connection.execute('INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision) '
                                "VALUES(%s,%s,%s,'customer',1)", (str(uuid4()), self.ids[state][0], kind))
        job = self.one('SELECT appointment_system.claim_email_delivery()')
        self.assertEqual((job['kind'], job['booking_id']), (kind, self.ids[state][0]))
        with patch('appointment_system.email_messages.installation', return_value=CONTACTS):
            return job, render_message(job)

    def test_the_bookings_stay_version_2_by_their_own_rows(self):
        self.assertEqual(self.one("SELECT p.specification->'version' FROM appointment_system.intake_settings s "
                                  'JOIN appointment_system.booking_policies p ON p.version=s.policy_version'), 3)
        for state in ('confirmed', 'cancelled'):
            snapshot = self.one('SELECT service_snapshot FROM appointment_system.bookings WHERE id=%s', (self.ids[state][0],))
            self.assertEqual((snapshot['facts_version'], snapshot.get('settings_version')), (2, None))
        self.assertEqual(PAID_OUTSIDE['at_clinic'], 'due_at_clinic')

    def test_the_receipt_facts_and_their_codes(self):
        for state, due in (('confirmed', 80000), ('cancelled', 0)):
            with self.subTest(state=state):
                row = self.facts(state)
                self.assertEqual(appointment_facts(row), {
                    'facts_version': 2, 'resource_id': 'doctor-one', 'resource_name': 'Doctor One',
                    'payment_method': 'at_clinic', 'amount_due_paise': due, 'location': LOCATION, 'display_duration': False})
                self.assertEqual({key: row[key] for key in ('state', 'order_state', 'payment_state', 'captured_paise',
                                                            'refunded_paise', 'meeting_mode', 'meeting_state', 'hold_expires_at',
                                                            'provider_order_id', 'attempted_at', 'meet_url')},
                                 {'state': state, 'order_state': 'not_required', 'payment_state': 'due_at_clinic',
                                  'captured_paise': 0, 'refunded_paise': 0, 'meeting_mode': 'in_person',
                                  'meeting_state': 'not_created' if state == 'confirmed' else 'cancelled',
                                  'hold_expires_at': None, 'provider_order_id': None, 'attempted_at': None, 'meet_url': None})
                request = self.ids[state][1]
                view = receipt_facts({'server_now': '2026-12-08T00:00:00Z', 'booking': row}, request)
                self.assertEqual({key: view[key] for key in ('payment_state', 'amount_due_paise', 'captured_paise', 'meet_url',
                                                             'hold_expires_at', 'display_duration', 'resource_name')},
                                 {'payment_state': 'due_at_clinic', 'amount_due_paise': due, 'captured_paise': 0,
                                  'meet_url': None, 'hold_expires_at': None, 'display_duration': False,
                                  'resource_name': 'Doctor One'})

    def test_the_confirmation_email_word_for_word(self):
        job, message = self.email('confirmed', 'booking_ack')
        self.assertEqual({key: job['payload'][key] for key in ('facts_version', 'resource_id', 'resource_name', 'payment_method',
                                                               'amount_due_paise', 'location', 'display_duration', 'meeting')},
                         {'facts_version': 2, 'resource_id': 'doctor-one', 'resource_name': 'Doctor One',
                          'payment_method': 'at_clinic', 'amount_due_paise': 80000, 'location': LOCATION,
                          'display_duration': False, 'meeting': 'in_person'})
        self.assertEqual(message['subject'], CONFIRMED_SUBJECT)
        self.assertEqual(message['text'], CONFIRMED_TEXT % self.ids['confirmed'][1])

    def test_the_cancellation_email_word_for_word(self):
        job, message = self.email('cancelled', 'booking_cancelled')
        self.assertEqual(job['payload']['amount_due_paise'], 0)
        self.assertEqual(message['subject'], CANCELLED_SUBJECT)
        self.assertEqual(message['text'], CANCELLED_TEXT % self.ids['cancelled'][1])


# Read off the running code at 074 and checked against `render_message`'s version 2 branch line by line.
CONFIRMED_SUBJECT = 'Appointment confirmed \u2014 Example Practice'
CONFIRMED_TEXT = '\n\n'.join((
    'Your appointment is confirmed.', 'Clinic visit', 'Doctor: Doctor One', '04 April 2031 at 04:00 PM (India time)',
    'Amount: INR 800.00', 'Booking reference: %s', 'Pay at the clinic. No online payment has been taken.',
    'Visit the clinic: Example Clinic', '4 Sample Street, Example Town 400001',
    'Directions: https://maps.example.test/clinic', 'For cancellations or changes, contact the clinic.',
    'Doctor One: +919800000021', 'For help, reply to this email.', 'Example Practice'))
CANCELLED_SUBJECT = 'Appointment cancelled \u2014 Example Practice'
CANCELLED_TEXT = '\n\n'.join((
    'This appointment has been cancelled.', 'Booking reference: %s', 'No online payment was taken for this appointment.',
    'For cancellations or changes, contact the clinic.', 'Doctor One: +919800000021', 'For help, reply to this email.',
    'Example Practice'))


if __name__ == '__main__':
    unittest.main()
