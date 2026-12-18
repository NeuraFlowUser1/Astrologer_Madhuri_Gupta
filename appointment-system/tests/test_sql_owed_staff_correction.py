"""Owed by P4 J6 (with P3 H1) (chunk 03, lane T2): the staff's contact correction of a direct booking, at its running
definition (`entry_studio_support_change`, re-made by 078), on a real database.

Chunk 04 (RD-89, plan A2): the per-number limit is gone, so a direct booking corrected to a number that already holds
open direct bookings is corrected like any other: at a new revision with a new Meet, its messages and its confirmation
email again, and `phone_grant_unbound` stays 0; and a correction no longer waits on a lock on the new number. Chunk 04
(RD-92, for lane K's private link): every correction raises the booking's `link_epoch` by one. An online booking's
correction keeps its own rule (its verified payment). The Python half (a direct booking named with no payment id) is
`test_owed_p4_checkout_correction`. All invented.
"""
import time
from uuid import uuid4

from appointment_system.backup.database import INVARIANTS
from tools.checks.sql_target import literal
from . import test_sql_owed_p3_direct_checkout as direct
from .owed_outbox import OutboxFixture
from .test_sql_owed_outbox_events import CONFIRMED

OTHER = '+919876543213'


class Correction(direct.DirectFixture, OutboxFixture):
    # The direct fixture's `jobs(booking)` is another reader; the outbox's own is called by name.
    def kinds(self, booking, revision):
        return [(row['kind'], row['recipient'], row['channel'], row['revision'], row['state'])
                for row in OutboxFixture.jobs(self, 'booking_id=' + literal(booking) + ' AND revision=' + str(revision))]

    def setUp(self):
        super().setUp()
        self.everything()
        self.go_direct()

    def correct(self, booking, phone, *, revision=1, payment=None, email='visitor@example.test', operation=None):
        return self.staff('studio_support_change', operation or str(uuid4()), booking['draft']['request'], revision,
                          'contact_correction', 'Synthetic correction', payment, email, phone)

    def written(self, booking):
        """Everything a correction writes about one booking."""
        return self.db.value('SELECT jsonb_build_object('
                             "'booking',(SELECT jsonb_build_array(phone,email,revision,receipt_revoked_at) FROM appointment_system.bookings WHERE id=" +
                             literal(booking['booking']) + "),'recoveries',(SELECT count(*) FROM appointment_system.receipt_recoveries WHERE request_id=" +
                             literal(booking['draft']['request']) + "),'delivery',(SELECT count(*) FROM appointment_system.delivery_jobs WHERE booking_id=" +
                             literal(booking['booking']) + "),'messages',(SELECT count(*) FROM appointment_system.message_jobs WHERE booking_id=" +
                             literal(booking['booking']) + '));')

    def epoch(self, booking):
        return int(self.db.scalar('SELECT link_epoch FROM appointment_system.bookings WHERE id=' + literal(booking['booking']) + ';'))

    def test_a_number_with_open_direct_bookings_is_corrected_like_any_other(self):
        made = self.booked(2, email='visitor@example.test')
        self.booked(3, phone=OTHER)
        self.booked(4, phone=OTHER)
        self.assertEqual(self.epoch(made), 1)
        # Chunk 04 (RD-89): the number's two open direct bookings no longer count; corrected at revision 2, with a new
        # Meet, the messages and the confirmation email again.
        answer = self.correct(made, OTHER)
        self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', 2), answer)
        self.assertEqual(self.booking(made['booking'])['phone'], OTHER)
        self.assertEqual(self.epoch(made), 2)
        self.assertEqual(self.kinds(made['booking'], revision=2), [(kind, who, channel, 2, state) for kind, who, channel, _, state in CONFIRMED])
        [again] = OutboxFixture.jobs(self, "revision=2 AND kind='booking' AND channel='sms' AND booking_id=" + literal(made['booking']))
        self.assertEqual(again['snapshot']['change_kind'], 'contact_corrected')
        delivery = self.db.value("SELECT jsonb_agg(jsonb_build_array(kind,recipient_role) ORDER BY kind,recipient_role) FROM "
                                 'appointment_system.delivery_jobs WHERE booking_revision=2 AND booking_id=' + literal(made['booking']) + ';')
        self.assertIn(['booking_calendar', 'calendar'], delivery)
        self.assertIn(['booking_ack', 'customer'], delivery)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE kind='booking_cancelled' AND "
                                        "recipient_role='calendar' AND booking_revision=1 AND booking_id=" + literal(made['booking']) + ';'), '1')
        self.assertEqual(int(self.db.value(INVARIANTS)['phone_grant_unbound']), 0)

        # A second correction (another number) raises the link epoch again; a replay of it changes nothing.
        operation = str(uuid4())
        answer = self.correct(made, '+919876543299', revision=2, operation=operation)
        self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', 3), answer)
        self.assertEqual(self.correct(made, '+919876543299', revision=2, operation=operation)['revision'], 3)
        self.assertEqual(self.epoch(made), 3)
        self.assertEqual(int(self.db.value(INVARIANTS)['phone_grant_unbound']), 0)

    def test_the_correction_takes_no_lock_on_the_new_number(self):
        made = self.booked(2, email='visitor@example.test')
        self.booked(3, phone=OTHER)
        lock = "SELECT pg_advisory_xact_lock(hashtextextended('direct-phone:" + OTHER + "',0));"
        thread, outcome = self.holding(lock + self.reserve_statement(self.admitted(self.direct_draft(4, phone=OTHER)), account=False),
                                       role=direct.WEB, seconds=3)
        started = time.monotonic()
        answer = self.correct(made, OTHER)
        waited = time.monotonic() - started
        self.assertIn('"code": "reserved"', self.committed(thread, outcome).replace('":"', '": "'))
        # Chunk 04 (RD-89): a transaction holding the lock the per-number count took no longer holds a correction back.
        self.assertLess(waited, 2.0)
        self.assertEqual(answer['code'], 'contact_corrected', answer)

    def admitted(self, draft):
        self.assertEqual(self.admit(draft), 'pending')
        return draft

    def test_an_online_booking_s_correction_keeps_its_rule(self):
        self.booked(2, phone=OTHER)
        self.booked(3, phone=OTHER)
        self.document['providers'][0]['payment']['online'] = True
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        self.connect_account('asha')
        paid = self.paid(start=self.at('10:00', self.local_day(4)))
        # Without its verified payment: refused, as before.
        self.assertEqual(self.correct(paid, OTHER), {'code': 'support_verification_unavailable'})
        # With it: corrected, and the number's direct bookings are never counted against an online one.
        answer = self.correct(paid, OTHER, payment='pay_synthetic')
        self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', 2), answer)
