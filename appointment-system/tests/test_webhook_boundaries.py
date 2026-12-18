"""Signed payment notifications retain references without inventing settlement."""
import hashlib
import hmac
import json
from unittest import TestCase
from unittest.mock import Mock
from appointment_system.webhook import (WebhookAccount, WebhookRegistry, InvalidWebhook, EventConflict, accept_webhook,
                                        MAX_WEBHOOK_ACCOUNTS)


class WebhookBoundaries(TestCase):
    def setUp(self):
        self.secret = 'synthetic-webhook-signing-secret'
        self.account = WebhookAccount('SyntheticMerchant', 'test', (self.secret,))
        self.store = Mock(spec=['save_provider_event'])
        self.store.save_provider_event.side_effect = lambda *args: args[4]
        self.saved = Mock()

    def event(self, event='payment.captured', payload=None):
        return dict(entity='event', account_id='SyntheticMerchant', event=event,
            payload={'payment': {'entity': {'id': 'pay_Synthetic', 'order_id': 'order_Synthetic'}}} if payload is None else payload)

    def accept(self, value, *, account=None, event_id='event_synthetic'):
        body = value if type(value) is bytes else json.dumps(value).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        return accept_webhook(self.store, self.account if account is None else account, body, signature, event_id, on_saved=self.saved)

    def test_invalid_registry_and_account_shapes_cannot_be_used_for_authentication(self):
        for secrets in ((), ('short',), [self.secret], (self.secret,) * 3):
            with self.assertRaises(ValueError):
                WebhookAccount('SyntheticMerchant', 'test', secrets)
        # The cap is version 1's 8 identities plus each provider's own (50 providers x 4 records; P3, `webhook.py:14`):
        # nine identities are valid since P3, so the refused case is one past the cap (P3 B6).
        self.assertEqual(MAX_WEBHOOK_ACCOUNTS, 208)
        self.assertEqual(len(WebhookRegistry((self.account,) * MAX_WEBHOOK_ACCOUNTS).accounts), 208)
        for accounts in ((), [self.account], (object(),), (self.account,) * (MAX_WEBHOOK_ACCOUNTS + 1)):
            with self.assertRaises(ValueError):
                WebhookRegistry(accounts)
        with self.assertRaises(InvalidWebhook):
            self.accept(self.event(), account=WebhookRegistry((self.account, self.account)))
        self.store.save_provider_event.assert_not_called()

    def test_duplicate_json_wrong_envelopes_and_missing_parent_are_rejected_before_storage(self):
        invalid = [b'{"entity":"event","entity":"event"}', b'not-json', b'[]', b'\xff',
                   self.event() | {'account_id': 'OtherMerchant'}, self.event() | {'event': 1},
                   self.event(payload={}), self.event(payload={'payment': {'entity': {'id': 'order_wrong'}}}),
                   self.event(payload={'order': {'entity': {'id': 'pay_wrong'}}})]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(InvalidWebhook):
                self.accept(value)
        for event_id in ('', '../bad', 'a' * 129, None):
            with self.assertRaises(InvalidWebhook):
                self.accept(self.event(), event_id=event_id)
        self.store.save_provider_event.assert_not_called()
        self.saved.assert_not_called()

    def test_order_only_event_keeps_no_invented_payment_and_unsupported_event_is_not_applied(self):
        self.assertEqual(self.accept(self.event('order.paid', {'order': {'entity': {'id': 'order_Synthetic'}}})), {'received': True})
        self.assertEqual(self.store.save_provider_event.call_args.args[5],
                         {'event': 'order.paid', 'payment_id': None, 'order_id': 'order_Synthetic'})
        self.store.reset_mock(); self.saved.reset_mock()
        self.assertEqual(self.accept(self.event('future.event')), {'received': True, 'code': 'payment_event_unsupported'})
        self.store.save_provider_event.assert_not_called(); self.saved.assert_not_called()

    def test_financial_notification_parent_conflicts_are_rejected_and_valid_fact_has_signed_provenance(self):
        refund = dict(entity='refund', id='rfnd_Synthetic', payment_id='pay_Synthetic', status='processed',
                      currency='INR', amount=100, created_at=1700000000)
        payload = {'refund': {'entity': refund}, 'payment': {'entity': {'id': 'pay_other', 'order_id': 'order_Synthetic'}}}
        with self.assertRaises(InvalidWebhook):
            self.accept(self.event('refund.processed', payload))
        self.store.save_provider_event.assert_not_called()
        self.assertEqual(self.accept(self.event('refund.processed', {'refund': {'entity': refund}})), {'received': True})
        saved = self.store.save_provider_event.call_args.args[5]
        self.assertEqual((saved['payment_id'], saved['order_id']), ('pay_Synthetic', None))
        self.assertEqual(saved['resource_fact']['id'], 'rfnd_Synthetic')
        self.assertNotIn('fetched', saved['resource_fact'])

    def test_unmapped_original_notification_conflict_is_not_acknowledged_or_woken(self):
        self.store = Mock(spec=['buffers_original_events', 'save_verified_provider_event'])
        self.store.buffers_original_events = True
        self.store.save_verified_provider_event.return_value = 'different-digest'
        with self.assertRaises(EventConflict):
            self.accept(self.event('future.event'))
        self.saved.assert_not_called()
        self.store.save_verified_provider_event.side_effect = lambda *args: args[4]
        body = json.dumps(self.event('future.event')).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertEqual(accept_webhook(self.store, self.account, body, signature, 'event_synthetic'),
                         {'received': True, 'code': 'payment_event_saved_for_review'})
        self.assertEqual(self.store.save_verified_provider_event.call_args.args[-1], body)

    def test_optional_wake_is_after_commit_and_never_the_source_of_payment_truth(self):
        body = json.dumps(self.event()).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertEqual(accept_webhook(self.store, self.account, body, signature, 'event_synthetic'), {'received': True})
        self.store.save_provider_event.return_value = 'different-digest'
        self.store.save_provider_event.side_effect = None
        with self.assertRaises(EventConflict):
            self.accept(self.event())
        self.saved.assert_not_called()


class RegistryAcrossMerchants(TestCase):
    """P3 B6: one registry holding version 1's account and each provider's own (her active and retired merchants)."""

    SECRETS = {'version_1': 'synthetic-version-1-secret', 'asha': 'synthetic-asha-first-secret',
               'asha_second': 'synthetic-asha-second-secret', 'retired': 'synthetic-asha-retired-secret',
               'ravi': 'synthetic-ravi-only-secret', 'unknown': 'synthetic-secret-of-nobody'}

    def setUp(self):
        s = self.SECRETS
        self.registry = WebhookRegistry((WebhookAccount('SyntheticMerchant', 'test', (s['version_1'],)),
                                         WebhookAccount('AshaMerchant', 'live', (s['asha'], s['asha_second'])),
                                         WebhookAccount('AshaOldMerchant', 'live', (s['retired'],)),
                                         WebhookAccount('RaviMerchant', 'test', (s['ravi'],))))
        self.store = Mock(spec=['save_provider_event'])
        self.store.save_provider_event.side_effect = lambda *args: args[4]

    def send(self, account_id, secret, event_id='event_synthetic'):
        body = json.dumps({'entity': 'event', 'account_id': account_id, 'event': 'payment.captured', 'payload': {
            'payment': {'entity': {'id': 'pay_Synthetic', 'order_id': 'order_Synthetic'}}}}).encode()
        signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return accept_webhook(self.store, self.registry, body, signature, event_id)

    def saved_under(self):
        provider, merchant, mode = self.store.save_provider_event.call_args.args[:3]
        self.store.reset_mock()
        return provider, merchant, mode

    def test_each_merchant_s_own_secret_saves_its_notice_under_that_merchant(self):
        s = self.SECRETS
        for account_id, secret, merchant, mode in (('acc_AshaMerchant', s['asha'], 'AshaMerchant', 'live'),
                                                   ('acc_AshaMerchant', s['asha_second'], 'AshaMerchant', 'live'),
                                                   ('acc_AshaOldMerchant', s['retired'], 'AshaOldMerchant', 'live'),
                                                   ('acc_SyntheticMerchant', s['version_1'], 'SyntheticMerchant', 'test'),
                                                   ('RaviMerchant', s['ravi'], 'RaviMerchant', 'test')):
            with self.subTest(account_id=account_id, secret=secret):
                self.assertEqual(self.send(account_id, secret), {'received': True})
                self.assertEqual(self.saved_under(), ('razorpay', merchant, mode))

    def test_a_secret_of_another_merchant_or_of_nobody_is_refused_before_storage(self):
        s = self.SECRETS
        # Another merchant's (or version 1's) right secret with her account id, and a secret nobody holds.
        for account_id, secret in (('acc_AshaMerchant', s['ravi']), ('acc_AshaMerchant', s['version_1']),
                                   ('acc_AshaMerchant', s['retired']), ('acc_AshaOldMerchant', s['asha']),
                                   ('acc_SyntheticMerchant', s['asha']), ('acc_AshaMerchant', s['unknown']),
                                   ('acc_UnknownMerchant', s['unknown'])):
            with self.subTest(account_id=account_id, secret=secret), self.assertRaises(InvalidWebhook):
                self.send(account_id, secret)
        self.store.save_provider_event.assert_not_called()

    def test_two_identities_holding_one_secret_authenticate_neither(self):
        # Exactly one identity's secret must match (C6); the provider values refuse a shared secret before this.
        shared = WebhookRegistry(self.registry.accounts + (WebhookAccount('ShareMerchant', 'live', (self.SECRETS['ravi'],)),))
        self.registry = shared
        for account_id in ('RaviMerchant', 'ShareMerchant'):
            with self.subTest(account_id=account_id), self.assertRaises(InvalidWebhook):
                self.send(account_id, self.SECRETS['ravi'])
        self.store.save_provider_event.assert_not_called()

    def test_holds_answers_for_each_merchant_and_mode_and_names_no_secret(self):
        for merchant, mode in (('AshaMerchant', 'live'), ('acc_AshaMerchant', 'live'), ('AshaOldMerchant', 'live'),
                               ('SyntheticMerchant', 'test'), ('RaviMerchant', 'test')):
            with self.subTest(merchant=merchant, mode=mode):
                self.assertTrue(self.registry.holds(merchant, mode))
        for merchant, mode in (('AshaMerchant', 'test'), ('RaviMerchant', 'live'), ('UnknownMerchant', 'live'),
                               ('bad merchant', 'live'), (None, 'live'), ('AshaMerchant', None)):
            with self.subTest(merchant=merchant, mode=mode):
                self.assertFalse(self.registry.holds(merchant, mode))
        self.assertFalse(any(secret in repr(self.registry) or secret in repr(self.registry.accounts)
                             for secret in self.SECRETS.values()))
