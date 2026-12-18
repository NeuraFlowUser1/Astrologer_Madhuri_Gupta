"""Chunk 04, lane M, migration 080 (plan sections 8 B4, 9 B5 and 11 C1; build map 11 sections 3.5 and 8; RD-79, RD-91),
on a real database: the day-before reminder and the booker's lines, all invented.

B5: a confirmation, a move, a contact correction and any other new revision queue the visitor's reminder per channel
(WhatsApp and SMS as `message_jobs`, `pending` with a future `next_attempt_at`, WhatsApp held for a Meet booking's
meeting and then due at the same time; email as `delivery_jobs` kind `booking_reminder`), due `reminder_hours_before`
hours before the start (absent: 24), only when that is at least an hour away; the grid row decides it (absent: none;
each cell as every row); a move and a cancellation suppress the earlier reminder; "Didn't take place" sends nothing.
The due-work row appears only at its time: the worker's plan and the quiet timer stay idle until then, and nothing is
claimed before it. B4: the facts' `booker`, `minor` and `link_epoch`, the states `booker` and `minor`, and the
snapshot's four booker members, rendered by the finished default words. C1: a failed send or a failed report never
turns the phone code off; only the configuration does. The default words' pack loads on 080 as it is.
"""
import json
import subprocess
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from uuid import uuid4

from appointment_system import message_pack
from tools.checks.sql_target import literal
from . import owed_message_pack as base_pack
from .sql_store import IsolatedStore
from .test_sql_owed_outbox_events import EventsFixture

ROOT = Path(__file__).resolve().parents[1]
WORDS = ROOT / 'tools' / 'format3' / 'default-words.json'
TIMER = (ROOT / 'worker' / 'quiet-timer.mjs').as_uri()
PERIOD = 900000
EMAIL = 'visitor@example.test'
REMINDER_LINES = {'en': 'Dear {name}, a reminder of your consultation with {astro} on {when}.',
                  'hi': '{name} जी, {when} को {astro} के साथ परामर्श की याद।'}
ALL_ON = {'whatsapp': True, 'sms': True, 'email': True}


def reminder_pack(**options):
    """The synthetic pack (`owed_message_pack`) with the kind `reminder` (grid `booking_reminder`, to the visitor,
    every channel, the pay state; its WhatsApp opens the Meet like the confirmation's)."""
    kinds = base_pack.KINDS + [('reminder', 'visitor', 'booking_reminder', ['whatsapp', 'sms', 'email'], ['pay'])]
    lines = deepcopy(base_pack.LINES)
    for language, text in REMINDER_LINES.items():
        lines[language]['reminder'] = text
    with mock.patch.object(base_pack, 'KINDS', kinds), mock.patch.object(base_pack, 'LINES', lines), \
            mock.patch.object(base_pack, 'MEET_BUTTON', base_pack.MEET_BUTTON + ('reminder',)):
        return base_pack.build(**options)


def default_pack(site, *, registered=False):
    """The finished default words (lane W) as a website's pack for `site`; `registered`: with every WhatsApp template's
    id recorded as the builder submitted it (`message_registration.with_ids`), so its messages are queued, not
    `template_unregistered`."""
    from tools.format3 import pack_builder
    from appointment_system.message_registration import with_ids
    built = pack_builder.build(pack_builder.read_words(WORDS.read_bytes()), site)
    if not registered:
        return built.pack
    rows = [{key: entry[key] for key in ('pack_template_key', 'submit_digest', 'name', 'language')}
            for entry in json.loads(built.files['whatsapp-templates.json'])]
    return with_ids(built.pack, rows)


class ReminderFixture(EventsFixture):
    def setUp(self):
        super().setUp()
        self.load(reminder_pack(), 'Synthetic pack with the reminder')
        self.reminding(ALL_ON)

    def reminding(self, grid, hours=None, **messages):
        """The saved document with the reminder's grid row (None: absent) and its hours (None: absent)."""
        document = deepcopy(self.document)
        if grid is None:
            document['messages']['grid'].pop('booking_reminder', None)
        else:
            document['messages']['grid']['booking_reminder'] = dict(grid)
        document['messages'].pop('reminder_hours_before', None)
        if hours is not None:
            document['messages']['reminder_hours_before'] = hours
        document['messages'].update(messages)
        self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business_v3(' + literal(document) + '::jsonb);'), 't')
        self.use(document)
        self.document = document

    def reminders(self, booking):
        """(channel, revision, state, due, error) of every reminder row of the booking, WhatsApp, SMS, then email."""
        rows = self.db.value(
            "SELECT coalesce(jsonb_agg(jsonb_build_array(channel,revision,state,next_attempt_at,last_error_code,not_sent_reason) "
            "ORDER BY revision,channel DESC),'[]'::jsonb) FROM appointment_system.message_jobs WHERE kind='reminder' AND booking_id=" +
            literal(booking) + ';')
        emails = self.db.value(
            "SELECT coalesce(jsonb_agg(jsonb_build_array('email',booking_revision,state,next_attempt_at,last_error_code,"
            "send_deadline_at) ORDER BY booking_revision),'[]'::jsonb) FROM appointment_system.delivery_jobs WHERE "
            "kind='booking_reminder' AND recipient_role='customer' AND booking_id=" + literal(booking) + ';')
        return [tuple(row) for row in rows + emails]

    def instant(self, text):
        return datetime.fromisoformat(text) if text not in (None, 'infinity') else text

    def due(self, booking, hours=24):
        return self.instant(self.booking(booking)['starts_at']) - timedelta(hours=hours)

    def hours_until(self, instant):
        return float(self.db.scalar('SELECT extract(epoch FROM ' + literal(instant) + '::timestamptz-clock_timestamp())/3600;'))

    def hours_to(self, booking):
        return self.hours_until(self.booking(booking)['starts_at'])

    def assertAt(self, value, expected):
        self.assertEqual(self.instant(value), expected)


class Queued(ReminderFixture):
    """B5: what a confirmation queues, when, and what decides it."""

    def test_a_confirmation_queues_one_reminder_per_channel_due_a_day_before(self):
        booking = self.paid(email=EMAIL)['booking']
        due = self.due(booking)
        (wa, sms, email) = self.reminders(booking)
        # The Meet is not made yet: WhatsApp (its button opens the call) waits held, already carrying its due time; SMS
        # is pending, due then; the email waits at `infinity` with its due time kept, its deadline the start.
        self.assertEqual(wa[:3] + sms[:3], ('whatsapp', 1, 'held', 'sms', 1, 'pending'))
        self.assertAt(wa[3], due)
        self.assertAt(sms[3], due)
        self.assertEqual(email[:3] + (email[3],), ('email', 1, 'pending', 'infinity'))
        self.assertAt(email[5], self.instant(self.booking(booking)['starts_at']))
        job = self.only("kind='reminder' AND channel='sms'")
        self.assertEqual((job['recipient'], job['language'], job['state_key'], job['event']), ('visitor', 'hi', 'online', ''))
        self.assertEqual(job['snapshot']['booking']['link_epoch'], 1)
        self.assertEqual(job['snapshot']['change_kind'], None)
        # The meeting is ready: WhatsApp is due at its own time (never earlier), the email too.
        self.meeting(booking, 1, 'ready')
        (wa, sms, email) = self.reminders(booking)
        self.assertEqual((wa[2], email[2]), ('pending', 'pending'))
        self.assertAt(wa[3], due)
        self.assertAt(email[3], due)
        self.assertEqual(self.only("kind='reminder' AND channel='whatsapp'")['snapshot']['booking']['meet_url'][:24],
                         'https://meet.google.com/')
        # The confirmation itself still goes at once.
        self.assertEqual({row['state'] for row in self.jobs("kind='booking' AND booking_id=" + literal(booking))}, {'pending'})

    def test_the_hours_before_and_the_one_hour_rule(self):
        day = self.local_day(2)
        whole = int(self.hours_until(self.at('10:00', day)))
        # Less than an hour away (the hours chosen so): nothing at all, in any channel.
        self.reminding(ALL_ON, hours=whole)
        near = self.paid(email=EMAIL, start=self.at('10:00', day))['booking']
        self.assertLess(self.hours_to(near) - whole, 1)
        self.assertEqual(self.reminders(near), [])
        # At least an hour away: queued, due exactly that many hours before the start.
        self.reminding(ALL_ON, hours=whole - 1)
        far = self.paid(order='order_far', payment='pay_far', email=EMAIL, start=self.at('11:00', day))['booking']
        rows = self.reminders(far)
        self.assertEqual([row[0] for row in rows], ['whatsapp', 'sms', 'email'])
        self.assertAt(rows[1][3], self.due(far, whole - 1))
        self.assertGreaterEqual(self.hours_to(far) - (whole - 1), 1)

    def test_the_grid_row_and_its_cells_decide(self):
        # No grid row: no reminder at all, in any channel.
        self.reminding(None)
        booking = self.paid(email=EMAIL)['booking']
        self.assertEqual(self.reminders(booking), [])
        self.assertEqual({row['kind'] for row in self.of(booking)}, {'booking', 'bookingTeacher'})
        # Cells off: WhatsApp and SMS are recorded as not sent (`cell_off`), as every row's; the email is not queued.
        self.reminding({'whatsapp': False, 'sms': False, 'email': False})
        off = self.paid(order='order_off', payment='pay_off', email=EMAIL, start=self.at('10:00', self.local_day(3)))['booking']
        self.assertEqual([(row[0], row[2], row[5]) for row in self.reminders(off)],
                         [('whatsapp', 'not_sent', 'cell_off'), ('sms', 'not_sent', 'cell_off')])
        # The email switch off: no email; WhatsApp switched off: `channel_off`.
        self.reminding(ALL_ON, channels={'whatsapp': False, 'sms': True, 'email': False})
        switch = self.paid(order='order_sw', payment='pay_sw', email=EMAIL, start=self.at('10:00', self.local_day(4)))['booking']
        self.assertEqual([(row[0], row[2], row[5]) for row in self.reminders(switch)],
                         [('whatsapp', 'not_sent', 'channel_off'), ('sms', 'pending', None)])
        # No email on the booking: no email reminder.
        self.reminding(ALL_ON)
        plain = self.paid(order='order_plain', payment='pay_plain', start=self.at('10:00', self.local_day(5)))['booking']
        self.assertEqual([row[0] for row in self.reminders(plain)], ['whatsapp', 'sms'])

    def test_a_pack_without_the_reminder_s_words(self):
        # WhatsApp and SMS are recorded as not sent (`template_unregistered`); the email, which cannot be worded, is not
        # queued.
        self.load(base_pack.build(), 'Synthetic pack without the reminder')
        booking = self.paid(email=EMAIL)['booking']
        self.assertEqual([(row[0], row[2], row[5]) for row in self.reminders(booking)],
                         [('whatsapp', 'not_sent', 'template_unregistered'), ('sms', 'not_sent', 'template_unregistered')])

    def test_replaying_the_confirmation_writes_nothing_more(self):
        booking = self.paid(email=EMAIL)['booking']
        before = self.reminders(booking)
        self.assertEqual(self.db.scalar("SELECT appointment_system.queue_format3_messages('booking'," + literal(booking) +
                                        "::uuid,'confirmed');"), '0')
        self.assertEqual(self.reminders(booking), before)
        # The rule refuses an event it does not know, as before; `reminder` is the trigger's own.
        self.failed("SELECT appointment_system.queue_format3_booking(" + literal(booking) + "::uuid,'unknown',NULL,'');",
                    'invalid message event')


class Changed(ReminderFixture):
    """B5: a move, a cancellation, "Didn't take place", a contact correction and another new revision."""

    def test_a_move_suppresses_the_earlier_reminder_and_queues_the_new_one(self):
        booking = self.paid(email=EMAIL)
        self.meeting(booking['booking'], 1, 'ready')
        self.assertEqual(self.move(booking, '11:00')['code'], 'rescheduled')
        rows = self.reminders(booking['booking'])
        earlier = [row for row in rows if row[1] == 1]
        self.assertEqual({(row[0], row[2], row[4]) for row in earlier},
                         {('whatsapp', 'suppressed', 'message_obsolete_revision'), ('sms', 'suppressed', 'message_obsolete_revision'),
                          ('email', 'suppressed', 'email_obsolete_revision')})
        later = [row for row in rows if row[1] == 2]
        self.assertEqual([(row[0], row[2]) for row in later], [('whatsapp', 'held'), ('sms', 'pending'), ('email', 'pending')])
        self.assertAt(later[1][3], self.due(booking['booking']))

    def test_a_cancellation_suppresses_it_and_queues_none(self):
        booking = self.paid(email=EMAIL)
        self.meeting(booking['booking'], 1, 'ready')
        self.assertEqual(self.cancel(booking)['code'], 'cancelled')
        rows = self.reminders(booking['booking'])
        self.assertEqual({(row[0], row[1], row[2]) for row in rows},
                         {('whatsapp', 1, 'suppressed'), ('sms', 1, 'suppressed'), ('email', 1, 'suppressed')})

    def test_did_not_take_place_sends_nothing(self):
        booking = self.paid(email=EMAIL)['booking']
        self.set_state(booking, 'cancelled', ',cancelled_at=starts_at')
        self.assertEqual({row[2] for row in self.reminders(booking)}, {'suppressed'})
        self.assertEqual(self.jobs("kind IN ('cancelled','cancelledTeacher') AND booking_id=" + literal(booking)), [])

    def test_a_contact_correction_queues_it_again_with_the_new_link(self):
        booking = self.paid(email=EMAIL)['booking']
        self.db.sql("UPDATE appointment_system.bookings SET phone='+919811111111',revision=revision+1,link_epoch=link_epoch+1 WHERE id=" +
                    literal(booking) + ';')
        rows = self.reminders(booking)
        self.assertEqual({row[2] for row in rows if row[1] == 1}, {'suppressed'})
        self.assertEqual([(row[0], row[2]) for row in rows if row[1] == 2], [('whatsapp', 'held'), ('sms', 'pending'),
                                                                            ('email', 'pending')])
        job = self.only("kind='reminder' AND channel='sms' AND revision=2")
        self.assertEqual(job['snapshot']['booking']['link_epoch'], 2)
        self.assertEqual(job['digest'], self.digest('+919811111111'))

    def test_any_other_new_revision_queues_it_again(self):
        booking = self.paid(email=EMAIL)['booking']
        self.db.sql('UPDATE appointment_system.bookings SET revision=revision+1 WHERE id=' + literal(booking) + ';')
        rows = self.reminders(booking)
        self.assertEqual([(row[0], row[1], row[2]) for row in rows],
                         [('whatsapp', 1, 'suppressed'), ('sms', 1, 'suppressed'), ('whatsapp', 2, 'held'), ('sms', 2, 'pending'),
                          ('email', 1, 'suppressed'), ('email', 2, 'pending')])
        # Nothing else is queued for such a revision.
        self.assertEqual({row['kind'] for row in self.jobs('revision=2 AND booking_id=' + literal(booking))}, {'reminder'})

    @staticmethod
    def digest(destination):
        from .owed_outbox import digest
        return digest(destination)


class NothingWakesBeforeItsTime(ReminderFixture):
    """B5 and 074's rule: the due-work row appears only at its time; the plan and the quiet timer stay idle until then."""

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "');")
        self.worker = IsolatedStore(self.db, 'abs_worker')

    def plan(self):
        self.db.sql('UPDATE appointment_system.worker_release SET active_run=NULL,active_until=NULL;')
        plan = self.worker.begin_recovery_run(str(uuid4()), 'a' * 64, int(time.time() * 1000))
        self.assertIn('lanes', plan, plan)
        return plan

    def only_the_reminders(self, booking):
        """Everything else the booking queued, done (arranging): its confirmation's messages and emails, its calendar
        and record jobs; and the other modules' leftovers that the plan would count."""
        self.db.sql("UPDATE appointment_system.message_jobs SET state='suppressed' WHERE kind<>'reminder' AND state IN ('pending','held');"
                    "UPDATE appointment_system.delivery_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL "
                    "WHERE kind<>'booking_reminder' AND state IN ('pending','retry_wait','delivery_unknown');"
                    'DELETE FROM appointment_system.sheet_current_records;TRUNCATE appointment_system.enquiries CASCADE;'
                    'TRUNCATE appointment_system.google_attempts CASCADE;TRUNCATE appointment_system.studio_sessions CASCADE;'
                    'TRUNCATE appointment_system.request_limits;'
                    # The payment's own follow-up after its confirmation (the payment lane's work), done.
                    'UPDATE appointment_system.payment_orders SET recovery_followup=false WHERE resolved_at IS NOT NULL;')

    def decide(self, plan, moments):
        script = ("import {summarise,decide} from " + json.dumps(TIMER) + ";"
                  "const input=JSON.parse(process.argv[1]),plan=input.plan,digest=plan.release_digest;"
                  "const result={plan,acknowledgements:{},attempted:[],final:null,complete:true,healthy:!plan.attention};"
                  "const view=summarise(null,result,{startedAt:plan.evaluated_at,now:plan.evaluated_at,planAt:plan.evaluated_at,digest});"
                  "const marks={wake_pending_at:null,last_tick_at:null,hint_at:null};"
                  "process.stdout.write(JSON.stringify(Object.fromEntries(Object.entries(input.moments).map(([k,now])=>"
                  "[k,decide(view,marks,null,now,digest)]))));")
        ran = subprocess.run(['node', '--input-type=module', '-e', script, json.dumps({'plan': plan, 'moments': moments})],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr[-800:])
        return json.loads(ran.stdout)

    def test_the_reminder_is_due_work_only_at_its_time(self):
        booking = self.paid(email=EMAIL)['booking']
        self.meeting(booking, 1, 'ready')
        self.only_the_reminders(booking)
        due = self.due(booking)
        due_ms = int(due.timestamp() * 1000)
        rows = self.db.value("SELECT jsonb_agg(jsonb_build_array(lane,resource,floor(extract(epoch FROM due)*1000)::bigint) ORDER BY lane) "
                             "FROM appointment_system.recovery_due_work WHERE lane IN ('messages','notification_email');")
        self.assertEqual([row[:2] for row in rows], [['messages', 'message'], ['messages', 'message'], ['notification_email', 'booking']])
        self.assertTrue(all(abs(row[2] - due_ms) < 1000 for row in rows), rows)
        plan = self.plan()
        for lane in ('messages', 'notification_email'):
            with self.subTest(lane=lane):
                self.assertEqual(plan['lanes'][lane]['remaining_due'], 0)
                self.assertLess(abs(plan['lanes'][lane]['next_due_at'] - due_ms), 1000)
        # Nothing else is due before the next two ticks, so the quiet timer stays idle now and at the next tick.
        busy = {lane: item for lane, item in plan['lanes'].items() if item['remaining_due'] or
                item['next_due_at'] is not None and item['next_due_at'] < plan['evaluated_at'] + 2 * PERIOD}
        self.assertEqual(busy, {})
        start = plan['evaluated_at']
        seen = self.decide(plan, {'now': start, 'next tick': start + PERIOD, 'at its time': due_ms + 1000})
        self.assertEqual(seen['now'], {'run': False, 'reason': 'idle'})
        self.assertEqual(seen['next tick'], {'run': False, 'reason': 'idle'})
        self.assertEqual(seen['at its time']['run'], True)
        # Nothing is claimed before its time, by either lane.
        self.assertIsNone(self.db.value("SELECT appointment_system.entry_claim_message_job('messages');"))
        self.assertIsNone(self.db.value('SELECT appointment_system.entry_claim_email_delivery();'))
        # At its time (the clock moved, arranged by moving the rows): claimed, the email made from the pack's reminder.
        self.db.sql("UPDATE appointment_system.message_jobs SET next_attempt_at=clock_timestamp()-interval '1 second' "
                    "WHERE kind='reminder' AND state='pending';UPDATE appointment_system.delivery_jobs SET "
                    "next_attempt_at=clock_timestamp()-interval '1 second' WHERE kind='booking_reminder';")
        claimed = self.db.value("SELECT appointment_system.entry_claim_message_job('messages');")
        self.assertEqual((claimed['kind'], claimed['recipient']), ('reminder', 'visitor'))
        email = self.db.value('SELECT appointment_system.entry_claim_email_delivery();')
        self.assertEqual((email['kind'], email['payload']['pack_kind'], email['payload']['state'], email['destination']),
                         ('booking_reminder', 'reminder', 'online', EMAIL))
        self.assertEqual(email['payload']['booking']['link_epoch'], 1)


class Emails(ReminderFixture):
    """The email reminder through the email lane's own rules."""

    def test_an_email_reminder_claimed_after_the_start_is_never_sent(self):
        booking = self.paid(email=EMAIL)['booking']
        self.meeting(booking, 1, 'ready')
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='suppressed' WHERE kind<>'booking_reminder' AND state='pending';"
                    "UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()-interval '1 second',"
                    "send_deadline_at=clock_timestamp()-interval '1 second' WHERE kind='booking_reminder';")
        self.assertIsNone(self.db.value('SELECT appointment_system.entry_claim_email_delivery();'))
        self.assertEqual([(row[2], row[4]) for row in self.reminders(booking) if row[0] == 'email'],
                         [('suppressed', 'email_deadline_passed')])

    def test_a_message_reminder_claimed_after_the_start_is_never_sent(self):
        # Request M-1 (build map 11 section 13): the claim (`entry_claim_message_job`, K's 079) closes a confirmation or a
        # change claimed at or after the start; the reminder must be closed the same way. Red until M-1 is applied.
        booking = self.paid(email=EMAIL)['booking']
        self.meeting(booking, 1, 'ready')
        self.db.sql("UPDATE appointment_system.message_jobs SET state='suppressed' WHERE kind<>'reminder' AND state IN ('pending','held');"
                    "UPDATE appointment_system.message_jobs SET next_attempt_at=clock_timestamp()-interval '1 second' "
                    "WHERE kind='reminder' AND state='pending';UPDATE appointment_system.bookings SET "
                    "created_at=clock_timestamp()-interval '2 hours',hold_expires_at=clock_timestamp()-interval '90 minutes',"
                    "starts_at=clock_timestamp()-interval '1 minute',ends_at=clock_timestamp()+interval '44 minutes' WHERE id=" +
                    literal(booking) + ';')
        self.assertIsNone(self.db.value("SELECT appointment_system.entry_claim_message_job('messages');"))
        self.assertEqual({(row[0], row[2], row[4]) for row in self.reminders(booking) if row[0] != 'email'},
                         {('whatsapp', 'suppressed', 'message_deadline_passed'), ('sms', 'suppressed', 'message_deadline_passed')})

    def test_the_kind_is_no_longer_refused_and_other_unknown_kinds_still_are(self):
        booking = self.paid()['booking']
        self.db.sql("INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,next_attempt_at) "
                    "VALUES(gen_random_uuid()," + literal(booking) + ",'booking_reminder','customer',1,clock_timestamp()+interval '1 day'),"
                    "(gen_random_uuid()," + literal(booking) + ",'booking_details','customer',1,clock_timestamp());")
        self.assertEqual(self.db.value("SELECT jsonb_object_agg(kind,jsonb_build_array(state,last_error_code)) FROM appointment_system.delivery_jobs "
                                       "WHERE booking_id=" + literal(booking) + " AND kind IN ('booking_reminder','booking_details');"),
                         {'booking_reminder': ['pending', None], 'booking_details': ['suppressed', 'email_kind_unavailable']})


class BookerLines(ReminderFixture):
    """B4: the facts, the states and the snapshot, and her message carrying every line in the finished words."""

    def booker(self, *, minor=True):
        source = self.paid(email=EMAIL)['booking']
        changes = {'state': 'confirmed', 'payment_method': 'online', 'booking_for': 'other',
                   'booker_name': 'Synthetic Parent', 'relation': 'parent', 'age_years': 9 if minor else 34,
                   'starts_at': self.at('11:00', self.local_day(4)), 'ends_at': self.at('11:45', self.local_day(4)),
                   'receipt_expires_at': self.at('11:45', self.local_day(4))}
        if minor:
            changes['guardian_at'] = '2026-12-15T05:30:00+00:00'
        return self.copy(source, **changes)

    def test_the_facts_and_the_states(self):
        booking = self.booker()
        facts = self.db.value('SELECT appointment_system.message_booking_facts(b,appointment_system.message_her_contact(b.resource_id)) '
                              'FROM appointment_system.bookings b WHERE id=' + literal(booking) + ';')
        self.assertEqual((facts['booker'], facts['minor'], facts['link_epoch'], facts['other']), (True, True, 1, True))
        for states, given, expected in ((['booker', 'minor'], {'booker': True, 'minor': True}, 'booker+minor'),
                                        (['booker', 'minor'], {'booker': True, 'minor': False}, 'booker'),
                                        (['booker', 'minor'], {}, '-'), (['other'], {'booker': True, 'other': True}, 'other'),
                                        (['booker', 'pay', 'minor'], {'pay': 'direct', 'minor': True}, 'direct+minor')):
            with self.subTest(states=states, facts=given):
                self.assertEqual(self.db.scalar('SELECT appointment_system.message_state(' + literal(states) + '::jsonb,' +
                                                literal(given) + '::jsonb);'), expected)
                kind = message_pack.Kind('x', 'visitor', ('whatsapp',), 'booking_confirmation', tuple(states))
                self.assertEqual(message_pack.state_key(kind, given), expected)
        snapshot = self.db.value('SELECT appointment_system.message_booking_snapshot(' + literal(booking) + "::uuid,'{}'::jsonb,NULL,NULL,false);")
        self.assertEqual({key: snapshot['booking'][key] for key in ('booker_name', 'relation', 'age_years', 'link_epoch')},
                         {'booker_name': 'Synthetic Parent', 'relation': 'parent', 'age_years': 9, 'link_epoch': 1})
        self.assertTrue(snapshot['booking']['guardian_at'].startswith('2026-12-15T05:30:00'))
        # A booking for oneself keeps none of the four; the epoch is always there.
        own = self.paid(order='order_own', payment='pay_own', start=self.at('10:00', self.local_day(5)))['booking']
        plain = self.db.value('SELECT appointment_system.message_booking_snapshot(' + literal(own) + "::uuid,'{}'::jsonb,NULL,NULL,true);")
        self.assertEqual(sorted(set(plain['booking']) & {'booker_name', 'relation', 'age_years', 'guardian_at', 'link_epoch'}),
                         ['link_epoch'])

    def test_her_message_in_the_default_words_carries_every_line(self):
        site = self.db.scalar("SELECT appointment_system.installation_value('origin');")
        document = deepcopy(self.document)
        document['providers'][0]['message_language'] = 'en'
        self.use(document)
        self.document = document
        pack = default_pack(site, registered=True)
        loaded = self.load(pack, 'The default words')
        self.assertEqual(loaded['digest'], pack['digest'])
        booking = self.booker()
        # Her Meet made: her held WhatsApp row is released with the Meet in its frozen facts (her `{meeting}` line).
        self.meeting(booking, 1, 'ready')
        row = self.only("kind='bookingTeacher' AND channel='whatsapp' AND booking_id=" + literal(booking))
        self.assertEqual((row['language'], row['state_key'], row['state']), ('en', 'birth+booker+minor', 'pending'))
        parsed = message_pack.parse(pack, revision=loaded['revision'])
        job = {'subject': 'booking', 'kind': 'bookingTeacher', 'channel': 'email', 'language': 'en', 'state': row['state_key'],
               'template_keys': None, 'pack_revision': loaded['revision'], 'snapshot': row['snapshot'], 'values': None}
        text = message_pack.render(parsed, job)['text']
        for words in ('Booked by: Synthetic Parent (parent)', 'Synthetic Visitor, 9 years', 'Guardian agreed: ',
                      'Birth: 12 April 1990'):
            self.assertIn(words, text)
        self.assertIn('15 December 2026', text)  # the guardian's agreement, when it was given


class DefaultWords(ReminderFixture):
    def test_the_default_words_load_on_080_as_they_are(self):
        site = self.db.scalar("SELECT appointment_system.installation_value('origin');")
        pack = default_pack(site)
        self.assertLessEqual(len(message_pack.canonical(pack)), message_pack.MAX_PACK)
        loaded = self.load(pack, 'The default words')
        self.assertEqual(loaded['digest'], pack['digest'])
        self.assertEqual(self.load(pack, 'The default words again'), loaded)
        kinds = self.db.value("SELECT jsonb_object_agg(k->>'id',k->'grid') FROM jsonb_array_elements("
                              '(appointment_system.message_pack_now()).pack->\'kinds\') k;')
        self.assertEqual((kinds['reminder'], kinds['lookupCode']), ('booking_reminder', 'security'))
        self.assertEqual(self.db.value("SELECT (appointment_system.message_pack_now()).pack->'languages';"), ['en', 'hi', 'hi-Latn'])


class PhoneCodeByConfigurationOnly(ReminderFixture):
    """C1 (RD-91; never a fallback picked from a send result): a failed send or a failed report never turns the phone code off."""

    def effective(self):
        return self.db.scalar('SELECT appointment_system.phone_code_effective(appointment_system.current_business());')

    def site_phone_code(self):
        return self.db.value("SELECT (appointment_system.public_read_document())->'site'->'phone_code';")

    def test_a_failed_send_and_a_failed_report_leave_the_code_on(self):
        document = deepcopy(self.document)
        document['booking_verification'] = {'email': False, 'sms': True}
        self.use(document)
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.effective(), 't')
        self.assertIs(self.site_phone_code(), True)
        # A code SMS that MSG91 refused, and a report that one failed: recorded as today, configuration untouched.
        job = self.insert(subject='code', lane='verification_sms', kind='code', recipient='visitor', channel='sms',
                          event_key='challenge:' + str(uuid4()) + ':1', state='failed', not_sent_reason=None,
                          last_error_code='message_rejected', provider_request_id='req-failed-1',
                          destination_digest='a' * 64, template_keys=['x'], pack_revision=1)
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_note_message_delivery('req-failed-1','failed','sms_status_2',NULL);"), 't')
        self.assertEqual(self.db.scalar('SELECT delivery FROM appointment_system.message_jobs WHERE id=' + literal(job) + ';'), 'failed')
        self.assertEqual(self.effective(), 't')
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertIs(self.site_phone_code(), True)
        # Only the configuration turns it off: SMS disconnected by the team's step.
        self.connect('sms', state='disconnected')
        self.assertEqual(self.effective(), 'f')
        self.assertIs(self.site_phone_code(), False)
