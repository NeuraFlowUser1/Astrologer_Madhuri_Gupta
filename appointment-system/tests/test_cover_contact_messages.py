"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `contact_messages.py`'s format 3 interest messages.

What `test_contact_protection` leaves: a format 3 course interest's sealed message opens only with the reply-to
frozen with its job (her published email on the visitor's thank-you, none on the teacher's notice), present exactly
when there is one; a message the pack says cannot be made is refused with the pack's own reason, never retried.
"""
import unittest
from unittest import mock
from uuid import uuid4

from appointment_system import contact_messages as messages, message_pack
from appointment_system.email_delivery import EmailFailure
from .test_contact_protection import keys

VISITOR, HER = 'visitor@example.test', 'her.inbox@example.test'


def job(kind='acknowledgement', reply_to=HER):
    payload = {'format': 3, 'pack_kind': messages.FORMAT_3_CONTACT[kind], 'reply_to': reply_to,
               'interest': {'email': VISITOR, 'teacher_id': 'asha'}, 'language': 'en', 'state': 'sent'}
    return {'id': str(uuid4()), 'kind': kind, 'destination': VISITOR, 'payload': payload}


class Snapshot(unittest.TestCase):
    def sealed(self, saved_job, payload):
        protection = keys()
        encrypted, digest = messages.seal_message(protection, saved_job, payload)
        return protection, saved_job | {'message_ciphertext': encrypted, 'message_digest': digest, 'message_format': 'v1'}

    def test_the_thank_you_opens_only_with_her_frozen_reply_to(self):
        saved = job()
        self.assertTrue(messages.format_3_interest(saved['payload']))
        payload = {'to': [VISITOR], 'reply_to': HER, 'subject': 'Thank you', 'text': 'saved'}
        protection, sealed = self.sealed(saved, payload)
        self.assertEqual(messages.open_message(protection, sealed), payload)
        for changed in ({'to': [VISITOR], 'reply_to': 'other@example.test', 'text': 'saved'},
                        {'to': [VISITOR], 'text': 'saved'}, {'to': [VISITOR], 'reply_to': None, 'text': 'saved'}):
            protection, sealed = self.sealed(saved, changed)
            with self.subTest(changed=changed), self.assertRaises(EmailFailure) as caught:
                messages.open_message(protection, sealed)
            self.assertEqual((caught.exception.code, caught.exception.definitely_rejected), ('email_snapshot_conflict', True))

    def test_the_teachers_notice_opens_only_without_a_reply_to(self):
        saved = job('teacher_notice') | {'destination': 'teacher@example.test'}
        payload = {'to': ['teacher@example.test'], 'subject': 'New interest', 'text': 'saved'}
        protection, sealed = self.sealed(saved, payload)
        self.assertEqual(messages.open_message(protection, sealed), payload)
        for reply in (None, HER):
            protection, sealed = self.sealed(saved, payload | {'reply_to': reply})
            with self.subTest(reply=reply), self.assertRaises(EmailFailure) as caught:
                messages.open_message(protection, sealed)
            self.assertEqual(caught.exception.code, 'email_snapshot_conflict')


class NotSendable(unittest.TestCase):
    def test_a_message_the_pack_cannot_make_is_refused_with_its_reason(self):
        for reason in ('template_unregistered', 'cell_off', 'something_else'):
            with self.subTest(reason=reason), \
                    mock.patch.object(message_pack, 'state_from_key', side_effect=message_pack.NotSendable(reason)), \
                    self.assertRaises(EmailFailure) as caught:
                messages.render_format3_contact(job(), mock.Mock())
            expected = reason if reason in message_pack.REASONS else 'message_pack_missing'
            self.assertEqual((caught.exception.code, caught.exception.definitely_rejected), (expected, True))
            self.assertIsNone(caught.exception.__cause__)


if __name__ == '__main__':
    unittest.main()
