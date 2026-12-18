"""Chunk 04, lane M (plan sections 9 B5, 7 B3 and 11 C1; build map 11 section 9): the visitor's reminder email, the private
link in her emails and messages, and the configuration evidence of the link ring. No database, no provider. All
invented.

`booking_reminder` (080) renders as the pack's kind `reminder`, to the visitor only, with her private link made from the
booking's frozen `link_epoch` (`email_messages.link_values`, K's `booking_link.LinkKeys`); without the ring a pack
whose words carry the link is not sent (`message_pack_missing`), never sent with a bare `{link}`. The email lane hands its
ring to the render (`email_delivery.run_email_delivery_once`). The message lane makes `linkKey` for a visitor's booking
message only (`message_delivery._link`). The evidence says whether the ring is set and never shows it (request K-4).
"""
import json
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from appointment_system import configuration_evidence as ce, email_delivery as ed, email_messages as em
from appointment_system import message_delivery as md, message_pack as mp
from appointment_system.resend_email import EmailFailure
from tools.format3 import pack_builder
from . import owed_message_pack as packs
from .owed_facts import MEET, booking, facts
from .test_msg91_new_kinds import BOOKING, SITE, link_keys
from .test_owed_p4_format3_emails import HER, declared

ROOT = Path(__file__).resolve().parents[1]


def default_pack():
    built = pack_builder.build(pack_builder.read_words((ROOT / 'tools/format3/default-words.json').read_bytes()), SITE)
    return mp.parse(built.pack)


def reminder_job(role='customer', pack_kind='reminder', state='meet+self', epoch=2, **payload):
    data = facts(reply_to='asha@example.test', booking=booking(id=BOOKING, meet_url=MEET, link_epoch=epoch))
    data.update(pack_kind=pack_kind, state=state, language='en')
    data.update(payload)
    destination = {'customer': 'visitor@example.test', 'resource': HER}[role]
    return {'id': str(uuid4()), 'kind': 'booking_reminder', 'recipient_role': role, 'destination': destination,
            'payload': data}


class ReminderEmail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = default_pack()
        cls.keys = link_keys()

    def setUp(self):
        patcher = mock.patch('appointment_system.email_messages.installation', side_effect=declared)
        patcher.start()
        self.addCleanup(patcher.stop)

    def failure(self, job, keys):
        with self.assertRaises(EmailFailure) as caught:
            em.render_format3_message(job, self.pack, keys)
        self.assertTrue(caught.exception.definitely_rejected)
        return caught.exception.code

    def test_the_reminder_carries_her_private_link(self):
        payload = em.render_format3_message(reminder_job(), self.pack, self.keys)
        link = SITE + '/my-booking#k=' + self.keys.token(BOOKING, 2)
        self.assertIn(link, payload['text'])
        self.assertIn(link, payload['html'])
        self.assertEqual((payload['to'], payload['reply_to']), (['visitor@example.test'], 'asha@example.test'))
        self.assertIn('Synthetic', payload['text'])
        # The link follows the epoch frozen with the job (a contact correction raises it, 078).
        later = em.render_format3_message(reminder_job(epoch=3), self.pack, self.keys)
        self.assertIn(self.keys.token(BOOKING, 3), later['text'])
        self.assertNotIn(self.keys.token(BOOKING, 2), later['text'])

    def test_without_the_ring_or_the_epoch_the_link_is_never_sent_bare(self):
        self.assertEqual(self.failure(reminder_job(), None), 'message_pack_missing')
        self.assertEqual(self.failure(reminder_job(epoch=None), self.keys), 'message_pack_missing')

    def test_only_the_visitor_and_only_the_reminder_kind(self):
        self.assertEqual(self.failure(reminder_job('resource'), self.keys), 'email_message_invalid')
        self.assertEqual(self.failure(reminder_job(pack_kind='booking'), self.keys), 'email_message_invalid')
        self.assertEqual(em.FORMAT_3_KINDS[('booking_reminder', 'customer')], ('reminder',))

    def test_link_values(self):
        job = reminder_job()
        self.assertEqual(em.link_values(job, self.keys), {'linkKey': self.keys.token(BOOKING, 2)})
        self.assertEqual(em.link_values(job, None), {})
        self.assertEqual(em.link_values(job, object()), {})
        self.assertEqual(em.link_values(reminder_job('resource'), self.keys), {})
        self.assertEqual(em.link_values(reminder_job(epoch='2'), self.keys), {})


class Store:
    """The email lane's store: one format 3 reminder job, its pack revision, a send that begins and finishes."""

    def __init__(self, job, pack):
        self.job, self.pack, self.finished, self.begun = job, pack, [], None

    def claim_email_delivery(self):
        return self.job

    def mail_acceptance(self, purpose, job):
        return 'new'

    def message_pack_at(self, revision):
        return {'revision': revision, 'digest': self.pack['digest'], 'pack': self.pack}

    def begin_email_send(self, job, payload, digest, binding=None):
        self.begun = payload
        return {'message_hash': digest, 'send_deadline_at': '2099-12-17T04:00:00+00:00', 'message_snapshot': payload,
                'first_attempt_at': '2026-12-16T04:00:00+00:00'}

    def finish_email_delivery(self, job, provider, error, attention, delay, rejected=False):
        self.finished.append((provider, error, attention, rejected))
        return True


class Sender:
    def __init__(self):
        self.sent = []

    def binding(self, job, payload):
        return 'binding'

    def send(self, payload, job_id, first, **options):
        self.sent.append(payload)
        return 'email-1'


class EmailLane(unittest.TestCase):
    def setUp(self):
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)
        patcher = mock.patch('appointment_system.email_messages.installation', side_effect=declared)
        patcher.start()
        self.addCleanup(patcher.stop)
        built = pack_builder.build(pack_builder.read_words((ROOT / 'tools/format3/default-words.json').read_bytes()), SITE)
        self.raw = built.pack

    def job(self):
        job = reminder_job()
        job.update(attempts=0, message_snapshot=None, message_hash=None)
        job['payload'].update(format=3, pack_revision=1)
        return job

    def test_the_lane_hands_its_ring_to_the_render(self):
        store, sender = Store(self.job(), self.raw), Sender()
        self.assertEqual(ed.run_email_delivery_once(store, sender, link_keys()), {'processed': 1, 'retry': False})
        self.assertEqual(store.finished, [('email-1', None, False, False)])
        self.assertIn(link_keys().token(BOOKING, 2), sender.sent[0]['text'])
        # Without the ring the email is held back with its reason, never sent with a bare link.
        store, sender = Store(self.job(), self.raw), Sender()
        ed.run_email_delivery_once(store, sender)
        self.assertEqual((store.finished, sender.sent), ([(None, 'message_pack_missing', True, True)], []))


class MessageLink(unittest.TestCase):
    """`message_delivery._link`: the token for a visitor's booking message at its frozen epoch, else none."""

    def lanes(self, keys='ring'):
        return md.MessageLanes(None, None, None, None, link_keys=link_keys() if keys == 'ring' else keys)

    def job(self, **changes):
        value = {'subject': 'booking', 'recipient': 'visitor', 'booking_id': BOOKING, 'values_ciphertext': None,
                 'channel': 'whatsapp', 'snapshot': facts(booking=booking(link_epoch=4))}
        value.update(changes)
        return value

    def test_the_token_and_every_way_to_have_none(self):
        self.assertEqual(md._values(self.lanes(), self.job()), {'linkKey': link_keys().token(BOOKING, 4)})
        self.assertIsNone(md._values(self.lanes(None), self.job()))
        self.assertIsNone(md._values(self.lanes(object()), self.job()))
        self.assertIsNone(md._values(self.lanes(), self.job(booking_id='not-a-booking')))
        self.assertIsNone(md._values(self.lanes(), self.job(snapshot={'booking': {'link_epoch': '4'}})))
        self.assertIsNone(md._values(self.lanes(), self.job(snapshot=None)))
        self.assertIsNone(md._values(self.lanes(), self.job(snapshot={'booking': None})))
        # An epoch the ring refuses (0) makes no token.
        self.assertIsNone(md._values(self.lanes(), self.job(snapshot={'booking': {'link_epoch': 0}})))
        # Her messages and the team's carry no link; a visitor's code keeps its own values path.
        self.assertIsNone(md._values(self.lanes(), self.job(recipient='her')))
        self.assertIsNone(md._values(self.lanes(), self.job(subject='interest')))
        self.assertNotIn('link', repr(self.lanes()))


class Evidence(unittest.TestCase):
    """Request K-4: whether the link ring is set, a true or false, never the ring."""

    def messages(self, **code):
        phone_code = {'keys': True, 'message_values': True, 'link_keys': True,
                      'turnstile': {'configured': True, 'test_secret': False, 'usable': True}} | code
        return {'msg91': {'parsed': True, 'declared': True, 'channels': ['sms', 'whatsapp']},
                'message_mode': {'declared': 'practice', 'build': 'sealed', 'accepted': 'practice', 'reason': 'x',
                                 'practice_recipients': {'phones': 1, 'emails': 1}, 'practice_recipients_declared': True},
                'phone_code': phone_code}

    def test_link_keys_is_a_true_or_false(self):
        self.assertIs(ce._messages(self.messages())['phone_code']['link_keys'], True)
        self.assertIs(ce._messages(self.messages(link_keys=False))['phone_code']['link_keys'], False)
        for value in (None, 1, 'yes'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ce._messages(self.messages(link_keys=value))
        missing = self.messages()
        del missing['phone_code']['link_keys']
        with self.assertRaises(ValueError):
            ce._messages(missing)
        self.assertNotIn('ring', json.dumps(ce._messages(self.messages())))


class PrivateLinkForm(unittest.TestCase):
    """Security review 04, L2: `links.myBooking` is accepted only as the pack's own site with the token as the fragment
    `#k={linkKey}`, so the token never reaches a server, a log, a `Referer` header or analytics."""

    def parsed(self, addresses):
        raw = packs.build()
        raw['links']['myBooking'] = addresses
        return mp.parse(packs.redigest(raw))

    def refused(self, addresses, where='links.myBooking'):
        with self.assertRaises(mp.PackInvalid) as caught:
            self.parsed(addresses)
        self.assertEqual(caught.exception.where, where)

    def test_the_site_s_own_page_with_the_token_as_its_fragment(self):
        site = packs.SITE
        good = {'en': site + '/my-booking#k={linkKey}', 'hi': site + '/hi/my-booking#k={linkKey}'}
        self.assertEqual(self.parsed(good).links['myBooking'], good)
        self.assertTrue(mp.my_booking_address(site + '/#k={linkKey}', site))
        for wrong in (site + '/my-booking?k={linkKey}',               # a query string: logs, Referer, analytics
                      site + '/my-booking?x=1#k={linkKey}',           # a query before the fragment
                      site + '/my-booking#x#k={linkKey}',             # a second fragment mark
                      site + '/my-booking#t={linkKey}',               # another fragment name
                      site + '#k={linkKey}',                          # no path
                      site + '.other.example/my-booking#k={linkKey}', # another host sharing the start
                      site + '@other.example/my-booking#k={linkKey}', # a user part naming another host
                      'https://other.example/my-booking#k={linkKey}'):  # another website
            with self.subTest(address=wrong):
                self.refused({'en': good['en'], 'hi': wrong})
                self.assertFalse(mp.my_booking_address(wrong, site))
        # Not an address every link may be (https, one gap at the end): refused by the links' own rule first.
        for wrong in (site + '/my-booking#k={linkKey}x', 'http://practice.example.test/my-booking#k={linkKey}',
                      site + '/{meetCode}/my-booking#k={linkKey}', site + '/my-booking#k={linkKey}&k={linkKey}'):
            with self.subTest(address=wrong):
                self.refused({'en': good['en'], 'hi': wrong}, 'links')
                self.assertFalse(mp.my_booking_address(wrong, site))
        self.assertFalse(mp.my_booking_address(None, site))

    def test_other_links_keep_their_rule(self):
        raw = packs.build()
        raw['links']['help'] = {'en': 'https://help.example.test/page?topic=1', 'hi': 'https://help.example.test/hi'}
        self.assertIn('help', mp.parse(packs.redigest(raw)).links)
