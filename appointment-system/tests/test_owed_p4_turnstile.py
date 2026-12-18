"""Tests owed by P4 I7 for Cloudflare Turnstile's server check (`turnstile.py`; chunk 03, lane T2). A recording
`httpx.MockTransport` stands in for Cloudflare; nothing leaves the process.

The `judge` table (verified; wrong host, wrong action, no action, stale beyond 300 s, spent, a bad secret, Cloudflare's
error codes) and `verify` (500, unreachable, an over-long token, an over-long answer); the test secrets pass only in
test and development and make the check `unavailable` without a call in production; the idempotency key; no secret in
`repr` or evidence.
"""
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest import mock
from uuid import uuid4

import httpx

from appointment_system import turnstile as ts
from . import fixtures

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
TURNSTILE_KEY = '0x4AAAAAAA-synthetic-secret'
PASSING, FAILING, SPENT = '1x' + '0' * 31 + 'AA', '2x' + '0' * 31 + 'AA', '3x' + '0' * 31 + 'AA'
HOST = 'practice.example.test'


def checker(secret=TURNSTILE_KEY, environment='test', transport=None):
    return ts.Turnstile(secret, HOST, environment, transport=transport, clock=lambda: NOW)


def answer(**changes):
    value = {'success': True, 'hostname': HOST, 'action': 'phone_code', 'challenge_ts': '2026-12-08T11:58:00.000Z',
             'error-codes': []}
    value.update(changes)
    return value


class Judge(unittest.TestCase):
    def test_the_table(self):
        item = checker()
        table = [
            (answer(), ts.VERIFIED),
            (answer(hostname='other.example.test'), ts.REFUSED), (answer(hostname=None), ts.REFUSED),
            (answer(hostname='example.com'), ts.REFUSED),  # the test host only for a test secret
            (answer(action='interest'), ts.REFUSED), ({k: v for k, v in answer().items() if k != 'action'}, ts.REFUSED),
            (answer(challenge_ts='2026-12-08T11:54:59Z'), ts.REFUSED),  # 301 seconds
            (answer(challenge_ts='2026-12-08T11:55:00Z'), ts.VERIFIED),  # exactly 300 seconds
            (answer(challenge_ts='2026-12-08T12:00:30Z'), ts.VERIFIED),  # within the clock skew
            (answer(challenge_ts='2026-12-08T12:00:31Z'), ts.REFUSED),
            (answer(challenge_ts='2026-12-08T11:59:00'), ts.REFUSED),  # no offset
            (answer(challenge_ts='yesterday'), ts.REFUSED), (answer(challenge_ts=None), ts.REFUSED),
            (answer(challenge_ts='2' * 65), ts.REFUSED),
            (answer(success=False, **{'error-codes': ['timeout-or-duplicate']}), ts.REFUSED),  # spent
            (answer(success=False, **{'error-codes': ['invalid-input-response']}), ts.REFUSED),
            (answer(success=False, **{'error-codes': []}), ts.REFUSED),
            (answer(success=False, **{'error-codes': ['invalid-input-secret']}), ts.UNAVAILABLE),  # a bad secret
            (answer(success=False, **{'error-codes': ['missing-input-secret']}), ts.UNAVAILABLE),
            (answer(success=False, **{'error-codes': ['bad-request', 5]}), ts.UNAVAILABLE),
            (answer(success=False, **{'error-codes': ['internal-error']}), ts.UNAVAILABLE),
            (answer(success='true'), ts.UNAVAILABLE), (answer(**{'error-codes': 'x'}), ts.UNAVAILABLE),
            (['success'], ts.UNAVAILABLE), ({}, ts.UNAVAILABLE),
        ]
        for value, verdict in table:
            self.assertEqual(item.judge(value, 'phone_code'), verdict, value)

    def test_a_test_secret_s_answer_outside_production(self):
        for environment in ('test', 'development'):
            item = checker(PASSING, environment)
            practice = {'success': True, 'hostname': 'example.com', 'challenge_ts': '2026-12-08T11:59:00Z', 'error-codes': []}
            self.assertEqual(item.judge(practice, 'interest'), ts.VERIFIED, environment)
            self.assertEqual(item.judge(dict(practice, action='other'), 'interest'), ts.REFUSED)
            self.assertEqual(item.judge(dict(practice, hostname='else.example.test'), 'interest'), ts.REFUSED)


class Verify(unittest.TestCase):
    def run_verify(self, *responses, token='token-value', secret=TURNSTILE_KEY, environment='test', key=None):
        sent = []

        def handler(request):
            sent.append(request)
            value = responses[len(sent) - 1]
            if isinstance(value, Exception):
                raise value
            status, body = value
            return httpx.Response(status, content=body if isinstance(body, bytes) else json.dumps(body).encode())
        item = checker(secret, environment, httpx.MockTransport(handler))
        key = key or str(uuid4())
        return item.verify(token, 'phone_code', idempotency_key=key), sent, key

    def test_the_request_and_a_pass(self):
        verdict, (request,), key = self.run_verify((200, answer()))
        self.assertEqual(verdict, ts.VERIFIED)
        self.assertEqual((request.method, str(request.url)), ('POST', ts.ENDPOINT))
        self.assertEqual((request.headers['content-type'], request.headers['accept']), ('application/json', 'application/json'))
        self.assertEqual(json.loads(request.content), {'secret': TURNSTILE_KEY, 'response': 'token-value', 'idempotency_key': key})

    def test_the_idempotency_key_is_the_request_s_own_id(self):
        key = uuid4()
        _, (request,), _ = self.run_verify((200, answer()), key=key)
        self.assertEqual(json.loads(request.content)['idempotency_key'], str(key))
        with self.assertRaises(ValueError):
            self.run_verify((200, answer()), key='not-a-uuid')
        with self.assertRaises(ValueError):
            checker().verify('t', 'booking', idempotency_key=uuid4())

    def test_what_makes_the_check_unavailable(self):
        request = httpx.Request('POST', ts.ENDPOINT)
        for response in ((500, answer()), (403, answer()), (200, b'not json'), (200, b'{' * 10000),
                         (200, b'{"success": true, "pad": "' + b'x' * 16384 + b'"}'),
                         httpx.ConnectError('down', request=request), httpx.ReadTimeout('slow', request=request)):
            verdict, sent, _ = self.run_verify(response)
            self.assertEqual((verdict, len(sent)), (ts.UNAVAILABLE, 1), str(response)[:40])
        with mock.patch('appointment_system.request_budget.remaining', side_effect=ts.BudgetExpired('x')):
            verdict, sent, _ = self.run_verify((200, answer()))
        self.assertEqual((verdict, sent), (ts.UNAVAILABLE, []))

    def test_a_token_that_cannot_pass_is_refused_without_a_call(self):
        for token in (None, '', 'x' * 2049, 'has space', 'é'):
            verdict, sent, _ = self.run_verify((200, answer()), token=token)
            self.assertEqual((verdict, sent), (ts.REFUSED, []), repr(token)[:20])
        verdict, sent, _ = self.run_verify((200, answer()), token='x' * 2048)
        self.assertEqual(len(sent), 1)

    def test_test_secrets(self):
        practice = {'success': True, 'hostname': 'example.com', 'challenge_ts': '2026-12-08T11:59:00Z', 'error-codes': []}
        for environment in ('test', 'development'):
            verdict, sent, _ = self.run_verify((200, practice), secret=PASSING, environment=environment)
            self.assertEqual((verdict, len(sent)), (ts.VERIFIED, 1))
        verdict, _, _ = self.run_verify((200, {'success': False, 'error-codes': ['invalid-input-response']}), secret=FAILING)
        self.assertEqual(verdict, ts.REFUSED)
        verdict, _, _ = self.run_verify((200, {'success': False, 'error-codes': ['timeout-or-duplicate']}), secret=SPENT)
        self.assertEqual(verdict, ts.REFUSED)
        for secret in (PASSING, FAILING, SPENT):
            verdict, sent, _ = self.run_verify((200, practice), secret=secret, environment='production')
            self.assertEqual((verdict, sent), (ts.UNAVAILABLE, []), secret[:2])
            self.assertFalse(checker(secret, 'production').usable)
        self.assertTrue(checker(TURNSTILE_KEY, 'production').usable)
        self.assertFalse(checker('4x' + '0' * 31 + 'AA').test_secret)


class Configuration(unittest.TestCase):
    def test_from_environment(self):
        with mock.patch('appointment_system.configuration.installation', return_value=fixtures.installation()):
            item = ts.Turnstile.from_environment({ts.SECRET_NAME: TURNSTILE_KEY})
            self.assertEqual((item.hostname, item.environment), (HOST, 'test'))
            self.assertIsNone(ts.Turnstile.from_environment({}))
            self.assertIsNone(ts.Turnstile.from_environment({ts.SECRET_NAME: 'short'}))
            self.assertIsNone(ts.Turnstile.from_environment({ts.SECRET_NAME: 'has a space in it'}))

    def test_bad_configurations(self):
        for secret, host, environment in ((TURNSTILE_KEY, '', 'test'), (TURNSTILE_KEY, 'x' * 254, 'test'), (TURNSTILE_KEY, HOST, 'staging'),
                                          (5, HOST, 'test'), ('x' * 257, HOST, 'test')):
            with self.assertRaises(ValueError):
                ts.Turnstile(secret, host, environment)

    def test_no_secret_in_repr_or_evidence(self):
        item = checker()
        shown = repr(item) + json.dumps(item.evidence())
        self.assertNotIn(TURNSTILE_KEY, shown)
        self.assertEqual(item.evidence(), {'configured': True, 'test_secret': False, 'usable': True})
        self.assertEqual(checker(PASSING, 'production').evidence(), {'configured': True, 'test_secret': True, 'usable': False})


class Actions(unittest.TestCase):
    # Chunk 04 D4: the action list holds only the visitor's checks; the staff sign-in code's action (`staff_code`) went
    # with the website's sign-ins (064) and is refused like any unknown action, before any call. Chunk 04 B3 (request
    # K-5): "My booking" by one-time code adds the visitor's `booking_lookup`.
    def test_only_the_visitor_s_checks(self):
        self.assertEqual(ts.ACTIONS, frozenset({'phone_code', 'interest', 'direct_booking', 'booking_lookup'}))
        for action in ts.ACTIONS:
            self.assertEqual(checker().judge(answer(action=action), action), ts.VERIFIED)
        with self.assertRaisesRegex(ValueError, 'Unsupported Turnstile action'):
            checker().verify('token', 'staff_code', idempotency_key=uuid4())


if __name__ == '__main__':
    unittest.main()
