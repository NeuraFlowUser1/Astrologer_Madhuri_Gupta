"""Owed by P4 K6's Python part, the privacy ledger's policy table (register `2026-11-24-v2-p4-end/tests-owed.md` §K6;
chunk 03, lane T2). No database.

`privacy/ledger.checked` signs and reads only entries whose policy is in its table at that policy's exact days: the four
format 3 policies at 366 days (twelve months), the removal on request at 0, the three older ones unchanged. The table
equals the policies the migrations insert (001 and 055 `control_privacy_policies`), and every policy `runner.run_once`
walks is in it; a real journal round (`Ledger.append`, with test_privacy_ledger's synthetic keys and memory store)
records and reads back an intent and its outcome for each format 3 policy. `run_once` (paging, deterministic operation
ids, the budget, malformed inspections, resuming) and `tools.privacy` (`approve`, `state`, refusals) are covered by
`test_owed_p4_privacy_tools` (runner 100%, tools/privacy.py 98%), so they are not repeated here.
"""
from pathlib import Path
import re
import unittest
from uuid import uuid4

from appointment_system.privacy import runner
from appointment_system.privacy.ledger import Ledger, PrivacyError, checked
from . import test_privacy_ledger as ledger_tests

RELEASE = Path(__file__).resolve().parents[1]
MIGRATIONS = RELEASE / 'engine/appointment_system/migrations'
FOUR = ('consultation-record-v1', 'course-interest-v1', 'change-record-v1', 'message-traces-v1')
OLDER = {'abandoned-enquiry-v1': 7, 'routine-incidents-v1': 30, 'resolved-transport-v1': 90}
KINDS = {'consultation-record-v1': 'consultation_record', 'course-interest-v1': 'course_interest',
         'change-record-v1': 'change_record', 'message-traces-v1': 'message_traces', 'erasure-request-v1': 'erasure_request',
         'abandoned-enquiry-v1': 'abandoned_enquiry', 'routine-incidents-v1': 'routine_incident',
         'resolved-transport-v1': 'resolved_transport'}


def entry(policy, days, **changes):
    value = {'kind': 'entry', 'sequence': 1, 'previous': None, 'operation_id': str(uuid4()), 'phase': 'intent',
             'policy_id': policy, 'target_id': str(uuid4()), 'target_hash': 'a' * 64, 'policy_version': 1,
             'minimum_days': days, 'approval_reference': 'b' * 64, 'intent_created_at': '2026-12-08T09:30:00.000000Z'}
    value.update(changes)
    return value


def inserted_policies():
    """Every (id, kind, version, minimum_days) the migrations insert into control_privacy_policies."""
    found = {}
    for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')):
        text = path.read_text()
        for statement in re.findall(r'INSERT INTO appointment_system\.control_privacy_policies\(id,kind,version,minimum_days\) '
                                    r'VALUES(.*?);', text, flags=re.DOTALL):
            for policy, kind, version, days in re.findall(r"\('([a-z0-9-]+)','([a-z_]+)',(\d+),(\d+)\)", statement):
                found[policy] = (kind, int(version), int(days))
    return found


class PolicyTable(unittest.TestCase):
    def test_the_four_format_3_policies_are_366_days(self):
        for policy in FOUR:
            with self.subTest(policy=policy):
                self.assertEqual(checked(entry(policy, 366))['minimum_days'], 366)
                for days in (365, 367, 0, 7, 30, 90, 3650, 12, True, 366.0, '366', None):
                    with self.assertRaisesRegex(PrivacyError, 'privacy_entry_invalid'):
                        checked(entry(policy, days))

    def test_removal_on_request_is_at_once(self):
        self.assertEqual(checked(entry('erasure-request-v1', 0))['minimum_days'], 0)
        for days in (1, 7, 366, False, -1):
            with self.subTest(days=days), self.assertRaisesRegex(PrivacyError, 'privacy_entry_invalid'):
                checked(entry('erasure-request-v1', days))

    def test_the_older_three_are_unchanged(self):
        for policy, days in OLDER.items():
            with self.subTest(policy=policy):
                self.assertEqual(checked(entry(policy, days))['policy_id'], policy)
                with self.assertRaisesRegex(PrivacyError, 'privacy_entry_invalid'):
                    checked(entry(policy, 366))

    def test_unknown_ids_versions_and_phases_are_refused(self):
        for change in ({'policy_id': 'consultation-record-v2'}, {'policy_id': 'message-traces'}, {'policy_id': 'Change-Record-v1'},
                       {'policy_id': None}, {'policy_version': 2}, {'policy_version': True}, {'phase': 'erased'}):
            with self.subTest(change=change), self.assertRaisesRegex(PrivacyError, 'privacy_entry_invalid'):
                checked(entry('consultation-record-v1', 366, **change))
        for phase in ('intent', 'applied', 'cancelled'):
            self.assertEqual(checked(entry('message-traces-v1', 366, phase=phase))['phase'], phase)

    def test_the_table_equals_what_the_migrations_insert(self):
        inserted = inserted_policies()
        self.assertEqual(set(inserted), set(FOUR) | set(OLDER) | {'erasure-request-v1'})
        for policy, (kind, version, days) in inserted.items():
            with self.subTest(policy=policy):
                self.assertEqual(version, 1)
                self.assertEqual(checked(entry(policy, days))['minimum_days'], days)
                self.assertEqual(kind, KINDS[policy])
        self.assertEqual({policy: inserted[policy][2] for policy in FOUR}, dict.fromkeys(FOUR, 366))
        self.assertEqual(inserted['erasure-request-v1'][2], 0)
        self.assertEqual({policy: inserted[policy][2] for policy in OLDER}, OLDER)

    def test_every_policy_a_pass_walks_is_in_the_table(self):
        inserted = inserted_policies()
        self.assertEqual(set(runner.POLICIES), set(FOUR) | {'erasure-request-v1'})
        for policy in runner.POLICIES:
            with self.subTest(policy=policy):
                self.assertIn(policy, inserted)
                self.assertEqual(checked(entry(policy, inserted[policy][2]))['policy_id'], policy)
                self.assertEqual(len(runner.operation_id(policy, str(uuid4()), 'c' * 64)), 36)
        for policy in OLDER:
            with self.assertRaisesRegex(PrivacyError, 'privacy_policy_unknown'):
                runner.operation_id(policy, str(uuid4()), 'c' * 64)


class JournalRound(unittest.TestCase):
    """Each format 3 policy through the real ledger: intent, then its outcome, read back from the chain."""

    def setUp(self):
        self.keys = ledger_tests.synthetic_keys()
        self.store = ledger_tests.MemoryStore(self.keys)
        self.ledger = Ledger(self.store, self.keys)

    def record(self, policy, days):
        target = str(uuid4())
        return {'operation_id': runner.operation_id(policy, target, 'a' * 64), 'policy_id': policy, 'target_id': target,
                'target_hash': 'a' * 64, 'policy_version': 1, 'minimum_days': days, 'approval_reference': 'b' * 64,
                'intent_created_at': '2026-12-08T09:30:00.000000Z'}

    def test_intent_and_outcome_for_each_policy(self):
        written = []
        for index, policy in enumerate(runner.POLICIES):
            days = 0 if policy == 'erasure-request-v1' else 366
            value = self.record(policy, days)
            intent = self.ledger.append(value, 'intent')
            outcome = self.ledger.append(value, 'applied' if index % 2 == 0 else 'cancelled')
            self.assertEqual((intent['sequence'], outcome['sequence']), (2 * index + 1, 2 * index + 2))
            self.assertTrue(self.ledger.verify_intent(value, intent))
            written.append(value)
        head, _ = self.ledger.head()
        read = [entry for entry, _ in self.ledger.walk(head)]
        self.assertEqual(len(read), 2 * len(runner.POLICIES))
        self.assertEqual([(e['policy_id'], e['minimum_days']) for e in reversed(read)][::2],
                         [(v['policy_id'], v['minimum_days']) for v in written])
        # A retried intent is the same entry, not a second one.
        self.assertEqual(self.ledger.append(written[0], 'intent')['sequence'], 1)

    def test_a_format_3_entry_at_the_wrong_days_is_never_written(self):
        value = self.record('consultation-record-v1', 365)
        with self.assertRaisesRegex(PrivacyError, 'privacy_entry_invalid'):
            self.ledger.append(value, 'intent')
        self.assertEqual(self.store.entries, {})
