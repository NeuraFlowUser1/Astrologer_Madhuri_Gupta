"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `provider_payments.OwnerConnection` on a real database.

The team's owner-only steps over one psycopg connection, each call its own transaction with its own short lock and
statement limits: the owner connects, waits, checks, marks, finishes a check and retires; a login that is not the
owner is refused before any statement runs; a refusal `P0422` becomes `ProviderPaymentRefused` with the database's
own word (a mark outside the list is the database's `invalid_account`) and changes nothing; a broken connection is `StorageUnavailable`, never the database's text; a caller's own
transaction (the local command's owner guard) is used in place of the connection's. Her accounts: lane T1's
`AccountFixture` (Asha connected on `SyntheticMerchant`, Bina bookable). Needs `BOOKING_SQL_TEST_TARGET`.
Session 07 (plan chunk 07 §6.1, runbook §9 step 0): the owner's count of open practice payment work (an unprocessed
practice notice from Razorpay counts; a processed one, a real one and another provider's do not); the counted orders
and cases run end to end in `test_payment_move_to_live`.
"""
from contextlib import contextmanager
import unittest

import psycopg

from appointment_system.connection import StorageUnavailable
from appointment_system.provider_payments import OwnerConnection, ProviderPaymentRefused
from .test_sql_owed_p3_accounts import AccountFixture


class OwnerConnectionSQL(AccountFixture):
    def setUp(self):
        super().setUp()
        self.connections = []

    def tearDown(self):
        for connection in self.connections:
            connection.close()
        super().tearDown()

    def connect(self, user='postgres'):
        connection = psycopg.connect(host=self.db.native_socket(), dbname='postgres', user=user, autocommit=True)
        self.connections.append(connection)
        return connection

    def test_the_owner_waits_connects_marks_checks_and_retires(self):
        owner = OwnerConnection(self.connect())
        self.assertEqual(owner.configure('asha', 'AshaWaiting1', 'test', None)['code'], 'waiting')
        self.assertEqual(owner.configure('asha', 'AshaWaiting1', 'test', 'w1')['code'], 'active')
        self.assertEqual([(row['merchant_id'], row['state']) for row in owner.state('asha')],
                         [('AshaWaiting1', 'active'), ('AshaWaiting1', 'retired'), ('SyntheticMerchant', 'retired')],
                         'the waiting record is kept retired beside the active one, as her history')
        self.assertIs(owner.note_problem('asha', 'AshaWaiting1', 'test', 'w1', 'credentials_refused'), True)
        self.assertIs(owner.note_problem('asha', 'AshaWaiting1', 'test', 'w1', 'credentials_refused'), False, 'marked once')
        self.assertEqual(self.row('asha')['problem'], 'credentials_refused')
        self.assertIs(owner.finish_check('asha', 'AshaWaiting1', 'test', 'w1', False), True)
        self.assertEqual((self.row('asha')['problem'], self.row('asha')['check_attempts']), ('credentials_refused', 1))
        self.assertIs(owner.finish_check('asha', 'AshaWaiting1', 'test', 'w1', True), True)
        self.assertEqual((self.row('asha')['problem'], self.row('asha')['check_attempts']), (None, 0))
        self.assertIs(owner.finish_check('asha', 'AshaWaiting1', 'test', 'w1', True), False, 'nothing left to finish')
        self.assertEqual(owner.retire('asha'), {'code': 'retired'})
        self.assertEqual(owner.retire('asha'), {'code': 'none'})
        self.assertIsNone(self.row('asha'))

    def test_each_call_runs_under_its_own_short_limits(self):
        owner = OwnerConnection(self.connect())
        limits = "SELECT current_setting('lock_timeout')||' '||current_setting('statement_timeout')"
        self.assertEqual(owner._value(limits, ()), '2s 10s')
        self.assertEqual(self.connections[0].execute(limits).fetchone()[0], '0 0', 'SET LOCAL ends with the call')

    def test_a_refusal_carries_the_database_word_and_changes_nothing(self):
        owner = OwnerConnection(self.connect())
        before = self.rows('asha')
        cases = ((lambda: owner.configure('cara', 'CaraMerchant1', 'test', 'v1'), 'provider_unknown'),
                 (lambda: owner.retire('Asha'), 'invalid_account'),
                 (lambda: owner.note_problem('asha', 'SyntheticMerchant', 'test', 'fixture', 'tired'), 'invalid_account'))
        for call, word in cases:
            with self.subTest(word=word):
                with self.assertRaises(ProviderPaymentRefused) as caught:
                    call()
                self.assertEqual(caught.exception.code, word)
        self.assertEqual(self.rows('asha'), before)

    def test_the_owner_counts_the_open_practice_work(self):
        owner = OwnerConnection(self.connect())
        zero = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 0}
        self.assertEqual(owner.practice_work(), zero)
        notices = (('razorpay', 'test', None, 'evt_PracticeOpen1'), ('razorpay', 'test', 'now()', 'evt_PracticeDone1'),
                   ('razorpay', 'live', None, 'evt_RealOpen1'), ('resend', 'test', None, 'evt_MailOpen1'))
        inserted = self.connect()
        try:
            for provider, mode, processed, event in notices:
                inserted.execute('INSERT INTO appointment_system.provider_inbox(provider,account_id,environment,event_id,'
                                 'body_hash,payload,processed_at) VALUES(%s,%s,%s,%s,%s,%s::jsonb,' + (processed or 'NULL') + ')',
                                 (provider, 'SyntheticMerchant', mode, event, 'a' * 64, '{"event": "payment.captured"}'))
            self.assertEqual(owner.practice_work(), dict(zero, provider_inbox=1))
        finally:
            inserted.execute('DELETE FROM appointment_system.provider_inbox WHERE event_id = ANY(%s)',
                             ([event for *_, event in notices],))
        self.assertEqual(owner.practice_work(), zero)

    def test_a_login_that_is_not_the_owner_is_refused_before_any_statement(self):
        worker = OwnerConnection(self.connect('abs_worker'))
        before = self.rows('asha')
        for call in (lambda: worker.state('asha'), lambda: worker.retire('asha'),
                     lambda: worker.configure('asha', 'AshaMerchant2', 'test', 'v2'), worker.practice_work):
            with self.assertRaises(ProviderPaymentRefused) as caught:
                call()
            self.assertEqual(caught.exception.code, 'owner_required')
        self.assertEqual(self.rows('asha'), before)

    def test_a_broken_connection_is_storage_unavailable_with_no_database_text(self):
        connection = self.connect()
        owner = OwnerConnection(connection)
        connection.close()
        with self.assertRaises(StorageUnavailable) as caught:
            owner.state('asha')
        self.assertEqual(str(caught.exception), 'Payment account storage is temporarily unavailable.')
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)

    def test_a_callers_own_transaction_is_used_in_place_of_the_connections(self):
        connection = self.connect()
        opened = []

        @contextmanager
        def guarded():
            opened.append('guard')
            with connection.transaction():
                yield

        owner = OwnerConnection(connection, transaction=guarded)
        self.assertEqual(owner.state('bina')[0]['merchant_id'], 'SyntheticMerchantBina')
        self.assertEqual(opened, ['guard'])
        plain = OwnerConnection(connection)
        self.assertIs(plain.transaction().__class__, connection.transaction().__class__)


if __name__ == '__main__':
    unittest.main()
