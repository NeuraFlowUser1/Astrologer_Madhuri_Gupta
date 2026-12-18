"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `payment_readiness.py` on its own.

Checkout tests patch `ready_accounts` out; here it runs on the payment lane's host values (Asha's active `a2` and
retired `a1`, Bina's `b1`): only active records whose notices can be authenticated and whose mode the rule allows
are ready; nothing is ready without accounts or a configured provider journal; an unreadable host record makes the
whole list empty rather than half-trusted; `usable_record` matches exactly one record by provider, merchant (either
spelling), mode and version.
"""
import unittest
from unittest import mock

from appointment_system import payment_readiness as readiness
from appointment_system.razorpay import RazorpayFailure
from appointment_system.storage import UnavailableStore
from .test_owed_p3_payment_lane import Pretend, host

ASHA = {'provider_id': 'asha', 'merchant_id': 'AshaMerchant2', 'mode': 'test', 'credential_version': 'a2'}
BINA = {'provider_id': 'bina', 'merchant_id': 'BinaMerchant1', 'mode': 'test', 'credential_version': 'b1'}


class Broken:
    """Host accounts whose records cannot be read."""

    def __init__(self, error):
        self.error = error

    def records(self):
        raise self.error


class ReadyAccounts(unittest.TestCase):
    def setUp(self):
        self.host = host(Pretend(), legacy=False)

    def ready(self, ingress=None, **changes):
        values = dict(accounts=self.host.accounts, webhook=self.host.webhook, ingress=object() if ingress is None else ingress,
                      mode_rule=self.host.mode_rule) | changes
        return readiness.ready_accounts(values['accounts'], values['webhook'], values['ingress'], mode_rule=values['mode_rule'])

    def test_every_active_authenticated_record_is_ready_and_a_retired_one_is_not(self):
        self.assertEqual(self.ready(), [ASHA, BINA])

    def test_nothing_is_ready_without_accounts_or_a_configured_journal(self):
        self.assertEqual(self.ready(accounts=None), [])
        self.assertEqual(self.ready(ingress=UnavailableStore()), [])
        self.assertEqual(readiness.ready_accounts(self.host.accounts, self.host.webhook, None, mode_rule=self.host.mode_rule), [])

    def test_no_mode_rule_or_no_webhook_registry_makes_nothing_ready(self):
        self.assertEqual(self.ready(mode_rule=None), [])
        self.assertEqual(self.ready(webhook=None), [])
        refusing = mock.Mock()
        refusing.allows.return_value = False
        self.assertEqual(self.ready(mode_rule=refusing), [])
        refusing.allows.assert_called_with('test')

    def test_an_unreadable_host_record_empties_the_whole_list(self):
        for error in (KeyError('merchant'), ValueError('record'), TypeError('record'), RazorpayFailure('credentials')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self.ready(accounts=Broken(error)), [])

    def test_an_unexpected_error_is_not_hidden(self):
        with self.assertRaises(RuntimeError):
            self.ready(accounts=Broken(RuntimeError('a bug')))


class UsableRecord(unittest.TestCase):
    def setUp(self):
        self.host = host(Pretend(), legacy=False)

    def usable(self, provider='asha', merchant='AshaMerchant2', mode='test', version='a2', **changes):
        values = dict(accounts=self.host.accounts, webhook=self.host.webhook, mode_rule=self.host.mode_rule) | changes
        return readiness.usable_record(values['accounts'], values['webhook'], provider, merchant, mode, version,
                                       mode_rule=values['mode_rule'])

    def test_her_active_record_is_usable_in_either_merchant_spelling(self):
        self.assertIs(self.usable(), True)
        self.assertIs(self.usable(merchant='acc_AshaMerchant2'), True)
        self.assertIs(self.usable('bina', 'BinaMerchant1', version='b1'), True)

    def test_anything_else_is_not(self):
        for name, keywords in {'her retired key': dict(merchant='AshaMerchant1', version='a1'),
                               'another version': dict(version='a1'),
                               "another provider's merchant": dict(merchant='BinaMerchant1'),
                               'another mode': dict(mode='live'),
                               'a provider that is not text': dict(provider=None),
                               'an unreadable merchant': dict(merchant='not a merchant!'),
                               'no accounts': dict(accounts=None)}.items():
            with self.subTest(name=name):
                self.assertIs(self.usable(**keywords), False)

    def test_an_unreadable_host_record_is_not_usable(self):
        for error in (KeyError('merchant'), ValueError('record'), TypeError('record'), RazorpayFailure('credentials')):
            with self.subTest(error=type(error).__name__):
                self.assertIs(self.usable(accounts=Broken(error)), False)


if __name__ == '__main__':
    unittest.main()
