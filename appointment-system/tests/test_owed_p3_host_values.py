"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §B1-B3, B5 (format 3), B7, B8, D5): each astrologer's own
payment value on the host, the values together, the mode rule, the accounts reader, the evidence, no secret in any
`repr`, and `Razorpay.check()`. Every merchant, key and secret is invented; no request leaves the process.

Chunk 03's ledger rows P3 B1, B2, B3, B5 (its version 1 clause is the second pass's), B7, B8 and D5 (`E/ledger.md`),
against `payment_configuration`, `payment_accounts`, `configuration_evidence._payments`, `webhook` and `razorpay`.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from appointment_system import payment_configuration as pc
from appointment_system.configuration_evidence import _payments
from appointment_system.payment_accounts import Accounts, note_refused, requesting_credentials
from appointment_system.razorpay import Credentials, Razorpay, RazorpayFailure
from appointment_system.webhook import MAX_WEBHOOK_ACCOUNTS, WebhookAccount, WebhookRegistry
from appointment_system.connection import StorageUnavailable

INSTALLATION = '891d05ec-8ab2-4a87-b537-1c30f2b694b6'
TEST = pc.ModeRule('test', False, None)


def facts(environment='test'):
    return patch.object(pc, 'installation', return_value={'installation_id': INSTALLATION, 'environment': environment})


def record(version='a1', merchant='AshaMerchant1', mode='test', key='rzp_test_Asha1', secret='asha-key.secret-0001', state='active'):
    return {'account_version': version, 'merchant_id': merchant, 'mode': mode, 'key_id': key, 'key_secret': secret, 'state': state}


def hook(merchant='AshaMerchant1', mode='test', secrets=('asha-webhook.secret-01',)):
    return {'merchant_id': merchant, 'mode': mode, 'secrets': list(secrets)}


def document(provider_id='asha', accounts=None, webhooks=None, environment='test', **top):
    accounts = [record()] if accounts is None else accounts
    if webhooks is None:
        webhooks = [hook(m, mode, ('%s-%s-webhook-secret' % (m.lower(), mode),)) for m, mode in
                    dict.fromkeys((a['merchant_id'], a['mode']) for a in accounts)]
    return {'version': 2, 'installation_id': INSTALLATION, 'environment': environment, 'provider': 'razorpay',
            'provider_id': provider_id, 'accounts': accounts, 'webhooks': webhooks} | top


def text(value):
    return json.dumps(value)


def person(provider_id, number):
    """A provider value whose merchant, key and secret are her own."""
    tag = provider_id.replace('-', '').capitalize()
    return document(provider_id, [record('v1', tag + 'Merchant%d' % number, key='rzp_test_%s%d' % (tag, number),
                                         secret='%s-key.secret-%04d' % (tag.lower(), number))],
                    [hook(tag + 'Merchant%d' % number, secrets=('%s-webhook.secret-%04d' % (tag.lower(), number),))])


def version_1(merchant='LegacyMerchant1', key='rzp_test_Old1', secret='legacy-webhook.secret-01'):
    accounts = {'version': 1, 'installation_id': INSTALLATION, 'environment': 'test', 'provider': 'razorpay',
                'active_account_version': 'legacy-v1', 'accounts': [
                    {'account_version': 'legacy-v1', 'merchant_id': merchant, 'mode': 'test', 'key_id': key,
                     'key_secret': 'legacy-key.secret-0001', 'state': 'active'}]}
    keys = {'version': 1, 'installation_id': INSTALLATION, 'environment': 'test', 'provider': 'razorpay',
            'purpose': 'razorpay-webhook', 'key_map': {'legacy-v1': {'merchant_id': merchant, 'keys': [
                {'key_id': 'legacy-hook-1', 'secret': secret}]}}}
    return {'BOOKING_RAZORPAY_ACCOUNTS': text(accounts), 'BOOKING_RAZORPAY_WEBHOOK_KEYS': text(keys)}


class ProviderValueName(unittest.TestCase):
    """B1: the name rule."""

    def test_her_value_s_name(self):
        self.assertEqual(pc.provider_value_name('asha'), 'BOOKING_RAZORPAY_PROVIDER_ASHA')
        self.assertEqual(pc.provider_value_name('asha-ji-2'), 'BOOKING_RAZORPAY_PROVIDER_ASHA_JI_2')
        for wrong in ('Asha', '', '-asha', 'asha_ji', 'a' * 81, None, 7, 'asha\n'):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                pc.provider_value_name(wrong)
        self.assertEqual(pc.provider_value_name('a' * 80), 'BOOKING_RAZORPAY_PROVIDER_' + 'A' * 80)

    def test_the_name_read_back(self):
        self.assertEqual(pc._named_provider('BOOKING_RAZORPAY_PROVIDER_ASHA_JI'), 'asha-ji')
        for name in ('BOOKING_RAZORPAY_PROVIDER_', 'BOOKING_RAZORPAY_PROVIDER_asha', 'BOOKING_RAZORPAY_PROVIDER__ASHA',
                     'BOOKING_RAZORPAY_PROVIDER_ASHA-JI'):
            with self.subTest(name=name):
                self.assertIsNone(pc._named_provider(name))


class ProviderValueParse(unittest.TestCase):
    """B1: one provider's value."""

    def setUp(self):
        bound = facts()
        bound.start()
        self.addCleanup(bound.stop)

    def parse(self, value, name='BOOKING_RAZORPAY_PROVIDER_ASHA', rule=TEST):
        return pc.provider_value(name, value if type(value) is str else text(value), rule)

    def refused(self, value, **changes):
        # Any fault refuses the value; `host_payments` catches exactly these (`PARSE_FAILURES`).
        with self.assertRaises(pc.PARSE_FAILURES):
            self.parse(value, **changes)

    def test_a_good_value(self):
        parsed = self.parse(document())
        self.assertEqual(parsed.provider_id, 'asha')
        self.assertEqual([a.credentials.merchant_id for a in parsed.adapters], ['AshaMerchant1'])
        self.assertEqual(parsed.states, {'a1': 'active'})
        self.assertEqual(parsed.merchants, {'AshaMerchant1'})
        self.assertEqual(parsed.key_ids, {'rzp_test_Asha1'})
        self.assertEqual(parsed.secrets, {'ashamerchant1-test-webhook-secret'})
        self.assertIs(parsed.adapters[0].creation_allowed, True)

    def test_a_value_under_another_name_or_installation_is_refused(self):
        self.refused(document(), name='BOOKING_RAZORPAY_PROVIDER_BINA')
        for top in ({'version': 1}, {'version': '2'}, {'version': 2.0}, {'installation_id': 'other'}, {'environment': 'production'},
                    {'provider': 'stripe'}, {'provider_id': 'Asha'}):
            with self.subTest(top=top):
                self.refused(document() | top)

    def test_exact_key_sets(self):
        for change in ('extra', 'missing'):
            with self.subTest(top=change):
                value = document()
                if change == 'extra':value['note'] = 'x'
                else:del value['webhooks']
                self.refused(value)
        for key in pc.RECORD_FIELDS:
            with self.subTest(record=key):
                value = document()
                del value['accounts'][0][key]
                self.refused(value)
        extra = document()
        extra['accounts'][0]['label'] = 'x'
        self.refused(extra)
        for key in pc.HOOK_FIELDS:
            with self.subTest(hook=key):
                value = document()
                del value['webhooks'][0][key]
                self.refused(value)
        value = document()
        value['webhooks'][0]['note'] = 'x'
        self.refused(value)
        for wrong in ([], '{}', 'null', '[1]', '{"version":2', '﻿' + text(document())):
            with self.subTest(text=wrong[:12]):
                self.refused(wrong)

    def test_the_size_bound(self):
        body = text(document())
        self.assertIsNotNone(self.parse(body + ' ' * (65536 - len(body))))
        self.refused(body + ' ' * (65537 - len(body)))
        self.refused('')
        with self.assertRaises(ValueError):
            pc.provider_value('BOOKING_RAZORPAY_PROVIDER_ASHA', None, TEST)

    def four(self):
        return [record('a1', 'AshaMerchant1', key='rzp_test_A1', secret='asha-key.secret-0001'),
                record('a2', 'AshaMerchant2', key='rzp_test_A2', secret='asha-key.secret-0002', state='retired'),
                record('a3', 'AshaMerchant3', key='rzp_test_A3', secret='asha-key.secret-0003', state='retired'),
                record('a4', 'AshaMerchant4', mode='live', key='rzp_live_A4', secret='asha-key.secret-0004', state='retired')]

    def test_one_to_four_records(self):
        self.assertEqual(len(self.parse(document(accounts=self.four())).adapters), 4)
        five = self.four() + [record('a5', 'AshaMerchant5', key='rzp_test_A5', secret='asha-key.secret-0005', state='retired')]
        self.refused(document(accounts=five))
        self.refused(document(accounts=[], webhooks=[]))
        self.refused(document(accounts={'a1': record()}, webhooks=[hook()]))

    def test_at_most_one_active_and_a_retired_record_only_for_another_merchant(self):
        none = [dict(item, state='retired') for item in self.four()]
        self.assertEqual(self.parse(document(accounts=none)).states, {'a1': 'retired', 'a2': 'retired', 'a3': 'retired', 'a4': 'retired'})
        two = self.four()
        two[1]['state'] = 'active'
        self.refused(document(accounts=two))
        # Her active merchant also kept as retired in the other mode.
        same = [record('a1', 'AshaMerchant1'), record('a2', 'AshaMerchant1', mode='live', key='rzp_live_A2', secret='asha-key.secret-0002', state='retired')]
        self.refused(document(accounts=same))
        # Two retired records of one merchant, one per mode, are allowed while none is active.
        both = [dict(item, state='retired') for item in same]
        self.assertEqual(len(self.parse(document(accounts=both)).adapters), 2)
        for state in ('Active', 'waiting', None):
            with self.subTest(state=state):
                self.refused(document(accounts=[record(state=state)]))

    def test_each_merchant_and_mode_once_and_identities_unique(self):
        twice = [record('a1'), record('a2', key='rzp_test_A2', secret='asha-key.secret-0002', state='retired')]
        self.refused(document(accounts=twice, webhooks=[hook()]))
        self.refused(document(accounts=[record('a1'), record('a1', 'AshaMerchant2', key='rzp_test_A2', state='retired')]))
        self.refused(document(accounts=[record('a1'), record('a2', 'AshaMerchant2', state='retired')]))
        for change in ({'merchant_id': 'acc_AshaMerchant1'}, {'merchant_id': 'Asha Merchant'}, {'mode': 'TEST'},
                       {'key_id': 'rzp_live_Asha1'}, {'key_id': 'bad key'}, {'account_version': 'a b'},
                       {'key_secret': 'short-secret'}, {'key_secret': 'asha key secret 0001'}, {'key_secret': 'asha-key.secret-0001\t'},
                       {'key_secret': 'ключ-секрет-0001-xx'}):
            with self.subTest(change=change):
                self.refused(document(accounts=[record() | change], webhooks=[hook()]))

    def test_webhook_entries(self):
        self.assertEqual(self.parse(document(webhooks=[hook(secrets=('asha-webhook.secret-01', 'asha-webhook.secret-02'))])).secrets,
                         {'asha-webhook.secret-01', 'asha-webhook.secret-02'})
        cases = {'none': [], 'two for one': [hook(), hook(secrets=('asha-webhook.secret-02',))],
                 'a stranger': [hook('OtherMerchant')], 'the other mode': [hook(mode='live')],
                 'no secret': [hook(secrets=())], 'three secrets': [hook(secrets=('s' * 16, 't' * 16, 'u' * 16))],
                 'a repeated secret': [hook(secrets=('asha-webhook.secret-01',) * 2)],
                 'a short secret': [hook(secrets=('s' * 15,))], 'a space': [hook(secrets=('asha webhook secret',))],
                 'a long secret': [hook(secrets=('s' * 8193,))], 'not a list': [hook() | {'secrets': 'asha-webhook.secret-01'}],
                 'not a text': [hook() | {'secrets': [12345678901234567]}]}
        for label, hooks in cases.items():
            with self.subTest(case=label):
                self.refused(document(webhooks=hooks))
        retired = [record('a1'), record('a2', 'AshaMerchant2', key='rzp_test_A2', secret='asha-key.secret-0002', state='retired')]
        self.refused(document(accounts=retired, webhooks=[hook(secrets=('shared-webhook-secret',)), hook('AshaMerchant2', secrets=('shared-webhook-secret',))]))
        self.refused(document(accounts=retired, webhooks=[hook()]))

    def test_creation_needs_her_active_record_and_an_accepted_mode(self):
        live = pc.ModeRule('production', False, 'live')
        rows = [record('a1'), record('a2', 'AshaMerchant2', mode='live', key='rzp_live_A2', secret='asha-key.secret-0002', state='retired')]
        allowed = {a.credentials.version: a.creation_allowed for a in self.parse(document(accounts=rows)).adapters}
        self.assertEqual(allowed, {'a1': True, 'a2': False})
        # A test record on a live-declared sealed install has no create authority (B3); reads are unaffected.
        with facts('production'):
            parsed = self.parse(document(accounts=rows, environment='production'), rule=live)
        self.assertEqual({a.credentials.version: a.creation_allowed for a in parsed.adapters}, {'a1': False, 'a2': False})
        flipped = [dict(rows[0], state='retired'), dict(rows[1], state='active')]
        with facts('production'):
            parsed = self.parse(document(accounts=flipped, environment='production'), rule=live)
        self.assertEqual({a.credentials.version: a.creation_allowed for a in parsed.adapters}, {'a1': False, 'a2': True})


class HostValues(unittest.TestCase):
    """B2: the values together, and B7's evidence from them."""

    def setUp(self):
        bound = facts()
        bound.start()
        self.addCleanup(bound.stop)

    def host(self, values, legacy=None):
        environment = dict(legacy or {})
        for item in values:
            environment[pc.provider_value_name(item['provider_id'])] = item if type(item) is str else text(item)
        return pc.host_payments(environment, development=True)

    def refused(self, host):
        return {item['provider_id']: item['reason'] for item in host.evidence['provider_accounts_refused']}

    def test_three_good_values(self):
        host = self.host([person('asha', 1), person('bina', 2), person('cara', 3)])
        self.assertEqual(host.evidence['provider_accounts'], ['asha', 'bina', 'cara'])
        self.assertEqual(self.refused(host), {})
        self.assertEqual({r[0] for r in host.accounts.records()}, {'asha', 'bina', 'cara'})
        self.assertTrue(host.webhook.holds('BinaMerchant2', 'test'))
        self.assertEqual(_payments(host.evidence), host.evidence)

    def test_a_shared_merchant_key_or_secret_refuses_both_and_a_third_is_unaffected(self):
        for shared in ('merchant', 'key', 'secret'):
            with self.subTest(shared=shared):
                asha, bina = person('asha', 1), person('bina', 2)
                if shared == 'merchant':
                    bina['accounts'][0]['merchant_id'] = bina['webhooks'][0]['merchant_id'] = 'AshaMerchant1'
                elif shared == 'key':
                    bina['accounts'][0]['key_id'] = 'rzp_test_Asha1'
                else:
                    bina['webhooks'][0]['secrets'] = ['asha-webhook.secret-0001']
                host = self.host([asha, bina, person('cara', 3)])
                self.assertEqual(self.refused(host), {'asha': 'shared_with_another_provider', 'bina': 'shared_with_another_provider'})
                self.assertEqual(host.evidence['provider_accounts'], ['cara'])
                self.assertEqual({r[0] for r in host.accounts.records()}, {'cara'})
                self.assertFalse(host.webhook.holds('AshaMerchant1', 'test'))

    def test_an_overlap_with_version_1_refuses_the_provider_value_only(self):
        for overlap in ('merchant', 'key', 'secret'):
            with self.subTest(overlap=overlap):
                legacy = version_1(merchant='AshaMerchant1' if overlap == 'merchant' else 'LegacyMerchant1',
                                   key='rzp_test_Asha1' if overlap == 'key' else 'rzp_test_Old1',
                                   secret='asha-webhook.secret-0001' if overlap == 'secret' else 'legacy-webhook.secret-01')
                host = self.host([person('asha', 1), person('bina', 2)], legacy)
                self.assertEqual(self.refused(host), {'asha': 'shared_with_version_1'})
                self.assertEqual(host.evidence['provider_accounts'], ['bina'])
                records = host.accounts.records()
                self.assertIn(None, {r[0] for r in records})
                self.assertNotIn('asha', {r[0] for r in records})

    def test_more_than_fifty_values_refuse_all(self):
        people = ['p%02d' % number for number in range(51)]
        host = self.host([person(identifier, number) for number, identifier in enumerate(people)])
        self.assertEqual(self.refused(host), {identifier: 'too_many_provider_values' for identifier in people})
        self.assertIsNone(host.accounts)
        fifty = self.host([person(identifier, number) for number, identifier in enumerate(people[:50])])
        self.assertEqual(len(fifty.evidence['provider_accounts']), 50)
        self.assertEqual(len(fifty.webhook.accounts), 50)
        self.assertLessEqual(len(fifty.webhook.accounts), MAX_WEBHOOK_ACCOUNTS)

    def test_a_bad_value_refuses_only_itself(self):
        environment = {pc.provider_value_name('asha'): '{"version":2', pc.provider_value_name('bina'): text(person('bina', 2)),
                       'BOOKING_RAZORPAY_PROVIDER_asha': text(person('asha', 1))}
        host = pc.host_payments(environment, development=True)
        self.assertEqual(host.evidence['provider_accounts'], ['bina'])
        self.assertEqual(host.evidence['provider_accounts_refused'],
                         [{'provider_id': None, 'reason': 'invalid'}, {'provider_id': 'asha', 'reason': 'invalid'}])

    def test_no_value_at_all(self):
        host = pc.host_payments({}, development=True)
        self.assertIsNone(host.accounts)
        self.assertIsNone(host.webhook)
        self.assertEqual(host.evidence, {'provider_accounts': [], 'provider_accounts_refused': [], 'payment_mode': {
            'declared': None, 'build': 'development', 'accepted': ['test'], 'reason': 'development_build_test_only'}})
        self.assertEqual(_payments(host.evidence), host.evidence)
        legacy = pc.host_payments(version_1(), development=True)
        self.assertEqual([r[0] for r in legacy.accounts.records()], [None])


class ModeRuleMatrix(unittest.TestCase):
    """B3: every environment x build x declared mode, and its reason."""

    def test_the_matrix(self):
        expected = {
            # (environment, development, declared): (accepted, reason)
            ('production', False, None): ((), 'payment_mode_missing'),
            ('production', False, 'test'): (('test',), 'payment_mode_declared'),
            ('production', False, 'live'): (('live',), 'payment_mode_declared'),
            ('production', True, None): (('test',), 'development_build_test_only'),
            ('production', True, 'test'): (('test',), 'development_build_test_only'),
            ('production', True, 'live'): ((), 'live_refused_on_development_build'),
        }
        for environment in ('test', 'development'):
            for development in (False, True):
                for declared in (None, 'test', 'live'):
                    reason = (('live_refused_on_development_build' if declared == 'live' else 'development_build_test_only') if development
                              else ('live_refused_outside_production' if declared == 'live' else 'installation_test_only'))
                    expected[(environment, development, declared)] = (() if declared == 'live' else ('test',), reason)
        for environment in ('production', 'test', 'development'):
            for development in (False, True):
                expected[(environment, development, 'invalid')] = ((), 'payment_mode_invalid')
        self.assertEqual(len(expected), 24)
        for (environment, development, declared), (accepted, reason) in expected.items():
            with self.subTest(environment=environment, development=development, declared=declared):
                rule = pc.ModeRule(environment, development, declared)
                self.assertEqual((rule.accepted, rule.reason), (frozenset(accepted), reason))
                self.assertEqual({mode for mode in ('test', 'live') if rule.allows(mode)}, set(accepted))
        self.assertEqual(pc.ModeRule('staging', False, 'test').accepted, frozenset())

    def test_the_declared_value_as_read(self):
        for value, declared in ((None, None), ('test', 'test'), ('live', 'live'), ('LIVE', 'invalid'), ('', 'invalid'), (' test', 'invalid')):
            with self.subTest(value=value):
                environment = {} if value is None else {pc.MODE_VALUE: value}
                with facts('production'):
                    rule = pc.mode_rule(environment, development=False)
                self.assertEqual((rule.environment, rule.development, rule.declared), ('production', False, declared))
        with facts('production'):
            self.assertIs(pc.mode_rule({}, development=None).development, True)
            self.assertIs(pc.mode_rule({}, development=0).development, True)

    def test_the_build_is_read_from_the_copy_s_own_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIs(pc.development_build(root), True)
            for name, development in (('2.0.0', False), ('2.0.0-rc.1', False), ('2.0.0-dev.3', True), ('2.0', True),
                                      ('2.0.0-rc.0', True), (200, True)):
                with self.subTest(name=name):
                    (root / 'release.json').write_text(json.dumps({'release': name}))
                    self.assertIs(pc.development_build(root), development)
            (root / 'release.json').write_text('{not json')
            self.assertIs(pc.development_build(root), True)
            (root / 'release.json').write_text(json.dumps({'release': '2.0.0', 'padding': 'x' * (1024 * 1024)}))
            self.assertIs(pc.development_build(root), True)
            (root / 'release.json').unlink()
            (root / 'real.json').write_text(json.dumps({'release': '2.0.0'}))
            os.symlink(root / 'real.json', root / 'release.json')
            self.assertIs(pc.development_build(root), True)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'release.json').write_text(json.dumps({'release': '2.0.0'}))
            with facts('production'):
                host = pc.host_payments({pc.MODE_VALUE: 'live'}, development=pc.development_build(folder))
        self.assertEqual(host.evidence['payment_mode'], {'declared': 'live', 'build': 'sealed', 'accepted': ['live'], 'reason': 'payment_mode_declared'})


def accounts():
    """Version 1's record and her two merchants, through the host parser."""
    with facts():
        rows = [record('a2', 'AshaMerchant2', key='rzp_test_A2', secret='asha-key.secret-0002'),
                record('a1', 'AshaMerchant1', key='rzp_test_A1', secret='asha-key.secret-0001', state='retired')]
        environment = version_1() | {pc.provider_value_name('asha'): text(document(accounts=rows))}
        return pc.host_payments(environment, development=True).accounts


class AccountsReading(unittest.TestCase):
    """B5 (format 3): her merchant reads through her one record; `provider_of`, `records`, `requesting_credentials`."""

    def setUp(self):
        self.accounts = accounts()

    def test_her_listed_version_and_none_read_her_record(self):
        for version in ('a2', None):
            with self.subTest(version=version):
                adapter = self.accounts.reading('AshaMerchant2', 'test', version)
                self.assertEqual(adapter.credentials.version, 'a2')
                self.assertIs(adapter.read_adapter, None)
                self.assertIs(adapter.creation_allowed, True)

    def test_an_old_or_unlisted_version_reads_through_her_current_record(self):
        for version in ('a0-replaced', 'never-listed'):
            with self.subTest(version=version):
                view = self.accounts.reading('acc_AshaMerchant2', 'test', version)
                self.assertTrue(view.credentials.matches_intent('AshaMerchant2', 'test', version))
                self.assertIs(view.creation_allowed, False)
                self.assertEqual(view.read_adapter.credentials.version, 'a2')
                self.assertEqual(requesting_credentials(view).version, 'a2')
                with self.assertRaises(RazorpayFailure) as failure:
                    view.create_order('6f9b8a52-31c4-4d0e-9a57-0c2f1d8e4b11', 60000)
                self.assertEqual(failure.exception.code, 'payment_account_retired')
        with self.assertRaises(RazorpayFailure):
            self.accounts.reading('AshaMerchant2', 'test', 'bad version!')

    def test_a_retired_merchant_reads_through_its_retired_record(self):
        adapter = self.accounts.reading('AshaMerchant1', 'test', 'a1')
        self.assertEqual((adapter.credentials.version, adapter.creation_allowed), ('a1', False))
        self.assertEqual(self.accounts.reading('AshaMerchant1', 'test', 'old').read_adapter, adapter)

    def test_an_unknown_merchant_or_mode_is_missing(self):
        for merchant, mode, version in (('StrangerMerchant', 'test', 'a2'), ('AshaMerchant2', 'live', 'a2'), ('AshaMerchant2', 'live', None)):
            with self.subTest(merchant=merchant, mode=mode, version=version), self.assertRaises(RazorpayFailure) as failure:
                self.accounts.reading(merchant, mode, version)
            self.assertEqual(failure.exception.code, 'payment_configuration_missing')

    def test_owners_and_records(self):
        self.assertEqual(self.accounts.provider_of('acc_AshaMerchant1'), 'asha')
        self.assertIsNone(self.accounts.provider_of('LegacyMerchant1'))
        self.assertIsNone(self.accounts.provider_of('Stranger'))
        self.assertEqual(self.accounts.records(), (
            (None, 'LegacyMerchant1', 'test', 'legacy-v1', 'active'),
            ('asha', 'AshaMerchant1', 'test', 'a1', 'retired'),
            ('asha', 'AshaMerchant2', 'test', 'a2', 'active')))
        self.assertEqual(len(self.accounts.adapters()), 3)

    def test_the_constructor_s_own_refusals(self):
        adapter = Razorpay(Credentials('AshaMerchant1', 'test', 'a1', 'rzp_test_A1', 'asha-key.secret-0001'))
        twin = Razorpay(Credentials('acc_AshaMerchant1', 'test', 'a1', 'rzp_test_A9', 'asha-key.secret-0009'))
        second = Razorpay(Credentials('AshaMerchant1', 'test', 'a2', 'rzp_test_A2', 'asha-key.secret-0002'))
        with self.assertRaises(ValueError):Accounts([adapter, twin], current_versions={})
        with self.assertRaises(ValueError):Accounts([adapter], current_versions={}, providers={'bad merchant!': 'asha'})
        with self.assertRaises(ValueError):Accounts([adapter], current_versions={}, providers={'AshaMerchant1': 7})
        with self.assertRaises(ValueError):Accounts([adapter], current_versions={}, states={('AshaMerchant1', 'test', 'a1'): 'waiting'})
        with self.assertRaises(ValueError):Accounts([adapter, second], current_versions={}, providers={'AshaMerchant1': 'asha'})

    def test_note_refused_marks_her_requesting_key_only(self):
        class Store:
            def __init__(self, answer):
                self.calls, self.answer = [], answer

            def note_provider_payment_problem(self, *arguments):
                self.calls.append(arguments)
                if isinstance(self.answer, Exception):raise self.answer
                return self.answer
        view = self.accounts.reading('AshaMerchant2', 'test', 'a0-replaced')
        store = Store(True)
        self.assertIs(note_refused(store, self.accounts, view), True)
        self.assertEqual(store.calls, [('asha', 'AshaMerchant2', 'test', 'a2', 'credentials_refused')])
        for answer, expected in ((False, False), (None, False), ('yes', False), (StorageUnavailable('x'), False)):
            with self.subTest(answer=answer):
                self.assertIs(note_refused(Store(answer), self.accounts, view), expected)
        legacy = Store(True)
        self.assertIs(note_refused(legacy, self.accounts, self.accounts.reading('LegacyMerchant1', 'test', None)), False)
        self.assertEqual(legacy.calls, [])
        self.assertIs(note_refused(legacy, None, view), False)
        self.assertIs(note_refused(legacy, self.accounts, None), False)


class Evidence(unittest.TestCase):
    """B7: `payments` carries provider ids and fixed codes only, and refuses anything else."""

    def test_its_shape(self):
        good = {'provider_accounts': ['asha'], 'provider_accounts_refused': [{'provider_id': None, 'reason': 'invalid'}],
                'payment_mode': {'declared': 'invalid', 'build': 'sealed', 'accepted': [], 'reason': 'payment_mode_invalid'}}
        self.assertEqual(_payments(good), good)
        self.assertIsNone(_payments(None))
        bad = [good | {'merchant': 'AshaMerchant1'}, {k: v for k, v in good.items() if k != 'payment_mode'},
               good | {'provider_accounts': 'asha'}, good | {'provider_accounts': [1]},
               good | {'provider_accounts_refused': [{'provider_id': 'asha', 'reason': 'leaked AshaMerchant1'}]},
               good | {'provider_accounts_refused': [{'provider_id': 'asha', 'reason': 'invalid', 'merchant_id': 'AshaMerchant1'}]},
               good | {'provider_accounts_refused': [{'provider_id': 3, 'reason': 'invalid'}]},
               good | {'payment_mode': good['payment_mode'] | {'declared': 'LIVE'}},
               good | {'payment_mode': good['payment_mode'] | {'build': 'release'}},
               good | {'payment_mode': good['payment_mode'] | {'accepted': ['test', 'real']}},
               good | {'payment_mode': good['payment_mode'] | {'accepted': 'test'}},
               good | {'payment_mode': good['payment_mode'] | {'reason': None}},
               good | {'payment_mode': good['payment_mode'] | {'key_id': 'rzp_test_A1'}}, []]
        for value in bad:
            with self.subTest(value=str(value)[:80]), self.assertRaises(ValueError):
                _payments(value)


SECRETS = ('asha-key.secret-0001', 'asha-key.secret-0002', 'rzp_test_A1', 'rzp_test_A2', 'legacy-key.secret-0001',
           'rzp_test_Old1', 'legacy-webhook.secret-01', 'ashamerchant1-test-webhook', 'ashamerchant2-test-webhook')


class NoSecretInRepr(unittest.TestCase):
    """B8: no key or secret in any `repr`, and no merchant in the five the register names (the accounts, an adapter,
    the provider value, the host's payments, the webhook registry), in an adapter's credentials, in a webhook account
    (map §15 row T1-4) or in the evidence."""

    def test_every_object(self):
        with facts():
            rows = [record('a2', 'AshaMerchant2', key='rzp_test_A2', secret='asha-key.secret-0002'),
                    record('a1', 'AshaMerchant1', key='rzp_test_A1', secret='asha-key.secret-0001', state='retired')]
            environment = version_1() | {pc.provider_value_name('asha'): text(document(accounts=rows))}
            host = pc.host_payments(environment, development=True)
            value = pc.provider_value(pc.provider_value_name('asha'), environment[pc.provider_value_name('asha')], TEST)
        view = host.accounts.reading('AshaMerchant2', 'test', 'old')
        shown = {'Accounts': repr(host.accounts), 'Razorpay': repr(view), 'reader': repr(view.read_adapter),
                 'Credentials': repr(view.credentials), 'ProviderValue': repr(value), 'HostPayments': repr(host),
                 'WebhookRegistry': repr(host.webhook), 'WebhookAccount': repr(host.webhook.accounts[-1]),
                 'evidence': json.dumps(host.evidence), 'str': str(host)}
        self.assertEqual(shown['Accounts'], 'Accounts(3 records)')
        self.assertEqual(shown['ProviderValue'], "ProviderValue('asha')")
        for name, text_shown in shown.items():
            with self.subTest(object=name):
                for secret in SECRETS:
                    self.assertNotIn(secret, text_shown.lower() if secret.islower() else text_shown)
        self.assertEqual((shown['Razorpay'], shown['reader']), ("Razorpay('test', 'old')", "Razorpay('test', 'a2')"))
        self.assertEqual(shown['Credentials'], "Credentials(mode='test', version='old')")
        self.assertEqual(shown['WebhookAccount'], "WebhookAccount(mode='test')")
        for name in ('Accounts', 'Razorpay', 'reader', 'Credentials', 'ProviderValue', 'HostPayments', 'WebhookRegistry',
                     'WebhookAccount', 'evidence'):
            with self.subTest(merchant=name):
                self.assertNotIn('Merchant', shown[name])


class Check(unittest.TestCase):
    """D5: `Razorpay.check()` with this key, against every answer."""

    def adapter(self, handler):
        self.requests = []

        def recorded(request):
            self.requests.append(request)
            return handler(request)
        return Razorpay(Credentials('AshaMerchant1', 'test', 'a1', 'rzp_test_A1', 'asha-key.secret-0001'),
                        transport=httpx.MockTransport(recorded))

    def answer(self, status, body=None, kind='application/json'):
        content = b'' if body is None else (body if type(body) is bytes else json.dumps(body).encode())
        return self.adapter(lambda request: httpx.Response(status, content=content, headers={'content-type': kind}))

    def code(self, adapter):
        with self.assertRaises(RazorpayFailure) as failure:
            adapter.check()
        self.assertFalse(failure.exception.uncertain)
        return failure.exception.code

    def test_accepted(self):
        for items in ([], [{'id': 'order_x'}]):
            with self.subTest(items=items):
                adapter = self.answer(200, {'entity': 'collection', 'count': len(items), 'items': items})
                self.assertIs(adapter.check(), True)
                request = self.requests[0]
                self.assertEqual((request.method, request.url.path, dict(request.url.params)), ('GET', '/v1/orders', {'count': '1'}))
                self.assertEqual(request.headers['authorization'], httpx.BasicAuth('rzp_test_A1', 'asha-key.secret-0001')._auth_header)

    def test_refused(self):
        for status in (401, 403):
            with self.subTest(status=status):
                self.assertEqual(self.code(self.answer(status, {'error': {}})), 'payment_credentials_rejected')

    def test_everything_else_is_an_outage(self):
        cases = {'404': self.answer(404, {}), '500': self.answer(500, {}), '502': self.answer(502), '201 odd': self.answer(201, {'entity': 'order'}),
                 'not a collection': self.answer(200, {'entity': 'order', 'items': []}),
                 'items not a list': self.answer(200, {'entity': 'collection', 'items': {}}),
                 'two items': self.answer(200, {'entity': 'collection', 'items': [{}, {}]}),
                 'not json': self.answer(200, b'<html>'), 'a list': self.answer(200, []),
                 'wrong type': self.answer(200, {'entity': 'collection', 'items': []}, 'text/plain'),
                 'too large': self.answer(200, b'{"entity":"collection","items":[],"x":"' + b'a' * 2_000_000 + b'"}'),
                 'connection': self.adapter(lambda request: (_ for _ in ()).throw(httpx.ConnectError('synthetic'))),
                 'timeout': self.adapter(lambda request: (_ for _ in ()).throw(httpx.ReadTimeout('synthetic')))}
        for label, adapter in cases.items():
            with self.subTest(case=label):
                self.assertEqual(self.code(adapter), 'payment_provider_unavailable')
