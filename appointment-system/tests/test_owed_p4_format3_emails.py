"""Tests owed by P4 F1, F2 and O2 (A5, A6) for format 3 emails (chunk 03, lane T2). No database, no provider.

F1: `render_format3_message` / `render_format3_contact` per kind x role: the destination check per role, the reply-to
only to the visitor, the agency copy without birth details, no "Doctor"/"clinic" added by the engine, a missing
`state` refused (`email_message_invalid`), no pack -> `message_pack_missing`. F2: `resend_email`'s per-message path:
`reply_to` only when frozen and equal; one or two `.ics` attachments (base64, at most 16 KiB, METHOD matching the
content type); the 256 KiB bound; the mode hook (checked on the frozen payload, `to` replaced, checked again);
version 1/2's path still refusing attachments and any other reply-to; `resend_attachments`. O2: A5 a per-message send
without a mode refuses `message_mode_missing`, `every_email` routes the other emails too; A6 her event's guest follows
the mode, and the `booking_records` lane hands the mode to `run_google_delivery_once`. The clauses that compare
versions 1/2 byte for byte wait for the survey (lane notes).
"""
import base64
from datetime import datetime, timezone
import json
import unittest
from unittest import mock
from uuid import uuid4

import httpx

from appointment_system import email_messages as em, contact_messages as cm, message_pack as mp
from appointment_system.calendar_file import CalendarEvent, attachment
from appointment_system.email_events import SENDER
from appointment_system.mail_identity import tags_for
from appointment_system.message_mode import MessageMode, PracticeRecipients
from appointment_system.provider_meeting import ProviderMeeting
from appointment_system.resend_email import REPLY_TO, EmailFailure, ResendSender, resend_attachments
from . import fixtures
from . import owed_message_pack as packs
from .owed_facts import NUMBER, booking, facts, interest_facts

HER = 'asha-notices@example.test'
AGENCY = fixtures.installation()['owners']['agency_email']


def declared():
    return dict(fixtures.installation(), resource_notifications={'asha': HER})


def email_job(kind='booking_ack', role='customer', pack_kind='booking', state='online', destination=None, **payload):
    data = facts(reply_to='asha@example.test')
    data.update(pack_kind=pack_kind, state=state, language='en')
    data.update(payload)
    destination = destination or {'customer': 'visitor@example.test', 'resource': HER, 'agency': AGENCY}.get(role, REPLY_TO)
    return {'id': str(uuid4()), 'kind': kind, 'recipient_role': role, 'destination': destination, 'payload': data}


class Render(unittest.TestCase):
    def setUp(self):
        self.pack = mp.parse(packs.build())
        patcher = mock.patch('appointment_system.email_messages.installation', side_effect=declared)
        patcher.start()
        self.addCleanup(patcher.stop)

    def failure(self, job, pack='default'):
        with self.assertRaises(EmailFailure) as caught:
            em.render_format3_message(job, self.pack if pack == 'default' else pack)
        self.assertTrue(caught.exception.definitely_rejected)
        return caught.exception.code

    def test_the_visitor_s_confirmation(self):
        job = email_job(state='online')
        payload = em.render_format3_message(job, self.pack)
        self.assertEqual(set(payload), {'from', 'to', 'subject', 'text', 'html', 'tags', 'reply_to', 'attachments'})
        self.assertEqual((payload['from'], payload['to'], payload['reply_to']), (SENDER, ['visitor@example.test'], 'asha@example.test'))
        self.assertEqual(payload['tags'], tags_for(job['id'], 1))
        self.assertEqual([a['filename'] for a in payload['attachments']], ['booking-' + NUMBER + '.ics'])
        self.assertEqual(set(payload['attachments'][0]), {'filename', 'content', 'content_type'})

    def test_her_notice_and_the_agency_copy(self):
        hers = em.render_format3_message(email_job('booking_ack', 'resource', 'bookingTeacher', 'birth+online'), self.pack)
        self.assertNotIn('reply_to', hers)
        self.assertNotIn('attachments', hers)
        self.assertIn('Birth: 12 April 1990', hers['text'])
        agency = em.render_format3_message(email_job('booking_ack', 'agency', 'bookingTeacher', 'birth+online'), self.pack)
        self.assertEqual(agency['to'], [AGENCY])
        self.assertNotIn('reply_to', agency)
        for words in ('12 April 1990', 'Synthetic town', 'Birth'):
            self.assertNotIn(words, agency['text'] + agency['html'])
        for payload in (hers, agency):
            for word in ('Doctor', 'doctor', 'clinic', 'Clinic'):
                self.assertNotIn(word, payload['text'] + payload['html'] + payload['subject'])

    def test_the_kinds_each_role_may_carry(self):
        self.assertEqual(em.render_format3_message(email_job('booking_cancelled', 'customer', 'cancelled', 'online'),
                                                   self.pack)['attachments'][0]['content_type'],
                         'text/calendar; charset=utf-8; method=CANCEL')
        moved = email_job('booking_ack', 'customer', 'moved', 'online', change_kind='rescheduled',
                          previous={'starts_at': '2026-12-16T08:30:00+00:00', 'ends_at': '2026-12-16T09:15:00+00:00'})
        self.assertEqual(len(em.render_format3_message(moved, self.pack)['attachments']), 2)
        refused = [email_job(pack_kind='cancelled'), email_job('booking_ack', 'customer', 'moved', 'online'),
                   email_job('booking_ack', 'customer', 'booking', 'online', change_kind='rescheduled'),
                   email_job('payment_review', 'customer', 'paymentReview', '-'), email_job('booking_ack', 'client'),
                   email_job('receipt_copy', 'customer')]
        for job in refused:
            self.assertEqual(self.failure(job), 'email_message_invalid', (job['kind'], job['recipient_role']))

    def test_the_destination_per_role(self):
        for job in (email_job(destination='other@example.test'),
                    email_job('booking_ack', 'resource', 'bookingTeacher', 'nobirth+online', destination='other@example.test'),
                    email_job('booking_ack', 'agency', 'bookingTeacher', 'nobirth+online', destination=HER),
                    email_job(booking=booking(email=None)),
                    email_job('booking_ack', 'resource', 'bookingTeacher', 'nobirth+online',
                              booking=booking(resource_id='madhu'))):
            self.assertEqual(self.failure(job), 'email_message_invalid')

    def test_a_missing_state_another_version_or_reply_and_no_pack(self):
        job = email_job()
        del job['payload']['state']
        self.assertEqual(self.failure(job), 'email_message_invalid')
        self.assertEqual(self.failure(email_job(state='online+self')), 'email_message_invalid')
        old = booking()
        old['service_snapshot']['settings_version'] = 2
        self.assertEqual(self.failure(email_job(booking=old)), 'email_message_invalid')
        # The visitor's reply-to is the one frozen with the job (SQL froze her published email, O4); a template that
        # replies to her with nothing frozen is refused.
        self.assertEqual(em.render_format3_message(email_job(reply_to='someone@example.test'), self.pack)['reply_to'],
                         'someone@example.test')
        self.assertEqual(self.failure(email_job(reply_to='')), 'email_message_invalid')
        self.assertEqual(self.failure(email_job(), pack=None), 'message_pack_missing')
        self.assertEqual(self.failure(email_job(state='birth+online')), 'email_message_invalid')  # not a state of `booking`
        self.assertEqual(self.failure(email_job('payment_review', 'resource', 'paymentReview', '-')),
                         'message_pack_missing')  # `{ref}` with no review to fill it
        self.assertEqual(self.failure(dict(email_job(), id='x')), 'email_message_invalid')
        self.assertEqual(em.expected_reply(email_job()), 'asha@example.test')
        self.assertIsNone(em.expected_reply(email_job('booking_ack', 'resource', 'bookingTeacher')))


class Contact(unittest.TestCase):
    def setUp(self):
        self.pack = mp.parse(packs.build())

    def job(self, kind='acknowledgement', destination='learner@example.test', **payload):
        data = interest_facts(pack_kind=cm.FORMAT_3_CONTACT[kind], state='course', language='en')
        data.update(payload)
        return {'id': str(uuid4()), 'kind': kind, 'destination': destination, 'payload': data}

    def render(self, job, pack='default'):
        with mock.patch('appointment_system.configuration.installation', side_effect=declared):
            return cm.render_format3_contact(job, self.pack if pack == 'default' else pack)

    def test_the_visitor_s_thanks_and_her_notice(self):
        thanks = self.render(self.job())
        self.assertEqual((thanks['to'], thanks['reply_to']), (['learner@example.test'], 'asha@example.test'))
        notice = self.render(self.job('teacher_notice', HER))
        self.assertNotIn('reply_to', notice)
        self.assertIn('Synthetic Learner asked about a course.', notice['text'])
        self.assertTrue(cm.format_3_interest(self.job()['payload']))
        self.assertIsNone(cm.contact_reply(self.job('teacher_notice', HER)))

    def test_refusals(self):
        for job in (self.job(destination='other@example.test'), self.job('teacher_notice', 'other@example.test'),
                    self.job(pack_kind='enqTeacher'), self.job(state='nocourse+course'), dict(self.job(), kind='verification'),
                    self.job(reply_to=''), self.job('teacher_notice', HER, interest=dict(interest_facts()['interest'], teacher_id='madhu'))):
            with self.assertRaises(EmailFailure) as caught:
                self.render(job)
            self.assertEqual(caught.exception.code, 'email_message_invalid')
        with self.assertRaises(EmailFailure) as caught:
            self.render(self.job(), pack=None)
        self.assertEqual(caught.exception.code, 'message_pack_missing')


def calendar(method='PUBLISH', sequence=0, name=None):
    event = CalendarEvent(method=method, uid=NUMBER + '@practice.example.test', organizer='booking@example.test',
                          organizer_name='Example Practice', starts_at=datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc),
                          ends_at=datetime(2026, 12, 17, 4, 45, tzinfo=timezone.utc),
                          stamp=datetime(2026, 12, 10, tzinfo=timezone.utc), summary='Consultation', description='Booking',
                          alarm='Soon', sequence=sequence, site_host='practice.example.test')
    return resend_attachments([attachment(name or 'booking-' + NUMBER + '.ics', event)])[0]


class Sending(unittest.TestCase):
    def setUp(self):
        self.requests = []

        def handler(request):
            self.requests.append(request)
            return httpx.Response(200, json={'id': str(uuid4())})
        self.transport = httpx.MockTransport(handler)

    def sender(self, mode='practice', every_email=False):
        modes = {'practice': MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'], ['listed@example.test',
                                                                                                          'visitor@example.test']), True),
                 'unlisted': MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'], ['listed@example.test']), True),
                 'refusing': MessageMode('production', False, None, None, False), None: None}
        return ResendSender('re_' + 'a' * 20, transport=self.transport, mode=modes[mode], every_email=every_email)

    def payload(self, job, *, reply='asha@example.test', attachments=None, to='visitor@example.test', **changes):
        value = {'from': SENDER, 'to': [to], 'subject': 'Your booking', 'text': 'Text', 'html': '<p>Text</p>',
                 'tags': tags_for(job, 1)}
        if reply is not None:
            value['reply_to'] = reply
        if attachments is not None:
            value['attachments'] = attachments
        value.update(changes)
        return value

    def send(self, payload, job, *, expected, sender=None, per_message=True):
        sender = sender or self.sender()
        return sender.send(payload, job, datetime.now(timezone.utc), expected_reply_to=expected, per_message=per_message)

    def code(self, *arguments, **options):
        with self.assertRaises(EmailFailure) as caught:
            self.send(*arguments, **options)
        return caught.exception.code

    def test_a_per_message_send(self):
        job = str(uuid4())
        self.send(self.payload(job, attachments=[calendar()]), job, expected='asha@example.test')
        request, = self.requests
        body = json.loads(request.content)
        self.assertEqual((body['to'], body['reply_to'], body['attachments'][0]['filename']),
                         (['visitor@example.test'], 'asha@example.test', 'booking-' + NUMBER + '.ics'))
        self.assertTrue(request.headers['idempotency-key'].endswith('/' + job + '/v1'))

    def test_reply_to_only_when_frozen_and_equal(self):
        job = str(uuid4())
        self.send(self.payload(job, reply=None), job, expected=None)
        self.assertNotIn('reply_to', json.loads(self.requests[-1].content))
        for payload, expected in ((self.payload(job), None), (self.payload(job, reply=None), 'asha@example.test'),
                                  (self.payload(job, reply='other@example.test'), 'asha@example.test'),
                                  (self.payload(job, reply='not an address'), 'not an address')):
            self.assertEqual(self.code(payload, job, expected=expected), 'email_payload_invalid')

    def test_the_attachments(self):
        job = str(uuid4())
        two = [calendar(), calendar('CANCEL', 1, 'booking-' + NUMBER + '-earlier-time.ics')]
        self.send(self.payload(job, attachments=two), job, expected='asha@example.test')
        good = calendar()
        big = dict(good, content=base64.b64encode(b'BEGIN:VCALENDAR\r\nMETHOD:PUBLISH\r\n' + b'x' * 16384 +
                                                  b'END:VCALENDAR\r\n').decode())
        refused = [[], [good, good], two + [calendar('CANCEL', 1, 'booking-' + NUMBER + '-earlier-event.ics')],
                   [dict(good, filename='invite.ics')], [dict(good, content_type='text/calendar; method=PUBLISH')],
                   [dict(good, content_type='text/calendar; charset=utf-8; method=CANCEL')],  # the file says PUBLISH
                   [dict(good, content='not base64!')], [dict(good, content=base64.b64encode(b'hello').decode())],
                   [big], [dict(good, extra=1)], 'file']
        for attachments in refused:
            self.assertEqual(self.code(self.payload(job, attachments=attachments), job, expected='asha@example.test'),
                             'email_payload_invalid', str(attachments)[:60])
        self.assertEqual(resend_attachments([{'filename': 'f', 'content_b64': 'Y', 'content_type': 't'}]),
                         [{'filename': 'f', 'content': 'Y', 'content_type': 't'}])

    def test_the_256_kib_bound(self):
        job = str(uuid4())
        self.send(self.payload(job, html='x' * 250000), job, expected='asha@example.test')
        self.assertEqual(self.code(self.payload(job, html='x' * 262144), job, expected='asha@example.test'), 'email_payload_invalid')

    def test_the_mode_hook(self):
        job = str(uuid4())
        self.send(self.payload(job), job, expected='asha@example.test')  # listed: kept
        self.assertEqual(json.loads(self.requests[-1].content)['to'], ['visitor@example.test'])
        self.send(self.payload(job), job, expected='asha@example.test', sender=self.sender('unlisted'))
        self.assertEqual(json.loads(self.requests[-1].content)['to'], ['listed@example.test'])  # the list's first
        count = len(self.requests)
        self.assertEqual(self.code(self.payload(job), job, expected='asha@example.test', sender=self.sender('refusing')),
                         'message_mode_missing')
        # The frozen payload is checked first: a broken destination is refused, not redirected.
        self.assertEqual(self.code(self.payload(job, to='not an address'), job, expected='asha@example.test',
                                   sender=self.sender('unlisted')), 'email_payload_invalid')
        self.assertEqual(len(self.requests), count)

    def test_a5_a_per_message_send_without_a_mode_is_refused(self):
        job = str(uuid4())
        self.assertEqual(self.code(self.payload(job), job, expected='asha@example.test', sender=self.sender(None)),
                         'message_mode_missing')
        self.assertEqual(self.requests, [])

    def test_the_version_1_and_2_path_refuses_attachments_and_any_other_reply_to(self):
        job = str(uuid4())
        legacy = self.payload(job, reply=REPLY_TO)
        self.send(legacy, job, expected=REPLY_TO, per_message=False, sender=self.sender(None))
        self.assertEqual(json.loads(self.requests[-1].content)['to'], ['visitor@example.test'])  # no mode: unchanged
        for payload, expected in ((self.payload(job, reply=REPLY_TO, attachments=[calendar()]), REPLY_TO),
                                  (self.payload(job, reply='asha@example.test'), 'asha@example.test'),
                                  (self.payload(job, reply=None), None)):
            self.assertEqual(self.code(payload, job, expected=expected, per_message=False, sender=self.sender(None)),
                             'email_payload_invalid')
        self.assertEqual(self.code(legacy, job, expected=REPLY_TO, per_message='yes'), 'email_payload_invalid')
        # With the mode, a version 1/2 email follows it only when every_email is set (a format 3 bootstrap).
        self.send(legacy, job, expected=REPLY_TO, per_message=False, sender=self.sender('unlisted'))
        self.assertEqual(json.loads(self.requests[-1].content)['to'], ['visitor@example.test'])
        self.send(legacy, job, expected=REPLY_TO, per_message=False, sender=self.sender('unlisted', every_email=True))
        self.assertEqual(json.loads(self.requests[-1].content)['to'], ['listed@example.test'])


class Guest(unittest.TestCase):
    """A6: her Google event's guest follows the message mode."""

    def meeting(self, mode):
        item = ProviderMeeting.__new__(ProviderMeeting)
        item.mode, item.owner = mode, 'asha@example.test'
        return item

    def test_the_guest_per_mode(self):
        live = MessageMode('production', False, 'live', None, False)
        listed = MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'],
                                                                          ['first@example.test', 'visitor@example.test']), True)
        unlisted = MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'], ['first@example.test']), True)
        refusing = MessageMode('production', False, None, None, False)
        visitor = {'email': 'Visitor@example.test'}
        self.assertEqual(self.meeting(live).guests(visitor), [{'email': 'Visitor@example.test'}])
        self.assertEqual(self.meeting(listed).guests(visitor), [{'email': 'Visitor@example.test'}])
        self.assertEqual(self.meeting(unlisted).guests(visitor), [{'email': 'first@example.test'}])
        self.assertEqual(self.meeting(refusing).guests(visitor), [])
        self.assertEqual(self.meeting(MessageMode('test', False, 'practice', None, True)).guests(visitor), [])
        self.assertEqual(self.meeting(unlisted).guests({'email': None}), [])
        # Her own address is never her guest, even when the mode routes to it.
        self.assertEqual(self.meeting(MessageMode('test', False, 'practice', PracticeRecipients(
            ['+919876543210'], ['asha@example.test']), True)).guests(visitor), [])

    def test_the_booking_records_lane_hands_over_the_mode(self):
        from appointment_system import recovery_contract
        lanes = mock.Mock(mode='the-mode')
        with mock.patch('appointment_system.sheet_projection.run_projection_once', return_value=None), \
                mock.patch('appointment_system.google_delivery.run_google_delivery_once', return_value={'processed': 0}) as run:
            recovery_contract.operation('store', 'booking_records', 'calendar_asha', sender=None, code_keys=None,
                                        contact_keys=None, google='google', accounts=None, publisher=None, messages=lanes)
            recovery_contract.operation('store', 'booking_records', 'calendar_asha', sender=None, code_keys=None,
                                        contact_keys=None, google='google', accounts=None, publisher=None, messages=None)
        self.assertEqual([c.kwargs['message_mode'] for c in run.call_args_list], ['the-mode', None])

    def test_google_delivery_gives_her_meeting_the_mode(self):
        from appointment_system import google_delivery
        store = mock.Mock()
        store.claim_google_delivery.return_value = {'id': 'job', 'kind': 'booking_calendar', 'recipient_role': 'calendar',
                                                    'attempts': 0, 'payload': {'format': 3, 'service_snapshot': {}}}
        store.finish_google_delivery.return_value = True
        services = mock.Mock(resources=object(), message_mode='services-mode')
        for given, expected in (('given-mode', 'given-mode'), (None, 'services-mode')):
            with mock.patch.object(google_delivery, 'format_3', return_value=True), \
                    mock.patch.object(google_delivery, 'meeting_resource', return_value='calendar_asha'), \
                    mock.patch.object(google_delivery, 'refresh_resource_connection', return_value='access'), \
                    mock.patch.object(google_delivery, 'meeting_pack', return_value=None), \
                    mock.patch.object(google_delivery, 'ProviderMeeting') as made:
                made.return_value.ensure_meeting.return_value = {'state': 'waiting', 'event_id': 'e', 'meet_url': None}
                google_delivery.run_google_delivery_once(store, services, message_mode=given)
            self.assertEqual(made.call_args.kwargs['mode'], expected)


if __name__ == '__main__':
    unittest.main()
