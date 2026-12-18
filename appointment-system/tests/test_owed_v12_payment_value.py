"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §B4, §B5; chunk 03's pass 2, after 073): the version 1
payment value, all invented.

"Version 1" here is the payment value `BOOKING_RAZORPAY_ACCOUNTS` (the installation's 1.x merchant), not a settings
version: it stays in `host_payments` so the old orders of a moved website can still be read (`recovery.py`'s readers).
Golden, as the ledger's pass 2 asks for a reader that stays: with only that value nothing is ready to take a new
booking (B4), and a version 1 record reads through its own pinned key, both for its listed version and for a verified
notice (version None), and for nothing else (B5). The settings version 1/2 parsing half of B4 is VP's
`test_v12_retired_python`.
"""
import unittest
from unittest.mock import Mock

from appointment_system.payment_readiness import ready_accounts
from appointment_system.razorpay import RazorpayFailure
from .test_owed_p3_host_values import TEST, document, facts, pc, text, version_1

LEGACY = (None, 'LegacyMerchant1', 'test', 'legacy-v1', 'active')


def host(environment):
    with facts():
        return pc.host_payments(environment, development=True)


class OnlyTheVersion1Value(unittest.TestCase):
    """B4: the old value alone is read, but nothing is ready."""

    def test_nothing_is_ready_with_only_the_version_1_value(self):
        old = host(version_1())
        self.assertEqual(old.accounts.records(), (LEGACY,))
        self.assertEqual(ready_accounts(old.accounts, old.webhook, Mock(), mode_rule=TEST), [])
        self.assertEqual(old.evidence['provider_accounts'], [])
        self.assertIsNone(old.accounts.provider_of('LegacyMerchant1'))

    def test_beside_her_value_only_her_record_is_ready(self):
        both = host(version_1() | {pc.provider_value_name('asha'): text(document())})
        self.assertIn(LEGACY, both.accounts.records())
        self.assertEqual(ready_accounts(both.accounts, both.webhook, Mock(), mode_rule=TEST),
                         [{'provider_id': 'asha', 'merchant_id': 'AshaMerchant1', 'mode': 'test', 'credential_version': 'a1'}])


class Version1Reading(unittest.TestCase):
    """B5: an old order's reads go through the version 1 record's own pinned key, unchanged."""

    def test_its_listed_version_and_a_verified_notice_read_its_pinned_key(self):
        for accounts in (host(version_1()).accounts,
                         host(version_1() | {pc.provider_value_name('asha'): text(document())}).accounts):
            for version in ('legacy-v1', None):
                with self.subTest(version=version, beside_her=len(accounts.records()) > 1):
                    adapter = accounts.reading('LegacyMerchant1', 'test', version)
                    credentials = adapter.credentials
                    self.assertEqual((credentials.merchant_id, credentials.mode, credentials.version, credentials.key_id),
                                     ('LegacyMerchant1', 'test', 'legacy-v1', 'rzp_test_Old1'))
                    self.assertIsNone(adapter.read_adapter)

    def test_any_other_version_or_mode_is_missing(self):
        accounts = host(version_1()).accounts
        for merchant, mode, version in (('LegacyMerchant1', 'test', 'legacy-v2'), ('LegacyMerchant1', 'live', 'legacy-v1'),
                                        ('LegacyMerchant1', 'live', None), ('StrangerMerchant', 'test', 'legacy-v1')):
            with self.subTest(merchant=merchant, mode=mode, version=version), self.assertRaises(RazorpayFailure) as failure:
                accounts.reading(merchant, mode, version)
            self.assertEqual(failure.exception.code, 'payment_configuration_missing')


if __name__ == '__main__':
    unittest.main()
