"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `provider_payments.py`'s scan when a mark is not taken.

What lane T1's `test_owed_p3_payment_lane` leaves: a scan whose mark the database does not take (the row was marked
or changed meanwhile) is not counted. The owner connection runs against the database in
`test_sql_cover_provider_payments`. The fail-closed check (build map section 15, T4-2): an adapter whose check answers
anything but an exact True (a stand-in here; `Razorpay.check` itself answers True or raises) never passes a record and
never binds one. Session 07 (plan chunk 07 §6.1): `ready_for_live` and a real record's `connect` refuse while practice
payment work is open, naming it; an unreadable count is never `ready`.
"""
import unittest
from unittest import mock

from appointment_system import provider_payments as pp
from appointment_system.razorpay import Razorpay
from .test_owed_p3_payment_lane import Database, Pretend, Store, host, ok


def row(provider='asha', merchant='AshaMerchant2', version='a2', problem=None):
    return {'provider_id': provider, 'merchant_id': merchant, 'mode': 'test', 'credential_version': version, 'problem': problem}


class Scan(unittest.TestCase):
    def test_a_mark_the_database_does_not_take_is_not_counted(self):
        built = host(Pretend())
        rows = [row(merchant='AshaMerchant9', version='a9'), row('cara', 'CaraMerchant1', 'c1')]
        for answer, counted in ((False, 0), (None, 0), ({'code': 'marked'}, 0), (True, 2)):
            with self.subTest(answer=answer):
                store = Store(active_provider_payment_accounts=rows, note_provider_payment_problem=answer)
                self.assertEqual(pp.scan_host_keys(store, built.accounts, built.webhook, mode_rule=built.mode_rule), counted)
                self.assertEqual(store.marks(), [('asha', 'AshaMerchant9', 'test', 'a9', 'host_keys_missing'),
                                                 ('cara', 'CaraMerchant1', 'test', 'c1', 'host_keys_missing')])


class FailClosed(unittest.TestCase):
    def setUp(self):
        self.pretend = Pretend()
        self.host = host(self.pretend)
        self.pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})

    def test_a_check_answering_anything_but_true_is_never_a_pass(self):
        rule = self.host.mode_rule
        self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=rule), 'passed')
        for answer in (None, False, 1, 'true', {'entity': 'collection'}):
            with self.subTest(answer=answer), mock.patch.object(Razorpay, 'check', return_value=answer) as check:
                self.assertEqual(pp.check_account(self.host.accounts, self.host.webhook, row(), mode_rule=rule), 'unavailable')
                check.assert_called_once_with()

    def test_a_check_answering_anything_but_true_never_binds_her_record(self):
        for answer in (None, False, 1, 'true'):
            database = Database(configured={'code': 'active'})
            service = pp.ProviderPayments(database, self.host.accounts, self.host.webhook, mode_rule=self.host.mode_rule)
            with self.subTest(answer=answer), mock.patch.object(Razorpay, 'check', return_value=answer), \
                    self.assertRaises(pp.ProviderPaymentRefused) as caught:
                service.connect('asha', 'a2')
            self.assertEqual(caught.exception.code, 'provider_unavailable')
            self.assertEqual(database.calls, [], 'nothing is configured')


class PracticeDatabase:
    """The owner connection's port with the open practice work as the database would count it."""

    def __init__(self, counts, configured=None):
        self.counts, self.configured, self.calls = counts, configured, []

    def practice_work(self):
        self.calls.append(('practice_work', ()))
        return self.counts

    def configure(self, *arguments):
        self.calls.append(('configure', arguments))
        return self.configured


ZERO = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 0}


class ReadyForLive(unittest.TestCase):
    """Session 07 (plan chunk 07 §6.1, runbook §9 step 0): the move to real money refuses while practice work is open."""

    def service(self, counts):
        database = PracticeDatabase(counts)
        return database, pp.ProviderPayments(database, None, None, mode_rule=None)

    def test_ready_only_when_no_practice_work_is_open(self):
        database, service = self.service(dict(ZERO))
        self.assertEqual(service.ready_for_live(), {'code': 'ready', 'practice_work': ZERO})
        self.assertEqual(database.calls, [('practice_work', ())])

    def test_open_practice_work_is_refused_and_named_in_one_sentence(self):
        cases = (({'payment_orders': 1, 'payment_cases': 0, 'provider_inbox': 1},
                  '1 unfinished practice payment, 1 unread practice notice from Razorpay'),
                 ({'payment_orders': 2, 'payment_cases': 1, 'provider_inbox': 0},
                  '2 unfinished practice payments, 1 open practice payment case'),
                 ({'payment_orders': 0, 'payment_cases': 3, 'provider_inbox': 4},
                  '3 open practice payment cases, 4 unread practice notices from Razorpay'))
        for counts, named in cases:
            with self.subTest(counts=counts):
                _, service = self.service(dict(counts))
                with self.assertRaises(pp.PracticeWorkOpen) as caught:
                    service.ready_for_live()
                refusal = caught.exception
                self.assertIsInstance(refusal, pp.ProviderPaymentRefused)
                self.assertEqual((refusal.code, refusal.counts), ('practice_work_open', counts))
                self.assertEqual(refusal.message, 'Practice payment work is still open (' + named + '): let the payment '
                                 'lane finish it, or reset the database, before moving to real money.')
                self.assertEqual(refusal.message.count('.'), 1, 'one sentence')

    def test_an_answer_that_is_not_three_whole_counts_is_never_ready(self):
        for answer in (None, [], 'ready', {'payment_orders': 0, 'payment_cases': 0},
                       dict(ZERO, provider_inbox=-1), dict(ZERO, payment_cases=True), dict(ZERO, payment_orders=0.0),
                       dict(ZERO, payment_orders='0'), dict(ZERO, extra=0)):
            with self.subTest(answer=answer):
                _, service = self.service(answer)
                with self.assertRaises(pp.ProviderPaymentRefused) as caught:
                    service.ready_for_live()
                self.assertNotIsInstance(caught.exception, pp.PracticeWorkOpen)
                self.assertEqual(caught.exception.code, 'practice_work_unknown')
                self.assertEqual(caught.exception.message, pp.ProviderPaymentRefused.MESSAGES['practice_work_unknown'])

    def test_the_fixed_words_of_the_open_work_stand_alone(self):
        self.assertEqual(pp.ProviderPaymentRefused('practice_work_open').message,
                         pp.ProviderPaymentRefused.MESSAGES['practice_work_open'])


class LiveConnect(unittest.TestCase):
    """`connect` of a real (`live`) record runs the same check after the mode rule and before Razorpay is asked."""

    def setUp(self):
        self.adapter = mock.Mock()
        self.adapter.check.return_value = True
        self.accounts = mock.Mock()
        self.accounts.pinned.return_value = self.adapter
        patches = (mock.patch.object(pp.ProviderPayments, '_has_webhook', return_value=True),
                   mock.patch.object(pp, 'usable', return_value=True),
                   mock.patch.object(pp, '_key_last_four', return_value='e_A1'))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def connect(self, mode, counts):
        self.accounts.records.return_value = [('asha', 'AshaMerchant2', mode, 'l1', 'active')]
        database = PracticeDatabase(counts, configured={'code': 'active'})
        service = pp.ProviderPayments(database, self.accounts, object(), mode_rule=object())
        return database, service

    def test_a_real_record_is_refused_while_practice_work_is_open_and_razorpay_is_not_asked(self):
        counts = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 2}
        database, service = self.connect('live', counts)
        with self.assertRaises(pp.PracticeWorkOpen) as caught:
            service.connect('asha', 'l1')
        self.assertEqual(caught.exception.counts, counts)
        self.assertEqual(database.calls, [('practice_work', ())], 'nothing is configured')
        self.adapter.check.assert_not_called()
        self.accounts.pinned.assert_not_called()

    def test_a_real_record_is_connected_once_no_practice_work_is_left(self):
        database, service = self.connect('live', dict(ZERO))
        self.assertEqual(service.connect('asha', 'l1'), {'code': 'active', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant2',
                                                          'mode': 'live', 'credential_version': 'l1', 'key_last_four': 'e_A1'})
        self.assertEqual(database.calls, [('practice_work', ()), ('configure', ('asha', 'AshaMerchant2', 'live', 'l1'))])
        self.adapter.check.assert_called_once_with()

    def test_a_practice_record_never_reads_the_practice_work(self):
        database, service = self.connect('test', {'payment_orders': 5, 'payment_cases': 5, 'provider_inbox': 5})
        self.assertEqual(service.connect('asha', 'l1')['code'], 'active')
        self.assertEqual(database.calls, [('configure', ('asha', 'AshaMerchant2', 'test', 'l1'))])


if __name__ == '__main__':
    unittest.main()
