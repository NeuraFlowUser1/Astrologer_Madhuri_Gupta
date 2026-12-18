"""The readers kept for old rows, golden on `tests/old_rows.py` (chunk 03, lane T2; the version 1/2 parts of P4 A2, B6,
B7, D4, D9 and O4, and the old-row parts of BP C4 and N2; plan section 8.2, the survey's section 6).

A moved website keeps the rows 1.x made. Each test copies a database migrated to the newest file with its saved document
of format 3 (`old_rows.template` and `old_rows.database`), writes into it the paid pre-1.0 booking the hand-over imported
(`old_rows.historical_booking` and `old_rows.hand_over`), whose own snapshot names no settings version, and reads it
through the kept reader. Every answer is pinned field by field; the ids, made fresh by the fixture, are read back from
the rows it wrote. Then the validation the move's step 6 still calls (`validate_business` and its version 1 and 2 arms)
on the two 1.x documents. Needs a target started with `--native-socket`. All invented.
"""
import copy
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from tools.checks.sql_target import SQLTarget, literal
from . import old_rows
from .fixtures import business

MAIL = {'account_id': 'synthetic-team', 'active_key_id': 'k2', 'retained_keys': ['k2'], 'legacy_identities': []}
CONVERSION = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
# The fixture's policy and its booking, fixed by `old_rows.historical_booking`.
POLICY = '7836732a28197fbdba098a5eb1b38388712497f57ef0fe36345133ca8b01efd0'
VERIFICATION = '4a4be077923dac3bce6b96214618b208043d7bd1c28dd5922b315ce3522a54fb'
SERVICE = {'amount_paise': 210000, 'currency': 'INR', 'duration_minutes': 30, 'id': 'consultation',
           'name': 'Saved paid appointment'}
NAME, PHONE, EMAIL = 'Synthetic Customer', '+919999999999', 'fixture@example.test'
STARTS, ENDS = '2031-04-04T10:30:00+00:00', '2031-04-04T11:00:00+00:00'
# The keys only a format 3 row carries (052, 056): an old row's answers never name them.
FORMAT_3_ONLY = {'booking_number', 'receipt_number', 'language', 'person2', 'seller', 'paid_at', 'facts_version'}


def instant(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat()


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class OldRowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.template = old_rows.template(cls.target, 'abs_t2old')
        cls.addClassCleanup(old_rows.drop, cls.target, cls.template)

    def setUp(self):
        super().setUp()
        name = old_rows.database(self.target, self.template, 'abs_t2old')
        self.addCleanup(old_rows.drop, self.target, name)
        self.connection = psycopg.connect(host=self.target.native_socket(), dbname=name, user='postgres', autocommit=True)
        self.addCleanup(self.connection.close)
        old_rows.retained_source(self.connection)
        self.booking, rows = old_rows.historical_booking()
        self.rows = dict(rows)
        old_rows.hand_over(self.connection, rows, {})
        self.request = self.rows['bookings'][0]['request_id']

    def value(self, statement, *arguments):
        return self.connection.execute(statement, arguments).fetchone()[0]

    def bookable(self):
        """Booking switched on (a moved website once its step 6 is done) and the epoch the lookup is admitted under."""
        self.connection.execute('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true')
        return self.value('SELECT activation_epoch FROM appointment_system.control_product_state')

    def receipt_golden(self):
        """`booking_receipt_facts` of the handed-over booking, as 1.x left its order and payment."""
        observed = self.value('SELECT observed_at FROM appointment_system.payment_observations WHERE booking_id=%s', self.booking)
        return {'acknowledgement_state': 'not_queued', 'amount_paise': 210000, 'attempted_at': '2026-10-01T10:01:00+00:00',
                'booking_revision': 1, 'captured_paise': 210000, 'currency': 'INR', 'ends_at': ENDS,
                'hold_expires_at': '2026-10-01T10:10:00+00:00', 'meet_url': None, 'meeting_email_state': 'not_queued',
                'meeting_mode': None, 'meeting_state': 'preparing', 'order_state': 'ready',
                'payment_checked_at': observed.astimezone(timezone.utc).isoformat(), 'payment_state': 'captured',
                'practice_timezone': 'Asia/Kolkata', 'provider_order_id': 'order_fixture', 'refunded_paise': 0,
                'request_id': self.request, 'resolution': None, 'resolved_at': None, 'service_name': 'Saved paid appointment',
                'starts_at': STARTS, 'state': 'confirmed'}

    def normal(self, value):
        """Timestamps as UTC ISO text, so a golden compares by value whatever the session's zone."""
        if isinstance(value, dict):
            return {key: self.normal(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.normal(item) for item in value]
        if isinstance(value, str) and len(value) >= 25 and value[4] == '-' and value[10] == 'T':
            return instant(value)
        return value


class Readers(OldRowFixture):
    def test_the_snapshot_of_an_old_booking_is_1x_s_and_names_nothing_of_format_3(self):
        """P4 B7: `booking_snapshot` (052:330, the version 1 arm) over an old row."""
        snapshot = self.normal(self.value('SELECT appointment_system.booking_snapshot(%s)', self.booking))
        self.assertEqual(snapshot, {
            'amount_paise': 210000, 'calendar_protocol': 'v1', 'cancelled_at': None, 'created_at': '2026-10-01T10:00:00+00:00',
            'currency': 'INR', 'email': EMAIL, 'ends_at': ENDS, 'full_name': NAME, 'id': self.booking, 'meet_url': None,
            'original_starts_at': STARTS,
            'payment_identity': {'credential_version': 'old_v1', 'merchant_id': 'merchant123', 'mode': 'test',
                                 'provider_order_id': 'order_fixture'},
            'payment_reference': 'pay_fixture', 'phone': PHONE, 'policy_version': POLICY, 'practice_timezone': 'Asia/Kolkata',
            'preparation': {}, 'questions': 1, 'request_id': self.request, 'revision': 1, 'service_id': 'consultation',
            'service_snapshot': SERVICE, 'starts_at': STARTS, 'state': 'confirmed', 'verification_policy_revision': VERIFICATION})

    def test_the_receipt_facts_of_an_old_booking_are_1x_s(self):
        """BP C4 and N2 (the old row): `booking_receipt_facts` (065:585) carries none of 056's four keys for it."""
        facts = self.normal(self.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM '
                                       'appointment_system.bookings b WHERE id=%s', self.booking))
        self.assertEqual(facts, self.receipt_golden())
        self.assertFalse(FORMAT_3_ONLY & set(facts))

    def test_an_old_booking_is_looked_up_by_its_own_name_only(self):
        """P4 B6: `booking_details` (056:162): the list and the detail of an old booking, found by its own name and phone;
        another name on the same phone finds nothing (an old row has no second person)."""
        epoch = self.bookable()

        def lookup(name, reference=None):
            return self.value('SELECT appointment_system.booking_details(%s,%s,%s,%s,NULL,NULL,NULL,NULL)', name, PHONE, epoch,
                              reference)
        listed = self.normal(lookup('  synthetic   CUSTOMER '))
        self.assertEqual(listed['items'], [{
            'appointment_state': 'confirmed', 'booking_revision': 1, 'bucket': 0, 'ends_at': ENDS, 'request_id': self.request,
            'service_name': 'Saved paid appointment', 'starts_at': STARTS, 'timezone': 'Asia/Kolkata'}])
        detail = self.normal(lookup(NAME, self.request))
        self.assertEqual(set(detail), {'server_now', 'booking'})
        self.assertEqual({key: value for key, value in detail['booking'].items() if key != 'payment_checked_at'},
                         {key: value for key, value in self.receipt_golden().items() if key != 'payment_checked_at'})
        for other in ('Second Person', 'Synthetic Custom'):
            with self.subTest(name=other):
                self.assertEqual(lookup(other)['items'], [])
                self.assertIsNone(lookup(other, self.request)['booking'])
        self.assertEqual(self.value('SELECT appointment_system.booking_details(%s,%s,%s,NULL,NULL,NULL,NULL,NULL)', NAME,
                                    '+919999999998', epoch)['items'], [])

    def test_an_old_booking_s_confirm_move_and_cancel_queue_no_format_3_message(self):
        """P4 D4: `format3_messages_booking` (063:1128) passes every row whose snapshot is not format 3."""
        def counted():
            return self.value("SELECT jsonb_build_array((SELECT count(*) FROM appointment_system.message_jobs),"
                              "(SELECT count(*) FROM appointment_system.delivery_jobs))")
        # Written confirmed by the hand-over (the trigger's INSERT arm).
        self.assertEqual(counted(), [0, 0])
        later = "interval '1 day'"
        self.connection.execute('UPDATE appointment_system.bookings SET revision=revision+1,starts_at=starts_at+' + later +
                                ',ends_at=ends_at+' + later + ' WHERE id=%s', (self.booking,))
        self.assertEqual(self.value('SELECT revision FROM appointment_system.bookings WHERE id=%s', self.booking), 2)
        self.assertEqual(counted(), [0, 0])
        self.connection.execute("UPDATE appointment_system.bookings SET revision=revision+1,phone='+919999999997' WHERE id=%s",
                                (self.booking,))
        self.assertEqual(counted(), [0, 0])
        self.connection.execute("UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=clock_timestamp() WHERE id=%s",
                                (self.booking,))
        self.assertEqual(self.value('SELECT state FROM appointment_system.bookings WHERE id=%s', self.booking), 'cancelled')
        self.assertEqual(counted(), [0, 0])

    def test_the_same_move_queues_once_the_row_is_format_3(self):
        """P4 D4's positive control (editor pass 03 section 4): the same booking, marked format 3 with the three facts
        a format 3 row must carry (set with the triggers aside: a state arranged), and the same move queues its messages,
        so the silence above is the version gate's."""
        self.connection.execute('SET session_replication_role=replica')
        self.connection.execute("UPDATE appointment_system.bookings SET service_snapshot=service_snapshot||'{\"settings_version\":3}',"
                                "booking_for='self',booking_number='10000001',language='en' WHERE id=%s", (self.booking,))
        self.connection.execute('SET session_replication_role=origin')
        later = "interval '1 day'"
        self.connection.execute('UPDATE appointment_system.bookings SET revision=revision+1,starts_at=starts_at+' + later +
                                ',ends_at=ends_at+' + later + ' WHERE id=%s', (self.booking,))
        self.assertEqual(self.value("SELECT jsonb_agg(jsonb_build_array(subject,booking_id,revision,kind,recipient,channel) "
                                    'ORDER BY recipient,channel) FROM appointment_system.message_jobs'),
                         [['booking', self.booking, 2, kind, recipient, channel]
                          for kind, recipient in (('movedTeacher', 'her'), ('moved', 'visitor')) for channel in ('sms', 'whatsapp')])
        self.assertEqual(self.value('SELECT count(*) FROM appointment_system.delivery_jobs'), 0)


class Emails(OldRowFixture):
    """P4 D9 and O4: an email job 1.x queued for an old booking, claimed and begun after the move."""

    def setUp(self):
        super().setUp()
        self.connection.execute("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "')")
        # The team's mail account with an allowance (as `sql_public_read.PublicReadFixture.mail` connects it).
        self.connection.execute('SELECT appointment_system.configure_mail_connection(%s,20,600)', (Jsonb(MAIL),))
        self.job = str(uuid4())
        old_rows.write(self.connection, 'delivery_jobs', [{
            'id': self.job, 'booking_id': self.booking, 'kind': 'booking_ack', 'recipient_role': 'customer',
            'booking_revision': 1, 'payload': {'template': 'booking_ack'}}])

    def claim(self):
        return self.value('SELECT appointment_system.entry_claim_email_delivery()')

    def test_the_claim_freezes_1x_s_payload_and_the_booking_s_own_address(self):
        """`entry_claim_email_delivery` (053:1938 lines 51-55): the old payload, never `message_email_payload`."""
        claimed = self.claim()
        self.assertEqual((claimed['id'], claimed['state'], claimed['attempts'], claimed['destination']),
                         (self.job, 'processing', 1, EMAIL))
        self.assertEqual(instant(claimed['send_deadline_at']), STARTS)
        self.assertEqual(self.normal(claimed['payload']), {
            'template': 'booking_ack', 'booking_id': self.booking, 'reference': self.request, 'service': 'Saved paid appointment',
            'starts_at': STARTS, 'ends_at': ENDS, 'amount_paise': 210000, 'currency': 'INR', 'practice_timezone': 'Asia/Kolkata',
            'meeting': None, 'meet_url': None})
        self.assertFalse(FORMAT_3_ONLY & set(claimed['payload']))
        self.assertNotIn('format', claimed['payload'])
        # The same job, once the booking moves on, is suppressed before any send (the revision rule).
        self.connection.execute("UPDATE appointment_system.delivery_jobs SET state='pending',lease_token=NULL,lease_expires_at=NULL,"
                                'next_attempt_at=clock_timestamp() WHERE id=%s', (self.job,))
        self.connection.execute('UPDATE appointment_system.bookings SET revision=revision+1 WHERE id=%s', (self.booking,))
        self.assertIsNone(self.claim())
        self.assertEqual(self.value('SELECT jsonb_build_array(state,last_error_code) FROM appointment_system.delivery_jobs '
                                    'WHERE id=%s', self.job), ['suppressed', 'email_obsolete_revision'])

    def test_an_old_job_begins_only_with_the_installation_s_reply_to(self):
        """`entry_begin_email_send` (053:1834 line 36): the old arm's reply-to is the installation's, whatever the payload."""
        claimed = self.claim()
        installation = self.value("SELECT appointment_system.installation_value('sender.reply_to')")
        # The claim stamped the worker's installation, generation, release and contract (`transport_claim_current`).
        self.assertTrue(self.value('SELECT appointment_system.transport_claim_current(%s)', Jsonb(claimed)))

        def begin(**reply):
            message = {'to': [claimed['destination']], 'subject': 'Synthetic', 'text': 'Synthetic',
                       'from': self.value("SELECT appointment_system.installation_value('sender.formatted')"),
                       'tags': self.value('SELECT appointment_system.mail_tags(%s,%s)', self.job, claimed['template_version'])}
            message.update(reply)
            return self.value('SELECT appointment_system.entry_begin_email_send(%s,%s,%s,%s)', self.job,
                              claimed['lease_token'], Jsonb(message), 'e' * 64)
        self.assertEqual(installation, 'practice@example.test')
        for refused in ({}, {'reply_to': None}, {'reply_to': 'someone@example.test'}, {'reply_to': installation.upper()}):
            with self.subTest(reply=refused):
                self.assertIsNone(begin(**refused))
        begun = begin(reply_to=installation)
        self.assertEqual(begun['message_snapshot']['reply_to'], installation)
        self.assertEqual(begun['message_hash'], 'e' * 64)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class StepSixValidation(unittest.TestCase):
    """P4 A2's version 1/2 half: the move's step 6 still validates an unconverted document (`validate_business`, its
    version 2 arm `validate_business_v2` and the version 1 arm), and a 1.x document never turned the SMS code on."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])

    def valid(self, document):
        return self.target.scalar('SELECT appointment_system.validate_business(' + literal(document) + '::jsonb);')

    def test_sms_true_is_refused_on_a_version_1_and_a_version_2_document(self):
        documents = {1: business(), 2: json.loads((CONVERSION / 'clinic.json').read_text())['saved'],
                     '1 (six services)': json.loads((CONVERSION / 'one-provider-meet-six.json').read_text())['saved']}
        for name, document in documents.items():
            with self.subTest(version=name):
                self.assertEqual(document['version'], 1 if name != 2 else 2)
                self.assertEqual(self.valid(document), 't')
                for value in (True, 'true', 1, None):
                    changed = copy.deepcopy(document)
                    changed['booking_verification']['sms'] = value
                    self.assertEqual(self.valid(changed), 'f', value)
                missing = copy.deepcopy(document)
                del missing['booking_verification']['sms']
                self.assertEqual(self.valid(missing), 'f')


class OldEnquiry(OldRowFixture):
    """P4 D9's other reader: `entry_claim_enquiry_delivery` (055:2000, line 36) gives an old general message's job its
    own 1.x payload, never `message_interest_email_payload`. And the contact send's restore fence (editor pass 03 F-2,
    075): the claim hands over the generation it was made under, and `entry_begin_contact_send` lets through only that."""

    PAYLOAD = {'name': 'Synthetic Writer', 'email': 'writer@example.test', 'phone': '+919999999996',
               'subject': 'A saved question', 'message': 'Please call me back.', 'source': 'contact',
               'service_interest': None, 'kind': 'contact', 'dob': '', 'location': ''}

    def old_message(self):
        """A verified 1.x contact message as 1.x stored it (`contact.py` `EnquiryInput`, its body without the request id),
        with its acknowledgement job; returns the job's id."""
        request, job = str(uuid4()), str(uuid4())
        self.connection.execute("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "')")
        old_rows.write(self.connection, 'enquiries', [{
            'request_id': request, 'email_key': 'a' * 64, 'receipt_digest': 'b' * 64, 'request_fingerprint': 'c' * 64,
            'payload': self.PAYLOAD, 'code_expires_at': '2026-10-01T10:15:00+00:00',
            'resend_after': '2026-10-01T10:01:00+00:00', 'created_at': '2026-10-01T10:00:00+00:00',
            'verified_at': '2026-10-01T10:05:00+00:00'}])
        old_rows.write(self.connection, 'enquiry_delivery_jobs', [{
            'id': job, 'request_id': request, 'kind': 'acknowledgement', 'generation': 0,
            'deadline_at': datetime.now(timezone.utc).replace(year=2031).isoformat()}])
        return job

    def claim(self):
        return self.value("SELECT appointment_system.entry_claim_enquiry_delivery('email')")

    def begin(self, claimed, generation):
        """The worker's first send of a claim, its sealed message 120 characters (`storage.py` passes the claim's own revision
        and render)."""
        return self.value('SELECT appointment_system.entry_begin_contact_send(%s,%s,%s,%s,%s,%s,%s)', claimed['id'],
                          claimed['lease_token'], 'e' * 120, 'd' * 64, claimed['observed_product_revision'],
                          generation, claimed['render_version'])

    def job(self, job):
        return self.value("SELECT jsonb_build_object('state',state,'error',last_error_code,'lease',lease_token,"
                          "'revision',product_revision,'generation',product_generation,'sent',first_attempt_at IS NOT NULL)"
                          ' FROM appointment_system.enquiry_delivery_jobs WHERE id=%s', job)

    def restore(self):
        """A restore over the maintenance path (the barrier, 064): a new generation; returns it."""
        snapshot = self.value('SELECT appointment_system.control_snapshot()')
        done = self.value('SELECT appointment_system.control_restore_barrier(%s,%s::jsonb)', str(uuid4()), Jsonb(snapshot))
        self.assertNotEqual(done['snapshot']['restore_generation'], snapshot['restore_generation'])
        return done['snapshot']['restore_generation']

    def test_the_claim_hands_over_the_1x_payload_unchanged(self):
        job = self.old_message()
        state = self.value('SELECT to_jsonb(s) FROM appointment_system.control_product_state s')
        claimed = self.claim()
        self.assertEqual((claimed['id'], claimed['state'], claimed['attempts'], claimed['destination']),
                         (job, 'processing', 1, 'writer@example.test'))
        self.assertEqual(claimed['payload'], self.PAYLOAD)
        self.assertEqual(instant(claimed['verified_at']), '2026-10-01T10:05:00+00:00')
        # Booking is off on a copy of the template (the move's window): the first render is version 3's. The generation
        # is the one the claim was made under (075; it was null before, a key the snapshot does not carry).
        self.assertEqual((claimed['render_version'], claimed['observed_product_revision'], claimed['observed_product_generation'],
                          claimed['code_format'], claimed['code_ciphertext']),
                         (3, state['revision'], state['restore_generation'], 'v1', None))
        self.assertEqual(claimed['observed_product_generation'], claimed['claim_generation'])
        self.assertEqual(instant(claimed['code_expires_at']), '2026-10-01T10:15:00+00:00')

    def test_without_a_restore_the_first_send_goes_through_and_stamps_the_generation(self):
        job = self.old_message()
        self.connection.execute('SELECT appointment_system.configure_mail_connection(%s,20,600)', (Jsonb(MAIL),))
        state = self.value('SELECT to_jsonb(s) FROM appointment_system.control_product_state s')
        claimed = self.claim()
        self.assertIsNotNone(self.begin(claimed, claimed['observed_product_generation']))
        self.assertEqual(self.job(job), {'state': 'processing', 'error': None, 'lease': claimed['lease_token'],
                                         'revision': state['revision'], 'generation': state['restore_generation'],
                                         'sent': True})

    def test_a_claim_made_before_a_restore_never_sends(self):
        job = self.old_message()
        self.connection.execute('SELECT appointment_system.configure_mail_connection(%s,20,600)', (Jsonb(MAIL),))
        before = self.claim()
        after = self.restore()
        self.assertNotEqual(before['observed_product_generation'], after)
        # The claim, then the restore (its generation bumps), then begin: refused. The barrier already ended the lease
        # (064), so nothing is sent or stamped and the job waits for a fresh claim.
        self.assertIsNone(self.begin(before, before['observed_product_generation']))
        self.assertEqual(self.job(job), {'state': 'delivery_unknown', 'error': None, 'lease': None, 'revision': None,
                                         'generation': None, 'sent': False})
        # A fresh claim under the new generation, sent with the generation of the claim made before the restore, or
        # with none (what every send carried before 075): the fence puts it back, nothing sent or stamped.
        for generation in (before['observed_product_generation'], None):
            with self.subTest(generation=generation):
                again = self.claim()
                self.assertEqual((again['id'], again['observed_product_generation'], again['claim_generation']),
                                 (job, after, after))
                self.assertIsNone(self.begin(again, generation))
                self.assertEqual(self.job(job), {'state': 'pending', 'error': 'message_policy_changed', 'lease': None,
                                                 'revision': None, 'generation': None, 'sent': False})
        # Its own generation goes through, and is the one stamped (the last error stays until the send is finished).
        last = self.claim()
        self.assertIsNotNone(self.begin(last, last['observed_product_generation']))
        self.assertEqual(self.job(job), {'state': 'processing', 'error': 'message_policy_changed', 'lease': last['lease_token'],
                                         'revision': last['observed_product_revision'], 'generation': after, 'sent': True})
