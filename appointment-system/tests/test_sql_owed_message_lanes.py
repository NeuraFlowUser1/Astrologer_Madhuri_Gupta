"""Tests owed by part 4 (P4 G4; chunk 03, lane T2): the SQL claim and finish of the two message lanes and MSG91's
report, at their running definitions (`entry_claim_message_job` 064, `entry_finish_message_job` and
`entry_note_message_delivery` 053, the `api_` wrappers 053), on a real database.

The claim: one due row, the 90-second lease, the real destination in clear only in the worker's answer (the row keeps
its digest); the closes (another revision or state, after the consultation began, no destination; a code's expired,
verified or replaced challenge is `test_sql_owed_phone_code.CodeSMS`'s); a lost lease -> `delivery_unknown`
(`message_lease_lost`) on every channel and lane, a late finish refused. The finish: its refusals, each outcome, the
values erased on every outcome but `retry`, the two backoff curves, `failed: message_attempt_limit` at the sixth attempt.
The report: web and worker, new once, duplicates and unknown ids ignored, the furthest news kept, nothing due and no
booking changed. All invented.
"""
from decimal import Decimal
import hashlib
from uuid import uuid4

from tools.checks.sql_target import literal
from .owed_outbox import JOB, VISITOR, digest
from .sql_settings_v3 import WEB
from .test_sql_owed_outbox_events import EventsFixture

WORKER = 'abs_worker'
CIPHER = 'c' * 120
WORDS = {'template_keys': ['booking.sms.en.000000000000'], 'pack_revision': 1}
LANE_ROW = JOB.replace("'error',last_error_code)", "'error',last_error_code,'attempts',attempts,'lease',lease_token,"
                       "'expires',lease_expires_at,'sent_at',sent_at,'provider',provider_request_id,'redirected',redirected,"
                       "'delivery',delivery)")


class LaneFixture(EventsFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login(" + literal(WORKER) + ",'worker');")

    def setUp(self):
        super().setUp()
        self.booking = self.paid(start=self.at('10:00', self.local_day(3)))['booking']
        self.db.sql('DELETE FROM appointment_system.message_jobs;')
        self.her = self.db.scalar('SELECT appointment_system.message_her_phone(appointment_system.message_her_contact(resource_id)) '
                                  'FROM appointment_system.bookings WHERE id=' + literal(self.booking) + ';')
        self.phone = self.db.scalar('SELECT phone FROM appointment_system.bookings WHERE id=' + literal(self.booking) + ';')

    def pending(self, **changes):
        """A due row of the booking (the visitor's SMS unless changed), written as the queue would leave it."""
        row = {'subject': 'booking', 'booking_id': self.booking, 'kind': 'booking', 'recipient': 'visitor', 'channel': 'sms',
               'lane': 'messages', 'state': 'pending', 'not_sent_reason': None, 'snapshot': {'format': 3},
               'values_ciphertext': CIPHER, 'next_attempt_at': '2026-01-01T00:00:00+00:00'} | WORDS | changes
        return self.insert(**row)

    def row(self, job):
        return self.db.value('SELECT ' + LANE_ROW + ' FROM appointment_system.message_jobs WHERE id=' + literal(job) + ';')

    def claim(self, lane='messages', role='postgres'):
        name = 'api_claim_message_job' if role == WORKER else 'entry_claim_message_job'
        return self.db.value('SELECT appointment_system.' + name + '(' + literal(lane) + ');', role=role)

    def finish(self, claimed, outcome, request=None, error=None, redirected=None, *, lease=None, role='postgres'):
        name = 'api_finish_message_job' if role == WORKER else 'entry_finish_message_job'
        return self.db.scalar(self.finish_call(name, claimed, outcome, request, error, redirected, lease) + ';', role=role)

    @staticmethod
    def finish_call(name, claimed, outcome, request=None, error=None, redirected=None, lease=None):
        return ('SELECT appointment_system.' + name + '(' + literal(claimed['id']) + ',' +
                literal(lease or claimed['lease_token']) + ',' + literal(outcome) + ',' +
                (literal(request) if request else 'NULL') + ',' + (literal(error) if error else 'NULL') + ',' +
                ('NULL' if redirected is None else str(redirected).lower()) + ')')

    def lapse(self, job):
        """Its lease run out (the worker stopped mid-send)."""
        self.db.sql("UPDATE appointment_system.message_jobs SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=" +
                    literal(job) + ';')

    def due_now(self, job):
        self.db.sql('UPDATE appointment_system.message_jobs SET next_attempt_at=clock_timestamp() WHERE id=' + literal(job) + ';')


class Claim(LaneFixture):
    def test_one_due_row_its_lease_and_its_destination_only_in_the_answer(self):
        later = self.pending(recipient='her', kind='bookingTeacher', next_attempt_at='2026-01-02T00:00:00+00:00')
        first = self.pending()
        self.pending(event_key='synthetic:future', next_attempt_at='2999-01-01T00:00:00+00:00')
        claimed = self.claim(role=WORKER)
        self.assertEqual((claimed['id'], claimed['destination'], claimed['attempts'], claimed['values_ciphertext']),
                         (first, self.phone, 1, CIPHER))
        row = self.row(first)
        self.assertEqual((row['state'], row['attempts'], row['lease'], row['digest']),
                         ('processing', 1, claimed['lease_token'], digest(self.phone)))
        self.assertEqual(digest(self.phone), hashlib.sha256(self.phone.encode()).hexdigest())
        seconds = float(self.db.scalar('SELECT extract(epoch FROM lease_expires_at-clock_timestamp()) FROM appointment_system.message_jobs '
                                       'WHERE id=' + literal(first) + ';'))
        self.assertTrue(80 < seconds <= 90, seconds)
        # The number is in no column of the row: only its digest.
        self.assertNotIn(self.phone, self.db.scalar('SELECT to_jsonb(j)::text FROM appointment_system.message_jobs j WHERE id=' +
                                                    literal(first) + ';'))
        # The next claim takes the next due row (hers), then nothing is due (the leased row and the future row wait).
        second = self.claim(role=WORKER)
        self.assertEqual((second['id'], second['destination']), (later, self.her))
        self.assertIsNone(self.claim(role=WORKER))
        # Only the worker reaches the claim; an unknown lane answers nothing.
        for login, allowed in ((WORKER, 't'), (WEB, 'f'), ('appointment_system_public_read_access', 'f')):
            with self.subTest(login=login):
                self.assertEqual(self.db.scalar("SELECT has_function_privilege(" + literal(login) +
                                                ",'appointment_system.api_claim_message_job(text)','EXECUTE');"), allowed)
        for name in ('entry_claim_message_job(text)', 'entry_finish_message_job(uuid,uuid,text,text,text,boolean)'):
            self.assertEqual(self.db.scalar("SELECT has_function_privilege(" + literal(WORKER) + ",'appointment_system." + name +
                                            "','EXECUTE');"), 'f')
        self.assertIsNone(self.claim('email'))
        self.assertIsNone(self.db.value('SELECT appointment_system.entry_claim_message_job(NULL);'))

    def test_the_closes(self):
        cases = {
            'another revision': ({'revision': 2}, 'suppressed', 'message_obsolete_revision'),
            'a cancellation notice for a confirmed booking': ({'kind': 'cancelled'}, 'suppressed', 'message_obsolete_revision'),
            'a payment review at another revision': ({'kind': 'paymentReview', 'revision': 2}, 'processing', None),
        }
        for name, (changes, state, error) in cases.items():
            with self.subTest(case=name):
                self.db.sql('DELETE FROM appointment_system.message_jobs;')
                job = self.pending(event_key='synthetic:' + uuid4().hex, **changes)
                claimed = self.claim()
                self.assertEqual(claimed is not None, state == 'processing')
                row = self.row(job)
                self.assertEqual((row['state'], row['error']), (state, error))
                if state != 'processing':
                    self.assertIsNone(row['values'])
        # A booking cancelled: its confirmation closes, its cancellation notice is sent.
        self.db.sql('DELETE FROM appointment_system.message_jobs;')
        self.db.sql("UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=clock_timestamp() WHERE id=" +
                    literal(self.booking) + ';')
        confirmation = self.pending(event_key='synthetic:confirmation')
        cancellation = self.pending(kind='cancelled', event_key='synthetic:cancellation', next_attempt_at='2026-01-02T00:00:00+00:00')
        self.assertEqual(self.claim()['id'], cancellation)
        self.assertEqual((self.row(confirmation)['state'], self.row(confirmation)['error']), ('suppressed', 'message_obsolete_revision'))

    def test_after_the_consultation_began_and_with_no_destination(self):
        self.db.sql("ALTER TABLE appointment_system.bookings DISABLE TRIGGER USER;"
                    "UPDATE appointment_system.bookings SET created_at=clock_timestamp()-interval '2 hours',hold_expires_at="
                    "clock_timestamp()-interval '90 minutes',starts_at=clock_timestamp()-interval '5 minutes',"
                    "ends_at=clock_timestamp()+interval '40 minutes' WHERE id=" + literal(self.booking) + ';'
                    'ALTER TABLE appointment_system.bookings ENABLE TRIGGER USER;')
        for kind in ('booking', 'bookingTeacher', 'moved', 'movedTeacher'):
            with self.subTest(kind=kind):
                job = self.pending(kind=kind, recipient='her' if kind.endswith('Teacher') else 'visitor',
                                   event_key='synthetic:' + kind)
                self.assertIsNone(self.claim())
                self.assertEqual((self.row(job)['state'], self.row(job)['error']), ('suppressed', 'message_deadline_passed'))
        # A payment review still goes after the start (it is no reminder of the time).
        review = self.pending(kind='paymentReview', recipient='her', event_key='synthetic:review')
        self.assertEqual(self.claim()['id'], review)
        # No destination: the team's address not an address -> not sent, values erased.
        self.db.sql('DELETE FROM appointment_system.message_jobs;')
        before = self.db.scalar("SELECT specification#>>'{owners,agency_email}' FROM appointment_system.installation;")
        self.db.sql("UPDATE appointment_system.installation SET specification=jsonb_set(specification,'{owners,agency_email}',"
                    "'\"not an address\"');")
        self.addCleanup(self.db.sql, "UPDATE appointment_system.installation SET specification=jsonb_set(specification,"
                                     "'{owners,agency_email}'," + literal('"' + before + '"') + ');')
        team = self.pending(subject='team', booking_id=None, kind='teamNotice', recipient='team', channel='email',
                            event_key='synthetic:team', template_keys=['teamNotice.email.en.000000000000'])
        self.assertIsNone(self.claim())
        self.assertEqual((self.row(team)['state'], self.row(team)['reason'], self.row(team)['values']), ('not_sent', 'no_destination', None))

    def test_a_lost_lease_on_every_channel_and_lane_and_a_late_finish(self):
        rows = {'sms': {}, 'whatsapp': {'channel': 'whatsapp', 'template_keys': ['booking.whatsapp.en.000000000000']},
                'email': {'subject': 'team', 'booking_id': None, 'kind': 'teamNotice', 'recipient': 'team', 'channel': 'email',
                          'template_keys': ['teamNotice.email.en.000000000000']}}
        for channel, changes in rows.items():
            with self.subTest(channel=channel):
                self.db.sql('DELETE FROM appointment_system.message_jobs;')
                job = self.pending(event_key='synthetic:' + channel, **changes)
                claimed = self.claim()
                self.assertEqual(claimed['id'], job)
                self.lapse(job)
                self.assertEqual(self.finish(claimed, 'sent', 'request.' + channel), 'f')
                self.assertIsNone(self.claim())
                row = self.row(job)
                self.assertEqual((row['state'], row['error'], row['values'], row['lease'], row['expires']),
                                 ('delivery_unknown', 'message_lease_lost', None, None, None))
                self.assertEqual(self.finish(claimed, 'sent', 'request.' + channel), 'f')
                self.assertEqual(self.row(job)['state'], 'delivery_unknown')
        # The code lane likewise.
        code = self.pending(subject='code', booking_id=None, kind='code', recipient='visitor', lane='verification_sms',
                            event_key='challenge:' + str(uuid4()) + ':1', template_keys=['code.sms.en.000000000000'])
        self.db.sql("UPDATE appointment_system.message_jobs SET state='processing',lease_token=gen_random_uuid(),"
                    "lease_expires_at=clock_timestamp()-interval '1 second',attempts=1 WHERE id=" + literal(code) + ';')
        self.assertIsNone(self.claim('verification_sms'))
        self.assertEqual((self.row(code)['state'], self.row(code)['error'], self.row(code)['values']),
                         ('delivery_unknown', 'message_lease_lost', None))


class Finish(LaneFixture):
    def test_its_refusals(self):
        job = self.pending()
        claimed = self.claim()
        for outcome, request, error in (('done', 'r', None), (None, 'r', None), ('sent', None, None), ('sent', 'two words', None),
                                        ('sent', 'x' * 201, None), ('sent', 'line\nbreak', None), ('failed', None, 'Bad-Code'),
                                        ('failed', None, 'x' * 81), ('not_sent', None, None), ('not_sent', None, 'outage')):
            with self.subTest(outcome=outcome, request=request, error=error):
                statement = ('SELECT appointment_system.entry_finish_message_job(' + literal(job) + ',' + literal(claimed['lease_token']) +
                             ',' + (literal(outcome) if outcome else 'NULL') + ',' + (literal(request) if request else 'NULL') +
                             ',' + (literal(error) if error else 'NULL') + ',NULL);')
                self.failed(statement, 'P0422: invalid message outcome')
        self.assertEqual(self.row(job)['state'], 'processing')
        # Not the current lease, no lease, an unknown row, a row not processing: false, nothing changed.
        self.assertEqual(self.finish(claimed, 'sent', 'r1', lease=str(uuid4())), 'f')
        self.assertEqual(self.db.scalar('SELECT appointment_system.entry_finish_message_job(' + literal(job) +
                                        ",NULL,'sent','r1',NULL,NULL);"), 'f')
        self.assertEqual(self.finish(dict(claimed, id=str(uuid4())), 'sent', 'r1'), 'f')
        self.assertEqual(self.row(job)['state'], 'processing')
        self.assertEqual(self.finish(claimed, 'sent', 'r1', role=WORKER), 't')
        self.assertEqual(self.finish(claimed, 'sent', 'r1', role=WORKER), 'f')

    def test_each_outcome_and_the_values_kept_only_for_a_retry(self):
        expected = {
            ('sent', 'request.1', None): ('sent', None, None, 'request.1'),
            ('delivery_unknown', None, 'provider_timeout'): ('delivery_unknown', None, 'provider_timeout', None),
            ('failed', None, 'template_refused'): ('failed', None, 'template_refused', None),
            ('not_sent', None, 'template_unregistered'): ('not_sent', 'template_unregistered', 'template_unregistered', None),
        }
        for (outcome, request, error), (state, reason, code, provider) in expected.items():
            with self.subTest(outcome=outcome):
                self.db.sql('DELETE FROM appointment_system.message_jobs;')
                job = self.pending()
                claimed = self.claim()
                self.assertEqual(self.finish(claimed, outcome, request, error, True), 't')
                row = self.row(job)
                self.assertEqual((row['state'], row['reason'], row['error'], row['provider'], row['values'], row['lease'],
                                  row['expires'], row['redirected']), (state, reason, code, provider, None, None, None, True))
                self.assertEqual(row['sent_at'] is not None, state == 'sent')
        # Every not_sent reason the sender may give is taken.
        for reason in ('channel_off', 'cell_off', 'not_connected', 'message_pack_missing', 'template_unregistered', 'no_destination',
                       'daily_limit', 'message_mode_missing', 'practice_recipients_missing'):
            with self.subTest(reason=reason):
                self.db.sql('DELETE FROM appointment_system.message_jobs;')
                job = self.pending()
                self.assertEqual(self.finish(self.claim(), 'not_sent', None, reason), 't')
                self.assertEqual(self.row(job)['reason'], reason)
        # A retry keeps the values and the redirect hint unless given.
        self.db.sql('DELETE FROM appointment_system.message_jobs;')
        job = self.pending()
        self.assertEqual(self.finish(self.claim(), 'retry', None, 'provider_outage'), 't')
        row = self.row(job)
        self.assertEqual((row['state'], row['values'], row['error'], row['lease'], row['redirected']),
                         ('pending', CIPHER, 'provider_outage', None, False))

    def curve(self, lane, **changes):
        job = self.pending(lane=lane, **changes)
        delays = []
        for attempt in range(1, 7):
            claimed = self.claim(lane)
            self.assertEqual(claimed['attempts'], attempt)
            # Session 07 (a once-failing check is a finding): the delay counts from the instant the retry was written
            # (`next_attempt_at=clock_timestamp()+delay`, 053), which lies between two clock reads of the same session;
            # a read in a later statement had lost the time between them (119 for 120 under load). Exact, no rounding.
            before, done, after, due = self.db.scalar(
                'SELECT extract(epoch FROM clock_timestamp());' +
                self.finish_call('entry_finish_message_job', claimed, 'retry', None, 'provider_outage') + ';'
                'SELECT extract(epoch FROM clock_timestamp());'
                "SELECT coalesce(extract(epoch FROM next_attempt_at)::text,'none') FROM appointment_system.message_jobs "
                'WHERE id=' + literal(job) + ';').splitlines()
            self.assertEqual(done, 't')
            row = self.row(job)
            if attempt < 6:
                delays.append((Decimal(due) - Decimal(after), Decimal(due) - Decimal(before)))
                self.assertEqual((row['state'], row['values']), ('pending', CIPHER))
                self.due_now(job)
        row = self.row(job)
        self.assertEqual((row['state'], row['error'], row['values'], row['attempts']), ('failed', 'message_attempt_limit', None, 6))
        return delays

    def delays(self, measured, seconds):
        """Each delay exactly `seconds` after the write: within the (after, before) bracket of its clock reads."""
        self.assertEqual(len(measured), len(seconds))
        for (low, high), expected in zip(measured, seconds):
            self.assertTrue(low <= expected <= high, (str(low), expected, str(high)))

    def test_the_backoff_curves_and_the_sixth_attempt(self):
        self.delays(self.curve('messages'), [30, 120, 600, 1800, 7200])
        self.db.sql('DELETE FROM appointment_system.message_jobs;')
        # The code lane: its challenge alive, so the claim does not close it.
        context = self.place_context()
        challenge = self.challenge(context)
        self.delays(self.curve('verification_sms', subject='code', booking_id=None, kind='code', recipient='visitor',
                               event_key='challenge:' + challenge + ':1', template_keys=['code.sms.en.000000000000']),
                    [15, 30, 60, 120, 240])

    def challenge(self, context):
        """A live challenge for the visitor's number (the code lane closes a row without one)."""
        return self.db.scalar('INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,language,'
                              'code_digest,digest_key_id,expires_at,turnstile_at) VALUES(gen_random_uuid(),' + literal(context) + ',' +
                              literal(VISITOR) + ',' + literal(digest(VISITOR)) + ",'en'," + literal('d' * 64) +
                              ",'key1',clock_timestamp()+interval '9 minutes',clock_timestamp()) RETURNING id::text;")
