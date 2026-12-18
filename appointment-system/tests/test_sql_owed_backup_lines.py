"""Tests owed by P4 L2, L3 with I9, and review (c) 5 (chunk 03, lane T2), on a real database, all invented.

L2: the backup's three new invariants (`backup/database.INVARIANTS`), each 0 on a clean copy and counting its fault.
L3 / I9 / (c) 5: the restore barrier's lines (latest 064): every phone-code grant revoked, every challenge ended, the code
SMS rows suppressed with their sealed code dropped, other messages being sent marked `delivery_unknown`, pending ones kept;
each astrologer's receipt counter raised by 100 with the gap recorded, so no number is issued twice.
O5 M5 (review (b)): `phone_grant_unbound`'s converse arm, a direct booking promised the phone code with no used grant.
L4: `recovery_due_work` (latest 065) against its predecessor of 049, made from that migration's own text as a temporary
view over the same rows: only the message lanes' rows and the "Meet waiting" check are new; the only earlier rows gone are
emails held at 'infinity' for a Meet link; held and not-sent messages are never due; the worker's run still begins.
"""
import re
import time
from pathlib import Path
from uuid import uuid4

from appointment_system.backup.database import INVARIANTS
from tools.checks.sql_target import literal
from . import test_sql_owed_phone_code as phone_code
from .owed_privacy import Journal, PrivacyFixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
NEW = ('booking_number_missing', 'receipt_number_out_of_sequence', 'phone_grant_unbound')
OTHER = '+919812345699'


class Invariants(PrivacyFixture):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.phone_code_grants;'
                                     "DELETE FROM appointment_system.receipt_recoveries WHERE reason='Synthetic correction';")

    def counted(self):
        answer = self.db.value(INVARIANTS)
        return {name: int(answer[name]) for name in NEW}

    def grant(self, request, phone):
        self.arrange('INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,expires_at,consumed_request,'
                     'consumed_at) VALUES(' + literal(uuid4().hex * 2) + ',gen_random_uuid(),gen_random_uuid(),' + literal(phone) +
                     ",clock_timestamp()+interval '30 minutes'," + literal(request) + ',clock_timestamp())')

    def test_each_is_0_on_a_clean_copy_and_counts_its_fault(self):
        booking = self.booking()
        row = self.booking_row(booking)
        self.assertEqual(self.counted(), dict.fromkeys(NEW, 0))
        self.assertRegex(row['receipt_number'], '^AS/[0-9]{2}-[0-9]{2}/[0-9]{4}$')
        where = ' WHERE id=' + literal(booking)

        # The table's own check stops a missing number today; the invariant is for a copy where it did not (its check set
        # aside for this one count, then made again over the same rows).
        definition = self.db.scalar("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='bookings_format_3_facts';")
        again = ('ALTER TABLE appointment_system.bookings ADD CONSTRAINT bookings_format_3_facts ' + definition + ';')
        self.db.sql('ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_format_3_facts;')
        self.addCleanup(lambda: self.db.scalar("SELECT count(*) FROM pg_constraint WHERE conname='bookings_format_3_facts';") == '1'
                        or self.db.sql(again))
        self.arrange('UPDATE appointment_system.bookings SET booking_number=NULL' + where)
        self.assertEqual(self.counted()['booking_number_missing'], 1)
        self.arrange('UPDATE appointment_system.bookings SET booking_number=' + literal(row['booking_number']) + where)
        self.db.sql(again)

        prefix, year, number = row['receipt_number'].split('/')
        # Chunk 04 (076, RD-90): the counter is the receipt prefix's, not the astrologer's.
        counter = self.db.value('SELECT to_jsonb(c) FROM appointment_system.receipt_counters c WHERE receipt_prefix=' + literal(prefix) +
                                ' AND financial_year=' + literal(year) + ';')
        # The counter is at least the booking's own number (a restore before this case may have raised it by 100).
        self.assertGreaterEqual(counter['last_number'], int(number))
        self.arrange('UPDATE appointment_system.bookings SET receipt_number=' + literal(prefix + '/' + year + '/' +
                     str(counter['last_number'] + 1).zfill(4)) + where)
        self.assertEqual(self.counted()['receipt_number_out_of_sequence'], 1)
        self.arrange('UPDATE appointment_system.bookings SET receipt_number=' + literal(prefix + '/' + year + '/' +
                     str(counter['last_number']).zfill(4)) + where)
        self.assertEqual(self.counted()['receipt_number_out_of_sequence'], 0)
        self.arrange('UPDATE appointment_system.bookings SET receipt_number=' + literal(row['receipt_number']) + where)
        self.arrange('DELETE FROM appointment_system.receipt_counters WHERE receipt_prefix=' + literal(prefix) + ' AND financial_year=' +
                     literal(year))
        self.assertEqual(self.counted()['receipt_number_out_of_sequence'], 1)
        self.arrange('INSERT INTO appointment_system.receipt_counters SELECT * FROM jsonb_populate_record(NULL::appointment_system.receipt_counters,' +
                     literal(counter) + '::jsonb)')
        self.assertEqual(self.counted(), dict.fromkeys(NEW, 0))

    def test_phone_grant_unbound_follows_the_number_the_code_was_sent_to(self):
        booking = self.booking()
        request = self.booking_row(booking)['request_id']
        self.grant(request, '+919812345670')
        self.assertEqual(self.counted()['phone_grant_unbound'], 0)
        self.db.sql('TRUNCATE appointment_system.phone_code_grants;')
        # A grant on another number counts, until the earliest correction shows the code went to that number.
        self.grant(request, OTHER)
        self.assertEqual(self.counted()['phone_grant_unbound'], 1)
        for previous, created in ((OTHER, "-interval '2 hours'"), ('+919812345698', "-interval '1 hour'")):
            self.arrange('INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,'
                         'previous_revision,revision,previous_phone,new_phone,created_at) VALUES(gen_random_uuid(),' + literal(request) +
                         ",'contact_correction','team','Synthetic correction','pay_synthetic',1,2," + literal(previous) +
                         ",'+919812345670',clock_timestamp()" + created + ')')
        self.assertEqual(self.counted()['phone_grant_unbound'], 0)
        self.arrange("UPDATE appointment_system.receipt_recoveries SET created_at=clock_timestamp()-interval '3 hours' WHERE previous_phone="
                     "'+919812345698' AND request_id=" + literal(request))
        self.assertEqual(self.counted()['phone_grant_unbound'], 1)
        # An erased booking is not counted; a used grant with no booking is.
        self.arrange("UPDATE appointment_system.bookings SET full_name='',phone='',email=NULL,preparation='{}',personal_erased_at=clock_timestamp() WHERE id=" +
                     literal(booking))
        self.assertEqual(self.counted()['phone_grant_unbound'], 0)
        self.grant(str(uuid4()), OTHER)
        self.assertEqual(self.counted()['phone_grant_unbound'], 1)

    def test_the_converse_arm_counts_a_direct_booking_promised_the_code_without_its_grant(self):
        booking = self.booking()
        request = self.booking_row(booking)['request_id']
        self.arrange("UPDATE appointment_system.bookings SET payment_method='direct',hold_expires_at=NULL,receipt_number=NULL,service_snapshot=jsonb_set(jsonb_set(service_snapshot,"
                     "'{promise,payment}','\"direct\"'),'{promise,phone_code}','true') WHERE id=" + literal(booking))
        self.assertEqual(self.counted()['phone_grant_unbound'], 1)
        self.grant(request, '+919812345670')
        self.assertEqual(self.counted()['phone_grant_unbound'], 0)
        self.db.sql('TRUNCATE appointment_system.phone_code_grants;')
        # Not promised the code, older than a year, or erased: not counted.
        for change, undo in (("service_snapshot=jsonb_set(service_snapshot,'{promise,phone_code}','false')",
                              "service_snapshot=jsonb_set(service_snapshot,'{promise,phone_code}','true')"),
                             ("created_at=created_at-interval '367 days'", "created_at=created_at+interval '367 days'"),
                             ("full_name='',phone='',email=NULL,preparation='{}',personal_erased_at=clock_timestamp()", None)):
            with self.subTest(change):
                self.arrange('UPDATE appointment_system.bookings SET ' + change + ' WHERE id=' + literal(booking))
                self.assertEqual(self.counted()['phone_grant_unbound'], 0)
                if undo:
                    self.arrange('UPDATE appointment_system.bookings SET ' + undo + ' WHERE id=' + literal(booking))
                    self.assertEqual(self.counted()['phone_grant_unbound'], 1)


# Chunk 04 (076, S-2): counters and gaps are per receipt prefix; a prefix no person names today (as an older booking's
# frozen seller leaves it).
RETIRED = 'QZ'


class Barrier(Journal, phone_code.PhoneCodeFixture):
    """L3, I9 and review (c) 5."""

    def test_the_barrier_revokes_every_grant_ends_every_challenge_and_never_sends_twice(self):
        waiting = self.start(self.context())
        grant = self.verified(self.context(), phone_code.OTHER)
        pending, sending = 'booking_id=' + literal(str(uuid4())), 'booking_id=' + literal(str(uuid4()))
        for where in (pending, sending):
            self.assertEqual(self.queue(booking=where.split("'")[1]), 1)
        self.arrange("UPDATE appointment_system.message_jobs SET state='processing',lease_token=gen_random_uuid(),"
                     "lease_expires_at=clock_timestamp()+interval '90 seconds' WHERE " + sending)
        code_job = 'id=' + literal(waiting['job'])
        self.assertEqual(self.only(code_job)['state'], 'pending')
        fy = self.db.scalar('SELECT appointment_system.receipt_financial_year(clock_timestamp());')
        # A counter whose prefix no person names today (as an older booking's frozen seller leaves it), made and removed here.
        counter = ' WHERE receipt_prefix=' + literal(RETIRED) + ' AND financial_year=' + literal(fy)
        self.db.sql('DELETE FROM appointment_system.receipt_counters' + counter + ';INSERT INTO appointment_system.receipt_counters'
                    '(receipt_prefix,financial_year,last_number) VALUES(' + literal(RETIRED) + ',' + literal(fy) + ',7);')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.receipt_counters' + counter + ';')
        before = dict(self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(receipt_prefix,last_number)),'[]'::jsonb) FROM "
                                    'appointment_system.receipt_counters WHERE financial_year=' + literal(fy) + ';'))
        operation, _ = self.restore()

        self.assertIsNotNone(self.grant(grant)['revoked_at'])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.phone_code_grants WHERE revoked_at IS NULL;'), '0')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.phone_code_challenges WHERE expires_at>clock_timestamp();'), '0')
        code = self.only(code_job)
        self.assertEqual((code['state'], code['values']), ('suppressed', None))
        self.assertEqual(self.only(sending)['state'], 'delivery_unknown')
        self.assertEqual(self.only(pending)['state'], 'pending')
        # Every receipt prefix the settings name gets a counter, and every counter of the year (one an earlier booking left
        # for a prefix no one names today included, row VP-8) is raised by 100, the skipped numbers recorded against this restore.
        after = dict(self.db.value("SELECT jsonb_agg(jsonb_build_array(receipt_prefix,last_number)) FROM appointment_system.receipt_counters "
                                   'WHERE financial_year=' + literal(fy) + ';'))
        prefixes = set(self.db.value("SELECT jsonb_agg(item#>>'{seller,receipt_prefix}') FROM "
                                     "jsonb_array_elements(appointment_system.current_business()->'providers') item;"))
        self.assertIn(RETIRED, before)
        self.assertEqual(set(after), prefixes | set(before))
        self.assertEqual(after, {owner: before.get(owner, 0) + 100 for owner in after})
        gaps = self.db.value("SELECT jsonb_agg(jsonb_build_array(receipt_prefix,from_number,to_number)) FROM appointment_system.receipt_number_gaps "
                             'WHERE restore_operation=' + literal(operation) + ';')
        self.assertEqual(sorted(map(tuple, gaps)), sorted((owner, before.get(owner, 0) + 1, after[owner]) for owner in after))


def view_049():
    """The body of 049's `recovery_due_work` (its CREATE OR REPLACE VIEW, up to the closing semicolon)."""
    text = next(MIGRATIONS.glob('049_*.sql')).read_text(encoding='utf-8')
    found = re.search(r'CREATE OR REPLACE VIEW appointment_system\.recovery_due_work AS\n(.*?);\s*$', text, re.S | re.M)
    return found.group(1)


class DueWork(PrivacyFixture):
    """L4."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def rows(self, view):
        return [tuple(row) for row in self.db.value(
            "SELECT coalesce(jsonb_agg(jsonb_build_array(lane,resource,due) ORDER BY lane,resource,due),'[]'::jsonb) FROM " + view + ';')]

    def compare(self):
        """(rows only in today's view, rows only in 049's), over the same data in one session."""
        answer = self.db.value('CREATE TEMP VIEW prior AS ' + view_049() + ";SELECT jsonb_build_object("
                               "'new',(SELECT coalesce(jsonb_agg(jsonb_build_array(lane,resource,due)),'[]'::jsonb) FROM "
                               '(SELECT * FROM appointment_system.recovery_due_work EXCEPT ALL SELECT * FROM prior) x),'
                               "'gone',(SELECT coalesce(jsonb_agg(jsonb_build_array(lane,resource,due)),'[]'::jsonb) FROM "
                               '(SELECT * FROM prior EXCEPT ALL SELECT * FROM appointment_system.recovery_due_work) y));')
        return [tuple(row) for row in answer['new']], [tuple(row) for row in answer['gone']]

    def held(self):
        return int(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs WHERE next_attempt_at='infinity' AND "
                                  "state IN ('pending','retry_wait','delivery_unknown','processing');"))

    def expected(self):
        rows = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(lane,CASE WHEN lane='verification_sms' THEN 'code' ELSE 'message' END,"
                             "greatest(next_attempt_at,coalesce(lease_expires_at,next_attempt_at)))),'[]'::jsonb) FROM appointment_system.message_jobs "
                             "WHERE state IN ('pending','processing');")
        meet = self.db.value("SELECT jsonb_agg(jsonb_build_array('messages','message',q.first+interval '30 minutes')) FROM (SELECT min(m.created_at) "
                             "AS first FROM appointment_system.message_jobs m JOIN appointment_system.bookings b ON b.id=m.booking_id AND "
                             "m.revision=b.revision WHERE m.subject='booking' AND m.kind IN ('booking','moved')) q WHERE q.first IS NOT NULL;")
        return [tuple(row) for row in rows + (meet or [])]

    def test_only_the_message_rows_are_new_and_only_held_emails_left_out(self):
        booking = self.booking()
        messages = int(self.db.scalar("SELECT count(*) FROM appointment_system.message_jobs WHERE state IN ('pending','processing');"))
        self.assertGreater(messages, 0)
        new, gone = self.compare()
        # Exactly one row per message being or to be sent, and the 30-minute "Meet waiting" check (no Meet link yet for
        # this confirmed Google Meet booking), written out independently of the view.
        expected = self.expected()
        self.assertEqual(len(expected), messages + 1)
        self.assertEqual(sorted(new), sorted(expected))
        self.assertEqual(gone, [('notification_email', 'booking', 'infinity')] * self.held())
        # An email held at 'infinity' for a Meet link: due in 049's view, never in today's.
        self.arrange("UPDATE appointment_system.delivery_jobs SET state='pending',next_attempt_at='infinity' WHERE booking_id=" + literal(booking) +
                     " AND kind='booking_ack' AND recipient_role='customer'")
        held = self.held()
        new, gone = self.compare()
        self.assertGreater(held, 0)
        self.assertEqual(gone, [('notification_email', 'booking', 'infinity')] * held)
        # Held and not-sent messages are never due.
        self.arrange("UPDATE appointment_system.message_jobs SET state='held' WHERE booking_id=" + literal(booking) + " AND state='pending'")
        self.assertEqual(sorted(self.compare()[0]), sorted(self.expected()))
        self.assertEqual(len(self.expected()), 1)
        # The worker's run begins over the view with an 'infinity' row in it.
        release = 'a' * 64
        self.db.sql('TRUNCATE appointment_system.worker_runs CASCADE;')
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.worker_runs CASCADE;')
        self.db.scalar('SELECT appointment_system.configure_worker_release(' + literal(release) + ');')
        plan = self.db.value('SELECT appointment_system.begin_recovery_run(' + literal(str(uuid4())) + ',' + literal(release) + ',' +
                             str(int(time.time() * 1000)) + ');', role='abs_worker')
        self.assertIn('run_id', plan)
