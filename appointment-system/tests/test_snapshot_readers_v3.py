"""Every Python reader of `bookings.service_snapshot` accepts a format-3 booking.

The snapshot has exactly the keys chunk 02's plan (item 2b) gives
`booking_terms_v3`. The derived rows below copy, field for field, what today's
SQL builds from a booking (cited per helper), so a reader key missing from the
snapshot fails here rather than in a delivery job.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from appointment_system import configuration
from appointment_system.appointment_facts import appointment_facts
from appointment_system.configuration import Profile
from appointment_system.email_messages import render_message
from appointment_system.google_oauth import Access, Grant, OWNERS, RESOURCE_SCOPES, scopes_for
from appointment_system.google_records import sheet_values
from appointment_system.google_workspace import Workspace, WorkspaceFailure
from appointment_system.resend_email import EmailFailure
from appointment_system.in_person_calendar import calendar_resource
from appointment_system.provider_meeting import ProviderMeeting, meeting_resource
from appointment_system.settings import BusinessSettings, Installation
from appointment_system.sheet_projection import values_for
from .fixtures import installation
from .settings_v3_cases import base as format_3

PLAN_2B_KEYS = {'id', 'provider_id', 'names', 'enabled', 'duration_minutes', 'pricing', 'required_preparation',
                'name', 'resource_id', 'resource_name', 'provider_names', 'facts_version', 'settings_version',
                'meeting', 'meeting_platform', 'location', 'display_duration', 'amount_paise', 'questions',
                'currency', 'promise', 'promise_digest'}
PLACE = {'name': 'Kamal Consulting Rooms, Civil Lines', 'address': '14 Civil Lines, Example Nagar 110001',
         'maps_url': 'https://maps.example.test/kamal-consulting-rooms'}


def snapshot(meeting='google_meet'):
    promise = {'provider_id': 'sudha', 'service_id': 'sudha-kundli', 'payment': 'online', 'amount_paise': 60000,
               'maximum_questions': 1, 'pricing_kind': 'fixed', 'duration_minutes': 45,
               'cancellation': {'rule': 'talk', 'hours': None}}
    return {'id': 'sudha-kundli', 'provider_id': 'sudha', 'names': {'hi': 'कुंडली देखना', 'en': 'Birth chart reading'},
            'enabled': True, 'duration_minutes': 45,
            'pricing': {'kind': 'fixed', 'amount_paise': 60000, 'maximum_questions': 1},
            'required_preparation': ['birth_date', 'birth_time', 'birth_place'], 'name': 'कुंडली देखना',
            'resource_id': 'sudha', 'resource_name': 'सुधा जी', 'provider_names': {'hi': 'सुधा जी', 'en': 'Sudha ji'},
            'facts_version': 2, 'settings_version': 3, 'meeting': meeting,
            'meeting_platform': 'Google Meet' if meeting == 'google_meet' else PLACE['name'],
            'location': PLACE if meeting == 'in_person' else None, 'display_duration': True,
            'amount_paise': 60000, 'questions': 1, 'currency': 'INR', 'promise': promise, 'promise_digest': 'd' * 64}


def booking(meeting='google_meet', state='confirmed'):
    """The `bookings` row 043 inserts for a v3 online checkout (plan 2d step 13)."""
    starts = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=3)
    return {'id': str(uuid4()), 'request_id': str(uuid4()), 'revision': 1, 'state': state, 'service_id': 'sudha-kundli',
            'policy_version': 'v3-policy', 'service_snapshot': snapshot(meeting), 'resource_id': 'sudha',
            'payment_method': 'online', 'booking_for': 'other', 'starts_at': starts.isoformat(),
            'ends_at': (starts + timedelta(minutes=45)).isoformat(), 'practice_timezone': 'Asia/Kolkata',
            'calendar_protocol': 'v1', 'created_at': '2026-11-14T08:00:00+00:00', 'cancelled_at': None,
            'original_starts_at': None, 'full_name': 'Meera Verma', 'email': 'meera@example.test',
            'phone': '+919876543210', 'amount_paise': 60000, 'currency': 'INR',
            'preparation': {'birth_date': '1992-03-04', 'birth_time': '05:30', 'birth_place': 'Prayagraj', 'notes': ''}}


def resource_facts(row):
    """The facts_version 2 block of 038 `booking_snapshot`, `booking_receipt_facts` and the email payload."""
    snap = row['service_snapshot']
    if snap['facts_version'] != 2:
        return {}
    return {'facts_version': 2, 'resource_id': row['resource_id'], 'resource_name': snap['resource_name'],
            'payment_method': row['payment_method'],
            'amount_due_paise': row['amount_paise'] if row['payment_method'] == 'at_clinic' and row['state'] == 'confirmed' else 0,
            'location': snap['location'], 'display_duration': snap['display_duration']}


def booking_snapshot(row):
    """038 `booking_snapshot` (the sheet, calendar and lookup source)."""
    keys = ('id', 'request_id', 'revision', 'state', 'service_snapshot', 'starts_at', 'ends_at', 'practice_timezone',
            'calendar_protocol', 'policy_version', 'service_id', 'created_at', 'cancelled_at', 'original_starts_at',
            'full_name', 'email', 'phone', 'amount_paise', 'currency', 'preparation')
    return resource_facts(row) | {key: row[key] for key in keys} | {
        'verification_policy_revision': 1, 'meet_url': None, 'payment_identity': None, 'payment_reference': None,
        'questions': int(row['service_snapshot'].get('questions', 1))}


def receipt_row(row):
    """The parts of 038 `booking_receipt_facts` that `appointment_facts` checks, for a captured payment."""
    snap = row['service_snapshot']
    return resource_facts(row) | {'request_id': row['request_id'], 'booking_revision': row['revision'],
            'meeting_mode': snap['meeting'], 'state': row['state'], 'order_state': 'ready',
            'payment_state': 'captured', 'service_name': snap['name'], 'amount_paise': row['amount_paise'],
            'currency': row['currency'], 'captured_paise': row['amount_paise'], 'refunded_paise': 0}


def email_job(row, kind='booking_ack', role='customer'):
    """038:924-926, the payload a delivery job is rendered from."""
    snap = row['service_snapshot']
    payload = {'booking_id': row['id'], 'reference': row['request_id'], 'service': snap['name'],
               'starts_at': row['starts_at'], 'ends_at': row['ends_at'], 'amount_paise': row['amount_paise'],
               'currency': row['currency'], 'practice_timezone': row['practice_timezone'], 'meeting': snap['meeting'],
               'meet_url': None} | resource_facts(row)
    return {'id': str(uuid4()), 'kind': kind, 'recipient_role': role, 'destination': row['email'], 'payload': payload}


class SnapshotReaders(TestCase):
    def test_the_fixture_is_the_plan_key_list(self):
        for meeting in ('google_meet', 'in_person'):
            self.assertEqual(set(snapshot(meeting)), PLAN_2B_KEYS)

    def test_confirmation_email_renders_from_a_v3_snapshot(self):
        for meeting in ('google_meet', 'in_person'):
            with self.subTest(meeting=meeting):
                message = render_message(email_job(booking(meeting)))
                text = message['text']
                self.assertIn('कुंडली देखना', text)
                self.assertIn('सुधा जी', text)
                self.assertIn('INR 600.00', text)
                self.assertNotIn('1992-03-04', text)
                self.assertNotIn('+919876543210', text)
                if meeting == 'in_person':
                    self.assertIn(PLACE['address'], text)
                else:
                    self.assertIn('separate email', text)

    def test_the_email_fails_closed_when_a_frozen_fact_is_missing_or_wrong(self):
        for key, value in (('resource_name', None), ('resource_name', 'x' * 151), ('display_duration', None),
                           ('location', PLACE)):
            with self.subTest(key=key):
                row = booking()
                row['service_snapshot'][key] = value
                with self.assertRaises(EmailFailure):
                    render_message(email_job(row))

    def test_receipt_facts_accept_a_v3_booking(self):
        for meeting in ('google_meet', 'in_person'):
            with self.subTest(meeting=meeting):
                facts = appointment_facts(receipt_row(booking(meeting)))
                self.assertEqual((facts['resource_id'], facts['resource_name'], facts['payment_method']),
                                 ('sudha', 'सुधा जी', 'online'))
                self.assertEqual(facts['location'], PLACE if meeting == 'in_person' else None)
                self.assertEqual(facts['amount_due_paise'], 0)

    def test_the_owner_calendar_refuses_a_v3_booking_and_her_calendar_names_the_service(self):
        """Chunk 04 (D4): a format-3 Meet is made only on her own declared calendar."""
        grant = Grant('client', 'subject', OWNERS['client'], 'synthetic-refresh', scopes_for('client'))
        access = Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)
        row = booking_snapshot(booking())
        owner = Workspace(access)
        for operation in (owner.calendar_body, owner.ensure_meeting, owner.cancel_meeting):
            with self.subTest(operation=operation.__name__), \
                    self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                operation(row)
        declared = installation() | {'resource_notifications': {'sudha': 'sudha@example.test'},
                                     'resource_calendars': {'sudha': 'sudha@example.test'}}
        profile = Profile(Installation.parse(declared), BusinessSettings.parse(format_3()))
        with patch.object(configuration, '_profile', profile):
            her = Grant('doctor-sudha', 'subject', 'sudha@example.test', 'synthetic-refresh',
                        RESOURCE_SCOPES['calendar'], None, ('calendar_sudha',))
            body = ProviderMeeting(Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), her),
                                   meeting_resource(row)).body(row)
        self.assertEqual(body['summary'], 'Example Practice · कुंडली देखना')
        self.assertEqual(body['attendees'], [{'email': 'meera@example.test'}])
        for private in ('Meera Verma', '+919876543210', '1992-03-04', '05:30', 'Prayagraj'):
            self.assertNotIn(private, str(body))

    def test_sheet_rows_read_a_v3_booking(self):
        # 052: every format 3 booking carries its 8-digit number, the row's last cell (sheet_layout.booking_number_cell).
        row = booking_snapshot(booking()) | {'booking_number': '48271953'}
        values = values_for({'record_kind': 'booking', 'snapshot': row})
        self.assertEqual(values[-1], '48271953')
        self.assertEqual(values[6:10], ['कुंडली देखना', '1', '600', 'INR'])
        # D-104: a format 3 row keeps no birth details (they stay in the booking system).
        self.assertEqual(values[13:16], ['', '', ''])
        owner = sheet_values({'id': str(uuid4()), 'payload': row}, 4)
        self.assertIn('कुंडली देखना', owner)
        self.assertIn('sudha-kundli', owner)


class InPersonCalendarV3(TestCase):
    def test_an_in_person_v3_booking_selects_her_declared_calendar(self):
        declared = installation() | {'resource_notifications': {'sudha': 'sudha@example.test'},
                                     'resource_calendars': {'sudha': 'sudha@example.test'}}
        profile = Profile(Installation.parse(declared), BusinessSettings.parse(format_3()))
        with patch.object(configuration, '_profile', profile):
            row = booking_snapshot(booking('in_person')) | {'resource_id': 'sudha'}
            self.assertEqual(calendar_resource(row), 'calendar_sudha')
            for change in ({'meeting': 'google_meet'}, {'resource_id': 'other-provider'}):
                with self.subTest(change=change):
                    wrong = deepcopy(row)
                    wrong['service_snapshot'].update(change)
                    with self.assertRaises(WorkspaceFailure):
                        calendar_resource(wrong)
