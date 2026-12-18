"""Tests owed by P4 G2 for MSG91 (`msg91.py`; chunk 03, lane T2). An `httpx.MockTransport` stands in for MSG91.

The host value (every refusal; `repr` and evidence hide the authkey, the keys and the numbers); the exact WhatsApp and
SMS request bodies, headers and URLs; every answer mapping (401/403, 4xx, 200 with an error, 429/503 and connection
errors, 5xx and lost or garbled answers, read timeouts); values refused before any request; the reads for `check`;
the 64 KiB cap; the report key (both keys, wrong, missing, duplicated header, constant time).
"""
import json
import unittest
from unittest import mock

import httpx

from appointment_system import msg91 as m
from appointment_system.request_budget import BudgetExpired
from . import fixtures

AUTHKEY = 'Synthetic_authkey-0123456789'
KEYS = ['k' * 32 + '-first-report-key', 'K' * 40 + '-second-report-key']
NUMBER, SENDER = '919800000099', 'EXMPLE'


def host_value(**changes):
    facts = fixtures.installation()
    value = {'version': 1, 'installation_id': facts['installation_id'], 'environment': facts['environment'],
             'authkey': AUTHKEY, 'whatsapp': {'integrated_number': NUMBER}, 'sms': {'sender': SENDER},
             'webhook_keys': list(KEYS)}
    value.update(changes)
    return json.dumps(value)


class Recorder:
    """A transport that answers each request in turn and keeps what it was sent."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        status, body = answer
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(status, content=content)

    def connector(self, **changes):
        values = dict(authkey=AUTHKEY, integrated_number=NUMBER, sender=SENDER, transport=httpx.MockTransport(self))
        values.update(changes)
        return m.Msg91(**values)


class HostValue(unittest.TestCase):
    def parse(self, raw):
        with mock.patch('appointment_system.configuration.installation', return_value=fixtures.installation()):
            return m.msg91_value(raw)

    def evidence(self, environment):
        with mock.patch('appointment_system.configuration.installation', return_value=fixtures.installation()):
            return m.host_msg91(environment)

    def test_a_good_value_and_what_it_shows(self):
        parsed = self.parse(host_value())
        self.assertEqual(parsed.connector.channels, ('whatsapp', 'sms'))
        self.assertEqual((parsed.connector.address('whatsapp'), parsed.connector.address('sms')), (NUMBER, SENDER))
        with self.assertRaises(ValueError):
            parsed.connector.address('email')
        shown = repr(parsed) + repr(parsed.connector) + repr(parsed.webhook)
        self.assertEqual(shown, "Msg91Value(channels=('whatsapp', 'sms'))Msg91(channels=('whatsapp', 'sms'))"
                                'Msg91Webhook(keys=2)')
        connector, webhook, evidence = self.evidence({m.VALUE_NAME: host_value(whatsapp=None)})
        self.assertEqual(evidence, {'parsed': True, 'declared': True, 'channels': ['sms']})
        self.assertFalse(connector.declares('whatsapp'))
        for secret in (AUTHKEY, KEYS[0], KEYS[1], NUMBER, SENDER):
            self.assertNotIn(secret, shown + json.dumps(evidence) + repr(webhook))

    def test_no_value_and_a_broken_value_give_fixed_evidence(self):
        self.assertEqual(self.evidence({}), (None, None, {'parsed': False, 'declared': False, 'channels': []}))
        self.assertEqual(self.evidence({m.VALUE_NAME: '{'}), (None, None, {'parsed': False, 'declared': True, 'channels': []}))

    def test_every_refusal(self):
        facts = fixtures.installation()
        refused = ['', 'x' * 16385, '{', '[]', '{"version": 1, "version": 1}',
                   host_value(version=2), host_value(version=True), host_value(version='1'),
                   host_value(installation_id='0e4c2b3a-1111-4222-8333-944455556666'),
                   host_value(environment='production'),
                   host_value(whatsapp={'integrated_number': NUMBER, 'extra': 1}), host_value(whatsapp=[NUMBER]),
                   host_value(sms={'sender': SENDER, 'route': 4}), host_value(sms='EXMPLE'),
                   host_value(webhook_keys=KEYS[0]), host_value(webhook_keys=[AUTHKEY + 'x' * 10, AUTHKEY]),
                   host_value(webhook_keys=[]), host_value(webhook_keys=KEYS + ['z' * 40]),
                   host_value(webhook_keys=[KEYS[0], KEYS[0]]), host_value(webhook_keys=['short']),
                   host_value(webhook_keys=['x' * 31 + ' ']), host_value(webhook_keys=['é' * 40]),
                   host_value(authkey='short'), host_value(authkey='has space in it 0123'), host_value(authkey=None),
                   host_value(whatsapp={'integrated_number': '+919800000099'}),
                   host_value(whatsapp={'integrated_number': '0123456789'}),
                   host_value(sms={'sender': 'Exmple'}), host_value(sms={'sender': 'EXMPL'}),
                   host_value(whatsapp=None, sms=None)]
        extra = json.loads(host_value())
        extra['more'] = 1
        refused.append(json.dumps(extra))
        missing = json.loads(host_value())
        del missing['sms']
        refused.append(json.dumps(missing))
        self.assertEqual(facts['environment'], 'test')
        for raw in refused:
            with self.subTest(raw=raw[:70]):
                with self.assertRaises(ValueError):
                    self.parse(raw)
                self.assertEqual(self.evidence({m.VALUE_NAME: raw})[2]['parsed'], False)
        for raw in (None, 5):
            with self.assertRaises(ValueError):
                self.parse(raw)


class Sending(unittest.TestCase):
    def test_the_exact_whatsapp_request(self):
        recorder = Recorder((200, {'status': 'success', 'hasError': False, 'request_id': 'req-01:abc'}))
        identifier = recorder.connector().send_whatsapp('booking_en_1a2b3c', 'en', '+919876543212', ['4827 1953'],
                                                         ['Synthetic', 'आशा जी'], [None, 'abc-defg-hij'])
        self.assertEqual(identifier, 'req-01:abc')
        request, = recorder.requests
        self.assertEqual((request.method, str(request.url)),
                         ('POST', 'https://control.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/'))
        self.assertEqual((request.headers['authkey'], request.headers['accept'], request.headers['content-type']),
                         (AUTHKEY, 'application/json', 'application/json'))
        self.assertIn('आशा'.encode(), request.content)  # UTF-8, not escaped
        self.assertEqual(json.loads(request.content), {
            'integrated_number': NUMBER, 'content_type': 'template',
            'payload': {'messaging_product': 'whatsapp', 'type': 'template', 'template': {
                'name': 'booking_en_1a2b3c', 'language': {'code': 'en', 'policy': 'deterministic'},
                'to_and_components': [{'to': ['919876543212'], 'components': {
                    'header_1': {'type': 'text', 'value': '4827 1953'},
                    'body_1': {'type': 'text', 'value': 'Synthetic'}, 'body_2': {'type': 'text', 'value': 'आशा जी'},
                    'button_2': {'subtype': 'url', 'type': 'text', 'value': 'abc-defg-hij'}}}]}}})

    def test_the_exact_sms_request(self):
        recorder = Recorder((200, {'type': 'success', 'message': '3463686b5a51313236353930'}))
        self.assertEqual(recorder.connector().send_sms('flow01AbC', '+919876543212', ['482193', '482193']),
                         '3463686b5a51313236353930')
        request, = recorder.requests
        self.assertEqual((request.method, str(request.url)), ('POST', 'https://control.msg91.com/api/v5/flow'))
        self.assertEqual(request.headers['authkey'], AUTHKEY)
        self.assertEqual(json.loads(request.content), {'template_id': 'flow01AbC', 'short_url': '0', 'recipients': [
            {'mobiles': '919876543212', 'VAR1': '482193', 'VAR2': '482193'}]})

    def test_values_are_refused_before_any_request(self):
        recorder = Recorder()
        connector = recorder.connector()
        bad_whatsapp = [
            ('Has Capitals', 'en', '+919876543212', (), ['a'], ()), ('', 'en', '+919876543212', (), ['a'], ()),
            ('booking', 'english', '+919876543212', (), ['a'], ()), ('booking', 'en_in', '+919876543212', (), ['a'], ()),
            ('booking', 'en', '919876543212', (), ['a'], ()), ('booking', 'en', '+91 98765 43212', (), ['a'], ()),
            ('booking', 'en', '+919876543212', ['a', 'b'], ['a'], ()), ('booking', 'en', '+919876543212', (), [''], ()),
            ('booking', 'en', '+919876543212', (), ['x' * 1025], ()), ('booking', 'en', '+919876543212', (), ['a\x00'], ()),
            ('booking', 'en', '+919876543212', (), ['a'] * 21, ()), ('booking', 'en', '+919876543212', (), 'abc', ()),
            ('booking', 'en', '+919876543212', (), [5], ()), ('booking', 'en', '+919876543212', (), ['a'], ['x', 'y', 'z']),
            ('booking', 'en', '+919876543212', (), ['a'], [None] * 11), ('booking', 'en', '+919876543212', (), ['a'], 'xy'),
            ('booking', 'en', '+919876543212', (), ['a'], [''])]
        for arguments in bad_whatsapp:
            with self.assertRaises(ValueError, msg=str(arguments)[:60]):
                connector.send_whatsapp(*arguments)
        for arguments in (('flow 1', '+919876543212', ['a']), ('', '+919876543212', ['a']), ('x' * 65, '+919876543212', []),
                          ('flow1', '+0919876543212', ['a']), ('flow1', '+919876543212', ['a'] * 21), ('flow1', None, [])):
            with self.assertRaises(ValueError, msg=str(arguments)[:60]):
                connector.send_sms(*arguments)
        with self.assertRaises(ValueError):
            recorder.connector(sender=None).send_sms('flow1', '+919876543212', ['a'])
        with self.assertRaises(ValueError):
            recorder.connector(integrated_number=None).send_whatsapp('booking', 'en', '+919876543212', (), ['a'])
        big = ['परामर्श' * 146] * 20  # under 1024 characters each, over 64 KiB once encoded
        with self.assertRaises(ValueError):
            connector.send_whatsapp('booking', 'en', '+919876543212', ['ह' * 1000], big, ['ह' * 1000, 'ह' * 1000])
        self.assertEqual(recorder.requests, [])

    def test_the_connector_itself_refuses_an_incomplete_configuration(self):
        for changes in ({'authkey': 'short'}, {'integrated_number': 919800000099}, {'integrated_number': '019800000099'},
                        {'sender': 'ABCDEFG'}, {'sender': 6}, {'integrated_number': None, 'sender': None}):
            with self.assertRaises(ValueError, msg=str(changes)):
                Recorder().connector(**changes)


class Answers(unittest.TestCase):
    def failure(self, answer, channel='whatsapp'):
        recorder = Recorder(answer)
        connector = recorder.connector()
        with self.assertRaises(m.Msg91Failure) as caught:
            if channel == 'whatsapp':
                connector.send_whatsapp('booking', 'en', '+919876543212', (), ['a'])
            else:
                connector.send_sms('flow1', '+919876543212', ['a'])
        self.assertEqual(len(recorder.requests), 1)  # never retried
        return caught.exception.code

    def test_every_status(self):
        table = {401: 'message_credentials_rejected', 403: 'message_credentials_rejected',
                 429: 'message_provider_unavailable', 503: 'message_provider_unavailable',
                 400: 'message_rejected', 404: 'message_rejected', 405: 'message_rejected', 409: 'message_rejected',
                 413: 'message_rejected', 415: 'message_rejected', 422: 'message_rejected',
                 500: 'delivery_unknown', 502: 'delivery_unknown', 504: 'delivery_unknown', 201: 'delivery_unknown',
                 302: 'delivery_unknown', 418: 'delivery_unknown'}
        for status, code in table.items():
            for channel in ('whatsapp', 'sms'):
                self.assertEqual(self.failure((status, {'type': 'success'}), channel), code, (status, channel))

    def test_a_200_carrying_an_error_is_rejected(self):
        for body in ({'hasError': True, 'request_id': 'r1'}, {'type': 'error', 'message': 'x'}, {'status': 'FAILED'},
                     {'status': 'fail'}, {'status': 'Error'}):
            self.assertEqual(self.failure((200, body)), 'message_rejected', body)
            self.assertEqual(self.failure((200, body), 'sms'), 'message_rejected', body)

    def test_a_lost_or_garbled_answer_is_unknown(self):
        for body in (b'', b'not json', b'[1, 2]', b'null', b'\xff\xfe', json.dumps({'status': 'success'}).encode(),
                     json.dumps({'request_id': 'has space'}).encode(), json.dumps({'request_id': 5}).encode(),
                     json.dumps({'request_id': 'x' * 101}).encode()):
            self.assertEqual(self.failure((200, body)), 'delivery_unknown', body[:30])
        for body in ({'type': 'success'}, {'type': 'queued', 'message': 'abc'}, {'type': 'success', 'message': 'a b'}):
            self.assertEqual(self.failure((200, body), 'sms'), 'delivery_unknown', body)

    def test_transport_faults(self):
        request = httpx.Request('POST', m.WHATSAPP_SEND)
        for error in (httpx.ConnectError('down', request=request), httpx.ConnectTimeout('slow', request=request),
                      httpx.PoolTimeout('pool', request=request), httpx.UnsupportedProtocol('x', request=request)):
            self.assertEqual(self.failure(error), 'message_provider_unavailable', type(error).__name__)
        for error in (httpx.ReadTimeout('read', request=request), httpx.WriteTimeout('write', request=request),
                      httpx.RemoteProtocolError('cut', request=request), httpx.ReadError('reset', request=request)):
            self.assertEqual(self.failure(error), 'delivery_unknown', type(error).__name__)
            self.assertEqual(self.failure(error, 'sms'), 'delivery_unknown', type(error).__name__)

    def test_an_answer_over_64_kib_is_unknown(self):
        self.assertEqual(self.failure((200, b'{"request_id": "r", "pad": "' + b'x' * 65536 + b'"}')), 'delivery_unknown')
        ok = Recorder((200, b'{"request_id": "r1", "pad": "' + b'x' * 65000 + b'"}'))
        self.assertEqual(ok.connector().send_whatsapp('booking', 'en', '+919876543212', (), ['a']), 'r1')

    def test_the_time_budget(self):
        recorder = Recorder()
        with mock.patch('appointment_system.request_budget.remaining', side_effect=BudgetExpired('x')):
            with self.assertRaises(m.Msg91Failure) as caught:
                recorder.connector().send_sms('flow1', '+919876543212', ['a'])
        self.assertEqual(caught.exception.code, 'message_provider_unavailable')  # nothing left this process
        self.assertEqual(recorder.requests, [])
        recorder = Recorder((200, {'type': 'success', 'message': 'abc'}))
        with mock.patch('appointment_system.request_budget.remaining', side_effect=[10.0, BudgetExpired('x')]):
            with self.assertRaises(m.Msg91Failure) as caught:
                recorder.connector().send_sms('flow1', '+919876543212', ['a'])
        self.assertEqual(caught.exception.code, 'delivery_unknown')  # the request went; its answer did not arrive
        self.assertEqual(len(recorder.requests), 1)

    def test_an_unknown_failure_code_becomes_unknown(self):
        self.assertEqual(m.Msg91Failure('other').code, 'delivery_unknown')


class Check(unittest.TestCase):
    def check(self, channel, *answers, **changes):
        recorder = Recorder(*answers)
        try:
            return recorder.connector(**changes).check(channel), recorder.requests
        except m.Msg91Failure as failure:
            return failure.code, recorder.requests

    def test_the_two_reads(self):
        result, (request,) = self.check('whatsapp', (200, {'data': []}))
        self.assertEqual((result, request.method, str(request.url), request.content),
                         (True, 'GET', 'https://control.msg91.com/api/v5/whatsapp/whatsapp-activation/', b''))
        self.assertEqual(request.headers['authkey'], AUTHKEY)
        result, (request,) = self.check('sms', (200, [{'id': 'flow1'}]))
        self.assertEqual((result, str(request.url)), (True, 'https://control.msg91.com/api/v5/flows'))

    def test_every_answer(self):
        request = httpx.Request('GET', m.SMS_FLOWS)
        cases = [((401, {}), 'message_credentials_rejected'), ((403, {}), 'message_credentials_rejected'),
                 ((200, {'type': 'error', 'message': 'Authentication failure'}), 'message_credentials_rejected'),
                 ((200, {'hasError': True, 'errors': 'invalid AUTHKEY'}), 'message_credentials_rejected'),
                 ((200, {'status': 'fail', 'message': 'quota'}), 'message_provider_unavailable'),
                 ((500, {}), 'message_provider_unavailable'), ((404, {}), 'message_provider_unavailable'),
                 ((200, b'garbled'), 'message_provider_unavailable'), ((200, b'"text"'), 'message_provider_unavailable'),
                 (httpx.ReadTimeout('x', request=request), 'message_provider_unavailable'),
                 (httpx.ConnectError('x', request=request), 'message_provider_unavailable')]
        for answer, code in cases:
            self.assertEqual(self.check('sms', answer)[0], code, answer)

    def test_an_undeclared_channel_is_never_read(self):
        with self.assertRaises(ValueError):
            Recorder().connector(sender=None).check('sms')
        with self.assertRaises(ValueError):
            Recorder().connector().check('email')


class ReportKey(unittest.TestCase):
    def setUp(self):
        self.webhook = m.Msg91Webhook(KEYS)

    def test_either_key_alone_in_one_header(self):
        for key in KEYS:
            self.assertTrue(self.webhook.accepts(httpx.Headers({'X-Booking-Webhook-Key': key})))
            self.assertTrue(self.webhook.accepts({'x-booking-webhook-key': key}))

    def test_wrong_missing_duplicated_or_odd(self):
        for headers in (httpx.Headers({}), httpx.Headers({'x-booking-webhook-key': KEYS[0] + 'x'}),
                        httpx.Headers({'x-booking-webhook-key': KEYS[0][:-1]}),
                        httpx.Headers([('x-booking-webhook-key', KEYS[0]), ('x-booking-webhook-key', KEYS[0])]),
                        httpx.Headers([('x-booking-webhook-key', KEYS[0]), ('X-Booking-Webhook-Key', KEYS[1])]),
                        httpx.Headers({'x-booking-webhook-key': ''}), httpx.Headers({'x-booking-webhook-key': 'x' * 257}),
                        httpx.Headers({'authorization': KEYS[0]}), {'x-booking-webhook-key': None},
                        {'x-booking-webhook-key': KEYS[0], 'X-BOOKING-WEBHOOK-KEY': KEYS[0]}):
            self.assertFalse(self.webhook.accepts(headers), str(headers)[:60])

    def test_every_key_is_compared_in_constant_time(self):
        with mock.patch('appointment_system.msg91.hmac.compare_digest', wraps=__import__('hmac').compare_digest) as compare:
            self.assertTrue(self.webhook.accepts({'x-booking-webhook-key': KEYS[0]}))
        self.assertEqual(compare.call_count, 2)  # the first matched, and the second was still compared
        self.assertEqual(repr(m.Msg91Webhook(KEYS[:1])), 'Msg91Webhook(keys=1)')

    def test_the_destination_form(self):
        self.assertEqual(m.recipient('+919876543212'), '919876543212')
        for number in ('919876543212', '+0919876543212', '+91 9876543212', '+911234', '+9' + '1' * 15, 9876543212):
            with self.assertRaises(ValueError):
                m.recipient(number)


if __name__ == '__main__':
    unittest.main()
