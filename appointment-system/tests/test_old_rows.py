"""The shared old-row fixture's own rules (chunk 03, MR-13; `tests/old_rows.py`): first those that need no database, then
the guarantees of the design in `E/notes-vr.md` section 2.1: (1) golden reads, (2) the fence, (3) `INVARIANTS` zero,
(4) two writes never collide (5, no real names, is the names search's)."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4
import psycopg
from appointment_system import booking_format
from appointment_system.backup.database import INVARIANTS
from appointment_system.google_records import sheet_values
from tools.checks.sql_target import SQLTarget, literal
from . import old_rows
from .sql_store import IsolatedStore
from .test_sql_booking import BookingFixture

SHAPES = sorted(path.stem for path in old_rows.SHAPES.glob('*.json'))
WEEKDAY_SHAPES = [name for name in SHAPES if name.startswith('conversion-')]


def times(value):
    """A compact free-starts value that lists start times (not a refusal's code)."""
    return isinstance(value, str) and (not value or value[0].isdigit())


class Target:
    def __init__(self):
        self.checked = False

    def check_owned(self):
        self.checked = True

    def native_socket(self):
        return '/synthetic/socket'


def failing_connection(statement):
    connection = MagicMock()

    def execute(query, *args, **kwargs):
        if statement in str(query):
            raise RuntimeError('synthetic failure')
        return MagicMock()
    connection.execute.side_effect = execute
    return connection


class OldRowsFixture(unittest.TestCase):
    def test_a_half_made_template_or_copy_is_dropped_and_the_failure_kept(self):
        for maker, failing in ((lambda target: old_rows.template(target, 'abs_case'), 'configure_installation'),
                               (lambda target: old_rows.database(target, 'abs_case_template', 'abs_case'), 'UPDATE')):
            dropped = []
            connection = failing_connection(failing)
            with self.subTest(failing=failing), patch.object(old_rows, '_admin', return_value=connection), \
                    patch.object(old_rows, 'drop', side_effect=lambda target, name: dropped.append(name)):
                with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                    maker(Target())
                self.assertEqual(len(dropped), 1)
                self.assertTrue(dropped[0].startswith('abs_case_'))

    def test_the_manifest_is_the_retired_tools_digest_of_each_table(self):
        row = {'request_id': 'synthetic', 'payload': {'b': 1, 'a': 2}}
        value, digest = old_rows.manifest({'enquiries': (['request_id'], [row])})

        def canonical(item):
            return json.dumps(item, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
        self.assertEqual(value, {'enquiries': {'fields': ['request_id'], 'keys': [{'request_id': 'synthetic'}], 'count': 1,
                                               'sha256': hashlib.sha256(canonical([canonical(row).decode()])).hexdigest()}})
        self.assertEqual(digest, hashlib.sha256(canonical(value)).hexdigest())

    def test_the_canonical_copies_keep_the_facts_and_no_usable_code_or_message(self):
        source = {'request_id': 'r', 'payload': {'name': 'Synthetic'}, 'code_digest': 'd' * 64, 'code_ciphertext': 'e' * 120}
        self.assertEqual(old_rows.retained_enquiry(source), {
            'request_id': 'r', 'payload': {'name': 'Synthetic'}, 'code_digest': None, 'code_ciphertext': None,
            'code_format': 'v1', 'code_digest_format': 'v1', 'code_digest_key_id': None,
            'receipt_format': 'historical-enquiry-v1', 'receipt_key_id': None})
        for old, new in (('done', 'completed'), ('expired', 'suppressed'), ('attention', 'needs_review'), ('pending', 'pending')):
            job = old_rows.retained_job({'id': 'j', 'state': old, 'lease_token': 'l', 'message_ciphertext': 'f' * 120})
            self.assertEqual((job['state'], job['lease_token'], job['message_ciphertext'], job['mail_format']),
                             (new, None, None, 'resend-v1'))


class CapturedShapes(unittest.TestCase):
    """The captured shapes and `OldRows`' choices, with no database."""

    def test_every_shape_names_its_source_and_each_scenario_its_rows_policies_and_capture(self):
        self.assertEqual(SHAPES, ['conversion-clinic', 'conversion-one-provider-meet-five', 'conversion-one-provider-meet-six',
                                  'v1-meet-booking', 'v2-clinic-booking'])
        for name in SHAPES:
            captured = old_rows.shape(name)
            self.assertEqual(captured['name'], name)
            self.assertIn('071', captured['source'])
            for state, scenario in captured['states'].items():
                with self.subTest(shape=name, state=state):
                    tables = [table for table, rows in scenario['rows']]
                    self.assertIn('bookings', tables)
                    named = {row['policy_version'] for table, rows in scenario['rows'] if table == 'bookings' for row in rows}
                    self.assertEqual({policy['version'] for policy in scenario['policies']}, named)
                    for policy in scenario['policies']:
                        self.assertIn(policy['specification']['version'], (1, 2))
                    bookings = [row for table, rows in scenario['rows'] if table == 'bookings' for row in rows]
                    self.assertTrue(all(not booking_format.format_3(row) for row in bookings))

    def test_each_weekday_turn_is_the_first_capture_moved_by_its_turn_away_from_the_claims(self):
        # The direction `write_aligned` relies on: under turn t a local day offers what turn 0 offered t days earlier.
        for name in WEEKDAY_SHAPES:
            states = old_rows.shape(name)['states']
            today = date.fromisoformat(states['0']['today'])
            zone = old_rows.ZoneInfo('Asia/Kolkata')

            def claimed(scenario, shift=0):
                return {(datetime.fromisoformat(row[edge]).astimezone(zone).date() - timedelta(days=shift))
                        for table, rows in scenario['rows'] if table == 'slot_claims' for row in rows
                        for edge in ('starts_at', 'ends_at')}
            first = states['0']['reads']['free_starts_local']
            compared = 0
            for turn in range(1, 7):
                scenario = states[str(turn)]
                busy = claimed(scenario) | {day + timedelta(days=turn) for day in claimed(states['0'])}
                for key, value in scenario['reads']['free_starts_local'].items():
                    service, day = key.split(' ')
                    day = date.fromisoformat(day)
                    earlier = service + ' ' + (day - timedelta(days=turn)).isoformat()
                    # Days near the horizon's edge (it moves with each turn's own clock) and days with a claim are not compared.
                    if (day - today).days > 12 or day in busy or earlier not in first or not (times(value) and times(first[earlier])):
                        continue
                    with self.subTest(shape=name, turn=turn, key=key):
                        self.assertEqual(value, first[earlier])
                    compared += 1
            self.assertGreater(compared, 100, name)
            self.assertEqual({scenario['today'] for scenario in states.values()}, {states['0']['today']})
            self.assertEqual(today.isoformat(), states['0']['today'])

    def test_write_aligned_turns_the_document_back_by_the_days_since_the_capture(self):
        name = 'conversion-one-provider-meet-five'
        states = old_rows.shape(name)['states']
        captured = date.fromisoformat(states['0']['today'])
        for days in (0, 1, 6, 7, 8, 30, 365):
            writer = old_rows.OldRows(Target())
            connection = MagicMock()
            connection.execute.return_value.fetchone.return_value = (captured + timedelta(days=days),)
            with self.subTest(days=days), patch.object(writer, 'connect', return_value=connection), \
                    patch.object(writer, 'write', return_value={'bookings': []}) as written:
                answer = writer.write_aligned(name)
                turn = (-days) % 7
                written.assert_called_once_with(name, state=str(turn), days=days)
                self.assertEqual((answer['turn'], answer['saved']), (turn, states[str(turn)]['saved']))
                for window in old_rows.turned(answer['saved'], -turn)['weekly_windows']:
                    self.assertIn(window, states['0']['saved']['weekly_windows'])

    def test_a_weekday_shape_captured_on_two_days_is_refused(self):
        captured = old_rows.shape('conversion-clinic')
        captured['states']['1']['today'] = '2000-01-01'
        with patch.object(old_rows, 'shape', return_value=captured), \
                self.assertRaisesRegex(AssertionError, 'captured on one local day'):
            old_rows.OldRows(Target()).write_aligned('conversion-clinic')

    def test_the_turned_document_moves_every_window_of_either_version(self):
        one = old_rows.shape('conversion-one-provider-meet-six')['states']['0']['saved']
        two = old_rows.shape('conversion-clinic')['states']['0']['saved']
        self.assertEqual([w['weekday'] for w in old_rows.turned(one, 3)['weekly_windows']],
                         [(w['weekday'] + 3) % 7 for w in one['weekly_windows']])
        for before, after in zip(two['resources'], old_rows.turned(two, 6)['resources']):
            self.assertEqual([w['weekday'] for w in after['weekly_windows']], [(w['weekday'] + 6) % 7 for w in before['weekly_windows']])
        self.assertNotEqual(old_rows.turned(one, 3), one)

    def test_compact_free_starts_read_as_instants_and_codes_stay_codes(self):
        self.assertEqual(old_rows.free_starts({'free_starts_local': {
            'a 2026-12-10': '10:00 17:30', 'b 2026-12-10': '', 'c 2026-12-10': 'service_unavailable'}}), {
            'a 2026-12-10': ['2026-12-10T04:30:00+00:00', '2026-12-10T12:00:00+00:00'], 'b 2026-12-10': [],
            'c 2026-12-10': 'service_unavailable'})

    def test_rekeying_moves_ids_instants_and_with_days_the_local_days(self):
        old, new = str(uuid4()), str(uuid4())
        value = {'id': old, 'key': 'receipt:' + old, 'at': '2026-12-10T04:30:00.12345+00:00', 'day': 'x 2026-12-10',
                 'order': 'order_synthetic', 'birth_date': '1990-01-01'}
        mapping = {old: new, 'order_synthetic': 'order_synthetic_1'}
        moved = old_rows.rekeyed(value, mapping, timedelta(days=2))
        self.assertEqual(moved, {'id': new, 'key': 'receipt:' + new, 'at': '2026-12-12T04:30:00.123450+00:00',
                                 'day': 'x 2026-12-10', 'order': 'order_synthetic_1', 'birth_date': '1990-01-01'})
        self.assertEqual(old_rows.rekeyed(value, mapping, timedelta(days=2), days=True)['day'], 'x 2026-12-12')

    def test_comparable_reads_instants_as_instants_and_leaves_the_clock_out(self):
        self.assertEqual(old_rows.comparable({'a': ['2026-12-10T04:30:00.5+00:00'], 'as_of': 'x', 'server_now': 'y', 'b': 1, 'c': 2},
                                             without=('c',)),
                         {'a': [datetime(2026, 12, 10, 4, 30, 0, 500000, tzinfo=timezone.utc)], 'b': 1})

    def test_reads_are_the_captured_ones(self):
        self.assertEqual(old_rows.reads('v1-meet-booking', 'confirmed-meet'),
                         old_rows.shape('v1-meet-booking')['states']['confirmed-meet']['reads'])
        self.assertEqual(old_rows.reads('v2-clinic-booking')['correction_method'], 'staff_confirmed_clinic_booking')


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class WrittenShapes(unittest.TestCase):
    """Each captured scenario written beside a format 3 saved document with booking off (the move's state)."""

    @classmethod
    def setUpClass(cls):
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.template = old_rows.template(cls.target, 'abs_written')
        cls.addClassCleanup(old_rows.drop, cls.target, cls.template)

    def copy(self):
        name = old_rows.database(self.target, self.template, 'abs_written')
        self.addCleanup(old_rows.drop, self.target, name)
        return name, old_rows.OldRows(self.target, name)

    def test_every_scenario_keeps_every_invariant_and_reference_and_stays_old_by_its_own_row(self):
        for name in SHAPES:
            for state in old_rows.shape(name)['states']:
                with self.subTest(shape=name, state=state):
                    database, writer = self.copy()
                    written = writer.write(name, state=state)
                    with writer.connect() as connection:
                        self.assertEqual(set(connection.execute(INVARIANTS).fetchone()[0].values()), {0})
                        rows = connection.execute(
                            "SELECT b.id::text, b.service_snapshot, b.service_snapshot->'settings_version'='3'::jsonb, "
                            "p.specification->'version' FROM appointment_system.bookings b JOIN appointment_system.booking_policies p "
                            'ON p.version=b.policy_version ORDER BY b.created_at,b.id').fetchall()
                        self.assertEqual(sorted(row[0] for row in rows), sorted(written['bookings']))
                        for identifier, snapshot, by_sql, version in rows:
                            self.assertFalse(booking_format.format_3({'service_snapshot': snapshot}))
                            self.assertIsNot(by_sql, True)
                            self.assertIn(version, (1, 2))
                        saved = connection.execute('SELECT p.specification->\'version\' FROM appointment_system.intake_settings s '
                                                   'JOIN appointment_system.booking_policies p ON p.version=s.policy_version').fetchone()[0]
                        self.assertEqual(saved, 3)

    def test_two_writes_of_one_scenario_never_collide(self):
        database, writer = self.copy()
        first = writer.write('v1-meet-booking', state='confirmed-meet')
        booking = old_rows.shape('v1-meet-booking')['states']['confirmed-meet']['rows']
        starts = next(row for table, rows in booking if table == 'bookings' for row in rows)['starts_at']
        later = (datetime.fromisoformat(starts) + first['delta'] + timedelta(days=1)).isoformat()
        second = writer.write('v1-meet-booking', state='confirmed-meet', starts=later)
        self.assertEqual(second['delta'] - first['delta'], timedelta(days=1))
        self.assertTrue(set(first['ids'].values()).isdisjoint(set(second['ids'].values()) - {first['ids'][old_rows.shape('v1-meet-booking')['states']['confirmed-meet']['epoch']]}))
        with writer.connect() as connection:
            counted = connection.execute("SELECT count(*), count(DISTINCT payment_id) FROM appointment_system.accepted_payments").fetchone()
            self.assertEqual(counted, (2, 2))
            self.assertEqual(connection.execute('SELECT count(*) FROM appointment_system.bookings').fetchone()[0], 2)
            self.assertEqual(set(connection.execute(INVARIANTS).fetchone()[0].values()), {0})

    def test_chosen_ids_are_kept_and_the_policy_alone_can_be_saved(self):
        database, writer = self.copy()
        scenario = writer.scenario('v2-clinic-booking')
        chosen = str(uuid4())
        written = writer.write('v2-clinic-booking', ids={scenario['booking']: chosen}, days=3)
        self.assertEqual((written['booking'], written['delta']), (chosen, timedelta(days=3)))
        document = scenario['policies'][0]['specification']
        self.assertEqual(writer.policy(document), scenario['policies'][0]['version'])
        with writer.connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM appointment_system.booking_policies WHERE version=%s',
                                                (scenario['policies'][0]['version'],)).fetchone()[0], 1)
            self.assertNotEqual(connection.execute("SELECT p.specification->'version' FROM appointment_system.intake_settings s "
                                                   'JOIN appointment_system.booking_policies p ON p.version=s.policy_version').fetchone()[0], 2)

    def test_the_site_account_is_the_one_the_1x_engine_left(self):
        database, writer = self.copy()
        self.assertEqual(writer.site_account('conversion-clinic', '2'),
                         {'merchant_id': 'SyntheticMerchant', 'payment_mode': 'test', 'credential_version': 'fixture'})
        with writer.connect() as connection:
            self.assertEqual(connection.execute('SELECT merchant_id,payment_mode,credential_version FROM appointment_system.intake_settings').fetchone(),
                             ('SyntheticMerchant', 'test', 'fixture'))

    def test_a_broken_reference_is_refused(self):
        database, writer = self.copy()
        with writer.connect() as connection, self.assertRaisesRegex(AssertionError, 'old rows break the reference'):
            with connection.transaction():
                connection.execute("SET LOCAL session_replication_role='replica'")
                connection.execute('INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) '
                                   "VALUES(gen_random_uuid(),gen_random_uuid(),'2031-01-01T10:00Z','2031-01-01T10:30Z','default')")
                old_rows.references(connection, ['slot_claims'])
        with writer.connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM appointment_system.slot_claims').fetchone()[0], 0)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class ReadAsCaptured(BookingFixture):
    """Guarantee (1): an old Meet booking written on a moved website is read by today's readers exactly as the version 1
    engine read it when the capture made it: its receipt snapshot, the worker's claims of its calendar and Sheet jobs, its
    Sheet row (layout 4) and its Sheet projection (apart from fresh ids, moved instants and each claim's own lease)."""
    VOLATILE = ('lease_token', 'lease_expires_at', 'first_attempt_at', 'next_attempt_at', 'attempts', 'claim_generation',
                'claim_installation', 'claim_release', 'claim_contract', 'lease', 'lease_until', 'due_at', 'created_at',
                'generation', 'intent', 'lease_sequence', 'client_id')

    def test_the_receipt_snapshot_claims_sheet_row_and_projection(self):
        self.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")
        written = old_rows.OldRows(self.db).write('v1-meet-booking', state='confirmed-meet')
        captured = written['reads']
        snapshot = self.db.value('SELECT appointment_system.booking_snapshot(' + literal(written['booking']) + ');')
        self.assertEqual(old_rows.comparable(snapshot), old_rows.comparable(captured['booking_snapshot']))
        worker = IsolatedStore(self.db, 'abs_worker')
        job = worker.claim_google_delivery('calendar')
        self.assertEqual(job['booking_id'], written['booking'])
        self.assertEqual(old_rows.comparable(json.loads(json.dumps(job, default=str)), without=self.VOLATILE),
                         old_rows.comparable(captured['calendar_job'], without=self.VOLATILE))
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                    "UPDATE appointment_system.sheet_projection_turns SET last_was_current=false;"
                    "INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,layout_version) "
                    "VALUES('client','synthetic-subject','synthetic-client','synthetic_sheet','ready',1,4);")
        job = worker.claim_google_delivery('client_sheet')
        self.assertEqual(old_rows.comparable(json.loads(json.dumps(job, default=str)), without=self.VOLATILE),
                         old_rows.comparable(captured['client_sheet_job'], without=self.VOLATILE))
        values = sheet_values(job, 4)
        # Every cell as the version 1 engine's row had it, except the row's own digest (its last cell), which covers the
        # fresh ids and moved instants.
        self.assertEqual(values[:-1], captured['client_sheet_values_4'][:-1])
        self.assertRegex(values[-1], '^[0-9a-f]{64}$')
        self.assertIsNotNone(worker.assign_sheet_row('client', job, values))
        projection = worker.claim_sheet_projection('booking', 'client')
        self.assertEqual(old_rows.comparable(json.loads(json.dumps(projection, default=str)), without=self.VOLATILE),
                         old_rows.comparable(captured['projection'], without=self.VOLATILE))


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class HandedOverShape(unittest.TestCase):
    """What `hand_over()` writes beside a format 3 saved document keeps every invariant at zero, and its imported booking
    stays old by its own row (MR-12's per-row rule, in Python and in SQL) while the website's document is format 3."""

    def test_the_written_rows_keep_every_invariant_and_stay_old_by_their_own_row(self):
        target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        name = old_rows.template(target, 'abs_shape')
        self.addCleanup(old_rows.drop, target, name)
        with psycopg.connect(host=target.native_socket(), dbname=name, user='postgres', autocommit=True) as connection:
            old_rows.retained_source(connection)
            booking, imported = old_rows.historical_booking()
            old_rows.hand_over(connection, imported, {})
            self.assertEqual(set(connection.execute(INVARIANTS).fetchone()[0].values()), {0})
            saved, snapshot, by_sql = connection.execute(
                """SELECT p.specification->'version', b.service_snapshot, b.service_snapshot->'settings_version'='3'::jsonb
                   FROM appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON p.version=s.policy_version
                   CROSS JOIN appointment_system.bookings b WHERE b.id=%s""", (booking,)).fetchone()
            self.assertEqual(saved, 3)
            self.assertFalse(booking_format.format_3({'service_snapshot': snapshot}))
            self.assertIsNot(by_sql, True)
