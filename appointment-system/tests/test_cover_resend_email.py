"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `resend_email.ResendSender`'s edges.

What `test_mail_contracts` and `test_mail_failure_boundaries` leave: a sender is never built from a value that is not
a Resend key, and is built from the host's declared mail connection with its active key; a binding that is not this
sender's (another shape, account or event account) never reaches the provider; a practice route that makes the frozen
email too large is refused before sending; an answer that is too long, not JSON, of another content type or not an
object is never taken as a send. All requests go to `httpx.MockTransport`; no mail is sent.
"""
import json
from datetime import datetime, timezone
from unittest import TestCase
from uuid import uuid4

import httpx

from appointment_system.email_configuration import connection
from appointment_system.message_mode import MessageMode, PracticeRecipients
from appointment_system.resend_email import EmailFailure, ResendSender
from .test_mail_contracts import document, payload


class Sender(TestCase):
    def setUp(self):
        self.requests = []

    def sender(self, answer, **options):
        def handler(request):
            self.requests.append(request)
            return answer() if callable(answer) else answer
        declared = connection(json.dumps(document()))
        return ResendSender(declared.pinned('k2'), transport=httpx.MockTransport(handler), declared=declared, **options)

    def send(self, sender, **options):
        job = str(uuid4())
        return sender.send(payload(job), job, datetime.now(timezone.utc), **options)

    def failure(self, sender, **options):
        with self.assertRaises(EmailFailure) as caught:
            self.send(sender, **options)
        return caught.exception

    def test_only_a_resend_key_makes_a_sender(self):
        for value in (None, '', 're_short', 'sk_' + 'a' * 24, 're_' + 'a' * 15, 're_' + 'a' * 20 + ' '):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'incomplete'):
                ResendSender(value)

    def test_the_host_connection_gives_its_active_key(self):
        sender = ResendSender.from_environment({'BOOKING_EMAIL_CONNECTION': json.dumps(document())})
        self.assertEqual(sender.api_key, 're_' + 'b' * 24)
        self.assertEqual(sender.declared.account_id, 'synthetic-team')
        self.assertNotIn('re_', repr(sender))

    def test_a_binding_that_is_not_this_senders_never_reaches_the_provider(self):
        sender = self.sender(httpx.Response(200, json={'id': str(uuid4())}))
        job = str(uuid4())
        body = payload(job)
        good = sender.binding({'id': job}, body)
        for change in ({'extra': 'x'}, {'account_id': 'foreign-team'}, {'event_account_id': 'foreign-team'}):
            with self.subTest(change=change), self.assertRaises(EmailFailure) as caught:
                sender.send(body, job, datetime.now(timezone.utc), binding=good | change)
            self.assertEqual((caught.exception.code, caught.exception.definitely_rejected), ('email_payload_invalid', True))
        self.assertEqual(self.requests, [])

    def test_a_practice_route_that_makes_the_email_too_large_is_refused(self):
        inbox = 'practice.' + 'x' * 50 + '@example.test'
        mode = MessageMode('test', False, 'practice', PracticeRecipients(['+919800000001'], [inbox]), True)
        sender = self.sender(httpx.Response(200, json={'id': str(uuid4())}), mode=mode, every_email=True)
        job = str(uuid4())
        body = payload(job)
        raw = len(json.dumps(body, sort_keys=True, separators=(',', ':')).encode())
        body['html'] += 'x' * (16384 - raw)
        with self.assertRaises(EmailFailure) as caught:
            sender.send(body, job, datetime.now(timezone.utc))
        self.assertEqual(caught.exception.code, 'email_payload_invalid')
        self.assertEqual(self.requests, [])
        body['html'] = body['html'][:-len(inbox)]
        provider = sender.send(body, job, datetime.now(timezone.utc))
        self.assertEqual(json.loads(self.requests[0].content)['to'], [inbox])
        self.assertEqual(len(provider), 36)

    def test_an_answer_that_is_not_a_plain_json_object_is_never_a_send(self):
        cases = ((httpx.Response(200, content=b'{"id":"' + b'a' * 16400 + b'"}', headers={'content-type': 'application/json'}),
                  'email_send_unconfirmed'),
                 (httpx.Response(200, content=b'{"id":"x"}', headers={'content-type': 'text/plain'}), 'email_send_unconfirmed'),
                 (httpx.Response(200, json=[{'id': str(uuid4())}]), 'email_send_unconfirmed'),
                 (httpx.Response(422, content=b'not json', headers={'content-type': 'text/plain'}), 'email_payload_rejected'),
                 (httpx.Response(503, content=b'\xff\xfe', headers={'content-type': 'text/plain'}), 'email_send_unconfirmed'))
        for answer, code in cases:
            with self.subTest(status=answer.status_code, code=code):
                self.assertEqual(self.failure(self.sender(answer)).code, code)
        self.assertEqual(len(self.requests), len(cases))
