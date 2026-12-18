"""Chunk 04 lane K (plan chunk-04 §7 B3; build map 11 §6; RD-92): "My booking" by one-time code, the Python side.

The four code routes (`/api/booking/lookup/start|resend|check|list`) with the database as a recording stand-in: every
request is admitted like the details route (the website's origin, an activation epoch, the per-address limits) and
needs a live booking context; start needs keys, a message mode that can send and Turnstile with the action
`booking_lookup`; the start answer names the challenge and the channel only (never a job, a code, a number or an
address) and wakes the lanes whether or not a message was queued, so no answer or timing tells a number with bookings
from one without; check computes the digest with the challenge's key and answers the grant once; list sends only the
grant's keyed digest and answers summaries or one booking's receipt facts, never the note, the preparation, the age,
the booker or the phone. The details route answers `lookup_by_code` while the settings say `lookup: code`. The
verification lane sends the lookup code by email too. The database side is in `test_sql_booking_lookup`.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from appointment_system import booking_lookup as lookup, message_delivery as md, message_pack as mp, phone_code as pc
from appointment_system import turnstile as ts
from appointment_system.access import COOKIE_NAME
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.secret_configuration import booking_settings
from appointment_system.service_control import ControlError
from .test_application import environment
from .test_owed_p4_message_delivery import Connector, Sender, Store as LaneStore, code_keys, code_row, live, practice

EPOCH = '546d4db9-b5ce-42e9-84ce-85aa356be8a8'
ORIGIN = installation()['origin']
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
CHALLENGE = '5d1c6a3e-7b2f-4c8d-9e0a-1b2c3d4e5f60'
SENT = {'code': 'code_sent', 'challenge': CHALLENGE, 'channel': 'sms', 'expires_at': '2026-12-15T09:10:00Z',
        'resend_at': '2026-12-15T09:00:30Z', 'sends_left': 2, 'tries_left': 5}


def receipt_row(request_id, **changes):
    """One booking's facts as booking_receipt_facts answers them, with the private members a database row also holds."""
    value = dict(request_id=str(request_id), state='confirmed', hold_expires_at=(NOW + timedelta(minutes=10)).isoformat(),
                 order_state='ready', payment_state='captured', attempted_at=(NOW - timedelta(seconds=5)).isoformat(),
                 provider_order_id='order_synthetic', resolution=None, resolved_at=None, service_name='First visit',
                 amount_paise=150000, currency='INR', captured_paise=150000, refunded_paise=0,
                 starts_at=(NOW + timedelta(days=1)).isoformat(), ends_at=(NOW + timedelta(days=1, minutes=30)).isoformat(),
                 practice_timezone='Asia/Kolkata', booking_revision=1, meeting_mode='google_meet', meeting_state='ready',
                 meet_url='https://meet.google.com/abc-defg-hij', acknowledgement_state='sent', meeting_email_state='sent',
                 note='private note', preparation={'question': 'private'}, age_years=34, booker_name='Ravi Menon',
                 phone='+919876543212')
    value.update(changes)
    return value


PRIVATE = ('note', 'preparation', 'age_years', 'booker_name', 'phone')


class FakeStore:
    """The web login's functions, answering what a test sets (a value or a callable), recording every call."""

    def __init__(self, **answers):
        self.answers, self.calls, self.contexts = answers, [], {}
        self.limits = {'allowed': True}

    def consume_booking_lookup_limits(self, digest, epoch):
        self.calls.append(('limits', digest, epoch))
        if isinstance(self.limits, Exception):
            raise self.limits
        return self.limits

    def context_snapshot(self, identifier):
        return {'server_now': NOW.isoformat(), 'context': self.contexts.get(str(identifier))}

    def _answer(self, name, *arguments):
        self.calls.append((name,) + arguments)
        value = self.answers.get(name)
        return value(*arguments) if callable(value) else value

    def __getattr__(self, name):
        if name.startswith('booking_lookup_') or name in ('booking_link', 'booking_details'):
            return lambda *arguments: self._answer(name, *arguments)
        raise AttributeError(name)

    def named(self, name):
        return [call for call in self.calls if call[0] == name]


class Harness(unittest.TestCase):
    """A bare application with the lookup's routes (application.py adds the same call, request K-2)."""

    def build(self, store, *, code_keys_=True, mode=True, turnstile=None, link_keys=None, epoch=EPOCH, wake=True):
        self.settings = booking_settings(environment())
        self.keys = code_keys() if code_keys_ is True else code_keys_
        self.wake = mock.Mock() if wake else None
        app = FastAPI()

        @app.middleware('http')
        async def activation(request: Request, call_next):
            if epoch is not None:
                request.state.booking_activation_epoch = epoch
            return await call_next(request)
        lookup.add_my_booking_routes(app, store, self.settings, lambda request: '203.0.113.7', phone_code_keys=self.keys,
                                     link_keys=link_keys, turnstile=turnstile, wake=self.wake,
                                     message_mode=practice() if mode else None)
        identifier, token, digest = self.settings.context_key.issue()
        metadata = self.settings.context_key.metadata(token)
        self.context = str(identifier)
        store.contexts[self.context] = {'credential_digest': digest, 'credential_format': metadata['format'],
                                        'credential_key_id': metadata['key_id'], 'expires_at': '2030-01-01T00:00:00Z'}
        self.headers = {'Origin': ORIGIN, 'Cookie': COOKIE_NAME + '=' + token}
        return TestClient(app, base_url=ORIGIN)

    def checker(self, verdict=ts.VERIFIED, failure=None):
        checker = mock.Mock()
        if failure is not None:
            checker.verify.side_effect = failure
        else:
            checker.verify.return_value = verdict
        return checker

    def start(self, client, **body):
        payload = {'operation_id': str(uuid4()), 'phone': '+91 98765 43212', 'language': 'en', 'turnstile_token': 'tok'}
        payload.update(body)
        return client.post(lookup.LOOKUP_PATHS['start'], json={k: v for k, v in payload.items() if v is not None},
                           headers=self.headers)


class Start(Harness):
    def test_a_start_sends_digest_and_seal_and_answers_the_channel_only(self):
        store = FakeStore(booking_lookup_start=dict(SENT, job=str(uuid4()), phone='+919876543212'))
        checker = self.checker()
        client = self.build(store, turnstile=checker)
        operation = str(uuid4())
        answer = self.start(client, operation_id=operation, language='hi-Latn')
        self.assertEqual((answer.status_code, answer.json()), (200, SENT))
        (name, sent_operation, context, phone, language, verdict, digest, key_id, sealed), = store.named('booking_lookup_start')
        self.assertEqual((str(sent_operation), context, phone, language, verdict, key_id),
                         (operation, self.context, '+919876543212', 'hi-Latn', 'verified', 'current'))
        self.assertRegex(digest, r'\A[0-9a-f]{64}\Z')
        self.assertRegex(self.keys.values.open(operation, sealed), r'\A[0-9]{6}\Z')
        checker.verify.assert_called_once()
        self.assertEqual(checker.verify.call_args.args, ('tok', 'booking_lookup'))
        self.wake.publish.assert_called_once()
        self.assertEqual(store.named('limits')[0][2], EPOCH)

    def test_with_or_without_a_queued_message_the_answer_and_the_wake_are_the_same(self):
        answers = []
        for result in (dict(SENT, job=str(uuid4())), dict(SENT)):
            store = FakeStore(booking_lookup_start=result)
            client = self.build(store, turnstile=self.checker())
            answer = self.start(client)
            answers.append((answer.status_code, answer.json(), self.wake.publish.call_count))
        self.assertEqual(answers[0], answers[1])
        # A wake that fails changes nothing for the visitor.
        store = FakeStore(booking_lookup_start=dict(SENT, channel='email'))
        client = self.build(store, turnstile=self.checker())
        self.wake.publish.side_effect = RuntimeError('wake down')
        self.assertEqual(self.start(client).json()['channel'], 'email')
        client = self.build(FakeStore(booking_lookup_start=dict(SENT)), turnstile=self.checker(), wake=False)
        self.assertEqual(self.start(client).status_code, 200)

    def test_without_keys_or_a_sending_mode_nothing_is_asked(self):
        for options in ({'code_keys_': None}, {'mode': False}):
            store = FakeStore(booking_lookup_start=SENT)
            client = self.build(store, turnstile=self.checker(), **options)
            for answer in (self.start(client), client.post(lookup.LOOKUP_PATHS['resend'], json={
                    'operation_id': str(uuid4()), 'challenge': CHALLENGE}, headers=self.headers)):
                self.assertEqual((answer.status_code, answer.json()), (503, {'code': 'lookup_unavailable'}))
            self.assertEqual(store.named('booking_lookup_start'), [])
        store = FakeStore()
        client = self.build(store, mode=True)
        with mock.patch.object(type(practice()), 'sendable', return_value='message_mode_missing'):
            self.assertEqual(self.start(client).json(), {'code': 'lookup_unavailable'})

    def test_turnstile(self):
        required = FakeStore(booking_lookup_start={'code': 'turnstile_required'})
        client = self.build(required, turnstile=None)
        self.assertEqual((self.start(client).status_code, self.start(client).json()), (503, {'code': 'turnstile_unavailable'}))
        self.assertIsNone(required.named('booking_lookup_start')[0][5])
        client = self.build(required, turnstile=self.checker(failure=ValueError('Unsupported Turnstile action.')))
        self.assertEqual(self.start(client).json(), {'code': 'turnstile_unavailable'})
        refused = self.checker(ts.REFUSED)
        client = self.build(required, turnstile=refused)
        answer = self.start(client)
        self.assertEqual((answer.status_code, answer.json()), (409, {'code': 'turnstile_required'}))
        checker = self.checker()
        client = self.build(required, turnstile=checker)
        self.assertEqual(self.start(client, turnstile_token=None).status_code, 409)
        checker.verify.assert_not_called()

    def test_every_refusal_keeps_its_status_and_only_its_own_facts(self):
        cases = [({'code': 'lookup_unavailable'}, 503, {'code': 'lookup_unavailable'}, None),
                 ({'code': 'code_wait', 'retry_after': 12}, 429, {'code': 'code_wait', 'retry_after': 12}, '12'),
                 ({'code': 'code_wait', 'retry_after': 99}, 429, {'code': 'code_wait', 'retry_after': 30}, '30'),
                 ({'code': 'code_limit_reached'}, 429, {'code': 'code_limit_reached'}, '3600'),
                 ({'code': 'code_sends_used'}, 429, {'code': 'code_sends_used'}, '600'),
                 ({'code': 'context_expired'}, 403, {'code': 'context_expired'}, None),
                 ({'code': 'request_conflict', 'phone': '+919876543212'}, 409, {'code': 'request_conflict'}, None),
                 ({'code': 'invalid_request'}, 422, {'code': 'invalid_request'}, None)]
        for result, status, body, retry in cases:
            with self.subTest(result=result):
                client = self.build(FakeStore(booking_lookup_start=result), turnstile=self.checker())
                answer = self.start(client)
                self.assertEqual((answer.status_code, answer.json(), answer.headers.get('retry-after')), (status, body, retry))

    def test_an_answer_of_another_shape_is_storage_unavailable(self):
        for result in (None, [], {'code': 'code_unavailable'}, {'code': 'verified'}, dict(SENT, channel='whatsapp'),
                       {k: v for k, v in SENT.items() if k != 'channel'}, dict(SENT, challenge='not-a-uuid')):
            with self.subTest(result=result), self.assertRaises(StorageUnavailable):
                lookup.code_answer(result)

    def test_bodies_are_checked_before_the_database(self):
        store = FakeStore(booking_lookup_start=SENT)
        client = self.build(store, turnstile=self.checker())
        for body in ({'language': 'fr'}, {'phone': '12'}, {'phone': 'not a number'}, {'operation_id': 'x'},
                     {'extra': True}, {'turnstile_token': ''}):
            with self.subTest(body=body):
                self.assertEqual(self.start(client, **body).status_code, 422)
        self.assertEqual(store.named('booking_lookup_start'), [])


class Admission(Harness):
    def test_another_origin_a_spent_limit_a_closed_site_or_no_epoch_answer_before_anything_else(self):
        store = FakeStore(booking_lookup_start=SENT)
        client = self.build(store, turnstile=self.checker())
        answer = client.post(lookup.LOOKUP_PATHS['start'], json={'operation_id': str(uuid4()), 'phone': '+919876543212',
                                                                 'language': 'en'}, headers={'Origin': 'https://other.example.test'})
        self.assertEqual((answer.status_code, answer.json()['code']), (403, 'access_unavailable'))
        store.limits = {'allowed': False, 'retry_after': 42}
        answer = self.start(client)
        self.assertEqual((answer.status_code, answer.json()['code'], answer.headers['retry-after']), (429, 'please_wait', '42'))
        store.limits = ControlError('booking_disabled', 503)
        answer = self.start(client)
        self.assertEqual((answer.status_code, answer.json()['code']), (503, 'booking_disabled'))
        store.limits = None
        self.assertEqual(self.start(client).json(), lookup.UNAVAILABLE)
        self.assertEqual(store.named('booking_lookup_start'), [])
        client = self.build(FakeStore(), epoch=None)
        self.assertEqual(self.start(client).status_code, 503)

    def test_a_missing_or_ended_context_is_context_expired(self):
        store = FakeStore(booking_lookup_start=SENT)
        client = self.build(store, turnstile=self.checker())
        for headers in ({'Origin': ORIGIN}, {'Origin': ORIGIN, 'Cookie': COOKIE_NAME + '=c1.bad'}):
            answer = client.post(lookup.LOOKUP_PATHS['start'], json={'operation_id': str(uuid4()), 'phone': '+919876543212',
                                                                     'language': 'en'}, headers=headers)
            self.assertEqual((answer.status_code, answer.json()), (403, {'code': 'context_expired'}))
        store.contexts[self.context]['expires_at'] = '2026-01-01T00:00:00Z'
        self.assertEqual(self.start(client).json(), {'code': 'context_expired'})
        self.assertEqual(store.named('booking_lookup_start'), [])


class ResendAndCheck(Harness):
    def test_a_resend_seals_a_new_code_for_the_same_challenge(self):
        store = FakeStore(booking_lookup_resend=dict(SENT, sends_left=1))
        client = self.build(store)
        operation = str(uuid4())
        answer = client.post(lookup.LOOKUP_PATHS['resend'], json={'operation_id': operation, 'challenge': CHALLENGE},
                             headers=self.headers)
        self.assertEqual((answer.status_code, answer.json()['sends_left']), (200, 1))
        (_, sent_operation, context, challenge, digest, key_id, sealed), = store.named('booking_lookup_resend')
        self.assertEqual((str(sent_operation), context, str(challenge), key_id), (operation, self.context, CHALLENGE, 'current'))
        self.assertRegex(self.keys.values.open(CHALLENGE, sealed), r'\A[0-9]{6}\Z')
        self.wake.publish.assert_called_once()

    def check(self, client, code='123456', operation=None):
        return client.post(lookup.LOOKUP_PATHS['check'], json={'operation_id': operation or str(uuid4()),
                                                               'challenge': CHALLENGE, 'code': code}, headers=self.headers)

    def test_a_right_code_answers_the_grant_once(self):
        operation = str(uuid4())

        def verified(*arguments):
            return {'code': 'verified', 'expires_at': '2026-12-15T09:30:00Z', 'grant_sealed': arguments[5]}
        store = FakeStore(booking_lookup_key='current', booking_lookup_check=verified)
        client = self.build(store)
        answer = self.check(client, operation=operation)
        body = answer.json()
        self.assertEqual((answer.status_code, body['code'], body['expires_at']), (200, 'verified', '2026-12-15T09:30:00Z'))
        (_, sent_operation, context, challenge, digest, grant_digest, _), = store.named('booking_lookup_check')
        self.assertEqual(digest, self.keys.digest(CHALLENGE, '123456', key_id='current'))
        self.assertEqual(grant_digest, self.keys.grant_digest(self.context, body['grant']))
        self.assertEqual(store.named('booking_lookup_key')[0][1:], (self.context, UUID(CHALLENGE)))

    def test_check_refusals(self):
        client = self.build(FakeStore(booking_lookup_key=None))
        self.assertEqual((self.check(client).status_code, self.check(client).json()), (410, {'code': 'code_expired'}))
        client = self.build(FakeStore(booking_lookup_key='gone'))
        self.assertEqual(self.check(client).json(), {'code': 'code_expired'})
        client = self.build(FakeStore(booking_lookup_key='current', booking_lookup_check={'code': 'code_wrong', 'tries_left': 3}))
        self.assertEqual((self.check(client).status_code, self.check(client).json()), (422, {'code': 'code_wrong', 'tries_left': 3}))
        client = self.build(FakeStore(booking_lookup_key='current', booking_lookup_check={'code': 'code_tries_used'}))
        answer = self.check(client)
        self.assertEqual((answer.status_code, answer.headers['retry-after']), (429, '600'))
        client = self.build(FakeStore(booking_lookup_key='current', booking_lookup_check=dict(SENT)))
        with self.assertRaises(StorageUnavailable):
            self.check(client)
        client = self.build(FakeStore(booking_lookup_key='current'), code_keys_=None)
        self.assertEqual(self.check(client).json(), {'code': 'lookup_unavailable'})
        self.assertEqual(self.check(client, code='12345').status_code, 422)

    def test_refused_admission_or_context_reaches_nothing(self):
        for route, body in ((lookup.LOOKUP_PATHS['resend'], {'operation_id': str(uuid4()), 'challenge': CHALLENGE}),
                            (lookup.LOOKUP_PATHS['check'], {'operation_id': str(uuid4()), 'challenge': CHALLENGE, 'code': '123456'}),
                            (lookup.LOOKUP_PATHS['list'], {'grant': 'a' * 64})):
            store = FakeStore()
            client = self.build(store)
            self.assertEqual(client.post(route, json=body, headers={'Origin': 'https://other.example.test'}).status_code, 403)
            self.assertEqual(client.post(route, json=body, headers={'Origin': ORIGIN}).json(), {'code': 'context_expired'})
            self.assertEqual([call[0] for call in store.calls], ['limits'])


class Listing(Harness):
    def listing(self, client, **body):
        return client.post(lookup.LOOKUP_PATHS['list'], json={'grant': 'b' * 64} | body, headers=self.headers)

    def summary(self, number, **changes):
        row = {'request_id': str(uuid4()), 'booking_revision': 1, 'service_name': 'First visit',
               'starts_at': (NOW + timedelta(days=1, hours=number)).isoformat(),
               'ends_at': (NOW + timedelta(days=1, hours=number, minutes=30)).isoformat(), 'timezone': 'Asia/Kolkata',
               'appointment_state': 'confirmed', 'bucket': 0, 'note': 'private note', 'phone': '+919876543212'}
        row.update(changes)
        return row

    def test_the_list_sends_only_the_grant_s_digest_and_answers_summaries(self):
        rows = [self.summary(n) for n in range(21)]
        store = FakeStore(booking_lookup_list={'server_now': NOW.isoformat(), 'as_of': NOW.isoformat(), 'items': rows})
        client = self.build(store)
        answer = self.listing(client)
        body = answer.json()
        self.assertEqual((answer.status_code, body['kind'], len(body['items'])), (200, 'list', 20))
        self.assertIsNotNone(body['next_cursor'])
        self.assertFalse(any(key in item for item in body['items'] for key in PRIVATE))
        (_, context, digest, epoch, request_id, *cursor), = store.named('booking_lookup_list')
        self.assertEqual((context, digest, epoch, request_id, cursor),
                         (self.context, self.keys.grant_digest(self.context, 'b' * 64), EPOCH, None, [None] * 4))
        answer = self.listing(client, cursor=body['next_cursor'])
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(store.named('booking_lookup_list')[1][6], 0)

    def test_one_booking_is_its_receipt_facts_without_anything_private(self):
        selected = uuid4()
        store = FakeStore(booking_lookup_list={'server_now': NOW.isoformat(), 'booking': receipt_row(selected)})
        client = self.build(store)
        answer = self.listing(client, request_id=str(selected))
        body = answer.json()
        self.assertEqual((answer.status_code, body['kind'], body['receipt']['request_id']), (200, 'detail', str(selected)))
        self.assertFalse(any(key in body['receipt'] for key in PRIVATE))
        store.answers['booking_lookup_list'] = {'server_now': NOW.isoformat(), 'booking': None}
        self.assertEqual(self.listing(client, request_id=str(selected)).status_code, 404)

    def test_list_refusals(self):
        client = self.build(FakeStore(booking_lookup_list={'code': 'lookup_expired'}))
        answer = self.listing(client)
        self.assertEqual((answer.status_code, answer.json()), (410, {'code': 'lookup_expired'}))
        client = self.build(FakeStore(booking_lookup_list={'code': 'invalid_cursor'}))
        self.assertEqual(self.listing(client).json()['code'], 'invalid_cursor')
        store = FakeStore()
        client = self.build(store)
        self.assertEqual(self.listing(client, cursor='e30').status_code, 422)
        for body in ({'grant': 'B' * 64}, {'grant': 'b' * 63}, {'request_id': 'not-a-uuid'},
                     {'request_id': str(uuid4()), 'cursor': 'abc'}, {'cursor': 'a b'}, {'extra': 1}):
            self.assertEqual(self.listing(client, **body).status_code, 422, body)
        self.assertEqual(store.named('booking_lookup_list'), [])
        client = self.build(FakeStore(booking_lookup_list=None))
        with self.assertRaises(StorageUnavailable):
            self.listing(client)
        client = self.build(FakeStore(), code_keys_=None)
        self.assertEqual(self.listing(client).json(), {'code': 'lookup_expired'})


class DetailsUnderCode(unittest.TestCase):
    def test_the_name_and_phone_lookup_is_refused_under_lookup_code(self):
        app = FastAPI()

        @app.middleware('http')
        async def activation(request: Request, call_next):
            request.state.booking_activation_epoch = EPOCH
            return await call_next(request)
        store = FakeStore(booking_details={'code': 'lookup_by_code'})
        lookup.add_routes(app, store)
        answer = TestClient(app).post(lookup.PATH, json={'full_name': 'Meera Rao', 'phone': '+919876543210'})
        self.assertEqual((answer.status_code, answer.json()),
                         (409, {'code': 'lookup_by_code', 'message': 'Find your booking with a one-time code.'}))


class PhoneCodeLanguage(unittest.TestCase):
    def test_the_direct_booking_code_accepts_hinglish(self):
        body = pc.StartCode(operation_id=uuid4(), phone='+919876543212', language='hi-Latn')
        self.assertEqual(body.language, 'hi-Latn')


class VerificationEmail(unittest.TestCase):
    """The verification lane sends the lookup code by email through the sender (079)."""

    def setUp(self):
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)

    def run_lane(self, job, *, keys, sender=None, mode=None):
        store = LaneStore(job)
        lanes = md.MessageLanes(mode or live(), Connector(), sender, keys)
        rendered = SimpleNamespace(subject='Your code', text='Code', html='<p>Code</p>', reply_to=None, attachments=[])
        with mock.patch('appointment_system.message_pack.render', return_value=rendered) as render:
            result = md.run_message_job_once(store, 'verification_sms', lanes)
        return result, store, render

    def email_row(self, keys, **changes):
        return code_row(keys, kind='lookupCode', channel='email', destination='meera@example.test', **changes)

    def test_the_lookup_code_goes_by_email_with_its_code(self):
        keys = code_keys()
        sender = Sender()
        result, store, render = self.run_lane(self.email_row(keys, language='hi-Latn'), keys=keys, sender=sender)
        self.assertEqual(store.finished, [('sent', 'email-request-1', None, False)])
        self.assertEqual(render.call_args.args[1]['values'], {'code': '482193'})
        (payload, _, _, options), = sender.calls
        self.assertEqual((payload['to'], options['per_message']), (['meera@example.test'], True))
        # Practice mode sends it to the practice address instead.
        _, store, _ = self.run_lane(self.email_row(keys), keys=keys, sender=Sender(), mode=practice())
        self.assertEqual(store.finished[0][0], 'sent')
        self.assertTrue(store.finished[0][3])

    def test_only_the_lookup_code_may_email_the_visitor(self):
        keys = code_keys()
        for job in (code_row(keys, channel='email', destination='meera@example.test'),
                    self.email_row(keys, recipient='her'), self.email_row(keys, subject='booking'),
                    self.email_row(keys, language='fr')):
            _, store, _ = self.run_lane(job, keys=keys, sender=Sender())
            self.assertEqual(store.finished, [('failed', None, 'message_job_invalid', False)])
        _, store, _ = self.run_lane(self.email_row(keys), keys=None, sender=Sender())
        self.assertEqual(store.finished, [('failed', None, 'message_values_unavailable', False)])
        _, store, _ = self.run_lane(self.email_row(keys), keys=keys, sender=None)
        self.assertEqual(store.finished, [('retry', None, 'mail_connection_unavailable', False)])


if __name__ == '__main__':
    unittest.main()
