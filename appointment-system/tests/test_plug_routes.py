"""The plug's address end to end in Python (contract `docs/room-plug.md` §1, §4, §5, §9, §16, §19), with a database
double that counts every statement: a refusal before step 7 must make none."""
import base64
import json
import os
import re
import time
import unittest
from unittest import mock
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from appointment_system import plug_routes
from appointment_system.connection import StorageUnavailable
from appointment_system.errors import Rejected
from appointment_system.keys import KeyRing
from appointment_system.plug_catalogue import CATALOGUE, FEATURES, PAIRS
from appointment_system.plug_leases import lease_token, owner_digests, provider_digests
from appointment_system.plug_routes import (FailureLimiter, PlugBoundary, PlugWiring, add_plug_routes, body_facts,
                                            control_answer, engine_answer, handle, handlers_from_lanes, outcome_of,
                                            refusal, supported_actions, wiring_from_environment)
from appointment_system.plug_token import PlugRefused, sid_digest
from appointment_system.service_control import ControlError

from . import plug_room as room
from .fixtures import installation

CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
INSTALLATION = installation()['installation_id']
COMPANY_RING = KeyRing(INSTALLATION, 'test', 'company-session', 'one', (('one', b'\x01' * 32),))
NEXT_COMPANY_RING = KeyRing(INSTALLATION, 'test', 'company-session', 'two', (('one', b'\x01' * 32), ('two', b'\x02' * 32)))
PROVIDER_RING = KeyRing(INSTALLATION, 'test', 'provider-session', 'one', (('one', b'\x03' * 32),))
PRIVATE = {'cache-control': 'private, no-store', 'referrer-policy': 'no-referrer', 'x-content-type-options': 'nosniff',
           'x-robots-tag': 'noindex, nofollow'}
EVERY_FEATURE = sorted(FEATURES)


class FakeCompany:
    """The company login's database double: every statement is counted; answers are set per function."""

    def __init__(self, **answers):
        self.calls, self.answers = [], {'plug_open': self.opened, 'plug_record': None, 'plug_end_lease': None}
        self.answers.update(answers)
        self.format = 3

    def opened(self, parameters):
        return {'code': 'ok', 'lease_id': str(uuid4()), 'scope': 'owner', 'format': self.format}

    def call(self, statement, parameters=(), **options):
        name = re.search(r'appointment_system\.(\w+)\(', statement).group(1)
        self.calls.append((name, parameters))
        answer = self.answers.get(name)
        if isinstance(answer, BaseException):
            raise answer
        return answer(parameters) if callable(answer) else answer

    def names(self):
        return [name for name, _ in self.calls]

    def arguments(self, name):
        return [parameters for called, parameters in self.calls if called == name]


class FakeSettings:
    google_client_id = CLIENT

    def __init__(self, ring=COMPANY_RING):
        self.session_keys = ring

    def digest(self, purpose, value):
        return self.session_keys.digest(purpose, value.encode('utf8'))


class Recorder:
    def __init__(self, answer=(200, {'code': 'ok'})):
        self.contexts, self.answer = [], answer

    def __call__(self, context):
        self.contexts.append(context)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer(context) if callable(self.answer) else self.answer


def wiring(company=None, *, handlers=None, settings=None, provider_ring=PROVIDER_RING, portal=object(), config=None):
    recorder = Recorder()
    if handlers is None:
        handlers = {name: recorder for name in CATALOGUE if name != 'plug.sign_out'}
    return PlugWiring(config or room.config(), FakeSettings() if settings is None else settings,
                      company if company is not None else FakeCompany(), portal, provider_ring, None, None, None,
                      '2.0.0-rc.1', handlers)


def client(plug, limiter=None, *, fallback=True):
    app = FastAPI()
    add_plug_routes(app, plug, limiter)
    app.add_middleware(PlugBoundary, wiring=plug, limiter=limiter)
    return TestClient(app, raise_server_exceptions=False)


def grants_for(rule):
    names = set()
    for feature in rule.features:
        names |= {feature, PAIRS.get(feature, feature)}
    return sorted(names)


def bodies():
    """A body of each action's members, well formed (§15.1)."""
    op, claim, ref = str(uuid4()), str(uuid4()), str(uuid4())
    reason = {'reason': 'Changed from the room'}
    return {
        'plug.hello': {}, 'plug.sign_out': {}, 'hours.read': {}, 'fees.read': {}, 'website.read': {},
        'site.booking': {'operation_id': op, 'generation': str(uuid4()), 'revision': '3', 'enabled': False,
                         'reason': 'Booking switched off from the room'},
        'fees.save': {'operation_id': op, 'revision': '4', 'settings': {'version': 3}, 'reason': 'Saved from the room'},
        'website.save': {'operation_id': op, 'revision': '4', 'settings': {'version': 3}, 'reason': 'Saved from the room'},
        'hours.save': {'operation_id': op, 'provider': 'asha', 'revision': '2', 'profile': {'hours': []},
                       'reason': 'Saved from the room'},
        'bookings.close_time': {'operation_id': op, 'resource_id': 'asha', 'starts_at': '2026-12-10T10:00:00+05:30',
                                'ends_at': '2026-12-10T12:00:00+05:30', **reason},
        'bookings.open_time': {'operation_id': op, 'claim_id': claim, **reason},
        'bookings.range': {'from': '2026-12-10', 'to': '2026-12-12'}, 'bookings.detail': {'claim_id': claim},
        'bookings.find': {'reference': ref},
        'bookings.move': {'operation_id': op, 'claim_id': claim, 'expected_revision': 1,
                          'starts_at': '2026-12-11T10:00:00+05:30', **reason},
        'bookings.cancel': {'operation_id': op, 'claim_id': claim, 'expected_revision': 1, **reason},
        'bookings.correct_contact': {'operation_id': op, 'reference': ref, 'expected_revision': 1, **reason,
                                     'verification_confirmed': True, 'phone': '+919800000001'},
        'payments.done': {'operation_id': op, 'kind': 'refund', 'case_id': str(uuid4()), 'expected_revision': 1,
                          **reason},
        'connections.link': {'operation_id': op, 'resource': 'client_sheet', 'reason': 'Connect from the room'},
        'connections.finish': {'attempt_id': str(uuid4())},
        # Part B (068).
        'site.state': {}, 'inquiries.list': {}, 'payments.list': {}, 'bookings.free_times': {'claim_id': claim},
        'site.retry': {'operation_id': op, 'item': 'delivery:' + str(uuid4()), 'expected_revision': 0, **reason},
        'inquiries.answered': {'operation_id': op, 'request_id': str(uuid4()), 'expected_revision': 0, **reason},
        # Chunk 04 (081; plan C3): the channels.
        'messages.state': {}, 'messages.connect': {'operation_id': op, 'channel': 'sms', **reason},
        'messages.check': {'operation_id': op, 'channel': 'whatsapp', **reason},
        'messages.disconnect': {'operation_id': op, 'channel': 'sms', **reason},
        'messages.pack_load': {'operation_id': op, 'pack': {'version': 1}, **reason},
        'messages.ids': {'operation_id': op, 'rows': [{'pack_template_key': 'k', 'submit_digest': 'd'}], **reason},
    }


BODIES = bodies()


class RouteFixture(unittest.TestCase):
    def setUp(self):
        self.company = FakeCompany()
        self.limiter = FailureLimiter()
        self.plug = wiring(self.company)
        self.http = client(self.plug, self.limiter)

    def send(self, action, body=None, *, headers=None, path=None, http=None, **options):
        sent, raw = room.request(action, BODIES.get(action, {}) if body is None else body, **options)
        sent.update(headers or {})
        return (http or self.http).post(path or room.PREFIX + action, content=raw, headers=sent)

    def assertRefused(self, response, code, status, *, statements=0):
        self.assertEqual((response.status_code, response.json()), (status, {'code': code}), response.text)
        for name, value in PRIVATE.items():
            self.assertEqual(response.headers.get(name), value)
        if statements is not None:
            self.assertEqual(len(self.company.calls), statements, self.company.names())


class Unconfigured(unittest.TestCase):
    def test_every_plug_address_answers_as_an_unknown_address(self):
        app = FastAPI()
        add_plug_routes(app, None)
        app.add_middleware(PlugBoundary, wiring=None)
        http = TestClient(app)
        headers, raw = room.request('plug.hello')
        for method, path, content, extra in (('POST', '/api/plug/v1/plug.hello', raw, headers),
                                             ('POST', '/api/plug/v1/plug.hello', b'not json', {}),
                                             ('GET', '/api/plug/v1/bookings.range', None, {}),
                                             ('POST', '/api/plug/v1/plug.hello?x=1', raw, headers),
                                             ('POST', '/api/plug/anything/else', raw, headers)):
            with self.subTest(method=method, path=path):
                answer = http.request(method, path, content=content, headers=extra)
                reference = http.request(method, '/api/plug-unknown' + ('?x=1' if '?' in path else ''), content=content,
                                         headers=extra)
                self.assertEqual((answer.status_code, dict(answer.headers), answer.content),
                                 (reference.status_code, dict(reference.headers), reference.content))
                self.assertEqual(answer.status_code, 404)

    def test_other_addresses_are_untouched(self):
        app = FastAPI()

        @app.post('/api/other')
        def other():
            return {'code': 'other'}
        plug = wiring()
        add_plug_routes(app, plug)
        app.add_middleware(PlugBoundary, wiring=plug)
        answer = TestClient(app).post('/api/other', content=b'x', headers={'content-type': 'text/plain'})
        self.assertEqual((answer.status_code, answer.json()), (200, {'code': 'other'}))
        self.assertNotIn('x-robots-tag', answer.headers)

    def test_wiring_only_when_configured(self):
        self.assertIsNone(wiring_from_environment({}, company_settings=None, company=None, portal_store=None,
                                                  studio=None, publisher=None, wake=None, release='r'))
        plug = wiring_from_environment(room.hosting(), company_settings=FakeSettings(), company=FakeCompany(),
                                       portal_store=None, studio=None, publisher=None, wake=None, release='r')
        self.assertEqual((plug.release, plug.provider_ring, plug.config.audience), ('r', None, room.AUDIENCE))
        self.assertNotIn('plug.shut', plug.handlers)
        self.assertIn('bookings.range', plug.handlers)
        ring = json.dumps({'version': 1, 'installation_id': INSTALLATION, 'environment': 'test',
                           'purpose': 'provider-session', 'active': 'one',
                           'keys': {'one': base64.urlsafe_b64encode(b'\x05' * 32).decode()}})
        plug = wiring_from_environment(room.hosting() | {'BOOKING_PROVIDER_SESSION_KEYS': ring},
                                       company_settings=FakeSettings(), company=FakeCompany(), portal_store=None,
                                       studio=None, publisher=None, wake=None, release='r')
        self.assertEqual(plug.provider_ring.purpose, 'provider-session')

    def test_wiring_carries_the_host_s_message_values_and_its_usable_turnstile(self):
        """Chunk 04 (plan C3, D4): the channel actions' MSG91 connector and message mode, and the "are you a person"
        check `site.state` judges `direct_unguarded` by; a host without them has none (and no MSG91 value is read
        through any network)."""
        from appointment_system.plug_actions_messages import MessageHost
        plug = wiring_from_environment(room.hosting(), company_settings=FakeSettings(), company=FakeCompany(),
                                       portal_store=None, studio=None, publisher=None, wake=None, release='r')
        self.assertIsInstance(plug.messages, MessageHost)
        self.assertIsNone(plug.messages.connector)
        self.assertIsNone(plug.turnstile)
        self.assertIn('messages.pack_load', plug.handlers)
        with mock.patch.object(plug_routes_module(), 'host_turnstile', return_value='usable') as found:
            plug = wiring_from_environment(room.hosting(), company_settings=FakeSettings(), company=FakeCompany(),
                                           portal_store=None, studio=None, publisher=None, wake=None, release='r',
                                           development=False)
        self.assertEqual(plug.turnstile, 'usable')
        found.assert_called_once_with(room.hosting())


def plug_routes_module():
    from appointment_system import plug_routes
    return plug_routes


class Shape(RouteFixture):
    def test_method_query_type_encoding_and_path(self):
        headers, raw = room.request('plug.hello')
        for method, path, extra in (('GET', '/api/plug/v1/plug.hello', {}), ('PUT', '/api/plug/v1/plug.hello', {}),
                                    ('POST', '/api/plug/v1/plug.hello?x=1', {}),
                                    ('POST', '/api/plug/v1/plug.hello', {'content-type': 'text/plain'}),
                                    ('POST', '/api/plug/v1/plug.hello', {'content-type': 'application/json; charset=latin-1'}),
                                    ('POST', '/api/plug/v1/plug.hello', {'content-type': 'application/json; x=1'}),
                                    ('POST', '/api/plug/v1/plug.hello', {'content-encoding': 'gzip'}),
                                    ('POST', '/api/plug/v1/', {}), ('POST', '/api/plug/v2/plug.hello', {}),
                                    ('POST', '/api/plug/v1/Plug.Hello', {}), ('POST', '/api/plug/v1/plug.hello/', {})):
            with self.subTest(method=method, path=path, extra=extra):
                self.assertRefused(self.http.request(method, path, content=raw, headers=headers | extra),
                                   'plug_refused', 401)
        no_type = {name: value for name, value in headers.items() if name != 'content-type'}
        self.assertRefused(self.http.post('/api/plug/v1/plug.hello', content=raw, headers=no_type), 'plug_refused', 401)
        two = [(name, value) for name, value in headers.items()] + [('content-type', 'application/json')]
        self.assertRefused(self.http.post('/api/plug/v1/plug.hello', content=raw, headers=two), 'plug_refused', 401)

    def test_accepted_type_forms(self):
        for value in ('application/json', 'Application/JSON; charset=UTF-8', 'application/json;charset="utf-8"'):
            with self.subTest(value=value):
                answer = self.send('plug.hello', headers={'content-type': value, 'content-encoding': 'identity'})
                self.assertEqual(answer.status_code, 200)

    def test_body_limits_before_the_token(self):
        self.assertRefused(self.http.post('/api/plug/v1/bookings.range', content=b'{"x":"' + b'a' * 16380 + b'"}',
                                          headers={'content-type': 'application/json'}), 'plug_refused', 401)
        body = {'operation_id': str(uuid4()), 'revision': '4', 'settings': {'note': 'आ' * 44000}, 'reason': 'Saved'}
        for action in ('fees.save', 'website.save'):
            with self.subTest(action=action):
                answer = self.send(action, body)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertGreater(len(room.compact(body)), 131072)
                self.company.calls.clear()
                self.assertRefused(self.http.post('/api/plug/v1/' + action, content=b'{"x":"' + b'a' * 135163 + b'"}',
                                                  headers={'content-type': 'application/json'}), 'plug_refused', 401)

    def test_a_streamed_body_and_a_disconnect(self):
        async def run(messages):
            sent = []

            async def receive():
                return messages.pop(0)

            async def send(message):
                sent.append(message)
            boundary = PlugBoundary(_Echo(), wiring=self.plug, limiter=self.limiter)
            await boundary({'type': 'http', 'method': 'POST', 'path': '/api/plug/v1/plug.hello', 'query_string': b'',
                            'headers': [(b'content-type', b'application/json')]}, receive, send)
            return sent
        import asyncio
        sent = asyncio.run(run([{'type': 'http.request', 'body': b'{', 'more_body': True},
                                {'type': 'http.request', 'body': b'}', 'more_body': False}, {'type': 'http.disconnect'}]))
        self.assertEqual(sent[1]['body'], b'{}|')
        self.assertEqual(asyncio.run(run([{'type': 'http.disconnect'}])), [])

    def test_websockets_pass_through(self):
        import asyncio
        echo = _Echo()
        asyncio.run(PlugBoundary(echo, wiring=self.plug)({'type': 'websocket', 'path': '/api/plug/v1/x'}, None, None))
        self.assertEqual(echo.seen, ['websocket'])


class _Echo:
    def __init__(self):
        self.seen = []

    async def __call__(self, scope, receive, send):
        self.seen.append(scope['type'])
        if scope['type'] != 'http':
            return
        first = await receive()
        self.seen.append((await receive())['type'])
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': first['body'] + b'|'})


class BeforeTheDatabase(RouteFixture):
    """Contract §19.3's list: every one of these is refused with no statement made."""

    def test_token_and_claim_failures(self):
        kid = room.KEY.kid
        other = room.config(room.NEXT_KEY)
        # The time-bound cases name their own issue time: `claims` reads the clock only when each request is sent, so
        # an `exp` taken from the clock here met a later `iat` when a second passed between the two, and the
        # 61-second lifetime became a valid 60 (the flaky case, chunk 02 `notes-b.md`; build map §5 row T3).
        now = int(time.time())
        cases = {
            'no token': {'headers': {'authorization': ''}},
            'alg none': {'header': {'alg': 'none', 'typ': 'plug+jwt', 'kid': kid}},
            'HS256': {'header': {'alg': 'HS256', 'typ': 'plug+jwt', 'kid': kid}},
            'EdDSA': {'header': {'alg': 'EdDSA', 'typ': 'plug+jwt', 'kid': kid}},
            'RS256': {'header': {'alg': 'RS256', 'typ': 'plug+jwt', 'kid': kid}},
            'unknown kid': {'key': room.NEXT_KEY, 'header': {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': room.NEXT_KEY.kid}},
            'jku': {'header': {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': kid, 'jku': 'https://x.example.test'}},
            'jwk': {'header': {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': kid, 'jwk': room.KEY.jwk}},
            'typ': {'header': {'alg': 'ES256', 'typ': 'JWT', 'kid': kid}},
            'iss': {'iss': 'https://other.example.test'},
            'aud of another website': {'audience': 'plug:0f8a6c1e-3b2d-4c5e-9a7b-1d2e3f4a5b6c'},
            'ver': {'ver': 2},
            'expired': {'now': int(time.time()) - 120},
            'iat ahead': {'iat': int(time.time()) + 30},
            'lifetime over 60 s': {'now': now, 'exp': now + 61},
            'sxp passed': {'sxp': int(time.time()) - 1},
            'sst after iat': {'now': now, 'start': now + 3},
            'a session longer than eight hours': {'sxp': room.START + 28801},
            'no sst': {'sst': None},
            'a claim the contract does not name': {'proof': {'session': {}}},
            'htm': {'htm': 'GET'},
            'htu': {'origin': 'https://other.example.test'},
            'axn': {'axn': 'bookings.detail'},
            'bad rol': {'rol': 'owner'},
            'bad prv': {'role': 'client_staff', 'provider': 'Asha', 'grants': ['bookings.see']},
            'bad grt': {'role': 'client_owner', 'grants': ['bookings.everything']},
            'a lone change value': {'role': 'client_owner', 'grants': ['bookings.change']},
        }
        for label, options in cases.items():
            with self.subTest(label):
                self.company.calls.clear()
                self.assertRefused(self.send('bookings.range', **options), 'plug_refused', 401)
        self.assertIsNotNone(other)

    def test_an_altered_body(self):
        headers, raw = room.request('bookings.range', {'day': '2026-12-10'})
        self.assertRefused(self.http.post('/api/plug/v1/bookings.range', content=raw.replace(b'10', b'11'),
                                          headers=headers), 'plug_refused', 401)

    def test_role_features_and_body(self):
        staff = {'role': 'client_staff', 'provider': 'asha'}
        owner = {'role': 'client_owner'}
        cases = (
            ('fees.read', BODIES['fees.read'], dict(staff, grants=EVERY_FEATURE), 'not_allowed', 403),
            ('payments.done', BODIES['payments.done'], dict(owner, grants=EVERY_FEATURE), 'not_allowed', 403),
            ('connections.finish', BODIES['connections.finish'], dict(owner, grants=EVERY_FEATURE), 'not_allowed', 403),
            ('bookings.range', BODIES['bookings.range'], dict(owner, grants=['fees.see']), 'not_allowed', 403),
            ('bookings.move', BODIES['bookings.move'], dict(owner, grants=['bookings.see']), 'not_allowed', 403),
            ('bookings.close_time', dict(BODIES['bookings.close_time'], resource_id='*'),
             dict(staff, grants=['bookings.change', 'bookings.see']), 'not_allowed', 403),
            ('bookings.close_time', dict(BODIES['bookings.close_time'], resource_id='meera'),
             dict(staff, grants=['bookings.change', 'bookings.see']), 'not_allowed', 403),
            ('connections.link', dict(BODIES['connections.link'], resource='agency_sheet'),
             dict(owner, grants=['bookings.change', 'bookings.see']), 'not_allowed', 403),
            # Room map §9.6 rule 3: a client owner's link names only a person's calendar.
            ('connections.link', BODIES['connections.link'], dict(owner, grants=['bookings.change', 'bookings.see']),
             'not_allowed', 403),
            ('connections.link', dict(BODIES['connections.link'], resource='calendar'),
             dict(owner, grants=['bookings.see']), 'not_allowed', 403),
            ('bookings.range', dict(BODIES['bookings.range'], extra=1), {}, 'plug_refused', 401),
            ('bookings.range', {'from': '2026-12-10', 'to': '2026-12-11', 'month': '2026-12-01'}, {}, 'plug_refused', 401),
            ('bookings.detail', {'claim_id': 'not-a-uuid'}, {}, 'plug_refused', 401),
            ('website.save', {name: value for name, value in BODIES['website.save'].items() if name != 'settings'}, {},
             'plug_refused', 401),
            ('website.save', dict(BODIES['hours.save'], settings={}), {}, 'plug_refused', 401),
            ('plug.sign_out', {'x': 1}, {}, 'plug_refused', 401),
        )
        for action, body, options, code, status in cases:
            with self.subTest(action=action, code=code, options=str(options)[:40], body=str(body)[:40]):
                self.company.calls.clear()
                self.assertRefused(self.send(action, body, **options), code, status)

    def test_a_team_member_s_own_hours_and_calendar_link(self):
        """070 (contract §15.4): a team member's key saves only its own person's hours, and asks a link only without a
        booking and only for its own calendar, before the lease opens; the database checks both again."""
        staff = {'role': 'client_staff', 'provider': 'asha', 'grants': ['bookings.change', 'bookings.see', 'hours.change',
                                                                         'hours.see']}
        link = dict(BODIES['connections.link'], resource='calendar_asha')
        for action, body in (('connections.link', dict(link, reference=str(uuid4()))),
                             ('connections.link', dict(link, resource='calendar_meera')),
                             ('connections.link', dict(link, resource='client_sheet')),
                             ('connections.link', dict(link, resource='calendar')),
                             ('hours.save', dict(BODIES['hours.save'], provider='meera'))):
            with self.subTest(action=action, body=str(body)[:60]):
                self.company.calls.clear()
                self.assertRefused(self.send(action, body, **staff), 'not_allowed', 403)
        for action, body, resource in (('connections.link', link, 'calendar_asha'), ('hours.save', BODIES['hours.save'], None)):
            with self.subTest(action=action):
                answer = self.send(action, body, **staff)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(self.company.arguments('plug_open')[-1][15], resource)

    def test_a_client_owner_s_link_for_a_calendar_reaches_the_database(self):
        for resource in ('calendar', 'calendar_asha'):
            with self.subTest(resource=resource):
                answer = self.send('connections.link', dict(BODIES['connections.link'], resource=resource),
                                   role='client_owner', grants=['bookings.change', 'bookings.see'])
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(self.company.arguments('plug_open')[-1][15], resource)

    def test_an_action_without_a_handler(self):
        plug = wiring(self.company, handlers={})
        self.assertRefused(self.send('bookings.range', http=client(plug, self.limiter)), 'plug_refused', 401)

    def test_no_company_database(self):
        plug = wiring(self.company, settings=False)
        plug = PlugWiring(plug.config, None, self.company, None, None, None, None, None, 'r', plug.handlers)
        self.assertRefused(self.send('bookings.range', http=client(plug, self.limiter)), 'plug_unavailable', 503)


class Opening(RouteFixture):
    def test_every_refusal_of_plug_open(self):
        for code, status in (('plug_refused', 401), ('plug_shut', 403), ('not_allowed', 403), ('sign_in_required', 403),
                             ('settings_format_old', 409), ('lease_ended', 409), ('company_state_changed', 409)):
            with self.subTest(code=code):
                self.company.calls.clear()
                self.company.answers['plug_open'] = {'code': code}
                self.assertRefused(self.send('bookings.range'), code, status, statements=1)
        self.company.answers['plug_open'] = {'code': 'please_wait', 'retry_after': 17}
        answer = self.send('bookings.range')
        self.assertEqual((answer.status_code, answer.json(), answer.headers['retry-after']),
                         (429, {'code': 'please_wait', 'retry_after': 17}, '17'))
        for odd in ({'code': 'something'}, None, 'x'):
            self.company.answers['plug_open'] = odd
            self.assertRefused(self.send('bookings.range'), 'plug_unavailable', 503, statements=None)

    def test_the_context_owner_scope(self):
        body = BODIES['bookings.detail']
        answer = self.send('bookings.detail', body, role='client_owner', grants=['bookings.see', 'bookings.change'])
        self.assertEqual(answer.status_code, 200, answer.text)
        context = self.plug.handlers['bookings.detail'].contexts[-1]
        token = lease_token(COMPANY_RING, room.OWNER, sid_digest(room.SESSION), 'client_owner', None)
        self.assertEqual((context.session, context.csrf), owner_digests(FakeSettings(), token))
        self.assertEqual((context.scope, context.client, context.place, context.features, context.body,
                          context.settings_format),
                         ('owner', CLIENT, room.WEBSITE_ORIGIN + '/company/booking-support',
                          frozenset({'bookings.see', 'bookings.change'}), body, 3))
        self.assertIsInstance(context.lease_id, UUID)
        opened = self.company.arguments('plug_open')[0]
        self.assertEqual(opened[:6], (context.claims.jti_digest, room.OWNER, 'client_owner', None,
                                      ['bookings.change', 'bookings.see'], sid_digest(room.SESSION)))
        # The room session's start and end, as the token carries them (one start per room session, §9.2).
        self.assertEqual((int(opened[6].timestamp()), int(opened[7].timestamp())), (room.START, room.START + 28800))
        self.assertNotIn(room.SESSION, [value for value in opened if isinstance(value, str)])
        self.assertEqual(opened[10:16], ('bookings.detail', None, body['claim_id'], None, None, None))
        self.assertEqual(opened[16:], (context.session, context.csrf, None, None, [room.KEY.kid], None))
        self.assertEqual(self.company.arguments('plug_record')[0], (context.claims.jti_digest, 'ok'))
        self.assertEqual(self.company.names(), ['plug_open', 'plug_record'])

    def test_the_context_provider_scope(self):
        self.send('bookings.range', role='client_staff', provider='asha', grants=['bookings.see'])
        context = self.plug.handlers['bookings.range'].contexts[-1]
        token = lease_token(PROVIDER_RING, room.STAFF, sid_digest(room.SESSION), 'client_staff', 'asha')
        self.assertEqual((context.session, context.csrf), provider_digests(PROVIDER_RING, token))
        self.assertEqual((context.scope, context.client, context.place),
                         ('provider', 'provider', room.WEBSITE_ORIGIN + '/studio'))

    def test_what_the_body_names_reaches_plug_open(self):
        cases = {'bookings.find': (13, BODIES['bookings.find']['reference']),
                 'payments.done': (14, BODIES['payments.done']['case_id']),
                 'connections.link': (15, 'client_sheet'), 'bookings.close_time': (15, 'asha'),
                 'fees.save': (18, BODIES['fees.save']['settings']), 'website.save': (18, BODIES['website.save']['settings']),
                 'bookings.cancel': (11, BODIES['bookings.cancel']['operation_id'])}
        for action, (index, value) in cases.items():
            with self.subTest(action=action):
                self.company.calls.clear()
                self.assertEqual(self.send(action).status_code, 200)
                found = self.company.arguments('plug_open')[0][index]
                self.assertEqual(getattr(found, 'obj', found), value)
        self.assertEqual(self.company.arguments('plug_open')[-1][21], None)
        for action, body in (('hours.save', BODIES['hours.save']),
                             ('website.save', dict(BODIES['hours.save'], profile={'contact': []}))):
            with self.subTest(action=action, part='profile'):
                self.company.calls.clear()
                self.assertEqual(self.send(action, body).status_code, 200)
                opened = self.company.arguments('plug_open')[0]
                self.assertEqual((opened[18].obj, opened[19], opened[21]), (body['profile'], 'asha', 2))
        for action in ('fees.save', 'website.save'):
            self.company.calls.clear()
            self.send(action)
            opened = self.company.arguments('plug_open')[0]
            self.assertEqual((opened[19], opened[21]), (None, 4))

    def test_a_save_names_a_revision_the_database_can_hold(self):
        for action in ('fees.save', 'website.save', 'hours.save'):
            with self.subTest(action=action):
                too_large = dict(BODIES[action], revision='9' * 19)
                self.assertRefused(self.send(action, too_large), 'plug_refused', 401)

    def test_a_save_carries_one_part_even_without_the_shapes(self):
        """`body_facts` stands on its own: a save with no part, or a profile with no person, is refused."""
        claims = type('C', (), {'rol': 'master', 'prv': None})()
        with mock.patch('appointment_system.plug_routes.lane_body'):
            for action, body in (('fees.save', {'revision': '4'}), ('hours.save', {'revision': '4', 'profile': {}}),
                                 ('website.save', {'revision': '4', 'profile': {}}),
                                 ('hours.save', {'revision': '4', 'settings': {}}),
                                 ('fees.save', {'revision': '4', 'profile': {}, 'provider': 'asha'}),
                                 ('fees.save', {'revision': 4, 'settings': {}})):
                with self.subTest(action=action, body=body), self.assertRaises(PlugRefused) as raised:
                    body_facts(CATALOGUE[action], claims, body)
                self.assertEqual(raised.exception.code, 'plug_refused')
            facts = body_facts(CATALOGUE['website.save'], claims, {'revision': '4', 'profile': {'a': 1}, 'provider': 'asha'})
            self.assertEqual((facts.document, facts.profile_provider, facts.revision), ({'a': 1}, 'asha', 4))

    def test_plug_open_judges_the_profile_the_handler_saves(self):
        """Chunk 02's security review L5: `plug_open` gets the profile as the engine saves it (the parser
        `settings.provider_profile`, which `owner_operations.parsed_profile` runs), not the body's own copy; a profile
        the parser refuses goes as it is (the handler refuses it before anything is saved)."""
        claims = type('C', (), {'rol': 'master', 'prv': None})()
        body = {'revision': '4', 'profile': {'hours': [], 'contact': []}, 'provider': 'asha'}
        with mock.patch('appointment_system.plug_routes.lane_body'):
            for action in ('hours.save', 'website.save'):
                with self.subTest(action=action):
                    with mock.patch('appointment_system.settings.provider_profile',
                                    return_value={'hours': [], 'contact': [], 'parsed': True}) as parser:
                        facts = body_facts(CATALOGUE[action], claims, body)
                    parser.assert_called_once_with(body['profile'])
                    self.assertEqual(facts.document, {'hours': [], 'contact': [], 'parsed': True})
                    facts = body_facts(CATALOGUE[action], claims, body)
                    self.assertEqual(facts.document, body['profile'])
                    self.assertIsNot(facts.document, body['profile'])
            refused = dict(body, profile={'contact': ['a\x01b']})
            self.assertIs(body_facts(CATALOGUE['hours.save'], claims, refused).document, refused['profile'])

    def test_hello_and_scope_none(self):
        self.company.answers['plug_open'] = {'code': 'ok', 'lease_id': None, 'scope': None, 'format': 2}
        answer = self.send('plug.hello', role='client_staff', provider='asha', grants=[])
        self.assertEqual(answer.status_code, 200)
        context = self.plug.handlers['plug.hello'].contexts[-1]
        self.assertEqual((context.scope, context.lease_id, context.session, context.settings_format), (None, None, None, 2))
        self.assertEqual(self.company.arguments('plug_open')[0][16:18], (None, None))

    def test_a_ring_change_makes_new_digests(self):
        plug = wiring(self.company, settings=FakeSettings(NEXT_COMPANY_RING))
        self.send('bookings.range', http=client(plug, self.limiter))
        self.send('bookings.range')
        first, second = (parameters[16] for parameters in self.company.arguments('plug_open'))
        self.assertNotEqual(first, second)

    def test_provider_scope_without_its_ring(self):
        plug = wiring(self.company, provider_ring=None)
        self.assertRefused(self.send('bookings.range', role='client_staff', provider='asha', grants=['bookings.see'],
                                     http=client(plug, self.limiter)), 'plug_unavailable', 503)

    def test_every_accepted_write_runs_without_a_separate_freshness_step(self):
        """RD-48, P-2: the signed request is the evidence; no write waits for a touch or a fresh lease."""
        for name, rule in CATALOGUE.items():
            if name == 'plug.sign_out':
                continue
            with self.subTest(action=name):
                self.company.calls.clear()
                answer = self.send(name)
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(self.company.names(), ['plug_open', 'plug_record'])


class Handlers(RouteFixture):
    def answer_with(self, result, action='bookings.range'):
        self.plug.handlers[action].answer = result
        self.company.calls.clear()
        return self.send(action)

    def test_answers_pass_through_and_are_recorded(self):
        answer = self.answer_with((202, {'code': 'pending', 'generation': 'x'}), 'site.booking')
        self.assertEqual((answer.status_code, answer.json()), (202, {'code': 'pending', 'generation': 'x'}))
        self.assertEqual(self.company.arguments('plug_record')[0][1], 'pending')
        self.answer_with((200, {'items': []}))
        self.assertEqual(self.company.arguments('plug_record')[0][1], 'ok')

    def test_an_engine_refusing_the_session_ends_the_lease(self):
        for raised in (PlugRefused('lease_ended', 409), ControlError('company_session_required', 401)):
            with self.subTest(raised=raised):
                answer = self.answer_with(raised)
                self.assertRefused(answer, 'lease_ended', 409, statements=None)
                self.assertEqual(self.company.names(), ['plug_open', 'plug_end_lease', 'plug_record'])
                lease = self.company.arguments('plug_end_lease')[0]
                self.assertEqual(lease[1], 'engine_refused')
        self.company.answers['plug_end_lease'] = StorageUnavailable()
        self.assertRefused(self.answer_with(PlugRefused('lease_ended', 409)), 'lease_ended', 409, statements=None)

    def test_engine_errors(self):
        cases = ((ControlError('reason_required', 422), 422, {'code': 'reason_required'}),
                 (ControlError('unknown_provider', 404), 404, {'code': 'unknown_provider'}),
                 (ControlError('company_state_changed', 409), 409, {'code': 'company_state_changed'}),
                 (ControlError('invalid_company_request', 422), 422, {'code': 'invalid_request'}),
                 (ControlError('company_access_rejected', 403), 503, {'code': 'plug_unavailable'}),
                 (ControlError(), 503, {'code': 'plug_unavailable'}),
                 (Rejected('invalid_input', 'x', 400), 422, {'code': 'invalid_request'}),
                 (Rejected('temporarily_unavailable', 'x', 503), 503, {'code': 'plug_unavailable'}),
                 (StorageUnavailable(), 503, {'code': 'plug_unavailable'}),
                 (KeyError('surprise'), 503, {'code': 'plug_unavailable'}),
                 (PlugRefused('not_allowed', 403), 403, {'code': 'not_allowed'}),
                 ((200, ['not', 'a', 'dict']), 503, {'code': 'plug_unavailable'}),
                 (('200', {}), 503, {'code': 'plug_unavailable'}))
        for result, status, body in cases:
            with self.subTest(result=repr(result)[:40]):
                answer = self.answer_with(result)
                self.assertEqual((answer.status_code, answer.json()), (status, body))
                self.assertEqual(self.company.arguments('plug_record')[0][1], body.get('code') or 'refused')

    def test_database_failures_are_plug_unavailable(self):
        for name, action in (('plug_open', 'bookings.range'), ('plug_sign_out', 'plug.sign_out')):
            for error in (StorageUnavailable(), ControlError()):
                with self.subTest(name=name, error=error):
                    self.company.calls.clear()
                    self.company.answers = FakeCompany().answers | {name: error}
                    self.assertRefused(self.send(action), 'plug_unavailable', 503, statements=None)

    def test_a_failed_record_does_not_change_the_answer(self):
        self.company.answers['plug_record'] = StorageUnavailable()
        self.assertEqual(self.send('bookings.range').status_code, 200)

    def test_an_unexpected_failure_is_plug_unavailable(self):
        with mock.patch.object(plug_routes, 'handle', side_effect=RuntimeError('boom')):
            self.assertRefused(self.send('bookings.range'), 'plug_unavailable', 503)


class OwnActions(RouteFixture):
    def test_sign_out_with_any_valid_token_of_the_room_session(self):
        self.company.answers['plug_sign_out'] = {'code': 'signed_out'}
        for options in ({}, {'role': 'client_staff', 'provider': 'asha', 'grants': []},
                        {'start': int(time.time()) - 28000}):
            with self.subTest(options=options):
                self.company.calls.clear()
                answer = self.send('plug.sign_out', **options)
                self.assertEqual((answer.status_code, answer.json()), (200, {'code': 'signed_out'}))
                self.assertEqual(self.company.names(), ['plug_sign_out'])
        self.company.calls.clear()
        self.send('plug.sign_out')
        arguments = self.company.arguments('plug_sign_out')[0]
        self.assertEqual(arguments[1:5], (room.MASTER, 'master', None, sid_digest(room.SESSION)))
        self.assertEqual((arguments[6], arguments[7]), (['pwd'], [room.KEY.kid]))
        self.assertEqual(len(arguments), 8)

    def test_sign_out_refusals(self):
        for code, status in (('plug_shut', 403), ('plug_refused', 401), ('surprise', 503)):
            with self.subTest(code=code):
                self.company.calls.clear()
                self.company.answers['plug_sign_out'] = {'code': code}
                self.assertRefused(self.send('plug.sign_out'), code if status != 503 else 'plug_unavailable', status,
                                   statements=1)

    def test_the_room_has_no_shut_any_more(self):
        """Room map §9.2: `plug.shut` left the catalogue; the operator tool's shut stays (test_plug_tool)."""
        payload = room.claims('plug.shut', b'{}')
        answer = self.http.post('/api/plug/v1/plug.shut', content=b'{}', headers={
            'authorization': 'Bearer ' + room.token(payload), 'content-type': 'application/json'})
        self.assertRefused(answer, 'plug_refused', 401)
        self.assertNotIn('plug.shut', CATALOGUE)
        self.assertFalse(hasattr(plug_routes, 'shut_handler'))


class Limiter(RouteFixture):
    def test_failing_unsigned_requests_wait_after_thirty_failures(self):
        clock = [1000.0]
        self.limiter = FailureLimiter(clock=lambda: clock[0])
        self.http = client(self.plug, self.limiter)
        forged = {'key': room.NEXT_KEY, 'header': {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': room.KEY.kid}}
        for _ in range(30):
            self.assertRefused(self.send('bookings.range', **forged), 'plug_refused', 401)
        answer = self.send('bookings.range', **forged)
        self.assertEqual((answer.status_code, answer.json(), answer.headers['retry-after']),
                         (429, {'code': 'please_wait', 'retry_after': 60}, '60'))
        answer = self.http.get('/api/plug/v1/plug.hello')
        self.assertEqual(answer.status_code, 429)
        # A correctly signed request keeps its own refusal, and a good one passes.
        self.assertRefused(self.send('bookings.range', iss='https://other.example.test'), 'plug_refused', 401)
        self.assertRefused(self.send('fees.read', role='client_staff', provider='asha', grants=[]), 'not_allowed', 403)
        self.assertEqual(self.send('bookings.range').status_code, 200)
        clock[0] += 30
        self.assertEqual(self.send('bookings.range', **forged).json()['retry_after'], 30)
        clock[0] += 31
        self.assertRefused(self.send('bookings.range', **forged), 'plug_refused', 401, statements=None)

    def test_only_refusals_of_the_plug_are_counted(self):
        limiter = FailureLimiter(limit=1)
        self.assertEqual(limiter.answer(PlugRefused('plug_unavailable', 503))[0], 503)
        self.assertEqual(limiter.answer(PlugRefused('plug_refused', 401))[0], 401)
        self.assertEqual(limiter.answer(PlugRefused('plug_refused', 401))[0], 429)

    def test_refusal_shapes(self):
        self.assertEqual(refusal('not_allowed'), (403, {'code': 'not_allowed'}, {}))
        self.assertEqual(refusal('please_wait'), (429, {'code': 'please_wait', 'retry_after': 1}, {'Retry-After': '1'}))
        self.assertEqual(refusal('unheard_of')[0], 503)


class Pieces(unittest.TestCase):
    def test_engine_answer(self):
        self.assertEqual(engine_answer({'code': 'ok', 'items': []}, frozenset({'ok'})), (200, {'code': 'ok', 'items': []}))
        self.assertEqual(engine_answer({'code': 'invalid_closure'}, frozenset()), (422, {'code': 'invalid_closure'}))
        # 069/070 (build map request M-3): the staff save's answer when the public read would pass its limit.
        self.assertEqual(engine_answer({'code': 'read_too_large'}, frozenset({'saved'})), (422, {'code': 'read_too_large'}))
        self.assertEqual(engine_answer({'code': 'time_already_reserved', 'x': 1}, frozenset()),
                         (409, {'code': 'time_already_reserved'}))
        self.assertEqual(engine_answer({'code': 'cancel_not_started'}, frozenset({'cancelled'})),
                         (409, {'code': 'cancel_not_started'}))
        for value, code in (({'code': 'access_unavailable'}, 'lease_ended'), ({'code': 'surprise'}, 'plug_unavailable'),
                            ({}, 'plug_unavailable'), (None, 'plug_unavailable'), ({'code': 1}, 'plug_unavailable')):
            with self.subTest(value=value), self.assertRaises(PlugRefused) as raised:
                engine_answer(value, frozenset({'ok'}))
            self.assertEqual(raised.exception.code, code)

    def test_control_answer(self):
        with self.assertRaises(PlugRefused):
            control_answer(ControlError('reason_required', 503))
        self.assertEqual(control_answer(ControlError('provider_must_stay', 409)), (409, {'code': 'provider_must_stay'}))

    def test_outcome(self):
        self.assertEqual(outcome_of(200, {'code': 'cancelled'}), 'cancelled')
        self.assertEqual(outcome_of(200, {'code': 'Not A Code'}), 'ok')
        self.assertEqual(outcome_of(422, {}), 'refused')

    def test_supported_actions_and_lane_handlers(self):
        plug = wiring(handlers={'bookings.range': None})
        self.assertEqual(supported_actions(plug), {'bookings.range', 'plug.sign_out'})
        from appointment_system import plug_actions, plug_actions_b, plug_actions_messages, plug_actions_staff
        # Part B's handlers are laid over part A's (its new actions and the four it extends), and 070's staff handlers
        # over both (contract §15.4: a team member's key in its own provider scope); chunk 04's channel actions (081,
        # lane M's handlers) beside them.
        self.assertEqual(handlers_from_lanes(), {**plug_actions.HANDLERS, **plug_actions_b.HANDLERS,
                                                 **plug_actions_staff.HANDLERS, **plug_actions_messages.HANDLERS})
        self.assertTrue(set(plug_actions_messages.HANDLERS).isdisjoint(set(plug_actions.HANDLERS)
                                                                        | set(plug_actions_b.HANDLERS)))
        self.assertTrue(set(plug_actions_staff.HANDLERS) <= set(plug_actions.HANDLERS) | set(plug_actions_b.HANDLERS))
        import importlib
        real = importlib.import_module

        def missing(name, package=None):
            if name in ('.plug_actions', '.plug_actions_b', '.plug_actions_staff', '.plug_filters',
                        '.plug_actions_messages'):
                error = ModuleNotFoundError(name)
                error.name = package + name
                raise error
            return real(name, package)
        with mock.patch('importlib.import_module', side_effect=missing):
            self.assertEqual(handlers_from_lanes(), {})
            facts = body_facts(CATALOGUE['website.read'], type('C', (), {'rol': 'master', 'prv': None})(), {})
            self.assertIsNone(facts.resource)

        def broken(name, package=None):
            error = ModuleNotFoundError('dependency')
            error.name = 'something_else'
            raise error
        with mock.patch('importlib.import_module', side_effect=broken):
            with self.assertRaises(ModuleNotFoundError):
                handlers_from_lanes()
            with self.assertRaises(ModuleNotFoundError):
                body_facts(CATALOGUE['website.read'], type('C', (), {'rol': 'master', 'prv': None})(), {})

    def test_the_agency_copy_is_refused_even_without_the_filters(self):
        import importlib
        real = importlib.import_module

        def missing(name, package=None):
            if name in ('.plug_actions', '.plug_filters'):
                error = ModuleNotFoundError(name)
                error.name = package + name
                raise error
            return real(name, package)
        owner = type('C', (), {'rol': 'client_owner', 'prv': None})()
        staff = type('C', (), {'rol': 'client_staff', 'prv': 'asha'})()
        for rule, who, body in ((CATALOGUE['connections.link'], owner, {'resource': 'agency_sheet'}),
                                (CATALOGUE['connections.link'], owner, {'resource': 'client_sheet'}),
                                (CATALOGUE['bookings.close_time'], staff, {'resource_id': 'meera'}),
                                # Chunk 04 (B6): her closure is public only as her own leave.
                                (CATALOGUE['bookings.close_time'], staff,
                                 {'resource_id': 'asha', 'public': {'kind': 'closed', 'names': {'en': 'Christmas'}}}),
                                (CATALOGUE['bookings.close_time'], staff, {'resource_id': 'asha', 'public': {}})):
            with self.subTest(action=rule.name, body=body), mock.patch('importlib.import_module', side_effect=missing), \
                    self.assertRaises(PlugRefused) as raised:
                body_facts(rule, who, body)
            self.assertEqual(raised.exception.code, 'not_allowed')

    def test_text_members_must_be_text(self):
        claims = type('C', (), {'rol': 'master', 'prv': None})()
        with mock.patch('appointment_system.plug_routes.lane_body'):
            for body in ({'resource': 1}, {'case_id': 'X'}, {'operation_id': str(uuid4()).upper()}):
                with self.subTest(body=body), self.assertRaises(PlugRefused):
                    body_facts(CATALOGUE['connections.link'], claims, body)

    def test_handle_rejects_bad_digests_from_another_ring(self):
        from appointment_system.plug_leases import lease_secrets_for
        plug = wiring()
        token = lease_token(COMPANY_RING, room.OWNER, room.SESSION, 'client_owner', None)
        session, csrf = owner_digests(FakeSettings(), token)
        row = {'scope': 'owner', 'sub': UUID(room.OWNER), 'sid': room.SESSION, 'role': 'client_owner',
               'provider_id': None, 'session_digest': session}
        self.assertEqual(lease_secrets_for(plug, row), (session, csrf))
        staff_token = lease_token(PROVIDER_RING, room.STAFF, room.SESSION, 'client_staff', 'asha')
        staff = {'scope': 'provider', 'sub': room.STAFF, 'sid': room.SESSION, 'role': 'client_staff', 'provider_id': 'asha',
                 'session_digest': provider_digests(PROVIDER_RING, staff_token)[0]}
        self.assertEqual(lease_secrets_for(plug, staff)[0], staff['session_digest'])
        with self.assertRaises(PlugRefused) as raised:
            lease_secrets_for(plug, dict(row, session_digest='00' * 32))
        self.assertEqual(raised.exception.code, 'lease_ended')
        with self.assertRaises(ValueError):
            lease_token(None, room.OWNER, room.SESSION, 'master', None)


if __name__ == '__main__':
    unittest.main()
