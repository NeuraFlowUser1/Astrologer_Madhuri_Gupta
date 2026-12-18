"""Owed by P5 (register `2026-11-27-v2-p5-sign-in-and-filter/tests-owed.md`), the format 3 parts, all invented.

Chunk 03's ledger rows P5 §1.1 (her three kept tables), §1.7 (their removal at a year), §3.4 (the caller check's
handover and restore lists), §3.6 (her area while booking is OFF, the worker on the OFF move's jobs, and her calls
stopped in a restore, a handover and maintenance), §3.7 (the owner branch never for her login), §3.8 (the detail's
facts, the range and the lookup by number), §3.9 (the access records), §3.10 (the races: a move against archiving
and two moves, each in both orders) and §5.5 (review RA-5: the restore's `copy_as_of` counts her security events).
After 073: §3.3 (her login's catalogue) and the version 1 and 2 parts of §3.8 and §3.9 (the ledger's second pass:
the range and the lookup by number keep their gate, so an unconverted website's saved document is refused with
`upgrade_required` and no access record is written; through the plug the gate is `settings_format_old`,
`test_plug_routes.Opening.test_every_refusal_of_plug_open`).

Since 064 her own sign-in is gone: of 058's eight tables three stay (`provider_sessions`, `provider_sign_in_events`,
`provider_security_events`, test_sql_plug_removals), and her sessions are the plug's leases. Every call runs through
the login the plug uses (`test_sql_days_off.DaysOffFixture`): the provider login with a client staff lease for her
(Asha), the company login with the master's lease for the owner's support area.
"""
from datetime import datetime, timedelta, timezone
import json
from threading import Thread
import time
from uuid import uuid4

from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .plug_fixtures import lease
from .sql_settings_v3 import SettingsV3Fixture
from .sql_store import IsolatedStore
from .test_sql_booking import BookingFixture
from .test_sql_company import CompanyFixture
from .test_sql_days_off import CLIENT, COMPANY, PROVIDER, ZONE, DaysOffFixture, document, local, minutes_from_now
from .test_sql_plug_removals import MAINTENANCE
from .test_sql_staff_v3 import FORMAT_3_FACTS
from .test_sql_v12_retired import SHAPES, case

HEX = 'a' * 64
TABLES = ('provider_sessions', 'provider_sign_in_events', 'provider_security_events')


def expression(value):
    """A value as SQL: `Raw` text as it is, a dict or list as jsonb, anything else as a literal."""
    if isinstance(value, Raw):
        return value.text
    if isinstance(value, (dict, list)):
        return literal(json.dumps(value)) + '::jsonb'
    return literal(value)


class Raw:
    def __init__(self, text):
        self.text = text


def insert(table, row):
    return ('INSERT INTO appointment_system.' + table + '(' + ','.join(row) + ') VALUES(' +
            ','.join(expression(value) for value in row.values()) + ');')


def at(instant, minutes=0):
    """One fixed instant (rows whose checks tie two times together are written from one instant, never from two
    clock_timestamp() reads: register §4's probe lesson)."""
    return Raw(literal((instant + timedelta(minutes=minutes)).isoformat()) + '::timestamptz')


def session_row(instant, **changes):
    return {'token_digest': uuid4().hex * 2, 'provider_id': 'asha', 'csrf_hash': HEX, 'method': 'code', 'code_only': True,
            'restore_generation': str(uuid4()), 'credential_revision': 1, 'created_at': at(instant),
            'fresh_until': at(instant, 10), 'expires_at': at(instant, 8 * 60), 'last_used_at': at(instant),
            'device_label': 'Phone', 'source_digest': HEX} | changes


def sign_in_row(instant, **changes):
    return {'provider_id': 'asha', 'method': 'password', 'outcome': 'signed_in', 'device_label': 'Phone',
            'source_digest': HEX, 'happened_at': at(instant)} | changes


def security_row(instant, **changes):
    return {'provider_id': 'asha', 'kind': 'password_set', 'actor': 'provider', 'detail': {}, 'happened_at': at(instant)} | changes


class OwedFixture(DaysOffFixture):
    """DaysOffFixture with her lease's parts named, a transaction held open, and a call timed."""

    def setUp(self):
        super().setUp()
        self.mine = self.holders['client_staff']

    def statement(self, role, name, *values, holder=None):
        session, _, client, place = holder or self.holders[role]
        return ('SELECT appointment_system.' + name + '(' + ','.join(
            literal(value) for value in (session, client, place, *values)) + ');')

    def login(self, role):
        return PROVIDER if role == 'client_staff' else COMPANY

    def held(self, statement, *, role='postgres', seconds=3):
        """Runs a statement, keeps its transaction (and its locks) open a while, and keeps its own result."""
        outcome = {}
        sleep = 'SELECT pg_sleep(' + str(seconds) + ');'

        def run():
            outcome['result'] = self.db.sql('BEGIN;' + statement + sleep + 'COMMIT;', role=role, check=False)

        thread = Thread(target=run)
        self.addCleanup(thread.join)
        thread.start()
        started = any(self.db.scalar('SELECT count(*) FROM pg_stat_activity WHERE query=' + literal(sleep) +
                                     " AND state='active';") == '1' for _ in range(100))
        self.assertTrue(started, 'The held transaction never started.')
        return thread, outcome

    def committed(self, thread, outcome):
        thread.join()
        self.assertEqual(outcome['result'].returncode, 0, outcome['result'].stderr[:600])
        return [json.loads(line) for line in outcome['result'].stdout.splitlines() if line.startswith('{')]

    def timed(self, statement, *, role):
        started = time.monotonic()
        answer = self.db.value(statement, role=role)
        return answer, time.monotonic() - started


# ---------- §1.1 her three kept tables ----------

class TablesSQL(OwedFixture):
    """Every constraint of the three kept tables refuses its bad row; the good rows (and the edges) are accepted."""

    REFUSED = {
        'provider_sessions': (
            ('provider_sessions_code_only', {'method': 'password'}),
            ('provider_sessions_csrf_hash_check', {'csrf_hash': 'A' * 64}),
            ('provider_sessions_device_label_check', {'device_label': ''}),
            ('provider_sessions_device_label_check', {'device_label': 'x' * 41}),
            ('provider_sessions_life', 'eight hours and a minute'),
            ('provider_sessions_life', 'fresh at its start'),
            ('provider_sessions_life', 'fresh after its end'),
            ('provider_sessions_method_check', {'method': 'sms'}),
            ('provider_sessions_provider_id_check', {'provider_id': 'Asha'}),
            ('provider_sessions_revoked', 'revoked without a reason'),
            ('provider_sessions_revoked', {'revoked_reason': 'signed_out'}),
            ('provider_sessions_revoked_reason_check', 'an unknown reason'),
            ('provider_sessions_source_digest_check', {'source_digest': 'abc'}),
            ('provider_sessions_token_digest_check', {'token_digest': 'g' * 64}),
        ),
        'provider_sign_in_events': (
            ('provider_sign_in_events_device_label_check', {'device_label': ''}),
            ('provider_sign_in_events_method_check', {'method': 'plug'}),
            ('provider_sign_in_events_outcome_check', {'outcome': 'locked'}),
            ('provider_sign_in_events_provider_id_check', {'provider_id': 'Asha'}),
            ('provider_sign_in_events_source_digest_check', {'source_digest': 'x'}),
        ),
        'provider_security_events': (
            ('provider_security_events_actor_check', {'actor': 'visitor'}),
            ('provider_security_events_detail_check', {'detail': []}),
            ('provider_security_events_detail_check', {'detail': {'note': 'x' * 2100}}),
            ('provider_security_events_input_digest_check', 'an operation with a short digest'),
            ('provider_security_events_kind_check', {'kind': 'password_guessed'}),
            ('provider_security_events_operation', {'operation_id': str(uuid4())}),
            ('provider_security_events_provider_id_check', {'provider_id': 'Asha'}),
            ('provider_security_events_restore', {'provider_id': None}),
            ('provider_security_events_restore', {'kind': 'restore_confirm_again', 'actor': 'restore'}),
            ('provider_security_events_result_check', 'an operation with a list for its result'),
        ),
    }

    def row(self, table, instant, change):
        named = {
            'eight hours and a minute': {'expires_at': at(instant, 8 * 60 + 1)},
            'fresh at its start': {'fresh_until': at(instant)},
            'fresh after its end': {'fresh_until': at(instant, 8 * 60 + 1)},
            'revoked without a reason': {'revoked_at': at(instant, 5)},
            'an unknown reason': {'revoked_at': at(instant, 5), 'revoked_reason': 'expired'},
            'an operation with a short digest': {'operation_id': str(uuid4()), 'input_digest': 'abc', 'result': {}},
            'an operation with a list for its result': {'operation_id': str(uuid4()), 'input_digest': HEX, 'result': []},
        }
        changes = named[change] if isinstance(change, str) else change
        return {'provider_sessions': session_row, 'provider_sign_in_events': sign_in_row,
                'provider_security_events': security_row}[table](instant, **changes)

    def attempt(self, table, row):
        return self.db.sql('BEGIN;' + insert(table, row) + 'ROLLBACK;', check=False)

    def test_every_check_refuses_its_bad_row_and_each_check_is_tried(self):
        instant = datetime.now(timezone.utc).replace(microsecond=0)
        for table, cases in self.REFUSED.items():
            names = set(self.db.value("SELECT jsonb_agg(conname) FROM pg_constraint WHERE contype='c' AND conrelid="
                                      "'appointment_system." + table + "'::regclass;"))
            self.assertEqual({name for name, _ in cases}, names, table)
            for name, change in cases:
                with self.subTest(table=table, constraint=name, change=change):
                    result = self.attempt(table, self.row(table, instant, change))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('violates check constraint "' + name + '"', result.stderr)

    def test_the_good_rows_and_the_edges_are_accepted(self):
        instant = datetime.now(timezone.utc).replace(microsecond=0)
        accepted = (
            ('provider_sessions', session_row(instant)),  # exactly eight hours, fresh inside them
            ('provider_sessions', session_row(instant, method='password', code_only=False, fresh_until=at(instant, 8 * 60),
                                              revoked_at=at(instant, 5), revoked_reason='lease_ended', device_label='x' * 40)),
            ('provider_sessions', session_row(instant, method='plug', revoked_at=at(instant, 5), revoked_reason='restore')),
            ('provider_sign_in_events', sign_in_row(instant)),
            ('provider_sign_in_events', sign_in_row(instant, provider_id=None, method='code', outcome='code_needed')),
            ('provider_security_events', security_row(instant)),
            ('provider_security_events', security_row(instant, actor='owner', kind='sign_in_disabled', operation_id=str(uuid4()),
                                                      input_digest=HEX, result={'saved': True}, detail={'note': 'x' * 1900})),
            ('provider_security_events', security_row(instant, provider_id=None, kind='restore_confirm_again', actor='restore')),
        )
        for table, row in accepted:
            with self.subTest(table=table, row=sorted(row)):
                result = self.attempt(table, row)
                self.assertEqual(result.returncode, 0, result.stderr[:400])

    def test_no_foreign_key_and_no_trigger_on_the_removable_tables(self):
        for table in TABLES:
            with self.subTest(table=table):
                regclass = "'appointment_system." + table + "'::regclass"
                self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_constraint WHERE contype='f' AND (conrelid=" + regclass +
                                                ' OR confrelid=' + regclass + ');'), '0')
                self.assertEqual(self.db.scalar('SELECT count(*) FROM pg_trigger WHERE tgrelid=' + regclass + ';'), '0')
                # The removal pass deletes them by their own keys (068 privacy_remove_day); nothing else may hold them.
                self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_constraint WHERE contype IN ('p','u') AND conrelid=" +
                                                regclass + " AND conname NOT IN ('" + table + "_pkey','provider_security_events_operation_id_key');"),
                                 '0')


# ---------- §1.7 their removal at a year ----------

class RemovalSQL(OwedFixture):
    CUTOFF = "clock_timestamp()-interval '366 days'"
    KEYS = {'provider_sign_in_events': 'id::text', 'provider_security_events': 'id::text', 'provider_sessions': 'token_digest'}

    def rows(self, days):
        """One sign-in record, one security event and one ended session, written (or ended) `days` ago."""
        instant = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=days)
        sign_in, security = str(uuid4()), str(uuid4())
        session = session_row(instant - timedelta(hours=8), revoked_at=at(instant), revoked_reason='signed_out')
        self.db.sql(insert('provider_sign_in_events', sign_in_row(instant, id=sign_in)) +
                    insert('provider_security_events', security_row(instant, id=security)) + insert('provider_sessions', session))
        written = {'provider_sign_in_events': sign_in, 'provider_security_events': security,
                   'provider_sessions': session['token_digest']}
        self.addCleanup(self.forget_rows, written)
        return written

    def forget_rows(self, written):
        self.db.sql(''.join('DELETE FROM appointment_system.' + table + ' WHERE ' + self.KEYS[table] + '=' + literal(key) + ';'
                            for table, key in written.items()))

    def count(self, table, key):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.' + table + ' WHERE ' + self.KEYS[table] + '=' +
                                  literal(key) + ';'))

    def test_her_records_go_a_year_after_they_were_written_or_ended_and_not_before(self):
        old, kept = self.rows(367), self.rows(365)
        traced = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('source',source,'key',key,'target',target)),'[]'::jsonb) "
                               'FROM appointment_system.privacy_trace_rows(' + self.CUTOFF + ") WHERE source IN ('" +
                               "','".join(TABLES) + "');")
        keys = {(row['source'], row['key']) for row in traced}
        for table, key in old.items():
            self.assertIn((table, key), keys, table)
        for table, key in kept.items():
            self.assertNotIn((table, key), keys, table)
        for target in {row['target'] for row in traced}:  # owner-only: the privacy runner calls it
            self.db.scalar("SELECT appointment_system.privacy_remove_day('message_traces'," + literal(target) + ',' + self.CUTOFF + ');')
        for table, key in old.items():
            self.assertEqual(self.count(table, key), 0, table)
        for table, key in kept.items():
            self.assertEqual(self.count(table, key), 1, table)

    def test_a_live_session_is_never_in_the_pass(self):
        instant = datetime.now(timezone.utc).replace(microsecond=0)
        live = session_row(instant - timedelta(minutes=30))
        self.db.sql(insert('provider_sessions', live))
        self.addCleanup(self.forget_rows, {'provider_sessions': live['token_digest']})
        # Even with a cut-off past its end, a session neither revoked nor expired before the cut-off is kept.
        traced = self.db.scalar("SELECT count(*) FROM appointment_system.privacy_trace_rows(clock_timestamp()-interval '1 hour') "
                                "WHERE source='provider_sessions' AND key=" + literal(live['token_digest']) + ';')
        self.assertEqual(traced, '0')


# ---------- §3.4 and §3.6 her calls stopped in a handover, a restore and maintenance ----------

HANDOVER = ("INSERT INTO appointment_system.conversion_handover(id,installation_id,source_layout,source_digest,phase,writer_roles,"
            "provider_accounts,source_counts,release_digest) SELECT gen_random_uuid(),installation_id,'synthetic',repeat('a',64),"
            "PHASE,'{}'::text[],'[]'::jsonb,'{}'::jsonb,repeat('b',64) FROM appointment_system.installation WHERE singleton;")
# An unfinished restore of a new generation (no completion can name it).
RESTORE = ('UPDATE appointment_system.control_product_state SET restore_generation=GENERATION WHERE singleton;'
           "INSERT INTO appointment_system.control_restore_operations(id,external_snapshot,archived_snapshot,result_snapshot) "
           "VALUES(gen_random_uuid(),'{}'::jsonb,'{}'::jsonb,jsonb_build_object('restore_generation',GENERATION));")


class StoppedSQL(OwedFixture):
    def as_login(self, setup, statement, login):
        """The owner arranges the state and the login calls inside one transaction, which is rolled back."""
        return self.db.sql('BEGIN;' + setup + 'SET LOCAL SESSION AUTHORIZATION ' + login + ';' + statement + 'ROLLBACK;',
                           check=False)

    def calls(self, booking):
        day = local(3, '10:00')[:10]
        return {'client_staff': self.statement('client_staff', 'studio_appointment_detail', booking['claim']),
                'master': self.statement('master', 'studio_calendar_month', day)}

    def test_a_handover_stops_her_login_as_it_stops_the_owner_s(self):
        booking = self.book('asha', local(3, '10:00'))
        for role, statement in self.calls(booking).items():
            for phase in ('journal_only', 'fenced', 'imported'):
                with self.subTest(role=role, phase=phase):
                    result = self.as_login(HANDOVER.replace('PHASE', literal(phase)), statement, self.login(role))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('controlled handover in progress', result.stderr)
            with self.subTest(role=role, phase='prepared'):
                result = self.as_login(HANDOVER.replace('PHASE', "'prepared'"), statement, self.login(role))
                self.assertEqual(result.returncode, 0, result.stderr[:300])
                self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1])['code'], 'ok')

    def test_an_unfinished_restore_stops_her_login_as_it_stops_the_owner_s(self):
        booking = self.book('asha', local(3, '10:00'))
        setup = RESTORE.replace('GENERATION', literal(str(uuid4())) + '::uuid')
        for role, statement in self.calls(booking).items():
            with self.subTest(role=role):
                result = self.as_login(setup, statement, self.login(role))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('isolated recovery completion required', result.stderr)
                # The same call with the restore completed (no restore of the current generation) answers.
                result = self.as_login('', statement, self.login(role))
                self.assertEqual(result.returncode, 0, result.stderr[:300])

    def test_the_caller_check_lists_name_provider(self):
        body = self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.require_registered_caller(text[])'::regprocedure;")
        self.assertIn("purpose IN ('web','staff','worker','company','provider')", body)
        self.assertIn("purpose IN ('web','staff','worker','company','journal','provider')", body)

    def test_her_call_waits_for_maintenance_and_then_answers(self):
        booking = self.book('asha', local(3, '10:00'))
        for name, values, code in (('studio_appointment_detail', (booking['claim'],), 'ok'),
                                   ('studio_appointment_reschedule', (str(uuid4()), booking['claim'], 1, 'Moved from the room',
                                                                       local(4, '10:30')), 'rescheduled')):
            with self.subTest(name=name):
                thread, outcome = self.held('SELECT pg_advisory_xact_lock(83124,5);')
                answer, waited = self.timed(self.statement('client_staff', name, *values), role=PROVIDER)
                self.committed(thread, outcome)
                self.assertGreater(waited, 1)
                self.assertEqual(answer['code'], code)


# ---------- §3.6 her area while booking is OFF, and the worker on the OFF move's jobs ----------

class OffSQL(OwedFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "');")
        self.worker = IsolatedStore(self.db, 'abs_worker')

    def off(self):
        """Booking OFF (the owner's switch); a booking is written before it, as a visitor can make none while it is off."""
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true;')

    def test_her_area_answers_while_booking_is_off(self):
        booking = self.book('asha', local(3, '10:00'))
        started = self.book('asha', minutes_from_now(-90))
        self.off()
        day, next_day = local(3, '10:00')[:10], local(4, '10:00')[:10]
        for name, values in (('studio_appointment_detail', (booking['claim'],)), ('studio_booking_by_number', (booking['number'],)),
                             ('studio_calendar_list', (day, None)), ('studio_calendar_range', (day, next_day)),
                             ('studio_calendar_month', (day,)), ('studio_move_times', (booking['claim'],))):
            with self.subTest(name=name):
                self.assertEqual(self.call('client_staff', name, *values)['code'], 'ok')
        self.assertEqual(self.move('client_staff', booking, local(4, '10:30'))['code'], 'rescheduled')
        self.assertEqual(self.cancel('client_staff', started)['code'], 'cancelled')
        closure = self.close('client_staff', 'asha', local(5, '10:00'), local(5, '12:00'))
        self.assertEqual(closure['code'], 'closed')
        self.assertEqual(self.reopen('client_staff', closure['claim_ids'][0])['code'], 'reopened')

    def her_calendar(self):
        """Her calendar connected, as her finished consent leaves it (SettingsV3Fixture.calendar); put back as it was."""
        before = self.db.scalar("SELECT grant_id FROM appointment_system.google_resources WHERE resource='calendar_asha';")
        existed = self.db.scalar("SELECT count(*) FROM appointment_system.google_resources WHERE resource='calendar_asha';") == '1'
        SettingsV3Fixture.calendar(self, 'asha')
        grant = self.db.scalar("SELECT grant_id FROM appointment_system.google_resources WHERE resource='calendar_asha';")
        put_back = ("UPDATE appointment_system.google_resources SET grant_id=" + (literal(before) if before else 'NULL') +
                    " WHERE resource='calendar_asha';" if existed else
                    "DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';")
        self.addCleanup(self.db.sql, put_back + 'DELETE FROM appointment_system.google_resource_grants WHERE id=' + literal(grant) +
                        ';SELECT appointment_system.refresh_public_read();')

    def due_only(self, table, column, target, where):
        """Every other row of the lane waits a day and this one is due, so the claim takes exactly this one."""
        self.db.sql('UPDATE appointment_system.' + table + " SET next_attempt_at=CASE WHEN " + column + '=' + literal(target) +
                    " THEN clock_timestamp() ELSE clock_timestamp()+interval '1 day' END WHERE " + where +
                    " AND state IN ('pending','retry_wait');")

    def test_the_worker_carries_out_the_off_move_s_calendar_and_messages(self):
        self.her_calendar()
        booking = self.book('asha', local(3, '10:00'))
        # As the checkout writes a format 3 booking (facts_version 2, StaffV3 MessagesSQL): the worker's jobs carry her id.
        self.db.sql('UPDATE appointment_system.bookings SET service_snapshot=service_snapshot||\'{"facts_version":2,'
                    '"resource_name":"Asha ji"}\'::jsonb WHERE id=' + literal(booking['booking']) + ';')
        self.off()
        self.assertEqual(self.move('client_staff', booking, local(4, '10:30'))['code'], 'rescheduled')
        # Her calendar: the old event removed and the moved one made, through the calendar lane.
        for kind, revision, state in (('booking_cancelled', 1, 'done'), ('booking_calendar', 2, 'done')):
            with self.subTest(kind=kind):
                target = self.db.scalar("SELECT id::text FROM appointment_system.delivery_jobs WHERE recipient_role='calendar' AND "
                                        'booking_id=' + literal(booking['booking']) + ' AND kind=' + literal(kind) +
                                        ' AND booking_revision=' + str(revision) + ';')
                self.due_only('delivery_jobs', 'id', target, "recipient_role='calendar'")
                job = self.worker.claim_google_delivery('calendar')
                self.assertEqual((job['id'], job['kind'], job['booking_revision'], job['obsolete']), (target, kind, revision, False))
                event = self.db.scalar('SELECT appointment_system.calendar_event_identity(id,' + str(revision) + ',calendar_protocol) '
                                       'FROM appointment_system.bookings WHERE id=' + literal(booking['booking']) + ';')
                meet = 'https://meet.google.com/abc-defg-hij' if kind == 'booking_calendar' else None
                self.assertIs(self.worker.finish_google_delivery(job, state, event if kind == 'booking_calendar' else None, meet,
                                                                 None, 15), True)
                self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.delivery_jobs WHERE id=' + literal(target) + ';'),
                                 'completed')
        # Her and the visitor's messages, through the messages lane: the move queued them (here `not_connected`, no
        # channel being connected on this database); as the queue writes them once connected (053 D2), they are due.
        self.db.sql("UPDATE appointment_system.provider_profiles SET contact=jsonb_build_object('phone',jsonb_build_object("
                    "'value','+919876500001')) WHERE provider_id='asha';")
        for kind, recipient in (('moved', 'visitor'), ('movedTeacher', 'her')):
            with self.subTest(kind=kind):
                job = str(uuid4())
                self.db.sql("DELETE FROM appointment_system.message_jobs WHERE channel='whatsapp' AND booking_id=" +
                            literal(booking['booking']) + ' AND kind=' + literal(kind) + ';'
                            'INSERT INTO appointment_system.message_jobs(id,subject,booking_id,revision,event_key,kind,recipient,channel,'
                            "lane,language,message_state,template_keys,pack_revision,snapshot,state,next_attempt_at) VALUES(" +
                            literal(job) + ",'booking'," + literal(booking['booking']) + ",2,''," + literal(kind) + ',' +
                            literal(recipient) + ",'whatsapp','messages','hi','-',ARRAY['moved_v1'],1,'{\"format\":3}'::jsonb,"
                            "'pending',clock_timestamp());")
                self.due_only('message_jobs', 'id::text', job, "lane='messages'")
                claimed = self.worker.claim_message_job('messages')
                self.assertEqual((claimed['id'], claimed['kind'], claimed['destination']),
                                 (job, kind, '+919876543212' if recipient == 'visitor' else '+919876500001'))
                self.worker.finish_message_job(claimed, 'sent', 'request.' + job[:8])
                self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.message_jobs WHERE id=' + literal(job) + ';'), 'sent')


# ---------- §3.7 the owner branch never for her login ----------

class OwnerBranchSQL(OwedFixture):
    def test_her_login_never_reaches_the_owner_s_branch(self):
        booking = self.book('asha', local(3, '10:00'))
        day = local(3, '10:00')[:10]
        own_session, master_session = self.mine[0], self.holders['master'][0]
        origin = self.holders['master'][3].rsplit('/company/', 1)[0]
        support = (CLIENT, self.holders['master'][3])
        calls = (('studio_appointment_detail', (booking['claim'],)), ('studio_booking_by_number', (booking['number'],)),
                 ('studio_calendar_list', (day, None)), ('studio_calendar_range', (day, day)), ('studio_calendar_month', (day,)),
                 ('studio_move_times', (booking['claim'],)),
                 ('studio_appointment_reschedule', (str(uuid4()), booking['claim'], 1, 'Moved from the room', local(4, '10:30'))),
                 ('studio_appointment_cancel', (str(uuid4()), booking['claim'], 1, 'Cancelled from the room')))
        for name, values in calls:
            for session, client, place, login in ((own_session, *support, PROVIDER), (master_session, *support, PROVIDER),
                                                  (own_session, 'provider', origin + '/studio', COMPANY)):
                with self.subTest(name=name, login=login, session=session == own_session, client=client):
                    holder = (session, None, client, place)
                    self.assertEqual(self.db.value(self.statement(None, name, *values, holder=holder), role=login),
                                     {'code': 'access_unavailable'})
        self.assertEqual(self.row(booking)['revision'], 1)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.staff_access_events;'), '0')

    def test_the_owner_s_support_answers_as_before(self):
        mine, hers = self.book('asha', local(3, '10:00')), self.book('meera', local(3, '11:00'))
        day = local(3, '10:00')[:10]
        for booking in (mine, hers):
            self.assertEqual(self.detail('master', booking)['code'], 'ok')
        listed = self.call('master', 'studio_calendar_list', day, None)
        self.assertEqual(sorted(item['resource_id'] for item in listed['items'] if item['kind'] == 'appointment'), ['asha', 'meera'])
        self.assertEqual(self.call('master', 'studio_booking_by_number', hers['number'])['code'], 'ok')
        self.assertEqual(self.move('master', hers, local(4, '10:30'))['code'], 'rescheduled')
        records = self.db.value("SELECT jsonb_agg(DISTINCT jsonb_build_array(scope_kind,provider_id)) FROM appointment_system.staff_access_events;")
        self.assertEqual(records, [['owner', None]])


# ---------- §3.8 the detail's facts, the range and the lookup by number ----------

class ReadsSQL(OwedFixture):
    HER_REASON, TEAM_REASON = 'Her own synthetic reason', 'The team synthetic reason'

    def test_the_detail_carries_each_format_3_fact_and_no_reason_of_hers_or_the_team_s(self):
        # RD-49 (063, changed behaviour): no `history` and no reasons; the facts are exactly six keys.
        booking = self.book('asha', local(3, '10:00'))
        preparation = {'birth_date': '1990-04-02', 'birth_time': '06:15', 'birth_place': 'Pune', 'notes': 'About work',
                       'person2': {'name': 'Second Visitor', 'birth_date': '1991-05-03', 'birth_time': '', 'birth_place': 'Nashik'}}
        self.db.sql('UPDATE appointment_system.bookings SET preparation=' + literal(json.dumps(preparation)) + '::jsonb WHERE id=' +
                    literal(booking['booking']) + ';')
        moved = self.call('client_staff', 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 1, self.HER_REASON,
                          local(4, '10:30'))
        self.assertEqual(moved['code'], 'rescheduled')
        moved = self.call('master', 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 2, self.TEAM_REASON,
                          local(4, '11:15'))
        self.assertEqual(moved['code'], 'rescheduled')
        day = local(4, '10:00')[:10]
        for role in ('client_staff', 'master'):
            with self.subTest(role=role):
                answer = self.detail(role, booking)
                self.assertTrue(FORMAT_3_FACTS <= set(answer), set(answer))
                self.assertNotIn('history', answer)
                self.assertEqual(answer['contact'], {'name': 'Synthetic Visitor', 'mobile': '+919876543212', 'email': 'visitor@example.test'})
                self.assertEqual(answer['people'], [
                    {'name': 'Synthetic Visitor', 'birth_date': '1990-04-02', 'birth_time': '06:15', 'birth_place': 'Pune'},
                    {'name': 'Second Visitor', 'birth_date': '1991-05-03', 'birth_time': None, 'birth_place': 'Nashik'}])
                self.assertEqual((answer['question'], answer['language'], answer['did_not_take_place']), ('About work', 'hi', False))
                self.assertEqual(answer['receipt']['booking_number'], booking['number'])
                shown = json.dumps([answer, self.call(role, 'studio_calendar_list', day, None),
                                    self.call(role, 'studio_calendar_range', day, day)], ensure_ascii=False)
                for reason in (self.HER_REASON, self.TEAM_REASON):
                    self.assertNotIn(reason, shown)

    def test_the_range_window_span_and_order(self):
        today = datetime.now(ZONE).date()

        def ranged(start, end):
            return self.call('client_staff', 'studio_calendar_range', None if start is None else (today + timedelta(days=start)).isoformat(),
                             None if end is None else (today + timedelta(days=end)).isoformat())
        for start, end in ((3, 2), (0, 31), (-32, -2), (340, 367), (None, 3), (3, None)):
            with self.subTest(start=start, end=end):
                self.assertEqual(ranged(start, end), {'code': 'invalid_calendar_date'})
        for start, end in ((3, 3), (0, 30), (-31, -1), (336, 366)):
            with self.subTest(start=start, end=end):
                self.assertEqual(ranged(start, end)['code'], 'ok')
        later, earlier, middle = (self.book('asha', local(3, clock)) for clock in ('13:00', '10:00', '11:00'))
        items = ranged(3, 4)['items']
        self.assertEqual([item['id'] for item in items], [earlier['claim'], middle['claim'], later['claim']])
        self.assertFalse(ranged(3, 4)['truncated'])

    def test_the_lookup_by_number_answers_a_malformed_an_unknown_and_another_s_number_as_missing(self):
        mine, hers = self.book('asha', local(3, '10:00')), self.book('meera', local(3, '10:00'))
        unknown = next(number for number in ('10000001', '10000002', '10000003')
                       if self.db.scalar('SELECT count(*) FROM appointment_system.bookings WHERE booking_number=' + literal(number) + ';') == '0')
        for number in ('1234567', '123456789', '1234567a', ' 12345678', '', None, unknown, hers['number']):
            with self.subTest(number=number):
                self.assertEqual(self.call('client_staff', 'studio_booking_by_number', number), {'code': 'appointment_unavailable'})
        answer = self.call('client_staff', 'studio_booking_by_number', mine['number'])
        self.assertEqual((answer['code'], answer['claim_id'], answer['resource_id']), ('ok', mine['claim'], 'asha'))


# ---------- §3.9 the access records ----------

class AccessSQL(OwedFixture):
    def records(self):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(what,actor,scope_kind,provider_id,booking_id,rows) "
                             "ORDER BY happened_at,id),'[]'::jsonb) FROM appointment_system.staff_access_events;")

    def test_one_record_per_answered_read_and_change_and_none_for_a_refusal_or_a_replay(self):
        mine, hers = self.book('asha', local(3, '10:00')), self.book('meera', local(3, '10:00'))
        day = local(3, '10:00')[:10]
        actor = ['provider:asha', 'provider', 'asha']
        self.detail('client_staff', mine)
        self.call('client_staff', 'studio_booking_by_number', mine['number'])
        self.call('client_staff', 'studio_calendar_list', day, None)
        self.call('client_staff', 'studio_calendar_range', day, day)
        self.call('client_staff', 'studio_calendar_month', day)
        before = self.records()
        self.assertEqual(before[:4], [['opened', *actor, mine['booking'], None], ['found_by_number', *actor, mine['booking'], None],
                                      ['listed', *actor, None, 1], ['ranged', *actor, None, 1]])
        self.assertEqual([row[:5] for row in before[4:]], [['month', *actor, None]])
        # Refusals: another's booking, a malformed number, a bad range or day, an unknown claim.
        self.assertEqual(self.detail('client_staff', hers)['code'], 'appointment_unavailable')
        self.assertEqual(self.call('client_staff', 'studio_booking_by_number', 'x')['code'], 'appointment_unavailable')
        self.assertEqual(self.call('client_staff', 'studio_booking_by_number', hers['number'])['code'], 'appointment_unavailable')
        self.assertEqual(self.call('client_staff', 'studio_calendar_range', day, '2000-01-01')['code'], 'invalid_calendar_date')
        self.assertEqual(self.call('client_staff', 'studio_appointment_detail', str(uuid4()))['code'], 'appointment_unavailable')
        self.assertEqual(self.move('client_staff', hers, local(4, '10:30'))['code'], 'appointment_unavailable')
        self.assertEqual(self.records(), before)
        # A change: one record; its replay: none.
        operation = str(uuid4())
        self.assertEqual(self.move('client_staff', mine, local(4, '10:30'), operation=operation)['code'], 'rescheduled')
        after = self.records()
        self.assertEqual(after[len(before):], [['moved', *actor, mine['booking'], None]])
        self.assertEqual(self.move('client_staff', mine, local(4, '10:30'), operation=operation)['code'], 'rescheduled')
        self.assertEqual(self.records(), after)

    def test_the_owner_s_records_name_no_provider(self):
        mine = self.book('asha', local(3, '10:00'))
        self.detail('master', mine)
        self.assertEqual([row[:5] for row in self.records()], [['opened', self.records()[0][1], 'owner', None, mine['booking']]])
        self.assertTrue(self.records()[0][1].startswith('company:'))


class OldDocumentSQL(OwedFixture):
    """§3.8 and §3.9's version 1 and 2 parts (ledger, second pass): the range and the lookup by number keep their gate
    (060:538, 063:720). With an unconverted website's saved document (the conversion fixtures' version 1 and version 2
    documents, as the move leaves them after its step 5: V's `test_sql_v12_retired`) both answer the owner
    `upgrade_required` (J11) before the number or the dates are judged. Her own scope exists only under format 3
    (060's `staff_scope`), so she meets `access_unavailable` first, exactly as a call with no access. Neither writes an
    access record."""

    def unconverted(self, name):
        saved = case(name)['saved']
        version = fingerprint(saved)
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' + literal(version) + ',' +
                    literal(saved) + '::jsonb) ON CONFLICT DO NOTHING;UPDATE appointment_system.intake_settings SET policy_version=' +
                    literal(version) + ' WHERE singleton;')
        self.assertEqual(self.db.value("SELECT appointment_system.current_business()->'version';"), SHAPES[name])

    def test_the_range_and_the_lookup_by_number_refuse_an_unconverted_document_and_record_nothing(self):
        mine = self.book('asha', local(3, '10:00'))
        day = local(3, '10:00')[:10]
        self.addCleanup(self.mode, 'staff_discretion')
        for role in ('client_staff', 'master'):
            # Answered under format 3 first, so each refusal below is the gate's.
            self.assertEqual(self.call(role, 'studio_calendar_range', day, day)['code'], 'ok')
            self.assertEqual(self.call(role, 'studio_booking_by_number', mine['number'])['code'], 'ok')
        self.clean()
        refused = {'client_staff': {'code': 'access_unavailable'}, 'master': {'code': 'upgrade_required'}}
        for name in SHAPES:
            self.unconverted(name)
            for role in ('client_staff', 'master'):
                with self.subTest(shape=name, role=role):
                    for start, end in ((day, day), (day, '2000-01-01'), (None, None)):
                        self.assertEqual(self.call(role, 'studio_calendar_range', start, end), refused[role])
                    for number in (mine['number'], 'x', None):
                        self.assertEqual(self.call(role, 'studio_booking_by_number', number), refused[role])
                    self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.staff_access_events;'), '0')


# ---------- §3.3 her login's catalogue ----------

class CatalogueSQL(OwedFixture):
    """§3.3 after 070 and 073 (P5 register: "table, sequence and schema privileges; one membership per login; pinned
    `search_path`; `PUBLIC` revoked; `pg_default_acl` closes every new function at birth", D-A3-1). Which functions she
    may run is `test_sql_plug_removals.RemovalsSQL.test_each_login_reaches_exactly_what_the_plug_the_approval_page_and_the_publisher_call`."""
    PINNED = ['search_path=pg_catalog, appointment_system, pg_temp']

    def rows(self, query):
        return self.db.value("SELECT coalesce(jsonb_agg(x ORDER BY x),'[]'::jsonb) FROM (" + query + ') found(x);')

    def test_she_holds_no_table_column_or_sequence_privilege_and_creates_nothing(self):
        login = literal(PROVIDER)
        self.assertEqual(self.rows(
            "SELECT n.nspname||'.'||c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND c.relkind IN ('r','p','v','m','f') AND ("
            'has_table_privilege(' + login + ",c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR "
            'has_any_column_privilege(' + login + ",c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))"), [])
        # The schema has tables to refuse (the check above is not empty by accident).
        self.assertGreater(int(self.db.scalar("SELECT count(*) FROM pg_tables WHERE schemaname='appointment_system';")), 100)
        self.assertEqual(self.rows(
            "SELECT n.nspname||'.'||c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='S' "
            'AND CASE WHEN c.relkind=' + "'S'" + ' THEN has_sequence_privilege(' + login + ",c.oid,'USAGE,SELECT,UPDATE') END"), [])
        self.assertEqual(self.rows('SELECT nspname FROM pg_namespace WHERE has_schema_privilege(' + login + ",oid,'CREATE')"), [])
        self.assertEqual(self.rows("SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' AND "
                                   'has_schema_privilege(' + login + ",oid,'USAGE')"),
                         ['appointment_system', 'information_schema', 'public'])
        self.assertEqual(self.db.scalar('SELECT has_database_privilege(' + login + ",current_database(),'CREATE');"), 'f')

    def test_one_membership_and_an_unprivileged_login_with_no_settings_of_its_own(self):
        self.assertEqual(self.rows("SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid "
                                   'JOIN pg_roles l ON l.oid=m.member WHERE l.rolname=' + literal(PROVIDER)),
                         ['appointment_system_provider_access'])
        self.assertEqual(self.rows("SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid "
                                   "JOIN pg_roles l ON l.oid=m.member WHERE l.rolname='appointment_system_provider_access'"), [])
        self.assertEqual(self.db.value('SELECT to_jsonb(r) FROM (SELECT rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,'
                                       'rolbypassrls,rolconfig FROM pg_roles WHERE rolname=' + literal(PROVIDER) + ') r;'),
                         {'rolcanlogin': True, 'rolsuper': False, 'rolcreatedb': False, 'rolcreaterole': False,
                          'rolreplication': False, 'rolbypassrls': False, 'rolconfig': None})

    def test_every_function_she_can_run_is_a_definer_with_its_search_path_pinned_and_none_is_public(self):
        reachable = self.db.value(
            "SELECT jsonb_agg(jsonb_build_array(p.oid::regprocedure::text,p.prosecdef,p.proconfig) ORDER BY p.oid::regprocedure::text) "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='appointment_system' AND "
            'has_function_privilege(' + literal(PROVIDER) + ",p.oid,'EXECUTE');")
        self.assertEqual(len(reachable), 19)  # 073's list for the provider login
        self.assertEqual([row for row in reachable if row[1:] != [True, self.PINNED]], [])
        self.assertEqual(self.rows("SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                                   "WHERE n.nspname='appointment_system' AND has_function_privilege('public',p.oid,'EXECUTE')"), [])

    def test_a_new_function_of_the_owner_is_born_closed(self):
        # D-A3-1 (060:40): made by the owner and rolled back, so nothing remains.
        answer = self.db.sql(
            "BEGIN;SET LOCAL ROLE appointment_system_owner;"
            "CREATE FUNCTION appointment_system.born_closed_probe() RETURNS integer LANGUAGE sql AS 'SELECT 1';RESET ROLE;"
            "SELECT jsonb_agg(jsonb_build_array(r,has_function_privilege(r,'appointment_system.born_closed_probe()','EXECUTE')) ORDER BY r) "
            "FROM unnest(ARRAY['public']||ARRAY(SELECT login_role FROM appointment_system.caller_logins)||"
            "ARRAY(SELECT rolname FROM pg_roles WHERE rolname LIKE 'appointment\\_system\\_%\\_access')) r;ROLLBACK;").stdout
        rows = json.loads(next(line for line in answer.splitlines() if line.startswith('[')))
        self.assertIn([PROVIDER, False], rows)
        self.assertIn(['public', False], rows)
        self.assertEqual([row for row in rows if row[1]], [])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE proname='born_closed_probe';"), '0')


# ---------- §3.10 the races ----------

class RacesSQL(OwedFixture):
    def save_statement(self, document_value, reason):
        session, csrf, _, _ = self.holders['master']
        revision = self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings WHERE singleton;')
        return ('SELECT appointment_system.company_save_settings(' + literal(session) + ',' + literal(csrf) + ',' +
                literal(str(uuid4())) + ',' + revision + ',' +
                literal(json.dumps(document_value)) + '::jsonb,' + literal(reason) + ');')

    def archived(self):
        value = document()
        for item in value['providers']:
            if item['id'] == 'asha':
                item.update(status='archived', shown=False)
        for item in value['services']:
            if item['provider_id'] == 'asha':
                item['enabled'] = False
        return value

    def session(self):
        return self.db.value('SELECT jsonb_build_array(revoked_at IS NOT NULL,revoked_reason) FROM appointment_system.provider_sessions '
                             'WHERE token_digest=' + literal(self.mine[0]) + ';')

    def test_her_move_in_flight_makes_the_archive_wait_and_both_commit(self):
        booking = self.book('asha', local(3, '10:00'))
        thread, outcome = self.held(self.statement('client_staff', 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 1,
                                                   'Moved from the room', local(4, '10:30')), role=PROVIDER)
        saved, waited = self.timed(self.save_statement(self.archived(), 'Synthetic archive'), role=COMPANY)
        self.assertTrue(saved['saved'], saved)
        self.assertGreater(waited, 1)
        self.assertEqual(self.committed(thread, outcome)[0]['code'], 'rescheduled')
        self.assertEqual((self.row(booking)['revision'], self.session()), (2, [True, 'archived']))
        self.assertEqual(self.detail('client_staff', booking), {'code': 'access_unavailable'})

    def test_an_archive_in_flight_is_waited_for_and_then_her_move_is_refused(self):
        booking = self.book('asha', local(3, '10:00'))
        thread, outcome = self.held(self.save_statement(self.archived(), 'Synthetic archive'), role=COMPANY)
        answer, waited = self.timed(self.statement('client_staff', 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 1,
                                                   'Moved from the room', local(4, '10:30')), role=PROVIDER)
        self.assertTrue(self.committed(thread, outcome)[0]['saved'])
        self.assertGreater(waited, 1)
        self.assertEqual(answer, {'code': 'access_unavailable'})
        self.assertEqual((self.row(booking)['revision'], self.session()), (1, [True, 'archived']))

    def two_moves(self, first, second, day):
        booking = self.book('asha', local(day, '10:00'))
        thread, outcome = self.held(self.statement(first, 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 1,
                                                   'Moved from the room', local(day + 1, '10:30')), role=self.login(first))
        answer, waited = self.timed(self.statement(second, 'studio_appointment_reschedule', str(uuid4()), booking['claim'], 1,
                                                   'Moved from the room', local(day + 2, '11:00')), role=self.login(second))
        self.assertEqual(self.committed(thread, outcome)[0]['code'], 'rescheduled')
        self.assertGreater(waited, 1)
        return booking, answer

    def test_two_moves_of_one_booking_the_second_waits_and_finds_the_revision_moved_on(self):
        for day, (first, second) in ((3, ('client_staff', 'master')), (7, ('master', 'client_staff'))):
            with self.subTest(first=first, second=second):
                booking, answer = self.two_moves(first, second, day)
                self.assertEqual(answer, {'code': 'revision_changed'})
                row = self.row(booking)
                self.assertEqual(row['revision'], 2)
                self.assertEqual(datetime.fromisoformat(row['starts_at']), datetime.fromisoformat(local(day + 1, '10:30')))

    def test_two_moves_to_one_time_the_second_waits_and_finds_it_taken(self):
        for day, (first, second) in ((3, ('client_staff', 'master')), (7, ('master', 'client_staff'))):
            with self.subTest(first=first, second=second):
                one, two = self.book('asha', local(day, '10:00')), self.book('asha', local(day, '11:00'))
                thread, outcome = self.held(self.statement(first, 'studio_appointment_reschedule', str(uuid4()), one['claim'], 1,
                                                           'Moved from the room', local(day + 2, '10:30')), role=self.login(first))
                answer, waited = self.timed(self.statement(second, 'studio_appointment_reschedule', str(uuid4()), two['claim'], 1,
                                                           'Moved from the room', local(day + 2, '10:30')), role=self.login(second))
                self.assertEqual(self.committed(thread, outcome)[0]['code'], 'rescheduled')
                self.assertGreater(waited, 1)
                self.assertIn(answer['code'], ('time_already_reserved', 'time_unavailable'))
                self.assertEqual((self.row(one)['revision'], self.row(two)['revision']), (2, 1))


# ---------- §5.5 (review RA-5) the restore's copy_as_of counts her security events ----------

class RestoreAsOfSQL(CompanyFixture, BookingFixture):
    @classmethod
    def setUpClass(cls):
        BookingFixture.setUpClass.__func__(cls)
        CompanyFixture.setUpClass.__func__(cls)

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.control_restore_operations CASCADE;'
                    "UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;")
        CompanyFixture.setUp(self)
        BookingFixture.setUp(self)
        self.db.scalar('SELECT appointment_system.provision_login(' + literal(MAINTENANCE) + ",'maintenance');")
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.control_restore_operations CASCADE;'
                        "UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;")

    def restore(self):
        external = self.db.value('SELECT appointment_system.control_snapshot();')
        return self.db.value('SELECT appointment_system.control_restore_barrier(' + literal(str(uuid4())) + ',' +
                             literal(json.dumps(external)) + '::jsonb);', role=MAINTENANCE)

    def copy_as_of(self, table):
        return self.db.scalar("SELECT detail->>'copy_as_of' FROM appointment_system." + table +
                              " WHERE kind='restore_confirm_again' ORDER BY happened_at DESC LIMIT 1;")

    def test_her_newest_security_event_dates_the_copy(self):
        # Later than every record of the four kinds, so it alone decides the copy's time.
        newest = self.db.scalar("SELECT greatest(clock_timestamp(),(SELECT max(happened_at) FROM appointment_system.company_account_events),"
                                "(SELECT max(happened_at) FROM appointment_system.company_security_events),"
                                "(SELECT max(happened_at) FROM appointment_system.provider_sign_in_events),"
                                "(SELECT max(happened_at) FROM appointment_system.provider_security_events))+interval '1 hour';")
        event = str(uuid4())
        self.db.sql("INSERT INTO appointment_system.provider_security_events(id,provider_id,kind,actor,happened_at) VALUES(" +
                    literal(event) + ",'asha','sign_in_disabled','owner'," + literal(newest) + ');')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.provider_security_events WHERE id=' + literal(event) + ';')
        self.assertFalse(self.restore()['replayed'])
        expected = self.db.scalar('SELECT ' + literal(newest) + '::timestamptz;')
        for table in ('provider_security_events', 'company_account_events'):
            with self.subTest(table=table):
                self.assertEqual(self.db.scalar('SELECT ' + literal(self.copy_as_of(table)) + '::timestamptz;'), expected)
