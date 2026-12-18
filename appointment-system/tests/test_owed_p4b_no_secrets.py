"""Owed by P4 N2's Python half (register `2026-11-24-v2-p4-end/tests-owed.md` §N2; chunk 03, lane T2): no secret, code,
grant, authkey or report key in any log, answer, `repr` or saved value. No database, no provider.

One sweep over every holder of the message and phone-code secrets, built from known values, and over everything those
values can reach a person or a log through:
- `repr`/`str`/`format` of `PhoneCodeSecrets`, `MessageValues`, their `KeyRing`s and `ProtectedRecords`, `Msg91Value`,
  `Msg91`, `Msg91Webhook`, `Turnstile`, `MessageMode`, `PracticeRecipients`, a practice `Route`, `MessageLanes`;
- the text and full traceback of every refusal those values raise (what a log line would print);
- every log record (all loggers, captured with `assertLogs`), stdout and stderr, the answers and their headers, and
  the arguments the database receives, across a whole phone code (start, resend, check), the code SMS sent by the
  `verification_sms` lane through the real MSG91 client (an `httpx.MockTransport` for MSG91) and MSG91's report route.
The code may leave only in the SMS request to MSG91, the authkey only in its header, and the grant only in the check's
own answer to its own visitor; the database receives digests and sealed values, never these in clear.
Each class's own `repr` test (test_owed_p4_msg91, _turnstile, _message_mode, _phone_code, _message_delivery) stays as
it is; this module is the cross-cutting search.
"""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
import logging
import traceback
import unittest
from unittest import mock
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from appointment_system import message_delivery as md, message_mode as mm, message_pack as mp, msg91 as m
from appointment_system import phone_code as pc, turnstile as ts
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.keys import encode
from appointment_system.message_connections import MessageConnections
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import canonical
from . import test_owed_p4_message_delivery as delivery_tests
from . import test_owed_p4_phone_code as phone_tests
from .test_application import Reader, environment

AUTHKEY = 'Synthetic_authkey-5544332211'
REPORT_KEYS = ['q' * 32 + '-first-report-key', 'Q' * 40 + '-second-report-key']
NUMBER, SENDER = '919800000077', 'EXMPLA'
TURNSTILE_SECRET = '0x4AAAAAAA.synthetic-turnstile'
TURNSTILE_TOKEN = 'synthetic.turnstile-token-0001'
VISITOR = '+919876543212'
PRACTICE = ('+919876543210', '+919876543211', 'owner@example.test')
DIGEST_BYTE, VALUES_BYTE = 41, 42
CODE = '730514'


def ring(purpose, byte):
    facts = installation()
    return canonical({'version': 1, 'installation_id': facts['installation_id'], 'environment': facts['environment'],
                      'purpose': purpose, 'active': 'current', 'keys': {'current': encode(bytes([byte]) * 32)}})


def code_secrets():
    return pc.PhoneCodeSecrets.from_environment({pc.DIGEST_KEYS: ring('phone-code-digest', DIGEST_BYTE),
                                                 pc.VALUES_KEYS: ring('message-values-encryption', VALUES_BYTE)})


def msg91_value(transport=None, **changes):
    facts = installation()
    value = {'version': 1, 'installation_id': facts['installation_id'], 'environment': facts['environment'],
             'authkey': AUTHKEY, 'whatsapp': {'integrated_number': NUMBER}, 'sms': {'sender': SENDER},
             'webhook_keys': list(REPORT_KEYS)}
    value.update(changes)
    return json.dumps(value)


def practice_mode():
    return mm.MessageMode('test', False, 'practice', mm.PracticeRecipients(list(PRACTICE[:2]), [PRACTICE[2]]), True)


SECRETS = [AUTHKEY, *REPORT_KEYS, TURNSTILE_SECRET, encode(bytes([DIGEST_BYTE]) * 32), encode(bytes([VALUES_BYTE]) * 32),
           repr(bytes([DIGEST_BYTE]) * 32)[2:40], repr(bytes([VALUES_BYTE]) * 32)[2:40], 'KSkpKSkpKSkpKSkp', 'KioqKioqKioq']


class Search(unittest.TestCase):
    def assertHidden(self, text, hidden, where):
        for value in hidden:
            self.assertNotIn(value, text, '%s carries a private value' % where)


class Holders(Search):
    def test_no_holder_shows_a_secret(self):
        keys = code_secrets()
        parsed = m.msg91_value(msg91_value())
        turnstile = ts.Turnstile(TURNSTILE_SECRET, 'practice.example.test', 'test')
        mode = practice_mode()
        holders = [keys, keys.values, keys.digest_key, keys.values.cipher, keys.values.cipher.ring, parsed, parsed.connector,
                   parsed.webhook, turnstile, mode, mode.recipients, mode.phone('+919812345678'), mode.email('visitor@example.test'),
                   md.MessageLanes(mode, parsed.connector, None, keys), MessageConnections(None, parsed.connector, mode)]
        for holder in holders:
            with self.subTest(holder=type(holder).__name__):
                shown = repr(holder) + str(holder) + format(holder) + '%r %s' % (holder, holder)
                self.assertHidden(shown, SECRETS + [NUMBER, SENDER, *PRACTICE, '+919812345678', 'visitor@example.test'], type(holder).__name__)
        # What each one does show is fixed words and counts.
        self.assertEqual(repr(parsed), "Msg91Value(channels=('whatsapp', 'sms'))")
        self.assertEqual(repr(mode.recipients), 'PracticeRecipients(phones=2, emails=1)')
        self.assertEqual(repr(md.MessageLanes(mode, parsed.connector, None, keys)), "MessageLanes(channels=('whatsapp', 'sms'), email=False)")

    def test_evidence_shows_no_value(self):
        parsed = m.msg91_value(msg91_value())
        turnstile = ts.Turnstile(TURNSTILE_SECRET, 'practice.example.test', 'test')
        shown = json.dumps([turnstile.evidence(), practice_mode().evidence(), m.host_msg91({m.VALUE_NAME: msg91_value()})[2]])
        self.assertHidden(shown, SECRETS + [NUMBER, SENDER, *PRACTICE], 'evidence')
        self.assertIsNotNone(parsed)


class Refusals(Search):
    """The words and the whole traceback of each refusal: what a host log would print."""

    def printed(self, call):
        try:
            call()
        except Exception as error:  # noqa: BLE001 - every refusal kind is searched
            return str(error) + ''.join(traceback.format_exception(error))
        self.fail('no refusal')

    def test_values_refused_while_parsing(self):
        facts = installation()
        cases = {
            'another installation': lambda: m.msg91_value(msg91_value(installation_id=str(uuid4()))),
            'authkey among report keys': lambda: m.msg91_value(msg91_value(webhook_keys=[AUTHKEY, REPORT_KEYS[0]])),
            'bad number': lambda: m.msg91_value(msg91_value(whatsapp={'integrated_number': NUMBER + 'x'})),
            'bad sender': lambda: m.msg91_value(msg91_value(sms={'sender': SENDER.lower()})),
            'authkey with a space': lambda: m.Msg91(AUTHKEY + ' x', NUMBER, None),
            'odd json': lambda: m.msg91_value(msg91_value()[:-1] + ', "authkey": "' + AUTHKEY + '"}'),
            'practice address': lambda: mm.practice_recipients(json.dumps({'phones': [PRACTICE[0]], 'emails': ['not an address ' + AUTHKEY]}),
                                                               production=False),
            'turnstile secret': lambda: ts.Turnstile(TURNSTILE_SECRET + ' ' + AUTHKEY, 'practice.example.test', 'test'),
            'same key twice': lambda: pc.PhoneCodeSecrets.from_environment({pc.DIGEST_KEYS: ring('phone-code-digest', DIGEST_BYTE),
                                                                            pc.VALUES_KEYS: ring('message-values-encryption', DIGEST_BYTE)}),
            'wrong purpose': lambda: pc.PhoneCodeSecrets.from_environment({pc.DIGEST_KEYS: ring('message-values-encryption', DIGEST_BYTE),
                                                                           pc.VALUES_KEYS: ring('message-values-encryption', VALUES_BYTE)}),
            'ring of another installation': lambda: pc.MessageValues.from_environment({pc.VALUES_KEYS: ring('message-values-encryption', VALUES_BYTE)
                                                                                       .replace(facts['installation_id'].encode(), str(uuid4()).encode())}),
        }
        for name, call in cases.items():
            with self.subTest(name=name):
                self.assertHidden(self.printed(call), SECRETS, name)

    def test_codes_and_grants_refused_while_opening(self):
        keys = code_secrets()
        challenge, other = str(uuid4()), str(uuid4())
        sealed = keys.values.seal(challenge, CODE)
        grant, _, sealed_grant = keys.new_grant(challenge, str(uuid4()))
        cases = {
            'code under another challenge': lambda: keys.values.open(other, sealed),
            'broken seal': lambda: keys.values.open(challenge, sealed[:-4] + 'AAAA'),
            'seven digits': lambda: keys.values.seal(challenge, CODE + '1'),
            'grant under another operation': lambda: keys.open_grant(other, sealed_grant),
            'a code job without its challenge': lambda: pc.open_values(keys, {'subject': 'code', 'snapshot': {'challenge_id': other},
                                                                              'event_key': 'challenge:' + challenge + ':1',
                                                                              'values_ciphertext': sealed}),
            'grant upper case': lambda: keys.grant_digest(str(uuid4()), grant.upper()),
        }
        for name, call in cases.items():
            with self.subTest(name=name):
                self.assertHidden(self.printed(call), SECRETS + [CODE, grant, grant.upper()], name)

    def test_msg91_answers_that_echo_the_authkey(self):
        echoed = {'type': 'error', 'message': 'authentication failed for ' + AUTHKEY, 'hasError': True}
        for status, body in ((401, echoed), (200, echoed), (500, echoed), (422, {'message': CODE + ' ' + AUTHKEY})):
            with self.subTest(status=status):
                connector = m.Msg91(AUTHKEY, NUMBER, SENDER, transport=httpx.MockTransport(
                    lambda request, status=status, body=body: httpx.Response(status, json=body)))
                self.assertHidden(self.printed(lambda: connector.send_sms('flowA1', VISITOR, [CODE, CODE])), SECRETS + [CODE, VISITOR],
                                  'an MSG91 failure')
                self.assertHidden(self.printed(lambda: connector.check('sms')), SECRETS, 'a failed check')


class Captured(Search):
    """Everything a run leaves where a person or a log could read it."""

    def run_capturing(self, work):
        with ExitStack() as stack:
            logs = stack.enter_context(self.assertLogs(level='DEBUG'))
            stdout = stack.enter_context(redirect_stdout(io.StringIO()))
            stderr = stack.enter_context(redirect_stderr(io.StringIO()))
            logging.getLogger('booking.operations').debug('capture-start')
            result = work()
        text = '\n'.join(logs.output) + '\n'.join(str(record.__dict__) for record in logs.records)
        return result, text + stdout.getvalue() + stderr.getvalue(), logs

    def test_a_whole_phone_code(self):
        keys = code_secrets()
        checker = mock.Mock()
        checker.verify.return_value = ts.VERIFIED
        sealed = {}

        def started(operation, context, phone, language, verdict, digest, key_id, value):
            sealed['code'] = keys.values.open(operation, value)
            return dict(phone_tests.SENT, challenge=str(operation), phone=phone)

        def verified(operation, context, challenge, digest, grant_digest, value):
            sealed['grant'] = value
            return {'code': 'verified', 'grant_sealed': value, 'expires_at': '2026-12-08T12:30:00Z'}
        store = phone_tests.CodeStore({'start': started, 'resend': phone_tests.SENT, 'key': 'current', 'check': verified})
        application = create_application(store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                          projection_reader=Reader(True), phone_code_keys=keys, turnstile=checker,
                                          message_mode=practice_mode(), wake_publisher=mock.Mock())
        headers = {'Origin': installation()['origin']}

        def work():
            answers = []
            with TestClient(application, base_url=installation()['origin']) as client:
                client.post('/api/checkout-context', json={}, headers=headers)
                start = client.post('/api/phone-code/start', json={'operation_id': str(uuid4()), 'phone': '+91 98765 43212',
                                                                   'language': 'en', 'turnstile_token': TURNSTILE_TOKEN},
                                    headers=headers)
                challenge = start.json()['challenge']
                answers += [start, client.post('/api/phone-code/resend', json={'operation_id': str(uuid4()), 'challenge': challenge},
                                               headers=headers)]
                answers.append(client.post('/api/phone-code/check', json={'operation_id': str(uuid4()), 'challenge': challenge,
                                                                          'code': sealed['code']}, headers=headers))
            return answers
        answers, captured, logs = self.run_capturing(work)
        self.assertEqual([answer.status_code for answer in answers], [200, 200, 200])
        code = sealed['code']
        grant = answers[-1].json()['grant']
        self.assertRegex(code, r'^[0-9]{6}$')
        self.assertTrue(any('"stage":"request"' in line for line in logs.output))  # the request lines were captured
        private = SECRETS + [code, grant, VISITOR, '98765 43212', TURNSTILE_TOKEN]
        self.assertHidden(captured, private, 'a log, stdout or stderr')
        for index, answer in enumerate(answers):
            allowed = [grant] if index == len(answers) - 1 else []
            self.assertHidden(answer.text, [p for p in private if p not in allowed], 'answer %d' % index)
            self.assertHidden(json.dumps(answer.headers.multi_items()), private, 'headers %d' % index)
        self.assertEqual(answers[-1].text.count(grant), 1)
        # The database is handed digests and sealed values, never the code or the grant.
        self.assertHidden(json.dumps(store.code_calls, default=str), [code, grant], 'the database calls')
        self.assertEqual(keys.open_grant(store.code_calls[-1][1], sealed['grant']), grant)

    def test_the_code_sms_through_the_real_msg91_client(self):
        keys = code_secrets()
        sent = []

        def msg91(request):
            sent.append(request)
            return httpx.Response(200, json={'type': 'success', 'message': 'sms-request-77'})
        parsed = m.msg91_value(msg91_value(), transport=httpx.MockTransport(msg91))
        job = delivery_tests.code_row(keys, code=CODE)
        store = delivery_tests.Store(job)
        lanes = md.MessageLanes(delivery_tests.live(), parsed.connector, None, keys)
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)
        result, captured, _ = self.run_capturing(lambda: md.run_message_job_once(store, 'verification_sms', lanes))
        self.assertEqual(result, {'processed': 1, 'retry': False, 'attention': False})
        self.assertEqual(store.finished, [('sent', 'sms-request-77', None, False)])
        self.assertHidden(captured, SECRETS + [CODE, VISITOR[1:]], 'a log, stdout or stderr')
        self.assertHidden(json.dumps([result, store.finished]), SECRETS + [CODE], 'the outcome saved')
        # Where they must go: the code in MSG91's request body, the authkey in its header, nowhere else.
        request, = sent
        self.assertIn(CODE, request.content.decode())
        self.assertNotIn(AUTHKEY, request.content.decode() + str(request.url))
        self.assertEqual(request.headers['authkey'], AUTHKEY)
        self.assertNotIn(CODE, str(request.url) + json.dumps(dict(request.headers)))

    def test_the_report_route(self):
        noted = []
        store = phone_tests.CodeStore()
        store.note_message_delivery = lambda *values: noted.append(values) or True
        application = create_application(store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                          projection_reader=Reader(True), message_webhook=m.Msg91Webhook(REPORT_KEYS))

        def work():
            with TestClient(application, base_url=installation()['origin']) as client:
                body = json.dumps({'requestId': 'sms-request-77', 'eventName': 'delivered'}).encode()
                return [client.post('/api/webhooks/msg91', content=body, headers={'x-booking-webhook-key': key})
                        for key in REPORT_KEYS + [REPORT_KEYS[0][:-1] + 'x', AUTHKEY]]
        answers, captured, _ = self.run_capturing(work)
        self.assertEqual([answer.status_code for answer in answers], [200, 200, 401, 401])
        for answer in answers:
            self.assertHidden(answer.text + json.dumps(answer.headers.multi_items()), SECRETS, 'a report answer')
        self.assertHidden(captured + json.dumps(noted, default=str), SECRETS, 'a log or the saved report')
        self.assertEqual(len(noted), 2)
