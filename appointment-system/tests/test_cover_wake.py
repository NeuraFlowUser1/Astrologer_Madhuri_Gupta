"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `wake.py`'s answer checks.

The worker's wake answer is believed only when it is small, JSON and exactly `{application: <this project>,
queued: true}`; an oversized body or any other answer counts as not woken, so the caller keeps the work for the
rescue timer (the 15-minute check) and logs only the fixed warning.
"""
import base64
from unittest import TestCase
from unittest.mock import patch

import httpx

from appointment_system.configuration import project_id
from appointment_system.wake import WAKE_URL, WakePublisher

WAKE_KEY = base64.urlsafe_b64encode(b'W' * 32).decode()


class WakeAnswers(TestCase):
    def publish(self, response):
        sent = []

        def provider(request):
            sent.append(request)
            return response
        publisher = WakePublisher(WAKE_URL, WAKE_KEY, transport=httpx.MockTransport(provider))
        with patch('appointment_system.wake.sleep'), \
                self.assertLogs('appointment_system.wake', level='WARNING') as logs:
            result = publisher.publish()
        self.assertEqual(logs.output, ['WARNING:appointment_system.wake:appointment_wake_pending_rescue'])
        return result, sent

    def test_an_oversized_answer_is_not_believed(self):
        padding = 'x' * 1100
        result, sent = self.publish(httpx.Response(202, headers={'content-type': 'application/json'},
                                                   content=('{"application":"' + project_id() + '","queued":true,"pad":"'
                                                            + padding + '"}').encode()))
        self.assertIs(result, False)
        self.assertEqual(len(sent), 2, 'one retry, then left for the rescue timer')

    def test_any_other_answer_is_not_believed(self):
        for name, body in {'another project': {'application': 'another-project', 'queued': True},
                           'not queued': {'application': project_id(), 'queued': False},
                           'queued as text': {'application': project_id(), 'queued': 'true'},
                           'an extra member': {'application': project_id(), 'queued': True, 'note': 'x'},
                           'a list': [project_id(), True]}.items():
            with self.subTest(name=name):
                result, _ = self.publish(httpx.Response(202, json=body))
                self.assertIs(result, False)
