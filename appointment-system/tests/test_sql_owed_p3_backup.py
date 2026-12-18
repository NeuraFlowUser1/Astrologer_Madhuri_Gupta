"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §G2): both money checks in a real backup, all invented.

Chunk 03's ledger row P3 G2. A format 3 practice with her own payment account, a booking paid online on it and one paid
to her at the consultation is captured (`backup/snapshot.capture` through `export_connection`, `database/relations.json`
with `provider_payment_accounts`), dumped, encrypted, restored into an independent database and checked
(`check_restored`): every invariant 0, the two money checks among them, the account row restored exactly, and the
invariant digest the one `protocol.invariant_digest` names. The money checks did not move the backup's contract:
`protocol.DATABASE_CONTRACT` and `release.json`'s `database_contract` both stay 2 (moved to 2 by 041); the money checks
change the invariant digest instead, which a restore proof states.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import psycopg

from appointment_system.backup.age_stream import hashed
from appointment_system.backup.database import INVARIANTS, IsolatedPostgres, export_connection, migration_hashes, validate_archive
from appointment_system.backup.protocol import DATABASE_CONTRACT, INVARIANT_NAMES, Identity, digest, invariant_digest
from . import test_backup_protocol as backup_tests
from .test_sql_owed_p3_direct_checkout import DirectFixture

RELEASE = Path(__file__).resolve().parents[1]
MONEY = ('payment_order_not_hers', 'direct_payment_conflict')
ACCOUNTS = ('SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY provider_id,state,merchant_id),\'[]\') '
            'FROM appointment_system.provider_payment_accounts a;')
METHODS = ("SELECT coalesce(jsonb_agg(jsonb_build_array(resource_id,payment_method,state,(SELECT count(*) FROM "
           "appointment_system.payment_orders o WHERE o.booking_id=b.id)) ORDER BY resource_id),'[]') FROM appointment_system.bookings b;")


class MoneyInvariants(unittest.TestCase):
    """The names, the digest and the contract, from the release's own files."""

    def test_both_money_checks_are_named_once_and_digested(self):
        self.assertEqual(len(INVARIANT_NAMES), len(set(INVARIANT_NAMES)))
        for name in MONEY:
            self.assertEqual(INVARIANT_NAMES.count(name), 1)
            self.assertEqual(INVARIANTS.count("'" + name + "'"), 1)
        self.assertEqual(invariant_digest(), digest(dict.fromkeys(INVARIANT_NAMES, 0)))
        without = digest(dict.fromkeys([name for name in INVARIANT_NAMES if name not in MONEY], 0))
        self.assertNotEqual(invariant_digest(), without)

    def test_the_contract_numbers_did_not_move(self):
        release = json.loads((RELEASE / 'release.json').read_text())
        self.assertEqual((DATABASE_CONTRACT, release['database_contract']), (2, 2))

    def test_the_relations_list_carries_her_account_table(self):
        tables = json.loads((RELEASE / 'database/relations.json').read_text())
        for table in ('appointment_system.provider_payment_accounts', 'appointment_system.payment_orders',
                      'appointment_system.accepted_payments', 'appointment_system.bookings'):
            self.assertIn(table, tables)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET') and os.environ.get('BOOKING_AGE_BINARY'),
                     'Owned native PostgreSQL socket and pinned native age tool are both required.')
class MoneyBackupSQL(DirectFixture):
    """G2: capture, dump, restore and check a practice holding both kinds of money."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        backup_tests.NativeAge.setUpClass.__func__(cls)

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.provision_login('abs_backup','backup');")
        self.db.scalar("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "');")
        self.ledger = migration_hashes(RELEASE / 'engine/appointment_system/migrations')
        self.tables = json.loads((RELEASE / 'database/relations.json').read_text())
        actual = self.db.value("SELECT jsonb_agg(n.nspname||'.'||c.relname ORDER BY c.relname) FROM pg_class c JOIN pg_namespace n "
                               "ON n.oid=c.relnamespace WHERE n.nspname='appointment_system' AND c.relkind IN ('r','p') AND NOT c.relispartition;")
        self.assertEqual(sorted(self.tables), actual, 'The shipped backup allowlist must include every installed relation.')
        row = self.db.value("SELECT jsonb_build_object('installation',installation_id,'project',project_id,'environment',environment) "
                            'FROM appointment_system.installation WHERE singleton;')
        self.scope = Identity(row['installation'], row['project'], row['environment'], 'practice@example.test', 'a' * 64)
        self.socket = self.db.native_socket()
        # Asha paid online on her own account; Bina paid at the consultation.
        self.add_provider('bina')
        self.paid(email='visitor@example.test')
        self.go_direct('bina')
        self.booked(3, who='bina')

    def dump(self, snapshot):
        self.assertIn(snapshot['postgres_major'], (16, 18))
        return subprocess.Popen(['docker', 'exec', '--user', 'postgres', self.db.name, 'pg_dump', '-U', 'abs_backup', '-d', 'postgres',
                                 '--format=custom', '--schema=appointment_system', '--no-owner', '--no-privileges',
                                 '--snapshot=' + snapshot['snapshot']], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def test_the_source_holds_both_kinds_of_money_with_every_check_at_zero(self):
        self.assertEqual(self.db.value(METHODS), [['asha', 'online', 'confirmed', 1], ['bina', 'direct', 'confirmed', 0]])
        self.assertEqual(self.db.value(INVARIANTS), dict.fromkeys(INVARIANT_NAMES, 0))

    def test_a_real_snapshot_restores_her_account_and_passes_every_check(self):
        accounts = self.db.value(ACCOUNTS)
        self.assertEqual([(row['provider_id'], row['state']) for row in accounts], [('asha', 'active'), ('bina', 'active')])
        methods = self.db.value(METHODS)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive.age'
            with psycopg.connect(host=self.socket, dbname='postgres', user='abs_backup') as connection:
                with connection.transaction():
                    facts = export_connection(connection, self.scope, self.ledger, self.tables, path, self.recipient, self.binary,
                                              dump_factory=self.dump)
            self.assertEqual(facts['table_counts']['appointment_system.provider_payment_accounts'], 2)
            self.assertEqual(facts['table_counts']['appointment_system.payment_orders'], 1)
            sha, size = hashed(path)
            manifest = dict(version=1, purpose='database-export', **self.scope.fields(), source_commit='b' * 40, source_run='12345',
                            source_attempt='1', archive_name='appointment-' + self.scope.installation_id + '-12345-1.dump.age',
                            archive_sha256=sha, archive_bytes=size, created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                            schemas=['appointment_system'], database_contract=DATABASE_CONTRACT,
                            **{key: value for key, value in facts.items() if key != 'snapshot'})
            restored = []
            original = IsolatedPostgres.query

            def proving(target, query):
                result = original(target, query)
                if query == INVARIANTS:
                    # The restored copy, read before the barrier: her account and the two bookings exactly.
                    restored.append((json.loads(original(target, ACCOUNTS)), json.loads(original(target, METHODS)), json.loads(result)))
                return result
            with patch.object(IsolatedPostgres, 'query', proving):
                proof = validate_archive(path, self.scope, manifest, self.identity, self.binary, self.ledger)
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0], (accounts, methods, dict.fromkeys(INVARIANT_NAMES, 0)))
        self.assertEqual(proof, {'migration_count': len(self.ledger), 'invariants_digest': invariant_digest(),
                                 'restored_authority': 'off_new_generation'})


if __name__ == '__main__':
    unittest.main()
