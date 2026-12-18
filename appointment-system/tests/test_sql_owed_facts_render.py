"""P4 O3 review (a) M9 and O1 A1/A3 (chunk 03, lane T2): the facts the database freezes render, for every kind it
queues, through the real claim and the real pack code, on a real database.

Every booking kind (confirmed, moved, cancelled, for the visitor and for her), her payment review, the team's "Meet
waiting" notice and its payment-account notices are made by the database's own events, claimed by
`entry_claim_message_job` exactly as the message lane claims them, and rendered by `message_pack.render` with the pack
revision each row froze (`message_pack_at`). Each renders without a missing gap and carries its own facts: the booking
number, her name, the service's frozen names (A1), the payment review's reference in every channel (A3); a course interest's thank-you and her notice; and the visitor's
code SMS, its values opened from the sealed row as the verification lane opens them. All invented.
"""
import json
import re
from uuid import uuid4

from appointment_system import message_pack
from appointment_system.phone_code import open_values
from tools.checks.sql_target import literal
from .test_sql_meet_v3 import MEET
from . import test_owed_p4_message_delivery as delivery
from . import test_sql_owed_interests as interests
from . import test_sql_owed_outbox_events as events
from . import test_sql_owed_phone_code as phone_code
from .test_sql_owed_outbox_events import UID, EventsFixture


def grouped(number):
    return number[:4] + ' ' + number[4:]


class FactsToRender(EventsFixture):
    account = events.Others.account

    def claim_all(self):
        claimed = []
        while True:
            job = self.db.value("SELECT appointment_system.entry_claim_message_job('messages');")
            if job is None:
                return claimed
            claimed.append(job)

    def render(self, job):
        pack = message_pack.from_store(self.db.value('SELECT appointment_system.message_pack_at(' + str(job['pack_revision']) + ');'))
        self.assertEqual(pack.revision, job['pack_revision'])
        subject = {key: value for key, value in job.items() if key != 'values_ciphertext'}
        subject['values'] = None
        return json.dumps(message_pack.render(pack, subject), ensure_ascii=False)

    def meeting(self, booking, revision=1, state='ready', uid=UID):
        # One event id per booking and revision (the fixture's is one per revision).
        self.db.sql('INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,meet_url,ical_uid) '
                    'VALUES(' + literal(booking) + ',' + str(revision) + ',' + literal('synthetic-event-' + booking + '-' + str(revision)) +
                    ',' + literal(state) + ',' + (literal(MEET) if state == 'ready' else 'NULL') + ',' + literal(uid) +
                    ') ON CONFLICT(booking_id,booking_revision) DO UPDATE SET state=excluded.state,meet_url=excluded.meet_url;')

    def age(self, booking):
        # Arranged past the identity guard: a row's queue time is fixed, and the notice waits thirty minutes from it.
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.message_jobs SET created_at=created_at-interval '31 minutes' WHERE booking_id=" +
                    literal(booking) + ';')

    def test_every_booking_kind_her_review_and_the_team_s_notices_render_from_their_frozen_facts(self):
        confirmed = self.paid()['booking']
        self.meeting(confirmed, 1, 'ready')
        moved = self.paid(order='order_two', payment='pay_two', start=self.at('10:00', self.local_day(3)))
        self.meeting(moved['booking'], 1, 'waiting')
        self.assertEqual(self.move(moved, '11:00')['code'], 'rescheduled')
        self.meeting(moved['booking'], 2, 'ready')
        cancelled = self.paid(order='order_three', payment='pay_three', start=self.at('10:00', self.local_day(4)))
        self.assertEqual(self.cancel(cancelled)['code'], 'cancelled')
        self.email_job(confirmed, 'payment_review', 'resource', event='pay_ReviewOne:additional_payment')
        waiting = self.paid(order='order_four', payment='pay_four', start=self.at('10:00', self.local_day(5)))['booking']
        self.age(waiting)
        self.account('credentials_refused')
        self.account('account_mismatch')
        self.account(None)
        self.account('host_keys_missing')

        claimed = self.claim_all()
        kinds = {}
        for job in claimed:
            kinds.setdefault(job['kind'], set()).add(job['channel'])
        self.assertEqual(kinds, {'booking': {'sms', 'whatsapp'}, 'bookingTeacher': {'sms', 'whatsapp'},
                                 'moved': {'sms', 'whatsapp'}, 'movedTeacher': {'sms', 'whatsapp'},
                                 'cancelled': {'sms', 'whatsapp'}, 'cancelledTeacher': {'sms', 'whatsapp'},
                                 'paymentReview': {'sms', 'whatsapp'}, 'teamNotice': {'email'}})
        self.assertEqual(sorted(job['state'] for job in claimed if job['kind'] == 'teamNotice'),
                         ['account+mismatch', 'account+nokeys', 'account+refused', 'meetwait'])
        names = self.document['services'][0]['names']['en']
        for job in claimed:
            with self.subTest(kind=job['kind'], channel=job['channel'], state=job['state']):
                text = self.render(job)
                self.assertIsNone(re.search(r'\{[A-Za-z][A-Za-z0-9]*\}', text), text[:300])
                booking = job.get('booking') or job.get('booking_id')
                if job['kind'] == 'teamNotice' and job['state'] == 'meetwait':
                    # A1: the notice names the booking and its frozen service, and nothing of the visitor.
                    self.assertIn(grouped(self.booking(waiting)['booking_number']), text)
                    self.assertIn(names, text)
                    self.assertNotIn('Synthetic Visitor', text)
                elif job['kind'] == 'teamNotice':
                    # Her payment account's notices name her, never a key or the visitor.
                    self.assertIn('Asha', text)
                    self.assertNotIn('Synthetic', text)
                else:
                    row = self.booking(booking)
                    rendered = json.loads(text)
                    # The facts frozen from the booking: its number (WhatsApp's header, grouped by fours), the fee, the
                    # visitor's name in the visitor's kinds, and her Meet's code on the visitor's WhatsApp once it is made.
                    if job['channel'] == 'whatsapp':
                        self.assertEqual(rendered['header'], [grouped(row['booking_number'])])
                    self.assertIn(grouped(row['booking_number']) if job['kind'] == 'paymentReview' else '600', text)
                    if job['recipient'] == 'visitor':
                        self.assertIn('Synthetic', text)
                    if job['channel'] == 'whatsapp' and job['kind'] in ('booking', 'moved'):
                        self.assertEqual(rendered['buttons'], [MEET.rsplit('/', 1)[1]])
                if job['kind'] == 'paymentReview':
                    # A3: the payment under review, from the review's event key, in every channel; never the accepted one.
                    self.assertEqual(job['snapshot']['review'], {'payment_id': 'pay_ReviewOne', 'reason': 'additional_payment'})
                    self.assertIn('pay_ReviewOne', text)
                    self.assertNotIn('pay_synthetic', text)


class FormatThreeReceiptCopy(EventsFixture):
    """O1 A2: a format 3 booking has no receipt copy; the database answers `copy_unavailable` and queues nothing."""

    def test_a_format_3_booking_s_copy_is_unavailable(self):
        booking = self.paid()
        before = self.emails(booking['booking'])

        def copy(receipt, ready=True):
            return self.db.value('SELECT appointment_system.request_receipt_copy(' + ','.join([
                literal(booking['draft']['request']), literal(receipt), literal(str(uuid4())), '1',
                literal({'email': 'copy@example.test', 'sending_ready': ready}) + '::jsonb']) + ');', role='appointment_system_web')
        # The control: a wrong receipt is refused before the format is looked at.
        self.assertNotEqual(copy('f' * 64)['code'], 'copy_unavailable')
        for ready in (True, False):
            with self.subTest(ready=ready):
                answer = copy(booking['draft']['receipt'], ready)
                self.assertEqual(answer['code'], 'copy_unavailable', answer)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_receipt' AND booking_id=" +
                                        literal(booking['booking']) + ';'), '0')
        self.assertEqual(self.emails(booking['booking']), before)


def claim_and_render(case, lane, values=None):
    """Every job of `lane` claimed as the lane claims it, each rendered with the pack revision it froze."""
    rendered = []
    while True:
        job = case.db.value('SELECT appointment_system.entry_claim_message_job(' + literal(lane) + ');')
        if job is None:
            return rendered
        pack = message_pack.from_store(case.db.value('SELECT appointment_system.message_pack_at(' + str(job['pack_revision']) + ');'))
        subject = {key: value for key, value in job.items() if key != 'values_ciphertext'}
        subject['values'] = values(job) if values else None
        text = json.dumps(message_pack.render(pack, subject), ensure_ascii=False)
        case.assertIsNone(re.search(r'\{[A-Za-z][A-Za-z0-9]*\}', text), text[:300])
        rendered.append((job, text))


class InterestToRender(interests.InterestFixture):
    """M9: a course interest's two kinds, for the visitor and for her, from the facts 053 froze."""

    def test_the_interest_kinds_render_from_their_frozen_facts(self):
        self.everything()
        self.notify()
        request = self.request()
        self.received(request)
        rendered = claim_and_render(self, 'messages')
        self.assertEqual(sorted((job['kind'], job['channel']) for job, _ in rendered),
                         [('enqAck', 'sms'), ('enqAck', 'whatsapp'), ('enqTeacher', 'sms'), ('enqTeacher', 'whatsapp')])
        for job, text in rendered:
            with self.subTest(kind=job['kind'], channel=job['channel']):
                self.assertEqual(job['snapshot']['request_id'], request['id'])
                # Both name the visitor and the course by the names frozen with the interest.
                self.assertIn('Synthetic Visitor', text)
                self.assertIn(job['snapshot']['course']['names'][job['language']], text)


class CodeToRender(phone_code.PhoneCodeFixture):
    """M9: the visitor's code SMS, its values opened from the sealed row as the verification lane opens them."""

    def test_the_code_sms_renders_its_own_code(self):
        keys = delivery.code_keys()
        answer = self.start(self.context())
        challenge = answer['challenge']
        # The row's values sealed for its challenge with the lane's own keys (arranged: the fixture's start sends a stand-in).
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.message_jobs SET values_ciphertext=" +
                    literal(keys.values.seal(challenge, '482193')) + " WHERE subject='code';")
        rendered = claim_and_render(self, 'verification_sms', lambda job: open_values(keys, job))
        self.assertEqual([(job['kind'], job['channel'], job['snapshot']['challenge_id']) for job, _ in rendered],
                         [('code', 'sms', challenge)])
        self.assertIn('482193', rendered[0][1])
