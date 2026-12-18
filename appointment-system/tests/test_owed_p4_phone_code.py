"""Tests owed by P4 I6 and O5 M3/M6 (Python side) for the visitor's phone code (`phone_code.py`; chunk 03, lane T2).

`MessageValues` and `PhoneCodeSecrets` (`from_environment`, independent rings, `seal`/`open`, `open_values` refusing
another challenge, another subject or a broken seal, with either key holder; the grant as a keyed digest bound to its
context); the three routes (no usable mode or no keys -> 503 before SQL; no Turnstile secret -> 503; no token -> 409;
an extra field -> 422; the answers carry no code, number or job; `Retry-After`); the wake after a send. The database is
a recording stand-in; the SQL side of the code is in `test_sql_owed_phone_code`.
"""
import json
import unittest
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system import phone_code as pc
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.errors import Rejected
from appointment_system.keys import encode
from appointment_system.message_mode import MessageMode, PracticeRecipients
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import canonical
from appointment_system import turnstile as ts
from .test_application import PublicStore, Reader, environment

VISITOR = '+919876543212'


def ring(purpose, byte, *, active='current', extra=None):
    facts = installation()
    keys = {'current': encode(bytes([byte]) * 32)}
    keys.update(extra or {})
    return canonical({'version': 1, 'installation_id': facts['installation_id'], 'environment': facts['environment'],
                      'purpose': purpose, 'active': active, 'keys': keys})


def secrets_environment(digest=7, values=8, **changes):
    value = {pc.DIGEST_KEYS: ring('phone-code-digest', digest), pc.VALUES_KEYS: ring('message-values-encryption', values)}
    value.update(changes)
    return value


def keys(**changes):
    return pc.PhoneCodeSecrets.from_environment(secrets_environment(**changes))


def practice():
    return MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'], ['owner@example.test']), True)


class Secrets(unittest.TestCase):
    def test_from_environment_needs_both_rings_with_their_own_purposes_and_keys(self):
        item = keys()
        self.assertEqual((item.digest_key.purpose, item.cipher.ring.purpose), ('phone-code-digest', 'message-values-encryption'))
        for environment in ({pc.DIGEST_KEYS: ring('phone-code-digest', 7)}, {pc.VALUES_KEYS: ring('message-values-encryption', 8)},
                            secrets_environment(digest=7, values=7),  # the same key for both purposes
                            secrets_environment(**{pc.DIGEST_KEYS: ring('message-values-encryption', 7)}),
                            secrets_environment(**{pc.VALUES_KEYS: ring('phone-code-digest', 8)})):
            with self.assertRaises((Rejected, ValueError, KeyError)):
                pc.PhoneCodeSecrets.from_environment(environment)
        with self.assertRaises(ValueError):
            pc.MessageValues(item.digest_key)
        with self.assertRaises(ValueError):
            pc.PhoneCodeSecrets(item.cipher.ring, item.values)

    def test_seal_and_open(self):
        item, challenge = keys(), uuid4()
        sealed = item.values.seal(challenge, '048213')
        self.assertNotIn('048213', sealed)
        self.assertEqual(item.values.open(challenge, sealed), '048213')
        self.assertEqual(item.values.open(str(challenge), sealed), '048213')
        with self.assertRaises(ValueError):
            item.values.open(uuid4(), sealed)  # another challenge's record
        with self.assertRaises(ValueError):
            keys(values=9).values.open(challenge, sealed)  # another key
        with self.assertRaises(ValueError):
            item.values.open(challenge, sealed[:-4] + 'AAAA')
        for code in ('12345', '1234567', 'abcdef', 123456, '12 456'):
            with self.assertRaises(ValueError):
                item.values.seal(challenge, code)
        # A grant's seal is not a code's.
        grant_seal = item.cipher.seal(pc.record(challenge), {'purpose': pc.GRANT_PURPOSE, 'grant': 'a' * 64})
        with self.assertRaises(ValueError):
            item.values.open(challenge, grant_seal)
        odd = item.cipher.seal(pc.record(challenge), {'purpose': pc.SEALED_PURPOSE, 'challenge_id': str(uuid4()), 'code': '123456'})
        with self.assertRaises(ValueError):
            item.values.open(challenge, odd)

    def test_new_code_digest_and_key_id(self):
        item, challenge = keys(), uuid4()
        digest, key_id, sealed = item.new_code(challenge)
        code = item.values.open(challenge, sealed)
        self.assertRegex(code, r'^[0-9]{6}$')
        self.assertEqual(key_id, 'current')
        self.assertEqual(digest, item.digest(challenge, code, key_id='current'))
        self.assertNotEqual(digest, item.digest(uuid4(), code))
        self.assertNotIn(code, json.dumps([digest, key_id]))
        rotated = pc.PhoneCodeSecrets.from_environment(secrets_environment(**{pc.DIGEST_KEYS: ring(
            'phone-code-digest', 11, active='next', extra={'next': encode(bytes([12]) * 32)})}))
        self.assertNotEqual(rotated.digest(challenge, code, key_id='next'), rotated.digest(challenge, code, key_id='current'))
        with self.assertRaises(Rejected):
            item.digest(challenge, code, key_id='gone')

    def test_the_grant_is_a_keyed_digest_bound_to_its_context(self):
        item, operation, context = keys(), uuid4(), uuid4()
        grant, digest, sealed = item.new_grant(operation, context)
        self.assertRegex(grant, r'^[0-9a-f]{64}$')
        self.assertEqual(digest, item.grant_digest(context, grant))
        self.assertNotEqual(digest, item.grant_digest(uuid4(), grant))
        self.assertNotIn(grant, digest + sealed)
        self.assertEqual(item.open_grant(operation, sealed), grant)
        with self.assertRaises(ValueError):
            item.open_grant(uuid4(), sealed)
        with self.assertRaises(ValueError):
            item.grant_digest(context, 'A' * 64)
        with self.assertRaises(ValueError):
            item.open_grant(operation, item.cipher.seal('phone-grant:' + str(operation), {'purpose': pc.GRANT_PURPOSE, 'grant': 'x'}))

    def test_open_values_with_either_key_holder(self):
        item, challenge = keys(), str(uuid4())
        job = {'subject': 'code', 'snapshot': {'challenge_id': challenge}, 'event_key': 'challenge:' + challenge + ':2',
               'values_ciphertext': item.values.seal(challenge, '771204')}
        self.assertEqual(pc.open_values(item, job), {'code': '771204'})
        self.assertEqual(pc.open_values(item.values, job), {'code': '771204'})
        refusals = [dict(job, subject='booking'), dict(job, event_key='challenge:' + str(uuid4()) + ':2'),
                    dict(job, event_key='challenge:' + challenge + ':4'), dict(job, event_key=None),
                    dict(job, snapshot={}), dict(job, snapshot=None), dict(job, values_ciphertext=None),
                    dict(job, values_ciphertext=item.values.seal(str(uuid4()), '771204'))]
        for refused in refusals:
            with self.assertRaises(ValueError):
                pc.open_values(item, refused)
        for holder in (None, item.digest_key, 'keys'):
            with self.assertRaises(ValueError):
                pc.open_values(holder, job)
        with self.assertRaises(ValueError):
            pc.open_values(item, ['not', 'a', 'job'])

    def test_no_key_in_repr(self):
        item = keys()
        self.assertNotIn(encode(bytes([7]) * 32), repr(item))
        self.assertNotIn(encode(bytes([8]) * 32), repr(item.values))


class CodeStore(PublicStore):
    def __init__(self, answers=None):
        super().__init__()
        self.answers, self.code_calls = answers or {}, []

    def _answer(self, name, *arguments):
        self.code_calls.append((name,) + arguments)
        value = self.answers.get(name)
        return value(*arguments) if callable(value) else value

    def phone_code_start(self, *arguments):
        return self._answer('start', *arguments)

    def phone_code_resend(self, *arguments):
        return self._answer('resend', *arguments)

    def phone_code_key(self, *arguments):
        return self._answer('key', *arguments)

    def phone_code_check(self, *arguments):
        return self._answer('check', *arguments)


SENT = {'code': 'code_sent', 'challenge': '5d1c6a3e-7b2f-4c8d-9e0a-1b2c3d4e5f60', 'expires_at': '2026-12-08T12:10:00Z',
        'resend_at': '2026-12-08T12:01:00Z', 'sends_left': 2, 'tries_left': 5, 'job': '0f9e8d7c-6b5a-4c3d-8e2f-1a0b9c8d7e6f',
        'phone': VISITOR}


class Routes(unittest.TestCase):
    def app(self, store, *, code_keys=True, mode=True, turnstile=None):
        self.wake = mock.Mock()
        self.keys = keys() if code_keys else None
        application = create_application(store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                          projection_reader=Reader(True), phone_code_keys=self.keys, turnstile=turnstile,
                                          message_mode=practice() if mode else None, wake_publisher=self.wake)
        client = TestClient(application, base_url=installation()['origin'])
        self.headers = {'Origin': installation()['origin']}
        self.assertEqual(client.post('/api/checkout-context', json={}, headers=self.headers).status_code, 200)
        return client

    def start(self, client, **body):
        payload = {'operation_id': str(uuid4()), 'phone': '+91 98765 43212', 'language': 'en', 'turnstile_token': 'tok'}
        payload.update(body)
        return client.post('/api/phone-code/start', json={k: v for k, v in payload.items() if v is not None},
                           headers=self.headers)

    def turnstile(self, verdict):
        checker = mock.Mock()
        checker.verify.return_value = verdict
        return checker

    def test_a_start_sends_the_numbers_digest_and_seal_and_answers_without_the_code_number_or_job(self):
        store = CodeStore({'start': SENT})
        checker = self.turnstile(ts.VERIFIED)
        with self.app(store, turnstile=checker) as client:
            operation = str(uuid4())
            response = self.start(client, operation_id=operation)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'code': 'code_sent', 'challenge': SENT['challenge'], 'expires_at': SENT['expires_at'],
                                           'resend_at': SENT['resend_at'], 'sends_left': 2, 'tries_left': 5})
        for hidden in (SENT['job'], VISITOR, '98765'):
            self.assertNotIn(hidden, response.text)
        (_, op, context, phone, language, verdict, digest, key_id, sealed), = store.code_calls
        self.assertEqual((str(op), phone, language, verdict, key_id), (operation, VISITOR, 'en', 'verified', 'current'))
        code = self.keys.values.open(operation, sealed)  # sealed for this operation's challenge
        self.assertEqual(digest, self.keys.digest(operation, code))
        self.assertNotIn(code, response.text)
        checker.verify.assert_called_once()
        self.assertEqual(checker.verify.call_args.args, ('tok', 'phone_code'))
        self.assertEqual(str(checker.verify.call_args.kwargs['idempotency_key']), operation)
        self.wake.publish.assert_called_once_with()

    def test_without_a_usable_mode_or_keys_nothing_reaches_sql(self):
        for options in ({'mode': False}, {'code_keys': False}):
            store = CodeStore({'start': SENT})
            with self.app(store, turnstile=self.turnstile(ts.VERIFIED), **options) as client:
                start = self.start(client)
                resend = client.post('/api/phone-code/resend', json={'operation_id': str(uuid4()), 'challenge': str(uuid4())},
                                     headers=self.headers)
            self.assertEqual((start.status_code, start.json()), (503, {'code': 'code_unavailable'}), options)
            self.assertEqual((resend.status_code, resend.json()), (503, {'code': 'code_unavailable'}))
            self.assertEqual(store.code_calls, [])
        store = CodeStore()
        with self.app(store, code_keys=False) as client:
            check = client.post('/api/phone-code/check', json={'operation_id': str(uuid4()), 'challenge': str(uuid4()),
                                                               'code': '123456'}, headers=self.headers)
        self.assertEqual((check.status_code, store.code_calls), (503, []))

    def test_turnstile(self):
        required = {'code': 'turnstile_required'}
        # No secret configured: the check cannot be made, so a new start is unavailable.
        store = CodeStore({'start': required})
        with self.app(store, turnstile=None) as client:
            response = self.start(client)
        self.assertEqual((response.status_code, response.json()), (503, {'code': 'turnstile_unavailable'}))
        self.assertIsNone(store.code_calls[0][5])
        # No token: refused, and the database answers that a check is needed.
        store = CodeStore({'start': required})
        checker = self.turnstile(ts.VERIFIED)
        with self.app(store, turnstile=checker) as client:
            response = self.start(client, turnstile_token=None)
        self.assertEqual((response.status_code, response.json()), (409, {'code': 'turnstile_required'}))
        checker.verify.assert_not_called()
        # A retry of an answered operation passes whatever the verdict (the database answers it).
        store = CodeStore({'start': SENT})
        with self.app(store, turnstile=self.turnstile(ts.UNAVAILABLE)) as client:
            self.assertEqual(self.start(client).status_code, 200)
        self.assertIsNone(store.code_calls[0][5])

    def test_extra_fields_and_bad_values_are_422(self):
        store = CodeStore({'start': SENT})
        with self.app(store, turnstile=self.turnstile(ts.VERIFIED)) as client:
            for body in ({'turnstile': 'verified'}, {'language': 'fr'}, {'phone': '12'}, {'phone': '+91 12345'},
                         {'operation_id': 'x'}, {'turnstile_token': ''}):
                response = self.start(client, **body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'), body)
            response = client.post('/api/phone-code/check', json={'operation_id': str(uuid4()), 'challenge': str(uuid4()),
                                                                  'code': '12345'}, headers=self.headers)
            self.assertEqual(response.status_code, 422)
        self.assertEqual(store.code_calls, [])

    def test_every_refusal_and_its_retry_after(self):
        cases = [({'code': 'code_wait', 'retry_after': 12}, 429, {'code': 'code_wait', 'retry_after': 12}, '12'),
                 ({'code': 'code_wait', 'retry_after': 99}, 429, {'code': 'code_wait', 'retry_after': 30}, '30'),
                 ({'code': 'code_wait'}, 429, {'code': 'code_wait', 'retry_after': 30}, '30'),
                 ({'code': 'code_sends_used'}, 429, {'code': 'code_sends_used'}, '600'),
                 ({'code': 'code_tries_used'}, 429, {'code': 'code_tries_used'}, '600'),
                 ({'code': 'code_limit_reached'}, 429, {'code': 'code_limit_reached'}, '3600'),
                 ({'code': 'code_wrong', 'tries_left': 3}, 422, {'code': 'code_wrong', 'tries_left': 3}, None),
                 ({'code': 'code_wrong', 'tries_left': '3'}, 422, {'code': 'code_wrong'}, None),
                 ({'code': 'code_expired'}, 410, {'code': 'code_expired'}, None),
                 ({'code': 'context_expired'}, 403, {'code': 'context_expired'}, None),
                 ({'code': 'request_conflict', 'phone': VISITOR}, 409, {'code': 'request_conflict'}, None),
                 ({'code': 'invalid_request'}, 422, {'code': 'invalid_request'}, None),
                 ({'code': 'code_unavailable'}, 503, {'code': 'code_unavailable'}, None),
                 ({'code': 'something_new'}, 503, None, None), ('not a dict', 503, None, None),
                 ({'code': 'verified', 'grant_sealed': 'x'}, 503, None, None),  # never through start or resend
                 (dict(SENT, challenge='not-a-uuid'), 503, None, None)]
        for answer, status, body, retry in cases:
            store = CodeStore({'resend': answer})
            with self.app(store) as client:
                response = client.post('/api/phone-code/resend', json={'operation_id': str(uuid4()), 'challenge': str(uuid4())},
                                       headers=self.headers)
            self.assertEqual(response.status_code, status, answer)
            if body is not None:
                self.assertEqual(response.json(), body)
            self.assertEqual(response.headers.get('retry-after'), retry, answer)
            self.assertNotIn(VISITOR, response.text)
            self.wake.publish.assert_not_called()

    def test_a_resend_seals_a_fresh_code_for_its_challenge_and_wakes_the_lane(self):
        store = CodeStore({'resend': SENT})
        with self.app(store) as client:
            challenge, operation = str(uuid4()), str(uuid4())
            response = client.post('/api/phone-code/resend', json={'operation_id': operation, 'challenge': challenge},
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200)
        (_, op, context, ch, digest, key_id, sealed), = store.code_calls
        self.assertEqual((str(op), str(ch)), (operation, challenge))
        self.assertEqual(digest, self.keys.digest(challenge, self.keys.values.open(challenge, sealed)))
        self.wake.publish.assert_called_once_with()
        # A wake that fails never changes the answer.
        store = CodeStore({'resend': SENT})
        with self.app(store) as client:
            self.wake.publish.side_effect = RuntimeError('down')
            self.assertEqual(client.post('/api/phone-code/resend', json={'operation_id': operation, 'challenge': challenge},
                                         headers=self.headers).status_code, 200)

    def test_the_check_opens_the_grant_the_database_kept(self):
        def verified(operation, context, challenge, digest, grant_digest, sealed):
            self.seen = (operation, context, challenge, digest, grant_digest)
            return {'code': 'verified', 'grant_sealed': sealed, 'expires_at': '2026-12-08T12:30:00Z'}
        store = CodeStore({'key': 'current', 'check': verified})
        with self.app(store) as client:
            operation, challenge = str(uuid4()), str(uuid4())
            response = client.post('/api/phone-code/check', json={'operation_id': operation, 'challenge': challenge,
                                                                  'code': '204918'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(set(answer), {'code', 'grant', 'expires_at'})
        self.assertRegex(answer['grant'], r'^[0-9a-f]{64}$')
        op, context, ch, digest, grant_digest = self.seen
        self.assertEqual(digest, self.keys.digest(challenge, '204918', key_id='current'))
        self.assertEqual(grant_digest, self.keys.grant_digest(context, answer['grant']))
        self.assertEqual(store.code_calls[0][0:1], ('key',))

    def test_check_refusals(self):
        for answers, status, code in (({'key': None}, 410, 'code_expired'), ({'key': 'gone'}, 410, 'code_expired'),
                                      ({'key': 'current', 'check': {'code': 'code_wrong', 'tries_left': 4}}, 422, 'code_wrong'),
                                      ({'key': 'current', 'check': {'code': 'verified'}}, 503, 'temporarily_unavailable'),
                                      ({'key': 'current', 'check': {'code': 'verified', 'grant_sealed': 'broken',
                                                                    'expires_at': 'x'}}, 503, 'temporarily_unavailable')):
            store = CodeStore(answers)
            with self.app(store) as client:
                response = client.post('/api/phone-code/check', json={'operation_id': str(uuid4()), 'challenge': str(uuid4()),
                                                                      'code': '204918'}, headers=self.headers)
            self.assertEqual((response.status_code, response.json()['code']), (status, code), answers)
            if answers['key'] != 'current':
                self.assertEqual([c[0] for c in store.code_calls], ['key'])

    def test_a_request_from_another_origin_or_without_a_context(self):
        store = CodeStore({'start': SENT})
        with self.app(store, turnstile=self.turnstile(ts.VERIFIED)) as client:
            response = client.post('/api/phone-code/start', json={'operation_id': str(uuid4()), 'phone': VISITOR,
                                                                  'language': 'en'}, headers={'Origin': 'https://other.example.test'})
            self.assertEqual(response.status_code, 403)
            client.cookies.clear()
            self.assertEqual(self.start(client).status_code, 403)
        self.assertEqual(store.code_calls, [])


if __name__ == '__main__':
    unittest.main()
