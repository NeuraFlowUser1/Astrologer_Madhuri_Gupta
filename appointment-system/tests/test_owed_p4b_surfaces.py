"""Owed by P4 A9 (register `2026-11-24-v2-p4-end/tests-owed.md` §A9; chunk 03, lane T2): `contracts/surfaces.json` has
`/api/phone-code` as a booking prefix, so the phone code is closed with booking. No database.

Checked through the code that reads the file: `surfaces.BOOKING_API_PREFIXES` (chunk 04 D1 renamed the list) and `classify` (every spelling the host may
hand over, the prefix's boundary, a declared surface unable to reopen it), `visibility.BookingVisibility` (closed,
unreadable state and open), and the composed application (`create_application`): with booking off, each of the three
phone-code addresses answers `page_unavailable` before any database call; with booking on, the same request reaches
the route. The host router's JavaScript half (`hosting/surface-policy.mjs`) is the Node lane's.
"""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system import surfaces
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.secret_configuration import booking_settings
from appointment_system.surfaces import BOOKING_API_PREFIXES, PROTECTED_PREFIXES, classify
from appointment_system.visibility import BookingVisibility
from appointment_system import turnstile as ts
from . import test_owed_p4_phone_code as phone_tests
from .test_application import Reader, environment

RELEASE = Path(__file__).resolve().parents[1]
ADDRESSES = ('/api/phone-code/start', '/api/phone-code/resend', '/api/phone-code/check')


class ThePolicyFile(unittest.TestCase):
    def test_the_file_lists_the_prefix_once_among_the_booking_prefixes(self):
        policy = json.loads((RELEASE / 'contracts/surfaces.json').read_text())
        # Chunk 04 D1: the booking list is now `booking_api_prefixes` (the page addresses are a list of their own).
        self.assertEqual(policy['booking_api_prefixes'].count('/api/phone-code'), 1)
        for other in ('page_prefixes', 'protected_prefixes', 'protected_exact', 'retired_prefixes', 'retired_kept'):
            self.assertFalse(any(item == '/api/phone-code' or item.startswith('/api/phone-code/') for item in policy[other]), other)
        self.assertEqual(BOOKING_API_PREFIXES, tuple(policy['booking_api_prefixes']))
        self.assertIn('/api/phone-code', BOOKING_API_PREFIXES)
        self.assertNotIn('/api/phone-code', PROTECTED_PREFIXES)


class Classify(unittest.TestCase):
    def test_every_phone_code_address_is_booking(self):
        for path in ADDRESSES + ('/api/phone-code', '/api/phone-code/', '/API/Phone-Code/Start', '//api//phone-code///check',
                                 '/api/phone-code/start.html', '/api/phone-code/index.html', '/api/phone-code/anything/else'):
            with self.subTest(path=path):
                self.assertEqual(classify(path), 'booking')

    def test_the_prefix_stops_at_its_own_boundary(self):
        for path in ('/api/phone-codes', '/api/phone-code-start', '/api/phonecode/start', '/api/phone'):
            with self.subTest(path=path):
                self.assertEqual(classify(path), 'general')

    def test_odd_spellings_are_invalid_not_open(self):
        for path in ('/api/phone-code/../booking', '/api/phone-code/%2e%2e', '/api/phone-code/start?x=1',
                     '/api/phone-code\\start', '/api/phone-code/\x00', 'api/phone-code/start', 42):
            with self.subTest(path=path):
                self.assertEqual(classify(path), 'invalid')

    def test_a_declared_surface_cannot_reopen_it(self):
        declared = installation() | {'surfaces': [{'path': '/api/phone-code', 'class': 'general'},
                                                  {'path': '/api/phone-code/start', 'class': 'general'}]}
        with patch.object(surfaces, 'installation', return_value=declared):
            for path in ADDRESSES:
                with self.subTest(path=path):
                    self.assertEqual(classify(path), 'booking')

    def test_declared_surfaces_still_classify_their_own_addresses(self):
        declared = installation() | {'surfaces': [{'path': '/', 'class': 'general'}, {'path': '/api/phone', 'class': 'booking'},
                                                  {'path': '/courses', 'class': 'enquiry'}]}
        with patch.object(surfaces, 'installation', return_value=declared):
            self.assertEqual(classify('/api/phone'), 'booking')  # its exact entry
            self.assertEqual(classify('/courses/first'), 'enquiry')  # its nearest declared ancestor
            self.assertEqual(classify('/api/phone-codes'), 'general')  # not under /api/phone, nor the booking prefix
            self.assertEqual(classify('/api/phone-code/start'), 'booking')

    def test_without_the_prefix_the_same_address_would_be_open(self):
        # The guard really rests on this one entry: take it out and the addresses fall through to 'general'.
        others = tuple(prefix for prefix in BOOKING_API_PREFIXES if prefix != '/api/phone-code')
        with patch.object(surfaces, 'BOOKING_API_PREFIXES', others):
            self.assertEqual(classify('/api/phone-code/start'), 'general')
        self.assertEqual(classify('/api/phone-code/start'), 'booking')


class Inner:
    def __init__(self):
        self.calls = []

    async def __call__(self, scope, receive, send):
        self.calls.append(scope['path'])
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'{}'})


class Unreadable:
    async def read(self):
        from appointment_system.service_control import ControlError
        raise ControlError('projection_unavailable')


def request(guard, path, method='POST'):
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)
    scope = {'type': 'http', 'path': path, 'method': method, 'headers': [], 'query_string': b''}
    asyncio.run(guard(scope, receive, send))
    status = sent[0]['status']
    body = b''.join(message.get('body', b'') for message in sent[1:])
    return status, json.loads(body)


class Guard(unittest.TestCase):
    def test_closed_booking_closes_the_phone_code(self):
        for reader, expected in ((Reader(False), (404, {'code': 'page_unavailable'})),
                                 (Unreadable(), (404, {'code': 'booking_unavailable', 'enabled': False})),
                                 (None, (404, {'code': 'booking_unavailable', 'enabled': False}))):
            for path in ADDRESSES:
                with self.subTest(reader=type(reader).__name__, path=path):
                    inner = Inner()
                    self.assertEqual(request(BookingVisibility(inner, reader), path), expected)
                    self.assertEqual(inner.calls, [])

    def test_open_booking_lets_it_through(self):
        inner = Inner()
        reader = Reader(True)
        for path in ADDRESSES:
            self.assertEqual(request(BookingVisibility(inner, reader), path), (200, {}))
        self.assertEqual(inner.calls, list(ADDRESSES))
        # Read once before and once as the answer starts (an answer never escapes a switch to off).
        self.assertEqual(reader.calls, 2 * len(ADDRESSES))


class SwitchedOffMidway(unittest.TestCase):
    def test_an_answer_never_escapes_a_switch_to_off(self):
        class Flipping:
            def __init__(self):
                self.answers = [True, False]

            async def read(self):
                return {'enabled': self.answers.pop(0), 'activation_epoch': '546d4db9-b5ce-42e9-84ce-85aa356be8a8'}
        for path in ADDRESSES:
            with self.subTest(path=path):
                inner = Inner()
                self.assertEqual(request(BookingVisibility(inner, Flipping()), path), (404, {'code': 'page_unavailable'}))
                self.assertEqual(inner.calls, [path])  # the route ran, but its answer was replaced

    def test_a_new_activation_also_closes_the_answer(self):
        class Reactivated:
            def __init__(self):
                self.epochs = ['546d4db9-b5ce-42e9-84ce-85aa356be8a8', '0b5c8d9e-1f2a-4b3c-8d4e-5f6a7b8c9d0e']

            async def read(self):
                return {'enabled': True, 'activation_epoch': self.epochs.pop(0)}
        self.assertEqual(request(BookingVisibility(Inner(), Reactivated()), ADDRESSES[0]), (404, {'code': 'page_unavailable'}))


class Composed(unittest.TestCase):
    """The real application: the phone code's routes sit behind the booking switch."""

    def client(self, store, enabled):
        application = create_application(store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                          projection_reader=Reader(enabled), phone_code_keys=phone_tests.keys(),
                                          turnstile=Mock(verify=Mock(return_value=ts.VERIFIED)),
                                          message_mode=phone_tests.practice(), wake_publisher=Mock())
        return TestClient(application, base_url=installation()['origin'])

    def bodies(self):
        return {'/api/phone-code/start': {'operation_id': str(uuid4()), 'phone': '+91 98765 43212', 'language': 'en',
                                          'turnstile_token': 'tok'},
                '/api/phone-code/resend': {'operation_id': str(uuid4()), 'challenge': str(uuid4())},
                '/api/phone-code/check': {'operation_id': str(uuid4()), 'challenge': str(uuid4()), 'code': '204918'}}

    def test_booking_off_answers_before_any_database_call(self):
        store = phone_tests.CodeStore({'start': phone_tests.SENT, 'resend': phone_tests.SENT, 'key': 'current'})
        headers = {'Origin': installation()['origin']}
        with self.client(store, False) as client:
            for path, body in self.bodies().items():
                with self.subTest(path=path):
                    response = client.post(path, json=body, headers=headers)
                    self.assertEqual((response.status_code, response.json()), (404, {'code': 'page_unavailable'}))
                    self.assertEqual(response.headers['cache-control'], 'private, no-store')
        self.assertEqual(store.code_calls, [])

    def test_booking_on_reaches_the_route(self):
        store = phone_tests.CodeStore({'resend': phone_tests.SENT})
        headers = {'Origin': installation()['origin']}
        with self.client(store, True) as client:
            self.assertEqual(client.post('/api/checkout-context', json={}, headers=headers).status_code, 200)
            response = client.post('/api/phone-code/resend', json=self.bodies()['/api/phone-code/resend'], headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([call[0] for call in store.code_calls], ['resend'])
