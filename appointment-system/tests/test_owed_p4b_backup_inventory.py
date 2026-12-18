"""Owed by P4 A8's Python and static parts (register `2026-11-24-v2-p4-end/tests-owed.md` §A8; chunk 03, lane T2).
No database.

`backup/protocol.INVARIANT_NAMES` and `invariant_digest()` with their readers: the restore check
(`database.check_restored` through `validate_archive`, a scripted restored database), the stored proof
(`protocol.checked`/`verify`, which refuses a proof digested over any other name list) and the SQL that counts them
(`database.INVARIANTS`, whose keys are exactly the names). `database/relations.json`: the tables 052-055 made (the eight
the P4 session added, plus the two 055 review fixes added) are listed, and the list is exactly every table the
migrations leave; read the way the backup tool reads it (`unique_json(bounded_file(...))`) and checked by
`snapshot.capture` against a scripted source database. The SQL side (the backup login's grants, the dump's counts, the
invariants on a real copy) is `test_sql_backup`'s and `test_sql_owed_p3_backup`'s.
"""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from psycopg import sql

from appointment_system.backup import snapshot
from appointment_system.backup.database import INVARIANTS, migration_hashes
from appointment_system.backup.protocol import (INVARIANT_NAMES, BackupError, canonical, digest, invariant_digest, sign,
                                                unique_json, verify)
from tools.automation.backup import bounded_file
from . import test_backup_database_boundaries as boundaries
from . import test_backup_protocol as crypto_tests
from .backup_fixtures import SCOPE, attestation, manifest, record

RELEASE = Path(__file__).resolve().parents[1]
MIGRATIONS = RELEASE / 'engine/appointment_system/migrations'
NEW = ('booking_number_missing', 'receipt_number_out_of_sequence', 'phone_grant_unbound')
# The P4 session's eight tables (052 numbers, 053 messages, 054 phone code) and the two its review fixes added to 055.
P4_TABLES = {'052': ('receipt_counters',),
             '053': ('message_packs', 'message_connections', 'message_jobs', 'message_delivery_events'),
             '054': ('phone_code_challenges', 'phone_code_grants', 'phone_code_actions'),
             '055': ('privacy_erasure_requests', 'receipt_number_gaps')}


def relations():
    return unique_json(bounded_file(RELEASE / 'database/relations.json', 65536))


def tables_left_by_migrations():
    made = set()
    for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')):
        for line in path.read_text().splitlines():
            created = re.match(r'\s*CREATE TABLE (?:IF NOT EXISTS )?appointment_system\.([a-z0-9_]+)', line)
            if created:
                made.add('appointment_system.' + created.group(1))
            dropped = re.match(r'\s*DROP TABLE (?:IF EXISTS )?(.*?);', line)
            if dropped:
                for name in dropped.group(1).replace(' CASCADE', '').split(','):
                    name = name.strip()
                    made.discard(name if '.' in name else 'appointment_system.' + name)
    return made


def invariant_keys():
    """The keys `database.INVARIANTS` builds: each `'name',(SELECT` at the object's top level."""
    return re.findall(r"^ '([a-z_]+)',\(", INVARIANTS, flags=re.MULTILINE)


class InvariantNames(unittest.TestCase):
    def test_the_three_new_names_are_listed_once_after_the_older_fourteen(self):
        self.assertEqual(len(INVARIANT_NAMES), 17)
        self.assertEqual(len(set(INVARIANT_NAMES)), 17)
        self.assertEqual(INVARIANT_NAMES[-3:], NEW)
        for name in INVARIANT_NAMES:
            self.assertRegex(name, r'^[a-z][a-z_]+[a-z]$')

    def test_the_sql_counts_exactly_these_names(self):
        keys = invariant_keys()
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(INVARIANT_NAMES))
        for name in NEW:
            self.assertEqual(INVARIANTS.count("'" + name + "'"), 1)

    def test_the_new_counts_read_what_the_plan_says(self):
        def part(name):
            start = INVARIANTS.index(" '" + name + "',(")
            following = [INVARIANTS.index(" '" + other + "',(") for other in INVARIANT_NAMES if
                         INVARIANTS.index(" '" + other + "',(") > start]
            return INVARIANTS[start:min(following) if following else len(INVARIANTS)]
        self.assertIn("settings_version'='3'::jsonb AND b.booking_number IS NULL", part('booking_number_missing'))
        receipts = part('receipt_number_out_of_sequence')
        self.assertIn('receipt_counters', receipts)
        # Chunk 04 (076, RD-90): the series is the receipt prefix's, so the counter is joined on the prefix.
        self.assertIn('c.receipt_prefix IS NULL OR', receipts)
        self.assertIn(">c.last_number", receipts)
        grants = part('phone_grant_unbound')
        # The phone at checkout: the earliest correction's previous phone, else the booking's own; erased bookings not counted.
        self.assertIn('ORDER BY r.created_at,r.operation_id LIMIT 1),b.phone', grants)
        self.assertIn('b.personal_erased_at IS NULL', grants)
        self.assertIn('b.id IS NULL OR', grants)

    def test_the_digest_covers_every_name_at_zero(self):
        self.assertEqual(invariant_digest(), digest(dict.fromkeys(INVARIANT_NAMES, 0)))
        self.assertEqual(invariant_digest(), digest({name: 0 for name in sorted(INVARIANT_NAMES)}))
        older = [name for name in INVARIANT_NAMES if name not in NEW]
        self.assertNotEqual(invariant_digest(), digest(dict.fromkeys(older, 0)))
        for name in NEW:
            with self.subTest(name=name):
                self.assertNotEqual(invariant_digest(), digest(dict.fromkeys([n for n in INVARIANT_NAMES if n != name], 0)))
                self.assertNotEqual(invariant_digest(), digest(dict.fromkeys(INVARIANT_NAMES, 0) | {name: 1}))


class RestoreCheckReadsEveryName(unittest.TestCase):
    """`check_restored` through `validate_archive`, with test_backup_database_boundaries' scripted restored database."""

    def setUp(self):
        self.base = boundaries.RestoreProofBoundaries('test_a_restored_database_that_answers_as_expected_gives_the_proof')
        self.base.setUp()

    def test_every_name_at_zero_gives_the_digest(self):
        self.assertEqual(self.base.prove()['invariants_digest'], invariant_digest())

    def test_each_name_counting_a_fault_ends_the_proof(self):
        for name in INVARIANT_NAMES:
            for count in (1, 7):
                with self.subTest(name=name, count=count):
                    self.base.answers['invariants'] = dict.fromkeys(INVARIANT_NAMES, 0) | {name: count}
                    with self.assertRaisesRegex(BackupError, 'backup_restored_invariants_failed'):
                        self.base.prove()

    def test_a_missing_extra_or_odd_answer_ends_the_proof(self):
        zero = dict.fromkeys(INVARIANT_NAMES, 0)
        answers = [{k: v for k, v in zero.items() if k != name} for name in NEW]
        answers += [zero | {'unknown_check': 0}, zero | {NEW[0]: '0'}, zero | {NEW[1]: None}, zero | {NEW[2]: 0.0},
                    zero | {NEW[2]: False}, zero | {NEW[0]: -1}, list(zero), None]
        for answer in answers:
            with self.subTest(answer=answer if not isinstance(answer, dict) else sorted(set(answer) ^ set(zero))):
                self.base.answers['invariants'] = answer
                with self.assertRaisesRegex(BackupError, 'backup_restored_invariants_failed'):
                    self.base.prove()


class StoredProofReadsTheDigest(unittest.TestCase):
    """A signed restore proof is accepted only with this release's digest of every name."""

    def setUp(self):
        self.export_private, self.export_public = crypto_tests.signing()
        self.private, self.public = crypto_tests.signing()
        value = manifest()
        archive = record(value['archive_name'], 'encrypted-backup')
        self.envelope = sign(value, 'export', self.export_private, SCOPE)
        description = record(value['archive_name'] + '.manifest.json', 'backup-manifest', body=canonical(self.envelope))
        self.proof = attestation(self.envelope, archive, description)

    def test_this_release_s_digest_is_accepted(self):
        signed = sign(self.proof, 'validator', self.private, SCOPE)
        self.assertEqual(verify(signed, {'validator': self.public}, 'restore-proof', SCOPE)['invariants_digest'],
                         invariant_digest())

    def test_a_proof_digested_over_another_name_list_is_refused(self):
        older = [name for name in INVARIANT_NAMES if name not in NEW]
        for names in (older, list(INVARIANT_NAMES) + ['later_check'], INVARIANT_NAMES[:-1]):
            with self.subTest(count=len(names)):
                with self.assertRaisesRegex(BackupError, 'backup_attestation_invalid'):
                    sign(dict(self.proof, invariants_digest=digest(dict.fromkeys(names, 0))), 'validator', self.private, SCOPE)
                # A proof someone else signed with the older digest is refused when read, too.
                forged = {'version': 1, 'key_id': 'validator', 'signature': 'A' * 86 + '==',
                          'payload': dict(self.proof, invariants_digest=digest(dict.fromkeys(names, 0)))}
                with self.assertRaisesRegex(BackupError, 'backup_attestation_invalid'):
                    verify(forged, {'validator': self.public}, 'restore-proof', SCOPE)


class Relations(unittest.TestCase):
    def test_read_as_the_backup_tool_reads_it(self):
        tables = relations()
        self.assertIsInstance(tables, list)
        self.assertEqual(len(tables), len(set(tables)))
        self.assertEqual(tables, sorted(tables))
        self.assertTrue(1 <= len(tables) <= 250)
        for name in tables:
            self.assertRegex(name, r'^appointment_system\.[a-z][a-z0-9_]{0,62}$')

    def test_every_table_the_p4_migrations_made_is_listed(self):
        tables = set(relations())
        for prefix, names in P4_TABLES.items():
            text = next(MIGRATIONS.glob(prefix + '_*.sql')).read_text()
            made = set(re.findall(r'CREATE TABLE appointment_system\.([a-z0-9_]+)\(', text))
            with self.subTest(migration=prefix):
                self.assertEqual(made, set(names))
                for name in names:
                    self.assertIn('appointment_system.' + name, tables)
        self.assertEqual(sum(len(names) for prefix, names in P4_TABLES.items() if prefix != '055'), 8)

    def test_the_list_is_exactly_what_the_migrations_leave(self):
        self.assertEqual(set(relations()), tables_left_by_migrations())


class Connection:
    """A scripted read-only source database for `snapshot.capture`: answers by statement, records each one."""

    def __init__(self, tables, ledger):
        self.tables, self.ledger, self.statements, self.piped, self.pipelines = tables, ledger, [], None, 0

    @contextmanager
    def pipeline(self):
        """2.0.0-rc.2 (fix B): capture sends its counts in one pipeline; the double records what went in it."""
        self.piped, self.pipelines = [], self.pipelines + 1
        try:
            yield
        finally:
            self.sent, self.piped = self.piped, None

    def execute(self, statement, parameters=None):
        text = statement.as_string(None) if isinstance(statement, sql.Composable) else statement
        self.statements.append(text)
        if self.piped is not None:
            self.piped.append(text)
        answer = Answer()
        if text.startswith('SELECT count(*) FROM'):  # first: a table's own name may match the checks below
            answer.rows = [(len(text),)]
        elif 'validate_caller' in text:
            answer.rows = [(True,)]
        elif 'server_version_num' in text:
            answer.rows = [('180001',)]
        elif 'FROM appointment_system.installation' in text:
            answer.rows = [(SCOPE.installation_id, SCOPE.project, SCOPE.environment)]
        elif 'worker_release' in text:
            answer.rows = [(SCOPE.release_digest,)]
        elif 'schema_migrations' in text:
            answer.rows = sorted(self.ledger.items())
        elif 'pg_class' in text:
            self.assertEqual(parameters, (['appointment_system'],))
            answer.rows = sorted(tuple(name.split('.')) for name in self.tables)
        elif 'control_product_state' in text:
            answer.rows = [('f9f99e48-9c93-4c5e-8786-ab58aa81637d', 4)]
        elif 'pg_export_snapshot' in text:
            answer.rows = [('00000003-0000001B-1',)]
        return answer

    @staticmethod
    def assertEqual(first, second):
        if first != second:
            raise AssertionError((first, second))


class Answer:
    rows = ()

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return list(self.rows)


class CaptureChecksTheList(unittest.TestCase):
    def setUp(self):
        self.ledger = migration_hashes(MIGRATIONS)

    def test_a_source_holding_exactly_the_listed_tables_is_counted_table_by_table(self):
        tables = relations()
        connection = Connection(tables, self.ledger)
        taken = snapshot.capture(connection, SCOPE, self.ledger, tables)
        self.assertEqual(set(taken['table_counts']), set(tables))
        for prefix, names in P4_TABLES.items():
            for name in names:
                self.assertIn('SELECT count(*) FROM "appointment_system"."' + name + '"', connection.statements)
        # 2.0.0-rc.2 (fix B): every table counted by its own statement, all of them and nothing else in one pipeline.
        self.assertEqual(connection.pipelines, 1)
        self.assertEqual(connection.sent, ['SELECT count(*) FROM "appointment_system"."' + table.split('.')[1] + '"'
                                           for table in sorted(tables)])
        self.assertEqual((taken['postgres_major'], taken['generation_sequence']), (18, '4'))
        self.assertEqual(taken['migrations'], self.ledger)

    def test_a_source_without_or_with_an_extra_p4_table_is_refused_before_counting(self):
        tables = relations()
        for change in [[t for t in tables if t != 'appointment_system.' + name]
                       for names in P4_TABLES.values() for name in names] + [tables + ['appointment_system.unlisted']]:
            with self.subTest(missing=sorted(set(tables) - set(change)), extra=sorted(set(change) - set(tables))):
                connection = Connection(change, self.ledger)
                with self.assertRaisesRegex(BackupError, 'backup_relation_allowlist_mismatch'):
                    snapshot.capture(connection, SCOPE, self.ledger, tables)
                self.assertFalse(any(s.startswith('SELECT count(*)') for s in connection.statements))

    def test_an_older_list_without_the_p4_tables_refuses_a_current_database(self):
        tables = relations()
        older = [t for t in tables if t.split('.')[1] not in {n for names in P4_TABLES.values() for n in names}]
        self.assertEqual(len(tables) - len(older), 10)
        with self.assertRaisesRegex(BackupError, 'backup_relation_allowlist_mismatch'):
            snapshot.capture(Connection(tables, self.ledger), SCOPE, self.ledger, older)

    def test_the_tool_reads_the_list_within_its_bound(self):
        # The tool reads at most 64 KiB (bounded_file's own refusals are test_backup_automation_commands'); the list
        # with the P4 tables still fits, with room for later ones.
        size = (RELEASE / 'database/relations.json').stat().st_size
        self.assertLess(size, 65536 // 2)
        self.assertEqual(json.loads((RELEASE / 'database/relations.json').read_text()), relations())

    def test_each_other_wrong_answer_stops_the_capture_with_its_own_code(self):
        tables = relations()
        cases = (('validate_caller', [(False,)], 'backup_database_identity_invalid'),
                 ('server_version_num', [('170002',)], 'backup_database_version_invalid'),
                 ('FROM appointment_system.installation', [(SCOPE.installation_id, 'other-practice', SCOPE.environment)],
                  'backup_database_identity_invalid'),
                 ('worker_release', [('b' * 64,)], 'backup_release_mismatch'),
                 ('schema_migrations', [('001_initial_schema.sql', 'c' * 64)], 'backup_source_migrations_mismatch'),
                 ('pg_export_snapshot', [('not-a-snapshot',)], 'backup_snapshot_invalid'))
        for marker, rows, code in cases:
            with self.subTest(code=code, marker=marker):
                connection = Connection(tables, self.ledger)
                answer = connection.execute

                def execute(statement, parameters=None, marker=marker, rows=rows, answer=answer):
                    result = answer(statement, parameters)
                    text = statement.as_string(None) if isinstance(statement, sql.Composable) else statement
                    if marker in text and not text.startswith('SELECT count(*)'):
                        result.rows = rows
                    return result
                connection.execute = execute
                with self.assertRaisesRegex(BackupError, code):
                    snapshot.capture(connection, SCOPE, self.ledger, tables)

    def test_a_table_name_outside_the_safe_form_or_a_slow_count_stops_the_capture(self):
        tables = relations()
        with patch.object(snapshot, 'time') as clock:
            clock.monotonic.side_effect = [0] + [31] * 300
            with self.assertRaisesRegex(BackupError, 'backup_snapshot_limit'):
                snapshot.capture(Connection(tables, self.ledger), SCOPE, self.ledger, tables)
        odd = tables[:-1] + ['appointment_system.Bad_Name']
        with self.assertRaisesRegex(BackupError, 'backup_snapshot_limit'):
            snapshot.capture(Connection(odd, self.ledger), SCOPE, self.ledger, odd)
