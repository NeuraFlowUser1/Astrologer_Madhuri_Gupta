"""Tests owed by P4 G3, G5 and O3 M1/M7 for the two message lanes and MSG91's reports (chunk 03, lane T2).

G3: every outcome per channel (`sent`, `delivery_unknown`, `failed`, `retry`, `not_sent`), the redirect per channel,
the row's own pack revision (`message_pack_at`; missing -> `message_pack_missing`), the code lane (`open_values`, a
wrong channel, unreadable values), the team email via Resend (`per_message`, `created_at` as the first attempt),
storage faults -> retry with nothing sent, bad row shapes; the reports parser (object or list, at most 20, SMS
numeric status, times with and without an offset, epoch, bad ids, a future time).
G5 and O3 M7: the report route (no value -> 503; a missing or wrong key -> 401; an authenticated odd or duplicate-key
body -> 200; over 128 KiB -> 413; a storage outage -> 503; the boundary's exemptions limited to this route).
No database and no provider: a recording store, connector and sender stand in.
"""
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system import message_delivery as md, message_pack as mp
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.keys import encode
from appointment_system.message_mode import MessageMode, PracticeRecipients
from appointment_system.msg91 import Msg91Failure, Msg91Webhook
from appointment_system.phone_code import DIGEST_KEYS, VALUES_KEYS, PhoneCodeSecrets
from appointment_system.resend_email import EmailFailure
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import canonical
from . import owed_message_pack as packs
from .owed_facts import MEET, NUMBER, booking, facts
from .test_application import PublicStore, Reader, environment

VISITOR, OWNER, LISTED = '+919876543212', '+919876543210', '+919876543211'
OWNER_EMAIL = 'owner@example.test'
KEYS = ['r' * 40, 'S' * 48]


def code_keys(digest_byte=7, values_byte=8):
    facts_ = installation()

    def ring(purpose, byte):
        return canonical({'version': 1, 'installation_id': facts_['installation_id'], 'environment': facts_['environment'],
                          'purpose': purpose, 'active': 'current', 'keys': {'current': encode(bytes([byte]) * 32)}})
    return PhoneCodeSecrets.from_environment({DIGEST_KEYS: ring('phone-code-digest', digest_byte),
                                              VALUES_KEYS: ring('message-values-encryption', values_byte)})


def practice():
    return MessageMode('test', False, 'practice', PracticeRecipients([OWNER, LISTED], [OWNER_EMAIL]), True)


def live():
    return MessageMode('production', False, 'live', None, False)


class Store:
    def __init__(self, job, *, pack=None, revision=1, pack_fault=None, saved=True):
        self.job, self.finished, self.reads, self.saved = job, [], [], saved
        built = pack if pack is not None else packs.build()
        self.row = {'revision': revision, 'digest': built['digest'], 'pack': built}
        self.pack_fault = pack_fault

    def claim_message_job(self, lane):
        self.lane = lane
        return self.job

    def message_pack_at(self, revision):
        self.reads.append(revision)
        if self.pack_fault is not None:
            raise self.pack_fault
        return self.row if revision == self.row['revision'] else None

    def finish_message_job(self, job, outcome, identifier, error, redirected):
        self.finished.append((outcome, identifier, error, redirected))
        return self.saved


class Connector:
    def __init__(self, channels=('whatsapp', 'sms'), failure=None):
        self.channels, self.failure, self.calls = channels, failure, []

    def declares(self, channel):
        return channel in self.channels

    def send_whatsapp(self, *arguments):
        self.calls.append(('whatsapp',) + arguments)
        if self.failure:
            raise self.failure
        return 'wa-request-1'

    def send_sms(self, *arguments):
        self.calls.append(('sms',) + arguments)
        if self.failure:
            raise self.failure
        return 'sms-request-1'


class Sender:
    def __init__(self, failure=None):
        self.failure, self.calls = failure, []

    def binding(self, record, payload):
        return ('binding', record['id'])

    def send(self, payload, job_id, first, **options):
        self.calls.append((payload, job_id, first, options))
        if self.failure:
            raise self.failure
        return 'email-request-1'


def row(kind='booking', channel='sms', state='online', *, recipient='visitor', language='en', destination=VISITOR,
        snapshot=None, **changes):
    value = {'id': str(uuid4()), 'lease_token': str(uuid4()), 'subject': 'booking', 'kind': kind, 'channel': channel,
             'recipient': recipient, 'language': language, 'state': state, 'destination': destination,
             'pack_revision': 1, 'template_keys': None, 'snapshot': facts() if snapshot is None else snapshot,
             'values_ciphertext': None, 'created_at': datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)}
    value.update(changes)
    return value


def team_row(**changes):
    snapshot = {'provider': None, 'booking_number': NUMBER, 'starts_at': '2026-12-18T04:00:00+00:00',
                'service_names': {'en': 'First consultation'}}
    value = row('teamNotice', 'email', 'meetwait', recipient='team', subject='team', destination='agency@example.test',
                snapshot=snapshot)
    value.update(changes)
    return value


def code_row(keys, *, challenge=None, code='482193', **changes):
    challenge = challenge or str(uuid4())
    sealed = keys.values.seal(challenge, code)
    value = row('code', 'sms', '-', subject='code', snapshot={'format': 3, 'challenge_id': challenge},
                event_key='challenge:' + challenge + ':1', values_ciphertext=sealed)
    value.update(changes)
    return value


class Lanes(unittest.TestCase):
    def setUp(self):
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)

    def run_lane(self, job, *, lane='messages', mode=None, connector=None, sender=None, keys=None, **store_options):
        store = Store(job, **store_options)
        lanes = md.MessageLanes(mode or live(), connector if connector is not None else Connector(), sender, keys)
        result = md.run_message_job_once(store, lane, lanes)
        return result, store, lanes

    def test_whatsapp_and_sms_sent_live(self):
        result, store, lanes = self.run_lane(row('booking', 'whatsapp', snapshot=facts(booking=booking(meet_url=MEET))))
        self.assertEqual(result, {'processed': 1, 'retry': False, 'attention': False})
        self.assertEqual(store.finished, [('sent', 'wa-request-1', None, False)])
        self.assertEqual(store.reads, [1])
        (_, name, language, to, header, body, buttons), = lanes.connector.calls
        self.assertTrue(name.startswith('booking_en_'))
        self.assertEqual((language, to, header, buttons), ('en', VISITOR, ['4827 1953'], ['abc-defg-hij']))
        self.assertEqual(body[0], 'Synthetic')
        result, store, lanes = self.run_lane(row('cancelled', 'sms', 'direct', language='hi'))
        self.assertEqual(store.finished, [('sent', 'sms-request-1', None, False)])
        (_, flow, to, values), = lanes.connector.calls
        self.assertTrue(flow.startswith('flow'))
        self.assertEqual((to, values[0]), (VISITOR, 'Synthetic'))

    def test_practice_redirects_per_channel(self):
        _, store, lanes = self.run_lane(row(), mode=practice())
        self.assertEqual(store.finished, [('sent', 'sms-request-1', None, True)])
        self.assertEqual(lanes.connector.calls[0][2], OWNER)
        _, store, lanes = self.run_lane(row(destination=LISTED), mode=practice())
        self.assertEqual((store.finished[0][3], lanes.connector.calls[0][2]), (False, LISTED))
        sender = Sender()
        _, store, _ = self.run_lane(team_row(), mode=practice(), sender=sender)
        self.assertEqual(store.finished, [('sent', 'email-request-1', None, True)])
        self.assertEqual(sender.calls[0][0]['to'], [OWNER_EMAIL])

    def test_the_team_email_through_resend(self):
        sender = Sender()
        job = team_row()
        _, store, _ = self.run_lane(job, sender=sender)
        payload, job_id, first, options = sender.calls[0]
        self.assertEqual((job_id, first), (job['id'], job['created_at']))
        self.assertEqual(options, {'binding': ('binding', job['id']), 'expected_reply_to': None, 'per_message': True})
        self.assertEqual(payload['to'], ['agency@example.test'])
        self.assertNotIn('reply_to', payload)
        self.assertNotIn('attachments', payload)
        self.assertEqual({t['name']: t['value'] for t in payload['tags']}['job_id'], job['id'])
        self.assertIn('still waits for its Meet', payload['text'])
        self.assertTrue(payload['from'].endswith('<booking@example.test>'))
        # No `created_at`: the first attempt is now.
        sender = Sender()
        before = datetime.now(timezone.utc)
        self.run_lane(team_row(created_at=None), sender=sender)
        self.assertGreaterEqual(sender.calls[0][2], before)

    def test_the_email_answers(self):
        cases = [(EmailFailure('email_retry_window_closed'), ('delivery_unknown', 'email_retry_window_closed', True)),
                 (EmailFailure('email_rejected', definitely_rejected=True), ('failed', 'email_rejected', True)),
                 (EmailFailure('email_provider_unavailable', retryable=True), ('retry', 'email_provider_unavailable', False))]
        for failure, (outcome, error, attention) in cases:
            result, store, _ = self.run_lane(team_row(), sender=Sender(failure))
            self.assertEqual(store.finished, [(outcome, None, error, False)])
            self.assertEqual((result['attention'], result['retry']), (attention, outcome == 'retry'))
        result, store, _ = self.run_lane(team_row(), sender=None)
        self.assertEqual(store.finished, [('retry', None, 'mail_connection_unavailable', False)])

    def test_every_msg91_answer(self):
        cases = [('message_provider_unavailable', ('retry', 'message_provider_unavailable', False)),
                 ('delivery_unknown', ('delivery_unknown', 'message_send_unconfirmed', True)),
                 ('message_credentials_rejected', ('failed', 'message_credentials_rejected', True)),
                 ('message_rejected', ('failed', 'message_rejected', True))]
        for code, (outcome, error, attention) in cases:
            for job in (row(), row('booking', 'whatsapp', snapshot=facts(booking=booking(meet_url=MEET)))):
                result, store, _ = self.run_lane(job, connector=Connector(failure=Msg91Failure(code)))
                self.assertEqual(store.finished, [(outcome, None, error, False)], (code, job['channel']))
                self.assertEqual(result['attention'], attention)
        _, store, _ = self.run_lane(row(), connector=Connector(failure=ValueError('refused before sending')))
        self.assertEqual(store.finished, [('failed', None, 'message_payload_invalid', False)])

    def test_not_connected(self):
        _, store, _ = self.run_lane(row(), connector=Connector(channels=('whatsapp',)))
        self.assertEqual(store.finished, [('not_sent', None, 'not_connected', False)])
        store = Store(row())
        md.run_message_job_once(store, 'messages', md.MessageLanes(live()))
        self.assertEqual(store.finished, [('not_sent', None, 'not_connected', False)])
        self.assertEqual(repr(md.MessageLanes(live(), Connector(), Sender(), code_keys())),
                         "MessageLanes(channels=('whatsapp', 'sms'), email=True)")
        self.assertEqual(repr(md.MessageLanes(live())), 'MessageLanes(channels=(), email=False)')

    def test_a_render_without_its_registered_name_is_not_sent(self):
        for channel, field_name in (('whatsapp', 'template_name'), ('sms', 'flow_id')):
            with mock.patch.object(md, '_render', return_value={field_name: None}):
                _, store, lanes = self.run_lane(row(channel=channel))
            self.assertEqual(store.finished, [('not_sent', None, 'template_unregistered', False)])
            self.assertEqual(lanes.connector.calls, [])

    def test_the_mode_and_the_destination(self):
        missing = MessageMode('production', False, None, None, False)
        empty = MessageMode('test', False, 'practice', None, True)
        for job, mode, error in ((row(), missing, 'message_mode_missing'), (team_row(), missing, 'message_mode_missing'),
                                 (row(), empty, 'practice_recipients_missing'), (row(destination=None), live(), 'no_destination'),
                                 (row(destination=''), live(), 'no_destination'),
                                 (row(destination='+91 98765 43212'), live(), 'no_destination')):
            sender = Sender()
            result, store, lanes = self.run_lane(job, mode=mode, sender=sender)
            self.assertEqual(store.finished, [('not_sent', None, error, False)], error)
            self.assertEqual((lanes.connector.calls, sender.calls, store.reads), ([], [], []))
            self.assertEqual(result, {'processed': 1, 'retry': False, 'attention': False})

    def test_the_row_s_own_pack_revision(self):
        for revision in (None, 0, '1', True):
            _, store, _ = self.run_lane(row(pack_revision=revision))
            self.assertEqual(store.finished, [('not_sent', None, 'message_pack_missing', False)], revision)
        _, store, _ = self.run_lane(row(pack_revision=2))  # a revision the store no longer has
        self.assertEqual((store.reads, store.finished), ([2], [('not_sent', None, 'message_pack_missing', False)]))
        _, store, lanes = self.run_lane(row(), pack_fault=StorageUnavailable())
        self.assertEqual(store.finished, [('retry', None, 'message_storage_unavailable', False)])
        self.assertEqual(lanes.connector.calls, [])
        broken = packs.build()
        broken['digest'] = '0' * 64
        _, store, _ = self.run_lane(row(), pack=broken)
        self.assertEqual(store.finished, [('failed', None, 'message_pack_invalid', False)])
        with mock.patch('appointment_system.message_pack.from_store', return_value=None):
            _, store, _ = self.run_lane(row())
        self.assertEqual(store.finished, [('not_sent', None, 'message_pack_missing', False)])
        with mock.patch('appointment_system.message_pack.from_store', side_effect=mp.NotSendable('daily_limit')):
            _, store, _ = self.run_lane(row())
        self.assertEqual(store.finished, [('not_sent', None, 'daily_limit', False)])

    def test_a_row_queued_under_an_earlier_revision_reads_that_revision(self):
        # O3 M1's message side: the pack is read at the row's revision, never the current one.
        store = Store(row(pack_revision=3), revision=3)
        md.run_message_job_once(store, 'messages', md.MessageLanes(live(), Connector()))
        self.assertEqual((store.reads, store.finished[0][0]), ([3], 'sent'))

    def test_render_refusals(self):
        _, store, _ = self.run_lane(row(state='birth+online'))  # no index entry
        self.assertEqual(store.finished, [('not_sent', None, 'message_pack_missing', False)])
        _, store, _ = self.run_lane(row(), pack=packs.build(unregistered=('booking|sms|en|online',)))
        self.assertEqual(store.finished, [('not_sent', None, 'template_unregistered', False)])
        with mock.patch('appointment_system.message_pack.render', side_effect=KeyError('x')):
            _, store, _ = self.run_lane(row())
        self.assertEqual(store.finished, [('failed', None, 'message_render_failed', False)])
        with mock.patch('appointment_system.message_pack.render', side_effect=mp.NotSendable('unknown_reason')):
            _, store, _ = self.run_lane(row())
        self.assertEqual(store.finished, [('not_sent', None, 'message_pack_missing', False)])

    def test_bad_row_shapes(self):
        for job in (row(channel='email'), row(recipient='stranger'), row(language='fr'), team_row(channel='sms'),
                    row(channel='email', destination='visitor@example.test'), row(channel='fax')):
            result, store, lanes = self.run_lane(job)
            self.assertEqual(store.finished, [('failed', None, 'message_job_invalid', False)], job['channel'])
            self.assertTrue(result['attention'])
            self.assertEqual(lanes.connector.calls, [])
        for job in (row(id='not-a-uuid'), row(lease_token=None), row(id=str(uuid4()).upper()),
                    row(id='00000000-0000-0000-0000-000000000000'), ['not', 'a', 'dict']):
            with self.assertRaises(ValueError):
                md.run_message_job_once(Store(job), 'messages', md.MessageLanes(live()))
        with self.assertRaises(ValueError):
            md.run_message_job_once(Store(row()), 'everything', md.MessageLanes(live()))
        self.assertEqual(md.run_message_job_once(Store(None), 'messages', md.MessageLanes(live())), {'processed': 0})

    def test_a_finish_that_is_not_saved_retries(self):
        result, _, _ = self.run_lane(row(), saved=None)
        self.assertEqual(result, {'processed': 0, 'retry': True, 'attention': True})

    def test_the_code_lane(self):
        keys = code_keys()
        job = code_row(keys)
        result, store, lanes = self.run_lane(job, lane='verification_sms', keys=keys)
        self.assertEqual(store.lane, 'verification_sms')
        self.assertEqual(store.finished, [('sent', 'sms-request-1', None, False)])
        (_, flow, to, values), = lanes.connector.calls
        self.assertEqual((to, values), (VISITOR, ['482193', '482193']))
        # The whole PhoneCodeSecrets or only its MessageValues open the same code.
        _, store, lanes = self.run_lane(code_row(keys), lane='verification_sms', keys=keys.values)
        self.assertEqual(store.finished[0][0], 'sent')

    def test_the_code_lane_refusals(self):
        keys = code_keys()
        other = code_keys(values_byte=9)
        challenge = str(uuid4())
        cases = [
            (code_row(keys, channel='whatsapp'), keys, 'message_job_invalid'),
            (code_row(keys, values_ciphertext=None), keys, 'message_values_invalid'),
            (code_row(keys), None, 'message_values_unavailable'),
            (code_row(other), keys, 'message_values_invalid'),  # sealed under another key
            (code_row(keys, challenge=challenge, event_key='challenge:' + str(uuid4()) + ':1'), keys, 'message_values_invalid'),
            (code_row(keys, snapshot={'format': 3}), keys, 'message_values_invalid'),
            (code_row(keys, values_ciphertext='not-sealed'), keys, 'message_values_invalid'),
        ]
        for job, lane_keys, error in cases:
            _, store, lanes = self.run_lane(job, lane='verification_sms', keys=lane_keys)
            self.assertEqual(store.finished, [('failed', None, error, False)], error)
            self.assertEqual(lanes.connector.calls, [])
        with mock.patch('appointment_system.phone_code.open_values', return_value='482193'):
            _, store, _ = self.run_lane(code_row(keys), lane='verification_sms', keys=keys)
        self.assertEqual(store.finished, [('failed', None, 'message_values_invalid', False)])

    def test_values_on_the_messages_lane(self):
        keys = code_keys()
        account = row(subject='account', values_ciphertext='sealed-before-064')
        _, store, _ = self.run_lane(account, keys=keys)
        self.assertEqual(store.finished, [('failed', None, 'message_values_invalid', False)])
        # A WhatsApp row carrying values sends without opening them.
        with mock.patch('appointment_system.phone_code.open_values') as opened:
            _, store, _ = self.run_lane(row('booking', 'whatsapp', snapshot=facts(booking=booking(meet_url=MEET)),
                                            values_ciphertext='ignored'), keys=keys)
        opened.assert_not_called()
        self.assertEqual(store.finished[0][0], 'sent')

    def test_the_rendered_job_never_carries_the_sealed_values(self):
        keys = code_keys()
        seen = []
        real = mp.render

        def spy(pack, subject):
            seen.append(subject)
            return real(pack, subject)
        with mock.patch('appointment_system.message_pack.render', side_effect=spy):
            self.run_lane(code_row(keys), lane='verification_sms', keys=keys)
        self.assertNotIn('values_ciphertext', seen[0])
        self.assertEqual(seen[0]['values'], {'code': '482193'})


class Reports(unittest.TestCase):
    NOW = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)

    def parse(self, value):
        return md.reports(value if isinstance(value, bytes) else json.dumps(value).encode(), now=self.NOW)

    def test_one_object_or_a_list(self):
        one = self.parse({'requestId': 'req-1', 'eventName': 'Delivered', 'deliveryTime': '2026-12-17T10:00:00+05:30'})
        self.assertEqual(one, [md.Report('req-1', 'delivered', None, datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))])
        many = self.parse([{'requestId': 'a', 'eventName': 'read'}, {'requestId': 'b', 'status': 'rejected', 'reason': 'Number Blocked!'},
                           'not a dict', {'requestId': 'a', 'eventName': 'read'}])
        self.assertEqual(many, [md.Report('a', 'read', None, None), md.Report('b', 'failed', 'number_blocked', None)])

    def test_at_most_twenty(self):
        found = self.parse([{'requestId': 'r%d' % n, 'eventName': 'delivered'} for n in range(40)])
        self.assertEqual([r.request_id for r in found], ['r%d' % n for n in range(20)])
        # Only the first 100 entries are looked at.
        late = [{'requestId': 'x', 'eventName': 'nothing'}] * 100 + [{'requestId': 'late', 'eventName': 'delivered'}]
        self.assertEqual(self.parse(late), [])

    def test_sms_numeric_statuses(self):
        found = self.parse([{'requestId': 's1', 'status': 1}, {'requestId': 's2', 'status': '2'},
                            {'requestId': 's9', 'status': 9}, {'requestId': 's3', 'status': 3},
                            {'requestId': 's17', 'status': ' 17 '}, {'requestId': 'sb', 'status': True}])
        self.assertEqual([(r.request_id, r.status, r.failure) for r in found],
                         [('s1', 'delivered', None), ('s2', 'failed', 'sms_status_2'), ('s9', 'failed', 'sms_status_9'),
                          ('s17', 'failed', 'sms_status_17')])
        failed = self.parse({'requestId': 'f', 'eventName': 'failed', 'failureReason': 131026})
        self.assertEqual(failed[0].failure, '131026')
        self.assertEqual(self.parse({'requestId': 'f', 'eventName': 'failed', 'reason': '!!!'})[0].failure, None)
        long = self.parse({'requestId': 'f', 'eventName': 'undelivered', 'reason': 'x' * 100})[0].failure
        self.assertEqual(long, 'x' * 64)

    def test_times(self):
        def at(**entry):
            return self.parse(dict({'requestId': 't', 'eventName': 'delivered'}, **entry))[0].reported_at
        self.assertEqual(at(deliveryTime='2026-12-17 10:00:00'), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))  # India
        self.assertEqual(at(deliveryTime='2026-12-17T04:30:00Z'), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))
        epoch = int(datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc).timestamp())
        self.assertEqual(at(ts=epoch), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))
        self.assertEqual(at(ts=epoch * 1000), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))
        self.assertEqual(at(requestedAt=str(epoch)), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))
        self.assertIsNone(at(deliveryTime='2026-12-20T00:00:00Z'))  # more than a day ahead
        self.assertEqual(at(deliveryTime='2026-12-18T05:00:00Z'), datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc))
        self.assertIsNone(at(deliveryTime='2019-12-31T23:59:59Z'))
        self.assertIsNone(at(deliveryTime='yesterday'))
        self.assertIsNone(at(ts=True))
        self.assertIsNone(at(ts=10 ** 20))
        self.assertIsNone(at(deliveryTime='2026-13-01T00:00:00'))
        # A bad first field falls through to the next.
        self.assertEqual(at(deliveryTime='bad value here', ts=epoch), datetime(2026, 12, 17, 4, 30, tzinfo=timezone.utc))

    def test_bad_ids_unknown_statuses_and_bad_bodies(self):
        for entry in ({'requestId': 'has space', 'eventName': 'delivered'}, {'requestId': 5, 'eventName': 'delivered'},
                      {'requestId': 'x' * 101, 'eventName': 'delivered'}, {'eventName': 'delivered'},
                      {'requestId': 'ok', 'eventName': 'sent'}, {'requestId': 'ok', 'status': 'queued'},
                      {'requestId': 'ok', 'status': None}):
            self.assertEqual(self.parse(entry), [], entry)
        for body in (b'', b'{', b'\xff', b'[' * 5000, b'x' * 131073, 'text', None):
            self.assertEqual(md.reports(body, now=self.NOW), [])
        self.assertEqual(len(md.reports(bytearray(json.dumps({'requestId': 'b', 'eventName': 'read'}).encode()))), 1)

    def test_note_reports_counts_only_the_new_ones(self):
        store = mock.Mock()
        store.note_message_delivery.side_effect = [True, False, None]
        found = self.parse([{'requestId': n, 'eventName': 'delivered'} for n in ('a', 'b', 'c')])
        self.assertEqual(md.note_reports(store, found), 1)
        self.assertEqual(store.note_message_delivery.call_args_list[0].args, ('a', 'delivered', None, None))


class ReportRoute(unittest.TestCase):
    def client(self, webhook=None, store=None):
        self.store = store or PublicStore()
        app = create_application(self.store, booking_settings(environment()), verified_client_address=lambda r: '127.0.0.1',
                                 projection_reader=Reader(True), message_webhook=webhook)
        return TestClient(app, base_url=installation()['origin'])

    def test_no_value_is_503(self):
        with self.client() as client:
            response = client.post('/api/webhooks/msg91', content=b'{}', headers={'x-booking-webhook-key': KEYS[0]})
        self.assertEqual((response.status_code, response.json()), (503, {'code': 'temporarily_unavailable'}))

    def test_the_key(self):
        noted = []
        store = PublicStore()
        store.note_message_delivery = lambda *a: noted.append(a) or True
        with self.client(Msg91Webhook(KEYS), store) as client:
            for headers in ({}, {'x-booking-webhook-key': 'wrong' * 10}):
                response = client.post('/api/webhooks/msg91', content=b'{}', headers=headers)
                self.assertEqual((response.status_code, response.json()), (401, {'code': 'unauthorized'}))
            duplicated = [('x-booking-webhook-key', KEYS[0]), ('x-booking-webhook-key', KEYS[1])]
            self.assertEqual(client.post('/api/webhooks/msg91', content=b'{}', headers=duplicated).status_code, 401)
            for key in KEYS:
                body = json.dumps({'requestId': 'req-' + key[0], 'eventName': 'delivered'}).encode()
                response = client.post('/api/webhooks/msg91', content=body, headers={'x-booking-webhook-key': key})
                self.assertEqual((response.status_code, response.json()), (200, {'code': 'received'}))
        self.assertEqual([n[0] for n in noted], ['req-r', 'req-S'])

    def test_odd_bodies_answer_200_and_are_not_kept(self):
        store = PublicStore()
        store.note_message_delivery = mock.Mock(return_value=True)
        headers = {'x-booking-webhook-key': KEYS[0], 'content-type': 'text/plain'}
        with self.client(Msg91Webhook(KEYS), store) as client:
            for body in (b'not json', b'{"requestId": "a", "requestId": "b", "eventName": "read"}', b'', b'[1,2]'):
                response = client.post('/api/webhooks/msg91', content=body, headers=headers)
                self.assertEqual(response.status_code, 200, body)
            gzip = dict(headers, **{'content-encoding': 'gzip'})
            self.assertEqual(client.post('/api/webhooks/msg91', content=b'{}', headers=gzip).status_code, 200)
            response = client.post('/api/webhooks/msg91', content=b'x' * 131073, headers=headers)
            self.assertEqual((response.status_code, response.json()['code']), (413, 'request_too_large'))
        # The duplicate-key body named one report (JSON's last value wins); nothing else was noted.
        self.assertEqual([c.args[0] for c in store.note_message_delivery.call_args_list], ['b'])

    def test_a_storage_outage_is_503(self):
        store = PublicStore()
        store.note_message_delivery = mock.Mock(side_effect=StorageUnavailable())
        with self.client(Msg91Webhook(KEYS), store) as client:
            body = json.dumps({'requestId': 'a', 'eventName': 'read'}).encode()
            response = client.post('/api/webhooks/msg91', content=body, headers={'x-booking-webhook-key': KEYS[0]})
        self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))

    def test_the_exemptions_belong_to_this_route_only(self):
        with self.client(Msg91Webhook(KEYS)) as client:
            for path in ('/api/webhooks/razorpay', '/api/webhooks/resend', '/api/phone-code/start'):
                response = client.post(path, content=b'{}', headers={'content-type': 'text/plain'})
                self.assertEqual((response.status_code, response.json()['code']), (415, 'json_required'), path)
                response = client.post(path, content=b'{}', headers={'content-type': 'application/json',
                                                                       'content-encoding': 'gzip'})
                self.assertEqual(response.status_code, 415, path)


if __name__ == '__main__':
    unittest.main()
