"""Chunk 02's gains G1, G1b, G3 and G7 on a real database (migration 065; contract docs/format-3-gains.md).

The SQL twin of `test_format_3_gains`: the same vectors (`tests/fixtures/format-3-gains/`) decided by the database,
the checkout's chosen kind through the real checkout, readiness per kind and the public read, the receipt facts and the
messages' state of a phone booking, the pack's meeting words, the private copy of a visit (G1b), the open direct
bookings per phone (G3; since chunk 04, RD-80/RD-89, no limit: `direct_open_limit` is dropped by 078), and the converted
website's calendar (G7) from the connection status to a Meet made by the real
worker on the website's own calendar with the grant 1.x stored, single and combined (Google is `httpx.MockTransport`).
All invented.
"""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import json

import httpx

from appointment_system import configuration
from appointment_system.configuration import Profile
from appointment_system.google_delivery import run_google_delivery_once
from appointment_system.google_oauth import Grant, RESOURCE_SCOPES, TOKEN, USERINFO
from appointment_system.google_resources import Resources
from appointment_system.serialization import fingerprint
from appointment_system.settings import BusinessSettings, Installation
from tools.checks.sql_target import literal
from .format_3_gains_cases import PLACE, ROOM
from .settings_v3_cases import base, provider, service
from .sql_settings_v3 import WEB, BookingV3Fixture, SettingsV3Fixture, booking_profile
from .test_google_resources import WEB as GOOGLE_WEB, cipher, spec
from psycopg.types.json import Jsonb
from .test_sql_meet_v3 import CLIENT as STAFF_CLIENT, MEET, NOTIFY, MeetV3Fixture
from .test_sql_meet_v3_dispatch import conference
from .plug_fixtures import install
from .test_sql_plug_leases import CLIENT as PLUG_CLIENT, PlugFixture, hexdigest as plug_hexdigest

OWNER = 'practice@example.test'
CALENDAR_SCOPES = sorted(RESOURCE_SCOPES['calendar'])
COMBINED_SCOPES = sorted(RESOURCE_SCOPES['calendar'] | RESOURCE_SCOPES['client_sheet'])
OWNER_EVENTS = '/calendar/v3/calendars/' + OWNER + '/events'
# Chunk 04 (RD-80/RD-89): `direct_open_limit(jsonb)` left the hooks (078 drops it; `DirectPerPhoneSQL` proves it gone).
FUNCTIONS = ("provider_calendar_resource(text)", "calendar_provider(text)",
             "settings_catalogue_valid(jsonb)", "public_catalogue_members(jsonb)")
HELPERS = ("service_meetings(jsonb,jsonb)", "meeting_ready(text,text)", "meeting_location_valid(jsonb)",
           "service_meeting_terms(jsonb,jsonb,text)", "meeting_words_line(text)", "message_pack_meeting_words(jsonb,jsonb)",
           "refuse_pack_without_meeting_words()")
LOGINS = ('appointment_system_web_access', 'appointment_system_company_access', 'appointment_system_provider_access',
          'appointment_system_staff_access', 'appointment_system_worker_access', 'appointment_system_public_read_access',
          'appointment_system_maintenance_access', 'appointment_system_backup_access')


def vectors(name):
    from pathlib import Path
    return json.loads((Path(__file__).parent / 'fixtures' / 'format-3-gains' / name).read_text(encoding='utf-8'))


def converted():
    """A converted one-provider website's saved document: its one provider is the legacy `default` (G2, G7)."""
    return base() | {'providers': [provider('default')], 'services': [service(owner='default')], 'offers': []}


class VectorsSQL(SettingsV3Fixture):
    def answer(self, statement):
        return self.db.scalar('SELECT ' + statement + ';')

    def test_every_settings_vector_is_decided_as_the_file_says(self):
        for file in ('meetings.json', 'direct-per-phone.json'):
            for case in vectors(file)['documents']:
                with self.subTest(file=file, case=case['name']):
                    valid = self.answer('appointment_system.validate_business_v3(' + literal(case['document']) + '::jsonb)')
                    self.assertEqual(valid, 't' if case['valid'] else 'f')

    def test_calendar_resource_vectors(self):
        data = vectors('calendar-resource.json')
        for case in data['provider_to_resource']:
            self.assertEqual(self.answer('appointment_system.provider_calendar_resource(' + literal(case['provider']) + ')'),
                             case['resource'])
        for case in data['resource_to_provider']:
            with self.subTest(case=case):
                self.use(converted() if case['default_saved'] else base(), rows=False)
                got = self.answer('appointment_system.calendar_provider(' + literal(case['resource']) + ')') or None
                self.assertEqual(got, case['provider'])
        self.assertEqual(self.answer('appointment_system.provider_calendar_resource(NULL) IS NULL'), 't')

    def test_pack_line_vectors(self):
        for case in vectors('meetings.json')['pack_words']:
            with self.subTest(case=case['name']):
                document = base()
                enabled = case.get('enabled') or [True] * len(case['meetings'])
                document['services'] = [service(identifier='s-' + str(n), enabled=on, **({} if kinds is None else {'meetings': kinds}))
                                        for n, (kinds, on) in enumerate(zip(case['meetings'], enabled))]
                pack = {'languages': case['languages'], 'formats': {lang: {'forms': case['forms'][lang]} for lang in case['forms']}}
                got = self.answer('appointment_system.message_pack_meeting_words(' + literal(pack) + '::jsonb,' +
                                  literal(document) + '::jsonb)') or None
                self.assertEqual(got, case['missing'])

    def test_the_hooks_answer_without_g9_members(self):
        # G9 (067 makes both hooks final): a document without the members is valid and serves nothing; an empty list
        # (here also without the document's languages) is refused. The members' own rules: test_sql_site_catalogue.
        self.assertEqual(self.answer("appointment_system.settings_catalogue_valid('{}'::jsonb)"), 't')
        for member in ('site_catalogue', 'reviews'):
            self.assertEqual(self.answer("appointment_system.settings_catalogue_valid(jsonb_build_object(" + literal(member) +
                                         ",'[]'::jsonb))"), 'f')
        self.assertEqual(self.answer('appointment_system.settings_catalogue_valid(NULL)'), 'f')
        self.assertEqual(self.db.value('SELECT appointment_system.public_catalogue_members(' + literal(base()) + '::jsonb);'), {})

    def test_hooks_and_helpers_are_owner_owned_closed_and_granted_to_no_login(self):
        for name in FUNCTIONS + HELPERS:
            with self.subTest(function=name):
                row = self.db.value("SELECT jsonb_build_array(pg_get_userbyid(p.proowner),p.prosecdef,p.provolatile,"
                                    "has_function_privilege('public',p.oid,'EXECUTE'),p.proconfig) FROM pg_proc p "
                                    "WHERE p.oid='appointment_system." + name + "'::regprocedure;")
                self.assertEqual(row[0], 'appointment_system_owner')
                self.assertFalse(row[3])
                self.assertEqual(row[4], ['search_path=pg_catalog, appointment_system, pg_temp'])
                if name in FUNCTIONS:
                    self.assertTrue(row[1], 'every hook is SECURITY DEFINER (gains section 13)')
                for login in LOGINS:
                    if self.db.scalar("SELECT to_regrole(" + literal(login) + ") IS NOT NULL;") == 't':
                        self.assertEqual(self.db.scalar("SELECT has_function_privilege(" + literal(login) + ",'appointment_system." +
                                                        name + "'::regprocedure,'EXECUTE');"), 'f', login)
        volatility = {name: self.db.scalar("SELECT provolatile FROM pg_proc WHERE oid='appointment_system." + name + "'::regprocedure;")
                      for name in FUNCTIONS}
        self.assertEqual(volatility, {'provider_calendar_resource(text)': 'i',
                                      'calendar_provider(text)': 's', 'settings_catalogue_valid(jsonb)': 'i',
                                      'public_catalogue_members(jsonb)': 'i'})

    def test_the_catalogue_names_a_provider_calendar_only_through_the_hooks(self):
        """Gains section 14's searches after 065: the five `'calendar_'||` functions now build no provider calendar for
        format 3 except the in-person copy branches (guarded by resource_calendars), and every `^calendar_` test left
        is the resource pattern itself (google_resource_owner, resource_scopes_valid, calendar_provider)."""
        built = self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p WHERE p.pronamespace="
                              "'appointment_system'::regnamespace AND p.prosrc ~ $q$'calendar_'\\s*\\|\\|$q$;")
        self.assertEqual(built, ['capture_in_person_calendar_revision', 'enqueue_in_person_calendar_revision',
                                 'entry_finish_google_delivery', 'provider_calendar_resource'])
        tested = self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p WHERE p.pronamespace="
                               "'appointment_system'::regnamespace AND p.prosrc ~ $q$\\^calendar_$q$;")
        self.assertEqual(tested, ['calendar_provider', 'google_resource_owner', 'resource_scopes_valid'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_class c WHERE c.relnamespace='appointment_system'::regnamespace "
                                        "AND c.relkind='v' AND pg_get_viewdef(c.oid) ~ $q$\\^calendar_$q$;"), '0')
        finish = self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.entry_finish_google_delivery("
                                "uuid,uuid,text,text,text,text,integer,text)'::regprocedure;")
        self.assertEqual(finish.count("'calendar_'||"), 1, 'only the in-person branch keeps the private map name')

    def test_a_save_keeps_the_new_members_and_refuses_an_empty_g9_member(self):
        document = base()
        document['services'] = [service(meetings=['google_meet', 'phone', 'in_person'], location=deepcopy(PLACE))]
        answer = self.save(document)
        self.assertIn('revision', answer)
        saved = self.db.value('SELECT appointment_system.current_business();')
        self.assertEqual((saved['services'][0]['meetings'], saved['services'][0]['location']),
                         (['google_meet', 'phone', 'in_person'], PLACE))
        self.refused('P0422', 'invalid business settings', self.save_statement(document | {'site_catalogue': []}))
        # Chunk 04 (RD-89, from the owner's RD-80): G3's `direct_per_phone` is no longer a member; before 076 this save
        # kept it (4).
        self.refused('P0422', 'invalid business settings', self.save_statement(document | {'direct_per_phone': 4}))
        self.assertNotIn('direct_per_phone', self.db.value('SELECT appointment_system.current_business();'))


class MeetingKindsSQL(BookingV3Fixture):
    """G1 through the real checkout: her account connected; her calendar connected unless a case says not."""

    def kinds(self, meetings, *, calendar=True, location=None, website=None, **document):
        doc = base() | document
        if website is not None:
            doc['location'] = website
        doc['services'] = [service(**({} if meetings is None else {'meetings': meetings}),
                                   **({} if location is None else {'location': location}))]
        self.document = doc
        self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
        self.use(doc)
        self.fill('asha', booking_profile())
        self.calendar('asha')
        if not calendar:
            self.forget_meet_calendars()
            self.db.sql('SELECT appointment_system.refresh_public_read();')
        return doc

    def read(self):
        return self.db.value('SELECT appointment_system.public_read_document();')

    def entry(self):
        return self.read()['providers'][0]['services'][0]

    def test_the_checkout_vectors(self):
        for case in vectors('meetings.json')['checkouts']:
            with self.subTest(case=case['name']):
                self.kinds(case['meetings'], calendar=case['calendar'], location=deepcopy(PLACE)
                           if case['meetings'] and 'in_person' in case['meetings'] else None)
                draft = self.draft(**case['body'])
                if case['code'] == 'reserved':
                    answer = self.reserve(draft)
                    self.assertEqual(answer['code'], 'reserved', answer)
                    snapshot = self.booking(answer['booking_id'])['service_snapshot']
                    self.assertEqual(snapshot['meeting'], case['chosen'])
                    self.assertEqual(snapshot['location'], PLACE if case['chosen'] == 'in_person' else None)
                    self.assertEqual(snapshot['meeting_platform'], {'google_meet': 'Google Meet', 'phone': 'Phone call',
                                                                    'in_person': PLACE['name']}[case['chosen']])
                else:
                    self.refused_booking(draft, case['code'])

    def test_a_service_without_meetings_reads_and_promises_as_before(self):
        self.kinds(None)
        entry = self.entry()
        self.assertEqual(set(entry), {'id', 'names', 'duration_minutes', 'pricing', 'preparation', 'promise'})
        self.assertNotIn('meetings', self.promised())
        self.assertEqual(self.read()['site']['location'], None)

    def test_the_read_lists_each_kind_and_whether_it_is_bookable_now(self):
        self.kinds(['google_meet', 'phone'])
        self.assertEqual(self.entry()['meetings'], [{'kind': 'google_meet', 'bookable': True}, {'kind': 'phone', 'bookable': True}])
        self.assertEqual(self.promised()['meetings'], ['google_meet', 'phone'])
        # Her calendar lapses: the Meet is no longer bookable, the call still is, so the service and she stay bookable.
        self.kinds(['google_meet', 'phone'], calendar=False)
        read = self.read()
        self.assertTrue(read['providers'][0]['booking'])
        self.assertEqual(read['providers'][0]['services'][0]['meetings'],
                         [{'kind': 'google_meet', 'bookable': False}, {'kind': 'phone', 'bookable': True}])
        self.assertIsNotNone(self.promise())
        # A service whose only kind is a Meet is not bookable without her calendar, and neither is she.
        self.kinds(['google_meet'], calendar=False)
        self.assertIsNone(self.promise())
        self.assertFalse(self.read()['providers'][0]['booking'])
        self.assertEqual(self.entry()['meetings'], [{'kind': 'google_meet', 'bookable': False}])
        self.assertEqual(self.available()['code'], 'service_unavailable')

    def test_a_service_s_own_place_is_served_beside_its_kinds(self):
        self.kinds(['in_person', 'phone'], location=deepcopy(ROOM), website=deepcopy(PLACE))
        self.assertEqual((self.entry()['location'], self.read()['site']['location']), (ROOM, PLACE))
        answer = self.reserve(self.draft(meeting='in_person'))
        self.assertEqual(self.booking(answer['booking_id'])['service_snapshot']['location'], ROOM)
        self.kinds(['in_person', 'phone'], website=deepcopy(PLACE))
        self.assertNotIn('location', self.entry())
        answer = self.reserve(self.draft(meeting='in_person'))
        self.assertEqual(self.booking(answer['booking_id'])['service_snapshot']['location'], PLACE)

    def test_a_page_that_read_other_kinds_is_told_the_promise_changed(self):
        self.kinds(['google_meet', 'phone'])
        old = self.promise()
        self.kinds(['google_meet', 'in_person'], location=deepcopy(PLACE))
        answer = self.reserve(self.draft(promise=old, meeting='phone'))
        self.assertEqual(answer['code'], 'promise_changed')
        self.assertEqual(answer['promise']['meetings'], ['google_meet', 'in_person'])

    def test_a_phone_booking_has_no_meeting_to_make_and_its_facts_name_the_kind(self):
        self.kinds(['google_meet', 'phone'])
        paid = self.paid(meeting='phone')
        jobs = self.db.value("SELECT jsonb_agg(kind ORDER BY kind) FROM appointment_system.delivery_jobs WHERE booking_id=" +
                             literal(paid['booking']) + ';')
        self.assertNotIn('booking_calendar', jobs)
        receipt = self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                                'WHERE id=' + literal(paid['booking']) + ';')
        self.assertEqual((receipt['meeting_mode'], receipt['meeting_state'], receipt['meet_url'], receipt['location']),
                         ('phone', 'not_created', None, None))
        facts = self.db.value("SELECT appointment_system.message_booking_facts(b,'{}'::jsonb) FROM appointment_system.bookings b WHERE id=" +
                              literal(paid['booking']) + ';')
        self.assertEqual(facts['meeting'], 'phone')
        for states, expected in ((['pay', 'meeting'], 'online+phone'), (['pay'], 'online')):
            self.assertEqual(self.db.scalar('SELECT appointment_system.message_state(' + literal(states) + '::jsonb,' +
                                            literal(facts) + '::jsonb);'), expected)
        # The Meet of the same service waits for her calendar as before.
        meet = self.paid(meeting='google_meet', start=self.at('11:00'), order='order_meet', payment='pay_meet')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_calendar' AND booking_id=" +
                                        literal(meet['booking']) + ';'), '1')

    def test_the_booking_policy_carries_the_read_from_one_source(self):
        """Ruling W-R1: `/api/booking-policy`'s `read` comes from what `/api/public-read` serves: the read login's
        `public_read()` answers `public_read_document()` and its digest, which Python sends as the body with its
        `revision`; the policy builds its booking part from the same functions (ruling T-R)."""
        self.assertEqual(self.db.scalar("SELECT prosrc ~ 'body:=appointment_system.public_read_document\\(\\);' AND "
                                        "prosrc ~ $q$'revision',appointment_system.settings_digest\\(body\\)$q$ FROM pg_proc "
                                        "WHERE oid='appointment_system.public_read()'::regprocedure;"), 't')
        for meetings in (['google_meet', 'phone'], None):
            with self.subTest(meetings=meetings):
                self.kinds(meetings)
                policy = self.db.value('SELECT appointment_system.public_policy();', role=WEB)
                body = self.db.value('SELECT appointment_system.public_read_document();')
                revision = self.db.scalar('SELECT appointment_system.settings_digest(' + literal(body) + '::jsonb);')
                # Ruling T-R (chunk 03, 069; build map 7.1): the read without `site_catalogue` and `reviews`, with the whole
                # read's revision.
                self.assertEqual(policy['read'], {key: value for key, value in body.items()
                                                  if key not in ('site_catalogue', 'reviews')} | {'revision': revision})
                entry = policy['read']['providers'][0]['services'][0]
                if meetings:
                    self.assertEqual(entry['meetings'], [{'kind': 'google_meet', 'bookable': True}, {'kind': 'phone', 'bookable': True}])
                else:
                    self.assertNotIn('meetings', entry)

    def test_each_kind_holds_one_state_name_and_internal_none(self):
        for meeting, name in (('google_meet', 'meet'), ('phone', 'phone'), ('in_person', 'visit'), ('internal', '-')):
            self.assertEqual(self.db.scalar("SELECT appointment_system.message_state('[\"meeting\"]'::jsonb," +
                                            literal({'meeting': meeting}) + '::jsonb);'), name)

    def test_a_pack_without_an_offered_kind_s_words_is_refused_and_names_the_line(self):
        self.kinds(['google_meet', 'phone'])
        before = self.db.scalar('SELECT count(*) FROM appointment_system.message_packs;')
        words = {'meetingMeet': 'On Google Meet'}
        # Security review 04 L2 (lane M, 080's `refuse_pack_link_outside_fragment`): a pack's private link is on the
        # pack's own site with the token only as the fragment `#k={linkKey}`; this made-up pack carries one so that only
        # the meeting words decide it.
        site = 'https://booking.example.com'
        pack = {'digest': 'e' * 64, 'languages': ['hi', 'en'], 'site': site,
                'links': {'myBooking': {'hi': site + '/my-booking#k={linkKey}', 'en': site + '/my-booking#k={linkKey}'}},
                'formats': {'hi': {'forms': dict(words)}, 'en': {'forms': dict(words)}}}
        refused = self.db.sql('INSERT INTO appointment_system.message_packs(revision,digest,pack,loaded_at,reason) VALUES(999,' +
                              literal('e' * 64) + ',' + literal(pack) + "::jsonb,clock_timestamp(),'Synthetic pack');", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('message pack missing formats.hi.forms.meetingPhone', refused.stderr)
        pack['formats']['hi']['forms']['meetingPhone'] = pack['formats']['en']['forms']['meetingPhone'] = 'We call you'
        self.db.sql('BEGIN;INSERT INTO appointment_system.message_packs(revision,digest,pack,loaded_at,reason) VALUES(999,' +
                    literal('e' * 64) + ',' + literal(pack) + "::jsonb,clock_timestamp(),'Synthetic pack');ROLLBACK;")
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_packs;'), before)


class DirectPerPhoneSQL(BookingV3Fixture):
    """G3, as chunk 04 changed it (RD-80, RD-89 once written; plan A2): her bookings paid at the consultation (payment
    online off; the owner's code switch off, so Python's passing Turnstile verdict) are not counted per number any more.
    Before 078 the third (absent member), fourth (`direct_per_phone` 3) or second (1) was refused `direct_limit_reached`;
    now the member is refused by the settings (076) and every one is booked."""

    def direct(self):
        doc = base()
        doc['providers'] = [provider(payment=dict(provider()['payment'], online=False))]
        self.document = doc
        self.use(doc)
        self.fill('asha', booking_profile())

    def booked(self, days, phone='+919876543212'):
        self.day = self.local_day(days)
        draft = self.draft(phone=phone)
        draft['payload']['turnstile'] = 'verified'
        return self.reserve(draft)['code']

    def test_one_number_books_any_number_of_open_direct_bookings(self):
        self.direct()
        self.assertEqual([self.booked(day) for day in (2, 3, 4, 5, 6)], ['reserved'] * 5)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE phone='+919876543212' "
                                        "AND payment_method='direct' AND state='confirmed' AND ends_at>now();"), '5')
        self.assertIsNone(self.db.value("SELECT to_jsonb(to_regprocedure('appointment_system.direct_open_limit(jsonb)'));"))

class PrivateCopySQL(MeetV3Fixture):
    """G1b: a format 3 visit with a provider the private map names queues 040's private copy; nothing else does."""

    def offer(self, meetings):
        doc = base()
        doc['services'] = [service(meetings=meetings, location=deepcopy(PLACE))]
        self.document = doc
        self.use(doc)
        self.fill('asha', booking_profile())
        self.calendar('asha')

    def copies(self, booking):
        return int(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_calendar' "
                                  "AND recipient_role='calendar' AND booking_id=" + literal(booking['booking']) + ';'))

    def test_a_mapped_visit_queues_her_private_copy_and_a_call_queues_nothing(self):
        self.offer(['in_person', 'phone', 'google_meet'])
        self.declare('asha')
        visit = self.paid(meeting='in_person')
        self.assertEqual(self.copies(visit), 1)
        job = self.db.value("SELECT payload FROM appointment_system.delivery_jobs WHERE kind='booking_calendar' AND booking_id=" +
                            literal(visit['booking']) + ';')
        self.assertEqual((job['service_snapshot']['meeting'], job['service_snapshot']['location'], job['resource_id']),
                         ('in_person', PLACE, 'asha'))
        call = self.paid(meeting='phone', start=self.at('11:00'), order='order_call', payment='pay_call')
        self.assertEqual(self.copies(call), 0)
        meet = self.paid(meeting='google_meet', start=self.at('10:00', self.local_day(3)), order='order_meet', payment='pay_meet')
        self.assertEqual(self.copies(meet), 1)

    def test_without_her_map_entry_a_visit_queues_nothing(self):
        self.offer(['in_person', 'phone'])
        self.assertEqual(self.copies(self.paid(meeting='in_person')), 0)

    def test_the_map_never_names_default_and_a_new_entry_names_an_active_or_draft_provider(self):
        listed = base() | {'providers': [provider(), provider('default'), provider('bina', status='draft', shown=False),
                                         provider('cara', status='archived', shown=False)]}
        notify = NOTIFY | {'default': OWNER}
        self.assertEqual(self.valid({'default': OWNER}, listed, notify), 'f')
        self.assertEqual(self.valid({'asha': NOTIFY['asha'], 'cara': NOTIFY['cara']}, listed), 't')
        self.with_providers()
        self.closed()
        self.addCleanup(self.opened)
        refused = self.db.sql(self.map_statement({'cara': NOTIFY['cara']}), check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('calendar mappings must match existing resources', refused.stderr)
        self.assertEqual(self.db.value(self.map_statement({'asha': NOTIFY['asha'], 'bina': NOTIFY['bina']}))['resource_calendars'],
                         {'asha': NOTIFY['asha'], 'bina': NOTIFY['bina']})


class ConvertedCalendarSQL(MeetV3Fixture):
    """G7: on a converted one-provider website (its provider is `default`), her calendar is the website's own
    `calendar` with the grant 1.x stored, alone or combined with the sheet; nothing about the grant changes."""

    def converted(self, combined=False, **state):
        self.document = converted()
        self.use(self.document, rows=False)
        self.resources('calendar', 'client_sheet')
        grant = str(uuid4())
        resources = "ARRAY['calendar','client_sheet']" if combined else "ARRAY['calendar']"
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,'
                    "encrypted_grant,grant_format,grant_expires_at,revoked_at,last_error_code) VALUES(" + literal(grant) +
                    ",'client'," + literal(OWNER) + ",'synthetic-owner'," + literal(STAFF_CLIENT) + ',' + resources + ',' +
                    literal(COMBINED_SCOPES if combined else CALENDAR_SCOPES) + '::jsonb,' + literal('x' * 120) + ",'v1'," +
                    literal(state.get('expires')) + ',' + literal(state.get('revoked')) + ',' + literal(state.get('error')) + ');'
                    "UPDATE appointment_system.google_resources SET grant_id=" + literal(grant) + " WHERE resource IN ('calendar'" +
                    (",'client_sheet'" if combined else '') + ');')
        return grant

    def ready(self):
        return self.db.scalar("SELECT appointment_system.meeting_ready('default','google_meet');")

    def test_readiness_and_the_owner_s_pages_name_provider_default(self):
        for combined in (False, True):
            with self.subTest(combined=combined):
                self.db.sql('TRUNCATE appointment_system.google_resources,appointment_system.google_resource_grants CASCADE;')
                self.converted(combined)
                self.assertEqual(self.ready(), 't')
                self.assertEqual(self.db.scalar("SELECT appointment_system.meeting_ready('default','phone');"), 't')
                status = {item['resource']: item for item in self.google_status()}
                self.assertEqual((status['calendar']['provider_id'], status['calendar']['names']),
                                 ('default', self.document['providers'][0]['names']))
                self.assertNotIn('provider_id', status['client_sheet'])
                providers = self.db.value('SELECT appointment_system.plug_providers(' + literal(self.token) + ');', role='abs_company')
                self.assertEqual(providers['providers'][0]['calendar'],
                                 {'resource': 'calendar', 'connected': True, 'reconnect_required': False})
        self.db.sql("UPDATE appointment_system.google_resource_grants SET last_error_code='google_reconnect_required';")
        self.assertEqual(self.ready(), 'f')
        # Under any other document the website's calendar belongs to no provider, as before.
        self.use(base(), rows=False)
        self.assertNotIn('provider_id', {item['resource']: item for item in self.google_status()}['calendar'])

    def test_a_lapsed_combined_grant_approved_again_gives_the_calendar_its_own_grant(self):
        """[CR-S13]: re-approving the website's calendar (as `connections.link` does) gives a grant for `calendar` alone;
        her Meets work again and the spreadsheet's own lapse shows on its own row until it is approved again."""
        old = self.converted(True, error='google_reconnect_required')
        self.assertEqual(self.ready(), 'f')
        attempt, grant, state, browser = str(uuid4()), str(uuid4()), uuid4().hex * 2, uuid4().hex * 2
        # The attempt as the plug's connection link starts it (since 064 no login calls start_resource_consent itself);
        # what is proved here is the consent's finish for `calendar`.
        self.assertIsNotNone(self.db.value('SELECT appointment_system.start_resource_consent(' + ','.join(literal(value) for value in (
            'company', self.token, self.csrf, STAFF_CLIENT, attempt, 'calendar', state, browser, 'encrypted-attempt' * 20, grant,
            STAFF_CLIENT)) + ');'))
        self.assertEqual(self.company._call('SELECT appointment_system.consume_resource_consent(%s,%s,%s)',
                                            ('company', state, browser))['resource'], 'calendar')
        self.assertTrue(self.company._call('SELECT appointment_system.stage_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)',
            ('company', attempt, state, 'synthetic-owner', OWNER, 'encrypted-grant' * 20, Jsonb(CALENDAR_SCOPES), None)))
        self.assertEqual(self.company._call('SELECT appointment_system.finish_resource_consent(%s,%s,%s,%s)',
                                            ('company', self.token, self.csrf, attempt))['code'], 'saved')
        rows = self.db.value("SELECT jsonb_object_agg(r.resource,jsonb_build_array(g.id::text,g.resources,g.last_error_code)) "
                             "FROM appointment_system.google_resources r JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id;")
        self.assertEqual(rows['calendar'][1:], [['calendar'], None])
        self.assertNotEqual(rows['calendar'][0], old)
        self.assertEqual(rows['client_sheet'], [old, ['calendar', 'client_sheet'], 'google_reconnect_required'])
        self.assertEqual(self.ready(), 't')
        status = {item['resource']: item for item in self.google_status()}
        self.assertEqual((status['calendar']['reconnect_required'], status['client_sheet']['reconnect_required']), (False, True))

    def test_a_lapsed_calendar_grant_is_marked_and_due_only_while_default_is_listed(self):
        for listed, marked in ((False, 0), (True, 1)):
            with self.subTest(listed=listed):
                self.db.sql('TRUNCATE appointment_system.google_resources,appointment_system.google_resource_grants CASCADE;')
                grant = self.converted(expires=self.db.scalar("SELECT (clock_timestamp()+interval '1 hour')::text;"))
                if not listed:
                    self.use(base(), rows=False)
                due = self.db.value("SELECT coalesce(jsonb_agg(due),'[]'::jsonb) FROM appointment_system.recovery_due_work "
                                    "WHERE lane='maintenance' AND resource='temporary' AND due>clock_timestamp()+interval '50 minutes' "
                                    "AND due<clock_timestamp()+interval '70 minutes';")
                self.assertEqual(len(due), marked)
                self.db.sql("UPDATE appointment_system.google_resource_grants SET grant_expires_at=clock_timestamp()-interval '1 second';")
                self.assertEqual(int(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();')), marked)
                self.assertEqual(self.db.scalar('SELECT last_error_code FROM appointment_system.google_resource_grants WHERE id=' +
                                                literal(grant) + ';') or None, 'google_reconnect_required' if marked else None)



class ConvertedLinkSQL(PlugFixture):
    """Build map request P9 (G7) in `plug_open`: a converted website's client owner asks the approval link of the website's
    own `calendar` (the one person's calendar), never `calendar_default`, and only while it needs approving again."""

    def setUp(self):
        super().setUp()
        document = converted()
        version = fingerprint(document)
        self.db.sql('TRUNCATE appointment_system.google_resource_grants CASCADE;'
                    "DELETE FROM appointment_system.google_resources WHERE resource='calendar';"
                    'UPDATE appointment_system.plug_state SET writes_per_minute=600,requests_per_hour=6000;'
                    'INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' + literal(version) + ',' +
                    literal(document) + '::jsonb) ON CONFLICT DO NOTHING;UPDATE appointment_system.intake_settings SET policy_version=' +
                    literal(version) + ' WHERE singleton;')
        self.addCleanup(self.db.sql, "DELETE FROM appointment_system.google_resources WHERE resource='calendar';"
                                     'TRUNCATE appointment_system.google_resource_grants CASCADE;')
        self.addCleanup(install, self.db, self.declared, self.document)

    def calendar(self, error=None):
        grant = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,'
                    "encrypted_grant,grant_format,last_error_code) VALUES(" + literal(grant) + ",'client'," + literal(OWNER) +
                    ",'synthetic-owner'," + literal(PLUG_CLIENT) + ",ARRAY['calendar','client_sheet']," + literal(COMBINED_SCOPES) +
                    "::jsonb," + literal('x' * 120) + ",'v1'," + literal(error) + ');'
                    "DELETE FROM appointment_system.google_resources WHERE resource='calendar';"
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,grant_id) '
                    "VALUES('calendar'," + literal(OWNER) + ',' + literal(PLUG_CLIENT) + ',' + literal('{' + PLUG_CLIENT + '}') +
                    '::text[],' + literal(grant) + ');')

    def link(self, resource, role='client_owner'):
        return self.open(action='connections.link', resource=resource, role=role, operation=str(uuid4()),
                         grants=None if role == 'master' else ['bookings.change', 'bookings.see'],
                         sid=plug_hexdigest(), digest=plug_hexdigest())['code']

    def test_the_one_person_s_calendar_is_the_website_s_own(self):
        self.calendar('google_reconnect_required')
        self.assertEqual(self.link('calendar'), 'ok')
        for resource in ('calendar_default', 'client_sheet', 'agency_sheet'):
            self.assertEqual(self.link(resource), 'not_allowed')
        self.calendar()
        self.assertEqual(self.link('calendar'), 'not_allowed')
        self.assertEqual(self.link('calendar', role='master'), 'ok')


class ConvertedMeetSQL(MeetV3Fixture):
    """G7's proof (gains section 8): the converted website's next booking gets its Meet on the website's own calendar
    with no new approval, through the real worker, with the 1.x grant single and combined. The booking is made through
    the real checkout for the converted website's provider `default` (its profile row, account and readiness; 066)."""

    def bind(self, combined):
        facts = self.installed()
        document = converted()
        bound = patch.object(configuration, '_profile', Profile(Installation.parse(facts),
                                                                BusinessSettings.parse(document, allow_default=True)))
        bound.start()
        self.addCleanup(bound.stop)
        registry = spec()
        self.registry = Resources(registry, cipher(), transport=httpx.MockTransport(self.google))
        self.assertEqual(self.db.scalar('SELECT appointment_system.configure_google_resources(' + literal(self.registry.metadata()) +
                                        '::jsonb);'), 't')
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.google_workbooks,appointment_system.google_resources,'
                                     'appointment_system.google_resource_grants CASCADE;')
        resources = ('calendar', 'client_sheet') if combined else ('calendar',)
        scopes = RESOURCE_SCOPES['calendar'] | (RESOURCE_SCOPES['client_sheet'] if combined else frozenset())
        grant = Grant('client', '123456789', OWNER, 'synthetic-owner-refresh', frozenset(scopes), None, resources)
        identifier = str(uuid4())
        sealed = cipher().seal(identifier, GOOGLE_WEB, grant)
        args = ['calendar', 0, identifier, grant.subject, grant.email, GOOGLE_WEB]
        self.assertEqual(self.db.scalar('SELECT appointment_system.install_resource_grant(' + ','.join(literal(a) for a in args) +
                                        ',ARRAY[' + ','.join(literal(r) for r in resources) + ']::text[],' +
                                        literal(sorted(scopes)) + '::jsonb,' + literal(sealed) + ",NULL,'v1');"), 't')
        self.services = SimpleNamespace(resources=self.registry)
        self.scopes = sorted(scopes)
        return identifier

    def google(self, request):
        self.requests.append(request)
        url = str(request.url).split('?')[0]
        if url == TOKEN:
            return httpx.Response(200, json={'access_token': 'synthetic-owner', 'expires_in': 3600, 'token_type': 'Bearer',
                                             'scope': ' '.join(self.scopes)})
        if url == USERINFO:
            return httpx.Response(200, json={'sub': '123456789', 'email': OWNER, 'email_verified': True})
        self.assertTrue(request.url.path.startswith(OWNER_EVENTS), request.url.path)
        if request.method == 'POST':
            self.created = json.loads(request.content) | {'organizer': {'email': OWNER}, 'etag': '"synthetic-etag"', 'status': 'confirmed'}
        if self.created is None:
            return httpx.Response(404)
        return httpx.Response(200, json=self.created | {'conferenceData': conference('success')})

    def converted_booking(self):
        """A booking of the converted website's provider `default` through the real checkout (066 admits her profile row;
        her calendar is the website's own `calendar`, bound above), confirmed, with its Meet job as a confirmation queues
        it."""
        self.use(converted())
        self.fill('default', booking_profile())
        self.accounts.pop('asha', None)
        self.connect_account('default', 'SyntheticMerchantDefault')
        held = self.draft(promise=self.promise('default'))
        answer = self.reserve(held)
        self.assertEqual(answer['code'], 'reserved', answer)
        booking = answer['booking_id']
        self.assertEqual(self.db.scalar('SELECT resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';'), 'default')
        self.db.sql("UPDATE appointment_system.bookings SET state='confirmed' WHERE id=" + literal(booking) + ';'
                    "INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision) VALUES(gen_random_uuid()," +
                    literal(booking) + ",'booking_calendar','calendar',1);")
        return {'booking': booking}

    def test_the_next_meet_goes_on_the_website_s_own_calendar_with_the_grant_1x_stored(self):
        for combined in (False, True):
            with self.subTest(combined=combined):
                self.requests, self.created = [], None
                self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;'
                            'TRUNCATE appointment_system.google_workbooks,appointment_system.google_resources,'
                            'appointment_system.google_resource_grants CASCADE;')
                self.use(self.document)
                self.fill('asha', booking_profile())
                grant = self.bind(combined)
                before = self.db.value('SELECT jsonb_build_array(resources,scopes,encrypted_grant,owner_email) FROM '
                                       'appointment_system.google_resource_grants WHERE id=' + literal(grant) + ';')
                booking = self.converted_booking()
                job = self.calendar_job(booking, 'booking_calendar', 1)
                result = run_google_delivery_once(self.worker, self.services, transport=httpx.MockTransport(self.google), resource='calendar')
                self.assertEqual(result, {'processed': 1, 'state': 'done'})
                self.assertEqual(self.meetings(booking), [[1, 'ready', MEET]])
                self.assertEqual(self.job_row(job)['state'], 'completed')
                events = [request for request in self.requests if 'calendar' in request.url.path]
                self.assertTrue(events)
                self.assertTrue(all(request.url.path.startswith(OWNER_EVENTS) for request in events))
                made = json.loads([request for request in events if request.method == 'POST'][0].content)
                self.assertEqual(made['extendedProperties']['private']['resource'], 'default')
                after = self.db.value('SELECT jsonb_build_array(resources,scopes,owner_email) FROM appointment_system.google_resource_grants '
                                      'WHERE id=' + literal(grant) + ';')
                self.assertEqual(after, [before[0], before[1], before[3]], 'the stored grant keeps its resources, scopes and owner')
                self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.google_resource_attempts;"), '0',
                                 'no new approval was asked')
