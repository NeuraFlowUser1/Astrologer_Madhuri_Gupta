"""Chunk 02's gains G1, G1b, G3 and G7 in Python (contract docs/format-3-gains.md sections 2, 3, 5, 8, 13, 15).

No database and no provider: the shared vectors of `tests/fixtures/format-3-gains/` decided by Python (their SQL twin
is `test_sql_format_3_gains`), the meeting words of the message pack, the calendar file's place, the converted
website's calendar (Google is `httpx.MockTransport`; grants are synthetic). Invented data only.
"""
import base64
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from pydantic import ValidationError

from appointment_system import calendar_file, configuration, message_pack, site_catalogue
from appointment_system.configuration import Profile
from appointment_system.errors import Rejected
from appointment_system.google_delivery import run_google_delivery_once
from appointment_system.google_oauth import (Access, Grant, GoogleFailure, OWNERS, RESOURCE_SCOPES, calendar_provider,
                                             provider_calendar_resource)
from appointment_system.google_workspace import WorkspaceFailure, event_id
from appointment_system.in_person_calendar import InPersonCalendar
from appointment_system.models import BookingRequest
from appointment_system.provider_calendar import ProviderCalendar
from appointment_system.provider_meeting import ProviderMeeting, meeting_resource
from appointment_system.settings import BusinessSettings, Installation, service_meetings
from . import format_3_gains_cases as cases
from .fixtures import installation
from .settings_v3_cases import base, provider, service
from .test_provider_meeting import conference, declared_installation
from .test_snapshot_readers_v3 import booking, booking_snapshot

FOLDER = Path(__file__).parent / 'fixtures' / 'format-3-gains'
LINK = 'https://meet.google.com/abc-defg-hij'
CLIENT = 'practice@example.test'


def vectors(name):
    return json.loads((FOLDER / name).read_text(encoding='utf-8'))


def answer(document, **options):
    """Python's answer to a document: (valid, the field it names)."""
    try:
        BusinessSettings.parse(document, **options)
        return True, None
    except Rejected as refusal:
        return False, refusal.fields[0]


class SharedVectors(TestCase):
    def test_the_files_are_the_builder_s(self):
        for name, build in cases.FILES.items():
            with self.subTest(file=name):
                self.assertEqual((FOLDER / name).read_text(encoding='utf-8'), cases.rendered(build))

    def test_every_settings_vector_is_decided_as_the_file_says(self):
        for file in ('meetings.json', 'direct-per-phone.json'):
            for case in vectors(file)['documents']:
                with self.subTest(file=file, case=case['name']):
                    self.assertEqual(answer(case['document']), (case['valid'], case['field']))

    def test_the_vectors_cover_every_new_member_both_ways(self):
        documents = vectors('meetings.json')['documents']
        for field in ('meetings', 'location', 'required_contacts', 'site_catalogue', 'reviews', 'settings'):
            self.assertIn(field, {case['field'] for case in documents})
        self.assertGreaterEqual(sum(case['valid'] for case in documents), 9)
        # Chunk 04 (RD-89, from the owner's RD-80): `direct-per-phone.json` is a refusal vector. Before, it held the
        # limit each accepted value set (absent 2, lowest 1, highest 10); now every value, 1 to 10 included, is refused.
        removed = vectors('direct-per-phone.json')['documents']
        self.assertEqual({(case['valid'], case['field']) for case in removed}, {(False, 'settings')})
        self.assertLessEqual({1, 2, 10, None}, {case['document']['direct_per_phone'] for case in removed})

    def test_the_request_model_judges_the_chosen_kind_as_the_file_says(self):
        body = {'request_id': str(uuid4()), 'full_name': 'Synthetic Visitor', 'phone': '+919876543212',
                'service_id': 'asha-first', 'starts_at': '2030-01-07T04:30:00+00:00', 'normalization_version': 3,
                'promise': 'a' * 64, 'booking_for': 'self', 'language': 'hi'}
        for case in vectors('meetings.json')['checkouts']:
            with self.subTest(case=case['name']):
                try:
                    made = BookingRequest.model_validate(body | case['body'])
                    got = 'accepted'
                    self.assertEqual(made.meeting, case['body'].get('meeting'))
                except ValidationError:
                    got = 'refused'
                self.assertEqual(got, case['model'])

    def test_a_page_before_format_3_never_names_a_kind(self):
        old = {'request_id': str(uuid4()), 'full_name': 'Synthetic Visitor', 'email': 'visitor@example.com',
               'service_id': 'asha-first', 'quote_version': 'b' * 64, 'starts_at': '2030-01-07T04:30:00+00:00'}
        self.assertIsNone(BookingRequest.model_validate(old).meeting)
        with self.assertRaises(ValidationError):
            BookingRequest.model_validate(old | {'meeting': 'phone'})

    def test_calendar_resource_vectors(self):
        data = vectors('calendar-resource.json')
        for case in data['provider_to_resource']:
            self.assertEqual(provider_calendar_resource(case['provider']), case['resource'])
        listed = base() | {'providers': [provider('default'), provider()]}
        for case in data['resource_to_provider']:
            with self.subTest(case=case):
                document = listed if case['default_saved'] else base()
                self.assertEqual(calendar_provider(case['resource'], document), case['provider'])
        for bad in (None, '', 3):
            with self.subTest(provider=bad), self.assertRaises(GoogleFailure):
                provider_calendar_resource(bad)
        self.assertIsNone(calendar_provider(None, listed))
        self.assertIsNone(calendar_provider('calendar', dict(listed, version=2)))
        self.assertIsNone(calendar_provider('calendar', None))

    def test_pack_line_vectors(self):
        for case in vectors('meetings.json')['pack_words']:
            with self.subTest(case=case['name']):
                document = base()
                enabled = case.get('enabled') or [True] * len(case['meetings'])
                document['services'] = [service(identifier='s-' + str(n), enabled=on, **({} if kinds is None else {'meetings': kinds}))
                                        for n, (kinds, on) in enumerate(zip(case['meetings'], enabled))]
                pack = {'languages': case['languages'], 'formats': {lang: {'forms': case['forms'][lang]} for lang in case['forms']}}
                self.assertEqual(message_pack.meeting_words_missing(pack, document), case['missing'])
        self.assertIsNone(message_pack.meeting_words_missing(None, base()))
        self.assertIsNone(message_pack.meeting_words_missing({'languages': ['en']}, {'services': 'none'}))
        shaky = base() | {'services': [service(meetings=['phone'])]}
        for pack in ({'languages': ['en'], 'formats': None}, {'languages': ['en'], 'formats': {'en': None}},
                     {'languages': ['en'], 'formats': {'en': {'forms': None}}}, {'languages': ['en'], 'formats': {'en': {'forms': {'meetingPhone': 3}}}}):
            self.assertEqual(message_pack.meeting_words_missing(pack, shaky), 'formats.en.forms.meetingPhone')


class SettingsHooks(TestCase):
    def test_service_meetings_follow_the_website_when_absent(self):
        document = base()
        self.assertEqual(service_meetings(document['services'][0], document), ['google_meet'])
        self.assertEqual(service_meetings(service(meetings=['phone', 'in_person']), document), ['phone', 'in_person'])

    def test_the_legacy_default_only_when_the_caller_allows_it(self):
        listed = base() | {'providers': [provider('default')], 'services': [service(owner='default')], 'offers': []}
        self.assertEqual(answer(listed), (False, 'provider_id'))
        self.assertEqual(answer(listed, allow_default=True), (True, None))
        self.assertEqual(answer(base(), allow_default=True), (True, None))

    def test_an_empty_g9_member_is_refused(self):
        # G9 (067, changed behaviour of the hook only): an empty list is refused, leaving the member out is the one way
        # to say none; every other rule of both members is test_site_catalogue's.
        for name in site_catalogue.MEMBERS:
            with self.subTest(member=name), self.assertRaises(Rejected) as refusal:
                site_catalogue.validate_members({name: []}, ['en'])
            self.assertEqual(refusal.exception.fields, (name,))
        site_catalogue.validate_members(base(), ['hi', 'en'])

    def test_a_private_calendar_map_never_names_default(self):
        declared = installation() | {'resource_notifications': {'default': CLIENT}, 'resource_calendars': {'default': CLIENT}}
        with self.assertRaises(Rejected) as refusal:
            Installation.parse(declared)
        self.assertEqual(refusal.exception.fields, ('resource_calendars',))
        Installation.parse(declared_installation())

    def test_a_version_2_place_keeps_its_own_rules(self):
        # Chunk 03 (J10): version 2's place rule is the move's reader's (`tools/format3/legacy.py`); the engine
        # refuses the whole document.
        from tools.format3 import legacy
        from .test_resource_booking import resource_business
        document = resource_business()
        legacy.parse(document)
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse(document)
        self.assertEqual(refused.exception.code, 'settings_version_not_supported')
        for broken, field in ((dict(document, location=None, meeting='in_person'), 'settings'),
                              (dict(document, meeting='internal', location=document['location']), 'location')):
            if broken['location'] is None and document['meeting'] != 'in_person':
                continue
            with self.subTest(field=field), self.assertRaises(Rejected):
                legacy.parse(broken)


def pack(*, cal_states=('-',), forms=None, languages=('en',)):
    """A hand-made checked pack (message_pack.Pack): only what the meeting words and calendar files read."""
    templates, index = {}, {}
    for lang in languages:
        for state in cal_states:
            keys = []
            for part in message_pack.PARTS['calendar']:
                key = 'cal.calendar.' + lang + '.' + state.replace('-', 'x') + part
                text = {'iTitle': 'Consultation {bookingNo}', 'iDesc': 'Booking {bookingNo} (' + state + ')',
                        'iAlarm': 'Starts soon', 'gTitle': 'Meet {bookingNo}', 'gDesc': 'Booking {bookingNo} (' + state + ')'}[part]
                templates[key] = message_pack.Template(key, 'cal', 'calendar', part, lang, text,
                                                       tuple(message_pack.gaps_of(text)), None, None, None, None)
                keys.append(key)
            index['cal|calendar|' + lang + '|' + state] = tuple(keys)
    formats = {lang: {'forms': {'number': '{a} {b}'} | dict(forms or {})} for lang in languages}
    return message_pack.Pack('d' * 64, 'https://practice.example.test', {lang: 'Example Practice' for lang in languages},
                             tuple(languages), {}, templates, index, {}, formats, {}, {}, (), {'smsValue': 30}, {}, {}, {},
                             {}, revision=1)


class MessageWords(TestCase):
    def test_the_meeting_state_key_has_three_names_and_internal_holds_none(self):
        kind = message_pack.Kind('booking', 'visitor', ('whatsapp',), 'booking_confirmation', ('pay', 'meeting'))
        for name, meeting in (('meet', 'google_meet'), ('phone', 'phone'), ('visit', 'in_person')):
            state = {'pay': 'online', 'meeting': meeting}
            key = '+'.join(sorted((name, 'online')))
            self.assertEqual(message_pack.state_key(kind, state), key)
            self.assertEqual(message_pack.state_from_key(kind, key), state)
            self.assertTrue(message_pack.holds(name, state))
            self.assertFalse(message_pack.holds('!' + name, state))
        self.assertEqual(message_pack.state_key(kind, {'pay': 'online', 'meeting': 'internal'}), 'online')
        self.assertEqual(message_pack.state_from_key(kind, 'online'), {'pay': 'online', 'meeting': None})
        with self.assertRaises(message_pack.PackInvalid):
            message_pack.state_from_key(kind, 'meet+online+phone')
        without = message_pack.Kind('booking', 'visitor', ('whatsapp',), 'booking_confirmation', ('pay',))
        self.assertEqual(message_pack.state_key(without, {'pay': 'online', 'meeting': 'phone'}), 'online')

    def test_a_pack_may_name_calendar_words_by_kind_and_must_keep_the_general_one(self):
        templates = {key: template for key, template in pack(cal_states=('-', 'visit')).templates.items()}
        index = {key: list(value) for key, value in pack(cal_states=('-', 'visit')).index.items()}
        self.assertEqual(set(message_pack._parse_index(index, {}, templates, ('en',), {})), set(index))
        for state in ('online', 'meet+visit', 'calendar'):
            broken = dict(index, **{'cal|calendar|en|' + state: index['cal|calendar|en|-']})
            with self.subTest(state=state), self.assertRaises(message_pack.PackInvalid):
                message_pack._parse_index(broken, {}, templates, ('en',), {})

    def test_the_calendar_words_follow_the_kind_when_the_pack_has_them(self):
        both = pack(cal_states=('-', 'phone'))
        self.assertEqual(message_pack.calendar_key(both, 'en', 'phone'), 'cal|calendar|en|phone')
        self.assertEqual(message_pack.calendar_key(both, 'en', 'in_person'), 'cal|calendar|en|-')
        self.assertEqual(message_pack.calendar_key(both, 'en', 'internal'), 'cal|calendar|en|-')
        self.assertEqual(message_pack.calendar_key(both, 'en', None), 'cal|calendar|en|-')

    def test_meeting_values_from_the_kind_s_line(self):
        place = {'name': 'Example rooms', 'address': '1 Example road', 'maps_url': 'https://maps.example.test/rooms'}
        lines = {'meetingMeet': 'On Google Meet', 'meetingPhone': '{astroShort} calls {mobile}',
                 'meetingVisit': 'At {venue}, {address} ({mapUrl})'}
        words = pack(forms=lines)
        values = {'astroShort': 'Asha ji', 'mobile': '+91 98765 43212'}
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'phone'}, values),
                         {'meeting': 'Asha ji calls +91 98765 43212'})
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'in_person', 'location': place}, values),
                         {'meeting': 'At Example rooms, 1 Example road (https://maps.example.test/rooms)',
                          'venue': 'Example rooms', 'address': '1 Example road', 'mapUrl': 'https://maps.example.test/rooms'})
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'google_meet'}, {}), {'meeting': 'On Google Meet'})
        # A gap without its fact: no {meeting}, so a template naming it is never sent with a bare gap.
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'phone'}, {'astroShort': 'Asha ji'}), {})
        self.assertEqual(message_pack.meeting_values(pack(), 'en', {'meeting': 'phone'}, values), {})
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'internal'}, values), {})
        self.assertEqual(message_pack.meeting_values(words, 'en', {'meeting': 'in_person', 'location': None}, values), {})

    def test_a_visit_s_calendar_file_names_its_place_and_a_meet_s_does_not(self):
        place = {'name': 'Example rooms', 'address': '1 Example road', 'maps_url': 'https://maps.example.test/rooms'}
        bound = patch.object(configuration, '_profile', Profile(Installation.parse(installation()), BusinessSettings.parse(base())))
        bound.start()
        self.addCleanup(bound.stop)
        for meeting, where in (('in_person', 'LOCATION:Example rooms\\, 1 Example road'), ('google_meet', None),
                               ('phone', None)):
            with self.subTest(meeting=meeting):
                row = booking(meeting='in_person' if meeting == 'in_person' else 'google_meet')
                row['service_snapshot']['meeting'] = meeting
                row['service_snapshot']['location'] = place if meeting == 'in_person' else None
                facts = {'booking': booking_snapshot(row) | {'booking_number': '48271953'}, 'previous': None}
                files = message_pack._calendar_files(pack(cal_states=('-', 'visit')), 'booking', facts, 'en',
                                                     {'bookingNo': '48271953'}, {}, ('booking@example.test', 'Example Practice'))
                text = base64.b64decode(files[0]['content_b64']).decode()
                unfolded = text.replace('\r\n ', '')
                if where:
                    self.assertIn(where, unfolded)
                    self.assertIn('Booking 48271953 (visit)', unfolded)
                else:
                    self.assertNotIn('LOCATION', unfolded)
                    self.assertIn('Booking 48271953 (-)', unfolded)
                moved = message_pack._calendar_files(pack(cal_states=('-', 'visit')), 'moved',
                                                     facts | {'previous': {'starts_at': row['starts_at'], 'ends_at': row['ends_at']}},
                                                     'en', {'bookingNo': '48271953'}, {}, ('booking@example.test', 'Example Practice'))
                cancel = base64.b64decode(moved[1]['content_b64']).decode()
                self.assertNotIn('LOCATION', cancel)

    def test_her_google_event_uses_the_meet_s_own_calendar_words_when_the_pack_has_them(self):
        from appointment_system.provider_meeting import event_words
        row = booking()
        row['service_snapshot'] = dict(row['service_snapshot'], message_language='en')
        facts = booking_snapshot(row) | {'booking_number': '48271953'}
        self.assertEqual(event_words(facts, pack(cal_states=('-', 'meet'))), ('Meet 48271953', 'Booking 48271953 (meet)'))
        self.assertEqual(event_words(facts, pack()), ('Meet 48271953', 'Booking 48271953 (-)'))

    def test_a_calendar_place_is_checked_text(self):
        moment = datetime(2030, 1, 7, 4, 30, tzinfo=timezone.utc)
        made = dict(method='PUBLISH', uid='48271953@practice.example.test', organizer='booking@example.test',
                    organizer_name='Example Practice', starts_at=moment, ends_at=moment + timedelta(minutes=45),
                    stamp=moment, summary='Consultation', description='Booking', alarm=None, sequence=0,
                    site_host='practice.example.test')
        self.assertIn(b'LOCATION:Example\\; rooms', calendar_file.render(calendar_file.CalendarEvent(**made, location='Example; rooms')))
        for bad in ('', '   ', 'line\x07bell'):
            with self.subTest(location=bad), self.assertRaises(calendar_file.CalendarInvalid):
                calendar_file.CalendarEvent(**made, location=bad)


class ConvertedCalendar(TestCase):
    """G7: a converted one-provider website's provider `default` meets on the website's own `calendar`, with the
    1.x grant as it was stored (alone or combined with the sheet), and nowhere else."""

    def setUp(self):
        document = base() | {'providers': [provider('default')], 'services': [service(owner='default')], 'offers': []}
        self.profile = Profile(Installation.parse(installation()), BusinessSettings.parse(document, allow_default=True))
        bound = patch.object(configuration, '_profile', self.profile)
        bound.start()
        self.addCleanup(bound.stop)
        row = booking()
        row['resource_id'] = 'default'
        row['service_snapshot'] = dict(row['service_snapshot'], provider_id='default', resource_id='default')
        self.booking = booking_snapshot(row) | {'resource_id': 'default'}
        self.requests = []

    def access(self, resources, *, role='client', email=CLIENT):
        scopes = RESOURCE_SCOPES['calendar'] | ({RESOURCE_SCOPES['client_sheet'] - RESOURCE_SCOPES['calendar']}.pop()
                                                 if 'client_sheet' in resources else frozenset())
        grant = Grant(role, 'synthetic-owner', email, 'synthetic-refresh', frozenset(scopes), None, tuple(resources))
        return Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)

    def google(self, responses):
        def answer(request):
            self.requests.append(request)
            status, document = responses.pop(0)
            return httpx.Response(status, json=document) if document is not None else httpx.Response(status)
        return httpx.MockTransport(answer)

    def test_her_calendar_is_the_website_s_own_without_a_private_map_entry(self):
        self.assertEqual(meeting_resource(self.booking), 'calendar')
        with patch.object(configuration, '_profile', Profile(
                Installation.parse(installation() | {'resource_notifications': {'asha': 'asha@example.test'},
                                                     'resource_calendars': {'asha': 'asha@example.test'}}),
                self.profile.initial_business)):
            self.assertEqual(meeting_resource(self.booking), 'calendar')
            other = dict(self.booking, resource_id='meera', service_snapshot=dict(self.booking['service_snapshot'], resource_id='meera'))
            with self.assertRaises(WorkspaceFailure):
                meeting_resource(other)

    def test_a_single_and_a_combined_1x_grant_make_the_meet_on_the_same_calendar(self):
        for resources in (('calendar',), ('calendar', 'client_sheet')):
            with self.subTest(resources=resources):
                self.requests.clear()
                access = self.access(resources)
                meeting = ProviderMeeting(access, 'calendar')
                body = meeting.body(self.booking)
                event = body | {'organizer': {'email': CLIENT}, 'etag': '"synthetic"', 'conferenceData': conference()}
                made = ProviderMeeting(access, 'calendar', transport=self.google([(404, None), (201, event)])).ensure_meeting(self.booking)
                self.assertEqual((made['state'], made['meet_url']), ('ready', LINK))
                self.assertEqual({request.url.path.split('/events')[0] for request in self.requests},
                                 {'/calendar/v3/calendars/' + CLIENT})
                self.assertEqual(body['extendedProperties']['private']['resource'], 'default')

    def test_the_wider_grant_reaches_nothing_more_and_every_other_binding_keeps_its_rule(self):
        refused = [(self.access(('client_sheet',)), 'calendar'),
                   (Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1),
                           SimpleNamespace(role='agency', email='agency@example.test', resources=('calendar',))), 'calendar'),
                   (Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1),
                           SimpleNamespace(role='client', email='other@example.test', resources=('calendar',))), 'calendar'),
                   (Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1),
                           SimpleNamespace(role='client', email=CLIENT, resources=('client_sheet', 'calendar'))), 'calendar'),
                   (SimpleNamespace(grant=SimpleNamespace(role='client', email=CLIENT, resources=('calendar',))), 'calendar')]
        for access, resource in refused:
            with self.subTest(resource=resource), self.assertRaises((WorkspaceFailure, GoogleFailure)):
                ProviderMeeting(access, resource)
        # The private copy never uses the website's calendar, whatever the grant.
        with self.assertRaises(WorkspaceFailure):
            InPersonCalendar(self.access(('calendar',)), 'calendar')
        with self.assertRaises(WorkspaceFailure):
            ProviderCalendar(self.access(('calendar',)), 'calendar', post_params={}, delete_params={})
        meeting = ProviderMeeting(self.access(('calendar', 'client_sheet')), 'calendar', transport=self.google([]))
        for method, url in (('GET', 'https://www.googleapis.com/drive/v3/files'),
                            ('POST', 'https://sheets.googleapis.com/v4/spreadsheets'),
                            ('GET', 'https://www.googleapis.com/calendar/v3/calendars/agency@example.test/events/ab' + 'a' * 64)):
            with self.subTest(url=url), self.assertRaises(WorkspaceFailure):
                meeting.request(method, url, body={} if method == 'POST' else None)
        self.assertEqual(self.requests, [])
        expired = self.access(('calendar',))
        expired = Access(expired.token, datetime.now(timezone.utc) - timedelta(seconds=1), expired.grant)
        with self.assertRaises(WorkspaceFailure):
            ProviderMeeting(expired, 'calendar')

    def test_the_worker_claims_the_website_s_calendar_and_records_the_link(self):
        store = Mock(spec_set=['claim_google_delivery', 'finish_google_delivery'])
        store.finish_google_delivery.return_value = True
        store.claim_google_delivery.return_value = {'id': str(uuid4()), 'kind': 'booking_calendar', 'recipient_role': 'calendar',
                                                    'attempts': 1, 'payload': self.booking}
        access = self.access(('calendar', 'client_sheet'))
        event = ProviderMeeting(access, 'calendar').body(self.booking) | {
            'organizer': {'email': CLIENT}, 'etag': '"synthetic"', 'conferenceData': conference(), 'iCalUID': 'uid-1@google.com'}
        services = SimpleNamespace(resources=object())
        with patch('appointment_system.google_delivery.refresh_resource_connection', return_value=access) as hers, \
                patch('appointment_system.google_delivery.refresh_connection') as owners:
            result = run_google_delivery_once(store, services, transport=self.google([(404, None), (201, event)]))
        self.assertEqual(result, {'processed': 1, 'state': 'done'})
        hers.assert_called_once_with(store, services.resources, 'calendar')
        owners.assert_not_called()
        self.assertEqual(store.finish_google_delivery.call_args.args[1:5],
                         ('done', event_id(self.booking['id'], 1), LINK, None))
        self.assertEqual(store.finish_google_delivery.call_args.kwargs, {'ical_uid': 'uid-1@google.com'})


class PrivateCopyWords(TestCase):
    """The main agent's ruling on G1-5 (1): a format 3 visit's private copy (G1b) says neutral words and its booking
    number; versions 1 and 2 keep the clinic's words."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', Profile(Installation.parse(declared_installation()), BusinessSettings.parse(base())))
        bound.start()
        self.addCleanup(bound.stop)
        grant = Grant('doctor-sudha', 'synthetic-sudha', 'sudha@example.test', 'synthetic-refresh', RESOURCE_SCOPES['calendar'], None,
                      ('calendar_sudha',))
        self.copy = InPersonCalendar(Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant), 'calendar_sudha')
        self.row = booking_snapshot(booking('in_person')) | {'booking_number': '48271953'}

    def test_a_format_3_visit_says_appointment_and_its_number(self):
        body = self.copy.body(self.row)
        self.assertEqual(body['summary'], 'Example Practice · Appointment 48271953')
        self.assertEqual(body['description'], 'Appointment reference: ' + self.row['request_id'] +
                         '\nDetails stay in the private appointment record.')
        self.assertNotIn('linic', json.dumps(body, ensure_ascii=False))
        for number in (None, '1234', 'x' * 8):
            with self.subTest(number=number), self.assertRaises(WorkspaceFailure):
                self.copy.body(dict(self.row, booking_number=number))

    def test_versions_1_and_2_keep_the_clinic_s_words(self):
        older = deepcopy(self.row)
        del older['service_snapshot']['settings_version']
        body = self.copy.body(older)
        self.assertEqual(body['summary'], 'Example Practice · Clinic appointment')
        self.assertEqual(body['description'], 'Appointment reference: ' + self.row['request_id'] +
                         '\nDetails stay in the clinic’s private appointment record.')


class LoadNamesTheLine(TestCase):
    """The main agent's ruling on G1-5 (2): `tools.messages` names a missing meeting-words line before the database."""

    def connection(self, document):
        calls = []

        class Answer:
            def __init__(self, value):
                self.value = value

            def fetchone(self):
                return [self.value]

        class Connection:
            def execute(self, statement, parameters=None):
                calls.append(statement)
                if 'current_business' in statement:
                    return Answer(document)
                return Answer({'revision': 2, 'digest': 'd' * 64})
        return Connection(), calls

    def test_the_load_refuses_before_the_database_and_names_the_line(self):
        from tools import messages
        document = base() | {'services': [service(meetings=['google_meet', 'phone'])]}
        pack = {'languages': ['en'], 'formats': {'en': {'forms': {'meetingMeet': 'On Google Meet'}}}}
        connection, calls = self.connection(document)
        with self.assertRaises(messages.MessagesError) as refusal:
            messages._configure(connection, lambda value: value, pack, 'Synthetic pack')
        self.assertEqual(str(refusal.exception), 'messages_pack_meeting_words_missing:formats.en.forms.meetingPhone')
        self.assertFalse([call for call in calls if 'configure_message_pack' in call])
        pack['formats']['en']['forms']['meetingPhone'] = 'We call you'
        connection, calls = self.connection(document)
        self.assertEqual(messages._configure(connection, lambda value: value, pack, 'Synthetic pack'), {'revision': 2, 'digest': 'd' * 64})
        connection, calls = self.connection(None)
        self.assertEqual(messages._configure(connection, lambda value: value, {'languages': ['en']}, 'Synthetic pack')['revision'], 2)
