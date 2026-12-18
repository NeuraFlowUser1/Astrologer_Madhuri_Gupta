"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `contact_delivery.run_contact_email_once` without a database.

The enquiry mail lane with the store and the sender as strict stand-ins and the real message protection: a job
already sealed is sent from its own sealed copy; a new job is rendered, sealed and handed to the store before the
provider is called, and what is sent is the store's committed copy, never a fresh render; a job the store will not
begin is deferred with no send; a format 3 interest is rendered from its frozen pack and sent with its own frozen
reply-to (and an unreadable pack is refused for good, with no send); a passed deadline is never sent, except a
first-try quota wait; a sender's failure is recorded with its code, its rejection and its attention.
"""
from datetime import datetime, timedelta, timezone
import unittest
from unittest import mock
from uuid import uuid4

from appointment_system import contact_delivery as delivery, message_pack
from appointment_system.contact_messages import REPLY_TO, seal_message
from appointment_system.email_delivery import EmailFailure
from .test_contact_protection import keys

VISITOR, HER = 'visitor@example.test', 'her.inbox@example.test'
NOW = datetime.now(timezone.utc)


class Store:
    """The enquiry queue: answers set per test; every call recorded in order."""

    def __init__(self, job, begun=True, keys_=None):
        self.job, self.begun, self.calls, self.keys = job, begun, [], keys_

    def expire_enquiry_codes(self):
        self.calls.append('expire')

    def claim_enquiry_delivery(self, lane):
        self.calls.append(('claim', lane))
        return self.job

    def mail_acceptance(self, lane, job):
        self.calls.append('acceptance')
        return None

    def begin_enquiry_send(self, job, encrypted, digest, *, binding):
        self.calls.append(('begin', encrypted, digest, binding))
        if self.begun is None:
            return None
        return {'id': job['id'], 'kind': job['kind'], 'destination': job['destination'], 'message_ciphertext': encrypted,
                'message_digest': digest, 'message_format': 'v1', 'first_attempt_at': NOW.isoformat(),
                'deadline_at': (NOW + timedelta(hours=1)).isoformat()} | (self.begun if isinstance(self.begun, dict) else {})

    def finish_enquiry_delivery(self, job, provider, error, attention, delay, *, rejected):
        self.calls.append(('finish', provider, error, attention, rejected))
        return True


class Sender:
    def __init__(self, answer='provider-id-1'):
        self.answer, self.sent = answer, []

    def binding(self, job, payload):
        return {'identity': 'synthetic'}

    def send(self, payload, job_id, first_attempt_at, *, expected_reply_to, binding, per_message=False):
        self.sent.append((payload, job_id, expected_reply_to, per_message))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def plain_job(**changes):
    return {'id': str(uuid4()), 'kind': 'acknowledgement', 'destination': VISITOR, 'attempts': 1,
            'payload': {'email': VISITOR}} | changes


def interest_job(kind='acknowledgement'):
    payload = {'format': 3, 'pack_kind': 'enqAck' if kind == 'acknowledgement' else 'enqTeacher', 'reply_to': HER,
               'interest': {'email': VISITOR}, 'language': 'en', 'state': 'sent'}
    return {'id': str(uuid4()), 'kind': kind, 'destination': VISITOR, 'attempts': 1, 'payload': payload}


class Sealed(unittest.TestCase):
    def test_a_sealed_job_is_sent_from_its_own_copy(self):
        protection = keys()
        job = plain_job()
        saved = {'to': [VISITOR], 'reply_to': REPLY_TO, 'subject': 'Thank you', 'text': 'saved'}
        encrypted, digest = seal_message(protection, job, saved)
        job |= {'message_ciphertext': encrypted, 'message_digest': digest, 'message_format': 'v1'}
        store, sender = Store(job), Sender()
        self.assertEqual(delivery.run_contact_email_once(store, sender, protection), {'processed': 1, 'retry': False})
        self.assertEqual(sender.sent, [(saved, job['id'], REPLY_TO, False)])
        self.assertEqual(store.calls[-1], ('finish', 'provider-id-1', None, False, False))
        self.assertEqual(store.calls[3][1:3], (encrypted, digest), 'the stored copy is handed back as it was')

    def test_a_new_job_is_rendered_sealed_and_begun_before_the_provider_and_the_committed_copy_is_sent(self):
        protection = keys()
        job = plain_job()
        rendered = {'to': [VISITOR], 'reply_to': REPLY_TO, 'subject': 'Thank you', 'text': 'fresh'}
        with mock.patch.object(delivery, 'render_contact_message', return_value=rendered) as render:
            store, sender = Store(job), Sender()
            self.assertEqual(delivery.run_contact_email_once(store, sender, protection, kind='notification'),
                             {'processed': 1, 'retry': False})
        render.assert_called_once()
        self.assertEqual(store.calls[1], ('claim', 'notification'))
        self.assertEqual([c if isinstance(c, str) else c[0] for c in store.calls],
                         ['expire', 'claim', 'acceptance', 'begin', 'finish'])
        self.assertEqual(sender.sent[0][0], rendered)

    def test_a_job_the_store_will_not_begin_is_deferred_with_no_send(self):
        with mock.patch.object(delivery, 'render_contact_message', return_value={'to': [VISITOR], 'reply_to': REPLY_TO}):
            store, sender = Store(plain_job(), begun=None), Sender()
            self.assertEqual(delivery.run_contact_email_once(store, sender, keys()), {'processed': 0, 'deferred': True})
        self.assertEqual(sender.sent, [])
        self.assertNotIn('finish', [c[0] for c in store.calls if isinstance(c, tuple)])


class Interest(unittest.TestCase):
    def test_a_format_3_interest_is_rendered_from_its_pack_and_sent_with_its_frozen_reply_to(self):
        rendered = {'to': [VISITOR], 'reply_to': HER, 'subject': 'Thank you', 'text': 'from the pack'}
        job = interest_job()
        with mock.patch.object(message_pack, 'pack_row', return_value='row') as row, \
                mock.patch.object(message_pack, 'from_store', return_value='pack') as pack, \
                mock.patch.object(delivery, 'render_format3_contact', return_value=rendered) as render:
            store, sender = Store(job), Sender()
            self.assertEqual(delivery.run_contact_email_once(store, sender, keys()), {'processed': 1, 'retry': False})
        row.assert_called_once_with(store, job['payload'])
        pack.assert_called_once_with('row')
        render.assert_called_once_with(job | {'template_version': 1}, 'pack')
        self.assertEqual(sender.sent, [(rendered, job['id'], HER, True)])

    def test_an_unreadable_pack_is_refused_for_good_with_no_send(self):
        with mock.patch.object(message_pack, 'pack_row', side_effect=message_pack.PackInvalid('pack')):
            store, sender = Store(interest_job()), Sender()
            self.assertEqual(delivery.run_contact_email_once(store, sender, keys()), {'processed': 1, 'retry': False})
        self.assertEqual(sender.sent, [])
        self.assertEqual(store.calls[-1], ('finish', None, 'email_message_invalid', True, True))


class Deadlines(unittest.TestCase):
    def run_with(self, begun, sender=None):
        rendered = {'to': [VISITOR], 'reply_to': REPLY_TO, 'subject': 'Thank you', 'text': 'fresh'}
        with mock.patch.object(delivery, 'render_contact_message', return_value=rendered):
            store, sender = Store(plain_job(), begun=begun), sender or Sender()
            answer = delivery.run_contact_email_once(store, sender, keys())
        return answer, store, sender

    def test_a_passed_deadline_is_never_sent(self):
        answer, store, sender = self.run_with({'deadline_at': (NOW - timedelta(seconds=1)).isoformat()})
        self.assertEqual(sender.sent, [])
        self.assertEqual(store.calls[-1], ('finish', None, 'email_deadline_passed', True, False))

    def test_only_a_first_try_quota_wait_is_sent_after_its_deadline(self):
        passed = (NOW - timedelta(seconds=1)).isoformat()
        for code in ('daily_quota_exceeded', 'monthly_quota_exceeded', 'provider_rate_limited'):
            with self.subTest(code=code):
                _, _, sender = self.run_with({'deadline_at': passed, 'last_error_code': code})
                self.assertEqual(len(sender.sent), 1)
        for begun in ({'deadline_at': passed, 'last_error_code': 'daily_quota_exceeded', 'prior_send_uncertain': True},
                      {'deadline_at': passed, 'last_error_code': 'provider_unavailable'}):
            with self.subTest(begun=begun):
                _, store, sender = self.run_with(begun)
                self.assertEqual(sender.sent, [])
                self.assertEqual(store.calls[-1][2], 'email_deadline_passed')

    def test_a_senders_failure_is_recorded_with_its_code_rejection_and_attention(self):
        for failure, attention in ((EmailFailure('email_payload_rejected', definitely_rejected=True), True),
                                   (EmailFailure('provider_unavailable'), False)):
            with self.subTest(code=failure.code):
                answer, store, _ = self.run_with(True, Sender(failure))
                self.assertEqual(answer, {'processed': 1, 'retry': False})
                self.assertEqual(store.calls[-1], ('finish', None, failure.code, attention, failure.definitely_rejected))


if __name__ == '__main__':
    unittest.main()
