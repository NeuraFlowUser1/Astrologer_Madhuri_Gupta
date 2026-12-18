"""Tests owed by P4 D4, D5, D6, D10 and D11 (chunk 03, lane T2): what queues the outbox, on a real database (053, 063's
`format3_messages_booking`, 065's `entry_finish_google_delivery`).

D4 the triggers on `bookings` (a payment's confirmation, held / payment review / expired -> confirmed, a booking inserted
confirmed, the staff move, the staff cancel before and at the start, the owner's contact correction, an expired hold, any
other update; earlier revisions' held rows suppressed), on `delivery_jobs` (a payment review to her, once per review), on
`meeting_events` (the held rows released with the Meet and its UID) and on `provider_payment_accounts` (each problem one team
email, the mix-up replacing a problem, no key or visitor detail), and the format 3 gate; D5 held for the Meet (WhatsApp held,
SMS at once, the email at 'infinity' without a deadline, the trigger order, other email kinds suppressed, the release by both
finish forms, no `booking_details`); D6 the 30-minute "Meet waiting" view and its one notice per revision; D10 the agency
copy's gate; D11 `site.channels` and `site.phone_code`. The version 1/2 halves wait for 073 (lane notes). All invented.
"""
import json
from copy import deepcopy
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import HER_WHATSAPP, VISITOR, OutboxFixture, digest
from .sql_public_read import PublicReadFixture
from .test_sql_meet_v3 import MEET, MeetV3Fixture

UID = 'synthetic-uid-0001@google.com'


class EventsFixture(OutboxFixture, MeetV3Fixture):
    def setUp(self):
        super().setUp()
        self.everything()

    def kinds(self, booking, **where):
        clause = ''.join(' AND ' + key + '=' + literal(value) for key, value in where.items())
        return [(row['kind'], row['recipient'], row['channel'], row['revision'], row['state'])
                for row in self.jobs('booking_id=' + literal(booking) + clause)]

    def emails(self, booking):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role,booking_revision,state,"
                             "next_attempt_at='infinity',send_deadline_at IS NULL,last_error_code) ORDER BY kind,recipient_role,"
                             "booking_revision),'[]'::jsonb) FROM appointment_system.delivery_jobs WHERE booking_id=" +
                             literal(booking) + " AND kind IN ('booking_ack','booking_cancelled','payment_review',"
                             "'booking_details','booking_receipt');")

    def held_booking(self, local='10:00', days=2):
        if self.db.scalar("SELECT count(*) FROM appointment_system.google_resources WHERE resource='calendar_asha';") == '0':
            self.calendar('asha')
        answer = self.reserve(self.draft(start=self.at(local, self.local_day(days))))
        self.assertEqual(answer['code'], 'reserved', answer)
        return answer['booking_id']

    def set_state(self, booking, state, extra=''):
        self.db.sql('UPDATE appointment_system.bookings SET state=' + literal(state) + extra + ' WHERE id=' + literal(booking) + ';')

    def meeting(self, booking, revision=1, state='ready', uid=UID):
        self.db.sql('INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,meet_url,ical_uid) '
                    'VALUES(' + literal(booking) + ',' + str(revision) + ',' + literal('synthetic-event-' + str(revision)) + ',' +
                    literal(state) + ',' + (literal(MEET) if state == 'ready' else 'NULL') + ',' +
                    (literal(uid) if uid else 'NULL') + ') ON CONFLICT(booking_id,booking_revision) DO UPDATE SET '
                    'state=excluded.state,meet_url=excluded.meet_url,ical_uid=excluded.ical_uid;')

    def email_job(self, booking, kind, role, revision=1, event=''):
        destination = literal('visitor@example.test') if role == 'customer' else 'NULL'
        self.db.sql('INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key,'
                    'destination) VALUES(gen_random_uuid(),' + literal(booking) + ',' + literal(kind) + ',' + literal(role) + ',' +
                    str(revision) + ',' + literal(event) + ',' + destination + ');')


CONFIRMED = [('booking', 'visitor', 'sms', 1, 'pending'), ('booking', 'visitor', 'whatsapp', 1, 'held'),
             ('bookingTeacher', 'her', 'sms', 1, 'pending'), ('bookingTeacher', 'her', 'whatsapp', 1, 'held')]


class Bookings(EventsFixture):
    """D4: the trigger on `bookings`."""

    def test_a_payment_s_confirmation_queues_the_visitor_s_kind_and_hers_once(self):
        booking = self.paid()['booking']
        self.assertEqual(self.kinds(booking), CONFIRMED)
        # Any other update queues nothing: a contact change without a new revision, a payment note, an erasure.
        before = self.jobs()
        self.db.sql("UPDATE appointment_system.bookings SET email='later@example.test',phone='+919811111111' WHERE id=" +
                    literal(booking) + ';')
        self.db.sql("UPDATE appointment_system.bookings SET full_name='Synthetic Other' WHERE id=" + literal(booking) + ';')
        self.assertEqual(self.jobs(), before)
        # The rule called again for the same event writes nothing more.
        self.assertEqual(self.db.scalar('SELECT appointment_system.queue_format3_messages(\'booking\',' + literal(booking) +
                                        "::uuid,'confirmed');"), '0')

    def test_held_payment_review_and_expired_reach_confirmed_and_an_expired_hold_sends_nothing(self):
        for days, path in enumerate((('confirmed',), ('payment_review', 'confirmed'), ('expired', 'confirmed'), ('expired',)), 2):
            with self.subTest(path=path):
                booking = self.held_booking(days=days)
                for state in path:
                    self.set_state(booking, state)
                expected = CONFIRMED if path[-1] == 'confirmed' else []
                self.assertEqual(self.kinds(booking), expected)

    def test_a_booking_inserted_confirmed_queues_its_confirmation(self):
        direct = self.copy(self.held_booking(), state='confirmed', payment_method='direct', hold_expires_at=None)
        self.assertEqual(self.kinds(direct), CONFIRMED)
        self.assertEqual({row['state_key'] for row in self.of(direct) if row['kind'] == 'booking'}, {'direct'})
        # Inserted in any other state: nothing.
        self.assertEqual(self.kinds(self.copy(self.held_booking('11:00'))), [])

    def test_a_staff_move_queues_moved_with_the_earlier_time_and_suppresses_the_held_rows(self):
        booking = self.paid()
        before = self.booking(booking['booking'])
        self.meeting(booking['booking'], 1, 'waiting')
        self.assertEqual(self.move(booking, '11:00')['code'], 'rescheduled')
        rows = self.kinds(booking['booking'])
        self.assertEqual(rows[:4], [('booking', 'visitor', 'sms', 1, 'pending'), ('booking', 'visitor', 'whatsapp', 1, 'suppressed'),
                                    ('bookingTeacher', 'her', 'sms', 1, 'pending'),
                                    ('bookingTeacher', 'her', 'whatsapp', 1, 'suppressed')])
        self.assertEqual(rows[4:], [('moved', 'visitor', 'sms', 2, 'pending'), ('moved', 'visitor', 'whatsapp', 2, 'held'),
                                    ('movedTeacher', 'her', 'sms', 2, 'pending'), ('movedTeacher', 'her', 'whatsapp', 2, 'held')])
        suppressed = self.jobs("booking_id=" + literal(booking['booking']) + " AND state='suppressed'")
        self.assertEqual({row['error'] for row in suppressed}, {'message_obsolete_revision'})
        moved = self.only("kind='moved' AND channel='sms'")
        self.assertEqual(moved['snapshot']['previous']['revision'], 1)
        self.assertEqual(moved['snapshot']['change_kind'], 'rescheduled')
        self.assertEqual(self.db.scalar('SELECT ' + literal(moved['snapshot']['previous']['starts_at']) + '::timestamptz=' +
                                        literal(before['starts_at']) + '::timestamptz;'), 't')
        # The held confirmation email of revision 1 is suppressed too; revision 2's waits for its Meet.
        acks = [row for row in self.emails(booking['booking']) if row[0] == 'booking_ack']
        self.assertTrue(acks)
        self.assertEqual({(row[2], row[3], row[6]) for row in acks if row[2] == 1}, {(1, 'suppressed', 'email_obsolete_revision')})
        self.assertTrue(all(row[3] == 'pending' and row[4] for row in acks if row[2] == 2))

    def test_a_staff_cancel_before_the_start_queues_cancelled_and_one_at_the_start_nothing(self):
        booking = self.paid()
        self.assertEqual(self.cancel(booking)['code'], 'cancelled')
        rows = self.kinds(booking['booking'])
        # The staff cancel raises the revision (its own record); the cancelled kinds go at once, SMS and WhatsApp alike.
        self.assertEqual(rows[4:], [('cancelled', 'visitor', 'sms', 2, 'pending'), ('cancelled', 'visitor', 'whatsapp', 2, 'pending'),
                                    ('cancelledTeacher', 'her', 'sms', 2, 'pending'),
                                    ('cancelledTeacher', 'her', 'whatsapp', 2, 'pending')])
        self.assertEqual([row[4] for row in rows[:4]], ['pending', 'suppressed', 'pending', 'suppressed'])
        # "Didn't take place": cancelled at or after the start sends nothing (063).
        other = self.paid(order='order_two', payment='pay_two', start=self.at('11:00'))['booking']
        self.set_state(other, 'cancelled', ',cancelled_at=starts_at')
        self.assertEqual([row[0] for row in self.kinds(other)], ['booking'] * 2 + ['bookingTeacher'] * 2)

    def test_the_owner_s_contact_correction_queues_the_confirmation_again_at_the_new_revision(self):
        booking = self.paid()
        answer = self.staff('studio_support_change', str(uuid4()), booking['draft']['request'], 1, 'contact_correction',
                            'Synthetic correction', 'pay_synthetic', 'corrected@example.test', '+919876543299')
        self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', 2))
        rows = self.kinds(booking['booking'], revision=2)
        self.assertEqual(rows, [(kind, who, channel, 2, state) for kind, who, channel, _, state in CONFIRMED])
        again = self.only("revision=2 AND kind='booking' AND channel='sms'")
        self.assertEqual((again['digest'], again['snapshot']['change_kind']), (digest('+919876543299'), 'contact_corrected'))
        self.assertEqual([row[4] for row in self.kinds(booking['booking'], revision=1)], ['pending', 'suppressed', 'pending', 'suppressed'])

    def test_versions_1_and_2_never_queue(self):
        older = self.place_booking('asha')                                     # inserted confirmed, no settings_version
        self.assertEqual(self.booking(older)['state'], 'confirmed')
        self.set_state(older, 'cancelled', ',cancelled_at=clock_timestamp()')
        self.assertEqual(self.kinds(older), [])
        for event in ('confirmed', 'moved', 'cancelled', 'contact_corrected', 'payment_review'):
            self.assertEqual(self.db.scalar('SELECT appointment_system.queue_format3_messages(\'booking\',' + literal(older) +
                                            '::uuid,' + literal(event) + ');'), '0')
        self.assertEqual(self.kinds(older), [])

    def test_unknown_events_and_forms_are_refused(self):
        booking = self.paid()['booking']
        for statement in ("queue_format3_messages('booking'," + literal(booking) + "::uuid,'refunded')",
                          "queue_format3_messages('visitor',NULL,'interest')",
                          "queue_format3_booking(" + literal(booking) + "::uuid,'meeting_ready',NULL,'')",
                          "queue_team_notice('angry',NULL,'x','{}'::jsonb)", "queue_team_notice('refused',NULL,'','{}'::jsonb)",
                          "queue_team_notice('refused',NULL,NULL,'{}'::jsonb)"):
            with self.subTest(statement=statement):
                self.failed('SELECT appointment_system.' + statement + ';', 'P0422: invalid ')


class Others(EventsFixture):
    """D4: the triggers on `delivery_jobs`, `meeting_events` and `provider_payment_accounts`."""

    def test_a_payment_review_to_her_queues_payment_review_once_per_review(self):
        booking = self.paid()['booking']
        self.email_job(booking, 'payment_review', 'resource', event='review-one')
        self.email_job(booking, 'payment_review', 'resource', event='review-two')
        # The site's own address (`client`) is routed to her for format 3 (038), so it is her review too; the agency's is not.
        self.email_job(booking, 'payment_review', 'client', event='review-three')
        self.assertEqual(self.db.scalar("SELECT recipient_role FROM appointment_system.delivery_jobs WHERE event_key='review-three';"),
                         'resource')
        self.email_job(booking, 'payment_review', 'agency', event='review-four')
        rows = self.jobs("kind='paymentReview'")
        self.assertEqual(sorted((row['event'], row['channel'], row['recipient'], row['state']) for row in rows),
                         [(event, channel, 'her', 'pending') for event in ('payment_review:review-one', 'payment_review:review-three',
                                                                         'payment_review:review-two')
                          for channel in ('sms', 'whatsapp')])
        self.assertTrue(all('review' in row['snapshot'] for row in rows))
        # A version 1/2 booking's review: nothing.
        older = self.place_booking('asha', state='payment_review')
        self.email_job(older, 'payment_review', 'resource', event='review-five')
        self.assertEqual(self.jobs('booking_id=' + literal(older)), [])

    def test_her_meet_releases_the_held_rows_with_its_link_and_uid(self):
        booking = self.paid()['booking']
        self.meeting(booking, 1, 'waiting')
        self.assertEqual([row[4] for row in self.kinds(booking)], ['pending', 'held', 'pending', 'held'])
        self.meeting(booking, 1, 'ready')
        rows = self.of(booking)
        self.assertEqual([row['state'] for row in rows], ['pending'] * 4)
        released = [row for row in rows if row['channel'] == 'whatsapp']
        self.assertEqual({(row['snapshot']['booking']['meet_url'], row['snapshot']['ical_uid']) for row in released}, {(MEET, UID)})
        self.assertTrue(all(row['due'] for row in released))
        # The SMS rows were sent at once and keep their facts.
        self.assertEqual({row['snapshot']['booking']['meet_url'] for row in rows if row['channel'] == 'sms'}, {None})
        # Ready again, or a meeting of an earlier revision: nothing more.
        self.meeting(booking, 1, 'ready', uid='synthetic-uid-0002@google.com')
        self.assertEqual(self.of(booking), rows)
        self.assertEqual(self.db.scalar('SELECT appointment_system.release_format3_messages(' + literal(booking) + '::uuid,0);'), '0')

    def test_a_release_for_a_revision_no_longer_the_booking_s_suppresses_instead(self):
        booking = self.paid()
        self.db.sql("UPDATE appointment_system.bookings SET revision=2 WHERE id=" + literal(booking['booking']) + ';')
        self.assertEqual([row[4] for row in self.kinds(booking['booking'])], ['pending', 'suppressed', 'pending', 'suppressed'])
        self.meeting(booking['booking'], 1, 'ready')
        self.assertEqual([row[4] for row in self.kinds(booking['booking'])], ['pending', 'suppressed', 'pending', 'suppressed'])

    def account(self, problem, *, check=True):
        recheck = "clock_timestamp()+interval '1 hour'" if problem in ('credentials_refused', 'host_keys_missing') else 'NULL'
        return self.db.sql('UPDATE appointment_system.provider_payment_accounts SET problem=' +
                           (literal(problem) if problem else 'NULL') + ',problem_at=' + ('clock_timestamp()' if problem else 'NULL') +
                           ',next_check_at=' + recheck + " WHERE provider_id='asha' AND state='active';", check=check)

    def test_each_account_problem_is_one_team_email_with_no_key_or_visitor_detail(self):
        account = self.db.scalar("SELECT id FROM appointment_system.provider_payment_accounts WHERE provider_id='asha' AND state='active';")
        self.paid()
        self.account('credentials_refused')
        self.account('account_mismatch')
        self.account('account_mismatch')
        self.account(None)
        self.account('host_keys_missing')
        notices = self.jobs("subject='team'")
        self.assertEqual([(row['state_key'], row['snapshot']['problem'], row['provider'], row['state']) for row in notices],
                         [('account+refused', 'credentials_refused', 'asha', 'pending'),
                          ('account+mismatch', 'account_mismatch', 'asha', 'pending'),
                          ('account+nokeys', 'host_keys_missing', 'asha', 'pending')])
        self.assertTrue(all(row['event'].startswith('account:' + account + ':') for row in notices))
        text = json.dumps(notices)
        for secret in ('SyntheticMerchant', 'fixture', 'Synthetic Visitor', VISITOR, HER_WHATSAPP, 'order_synthetic', 'pay_synthetic'):
            self.assertNotIn(secret, text)
        self.assertEqual(notices[0]['snapshot']['provider'], {'id': 'asha', 'names': self.document['providers'][0]['names']})
        self.assertEqual(self.db.scalar("SELECT appointment_system.queue_format3_messages('team'," + literal(account) +
                                        "::uuid,'team_account');"), '0')


class HeldForMeet(EventsFixture):
    """D5: the confirmation waits for her Meet; the re-made finish releases it."""

    def test_the_email_hold_runs_after_the_role_trigger_and_other_kinds_are_suppressed(self):
        names = self.db.sql("SELECT tgname FROM pg_trigger WHERE tgrelid='appointment_system.delivery_jobs'::regclass AND NOT tgisinternal "
                            "AND tgtype&2=2 AND tgtype&4=4 ORDER BY tgname COLLATE \"C\";").stdout.split()
        self.assertLess(names.index('resource_notification_before'), names.index('resource_notification_zz_hold_for_meet'))
        booking = self.paid()['booking']
        acks = [row for row in self.emails(booking) if row[0] == 'booking_ack']
        self.assertEqual({(row[3], row[4], row[5]) for row in acks}, {('pending', True, True)})
        self.assertIn('resource', {row[1] for row in acks})
        self.email_job(booking, 'booking_details', 'customer')
        others = [row for row in self.emails(booking) if row[0] == 'booking_details']
        self.assertEqual([(row[3], row[6]) for row in others], [('suppressed', 'email_kind_unavailable')])
        # With that revision's meeting already ready, the confirmation is not held.
        self.db.sql("DELETE FROM appointment_system.delivery_jobs WHERE kind='booking_ack' AND booking_id=" + literal(booking) + ';')
        self.meeting(booking, 1, 'ready')
        self.email_job(booking, 'booking_ack', 'customer')
        ack = [row for row in self.emails(booking) if row[0] == 'booking_ack']
        self.assertEqual([(row[3], row[4]) for row in ack], [('pending', False)])

    def finish(self, booking, *, uid):
        self.declare('asha')
        self.calendar('asha')
        job = self.take(booking)
        self.assertTrue(self.worker.finish_google_delivery(job, 'done', self.event(job), MEET, None, 15, ical_uid=uid))

    def test_both_finish_forms_release_the_messages_and_the_email_and_queue_no_details(self):
        for uid in (UID, None):
            with self.subTest(uid=uid):
                booking = self.paid(order='order_' + str(uid is None), payment='pay_' + str(uid is None),
                                    start=self.at('10:00' if uid else '11:00'))
                self.finish(booking, uid=uid)
                meeting = self.db.value("SELECT jsonb_build_array(state,meet_url,ical_uid) FROM appointment_system.meeting_events "
                                        'WHERE booking_id=' + literal(booking['booking']) + ';')
                self.assertEqual(meeting, ['ready', MEET, uid])
                rows = self.of(booking['booking'])
                self.assertEqual([row['state'] for row in rows], ['pending'] * 4)
                self.assertEqual({(row['snapshot']['booking']['meet_url'], row['snapshot']['ical_uid']) for row in rows
                                  if row['channel'] == 'whatsapp'}, {(MEET, uid)})
                emails = self.emails(booking['booking'])
                self.assertTrue([row for row in emails if row[0] == 'booking_ack'])
                self.assertEqual({(row[3], row[4]) for row in emails if row[0] == 'booking_ack'}, {('pending', False)})
                self.assertEqual([row for row in emails if row[0] == 'booking_details'], [])


class MeetWaiting(EventsFixture):
    """D6: a confirmation still waiting for its Meet after 30 minutes tells the team once."""

    def waiting(self):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(booking_id,revision) ORDER BY booking_id),'[]'::jsonb) "
                             'FROM appointment_system.message_meet_waiting;')

    def test_one_notice_per_revision_after_thirty_minutes(self):
        booking = self.paid()['booking']
        number = self.booking(booking)['booking_number']
        self.assertEqual(self.waiting(), [[booking, 1]])
        due = self.db.scalar("SELECT due-(SELECT min(created_at) FROM appointment_system.message_jobs WHERE booking_id=" + literal(booking) +
                            ")=interval '30 minutes' FROM appointment_system.message_meet_waiting;")
        self.assertEqual(due, 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.queue_meet_waiting_notices();'), '0')
        # Thirty minutes on: the booking's first row was queued 31 minutes ago (written directly: created_at is fixed).
        self.db.sql("DELETE FROM appointment_system.message_jobs WHERE booking_id=" + literal(booking) + ';')
        self.insert(subject='booking', booking_id=booking, kind='booking', recipient='visitor', channel='whatsapp',
                    template_keys=['booking.whatsapp.hi.000000000000'], pack_revision=1, state='held', not_sent_reason=None,
                    created_at=self.db.scalar("SELECT (clock_timestamp()-interval '31 minutes')::text;"))
        claimed = self.db.value("SELECT appointment_system.entry_claim_message_job('messages');")
        notice = self.only("subject='team'")
        self.assertEqual(claimed['id'], self.db.scalar("SELECT id FROM appointment_system.message_jobs WHERE subject='team';"))
        self.assertEqual((notice['event'], notice['state_key'], notice['provider'], notice['language']),
                         ('meet_waiting:' + booking + ':1', 'meetwait', 'asha', 'en'))
        snapshot = notice['snapshot']
        self.assertEqual((snapshot['notice'], snapshot['booking_number'], snapshot['service_names']),
                         ('meet_waiting', number, self.document['services'][0]['names']))
        for detail in ('Synthetic Visitor', VISITOR, 'Synthetic town', '1990'):
            self.assertNotIn(detail, json.dumps(snapshot))
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.db.scalar('SELECT appointment_system.queue_meet_waiting_notices();'), '0')

    def test_not_waiting_once_ready_cancelled_or_not_a_meet(self):
        booking = self.paid()['booking']
        self.meeting(booking, 1, 'ready')
        self.assertEqual(self.waiting(), [])
        other = self.paid(order='order_two', payment='pay_two', start=self.at('11:00'))
        self.assertEqual(self.cancel(other)['code'], 'cancelled')
        self.assertEqual(self.waiting(), [])
        # A booking frozen with another meeting kind never waits for a Meet: its WhatsApp goes at once.
        document = deepcopy(self.document)
        document['meeting'] = 'phone'
        self.use(document)
        phone = self.paid(order='order_three', payment='pay_three', start=self.at('10:00', self.local_day(3)))['booking']
        self.assertEqual(self.booking(phone)['service_snapshot']['meeting'], 'phone')
        self.assertEqual([row[4] for row in self.kinds(phone)], ['pending'] * 4)
        self.assertEqual(self.waiting(), [])


class AgencyCopy(EventsFixture):
    """D10: her notice is copied to the agency for format 3 only while `messages.team_copy` is on."""

    def agency(self, booking):
        return self.db.value("SELECT coalesce(jsonb_agg(kind ORDER BY kind),'[]'::jsonb) FROM appointment_system.delivery_jobs "
                             "WHERE recipient_role='agency' AND booking_id=" + literal(booking) + ';')

    def test_the_copy_follows_the_switch_for_every_kind_of_her_notice(self):
        booking = self.paid()['booking']
        self.assertEqual(self.agency(booking), [])
        self.email_job(booking, 'payment_review', 'resource', event='review-one')
        self.assertEqual(self.agency(booking), [])
        document = deepcopy(self.document)
        document['messages']['team_copy'] = True
        self.use(document)
        self.email_job(booking, 'payment_review', 'resource', event='review-two')
        self.email_job(booking, 'booking_cancelled', 'resource')
        self.assertEqual(self.agency(booking), ['booking_cancelled', 'payment_review'])
        same = self.db.scalar("SELECT bool_and(a.payload IS NOT DISTINCT FROM r.payload) FROM appointment_system.delivery_jobs a "
                             "JOIN appointment_system.delivery_jobs r USING(booking_id,kind,booking_revision,event_key) WHERE "
                             "a.recipient_role='agency' AND r.recipient_role='resource' AND a.booking_id=" + literal(booking) + ';')
        self.assertEqual(same, 't')


class Channels(OutboxFixture, PublicReadFixture):
    """D11: WhatsApp and SMS are listed for a visitor's kind only with the connection, the pack and every word registered."""

    def setUp(self):
        super().setUp()
        PublicReadFixture.mail(self)

    def channels(self):
        return self.answer()['site']['channels']

    def test_listed_only_with_the_connection_a_pack_and_every_registration(self):
        kinds = ('booking_confirmation', 'booking_changed', 'enquiry_received')
        email = dict.fromkeys(kinds, ['email'])
        start = self.answer()['revision']
        self.assertEqual(self.channels(), email)
        self.connect()
        self.assertEqual(self.channels(), email)
        connected = self.answer()['revision']
        self.load()
        self.assertEqual(self.channels(), dict.fromkeys(kinds, ['whatsapp', 'sms', 'email']))
        loaded = self.answer()['revision']
        self.assertEqual(len({start, loaded}), 2)
        self.assertEqual(self.db.scalar('SELECT revision FROM appointment_system.public_read_state;'), loaded)
        # One body of the row unregistered, in one language: that channel leaves that row only.
        self.load(owed_message_pack.build(unregistered=('moved|sms|hi|online',)))
        self.assertEqual(self.channels(), email | {'booking_confirmation': ['whatsapp', 'sms', 'email'],
                                                   'booking_changed': ['whatsapp', 'email'],
                                                   'enquiry_received': ['whatsapp', 'sms', 'email']})
        # A kind of the row missing a language's words: the same.
        pack = owed_message_pack.build()
        for key in [key for key in pack['index'] if key.startswith('enqAck|whatsapp|en|')]:
            del pack['index'][key]
        self.load(owed_message_pack.redigest(pack))
        self.assertEqual(self.channels()['enquiry_received'], ['sms', 'email'])
        # The connection disconnected: gone again; the revision follows the connection's writer.
        self.load()
        self.connect('sms', state='disconnected')
        self.assertEqual(self.channels(), dict.fromkeys(kinds, ['whatsapp', 'email']))
        self.assertNotIn(self.answer()['revision'], (connected, loaded))
        # The owner's switches still take a ready channel away.
        document = deepcopy(self.document)
        document['messages']['grid']['booking_changed']['whatsapp'] = False
        self.use(document)
        self.assertEqual(self.channels()['booking_changed'], ['email'])

    def test_phone_code_follows_the_document(self):
        # Chunk 04 (077's C1, RD-91; replaces chunk 03's C11, where the bare switch was the answer): the read's phone
        # code is the effective one, the owner's switch AND the SMS connection ready AND the code template registered in
        # every language; without that configuration the switch alone asks for no code.
        for configured in (False, True):
            if configured:
                self.connect('sms')
                self.load()
            for sms, expected in ((True, configured), (False, False), (None, False)):
                with self.subTest(configured=configured, sms=sms):
                    document = deepcopy(self.document)
                    document['booking_verification'] = (document.get('booking_verification') or {}) | {'sms': sms}
                    if sms is None:
                        document['booking_verification'].pop('sms')
                    self.use(document)
                    self.assertIs(self.answer()['site']['phone_code'], expected)
