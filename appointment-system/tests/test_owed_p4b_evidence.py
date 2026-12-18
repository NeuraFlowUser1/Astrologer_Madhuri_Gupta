"""Owed by P4 A8's hosting part (register `2026-11-24-v2-p4-end/tests-owed.md` §A8: "`tests/test_hosting.py`'s evidence test
gains `messages`"; chunk 03, lane T2). No database, no provider.

`configuration_evidence._messages`: the exact shape it accepts (and copies), and every refusal; the private
configuration route answering `messages` only when given, copied so a later change to the caller's value cannot reach
it. The composed host (`hosting.create_hosted_application`, test_hosting's harness) with every message value set,
with none, and with broken ones: `messages` reports whether MSG91's value parsed and its channels, the message mode with
how many practice recipients, and whether the phone code's keys and the Turnstile secret are set, and never a key,
authkey, number, sender, address or secret (N2's search of this answer).
"""
from copy import deepcopy
import json
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from appointment_system.configuration import installation
from appointment_system.configuration_evidence import COMPONENTS, MESSAGES, _messages, add_configuration_route
from appointment_system.hosting import create_hosted_application
from appointment_system import message_mode as mm, msg91, phone_code as pc, turnstile as ts
from . import test_hosting as hosting_tests
from . import test_owed_p4_phone_code as phone_tests

PATH = '/api/internal/recovery/configuration'
AUTHKEY = 'Synthetic_authkey-9876543210'  # MSG91's own form: letters, digits, _ and -
REPORT_KEYS = ['r' * 32 + '-first-report', 'R' * 36 + '-second-report']
NUMBER, SENDER = '919800000099', 'EXMPLE'
PRACTICE_PHONES = ['+919876543210', '+919876543211']
PRACTICE_EMAIL = 'owner@example.com'
TURNSTILE_SECRET = '0x4AAAAAAA.synthetic-turnstile'


def good():
    return {'msg91': {'parsed': True, 'declared': True, 'channels': ['whatsapp', 'sms']},
            'message_mode': {'declared': 'practice', 'build': 'sealed', 'accepted': 'practice', 'reason': 'practice_declared',
                             'practice_recipients': {'phones': 2, 'emails': 1}, 'practice_recipients_declared': True},
            # Chunk 04 (K-3, K-4): whether the private link's ring is set.
            'phone_code': {'keys': True, 'message_values': True, 'link_keys': True,
                           'turnstile': {'configured': True, 'test_secret': False, 'usable': True}}}


def changed(path, value):
    copy = good()
    target = copy
    for name in path[:-1]:
        target = target[name]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return copy


class Shape(unittest.TestCase):
    def test_the_fixed_shape_is_accepted_copied_and_its_channels_sorted(self):
        value = good()
        shown = _messages(value)
        self.assertEqual(set(shown), MESSAGES)
        self.assertEqual(shown['msg91']['channels'], ['sms', 'whatsapp'])
        self.assertEqual(value['msg91']['channels'], ['whatsapp', 'sms'])
        for name in ('msg91', 'message_mode', 'phone_code'):
            self.assertIsNot(shown[name], value[name])
        self.assertIsNot(shown['message_mode']['practice_recipients'], value['message_mode']['practice_recipients'])
        self.assertIsNot(shown['phone_code']['turnstile'], value['phone_code']['turnstile'])
        self.assertIsNone(_messages(None))

    def test_the_accepted_variants(self):
        for path, value in ((('msg91', 'channels'), []), (('msg91', 'channels'), ['sms']), (('msg91', 'parsed'), True),
                            (('message_mode', 'declared'), None), (('message_mode', 'declared'), 'live'),
                            (('message_mode', 'declared'), 'invalid'), (('message_mode', 'build'), 'development'),
                            (('message_mode', 'accepted'), None), (('message_mode', 'accepted'), 'live'),
                            (('message_mode', 'practice_recipients'), None),
                            (('message_mode', 'practice_recipients'), {'phones': 10, 'emails': 10}),
                            (('phone_code', 'keys'), False), (('phone_code', 'turnstile'),
                                                              {'configured': False, 'test_secret': False, 'usable': False})):
            with self.subTest(path=path, value=value):
                self.assertEqual(_messages(changed(path, value))[path[0]][path[1]], sorted(value) if path[1] == 'channels' else value)
        unparsed = good()
        unparsed['msg91'] = {'parsed': False, 'declared': False, 'channels': []}
        self.assertEqual(_messages(unparsed)['msg91'], {'parsed': False, 'declared': False, 'channels': []})

    def test_every_refusal(self):
        cases = [((), 'not a dict'), (('msg91',), KeyError), (('extra',), True),
                 (('msg91',), None), (('msg91', 'extra'), 1), (('msg91', 'parsed'), 1), (('msg91', 'declared'), 'yes'),
                 (('msg91', 'channels'), 'sms'), (('msg91', 'channels'), ['email']), (('msg91', 'channels'), ['sms', 'sms']),
                 (('message_mode',), []), (('message_mode', 'reason'), KeyError), (('message_mode', 'declared'), 'test'),
                 (('message_mode', 'build'), 'production'), (('message_mode', 'accepted'), 'invalid'),
                 (('message_mode', 'reason'), None), (('message_mode', 'practice_recipients_declared'), 1),
                 (('message_mode', 'practice_recipients'), {'phones': 1}),
                 (('message_mode', 'practice_recipients'), {'phones': 0, 'emails': 1}),
                 (('message_mode', 'practice_recipients'), {'phones': 11, 'emails': 1}),
                 (('message_mode', 'practice_recipients'), {'phones': True, 'emails': 1}),
                 (('message_mode', 'practice_recipients'), {'phones': '2', 'emails': 1}),
                 (('message_mode', 'practice_recipients'), [2, 1]),
                 (('phone_code',), 'set'), (('phone_code', 'extra'), True), (('phone_code', 'keys'), None),
                 (('phone_code', 'message_values'), 1), (('phone_code', 'link_keys'), None),
                 (('phone_code', 'link_keys'), KeyError), (('phone_code', 'turnstile'), True),
                 (('phone_code', 'turnstile', 'usable'), KeyError), (('phone_code', 'turnstile', 'usable'), 'yes'),
                 (('phone_code', 'turnstile', 'extra'), False)]
        for path, value in cases:
            with self.subTest(path=path, value=value):
                broken = value if path == () else changed(path, value)
                with self.assertRaises(ValueError):
                    _messages(broken)
        unparsed_channels = changed(('msg91', 'parsed'), False)
        with self.assertRaises(ValueError):
            _messages(unparsed_channels)  # channels reported although the value did not parse

    def test_the_route_is_not_added_with_bad_evidence(self):
        app = FastAPI()
        with self.assertRaises(ValueError):
            add_configuration_route(app, None, dict.fromkeys(COMPONENTS, True), 'a' * 64, messages=changed(('msg91', 'parsed'), 1))
        self.assertFalse(any(getattr(route, 'path', None) == PATH for route in app.routes))


class Key:
    def __init__(self, accepted):
        self.accepted = accepted

    def accepts(self, headers):
        return self.accepted


class Route(unittest.TestCase):
    def answer(self, **options):
        app = FastAPI()
        add_configuration_route(app, Key(True), dict.fromkeys(COMPONENTS, True), 'a' * 64, **options)
        return app

    def test_messages_answered_only_when_given_and_frozen_when_added(self):
        value = good()
        app = self.answer(messages=value)
        value['msg91']['channels'].append('email')
        value['phone_code']['turnstile']['usable'] = 'changed'
        client = TestClient(app)
        first = client.post(PATH, json={}).json()
        self.assertEqual(first['messages'], _messages(good()))
        self.assertEqual(client.post(PATH, json={}).json(), first)
        self.assertNotIn('messages', TestClient(self.answer()).post(PATH, json={}).json())

    def test_the_key_still_guards_the_answer(self):
        app = FastAPI()
        add_configuration_route(app, Key(False), dict.fromkeys(COMPONENTS, True), 'a' * 64, messages=good())
        reply = TestClient(app).post(PATH, json={})
        self.assertEqual((reply.status_code, reply.json()), (401, {'code': 'unauthorized'}))


def msg91_value(**changes):
    facts = installation()
    value = {'version': 1, 'installation_id': facts['installation_id'], 'environment': facts['environment'], 'authkey': AUTHKEY,
             'whatsapp': {'integrated_number': NUMBER}, 'sms': {'sender': SENDER}, 'webhook_keys': list(REPORT_KEYS)}
    value.update(changes)
    return json.dumps(value)


class Composed(unittest.TestCase):
    """The hosted application as `hosting.create_hosted_application` builds it (test_hosting's harness; the message values
    belong to the test installation, so Turnstile's published test secret is usable there)."""

    def setUp(self):
        self.base = hosting_tests.Hosting('test_configuration_evidence_shows_whether_saved_work_can_ring_the_worker')
        self.base.setUp()
        for item in self.base.patches:
            self.addCleanup(item.stop)
        self.base.patches[:] = []

    def reply(self, extra):
        client = TestClient(create_hosted_application(self.base.env | extra, release_digest='a' * 64), base_url=installation()['origin'])
        reply = client.post(PATH, json={}, headers={'Authorization': 'Bearer ' + self.base.keys['RECOVERY']})
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply

    def everything(self):
        keys = phone_tests.secrets_environment()
        return {msg91.VALUE_NAME: msg91_value(), mm.MODE_VALUE: 'practice',
                mm.PRACTICE_VALUE: json.dumps({'phones': PRACTICE_PHONES, 'emails': [PRACTICE_EMAIL]}),
                pc.DIGEST_KEYS: keys[pc.DIGEST_KEYS], pc.VALUES_KEYS: keys[pc.VALUES_KEYS],
                ts.SECRET_NAME: TURNSTILE_SECRET}

    def test_every_message_value_set(self):
        extra = self.everything()
        reply = self.reply(extra)
        shown = reply.json()['messages']
        self.assertEqual(shown['msg91'], {'parsed': True, 'declared': True, 'channels': ['sms', 'whatsapp']})
        self.assertEqual(shown['phone_code'], {'keys': True, 'message_values': True, 'link_keys': False,
                                               'turnstile': {'configured': True, 'test_secret': False, 'usable': True}})
        mode = shown['message_mode']
        self.assertEqual((mode['declared'], mode['practice_recipients'], mode['practice_recipients_declared']),
                         ('practice', {'phones': 2, 'emails': 1}, True))
        self.assertIn(mode['build'], ('development', 'sealed'))
        self.assertEqual(mode['accepted'], 'practice')
        # N2: nothing private in the answer.
        hidden = [AUTHKEY, NUMBER, SENDER, PRACTICE_EMAIL, TURNSTILE_SECRET, *REPORT_KEYS, *PRACTICE_PHONES,
                  *[item for name in (pc.DIGEST_KEYS, pc.VALUES_KEYS) for item in json.loads(extra[name])['keys'].values()]]
        for secret in hidden:
            self.assertNotIn(secret, reply.text)
            self.assertNotIn(secret, json.dumps(reply.headers.raw, default=repr))

    def test_no_message_value_set(self):
        shown = self.reply({}).json()['messages']
        self.assertEqual(shown['msg91'], {'parsed': False, 'declared': False, 'channels': []})
        self.assertEqual(shown['phone_code'], {'keys': False, 'message_values': False, 'link_keys': False,
                                               'turnstile': {'configured': False, 'test_secret': False, 'usable': False}})
        self.assertEqual((shown['message_mode']['declared'], shown['message_mode']['practice_recipients'],
                          shown['message_mode']['practice_recipients_declared']), (None, None, False))

    def test_broken_values_close_only_their_own_part(self):
        keys = phone_tests.secrets_environment()
        extra = {msg91.VALUE_NAME: msg91_value(environment='production'), mm.MODE_VALUE: 'LIVE',
                 mm.PRACTICE_VALUE: '{"phones": []}', pc.DIGEST_KEYS: keys[pc.DIGEST_KEYS],
                 ts.SECRET_NAME: '1x' + '0' * 31 + 'AA'}
        reply = self.reply(extra)
        shown = reply.json()['messages']
        self.assertEqual(shown['msg91'], {'parsed': False, 'declared': True, 'channels': []})
        self.assertEqual(shown['phone_code'], {'keys': False, 'message_values': False, 'link_keys': False,
                                               'turnstile': {'configured': True, 'test_secret': True, 'usable': True}})
        self.assertEqual((shown['message_mode']['declared'], shown['message_mode']['accepted'],
                          shown['message_mode']['practice_recipients'], shown['message_mode']['practice_recipients_declared']),
                         ('invalid', None, None, True))
        self.assertTrue(reply.json()['configured']['recovery_contract'])
        self.assertNotIn(AUTHKEY, reply.text)

    def test_only_whatsapp_or_only_sms(self):
        for change, channels in (({'sms': None}, ['whatsapp']), ({'whatsapp': None}, ['sms'])):
            with self.subTest(channels=channels):
                shown = self.reply({msg91.VALUE_NAME: msg91_value(**change)}).json()['messages']['msg91']
                self.assertEqual(shown, {'parsed': True, 'declared': True, 'channels': channels})

    def test_the_private_link_s_ring_reaches_the_routes_when_set(self):
        # Chunk 04 B3 (request K-3): `BOOKING_BOOKING_LINK_KEYS` builds the link's ring (optional: absent or broken = None).
        from unittest import mock
        from appointment_system import booking_link as bl
        from .test_booking_link import ring_value
        for extra, built in (({bl.LINK_KEYS: ring_value({'k1': 41}, 'k1')}, True), ({}, False),
                             ({bl.LINK_KEYS: ring_value({'k1': 41}, 'k1', purpose='booking-other')}, False)):
            with self.subTest(built=built, given=bool(extra)):
                calls = []
                with mock.patch('appointment_system.booking_lookup.add_my_booking_routes',
                                lambda *arguments, **options: calls.append(options['link_keys'])):
                    create_hosted_application(self.base.env | extra, release_digest='a' * 64)
                [keys] = calls
                self.assertEqual(isinstance(keys, bl.LinkKeys), built)
                if not built:
                    self.assertIsNone(keys)
                # Chunk 04 (K-3, K-4; request M-3): the evidence says whether the ring is set.
                self.assertIs(self.reply(extra).json()['messages']['phone_code']['link_keys'], built)

    def test_the_plug_wiring_gets_the_copy_s_own_build(self):
        # Chunk 04 C3 (request G-2): the room's channel steps decide the message mode as the hosting does.
        from unittest import mock
        for development in (True, False, None):
            with self.subTest(development=development):
                calls = []
                with mock.patch('appointment_system.plug_routes.wiring_from_environment',
                                lambda *arguments, **options: calls.append(options) or None):
                    create_hosted_application(self.base.env, release_digest='a' * 64, development=development)
                [options] = calls
                self.assertIs(options['development'], development)

    def test_the_answer_is_a_copy_each_time(self):
        client = TestClient(create_hosted_application(self.base.env | self.everything(), release_digest='a' * 64),
                            base_url=installation()['origin'])
        headers = {'Authorization': 'Bearer ' + self.base.keys['RECOVERY']}
        first = client.post(PATH, json={}, headers=headers).json()
        self.assertEqual(client.post(PATH, json={}, headers=headers).json(), deepcopy(first))
