"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §D3, D4, E1-E5): checkout and the payment lane on each
astrologer's own key. Every merchant, key and secret is invented; a pretend Razorpay answers inside the process.

Chunk 03's ledger rows P3 D3, D4, E1, E2, E3, E4 and E5 (`E/ledger.md`), against `checkout` (`note_missing_host_keys`,
`resume_checkout`), `checkout_verification`, `order_creation.create_once`, `recovery`, `provider_payments` and
`tools.payments`.
"""
import base64
import io
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from appointment_system import payment_configuration as pc
from appointment_system import provider_payments as pp
from appointment_system import recovery
from appointment_system.application import create_application
from appointment_system.checkout import note_missing_host_keys, resume_checkout
from appointment_system.connection import StorageUnavailable
from appointment_system.order_creation import create_once
from appointment_system.payment_accounts import Accounts
from appointment_system.razorpay import Credentials, Razorpay, order_receipt, saved_order_receipt
from appointment_system.wake import WakePublisher, WAKE_URL
from tools import payments as command

from . import test_checkout_verification_boundaries as boundaries
from .test_background_boundaries import WAKE_KEY
from .test_owed_p3_host_values import document, facts, hook, record, text, version_1

PAYMENT = 'pay_Synthetic1'
ORDER = 'order_Synthetic1'


class Pretend:
    """A pretend Razorpay: answers by (method, path); records each request with the key id that made it."""

    def __init__(self):
        self.routes, self.requests = {}, []

    def __call__(self, request):
        key = base64.b64decode(request.headers['authorization'].split()[1]).decode().split(':')[0]
        self.requests.append((request.method, request.url.path, key))
        answer = self.routes.get((request.method, request.url.path))
        if callable(answer):
            answer = answer(request)
        return answer if answer is not None else httpx.Response(404, json={})


def ok(body):
    return httpx.Response(200, json=body)


def host(pretend, *, legacy=True, values=None):
    """Her two merchants (AshaMerchant2 active `a2`, AshaMerchant1 retired `a1`), Bina's one, and version 1's record."""
    rows = [record('a2', 'AshaMerchant2', key='rzp_test_A2', secret='asha-key.secret-0002'),
            record('a1', 'AshaMerchant1', key='rzp_test_A1', secret='asha-key.secret-0001', state='retired')]
    bina = document('bina', [record('b1', 'BinaMerchant1', key='rzp_test_B1', secret='bina-key.secret-0001')])
    environment = (version_1() if legacy else {}) | {pc.provider_value_name('asha'): text(document(accounts=rows)),
                                                     pc.provider_value_name('bina'): text(bina)} | dict(values or {})
    with facts():
        built = pc.host_payments(environment, development=True)
    for adapter in (built.accounts.adapters() if built.accounts else ()):
        adapter.transport = httpx.MockTransport(pretend)
    return built


class Store:
    """Persistence as a strict port: every call is recorded in order; answers are set per test."""

    def __init__(self, **answers):
        self.calls, self.answers, self.options = [], answers, []

    def __getattr__(self, name):
        if name.startswith('_') or name not in self.answers:
            raise AttributeError(name)

        def call(*arguments, **options):
            self.calls.append((name, arguments))
            self.options.append((name, options))
            answer = self.answers[name]
            if isinstance(answer, BaseException):
                raise answer
            return answer(*arguments, **options) if callable(answer) else deepcopy(answer)
        return call

    def names(self):
        return [name for name, _ in self.calls]

    def finished(self):
        """The keyword options of every `finish_payment_event` call (`done`, `delay`, `error`)."""
        return [options for name, options in self.options if name == 'finish_payment_event']

    def marks(self):
        return [arguments for name, arguments in self.calls if name == 'note_provider_payment_problem']


REFUSED = ('asha', 'AshaMerchant2', 'test', 'a2', 'credentials_refused')


class RefusalHooks(unittest.TestCase):
    """D4: creation, recovery, the event and resource jobs mark her requesting key once, after their own outcome is
    saved; never on an outage, never a version 1 record; a failed mark never changes the answer. (The launch and the
    success check are `LaunchAndCheck`'s.)"""

    def setUp(self):
        self.pretend = Pretend()
        self.host = host(self.pretend)
        self.accounts = self.host.accounts
        self.booking, self.context = str(uuid4()), str(uuid4())

    def intent(self, merchant='AshaMerchant2', version='a2'):
        return {'merchant_id': merchant, 'mode': 'test', 'credential_version': version, 'currency': 'INR', 'amount_paise': 60000,
                'provider_receipt_format': 'provider-receipt-v1', 'booking_id': self.booking}

    def creation(self, status, *, merchant='AshaMerchant2', version='a2', mark=True):
        self.pretend.routes[('POST', '/v1/orders')] = httpx.Response(status, json={})
        store = Store(order_intent=self.intent(merchant, version), start_order_creation=True, record_order_creation=None,
                      note_provider_payment_problem=mark)
        answer = create_once(store, self.accounts.pinned(merchant, 'test', version), self.context, self.booking, accounts=self.accounts)
        return answer, store

    def test_creation(self):
        for status in (401, 403):
            with self.subTest(status=status):
                answer, store = self.creation(status)
                self.assertEqual(answer, 'check_saved_status')
                self.assertEqual(store.names(), ['order_intent', 'start_order_creation', 'record_order_creation', 'note_provider_payment_problem'])
                self.assertIsNone(store.calls[2][1][3])
                self.assertEqual(store.marks(), [REFUSED])
        for status in (404, 429, 500, 503):
            with self.subTest(outage=status):
                answer, store = self.creation(status)
                self.assertEqual((answer, store.marks()), ('check_saved_status', []))
        answer, store = self.creation(401, merchant='LegacyMerchant1', version='legacy-v1')
        self.assertEqual((answer, store.marks()), ('check_saved_status', []))
        for failed in (StorageUnavailable('down'), False):
            with self.subTest(failed_mark=failed):
                answer, store = self.creation(401, mark=failed)
                self.assertEqual((answer, store.marks()), ('check_saved_status', [REFUSED]))
        self.pretend.routes[('POST', '/v1/orders')] = httpx.Response(401, json={})
        store = Store(order_intent=self.intent(), start_order_creation=True, record_order_creation=None)
        self.assertEqual(create_once(store, self.accounts.pinned('AshaMerchant2', 'test', 'a2'), self.context, self.booking), 'check_saved_status')

    def recovery_job(self, version):
        return {'booking_id': self.booking, 'context_id': self.context, 'merchant_id': 'AshaMerchant2', 'mode': 'test',
                'credential_version': version, 'provider_receipt_format': 'provider-receipt-v1', 'provider_order_id': ORDER,
                'state': 'ready', 'recovery_cursor': 0, 'order_search_skip': 0, 'attempts': 1}

    def test_recovery_marks_the_key_that_made_the_request(self):
        # Her booking's own key `a0` is no longer listed: the read goes through her current `a2`, and the mark names `a2`.
        for version in ('a2', 'a0'):
            for status, marks in ((401, [REFUSED]), (503, [])):
                with self.subTest(version=version, status=status):
                    self.pretend.requests.clear()
                    self.pretend.routes[('GET', '/v1/orders/%s/payments' % ORDER)] = httpx.Response(status, json={})
                    store = Store(claim_payment_recovery=[self.recovery_job(version)], finish_payment_recovery=True,
                                  note_provider_payment_problem=True)
                    self.assertEqual(recovery.run_payment_recovery_once(store, self.accounts), {'processed': 1, 'retry': True})
                    self.assertEqual(store.names()[:2], ['claim_payment_recovery', 'finish_payment_recovery'])
                    self.assertEqual(store.marks(), marks)
                    self.assertEqual({key for _, _, key in self.pretend.requests}, {'rzp_test_A2'})
        # A version 1 booking's refused key marks nothing.
        job = self.recovery_job('legacy-v1') | {'merchant_id': 'LegacyMerchant1'}
        self.pretend.routes[('GET', '/v1/orders/%s/payments' % ORDER)] = httpx.Response(401, json={})
        store = Store(claim_payment_recovery=[job], finish_payment_recovery=True, note_provider_payment_problem=True)
        recovery.run_payment_recovery_once(store, self.accounts)
        self.assertEqual(store.marks(), [])

    def test_the_event_and_resource_jobs(self):
        booking = {'booking_id': self.booking, 'context_id': self.context, 'merchant_id': 'AshaMerchant2', 'mode': 'test',
                   'credential_version': 'a2'}
        event = {'account_id': 'AshaMerchant2', 'environment': 'test', 'attempts': 1, 'body_hash': 'a' * 64,
                 'payload': {'event': 'payment.captured', 'payment_id': PAYMENT, 'order_id': ORDER}}
        for status, marks in ((401, [REFUSED]), (503, [])):
            with self.subTest(job='event', status=status):
                self.pretend.routes[('GET', '/v1/payments/' + PAYMENT)] = httpx.Response(status, json={})
                store = Store(claim_financial_resources=[], claim_payment_events=[event], find_order=booking, finish_payment_event=True,
                              note_provider_payment_problem=True, order_intent=self.intent())
                self.assertEqual(recovery.run_payment_event_once(store, self.accounts), {'processed': 1, 'retry': True})
                self.assertEqual(store.names()[-1 - len(marks)], 'finish_payment_event')
                self.assertEqual(store.marks(), marks)
            with self.subTest(job='resource', status=status):
                resource = booking | {'payment_id': PAYMENT, 'order_id': ORDER, 'amount_paise': 60000, 'attempts': 1,
                                      'server_now': '2030-01-01T00:00:00Z', 'created_at': '2030-01-01T00:00:00Z',
                                      'fact': {'kind': 'refund', 'id': 'rfnd_Synthetic1'}}
                store = Store(claim_financial_resources=[resource], finish_financial_resource=True, note_provider_payment_problem=True)
                self.assertEqual(recovery.run_payment_event_once(store, self.accounts, source='resource'), {'processed': 1, 'retry': True})
                self.assertEqual(store.names()[-1 - len(marks)], 'finish_financial_resource')
                self.assertEqual(store.marks(), marks)


class LaunchAndCheck(unittest.TestCase):
    """D3 and D4 hooks 2 and 3: the launch and the success check on her key; 202 pending when her booking's key is no
    longer listed; a forged signature on a listed key stays refused."""

    setUp = boundaries.CheckoutVerificationBoundaries.setUp
    signature = boundaries.CheckoutVerificationBoundaries.signature
    client = boundaries.CheckoutVerificationBoundaries.client
    save_reference = boundaries.CheckoutVerificationBoundaries.save_reference
    provider = boundaries.CheckoutVerificationBoundaries.provider
    wrong_provider = boundaries.CheckoutVerificationBoundaries.wrong_provider
    observe = boundaries.CheckoutVerificationBoundaries.observe

    def her(self, status, *, version='new'):
        """Her one listed key `new` (ExampleSynthetic is hers); the pretend Razorpay answers `status` to every read."""
        self.pretend = Pretend()
        self.pretend.routes.update({(method, path): httpx.Response(status, json={}) for method, path in (
            ('GET', '/v1/payments/pay_synthetic'), ('GET', '/v1/orders/order_synthetic'))})
        adapter = Razorpay(Credentials('ExampleSynthetic', 'test', 'new', 'rzp_test_new', 'new-synthetic-secret'),
                           transport=httpx.MockTransport(self.pretend))
        self.accounts = Accounts([adapter], current_versions={('ExampleSynthetic', 'test'): 'new'}, providers={'ExampleSynthetic': 'asha'})
        self.row['credential_version'] = version
        self.store.order_intent.return_value = dict(merchant_id='ExampleSynthetic', mode='test', credential_version=version)
        self.order = []
        self.store.wake_payment_recovery.side_effect = lambda booking: self.order.append('wake')
        self.store.note_provider_payment_problem = Mock(side_effect=lambda *a: self.order.append(('mark',) + a) or True)
        self.store.save_provider_event.side_effect = lambda provider, merchant, mode, identity, digest, reference: (
            self.order.append('saved') or digest)

    def verify(self, secret):
        with self.client() as client:
            return client.post('/api/checkout/verify-payment', json=self.body | {'razorpay_signature': self.signature(secret)},
                               headers=self.headers)

    def test_the_success_check(self):
        for status, marks in ((401, [('mark', 'asha', 'ExampleSynthetic', 'test', 'new', 'credentials_refused')]), (503, [])):
            with self.subTest(status=status):
                self.her(status)
                result = self.verify('new-synthetic-secret')
                self.assertEqual((result.status_code, result.json()['verification']), (202, 'pending'))
                self.assertEqual(self.order, ['saved', 'wake'] + marks)
                self.assertEqual([key for _, _, key in self.pretend.requests], ['rzp_test_new'])
                self.store.observe_payment.assert_not_called()
        # A failed mark never changes the answer.
        self.her(401)
        self.store.note_provider_payment_problem.side_effect = StorageUnavailable('down')
        self.assertEqual(self.verify('new-synthetic-secret').status_code, 202)

    def test_her_unlisted_key_is_pending_and_saves_nothing(self):
        self.her(200, version='old')
        result = self.verify('old-synthetic-secret')
        self.assertEqual((result.status_code, result.json()['verification']), (202, 'pending'))
        self.assertEqual(self.order, ['wake'])
        self.assertEqual(self.pretend.requests, [])
        self.store.save_provider_event.assert_not_called()
        self.store.note_provider_payment_problem.assert_not_called()

    def test_a_forged_signature_on_her_listed_key_is_refused(self):
        self.her(200)
        for secret in ('old-synthetic-secret', 'forged-secret'):
            with self.subTest(secret=secret):
                self.assertEqual(self.verify(secret).status_code, 403)
        self.assertEqual((self.order, self.pretend.requests), ([], []))

    def test_the_launch(self):
        for status, marks in ((401, [('mark', 'asha', 'ExampleSynthetic', 'test', 'new', 'credentials_refused')]), (503, [])):
            with self.subTest(status=status):
                self.her(status)
                self.store.claim_checkout_resume.return_value = {'recovery_cursor': 0, 'order_search_skip': 0}
                self.store.finish_checkout_resume = Mock(side_effect=lambda *a, **k: self.order.append('finished') or True)
                self.store.checkout_launchable = Mock(return_value=True)
                result = resume_checkout(self.store, self.accounts, self.settings, self.request_id, self.secret, None)
                self.assertIsNone(result['checkout'])
                self.assertEqual(self.order, ['finished'] + marks)
                self.assertEqual(self.store.finish_checkout_resume.call_args.kwargs['error'],
                                 'payment_credentials_rejected' if status == 401 else 'payment_provider_unavailable')


READY = {'merchant_id': 'AshaMerchant9', 'mode': 'test', 'credential_version': 'a9'}


class MissingHostKeys(unittest.TestCase):
    """D3: `host_keys_missing` is marked only when this host has no usable record of the account the refusal names."""

    def setUp(self):
        self.host = host(Pretend())

    def note(self, result, *, accounts=True, answer=True):
        store = Store(note_provider_payment_problem=answer)
        noted = note_missing_host_keys(store, self.host.accounts if accounts else None, self.host.webhook, self.host.mode_rule, result)
        return noted, store.marks()

    def test_the_rule(self):
        refused = {'code': 'payment_not_configured', 'provider_id': 'asha'}
        self.assertEqual(self.note(refused | {'account': READY}), (True, [('asha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing')]))
        self.assertEqual(self.note(refused | {'account': READY}, accounts=False)[1], [('asha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing')])
        usable = {'merchant_id': 'AshaMerchant2', 'mode': 'test', 'credential_version': 'a2'}
        self.assertEqual(self.note(refused | {'account': usable}), (False, []))
        # Her retired record is not usable: her active row naming it is marked.
        retired = {'merchant_id': 'AshaMerchant1', 'mode': 'test', 'credential_version': 'a1'}
        self.assertEqual(self.note(refused | {'account': retired})[0], True)
        for result in (refused, refused | {'account': None}, refused | {'account': READY | {'mode': None}},
                       {'code': 'payment_not_configured', 'account': READY}, refused | {'provider_id': 7, 'account': READY}):
            with self.subTest(result=result):
                self.assertEqual(self.note(result), (False, []))
        self.assertEqual(self.note(refused | {'account': READY}, answer=StorageUnavailable('down'))[0], False)
        self.assertEqual(self.note(refused | {'account': READY}, answer=False)[0], False)


class Wake:
    def __init__(self):
        self.published = 0

    def publish(self):
        self.published += 1


class RouteRefusal(unittest.TestCase):
    """D3: the route's answer is the same 503 whether or not a mark was made; a new mark wakes the quiet timer once."""

    def test_the_route(self):
        from .test_checkout_v3_routes import CheckoutStore
        from .test_booking_request_v3 import v3
        from .test_application import Reader
        from appointment_system.configuration import installation
        from appointment_system.secret_configuration import booking_settings
        from .test_application import environment
        settings = booking_settings(environment())
        for answer, marked in ((True, 1), (False, 0)):
            with self.subTest(marked=answer):
                store = CheckoutStore()
                store.answer = {'code': 'payment_not_configured', 'provider_id': 'sudha', 'account': READY}
                store.note_provider_payment_problem = Mock(return_value=answer)
                wake = Wake()
                ready = patch('appointment_system.payment_readiness.ready_accounts', Mock(return_value=[]))
                ready.start()
                self.addCleanup(ready.stop)
                app = create_application(store, settings, verified_client_address=lambda request: '127.0.0.1', projection_reader=Reader(True),
                                         wake_publisher=wake)
                client = TestClient(app, base_url=installation()['origin'], raise_server_exceptions=False)
                headers = {'Origin': installation()['origin'], 'x-booking-receipt': settings.receipt_key.issue()}
                self.assertEqual(client.post('/api/checkout-context', json={}, headers=headers).status_code, 200)
                response = client.post('/api/checkout', json=v3() | {'request_id': str(uuid4())}, headers=headers)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(set(response.json()), {'code', 'message'})
                self.assertNotIn('AshaMerchant9', response.text)
                store.note_provider_payment_problem.assert_called_once_with('sudha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing')
                self.assertEqual(wake.published, marked)
                ready.stop()


def event(merchant='AshaMerchant2', payload=None, mode='test'):
    return {'account_id': merchant, 'environment': mode, 'attempts': 1, 'body_hash': 'a' * 64,
            'payload': payload if payload is not None else {'event': 'order.paid', 'order_id': ORDER}}


class Notices(unittest.TestCase):
    """E1-E3: a retired merchant's notices, the mix-up alarm and foreign notices."""

    def setUp(self):
        self.pretend = Pretend()
        self.accounts = host(self.pretend).accounts
        self.booking = str(uuid4())

    def run_event(self, job, **answers):
        store = Store(**({'claim_financial_resources': [], 'claim_payment_events': [job], 'finish_payment_event': True,
                          'note_provider_payment_problem': True} | answers))
        return recovery.run_payment_event_once(store, self.accounts), store

    def test_a_retired_merchant_s_notice_reads_with_its_retired_record(self):
        mine = {'booking_id': self.booking, 'context_id': str(uuid4()), 'merchant_id': 'AshaMerchant1', 'mode': 'test', 'credential_version': 'a1'}
        answer, store = self.run_event(event('acc_AshaMerchant1'), find_order=mine, wake_payment_recovery=None)
        self.assertEqual(answer, {'processed': 1, 'retry': False})
        self.assertEqual(store.calls[2], ('find_order', ('acc_AshaMerchant1', 'test', ORDER)))
        self.assertIn(('wake_payment_recovery', (self.booking,)), store.calls)
        self.assertEqual(self.pretend.requests, [])
        # A payment notice of hers reads the payment with the retired key.
        self.pretend.routes[('GET', '/v1/payments/' + PAYMENT)] = httpx.Response(503, json={})
        answer, store = self.run_event(event('AshaMerchant1', {'event': 'payment.captured', 'payment_id': PAYMENT, 'order_id': ORDER}),
                                       find_order=mine, order_intent={'merchant_id': 'AshaMerchant1', 'mode': 'test', 'credential_version': 'a1'})
        self.assertEqual(self.pretend.requests, [('GET', '/v1/payments/' + PAYMENT, 'rzp_test_A1')])
        self.assertEqual(answer['retry'], True)

    def alarm(self, status):
        self.pretend.requests.clear()
        self.pretend.routes[('GET', '/v1/orders/' + ORDER)] = (ok({'entity': 'order', 'id': ORDER}) if status == 200
                                                               else httpx.Response(status, json={}))
        return self.run_event(event('AshaMerchant2'), find_order=None, find_order_any_merchant={'merchant_id': 'BinaMerchant1', 'mode': 'test',
                                                                                              'provider_id': 'bina'},
                              note_payment_account_mismatch=2)

    def test_the_mix_up_alarm(self):
        answer, store = self.alarm(200)
        self.assertEqual(answer, {'processed': 1, 'retry': False, 'attention': True})
        self.assertIn(('note_payment_account_mismatch', ('AshaMerchant2', 'BinaMerchant1', 'test')), store.calls)
        self.assertEqual(store.calls[-1][0], 'finish_payment_event')
        # `attention` is set for both outcomes (`recovery.py`): the saved error code is what tells them apart.
        self.assertEqual([(o['done'], o['error']) for o in store.finished()], [(True, 'payment_account_mismatch')])
        self.assertEqual(self.pretend.requests, [('GET', '/v1/orders/' + ORDER, 'rzp_test_A2')])
        # Razorpay does not show the order in her account: kept for review, nobody marked.
        answer, store = self.alarm(404)
        self.assertEqual(answer, {'processed': 1, 'retry': False, 'attention': True})
        self.assertNotIn('note_payment_account_mismatch', store.names())
        self.assertEqual([(o['done'], o['error']) for o in store.finished()], [(True, 'payment_mismatch_unconfirmed')])
        # An outage: retried, nobody marked.
        answer, store = self.alarm(503)
        self.assertEqual(answer, {'processed': 1, 'retry': True})
        self.assertNotIn('note_payment_account_mismatch', store.names())
        self.assertEqual(store.marks(), [])
        # Recorded under its own merchant meanwhile: no request, retried until linked.
        self.pretend.requests.clear()
        answer, store = self.run_event(event('AshaMerchant2'), find_order=None,
                                       find_order_any_merchant={'merchant_id': 'acc_AshaMerchant2', 'mode': 'test'})
        self.assertEqual((answer, self.pretend.requests), ({'processed': 1, 'retry': True}, []))
        # The same merchant in the other mode is another account: the alarm's GET runs.
        answer, store = self.run_event(event('AshaMerchant2'), find_order=None,
                                       find_order_any_merchant={'merchant_id': 'AshaMerchant2', 'mode': 'live'})
        self.assertEqual(len(self.pretend.requests), 1)

    def foreign(self, payload, **answers):
        self.pretend.requests.clear()
        return self.run_event(event('AshaMerchant2', payload), **({'close_foreign_payment_event': True} | answers))

    def test_foreign_notices(self):
        # A payment with no order at all.
        self.pretend.routes[('GET', '/v1/payments/' + PAYMENT)] = ok({'entity': 'payment', 'id': PAYMENT, 'order_id': None})
        answer, store = self.foreign({'event': 'payment.captured', 'payment_id': PAYMENT})
        self.assertEqual((answer, store.names()[-1]), ({'processed': 1, 'retry': False}, 'close_foreign_payment_event'))
        self.assertNotIn('finish_payment_event', store.names())
        # An order the engine did not make, and an engine receipt whose booking is not here.
        for receipt, exists in (('her-shop-receipt-7', None), (order_receipt(self.booking, 'test'), False)):
            with self.subTest(receipt=receipt):
                self.pretend.routes[('GET', '/v1/orders/' + ORDER)] = ok({'entity': 'order', 'id': ORDER, 'receipt': receipt})
                answer, store = self.foreign({'event': 'order.paid', 'order_id': ORDER}, find_order=None, find_order_any_merchant=None,
                                             booking_exists=exists)
                self.assertEqual(answer, {'processed': 1, 'retry': False})
                self.assertEqual(store.names()[-1], 'close_foreign_payment_event')
                if exists is not None:
                    self.assertIn(('booking_exists', (self.booking,)), store.calls)
        # Every engine receipt format in either mode is ours: a lost save is retried, never closed.
        for receipt_format in recovery.RECEIPT_FORMATS:
            for mode in ('test', 'live'):
                with self.subTest(receipt_format=receipt_format, mode=mode):
                    self.pretend.routes[('GET', '/v1/orders/' + ORDER)] = ok({'entity': 'order', 'id': ORDER,
                                                                               'receipt': order_receipt(self.booking, mode, receipt_format)})
                    answer, store = self.foreign({'event': 'order.paid', 'order_id': ORDER}, find_order=None, find_order_any_merchant=None,
                                                 booking_exists=True)
                    self.assertEqual(answer, {'processed': 1, 'retry': True})
                    self.assertNotIn('close_foreign_payment_event', store.names())
                    self.assertEqual(store.calls[-1][0], 'finish_payment_event')
        # A kind the engine does not handle: closed with no request.
        answer, store = self.foreign({'event': 'invoice.paid', 'unmapped': True})
        self.assertEqual((answer, self.pretend.requests, store.names()[-1]), ({'processed': 1, 'retry': False}, [], 'close_foreign_payment_event'))
        # The database finds it is ours after all: released and retried, never left leased.
        answer, store = self.foreign({'event': 'invoice.paid', 'unmapped': True}, close_foreign_payment_event=False)
        self.assertEqual(answer, {'processed': 1, 'retry': True})
        self.assertEqual(store.names()[-1], 'finish_payment_event')

    def test_engine_receipts(self):
        intent = str(uuid4())
        for receipt_format in recovery.RECEIPT_FORMATS:
            for mode in ('test', 'live'):
                value = order_receipt(intent, mode, receipt_format)
                self.assertTrue(recovery.engine_receipt(value))
                self.assertEqual(recovery.receipt_intent(value), intent)
        for value in ('zz_' + 'a' * 32, 'bt_' + 'A' * 32, 'bt_' + 'a' * 31, None, 7, 'her-shop-receipt-7'):
            with self.subTest(value=value):
                self.assertFalse(recovery.engine_receipt(value))


def row(provider='asha', merchant='AshaMerchant2', version='a2', problem=None, mode='test'):
    return {'provider_id': provider, 'merchant_id': merchant, 'mode': mode, 'credential_version': version, 'problem': problem}


class LaneTurn(unittest.TestCase):
    """E4: the `host_keys_missing` scan and one claimed re-check."""

    def setUp(self):
        self.pretend = Pretend()
        self.host = host(self.pretend)
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})

    def scan(self, rows, *, accounts=True, rule=True):
        store = Store(active_provider_payment_accounts=rows, note_provider_payment_problem=True)
        marked = pp.scan_host_keys(store, self.host.accounts if accounts else None, self.host.webhook,
                                   mode_rule=self.host.mode_rule if rule else None)
        return marked, store.marks()

    def test_the_scan(self):
        rows = [row(), row('bina', 'BinaMerchant1', 'b1'), row('asha', 'AshaMerchant9', 'a9'), row('cara', 'CaraMerchant1', 'c1', 'credentials_refused'),
                row('asha', 'AshaMerchant1', 'a1')]
        self.assertEqual(self.scan(rows), (2, [('asha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing'),
                                               ('asha', 'AshaMerchant1', 'test', 'a1', 'host_keys_missing')]))
        self.assertEqual(self.scan([]), (0, []))
        # No host accounts at all, or no mode rule: every unmarked active account is missing.
        for options in ({'accounts': False}, {'rule': False}):
            with self.subTest(options=options):
                self.assertEqual(self.scan(rows, **options)[0], 4)
        self.assertEqual(self.pretend.requests, [])
        for broken in (None, {}, [row() | {'mode': 'other'}], [row() | {'merchant_id': None}]):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                self.scan(broken)

    def check(self, claimed, status=200, *, accounts=True):
        self.pretend.requests.clear()
        self.pretend.routes[('GET', '/v1/orders')] = (ok({'entity': 'collection', 'count': 0, 'items': []}) if status == 200
                                                      else httpx.Response(status, json={}))
        store = Store(claim_provider_payment_check=claimed, finish_provider_payment_check=True)
        answer = pp.run_provider_check_once(store, self.host.accounts if accounts else None, self.host.webhook, mode_rule=self.host.mode_rule)
        return answer, [arguments for name, arguments in store.calls if name == 'finish_provider_payment_check']

    def test_one_claimed_re_check(self):
        self.assertEqual(self.check(None), ({'processed': 0}, []))
        for problem in pp.RECHECKED:
            with self.subTest(problem=problem):
                marked = row(problem=problem)
                self.assertEqual(self.check(marked), ({'processed': 1, 'retry': False}, [('asha', 'AshaMerchant2', 'test', 'a2', True)]))
                self.assertEqual(self.pretend.requests, [('GET', '/v1/orders', 'rzp_test_A2')])
                for status in (401, 503):
                    self.assertEqual(self.check(marked, status), ({'processed': 1, 'retry': True}, [('asha', 'AshaMerchant2', 'test', 'a2', False)]))
                missing = row(merchant='AshaMerchant9', version='a9', problem=problem)
                self.assertEqual(self.check(missing), ({'processed': 1, 'retry': True}, [('asha', 'AshaMerchant9', 'test', 'a9', False)]))
                self.assertEqual(self.pretend.requests, [])
                self.assertEqual(self.check(marked, accounts=False)[1], [('asha', 'AshaMerchant2', 'test', 'a2', False)])
        for claimed in (row(problem='account_mismatch'), row(), row() | {'mode': 'other'}):
            with self.subTest(claimed=claimed), self.assertRaises(ValueError):
                self.check(claimed)

    def test_check_account(self):
        rule = self.host.mode_rule
        self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=rule), 'passed')
        self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=None), 'missing')
        self.assertEqual(pp.check_account(None, self.host.webhook, row(), mode_rule=rule), 'missing')
        self.assertEqual(pp.check_account(self.host.accounts, None, row(), mode_rule=rule), 'missing')
        self.pretend.routes[('GET', '/v1/orders')] = httpx.Response(403, json={})
        self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=rule), 'refused')
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'items': [{}, {}]})
        self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=rule), 'unavailable')


class Database:
    """The owner connection as a strict port, with her rows as the database would answer them."""

    def __init__(self, rows=None, configured=None):
        self.calls, self.rows, self.configured = [], rows if rows is not None else [], configured

    def configure(self, *arguments):
        self.calls.append(('configure', arguments))
        return self.configured

    def retire(self, provider):
        self.calls.append(('retire', (provider,)))
        return {'code': 'retired'} if any(r.get('state') in ('active', 'waiting') for r in self.rows) else {'code': 'none'}

    def state(self, provider):
        self.calls.append(('state', (provider,)))
        return deepcopy(self.rows)

    def note_problem(self, *arguments):
        self.calls.append(('note_problem', arguments))
        return True

    def finish_check(self, *arguments):
        self.calls.append(('finish_check', arguments))
        return True


def active(problem=None, merchant='AshaMerchant2', version='a2'):
    return {'merchant_id': merchant, 'mode': 'test', 'credential_version': version, 'state': 'active', 'problem': problem}


class TeamService(unittest.TestCase):
    """E5: connect, waiting, check, retire and state, each refusal changing nothing."""

    def setUp(self):
        self.pretend = Pretend()
        self.host = host(self.pretend)
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})

    def service(self, database, *, rule=True, accounts=True, webhook=True):
        return pp.ProviderPayments(database, self.host.accounts if accounts else None, self.host.webhook if webhook else None,
                                   mode_rule=self.host.mode_rule if rule else None)

    def refused(self, code, call):
        with self.assertRaises(pp.ProviderPaymentRefused) as caught:
            call()
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.message, pp.ProviderPaymentRefused.MESSAGES[code])

    def test_connect(self):
        database = Database(configured={'code': 'active'})
        answer = self.service(database).connect('asha', 'a2')
        self.assertEqual(answer, {'code': 'active', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant2', 'mode': 'test',
                                  'credential_version': 'a2', 'key_last_four': 't_A2'})
        self.assertEqual(database.calls, [('configure', ('asha', 'AshaMerchant2', 'test', 'a2'))])
        self.assertEqual(self.pretend.requests, [('GET', '/v1/orders', 'rzp_test_A2')])
        self.assertEqual(self.service(Database(configured={'code': 'rechecked'})).connect('asha', 'a2')['code'], 'rechecked')

    def test_connect_refusals_change_nothing(self):
        for code, call in (('provider_invalid', lambda s: s.connect('Asha', 'a2')), ('version_invalid', lambda s: s.connect('asha', 'a 2')),
                           ('version_invalid', lambda s: s.connect('asha', None)), ('record_missing', lambda s: s.connect('asha', 'a9')),
                           ('record_missing', lambda s: s.connect('cara', 'a2')), ('record_retired', lambda s: s.connect('asha', 'a1'))):
            with self.subTest(code=code):
                database = Database(configured={'code': 'active'})
                self.refused(code, lambda: call(self.service(database)))
                self.assertEqual(database.calls, [])
        database = Database(configured={'code': 'active'})
        self.refused('record_missing', lambda: self.service(database, accounts=False).connect('asha', 'a2'))
        self.refused('webhook_missing', lambda: self.service(database, webhook=False).connect('asha', 'a2'))
        self.refused('mode_not_allowed', lambda: self.service(database, rule=False).connect('asha', 'a2'))
        for status, code in ((401, 'credentials_refused'), (403, 'credentials_refused'), (503, 'provider_unavailable'), (404, 'provider_unavailable')):
            with self.subTest(status=status):
                self.pretend.routes[('GET', '/v1/orders')] = httpx.Response(status, json={})
                self.refused(code, lambda: self.service(database).connect('asha', 'a2'))
        self.assertEqual(database.calls, [])
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})
        for configured in (None, {'code': 'waiting'}, 'active'):
            with self.subTest(configured=configured):
                self.refused('invalid_account', lambda: self.service(Database(configured=configured)).connect('asha', 'a2'))

    def test_waiting(self):
        database = Database(configured={'code': 'waiting'})
        self.assertEqual(self.service(database).waiting('asha', 'acc_AshaMerchant7'),
                         {'code': 'waiting', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant7', 'mode': 'test'})
        self.assertEqual(database.calls, [('configure', ('asha', 'AshaMerchant7', 'test', None))])
        self.refused('merchant_invalid', lambda: self.service(database).waiting('asha', 'acc_Asha-7'))
        self.refused('mode_not_declared', lambda: self.service(database, rule=False).waiting('asha', 'AshaMerchant7'))
        self.refused('mode_not_declared', lambda: pp.ProviderPayments(database, None, None, mode_rule=pc.ModeRule('test', False, 'live'))
                     .waiting('asha', 'AshaMerchant7'))
        self.refused('invalid_account', lambda: self.service(Database(configured={'code': 'active'})).waiting('asha', 'AshaMerchant7'))
        self.assertEqual(len(database.calls), 1)

    def test_check(self):
        self.assertEqual(self.service(Database([])).check('asha'), {'code': 'none', 'provider_id': 'asha'})
        self.assertEqual(self.service(Database([{'state': 'waiting'}])).check('asha'), {'code': 'waiting', 'provider_id': 'asha'})
        cases = ((active('credentials_refused'), 200, 'passed', None, [('finish_check', ('asha', 'AshaMerchant2', 'test', 'a2', True))]),
                 (active('account_mismatch'), 200, 'passed', 'account_mismatch', []),
                 (active(), 200, 'passed', None, []),
                 (active(), 401, 'refused', 'credentials_refused', [('note_problem', ('asha', 'AshaMerchant2', 'test', 'a2', 'credentials_refused'))]),
                 (active(merchant='AshaMerchant9', version='a9'), 200, 'missing', 'host_keys_missing',
                  [('note_problem', ('asha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing'))]),
                 (active('host_keys_missing'), 401, 'refused', 'host_keys_missing', []),
                 (active(), 503, 'unavailable', None, []))
        for current, status, outcome, problem, writes in cases:
            with self.subTest(current=current, status=status):
                self.pretend.routes[('GET', '/v1/orders')] = (ok({'entity': 'collection', 'count': 0, 'items': []}) if status == 200
                                                              else httpx.Response(status, json={}))
                database = Database([current, {'state': 'retired', 'merchant_id': 'AshaMerchant1'}])
                answer = self.service(database).check('asha')
                self.assertEqual((answer['code'], answer['problem']), (outcome, problem))
                self.assertEqual(answer['credential_version'], current['credential_version'])
                self.assertEqual('key_last_four' in answer, outcome == 'passed')
                self.assertEqual(database.calls[1:], writes)
        self.refused('provider_invalid', lambda: self.service(Database([])).check('asha_ji'))

    def test_retire_and_state(self):
        self.assertEqual(self.service(Database([active()])).retire('asha'), {'code': 'retired', 'provider_id': 'asha'})
        self.assertEqual(self.service(Database([])).retire('asha'), {'code': 'none', 'provider_id': 'asha'})
        database = Database()
        database.retire = lambda provider: {'code': 'other'}
        self.refused('invalid_account', lambda: self.service(database).retire('asha'))
        self.assertEqual(self.service(Database([active()])).state('asha'), {'code': 'state', 'provider_id': 'asha', 'accounts': [active()]})
        database = Database()
        database.state = lambda provider: None
        self.refused('invalid_account', lambda: self.service(database).state('asha'))
        self.refused('provider_invalid', lambda: self.service(Database()).retire(None))

    def test_an_unknown_refusal_reads_as_invalid_account(self):
        self.assertEqual(pp.ProviderPaymentRefused('a key was printed').code, 'invalid_account')


class LocalCommand(unittest.TestCase):
    """E5: `tools.payments` shows only ids and outcomes, needs a private terminal, and its `check` refuses when this
    terminal holds no value of hers."""

    def setUp(self):
        self.pretend = Pretend()
        self.host = host(self.pretend)
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})

    def test_run_shows_only_ids_and_outcomes(self):
        service = Mock()
        service.connect.return_value = {'code': 'active', 'provider_id': 'asha', 'key_last_four': 'A2xx', 'key_secret': 'asha-key.secret-0002',
                                        'key_id': 'rzp_test_A2'}
        self.assertEqual(command.run(service, 'connect', 'asha', version='a2'), {'code': 'active', 'provider_id': 'asha', 'key_last_four': 'A2xx'})
        service.state.return_value = {'code': 'state', 'provider_id': 'asha', 'accounts': [active() | {'id': 'internal', 'key_id': 'rzp_test_A2'}]}
        self.assertEqual(command.run(service, 'state', 'asha')['accounts'], [active()])
        service.waiting.return_value = {'code': 'waiting'}
        self.assertEqual(command.run(service, 'waiting', 'asha', merchant='AshaMerchant7'), {'code': 'waiting'})
        service.waiting.assert_called_once_with('asha', 'AshaMerchant7')
        for step, options, code in (('connect', {}, 'payments_version_required'), ('waiting', {}, 'payments_merchant_required'),
                                    ('check', {'version': 'a2'}, 'payments_arguments_invalid'), ('retire', {'merchant': 'X'}, 'payments_arguments_invalid'),
                                    ('other', {}, 'payments_step_invalid')):
            with self.subTest(step=step), self.assertRaises(command.PaymentsError) as caught:
                command.run(service, step, 'asha', **options)
            self.assertEqual(str(caught.exception), code)
        for broken in (None, {'accounts': 'text'}, {'accounts': [7]}):
            with self.subTest(broken=broken), self.assertRaises(command.PaymentsError):
                command.shown(broken)
        self.assertEqual(command.value_name('asha-ji'), pc.provider_value_name('asha-ji'))

    def test_the_local_check_refuses_when_her_value_is_absent(self):
        database = Database([active()])
        local = command.local_service(database, self.host, provider_payments=pp)
        self.assertEqual(local.check('asha')['code'], 'passed')
        database = Database([active(merchant='CaraMerchant1', version='c1')])
        with self.assertRaises(pp.ProviderPaymentRefused) as caught:
            command.local_service(database, self.host, provider_payments=pp).check('cara')
        self.assertEqual(caught.exception.code, 'record_missing')
        self.assertEqual(database.calls, [])
        with self.assertRaises(pp.ProviderPaymentRefused):
            command.local_service(database, SimpleNamespace(accounts=None, webhook=None, mode_rule=None), provider_payments=pp).check('asha')
        with self.assertRaises(pp.ProviderPaymentRefused):
            command.local_service(database, self.host, provider_payments=pp).check('Asha')
        # The deployed service would mark her instead.
        database = Database([active(merchant='CaraMerchant1', version='c1')])
        self.assertEqual(pp.ProviderPayments(database, self.host.accounts, self.host.webhook, mode_rule=self.host.mode_rule).check('cara')['code'],
                         'missing')

    def test_prompts_need_a_private_terminal(self):
        with patch('sys.stdin', io.StringIO('typed')), self.assertRaises(command.PaymentsError) as caught:
            command.hidden('Value: ')
        self.assertEqual(str(caught.exception), 'payments_private_terminal_required')
        terminal = Mock()
        terminal.isatty.return_value = True
        import getpass
        with patch('sys.stdin', terminal), patch('getpass.getpass', side_effect=getpass.GetPassWarning('echo')), \
                self.assertRaises(command.PaymentsError):
            command.hidden('Value: ')
        with patch('sys.stdin', terminal), patch('getpass.getpass', return_value='kept'):
            self.assertEqual(command.hidden('Value: '), 'kept')

    def test_a_development_copy_refuses_and_prints_no_secret(self):
        environment = {pc.provider_value_name('asha'): text(document()), 'BOOKING_MIGRATION_DATABASE_URL': 'postgresql://owner:hidden-password@db.example.test/x'}
        error = io.StringIO()
        with patch('sys.stderr', error), patch('sys.stdout', io.StringIO()) as out:
            self.assertEqual(command.main(['check', '--provider', 'asha'], environment), 1)
        self.assertEqual(json.loads(error.getvalue()), {'status': 'failed', 'step': 'check', 'code': 'payments_failed'})
        self.assertEqual(out.getvalue(), '')
        for secret in ('hidden-password', 'asha-key-secret', 'webhook-secret'):
            self.assertNotIn(secret, error.getvalue())


if __name__ == '__main__':
    unittest.main()
