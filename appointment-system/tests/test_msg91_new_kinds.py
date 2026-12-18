"""Chunk 04, lane M (plan section 11 C2; build map 11 section 9): the new message kinds on MSG91's existing WhatsApp path.
An `httpx.MockTransport` stands in for MSG91 and every other network connection is refused. All invented.

The default words (`tools/format3/default-words.json`, W's builder), registered with the ids Meta would give (the
builder's own submissions file), run through the real lane (`message_delivery.run_message_job_once`) and the real
connector (`msg91.Msg91`): the day-before `reminder` (B5), the private link `{link}` in a URL button, its suffix the
booking's `linkKey` (B3, K's link ring), a Hinglish template sent with Meta's Hindi code `hi` (B1), and her message
with the booker, relation, age and guardian lines (B4). Practice mode still sends to the practice number. A report for
each new kind's request is recorded as today, and a wrong `X-Booking-Webhook-Key` is refused (401).
"""
import json
from pathlib import Path
import socket
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from appointment_system import message_delivery as md, message_pack as mp, msg91 as m
from appointment_system.application import create_application
from appointment_system.booking_link import LINK_KEYS, LinkKeys
from appointment_system.configuration import installation
from appointment_system.keys import encode
from appointment_system.message_registration import with_ids
from appointment_system.msg91 import Msg91Webhook
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import canonical
from tools.format3 import pack_builder
from .owed_facts import MEET, booking, facts
from .test_application import PublicStore, Reader, environment
from .test_owed_p4_message_delivery import KEYS, OWNER, VISITOR, Store, live, practice, row
from .test_owed_p4_msg91 import AUTHKEY, NUMBER, SENDER

ROOT = Path(__file__).resolve().parents[1]
SITE = 'https://practice.example.test'
BOOKING = '3b7e1c54-9a2d-4f61-8c0e-5d4a7b2e9f13'


def link_keys(byte=9):
    facts_ = installation()
    return LinkKeys.from_environment({LINK_KEYS: canonical({
        'version': 1, 'installation_id': facts_['installation_id'], 'environment': facts_['environment'],
        'purpose': 'booking-link', 'active': 'k1', 'keys': {'k1': encode(bytes([byte]) * 32)}})})


def registered_pack():
    """The default words' pack with every WhatsApp template registered as the builder submitted it (name, Meta language)."""
    built = pack_builder.build(pack_builder.read_words((ROOT / 'tools/format3/default-words.json').read_bytes()), SITE)
    submissions = json.loads(built.files['whatsapp-templates.json'])
    rows = [{'pack_template_key': s['pack_template_key'], 'submit_digest': s['submit_digest'], 'name': s['name'],
             'language': s['language']} for s in submissions]
    return with_ids(built.pack, rows), {s['pack_template_key']: s for s in submissions}


class Recorder:
    """MSG91 as a transport: every request kept, each answered with a request id."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(200, content=json.dumps({'status': 'success', 'hasError': False,
                                                       'request_id': 'req-%d' % len(self.requests)}).encode())

    def connector(self):
        return m.Msg91(authkey=AUTHKEY, integrated_number=NUMBER, sender=SENDER, transport=httpx.MockTransport(self))


class NewKinds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack, cls.submitted = registered_pack()
        cls.keys = link_keys()

    def setUp(self):
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)
        refused = mock.patch.object(socket.socket, 'connect', side_effect=OSError('network refused in tests'))
        refused.start()
        self.addCleanup(refused.stop)
        self.recorder = Recorder()

    def send(self, job, *, mode=None, keys='ring'):
        store = Store(job, pack=self.pack)
        lanes = md.MessageLanes(mode or live(), self.recorder.connector(), None, None,
                                link_keys=self.keys if keys == 'ring' else keys)
        result = md.run_message_job_once(store, 'messages', lanes)
        return result, store

    def payload(self):
        request, = self.recorder.requests
        self.assertEqual(str(request.url), 'https://control.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/')
        template = json.loads(request.content)['payload']['template']
        (entry,) = template['to_and_components']
        return template, entry['to'], entry['components']

    def job(self, kind, state, language, **booking_changes):
        snapshot = facts(booking=booking(meet_url=MEET, link_epoch=3, **booking_changes))
        return row(kind, 'whatsapp', state, language=language, snapshot=snapshot, booking_id=BOOKING)

    def submission(self, kind, language, state):
        body = next(k for k in self.pack['index'][kind + '|whatsapp|' + language + '|' + state]
                    if self.pack['templates'][k]['part'] == 'body')
        return self.submitted[body]

    def test_the_reminder_in_hinglish_carries_meta_s_hindi_code_and_the_private_link(self):
        result, store = self.send(self.job('reminder', 'meet+self', 'hi-Latn'))
        self.assertEqual(result, {'processed': 1, 'retry': False, 'attention': False})
        self.assertEqual(store.finished, [('sent', 'req-1', None, False)])
        template, to, components = self.payload()
        submitted = self.submission('reminder', 'hi-Latn', 'meet+self')
        self.assertEqual(template['name'], submitted['name'])
        self.assertTrue(template['name'].startswith('reminder_hilatn_'))
        self.assertEqual(template['language'], {'code': 'hi', 'policy': 'deterministic'})
        self.assertEqual(to, [VISITOR.lstrip('+')])
        token = self.keys.token(BOOKING, 3)
        self.assertEqual(components['button_1'], {'subtype': 'url', 'type': 'text', 'value': 'abc-defg-hij'})
        self.assertEqual(components['button_2'], {'subtype': 'url', 'type': 'text', 'value': token})
        self.assertTrue(submitted['buttons'][1]['url'].endswith('#k={{1}}'))
        self.assertEqual(components['body_1'], {'type': 'text', 'value': 'Synthetic'})
        # The token is the one the "My booking" page accepts for this booking at this epoch.
        self.assertTrue(self.keys.matches('k1', BOOKING, 3, token.rsplit('.', 1)[1]))

    def test_the_reminder_and_the_confirmation_in_english_and_hindi(self):
        for kind, language, code in (('reminder', 'en', 'en'), ('reminder', 'hi', 'hi'), ('booking', 'en', 'en'),
                                     ('moved', 'hi-Latn', 'hi')):
            with self.subTest(kind=kind, language=language):
                self.recorder.requests.clear()
                state = 'meet+self'
                job = self.job(kind, state, language)
                if kind == 'moved':
                    job['snapshot']['previous'] = {'starts_at': '2026-12-16T08:30:00+00:00',
                                                   'ends_at': '2026-12-16T09:15:00+00:00'}
                result, store = self.send(job)
                self.assertEqual(store.finished[0][:2], ('sent', 'req-1'), store.finished)
                template, _, components = self.payload()
                self.assertEqual((template['name'], template['language']['code']),
                                 (self.submission(kind, language, state)['name'], code))
                self.assertEqual(components['button_2']['value'], self.keys.token(BOOKING, 3))

    def test_her_message_carries_the_booker_the_relation_the_age_and_the_guardian(self):
        job = self.job('bookingTeacher', 'birth+booker+minor', 'en', booker_name='Ravi Verma', relation='parent',
                       age_years=12, guardian_at='2026-12-15T05:00:00+00:00', full_name='Asha Verma')
        job['recipient'] = 'her'
        job['destination'] = OWNER
        result, store = self.send(job)
        self.assertEqual(store.finished[0][:2], ('sent', 'req-1'), store.finished)
        template, to, components = self.payload()
        self.assertEqual((template['name'], to), (self.submission('bookingTeacher', 'en', 'birth+booker+minor')['name'],
                                                   [OWNER.lstrip('+')]))
        words = ' '.join(value['value'] for name, value in sorted(components.items()) if name.startswith('body_'))
        for expected in ('Ravi Verma', 'Asha Verma', '12'):
            self.assertIn(expected, words)
        # Her message carries no private link: it is the visitor's.
        self.assertNotIn(self.keys.token(BOOKING, 3), json.dumps(components))

    def test_without_the_link_ring_a_message_with_the_link_button_is_not_sent(self):
        result, store = self.send(self.job('reminder', 'meet+self', 'en'), keys=None)
        self.assertEqual(store.finished, [('not_sent', None, 'message_pack_missing', False)])
        self.assertEqual(self.recorder.requests, [])
        # Nor without the epoch the snapshot froze.
        job = self.job('reminder', 'meet+self', 'en')
        del job['snapshot']['booking']['link_epoch']
        self.assertEqual(self.send(job)[1].finished, [('not_sent', None, 'message_pack_missing', False)])
        self.assertEqual(self.recorder.requests, [])

    def test_practice_mode_still_sends_to_the_practice_number(self):
        result, store = self.send(self.job('reminder', 'meet+self', 'hi-Latn'), mode=practice())
        self.assertEqual(store.finished, [('sent', 'req-1', None, True)])
        _, to, components = self.payload()
        self.assertEqual(to, [OWNER.lstrip('+')])
        self.assertEqual(components['button_2']['value'], self.keys.token(BOOKING, 3))


class Reports(unittest.TestCase):
    """The report route is MSG91's existing one: a report names only MSG91's request id, so each new kind's report is
    recorded exactly as every other kind's (`note_message_delivery`, 053)."""

    def client(self, store):
        app = create_application(store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                 projection_reader=Reader(True), message_webhook=Msg91Webhook(KEYS))
        return TestClient(app, base_url=installation()['origin'])

    def test_a_report_for_each_new_kind_and_a_wrong_key(self):
        noted = []
        store = PublicStore()
        store.note_message_delivery = lambda *values: noted.append(values) or True
        reports = [{'requestId': 'req-reminder-1', 'eventName': 'delivered'},
                   {'requestId': 'req-link-1', 'eventName': 'read'},
                   {'requestId': 'req-hinglish-1', 'eventName': 'failed', 'failureReason': 131026},
                   {'requestId': 'req-booker-1', 'status': 1}]
        body = json.dumps(reports).encode()
        with self.client(store) as client:
            for headers in ({'x-booking-webhook-key': KEYS[0][:-1] + 'x'}, {'x-booking-webhook-key': KEYS[1] + 'x'}, {}):
                response = client.post('/api/webhooks/msg91', content=body, headers=headers)
                self.assertEqual((response.status_code, response.json()), (401, {'code': 'unauthorized'}))
            self.assertEqual(noted, [])
            response = client.post('/api/webhooks/msg91', content=body, headers={'x-booking-webhook-key': KEYS[0]})
            self.assertEqual((response.status_code, response.json()), (200, {'code': 'received'}))
        self.assertEqual([(n[0], n[1], n[2]) for n in noted],
                         [('req-reminder-1', 'delivered', None), ('req-link-1', 'read', None),
                          ('req-hinglish-1', 'failed', '131026'), ('req-booker-1', 'delivered', None)])
