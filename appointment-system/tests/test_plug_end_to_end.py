"""The plug end to end on a real database (contract `docs/room-plug.md`; plan chunk 01 §19.4), all invented.

The 2.0 application runs in this process (`application.create_application`) on an owned test target migrated to 064:
the real plug wiring from its hosting values (`plug_routes.wiring_from_environment`), the real company settings from
theirs (`service_control.settings_from_environment`), the company login through a real psycopg connection (only the
socket is test-only), the provider login through the isolated store, and the engine's own pretend Google (signed
tokens over a mock transport). The room is `tests/plug_room.py` (its signer); its signed request is the website's only
evidence of who is acting (RD-48). The installation is format 3 with three providers whose bookings are made through the
engine's own format 3 checkout (direct payment, so no payment provider is involved).

Each test is one journey; the clock is moved only by moving the database's own times backwards (`Website.advance`).
`Website` is the fixture the other end-to-end modules (Google, restore and removal, the operator) build on.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, time as clock, timedelta
import json
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from appointment_system import configuration
from appointment_system.configuration import Profile
from appointment_system.serialization import canonical, fingerprint
from appointment_system.settings import BusinessSettings, Installation
from tools.checks.sql_target import SQLTarget, literal
from . import plug_room as room
from .fixtures import installation
from .plug_fixtures import install, provider_login, standard, with_provider
from .sql_settings_v3 import booking_profile
from .test_owner_operations import base

PROVIDERS = ('asha', 'meera', 'kavya')
CALENDARS = {name: name + '@example.test' for name in PROVIDERS}
GOOGLE_CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
WEB = 'appointment_system_web'
COMPANY = 'abs_company'
ZONE = ZoneInfo('Asia/Kolkata')
STARTS = ('10:00', '10:30', '11:00', '11:30', '12:00')
FEATURES = sorted(('bookings.see', 'bookings.change', 'hours.see', 'hours.change', 'fees.see', 'fees.change',
                   'inquiries.see', 'inquiries.answer', 'payments.see', 'booking.change', 'website.see', 'website.change'))
# Every table a journey writes, emptied before each test (the installation itself stays).
EMPTY = ('TRUNCATE appointment_system.control_restore_operations CASCADE;'
         'TRUNCATE appointment_system.plug_requests,appointment_system.plug_leases,appointment_system.plug_sign_outs,'
         'appointment_system.control_company_sessions,appointment_system.provider_sessions,'
         'appointment_system.google_resource_connect_links,appointment_system.google_resource_owner_links,'
         'appointment_system.google_resource_attempts,appointment_system.google_workbooks,'
         'appointment_system.google_workbook_volumes,'
         'appointment_system.resource_closure_actions,appointment_system.staff_calendar_actions,'
         'appointment_system.sheet_current_records,appointment_system.message_jobs,appointment_system.bookings,'
         'appointment_system.checkout_contexts,appointment_system.checkout_admissions,'
         'appointment_system.request_limits CASCADE;'
         'DELETE FROM appointment_system.google_resources;DELETE FROM appointment_system.google_resource_grants;'
         'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;'
         'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL,'
         'sessions_after=NULL,rotation_due_since=NULL,shut_kids=NULL,seen_kids=NULL,seen_kids_at=NULL;'
         'UPDATE appointment_system.control_product_state SET winning_operation=NULL,enabled=true,requested_enabled=true;'
         'DELETE FROM appointment_system.control_command_progress;DELETE FROM appointment_system.control_publications;'
         'DELETE FROM appointment_system.control_operations;')


def document():
    """Format 3 with three bookable providers (Asha, Meera, Kavya), each with one service, paid directly to them
    (no payment provider), meetings arranged by the team (no Google calendar needed to be bookable)."""
    value = base()
    first, service = value['providers'][0], value['services'][0]
    for name in PROVIDERS[1:]:
        provider = deepcopy(first)
        provider.update(id=name, names={'hi': name.title() + ' जी', 'en': name.title() + ' ji'})
        provider['seller'].update(legal_name={language: name.title() + ' Sharma' for language in value['languages']},
                                  receipt_prefix=name[:2].upper(), email=CALENDARS[name])
        value['providers'].append(provider)
        value['services'].append(deepcopy(service) | {'id': name + '-first', 'provider_id': name})
    for provider in value['providers']:
        provider['payment'] = {'online': False, 'direct_note': provider['payment']['direct_note']}
    value['site']['online_payment'] = False
    value['meeting'] = 'internal'
    return BusinessSettings.parse(value).document


def declared():
    value = installation() | {'resource_notifications': dict(CALENDARS), 'resource_calendars': dict(CALENDARS)}
    value['database_targets']['web']['role'] = WEB
    return with_provider(value)


def keys(purpose, byte):
    from .test_application import protection
    return canonical(protection(purpose, byte)).decode()


def hosting():
    """The website's hosting values for the plug, its company login and its two session rings (contract §21)."""
    return room.hosting() | {
        'BOOKING_COMPANY_SESSION_KEYS': keys('company-session', 11),
        'BOOKING_PROVIDER_SESSION_KEYS': keys('provider-session', 12),
        'BOOKING_COMPANY_DATABASE_URL': 'host=localhost port=5432 dbname=postgres user=abs_company '
                                        'password=synthetic-test-only sslmode=verify-full',
        'BOOKING_GOOGLE_CLIENT_ID': GOOGLE_CLIENT}


class Person:
    """Someone in the room: their id, role, provider and granted features (people live only in the room, RD-48)."""

    def __init__(self, role, provider=None, *, grants=None):
        self.sub, self.role, self.provider = str(uuid4()), role, provider
        self.grants = None if role == 'master' else (FEATURES if grants is None else sorted(grants))


class Session:
    """One room session of one person: its id, its start and its end, carried by every token of it (contract §2)."""

    def __init__(self, person, *, started=60, length=3600):
        now = int(time.time())
        self.person, self.sid = person, uuid4().hex + uuid4().hex
        self.sst, self.sxp = now - started, now - started + length


class GooglePretend:
    """The engine's own pretend Google: Google's token, certificate and user-information answers, signed with a
    test key (`tests/test_google_oauth.py`), over httpx's mock transport. Nothing leaves this process."""

    def __init__(self):
        from appointment_system.google_oauth import CERTS, TOKEN, USERINFO, scopes_for_resource
        from . import test_google_oauth as signed
        signed.GoogleOAuthTests.setUpClass()
        self.signer, self.cert = signed.GoogleOAuthTests(), signed.GoogleOAuthTests.cert
        self.certs, self.token, self.userinfo, self.scopes = CERTS, TOKEN, USERINFO, scopes_for_resource
        self.calls, self.pending, self.asked, self.accounts, self.failing = [], None, None, {}, False

    def expect(self, authorization_url, resource, email):
        """The approver at Google's screen for `resource`, signed in as `email`; answers the attempt's state."""
        query = parse_qs(urlsplit(authorization_url).query)
        self.pending, self.asked = (query['nonce'][0], resource, email), query['scope'][0].split()
        self.accounts[resource] = email
        return query['state'][0]

    def account(self, resource):
        return {'sub': 'google-' + resource, 'email': self.accounts[resource], 'email_verified': True}

    def __call__(self, request):
        """Google's answers. Each resource's tokens name it (`access-<resource>`, `refresh-<resource>`), so a later
        refresh and user-information read answer for the account that approved it."""
        self.calls.append(str(request.url))
        if str(request.url) == self.certs:
            return httpx.Response(200, json={'synthetic': self.cert})
        if str(request.url) == self.token:
            form = parse_qs(request.content.decode())
            if form.get('grant_type') == ['refresh_token']:
                resource = form['refresh_token'][0].removeprefix('refresh-')
                return httpx.Response(200, json=dict(access_token='access-' + resource, token_type='Bearer',
                                                     expires_in=3600, scope=' '.join(sorted(self.scopes(resource)))))
            if self.failing:
                return httpx.Response(400, json={'error': 'invalid_grant'})
            nonce, resource, email = self.pending
            claims = dict(iss='https://accounts.google.com', aud=GOOGLE_CLIENT, nonce=nonce, iat=int(time.time()) - 1,
                          exp=int(time.time()) + 3600, **self.account(resource))
            return httpx.Response(200, json=dict(
                id_token=self.signer.signed(claims), access_token='access-' + resource,
                refresh_token='refresh-' + resource, token_type='Bearer', expires_in=3600,
                scope=' '.join(sorted(self.scopes(resource)))))
        if str(request.url) == self.userinfo:
            resource = request.headers.get('authorization', '').removeprefix('Bearer access-')
            return httpx.Response(200, json=self.account(resource))
        raise AssertionError('An undeclared Google address was called.')


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class Website(unittest.TestCase):
    """A format 3 website with three providers, its plug configured, on an owned target migrated to 064 and
    started with `--native-socket`."""

    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()
        cls.db.native_socket()
        cls.declared, cls.document = declared(), document()
        cls._profile = patch.object(configuration, '_profile', Profile(Installation.parse(cls.declared),
                                                                     BusinessSettings.parse(cls.document)))
        cls._profile.start()
        try:
            cls.install()
            cls.application()
        except BaseException:
            cls._profile.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.http.close()
        cls.browser.close()
        cls._profile.stop()

    @classmethod
    def install(cls):
        db = cls.db
        # Whatever an earlier module on this target left; the standard installation is put back after.
        install(db, cls.declared, cls.document)
        cls.addClassCleanup(standard, db)
        for login, purpose in ((WEB, 'web'), (COMPANY, 'company'), ('abs_maintenance', 'maintenance'),
                               ('abs_worker', 'worker')):
            db.scalar('SELECT appointment_system.provision_login(' + literal(login) + ',' + literal(purpose) + ');')
        provider_login(db)
        db.scalar('SELECT appointment_system.plug_provision_identities();')
        hours = booking_profile()
        for name in PROVIDERS:
            db.sql('UPDATE appointment_system.provider_profiles SET hours=' + literal(hours['hours']) + '::jsonb,'
                   'contact_hours=' + literal(hours['contact_hours']) + '::jsonb,contact=' + literal(hours['contact']) +
                   '::jsonb,answering_phone=true WHERE provider_id=' + literal(name) + ';')

    @classmethod
    def application(cls):
        from appointment_system.application import create_application
        from appointment_system.google_oauth import GoogleOAuth, GrantCipher, OAuthSettings, resource_owners, resource_roles
        from appointment_system.google_resources import ResourceCipher, Resources
        from appointment_system.keys import KeyRing
        from appointment_system.plug_routes import wiring_from_environment
        from appointment_system.secret_configuration import booking_settings
        from appointment_system.service_control import settings_from_environment
        from appointment_system.studio import StudioServices
        from .sql_store import IsolatedStore
        from .test_application import Reader, environment, protection
        from .test_sql_company_http import Bridge

        facts = installation()

        def ring(purpose, byte):
            return KeyRing.parse(protection(purpose, byte), installation_id=facts['installation_id'],
                                 environment='test', purpose=purpose)
        cls.google = GooglePretend()
        names = sorted(resource_roles())
        spec = dict(version=1, installation_id=facts['installation_id'], environment='test',
                    purpose='google-resource-connections',
                    clients=[dict(client_id=GOOGLE_CLIENT, client_secret='synthetic-secret', kind='web')],
                    resources={name: dict(owner_email=resource_owners()[resource_roles()[name]],
                                          active_client=GOOGLE_CLIENT, retained_clients=[GOOGLE_CLIENT])
                               for name in names})
        cls.registry = Resources(spec, ResourceCipher(ring('google-resource-grant', 13)),
                                 transport=httpx.MockTransport(cls.google))
        cls.metadata = cls.registry.metadata()
        studio = StudioServices(GoogleOAuth(OAuthSettings(GOOGLE_CLIENT, 'synthetic-secret', facts['origin'])),
                                GrantCipher(GOOGLE_CLIENT, ring('google-grant', 6)), cls.registry)
        cls.hosting = hosting()
        company = settings_from_environment(environment=cls.hosting)
        if company is None:
            raise AssertionError('The company settings did not load from their hosting values.')
        cls.company_database = Bridge(cls.db)
        cls.wakes = []

        class Wake:
            def publish(self):
                cls.wakes.append('wake')
                return True
        stores = dict(provider=IsolatedStore(cls.db, 'abs_provider'), web=IsolatedStore(cls.db, WEB))

        def build(hosting_values):
            """The application as one deployment with these hosting values (a redeploy makes a new one)."""
            plug = wiring_from_environment(hosting_values, company_settings=company, company=cls.company_database,
                                           portal_store=stores['provider'], studio=studio, publisher=None,
                                           wake=Wake(), release='2.0.0-rc.1')
            if plug is None:
                raise AssertionError('The plug did not configure from its hosting values.')
            app = create_application(
                stores['web'], booking_settings(environment()), verified_client_address=lambda request: '127.0.0.1',
                studio_services=studio, company_settings=company, company_database=cls.company_database,
                projection_reader=Reader(True), wake_publisher=Wake(), plug=plug)
            return plug, app
        cls.build = staticmethod(build)
        cls.plug, cls.app = build(cls.hosting)
        cls.http = TestClient(cls.app, base_url=facts['origin'], follow_redirects=False)
        cls.browser = TestClient(cls.app, base_url=facts['origin'], follow_redirects=False)

    def rotate(self, key=None):
        """The room's signing key rotated (contract §21): the website redeployed holding only the next key, and the
        room signing with it from now on."""
        key = key or (room.NEXT_KEY if self.room_key is room.KEY else room.KEY)
        _, app = self.build(self.hosting | room.hosting(key))
        self.app, self.room_key = app, key
        self.http = TestClient(app, base_url=room.WEBSITE_ORIGIN, follow_redirects=False)
        self.addCleanup(self.http.close)

    def setUp(self):
        self.room_key, self.http, self.app = room.KEY, type(self).http, type(self).app
        self.db.sql(EMPTY)
        self.db.scalar('SELECT appointment_system.configure_google_resources(' + literal(self.metadata) + '::jsonb);')
        # A journey sends more writes in a minute than a person would: the operator's limits are raised for it
        # (contract §5, `tools/plug.py limits`); the limits themselves are P1's tests.
        self.db.value('SELECT appointment_system.plug_operator_limits(6000,600,100000);', role='abs_maintenance')
        self.google.calls.clear()
        self.google.failing = False
        self.wakes.clear()
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.sheet_current_records;')

    # ---- the room's requests ----
    def send(self, session, action, body=None, *, raw=None, now=None):
        """One request of the room for `session`."""
        person = session.person
        headers, content = room.request(action, raw if raw is not None else (body or {}), key=self.room_key,
                                        role=person.role, sub=person.sub, provider=person.provider,
                                        grants=person.grants, sid=session.sid, start=session.sst, sxp=session.sxp,
                                        now=now)
        return self.http.post(room.PREFIX + action, content=content, headers=headers)

    def ok(self, session, action, body=None, *, status=200, **options):
        answer = self.send(session, action, body, **options)
        self.assertEqual(answer.status_code, status, (action, answer.text))
        return answer.json()

    def refused(self, session, action, body=None, *, code, status, **options):
        answer = self.send(session, action, body, **options)
        self.assertEqual((answer.status_code, answer.json()), (status, {'code': code}), action)
        return answer

    # ---- the database's own record ----
    def record(self, action):
        """The last request of an action in `plug_requests` (contract §20)."""
        return self.db.value('SELECT to_jsonb(r) FROM appointment_system.plug_requests r WHERE action=' + literal(action)
                             + ' ORDER BY received_at DESC LIMIT 1;')

    def lease(self, session):
        """The session's newest lease (the website keeps only a digest of the room's session id)."""
        from appointment_system.plug_token import sid_digest
        return self.db.value('SELECT to_jsonb(l) FROM appointment_system.plug_leases l WHERE sid=' +
                             literal(sid_digest(session.sid)) + ' ORDER BY created_at DESC LIMIT 1;')

    def count(self, table, where='true'):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.' + table + ' WHERE ' + where + ';'))

    def advance(self, seconds, *, tables=None):
        """The clock moved on `seconds`: every time a journey depends on (leases and their session rows, links and
        attempts) moved back by that much, except the room session's own start and end, `sst` and `sxp` (every token
        of the session carries them)."""
        shift = "interval '" + str(seconds) + " seconds'"
        plan = tables or {
            'plug_leases': ('created_at', 'last_used_at', 'fresh_until'),
            'control_company_sessions': ('created_at', 'last_used_at', 'fresh_until'),
            'provider_sessions': ('created_at', 'last_used_at', 'fresh_until'),
            'google_resource_connect_links': ('created_at', 'expires_at'),
            'google_resource_owner_links': ('created_at', 'expires_at'),
            'google_resource_attempts': ('created_at', 'expires_at')}
        self.db.sql(''.join('UPDATE appointment_system.' + table + ' SET ' + ','.join(
            column + '=' + column + '-' + shift for column in columns) + ';' for table, columns in plan.items()))

    # ---- bookings, made through the engine's own format 3 checkout ----
    def day(self, days):
        return date.fromisoformat(self.db.scalar(
            "SELECT ((clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+" + str(days) + ')::text;'))

    def at(self, local, days):
        return datetime.combine(self.day(days), clock.fromisoformat(local), ZONE).isoformat()

    def book(self, provider, days, local='10:00', *, email=None):
        """A visitor books `provider` through the public checkout (direct payment, Turnstile passed); answers the
        booking's id, its slot claim, its number and its reference (the checkout's request id)."""
        service = provider + '-first'
        promise = self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.booking_promise('
                                 + literal(provider) + ',' + literal(service) + '));')
        context, request, receipt = str(uuid4()), str(uuid4()), uuid4().hex * 2
        self.db.sql('SELECT appointment_system.api_create_context(' + literal(context) + ',' + literal(uuid4().hex * 2)
                    + ');', role=WEB)
        # Each visitor has their own number: the engine limits direct bookings per phone.
        phone = '+9198' + str(int(uuid4().int % 10 ** 8)).zfill(8)
        payload = {'request_id': request, 'full_name': 'Synthetic Visitor', 'phone': phone,
                   'service_id': service, 'starts_at': self.at(local, days), 'questions': 1, 'birth_date': '1990-04-12',
                   'birth_time': '06:30', 'birth_place': 'Synthetic town', 'notes': '', 'normalization_version': 3,
                   'promise': promise, 'booking_for': 'self', 'language': 'hi'}
        if email:
            payload['email'] = email
        digest = fingerprint(payload)
        values = ','.join(literal(value) for value in (context, request, receipt, digest))
        self.assertEqual(self.db.scalar('SELECT appointment_system.admit_checkout(' + values + ');', role=WEB), 'pending')
        answer = self.db.value('SELECT appointment_system.reserve_configured_checkout(' + values + ',' +
                               literal(payload | {'turnstile': 'verified'}) + '::jsonb,NULL);', role=WEB)
        self.assertEqual(answer['code'], 'reserved', answer)
        row = self.db.value("SELECT jsonb_build_object('state',b.state,'number',b.booking_number,'claim',c.id) FROM "
                            'appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id '
                            'AND c.released_at IS NULL WHERE b.id=' + literal(answer['booking_id']) + ';')
        self.assertEqual(row['state'], 'confirmed')
        return {'booking': answer['booking_id'], 'claim': row['claim'], 'number': row['number'], 'reference': request,
                'day': str(self.day(days)), 'provider': provider}

    def case(self, booking, reason='payment_mismatch'):
        """A payment review case on a booking, as the payment lane records one (written directly: these bookings are
        paid to the provider, so no payment provider raises one)."""
        identifier = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.payment_cases(id,booking_id,event_key,reason) VALUES(' +
                    literal(identifier) + ',' + literal(booking['booking']) + ',' + literal('synthetic:' + identifier) +
                    ',' + literal(reason) + ');')
        return identifier


class Journeys(Website):
    """Every action lane P builds for each role (contract §8, §15.2; room map §9.2), with real bookings and the booking
    each request concerned resolved into `plug_requests` from its claim, reference or case."""

    def switch(self):
        """The booking switch's generation and revision, as part B's `site.state` will carry them (read directly)."""
        return self.db.value("SELECT jsonb_build_object('generation',restore_generation,'revision',revision::text) "
                             'FROM appointment_system.control_product_state WHERE singleton;')

    def test_the_master_reaches_every_action(self):
        master = Person('master')
        meera, kavya, asha = self.book('meera', 2), self.book('kavya', 3), self.book('asha', 4)
        moved, cancelled = self.book('meera', 5, '10:30'), self.book('asha', 6, '11:00')
        session = Session(master)

        hello = self.ok(session, 'plug.hello')
        self.assertEqual((hello['settings_format'], hello['booking'], hello['contract'], hello['release']),
                         (3, {'enabled': True}, 1, '2.0.0-rc.1'))
        self.assertEqual(hello['provider_word'], self.document['provider_word'])
        from appointment_system.plug_catalogue import CATALOGUE
        self.assertEqual(hello['actions'], sorted(CATALOGUE))
        self.assertIsNone(self.lease(session))

        # Services and fees, Website, Hours: each screen's read, and each save of its own members only.
        fees = self.ok(session, 'fees.read')
        self.assertEqual(fees['settings']['version'], 3)
        self.assertEqual(self.lease(session)['scope'], 'owner')
        self.assertEqual((self.lease(session)['identity'], self.lease(session)['sst']),
                         ('plug-team', self.lease(session)['sst']))
        longer = deepcopy(fees['settings'])
        longer['services'][0]['duration_minutes'] = 60
        answer = self.ok(session, 'fees.save', {'operation_id': room.operation(), 'revision': fees['revision'],
                                                'settings': longer, 'reason': 'Length changed from the room'})
        self.assertTrue(answer['saved'], answer)
        website = self.ok(session, 'website.read')
        self.assertEqual(website['settings']['services'][0]['duration_minutes'], 60)
        self.assertEqual(sorted(item['provider'] for item in website['contacts']), sorted(PROVIDERS))
        self.assertIn('agency_sheet', json.dumps(website['connections']['google']))
        noticed = deepcopy(website['settings']) | {'notice_minutes': 90}
        self.refused(session, 'fees.save', {'operation_id': room.operation(), 'revision': website['revision'],
                                            'settings': noticed, 'reason': 'Notice changed from the room'},
                     code='not_allowed', status=403)
        answer = self.ok(session, 'website.save', {'operation_id': room.operation(), 'revision': website['revision'],
                                                   'settings': noticed, 'reason': 'Notice changed from the room'})
        self.assertTrue(answer['saved'], answer)
        self.assertEqual(self.ok(session, 'website.read')['settings']['notice_minutes'], 90)
        hours = self.ok(session, 'hours.read')
        self.assertEqual(sorted(item['id'] for item in hours['providers']), sorted(PROVIDERS))
        kavya_hours = [item for item in hours['providers'] if item['id'] == 'kavya'][0]
        profile = {name: kavya_hours[name] for name in ('hours', 'contact_hours')}
        contact = [item for item in website['contacts'] if item['provider'] == 'kavya'][0]
        profile |= {'contact': contact['contact'], 'answering_phone': contact['answering_phone']}
        week = deepcopy(profile) | {'hours': [{'weekday': day, 'start': '10:00', 'end': '13:00', 'start_grace_minutes': 10,
                                               'extra_starts': []} for day in range(7)]}
        answer = self.ok(session, 'hours.save', {
            'operation_id': room.operation(), 'provider': 'kavya', 'revision': kavya_hours['revision'], 'profile': week,
            'reason': 'Hours changed from the room'})
        self.assertEqual((answer['saved'], answer['provider_id']), (True, 'kavya'), answer)
        quiet = deepcopy(week) | {'answering_phone': not week['answering_phone']}
        self.refused(session, 'hours.save', {'operation_id': room.operation(), 'provider': 'kavya',
                                             'revision': answer['revision'], 'profile': quiet,
                                             'reason': 'Phone changed from the room'}, code='not_allowed', status=403)
        self.assertTrue(self.ok(session, 'website.save', {
            'operation_id': room.operation(), 'provider': 'kavya', 'revision': answer['revision'], 'profile': quiet,
            'reason': 'Phone changed from the room'})['saved'])

        # The booking switch in the website's head.
        switch = self.switch()
        off = self.send(session, 'site.booking', {'operation_id': room.operation(), 'generation': switch['generation'],
                                                  'revision': switch['revision'], 'enabled': False,
                                                  'reason': 'Booking switched off from the room'})
        self.assertEqual(off.status_code, 202, off.text)
        self.assertEqual(self.ok(session, 'plug.hello')['booking'], {'enabled': False})
        on = self.send(session, 'site.booking', {'operation_id': room.operation(), 'generation': switch['generation'],
                                                 'revision': self.switch()['revision'], 'enabled': True,
                                                 'reason': 'Booking switched on from the room'})
        self.assertEqual(on.status_code, 202, on.text)

        # Time off: one provider, then every provider, each opened again on its own.
        closed = self.ok(session, 'bookings.close_time', {
            'operation_id': room.operation(), 'resource_id': 'kavya', 'starts_at': self.at('10:00', 9),
            'ends_at': self.at('12:00', 9), 'reason': 'Closed from the room'})
        self.assertEqual(closed['code'], 'closed', closed)
        everyone = self.ok(session, 'bookings.close_time', {
            'operation_id': room.operation(), 'resource_id': '*', 'starts_at': self.at('10:00', 10),
            'ends_at': self.at('12:00', 10), 'reason': 'Closed from the room'})
        self.assertEqual((len(closed['claim_ids']), len(everyone['claim_ids'])), (1, 3), everyone)
        for claim in closed['claim_ids'] + everyone['claim_ids']:
            reopened = self.ok(session, 'bookings.open_time', {'operation_id': room.operation(), 'claim_id': claim,
                                                               'reason': 'Reopened from the room'})
            self.assertEqual(reopened['code'], 'reopened', reopened)

        # Bookings: the one read for the list and the calendar in its three forms, the search, the detail.
        day = self.ok(session, 'bookings.range', {'day': meera['day']})
        self.assertIn(meera['claim'], json.dumps(day))
        self.assertIn(asha['claim'], json.dumps(self.ok(session, 'bookings.range', {'from': meera['day'],
                                                                                     'to': asha['day']})))
        self.assertEqual(self.ok(session, 'bookings.range', {'month': meera['day']})['code'], 'ok')
        detail = self.ok(session, 'bookings.detail', {'claim_id': meera['claim']})
        self.assertEqual(detail['resource_id'], 'meera', detail)
        self.assertNotIn('history', detail)
        self.assertEqual(self.record('bookings.detail')['booking_id'], meera['booking'])
        self.assertIn(kavya['claim'], json.dumps(self.ok(session, 'bookings.find', {'number': kavya['number']})))
        lookup = self.ok(session, 'bookings.find', {'reference': asha['reference']})
        self.assertIn(asha['claim'], json.dumps(lookup))
        self.assertEqual(self.record('bookings.find')['booking_id'], asha['booking'])

        # Booking changes: a move, a cancel and a contact correction, each one signed request and nothing more.
        answer = self.ok(session, 'bookings.move', {
            'operation_id': room.operation(), 'claim_id': moved['claim'], 'expected_revision': 1,
            'starts_at': self.at('11:15', 5), 'reason': 'Moved from the room'})
        self.assertEqual(answer['code'], 'rescheduled', answer)
        self.assertEqual(self.record('bookings.move')['booking_id'], moved['booking'])
        self.assertNotIn('history', self.ok(session, 'bookings.detail', {'claim_id': moved['claim']}))
        answer = self.ok(session, 'bookings.cancel', {
            'operation_id': room.operation(), 'claim_id': cancelled['claim'], 'expected_revision': 1,
            'reason': 'Cancelled from the room'})
        self.assertEqual(answer['code'], 'cancelled', answer)
        self.assertEqual(self.record('bookings.cancel')['booking_id'], cancelled['booking'])
        answer = self.ok(session, 'bookings.correct_contact', {
            'operation_id': room.operation(), 'reference': kavya['reference'], 'expected_revision': 1,
            'reason': 'Corrected from the room', 'verification_confirmed': True, 'phone': '+919876543299'})
        self.assertEqual((answer['code'], answer['reference']), ('contact_corrected', kavya['reference']), answer)
        self.assertEqual(self.record('bookings.correct_contact')['booking_id'], kavya['booking'])

        # The payments To do: the engine judges each case; the plug passes its answer on and records the booking.
        case = self.case(asha)
        # No refund or dispute was ever observed on it, so the engine refuses both; the plug passes that on.
        for kind, code in (('refund', 'refund_not_verified'), ('dispute', 'resource_not_verified')):
            self.refused(session, 'payments.done', {'operation_id': room.operation(), 'kind': kind, 'case_id': case,
                                                    'expected_revision': 0, 'reason': 'Reviewed from the room'},
                         code=code, status=409)
            self.assertEqual(self.record('payments.done')['booking_id'], asha['booking'])

        # Connections (the approval itself is test_plug_google_end_to_end's).
        answer = self.send(session, 'connections.link', {'operation_id': room.operation(), 'resource': 'calendar_meera',
                                                         'reference': meera['reference'],
                                                         'reason': 'Repair from the room'})
        self.assertEqual((answer.status_code, answer.json()), (409, {'code': 'existing_obligation_required'}))
        self.assertEqual(self.record('connections.link')['booking_id'], meera['booking'])
        link = self.ok(session, 'connections.link', {'operation_id': room.operation(), 'resource': 'agency_sheet',
                                                     'reason': 'Connect from the room'})
        self.assertIn('/company/google-repair#connect=', link['connect_link'])
        self.refused(session, 'connections.finish', {'attempt_id': str(uuid4())}, code='consent_unavailable', status=409)

        # The operator shuts the plug; it reopens only once the room's signing key has been rotated (the website
        # holding only the new key has answered a request since), and every room session begun before the shut
        # must sign in again (security review H2).
        self.assertEqual(self.db.value("SELECT appointment_system.plug_operator_shut('A broken-into room');",
                                       role='abs_maintenance')['code'], 'shut')
        self.refused(session, 'plug.hello', code='plug_shut', status=403)
        self.assertEqual(self.count('plug_leases', 'ended_at IS NULL'), 0)
        reopen = "SELECT appointment_system.plug_reopen('Reopened by the operator');"
        self.assertEqual(self.db.value(reopen, role='abs_maintenance')['code'], 'rotation_required')
        self.rotate()
        self.refused(session, 'plug.hello', code='plug_shut', status=403)
        self.assertEqual(self.db.value(reopen, role='abs_maintenance')['code'], 'reopened')
        self.refused(session, 'fees.read', code='sign_in_required', status=403)
        # A room session begun after the shut (a token's start is whole seconds, the shut's instant is not).
        time.sleep(1)
        again = Session(master, started=0)
        self.assertEqual(self.ok(again, 'fees.read')['settings']['version'], 3)
        self.assertEqual(self.ok(again, 'plug.sign_out'), {'code': 'signed_out'})
        self.refused(again, 'fees.read', code='sign_in_required', status=403)
        self.assertEqual(self.count('control_company_sessions', 'revoked_at IS NULL'), 0)

    def test_the_client_owner_reaches_every_owner_action_and_never_the_agency_copy(self):
        team = Session(Person('master'))
        owner = Person('client_owner')
        asha, meera, kavya = self.book('asha', 2), self.book('meera', 3), self.book('kavya', 4)
        # The team moves a booking with its own reason; nobody is told who moved it (RD-49).
        moved = self.ok(team, 'bookings.move', {'operation_id': room.operation(), 'claim_id': meera['claim'],
                                                'expected_revision': 1, 'starts_at': self.at('11:00', 3),
                                                'reason': 'The team moved it'})
        self.assertEqual(moved['code'], 'rescheduled')
        session = Session(owner)

        hello = self.ok(session, 'plug.hello')
        self.assertEqual(hello['settings_format'], 3)
        switch = self.switch()
        off = self.send(session, 'site.booking', {
            'operation_id': room.operation(), 'generation': switch['generation'], 'revision': switch['revision'],
            'enabled': False, 'reason': 'Booking switched off from the room'})
        # Accepted, not yet effective everywhere: no publisher runs in this process (contract §15.2, `202`).
        self.assertEqual(off.status_code, 202, off.text)
        lease = self.lease(session)
        self.assertEqual((lease['scope'], lease['identity'], lease['role']), ('owner', 'plug-client', 'client_owner'))
        self.assertEqual(self.ok(session, 'plug.hello')['booking'], {'enabled': False})

        fees = self.ok(session, 'fees.read')
        self.assertNotIn('seller', json.dumps(fees))
        longer = deepcopy(fees['settings'])
        longer['services'][0]['duration_minutes'] = 60
        answer = self.ok(session, 'fees.save', {'operation_id': room.operation(), 'revision': fees['revision'],
                                                'settings': longer, 'reason': 'Length changed from the room'})
        self.assertTrue(answer['saved'])
        website = self.ok(session, 'website.read')
        self.assertNotIn('connections', website)
        answer = self.ok(session, 'website.save', {
            'operation_id': room.operation(), 'revision': website['revision'],
            'settings': deepcopy(website['settings']) | {'notice_minutes': 60}, 'reason': 'Notice changed from the room'})
        self.assertTrue(answer['saved'])
        word = deepcopy(website['settings']) | {'provider_word': {'hi': 'गुरु', 'en': 'Teacher'}}
        self.refused(session, 'website.save', {'operation_id': room.operation(), 'revision': answer['revision'],
                                               'settings': word, 'reason': 'Word changed from the room'},
                     code='not_allowed', status=403)
        hours = [item for item in self.ok(session, 'hours.read')['providers'] if item['id'] == 'asha'][0]
        contact = [item for item in website['contacts'] if item['provider'] == 'asha'][0]
        profile = {'hours': hours['hours'], 'contact_hours': hours['contact_hours'], 'contact': contact['contact'],
                   'answering_phone': contact['answering_phone']}
        changed = deepcopy(profile)
        changed['contact']['whatsapp']['value'] = '+919876500000'
        body = {'operation_id': room.operation(), 'provider': 'asha', 'revision': hours['revision'], 'profile': changed,
                'reason': 'Contact changed from the room'}
        self.refused(session, 'hours.save', body, code='not_allowed', status=403)
        saved = self.ok(session, 'website.save', body)
        self.assertTrue(saved['saved'])
        # 083 (RD-121, `filled_profile` in plug.hello): a key with the Website screen and no Hours sends the contact
        # lines alone; her hours stay as saved.
        self.assertIn('filled_profile', hello['features'])
        website_only = Session(Person('client_owner', grants=['website.change', 'website.see']))
        self.refused(website_only, 'hours.read', code='not_allowed', status=403)
        lines = {'contact': deepcopy(changed['contact']), 'answering_phone': not changed['answering_phone']}
        lines['contact']['whatsapp']['value'] = '+919876511111'
        answer = self.ok(website_only, 'website.save', {'operation_id': room.operation(), 'provider': 'asha',
                                                        'revision': saved['revision'], 'profile': lines,
                                                        'reason': 'Contact changed from the room'})
        self.assertTrue(answer['saved'], answer)
        again = [item for item in self.ok(session, 'hours.read')['providers'] if item['id'] == 'asha'][0]
        self.assertEqual((again['revision'], again['hours'], again['contact_hours']),
                         (answer['revision'], hours['hours'], hours['contact_hours']))
        shown = [item for item in self.ok(website_only, 'website.read')['contacts'] if item['provider'] == 'asha'][0]
        self.assertEqual((shown['contact'], shown['answering_phone']), (lines['contact'], lines['answering_phone']))

        closed = self.ok(session, 'bookings.close_time', {
            'operation_id': room.operation(), 'resource_id': 'kavya', 'starts_at': self.at('10:00', 9),
            'ends_at': self.at('12:00', 9), 'reason': 'Closed from the room'})
        self.assertEqual(self.ok(session, 'bookings.open_time', {
            'operation_id': room.operation(), 'claim_id': closed['claim_ids'][0], 'reason': 'Reopened from the room'})
            ['code'], 'reopened')
        for body in ({'day': asha['day']}, {'from': asha['day'], 'to': kavya['day']}, {'month': asha['day']}):
            self.assertEqual(self.ok(session, 'bookings.range', body)['code'], 'ok', body)
        detail = self.ok(session, 'bookings.detail', {'claim_id': meera['claim']})
        self.assertNotIn('history', detail)
        self.assertNotIn('The team moved it', json.dumps(detail))
        self.assertIn(kavya['claim'], json.dumps(self.ok(session, 'bookings.find', {'number': kavya['number']})))
        self.assertEqual(self.ok(session, 'bookings.find', {'reference': asha['reference']})['claim_id'], asha['claim'])
        self.assertEqual(self.ok(session, 'bookings.move', {
            'operation_id': room.operation(), 'claim_id': asha['claim'], 'expected_revision': 1,
            'starts_at': self.at('10:30', 2), 'reason': 'Moved from the room'})['code'], 'rescheduled')
        self.assertEqual(self.ok(session, 'bookings.correct_contact', {
            'operation_id': room.operation(), 'reference': asha['reference'], 'expected_revision': 2,
            'reason': 'Corrected from the room', 'verification_confirmed': True, 'phone': '+919876543298'})['code'],
            'contact_corrected')

        # The master's own: the payments To do, finishing a connection; the agency copy in any request.
        case = self.case(meera)
        self.refused(session, 'payments.done', {'operation_id': room.operation(), 'kind': 'refund', 'case_id': case,
                                                'expected_revision': 0, 'reason': 'Reviewed from the room'},
                     code='not_allowed', status=403)
        self.refused(session, 'connections.finish', {'attempt_id': str(uuid4())}, code='not_allowed', status=403)
        for resource in ('agency_sheet', 'client_sheet', 'calendar_asha'):
            # A website with three people: a client owner's link is refused whatever it names (room map §9.6 rule 3).
            self.refused(session, 'connections.link', {'operation_id': room.operation(), 'resource': resource,
                                                       'reason': 'Connect from the room'},
                         code='not_allowed', status=403)
        on = self.send(session, 'site.booking', {
            'operation_id': room.operation(), 'generation': switch['generation'], 'revision': self.switch()['revision'],
            'enabled': True, 'reason': 'Booking switched on from the room'})
        self.assertEqual(on.status_code, 202, on.text)
        self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})
        self.refused(session, 'fees.read', code='sign_in_required', status=403)

    def test_a_key_without_a_feature_reaches_nothing_of_it(self):
        booking = self.book('asha', 2)
        looking = Session(Person('client_owner', grants=['bookings.see', 'fees.see', 'hours.see', 'website.see']))
        self.assertEqual(self.ok(looking, 'bookings.detail', {'claim_id': booking['claim']})['claim_id'], booking['claim'])
        fees = self.ok(looking, 'fees.read')
        for action, body in (('bookings.move', {'operation_id': room.operation(), 'claim_id': booking['claim'],
                                                'expected_revision': 1, 'starts_at': self.at('11:00', 2),
                                                'reason': 'Moved from the room'}),
                             ('fees.save', {'operation_id': room.operation(), 'revision': fees['revision'],
                                            'settings': fees['settings'], 'reason': 'Saved from the room'}),
                             ('site.booking', {'operation_id': room.operation(), 'generation': self.switch()['generation'],
                                               'revision': self.switch()['revision'], 'enabled': False,
                                               'reason': 'Booking switched off from the room'})):
            with self.subTest(action=action):
                self.refused(looking, action, body, code='not_allowed', status=403)
        nothing = Session(Person('client_owner', grants=[]))
        for action in ('bookings.range', 'fees.read', 'hours.read', 'website.read'):
            body = {'day': booking['day']} if action == 'bookings.range' else {}
            with self.subTest(action=action):
                self.refused(nothing, action, body, code='not_allowed', status=403)
        self.assertEqual(self.ok(nothing, 'plug.hello')['settings_format'], 3)

    def test_client_staff_reach_only_their_own_provider_and_never_a_company_session(self):
        staff = Person('client_staff', 'asha')
        mine, theirs, later = self.book('asha', 2), self.book('meera', 2), self.book('asha', 3)
        session = Session(staff)
        companies = self.count('control_company_sessions')

        self.assertEqual(self.ok(session, 'plug.hello')['settings_format'], 3)
        listed = json.dumps(self.ok(session, 'bookings.range', {'day': mine['day']}))
        lease = self.lease(session)
        self.assertEqual((lease['scope'], lease['identity'], lease['provider_id']), ('provider', None, 'asha'))
        self.assertEqual(self.count('provider_sessions', "method='plug' AND provider_id='asha' AND revoked_at IS NULL"), 1)
        self.assertIn(mine['claim'], listed)
        self.assertNotIn(theirs['claim'], listed)
        ranged = json.dumps(self.ok(session, 'bookings.range', {'from': mine['day'], 'to': later['day']}))
        self.assertIn(later['claim'], ranged)
        self.assertNotIn(theirs['claim'], ranged)
        self.assertNotIn(theirs['claim'], json.dumps(self.ok(session, 'bookings.range', {'month': mine['day']})))
        self.assertEqual(self.ok(session, 'bookings.detail', {'claim_id': mine['claim']})['resource_id'], 'asha')
        self.assertEqual(self.record('bookings.detail')['booking_id'], mine['booking'])
        self.assertEqual(self.ok(session, 'bookings.find', {'number': mine['number']})['code'], 'ok')

        # Another provider's booking answers exactly as a missing one, for every read and the move.
        def answer(action, body):
            reply = self.send(session, action, body)
            return reply.status_code, reply.json()
        self.assertEqual(answer('bookings.detail', {'claim_id': theirs['claim']}),
                         answer('bookings.detail', {'claim_id': str(uuid4())}))
        self.assertEqual(answer('bookings.detail', {'claim_id': theirs['claim']}), (409, {'code': 'appointment_unavailable'}))
        self.assertEqual(answer('bookings.find', {'number': theirs['number']}),
                         answer('bookings.find', {'number': '99999999'}))
        body = {'operation_id': room.operation(), 'claim_id': theirs['claim'], 'expected_revision': 1,
                'reason': 'Changed from the room', 'starts_at': self.at('11:00', 2)}
        self.assertEqual(answer('bookings.move', body), answer('bookings.move', body | {
            'operation_id': room.operation(), 'claim_id': str(uuid4())}))
        self.assertEqual(self.count('bookings', "state='confirmed' AND id=" + literal(theirs['booking'])), 1)
        self.assertEqual(self.ok(session, 'bookings.move', {
            'operation_id': room.operation(), 'claim_id': mine['claim'], 'expected_revision': 1,
            'starts_at': self.at('11:00', 2), 'reason': 'Moved from the room'})['code'], 'rescheduled')

        closed = self.ok(session, 'bookings.close_time', {
            'operation_id': room.operation(), 'resource_id': 'asha', 'starts_at': self.at('10:00', 9),
            'ends_at': self.at('12:00', 9), 'reason': 'Closed from the room'})
        self.assertEqual(len(closed['claim_ids']), 1)
        self.assertEqual(self.ok(session, 'bookings.open_time', {
            'operation_id': room.operation(), 'claim_id': closed['claim_ids'][0], 'reason': 'Reopened from the room'})
            ['code'], 'reopened')
        everyone = {'operation_id': room.operation(), 'resource_id': '*', 'starts_at': self.at('10:00', 9),
                    'ends_at': self.at('12:00', 9), 'reason': 'Closed from the room'}
        # Every provider, or another one, is outside a staff key's role (contract §4 step 6).
        for resource in ('*', 'meera'):
            self.refused(session, 'bookings.close_time', everyone | {'resource_id': resource}, code='not_allowed',
                         status=403)

        # Owner-scope actions are not staff's (contract §8). Since 070 her own hours and finding her own bookings by
        # reference are (contract §15.4; the journey below).
        for action, body in (('site.booking', {'operation_id': room.operation(), 'generation': str(uuid4()),
                                               'revision': '1', 'enabled': False, 'reason': 'Switched from the room'}),
                             ('fees.read', {}), ('website.read', {}),
                             ('payments.done', {'operation_id': room.operation(), 'kind': 'refund',
                                                'case_id': str(uuid4()), 'expected_revision': 0,
                                                'reason': 'Reviewed from the room'})):
            with self.subTest(action=action):
                self.refused(session, action, body, code='not_allowed', status=403)
        # The staff invariant (contract §6): no company session was made or used for this person.
        self.assertEqual(self.count('control_company_sessions'), companies)
        self.assertEqual(self.count('plug_leases', "sub=" + literal(staff.sub) + " AND scope<>'provider'"), 0)
        self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})
        self.assertEqual(self.count('provider_sessions', "method='plug' AND revoked_at IS NULL"), 0)


    def test_client_staff_reach_their_own_hours_bookings_and_calendar(self):
        """070 (contract §8, §15.4): a team member's key reads and saves its own person's hours (the contact lines left
        out, kept as saved), finds and corrects its own bookings, and asks a link for its own calendar only while that
        calendar's connection needs approving again; another provider's anything answers exactly as a missing one.
        Every call runs through the provider login, by the provider store's own methods."""
        staff = Person('client_staff', 'asha')
        mine, theirs = self.book('asha', 2), self.book('meera', 2)
        session = Session(staff)
        companies = self.count('control_company_sessions')

        def answer(action, body):
            reply = self.send(session, action, body)
            return reply.status_code, reply.json()

        # Her hours: her own person only, never a contact line.
        hours = self.ok(session, 'hours.read')
        self.assertEqual([item['id'] for item in hours['providers']], ['asha'])
        own = hours['providers'][0]
        self.assertEqual(set(own), {'id', 'names', 'status', 'revision', 'hours', 'contact_hours'})
        lines = ("SELECT jsonb_build_object('contact',contact,'answering_phone',answering_phone,'actor',updated_by) "
                 "FROM appointment_system.provider_profiles WHERE provider_id='asha';")
        before = self.db.value(lines)
        week = [{'weekday': day, 'start': '10:00', 'end': '13:00', 'start_grace_minutes': 10, 'extra_starts': []}
                for day in range(7)]
        save = {'operation_id': room.operation(), 'provider': 'asha', 'revision': own['revision'],
                'profile': {'hours': week, 'contact_hours': own['contact_hours']}, 'reason': 'Hours changed from the room'}
        saved = self.ok(session, 'hours.save', save)
        self.assertEqual((saved['saved'], saved['provider_id']), (True, 'asha'), saved)
        self.assertEqual(self.ok(session, 'hours.read')['providers'][0]['hours'], week)
        after = self.db.value(lines)
        self.assertEqual({name: after[name] for name in ('contact', 'answering_phone')},
                         {name: before[name] for name in ('contact', 'answering_phone')})
        self.assertEqual(after['actor'], 'provider:asha')
        self.refused(session, 'hours.save', save | {'operation_id': room.operation()}, code='company_state_changed',
                     status=409)
        quiet = save | {'operation_id': room.operation(), 'revision': saved['revision'],
                        'profile': save['profile'] | {'answering_phone': not before['answering_phone']}}
        self.refused(session, 'hours.save', quiet, code='not_allowed', status=403)
        self.refused(session, 'hours.save', save | {'operation_id': room.operation(), 'provider': 'meera'},
                     code='not_allowed', status=403)
        back = self.ok(session, 'hours.save', save | {'operation_id': room.operation(), 'revision': saved['revision'],
                                                      'profile': {'hours': own['hours'],
                                                                  'contact_hours': own['contact_hours']}})
        self.assertEqual(back['saved'], True)

        # Her bookings: by reference with no payments, by name, and another provider's as a missing one.
        found = self.ok(session, 'bookings.find', {'reference': mine['reference']})
        self.assertEqual((found['code'], found['payments']), ('ok', []))
        # Nor the count of its open payment cases (security review 03 S-2), with one open here (the owner's count is
        # test_sql_staff_own.FindOwn's).
        self.case(mine)
        found = self.ok(session, 'bookings.find', {'reference': mine['reference']})
        self.assertEqual((found['code'], found['payments']), ('ok', []))
        self.assertNotIn('unresolved_payments', found)
        self.assertEqual(answer('bookings.find', {'reference': theirs['reference']}),
                         answer('bookings.find', {'reference': str(uuid4())}))
        # One access record per search (the table is kept between tests, so it is counted around the search).
        records = "what='searched' AND actor='provider:asha'"
        counted = self.count('staff_access_events', records)
        searched = self.ok(session, 'bookings.find', {'name': 'Synthetic Visitor'})
        self.assertEqual({item['reference'] for item in searched['items']}, {mine['reference']})
        self.assertEqual(self.count('staff_access_events', records), counted + 1)

        # A contact on her own booking; another provider's answers as a missing one and changes nothing.
        fix = {'operation_id': room.operation(), 'reference': mine['reference'], 'expected_revision': 1,
               'reason': 'Corrected from the room', 'verification_confirmed': True, 'phone': '+919800000555'}
        self.assertEqual(self.ok(session, 'bookings.correct_contact', fix)['code'], 'contact_corrected')
        self.assertEqual(self.db.scalar('SELECT phone FROM appointment_system.bookings WHERE id=' +
                                        literal(mine['booking']) + ';'), '+919800000555')
        other = fix | {'operation_id': room.operation(), 'reference': theirs['reference']}
        self.assertEqual(answer('bookings.correct_contact', other),
                         answer('bookings.correct_contact', other | {'reference': str(uuid4())}))
        self.assertEqual(self.db.scalar('SELECT revision FROM appointment_system.bookings WHERE id=' +
                                        literal(theirs['booking']) + ';'), '1')

        # Her calendar's link: only while its connection needs approving again, and only her own.
        link = {'operation_id': room.operation(), 'resource': 'calendar_asha', 'reason': 'Reconnect from the room'}
        self.refused(session, 'connections.link', link, code='not_allowed', status=403)
        from appointment_system.google_oauth import RESOURCE_SCOPES
        grant = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format,grant_expires_at,last_error_code) SELECT ' +
                    literal(grant) + ",'doctor-asha',owner_email,'synthetic-subject'," + literal(GOOGLE_CLIENT) +
                    ",ARRAY['calendar_asha']," + literal(sorted(RESOURCE_SCOPES['calendar'])) + '::jsonb,' +
                    literal('x' * 120) + ",'v1',clock_timestamp()+interval '1 day','google_reconnect_required' FROM "
                    "appointment_system.google_resources WHERE resource='calendar_asha';UPDATE "
                    'appointment_system.google_resources SET grant_id=' + literal(grant) + " WHERE resource='calendar_asha';")
        issued = self.ok(session, 'connections.link', link | {'operation_id': room.operation()})
        self.assertIn('/company/google-repair#connect=', issued['connect_link'])
        self.assertEqual(self.count('google_resource_connect_links', "resource='calendar_asha'"), 1)
        for change in ({'resource': 'calendar_meera'}, {'resource': 'client_sheet'}, {'reference': mine['reference']}):
            with self.subTest(change=change):
                self.refused(session, 'connections.link', link | {'operation_id': room.operation()} | change,
                             code='not_allowed', status=403)
        self.refused(session, 'connections.finish', {'attempt_id': str(uuid4())}, code='not_allowed', status=403)

        # The staff invariant (contract §6): no company session was made or used for this person.
        self.assertEqual(self.count('control_company_sessions'), companies)
        self.assertEqual(self.count('plug_leases', "sub=" + literal(staff.sub) + " AND scope<>'provider'"), 0)
        self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})

    def test_a_receipt_s_payment_facts_only_with_payments_see(self):
        """Security review 03 S-7: `bookings.detail` and `bookings.find` by number answer a receipt's payment facts only to
        a key with `payments.see` (and the master); an owner key without it, and a team member's key on her own booking,
        get the receipt without them, with the way of paying kept."""
        booking = self.book('asha', 4)
        # Paid online (with the hold an online booking keeps, `bookings_payment_hold`), with an open payment case (written
        # directly: this checkout takes direct payment only).
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.bookings SET payment_method='online',"
                    "hold_expires_at=created_at+interval '10 minutes' WHERE id=" + literal(booking['booking']) + ';')
        self.case(booking)
        # Every payment fact, the payment order's included (MR-39).
        payment = {'payment_state', 'captured_paise', 'refunded_paise', 'payment_checked_at', 'order_state',
                   'attempted_at', 'provider_order_id', 'resolution', 'resolved_at', 'paid_at', 'payment_reference'}
        keys = ((Person('master'), True), (Person('client_owner'), True),
                (Person('client_owner', grants=[name for name in FEATURES if name != 'payments.see']), False),
                (Person('client_staff', 'asha'), False))
        for person, shown in keys:
            session = Session(person)
            for action, body in (('bookings.detail', {'claim_id': booking['claim']}),
                                 ('bookings.find', {'number': booking['number']})):
                with self.subTest(role=person.role, grants=person.grants, action=action):
                    receipt = self.ok(session, action, body)['receipt']
                    self.assertEqual(receipt['payment_method'], 'online')
                    if shown:
                        self.assertLessEqual(payment, set(receipt))
                        self.assertEqual(receipt['payment_state'], 'needs_attention')
                    else:
                        self.assertEqual(payment & set(receipt), set())
            self.assertEqual(self.ok(session, 'plug.sign_out'), {'code': 'signed_out'})


class Removed(Website):
    """The website's own sign-ins and staff pages are gone (contract §22): every old address answers as an unknown
    one, with no redirect anywhere, while the approval page and the plug keep working."""

    def test_old_addresses_answer_as_unknown_ones(self):
        unknown = self.http.get('/an-address-this-website-never-had')
        for method, path in (('get', '/studio'), ('get', '/studio/calendar'), ('get', '/enquiries-studio'),
                             ('get', '/company/booking-control'), ('get', '/company/booking-support'),
                             ('post', '/api/company/login'), ('get', '/api/company/control/status'),
                             ('post', '/api/company/resources/start'), ('post', '/api/provider/sign-in'),
                             ('get', '/api/studio/calendar'), ('get', '/api/enquiry-studio/list')):
            with self.subTest(path=path):
                # A write is sent as a well-formed JSON request, so only the address decides the answer.
                answer = self.http.post(path, json={}) if method == 'post' else self.http.get(path)
                reference = (self.http.post('/api/an-address-this-website-never-had', json={}) if method == 'post'
                             else unknown)
                self.assertEqual((answer.status_code, answer.json() if 'json' in answer.headers.get(
                    'content-type', '') else answer.text), (reference.status_code, reference.json() if 'json' in
                    reference.headers.get('content-type', '') else reference.text))
                self.assertEqual(answer.status_code, 404)
                self.assertNotIn('location', answer.headers)
                self.assertNotIn(room.ROOM_ORIGIN, answer.text)
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(self.http.get('/company/google-repair').status_code, 200)
        self.assertEqual(self.ok(Session(Person('master')), 'plug.hello')['settings_format'], 3)


class TargetTool(unittest.TestCase):
    """The isolated-target tool's declarations this chunk added (lane targets, the provider login, the neutral
    label); no database is needed."""

    def test_only_declared_targets_and_logins_are_used(self):
        from tools.checks import sql_target
        lanes = {'abs-plug-' + lane + '-pg16' for lane in ('p1', 'p2', 'p3', 'p4', 't')} | {'abs-plug-t-pg18'}
        self.assertTrue(lanes <= set(sql_target.IMAGES))
        self.assertEqual(sql_target.LABEL_KEY, 'booking-proof-purpose')
        with self.assertRaises(ValueError):
            sql_target.SQLTarget('abs-plug-undeclared-pg16')
        with self.assertRaises(ValueError):
            sql_target.SQLTarget.sql(object.__new__(sql_target.SQLTarget), 'SELECT 1;', role='abs_unknown')
