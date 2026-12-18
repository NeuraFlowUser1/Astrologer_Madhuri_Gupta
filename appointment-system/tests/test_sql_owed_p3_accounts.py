"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §C): each astrologer's own payment account in the
database, all invented: the table and its guard, every writer and refusal, the marks and the re-check, the
foreign-notice helpers, the journal's registration, the installation's one account under format 3, the due row, and
the functions' grants and attributes.

Chunk 03's ledger rows P3 C1-C6 (C5's version 1/2 clause is the second pass's), against the running definitions:
the table and guard (049), `configure_provider_payment_account` (066, its body `..._body`), `retire_provider_payment_account`,
`expire_provider_unattempted_holds`, the marks, the re-check, `api_active_provider_payment_accounts`,
`api_find_order_any_merchant`, `api_booking_exists`, `api_close_foreign_payment_event`, `journal_provider_event` and
`configure_payment_account` (049), and the due view (065).
"""
import json
from uuid import uuid4

from tools.checks.sql_target import literal
from .settings_v3_cases import provider, service
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import WEB, BookingV3Fixture, booking_profile
from .sql_store import IsolatedStore

RELEASE = 'a' * 64
TABLE = 'appointment_system.provider_payment_accounts'


def names(marker):
    return {'hi': marker + ' जी', 'en': marker + ' ji'}


class AccountFixture(BookingV3Fixture, PublicReadFixture):
    """Her and Bina, both bookable on their own accounts; a worker login; helpers for their rows."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina', names=names('Bina')))
        self.document['services'].append(service('bina-first', 'bina'))
        self.use(self.document)
        self.fill('bina', booking_profile())
        self.bookable('bina')
        self.db.scalar('SELECT appointment_system.configure_worker_release(' + literal(RELEASE) + ');')
        self.worker = IsolatedStore(self.db, 'abs_worker')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def configure(self, who, merchant, version='v2', mode='test'):
        return self.db.value('SELECT appointment_system.configure_provider_payment_account(' + ','.join(
            literal(value) for value in (who, merchant, mode, version)) + ');')

    def configure_statement(self, who, merchant, version='v2', mode='test'):
        return 'SELECT appointment_system.configure_provider_payment_account(' + ','.join(literal(value) for value in (who, merchant, mode, version)) + ');'

    def retire(self, who):
        return self.db.value('SELECT appointment_system.retire_provider_payment_account(' + literal(who) + ');')

    def rows(self, who='asha'):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('merchant_id',merchant_id,'mode',mode,'version',credential_version,"
                             "'state',state,'problem',problem,'connected',connected_at IS NOT NULL,'retired',retired_at IS NOT NULL,"
                             "'checked',checked_at IS NOT NULL,'attempts',check_attempts) ORDER BY created_at,id),'[]'::jsonb) FROM " + TABLE +
                             ' WHERE provider_id=' + literal(who) + ';')

    def row(self, who='asha'):
        return self.db.value('SELECT to_jsonb(a) FROM ' + TABLE + ' a WHERE provider_id=' + literal(who) + " AND state IN ('waiting','active');")

    def mark(self, who, merchant, version, problem='credentials_refused', mode='test', role='abs_worker'):
        return self.db.scalar('SELECT appointment_system.api_note_provider_payment_problem(' + ','.join(
            literal(value) for value in (who, merchant, mode, version, problem)) + ');', role=role)

    def held_booking(self, service_id='asha-first', who='asha', start='10:00'):
        draft = self.draft(start=self.at(start), service_id=service_id, promise=self.promise(who, service_id))
        answer = self.reserve(draft)
        self.assertEqual(answer['code'], 'reserved', answer)
        return answer['booking_id']

    def state_of(self, booking):
        return self.db.value("SELECT jsonb_build_array(b.state,(SELECT count(*) FROM appointment_system.slot_claims c WHERE c.booking_id=b.id "
                             "AND c.released_at IS NULL),o.resolution) FROM appointment_system.bookings b JOIN appointment_system.payment_orders o "
                             'ON o.booking_id=b.id WHERE b.id=' + literal(booking) + ';')


class TableSQL(AccountFixture):
    """C1: the table's constraints, its foreign key, the partial unique index, one provider per merchant, the guard and the
    backup grant."""

    def insert(self, values, *, check=False):
        columns = ','.join(values)
        return self.db.sql('INSERT INTO ' + TABLE + '(' + columns + ') VALUES(' + ','.join(values.values()) + ');', check=check)

    def refused_insert(self, values, constraint):
        result = self.insert(values)
        self.assertNotEqual(result.returncode, 0, values)
        self.assertIn(constraint, result.stderr)

    def test_the_constraints(self):
        good = {'provider_id': "'asha'", 'merchant_id': "'AshaOther1'", 'mode': "'test'", 'credential_version': 'NULL',
                'state': "'retired'", 'retired_at': 'now()'}
        cases = {
            'provider_payment_accounts_merchant_id_check': {'merchant_id': "'acc_Asha'"},
            'provider_payment_accounts_mode_check': {'mode': "'Test'"},
            'provider_payment_accounts_credential_version_check': {'credential_version': "'v 1'", 'connected_at': 'now()'},
            'provider_payment_accounts_state_check': {'state': "'closed'", 'retired_at': 'NULL'},
            'provider_payment_accounts_problem_check': {'problem': "'other'", 'problem_at': 'now()'},
            'provider_payment_accounts_check_attempts_check': {'check_attempts': '-1'},
            'provider_payment_waiting_unversioned': {'state': "'waiting'", 'retired_at': 'NULL', 'credential_version': "'w1'", 'connected_at': 'now()'},
            'provider_payment_version_connected': {'credential_version': "'w1'"},
            'provider_payment_problem_active': {'problem': "'host_keys_missing'", 'problem_at': 'now()', 'next_check_at': 'now()'},
            'provider_payment_problem_time': {'problem_at': 'now()'},
            'provider_payment_recheck_due': {'next_check_at': 'now()'},
            'provider_payment_retired_time': {'retired_at': 'NULL'},
            'provider_payment_connected': {'state': "'active'", 'retired_at': 'NULL'},
            'provider_payment_accounts_provider_id_fkey': {'provider_id': "'nobody'"},
            # 076 (chunk 04 A3, plan A3, RD-78; build map 11 §3.2) renamed it: one merchant names one holder, a person or
            # the website ('*').
            'provider_payment_one_holder_per_merchant': {'merchant_id': "'SyntheticMerchantBina'"},
        }
        for constraint, change in cases.items():
            with self.subTest(constraint=constraint):
                self.refused_insert(good | change, constraint)
        # An active row with no problem must not carry a re-check time either; a problem's row needs one (and only the
        # two the worker can clear).
        active = good | {'state': "'active'", 'retired_at': 'NULL', 'credential_version': "'x1'", 'connected_at': 'now()', 'provider_id': "'asha'"}
        self.refused_insert(active | {'problem': "'credentials_refused'", 'problem_at': 'now()'}, 'provider_payment_recheck_due')
        self.refused_insert(active | {'problem': "'account_mismatch'", 'problem_at': 'now()', 'next_check_at': 'now()'}, 'provider_payment_recheck_due')
        self.assertEqual(self.insert(good).returncode, 0)

    def test_one_current_row_and_each_version_once(self):
        # Her active row exists (`bookable`): a second current row is refused, in either state.
        self.refused_insert({'provider_id': "'asha'", 'merchant_id': "'AshaOther2'", 'mode': "'test'", 'state': "'waiting'"}, 'provider_payment_current')
        self.refused_insert({'provider_id': "'asha'", 'merchant_id': "'AshaOther2'", 'mode': "'test'", 'state': "'active'", 'credential_version': "'z'",
                             'connected_at': 'now()'}, 'provider_payment_current')
        twin = {'provider_id': "'asha'", 'merchant_id': "'SyntheticMerchant'", 'mode': "'test'", 'credential_version': "'fixture'",
                'state': "'retired'", 'retired_at': 'now()', 'connected_at': 'now()'}
        self.refused_insert(twin, 'provider_payment_version_once')
        # Unversioned retired rows of one merchant may repeat (a replaced waiting row keeps no version).
        loose = {'provider_id': "'asha'", 'merchant_id': "'AshaOther3'", 'mode': "'test'", 'state': "'retired'", 'retired_at': 'now()'}
        self.assertEqual(self.insert(loose).returncode, 0)
        self.assertEqual(self.insert(loose).returncode, 0)
        # One holder per merchant whatever the mode or state (076 renamed the constraint: chunk 04 A3, build map 11 §3.2).
        self.refused_insert(loose | {'provider_id': "'bina'", 'mode': "'live'"}, 'provider_payment_one_holder_per_merchant')

    def guarded(self, assignments, message, who='asha', where=''):
        result = self.db.sql('UPDATE ' + TABLE + ' SET ' + assignments + ' WHERE provider_id=' + literal(who) + where + ';', check=False)
        self.assertNotEqual(result.returncode, 0, assignments)
        self.assertIn(message, result.stderr)

    def test_the_guard(self):
        result = self.db.sql('DELETE FROM ' + TABLE + " WHERE provider_id='asha';", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('provider payment accounts are kept', result.stderr)
        for assignment in ('id=gen_random_uuid()', "provider_id='bina'", "merchant_id='Other'", "mode='live'", "credential_version='z'",
                           'connected_at=now()', "created_at='2000-01-01'"):
            with self.subTest(assignment=assignment):
                self.guarded(assignment, 'immutable provider payment account')
        self.guarded("state='waiting',credential_version=NULL", 'immutable provider payment account')
        # The fields a writer or a mark may change do change.
        self.db.sql('UPDATE ' + TABLE + " SET problem='host_keys_missing',problem_at=now(),next_check_at=now(),check_attempts=2,checked_at=now() "
                    "WHERE provider_id='asha';")
        self.db.sql('UPDATE ' + TABLE + " SET state='retired',retired_at=now(),problem=NULL,problem_at=NULL,next_check_at=NULL WHERE provider_id='asha';")
        # A retired row never changes again, not even its check stamp.
        for assignment in ('checked_at=now()', "state='active',retired_at=NULL", 'check_attempts=0'):
            with self.subTest(retired=assignment):
                self.guarded(assignment, 'retired provider payment account')
        # A waiting row may not become active in place.
        self.assertEqual(self.configure('asha', 'AshaWaiting1', None)['code'], 'waiting')
        self.guarded("state='active'", 'provider payment account state change', where=" AND state='waiting'")

    def test_the_backup_grant_and_nothing_else(self):
        grants = self.db.value("SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_array(grantee,privilege_type)),'[]'::jsonb) FROM "
                               "information_schema.role_table_grants WHERE table_schema='appointment_system' AND "
                               "table_name='provider_payment_accounts' AND grantee<>'appointment_system_owner';")
        self.assertEqual(grants, [['appointment_system_backup_access', 'SELECT']])
        self.assertEqual(self.db.scalar("SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='" + TABLE + "'::regclass;"), 'appointment_system_owner')
        for role in (WEB, 'abs_worker', 'abs_company'):
            with self.subTest(role=role):
                result = self.db.sql('SELECT count(*) FROM ' + TABLE + ';', role=role, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('permission denied', result.stderr)


class WritersSQL(AccountFixture):
    """C2: connect, wait, re-check, retire, every refusal, the expiry of her own never-attempted holds, and the read."""

    def test_connect_retires_her_earlier_row_and_answers_its_code(self):
        self.stale()
        answer = self.configure('asha', 'AshaMerchant2', 'v2')
        self.assertEqual(answer, {'code': 'active', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant2', 'mode': 'test', 'credential_version': 'v2'})
        self.assertEqual(self.stored(), self.fresh())
        self.assertEqual([(r['merchant_id'], r['version'], r['state'], r['retired'], r['connected']) for r in self.rows()],
                         [('SyntheticMerchant', 'fixture', 'retired', True, True), ('AshaMerchant2', 'v2', 'active', False, True)])
        # A new version of the same merchant retires the old version, which keeps its label.
        self.assertEqual(self.configure('asha', 'AshaMerchant2', 'v3')['code'], 'active')
        self.assertEqual([(r['version'], r['state']) for r in self.rows()][1:], [('v2', 'retired'), ('v3', 'active')])
        # Bina is untouched.
        self.assertEqual([(r['merchant_id'], r['state']) for r in self.rows('bina')], [('SyntheticMerchantBina', 'active')])

    def test_waiting_then_connected(self):
        self.assertEqual(self.configure('asha', 'AshaWaiting1', None)['code'], 'waiting')
        self.assertEqual(self.configure('asha', 'AshaWaiting1', None)['code'], 'waiting')
        self.assertEqual([(r['merchant_id'], r['version'], r['state']) for r in self.rows()],
                         [('SyntheticMerchant', 'fixture', 'retired'), ('AshaWaiting1', None, 'waiting')])
        # A replaced waiting row is retired with no version.
        self.assertEqual(self.configure('asha', 'AshaWaiting2', None)['code'], 'waiting')
        self.assertEqual(self.configure('asha', 'AshaWaiting2', 'w1')['code'], 'active')
        self.assertEqual([(r['merchant_id'], r['version'], r['state'], r['connected']) for r in self.rows()][1:],
                         [('AshaWaiting1', None, 'retired', False), ('AshaWaiting2', None, 'retired', False), ('AshaWaiting2', 'w1', 'active', True)])

    def test_the_same_account_again_is_rechecked_in_place(self):
        for problem in ('credentials_refused', 'account_mismatch'):
            with self.subTest(problem=problem):
                # Booked first: a marked account closes her booking.
                booking = self.held_booking(start='11:00')
                if problem == 'credentials_refused':
                    self.assertEqual(self.mark('asha', 'SyntheticMerchant', 'fixture'), 't')
                else:
                    self.assertEqual(self.db.scalar("SELECT appointment_system.api_note_payment_account_mismatch('SyntheticMerchant','SyntheticMerchantBina','test');",
                                                    role='abs_worker'), '2')
                before = self.row()
                self.stale()
                self.assertEqual(self.configure('asha', 'SyntheticMerchant', 'fixture')['code'], 'rechecked')
                after = self.row()
                self.assertEqual((after['id'], after['problem'], after['problem_at'], after['next_check_at'], after['check_attempts']),
                                 (before['id'], None, None, None, 0))
                self.assertGreater(after['checked_at'], before['checked_at'])
                self.assertEqual(self.stored(), self.fresh())
                # Nothing expires on a re-check.
                self.assertEqual(self.state_of(booking), ['held', 1, None])
                self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
        self.assertEqual(len(self.rows()), 1)

    def test_retire(self):
        self.stale()
        self.assertEqual(self.retire('asha'), {'code': 'retired'})
        self.assertEqual(self.stored(), self.fresh())
        self.assertEqual([r['state'] for r in self.rows()], ['retired'])
        self.assertIsNone(self.row())
        self.assertEqual(self.retire('asha'), {'code': 'none'})
        self.assertEqual(self.retire('nobody'), {'code': 'none'})
        # Her booking closes: she has no account.
        self.assertIs(self.provider('asha')['booking'], False)
        self.assertIs(self.provider('bina')['booking'], True)

    def test_the_refusals_change_nothing(self):
        self.mark('asha', 'SyntheticMerchant', 'fixture')
        self.configure('asha', 'AshaMerchant2', 'v2')
        before = (self.rows(), self.rows('bina'))
        cases = [
            ('invalid_account', ('Asha', 'AshaMerchant3', 'v1', 'test')), ('invalid_account', ('asha', 'acc_Asha', 'v1', 'test')),
            ('invalid_account', ('asha', 'AshaMerchant3', 'v 1', 'test')), ('invalid_account', ('asha', 'AshaMerchant3', 'v1', 'TEST')),
            ('invalid_account', ('asha', 'AshaMerchant3', 'v1', None)), ('invalid_account', (None, 'AshaMerchant3', 'v1', 'test')),
            ('provider_unknown', ('nobody', 'AshaMerchant3', 'v1', 'test')),
            ('mode_not_allowed', ('asha', 'AshaMerchant3', 'v1', 'live')),
            ('merchant_taken', ('asha', 'SyntheticMerchantBina', 'v1', 'test')),
            ('version_retired', ('asha', 'SyntheticMerchant', 'fixture', 'test'))]
        for code, (who, merchant, version, mode) in cases:
            with self.subTest(code=code, who=who, merchant=merchant, version=version, mode=mode):
                self.refused('P0422', code, self.configure_statement(who, merchant, version, mode), role='postgres')
        # Retire is refused for a malformed id.
        self.refused('P0422', 'invalid_account', "SELECT appointment_system.retire_provider_payment_account('Asha');", role='postgres')
        self.assertEqual((self.rows(), self.rows('bina')), before)
        # A merchant on a retired row of another astrologer stays hers.
        self.retire('bina')
        self.refused('P0422', 'merchant_taken', self.configure_statement('asha', 'SyntheticMerchantBina', 'v9'), role='postgres')

    def test_provider_unknown_when_she_is_not_listed_or_has_no_row_or_the_document_is_older(self):
        self.document['providers'].append(provider('cara', names=names('Cara')))
        self.use(self.document, rows=False)
        self.refused('P0422', 'provider_unknown', self.configure_statement('cara', 'CaraMerchant1', 'v1'), role='postgres')
        self.forget_format_3()
        self.refused('P0422', 'provider_unknown', self.configure_statement('asha', 'AshaMerchant9', 'v1'), role='postgres')

    def test_only_the_owner_may_call_them(self):
        for statement in (self.configure_statement('asha', 'AshaMerchant2'), "SELECT appointment_system.retire_provider_payment_account('asha');",
                          "SELECT appointment_system.provider_payment_account_state('asha');"):
            for role in (WEB, 'abs_worker', 'abs_company'):
                with self.subTest(statement=statement[:60], role=role):
                    result = self.db.sql(statement, role=role, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('permission denied', result.stderr)

    def test_her_state_newest_first_with_no_key(self):
        self.configure('asha', 'AshaMerchant2', 'v2')
        state = self.db.value("SELECT appointment_system.provider_payment_account_state('asha');")
        self.assertEqual([(item['merchant_id'], item['state']) for item in state], [('AshaMerchant2', 'active'), ('SyntheticMerchant', 'retired')])
        self.assertEqual(set(state[0]), {'merchant_id', 'mode', 'credential_version', 'state', 'problem', 'problem_at', 'next_check_at',
                                         'check_attempts', 'connected_at', 'checked_at', 'retired_at'})
        self.assertEqual(self.db.value("SELECT appointment_system.provider_payment_account_state('nobody');"), [])

    def test_a_change_of_account_expires_only_her_never_attempted_holds(self):
        for change in ('connect', 'waiting', 'retire'):
            with self.subTest(change=change):
                mine, other = self.held_booking(), self.held_booking('bina-first', 'bina')
                # Her booking whose order was attempted stays.
                attempted = self.held_booking(start='11:00')
                context = self.db.scalar('SELECT context_id::text FROM appointment_system.bookings WHERE id=' + literal(attempted) + ';')
                self.assertEqual(self.db.scalar('SELECT appointment_system.start_order_creation(' + literal(context) + ',' + literal(attempted) + ');', role=WEB), 't')
                if change == 'connect':self.configure('asha', 'AshaChange1', 'c1')
                elif change == 'waiting':self.configure('asha', 'AshaChange2', None)
                else:self.retire('asha')
                self.assertEqual(self.state_of(mine), ['expired', 0, 'never_attempted_abandoned'])
                self.assertEqual(self.state_of(other), ['held', 1, None])
                self.assertEqual(self.state_of(attempted)[:2], ['held', 1])
                self.assertIsNone(self.db.scalar('SELECT active_checkout_id::text FROM appointment_system.checkout_contexts WHERE id=(SELECT context_id '
                                                  'FROM appointment_system.bookings WHERE id=' + literal(mine) + ');') or None)
                self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
                if change != 'retire':self.retire('asha')
                self.connect_account('asha', 'AshaBack' + change.capitalize())

    def test_a_hold_already_on_her_new_account_stays(self):
        booking = self.held_booking()
        order = self.db.value('SELECT jsonb_build_array(merchant_id,mode,credential_version) FROM appointment_system.payment_orders WHERE booking_id=' +
                              literal(booking) + ';')
        self.assertEqual(order, ['SyntheticMerchant', 'test', 'fixture'])
        self.assertEqual(int(self.db.scalar("SELECT appointment_system.expire_provider_unattempted_holds('asha','SyntheticMerchant','test','fixture',clock_timestamp());")), 0)
        self.assertEqual(self.state_of(booking), ['held', 1, None])
        self.assertEqual(int(self.db.scalar("SELECT appointment_system.expire_provider_unattempted_holds('bina',NULL,NULL,NULL,clock_timestamp());")), 0)
        self.assertEqual(int(self.db.scalar("SELECT appointment_system.expire_provider_unattempted_holds('asha',NULL,NULL,NULL,clock_timestamp());")), 1)


class MarksSQL(AccountFixture):
    """C3: the two marks, the re-check's claim and finish, and the payment lane's helpers."""

    def test_her_problem_marks_only_her_matching_active_unmarked_row(self):
        for role in ('abs_worker', WEB):
            with self.subTest(role=role):
                self.retire('asha');self.connect_account('asha', 'AshaRole' + ('W' if role == WEB else 'K'))
                merchant = self.accounts['asha']['merchant_id']
                for wrong in (('bina', merchant, 'fixture'), ('asha', 'SyntheticMerchantBina', 'fixture'), ('asha', merchant, 'other')):
                    self.assertEqual(self.mark(*wrong, role=role), 'f')
                self.assertEqual(self.mark('asha', merchant, 'fixture', mode='live', role=role), 'f')
                self.stale()
                self.assertEqual(self.mark('asha', merchant, 'fixture', 'host_keys_missing', role=role), 't')
                self.assertEqual(self.stored(), self.fresh())
                row = self.row()
                self.assertEqual((row['problem'], row['check_attempts']), ('host_keys_missing', 0))
                self.assertEqual(round(float(self.db.scalar("SELECT extract(epoch FROM next_check_at-problem_at)/60 FROM " + TABLE +
                                                            " WHERE provider_id='asha' AND state='active';"))), 15)
                # The first problem stays; a second mark answers false and refreshes nothing.
                self.stale()
                self.assertEqual(self.mark('asha', merchant, 'fixture', 'credentials_refused', role=role), 'f')
                self.assertEqual((self.row()['problem'], self.stored()), ('host_keys_missing', '0' * 64))
                self.assertIs(self.provider('asha')['booking'], False)
        # Waiting and retired rows are never marked.
        self.configure('asha', 'AshaWaiting1', None)
        self.assertEqual(self.mark('asha', 'AshaWaiting1', 'w'), 'f')
        self.assertEqual(self.mark('asha', 'AshaRoleW', 'fixture'), 'f')
        for problem in ('account_mismatch', 'other', None):
            with self.subTest(problem=problem):
                self.refused('P0422', 'invalid payment account mark', 'SELECT appointment_system.api_note_provider_payment_problem(' + ','.join(
                    literal(value) for value in ('bina', 'SyntheticMerchantBina', 'test', 'fixture', problem)) + ');', role='abs_worker')
        result = self.db.sql("SELECT appointment_system.api_note_provider_payment_problem('bina','SyntheticMerchantBina','test','fixture','credentials_refused');",
                             role='abs_company', check=False)
        self.assertNotEqual(result.returncode, 0)

    def test_the_mix_up_alarm_marks_both_and_never_weakens(self):
        self.document['providers'].append(provider('cara', names=names('Cara')))
        self.document['services'].append(service('cara-first', 'cara'))
        self.use(self.document);self.fill('cara', booking_profile());self.bookable('cara')
        self.assertEqual(self.mark('asha', 'SyntheticMerchant', 'fixture'), 't')
        self.stale()
        alarm = "SELECT appointment_system.api_note_payment_account_mismatch('SyntheticMerchantBina','SyntheticMerchant',%s);"
        self.assertEqual(self.db.scalar(alarm % "'live'", role='abs_worker'), '0')
        self.assertEqual(self.stored(), '0' * 64)
        self.assertEqual(self.db.scalar(alarm % "'test'", role='abs_worker'), '2')
        self.assertEqual(self.stored(), self.fresh())
        for who in ('asha', 'bina'):
            row = self.row(who)
            self.assertEqual((row['problem'], row['next_check_at'], row['check_attempts']), ('account_mismatch', None, 0))
        self.assertIsNone(self.row('cara')['problem'])
        self.assertEqual(self.db.scalar(alarm % "'test'", role='abs_worker'), '0')
        # Neither a later mark nor a passing check clears it.
        self.assertEqual(self.mark('asha', 'SyntheticMerchant', 'fixture'), 'f')
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_finish_provider_payment_check('asha','SyntheticMerchant','test','fixture',true);",
                                        role='abs_worker'), 'f')
        self.assertEqual(self.row()['problem'], 'account_mismatch')
        for arguments in (("'acc_X'", "'Y'", "'test'"), ("'X'", 'NULL', "'test'"), ("'X'", "'Y'", "'TEST'")):
            with self.subTest(arguments=arguments):
                self.refused('P0422', 'invalid payment account mark', 'SELECT appointment_system.api_note_payment_account_mismatch(' + ','.join(arguments) + ');',
                             role='abs_worker')
        result = self.db.sql(alarm % "'test'", role=WEB, check=False)
        self.assertNotEqual(result.returncode, 0)

    def claim(self):
        return self.db.value('SELECT appointment_system.api_claim_provider_payment_check();', role='abs_worker')

    def due(self, who, minutes):
        self.db.sql('UPDATE ' + TABLE + " SET next_check_at=clock_timestamp()+interval '" + str(minutes) + " minutes' WHERE provider_id=" + literal(who) +
                    " AND state='active';")

    def test_the_re_check_claim_and_its_back_off(self):
        self.assertIsNone(self.claim())
        self.mark('asha', 'SyntheticMerchant', 'fixture');self.mark('bina', 'SyntheticMerchantBina', 'fixture', 'host_keys_missing')
        self.assertIsNone(self.claim())
        self.due('asha', -1);self.due('bina', -2)
        first = self.claim()
        self.assertEqual(first, {'provider_id': 'bina', 'merchant_id': 'SyntheticMerchantBina', 'mode': 'test', 'credential_version': 'fixture',
                                 'problem': 'host_keys_missing', 'check_attempts': 0})
        self.assertEqual(round(float(self.db.scalar("SELECT extract(epoch FROM next_check_at-clock_timestamp())/60 FROM " + TABLE +
                                                    " WHERE provider_id='bina' AND state='active';"))), 10)
        self.assertEqual(self.claim()['provider_id'], 'asha')
        self.assertIsNone(self.claim())
        # Failed: 15 minutes, 1 hour, 6 hours, then a day each time.
        for attempts, minutes in ((1, 15), (2, 60), (3, 360), (4, 1440), (5, 1440)):
            with self.subTest(attempts=attempts):
                self.assertEqual(self.db.scalar("SELECT appointment_system.api_finish_provider_payment_check('asha','SyntheticMerchant','test','fixture',false);",
                                                role='abs_worker'), 't')
                row = self.row()
                self.assertEqual((row['check_attempts'], row['problem']), (attempts, 'credentials_refused'))
                self.assertEqual(round(float(self.db.scalar("SELECT extract(epoch FROM next_check_at-checked_at)/60 FROM " + TABLE +
                                                            " WHERE provider_id='asha' AND state='active';"))), minutes)
        self.stale()
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_finish_provider_payment_check('asha','SyntheticMerchant','test','fixture',true);",
                                        role='abs_worker'), 't')
        row = self.row()
        self.assertEqual((row['problem'], row['problem_at'], row['next_check_at'], row['check_attempts']), (None, None, None, 0))
        self.assertEqual(self.stored(), self.fresh())
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_finish_provider_payment_check('asha','SyntheticMerchant','test','fixture',true);",
                                        role='abs_worker'), 'f')
        self.refused('P0422', 'invalid payment account check',
                     "SELECT appointment_system.api_finish_provider_payment_check('asha','SyntheticMerchant','test','fixture',NULL);", role='abs_worker')

    def test_only_an_online_astrologer_s_row_is_claimed(self):
        """Archived, paid directly, or the whole site paid directly: her due row is not claimed; back online, it is."""
        self.mark('asha', 'SyntheticMerchant', 'fixture');self.due('asha', -1)
        archived, direct, site = (json.loads(json.dumps(self.document)) for _ in range(3))
        archived['providers'][0]['status'] = 'archived'
        direct['providers'][0]['payment']['online'] = False
        site['site']['online_payment'] = False
        for label, document in (('archived', archived), ('her route direct', direct), ('the site direct', site)):
            with self.subTest(case=label):
                self.use(document)
                self.assertEqual(self.db.scalar("SELECT appointment_system.provider_payment_route_online('asha');"), 'f')
                self.assertIsNone(self.claim())
        self.use(self.document)
        self.assertEqual(self.db.scalar("SELECT appointment_system.provider_payment_route_online('asha');"), 't')
        self.assertEqual(self.db.scalar("SELECT appointment_system.provider_payment_route_online('nobody');"), 'f')
        self.assertEqual(self.claim()['provider_id'], 'asha')

    def test_the_lane_s_helpers(self):
        # Booked first: a marked account closes her booking.
        booking = self.held_booking('bina-first', 'bina')
        self.mark('bina', 'SyntheticMerchantBina', 'fixture')
        self.configure('asha', 'AshaWaiting1', None)
        self.assertEqual(self.db.value('SELECT appointment_system.api_active_provider_payment_accounts();', role='abs_worker'),
                         [{'provider_id': 'bina', 'merchant_id': 'SyntheticMerchantBina', 'mode': 'test', 'credential_version': 'fixture',
                           'problem': 'credentials_refused'}])
        self.retire('asha');self.connect_account('asha', 'AshaAgain1')
        self.assertEqual([item['provider_id'] for item in self.db.value('SELECT appointment_system.api_active_provider_payment_accounts();', role='abs_worker')],
                         ['asha', 'bina'])
        # The website order under any merchant, with whose booking it is.
        context = self.db.scalar('SELECT context_id::text FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        pair = literal(context) + ',' + literal(booking)
        self.assertEqual(self.db.scalar('SELECT appointment_system.start_order_creation(' + pair + ');', role=WEB), 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.record_order_creation(' + pair + ",'SyntheticMerchantBina','test','fixture','order_BinaFirst');",
                                        role=WEB), 'ready')
        self.assertEqual(self.db.value("SELECT appointment_system.api_find_order_any_merchant('order_BinaFirst');", role='abs_worker'),
                         {'merchant_id': 'SyntheticMerchantBina', 'mode': 'test', 'provider_id': 'bina'})
        self.assertIsNone(self.db.value("SELECT appointment_system.api_find_order_any_merchant('order_Unknown');", role='abs_worker'))
        self.assertEqual(self.db.scalar('SELECT appointment_system.api_booking_exists(' + literal(booking) + ');', role='abs_worker'), 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.api_booking_exists(' + literal(str(uuid4())) + ');', role='abs_worker'), 'f')
        self.assertEqual(self.db.scalar('SELECT appointment_system.api_booking_exists(NULL);', role='abs_worker'), 'f')
        for statement in ("SELECT appointment_system.api_find_order_any_merchant('order_BinaFirst');", 'SELECT appointment_system.api_booking_exists(NULL);',
                          'SELECT appointment_system.api_active_provider_payment_accounts();', 'SELECT appointment_system.api_claim_provider_payment_check();'):
            with self.subTest(statement=statement[:50]):
                result = self.db.sql(statement, role=WEB, check=False)
                self.assertNotEqual(result.returncode, 0)


class ForeignNoticeSQL(AccountFixture):
    """C3 (`api_close_foreign_payment_event`) and C4 (`journal_provider_event`)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_journal','journal');")

    def setUp(self):
        super().setUp()
        self.db.sql('TRUNCATE appointment_system.provider_inbox;')

    def inbox(self, event, payload, *, merchant='SyntheticMerchant', lease=True, expired=False):
        token = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.provider_inbox(provider,account_id,environment,event_id,body_hash,payload,journal_envelope,'
                    "lease_token,lease_expires_at) VALUES('razorpay'," + literal(merchant) + ",'test'," + literal(event) + ",'" + 'e' * 64 + "'," +
                    literal(payload) + '::jsonb,' + literal({'version': 1, 'bytes': 10, 'sha256': 'e' * 64, 'chunks': [{}]}) + '::jsonb,' + (literal(token) if lease else 'NULL') + ',' +
                    ("clock_timestamp()-interval '1 minute'" if expired else "clock_timestamp()+interval '5 minutes'") + ');')
        return token

    def close(self, event, token, merchant='SyntheticMerchant'):
        return self.db.scalar('SELECT appointment_system.api_close_foreign_payment_event(' + literal(merchant) + ",'test'," + literal(event) + ',' +
                              literal(token) + ');', role='abs_worker')

    def saved(self, event):
        return self.db.value("SELECT jsonb_build_object('payload',payload,'envelope',journal_envelope,'lease',lease_token,'processed',processed_at IS NOT NULL,"
                             "'code',last_error_code,'hash',body_hash) FROM appointment_system.provider_inbox WHERE event_id=" + literal(event) + ';')

    def test_a_foreign_notice_is_closed_with_its_body_erased(self):
        token = self.inbox('evt_Foreign1', {'event': 'payment.captured', 'order_id': 'order_Elsewhere', 'payment_id': 'pay_Elsewhere',
                                            'customer': 'Synthetic Stranger'})
        self.assertEqual(self.close('evt_Foreign1', str(uuid4())), 'f')
        self.assertEqual(self.close('evt_Foreign1', token, 'OtherMerchant'), 'f')
        self.assertEqual(self.close('evt_Foreign1', token), 't')
        self.assertEqual(self.saved('evt_Foreign1'), {'payload': {'event': 'payment.captured'}, 'envelope': None, 'lease': None, 'processed': True,
                                                      'code': 'foreign_order', 'hash': 'e' * 64})
        self.assertEqual(self.close('evt_Foreign1', token), 'f')
        expired = self.inbox('evt_Foreign2', {'event': 'payment.captured'}, expired=True)
        self.assertEqual(self.close('evt_Foreign2', expired), 'f')
        self.assertFalse(self.saved('evt_Foreign2')['processed'])

    def test_never_a_notice_about_our_own_order_or_payment(self):
        booking = self.held_booking()
        context = self.db.scalar('SELECT context_id::text FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        pair = literal(context) + ',' + literal(booking)
        self.db.scalar('SELECT appointment_system.start_order_creation(' + pair + ');', role=WEB)
        self.db.scalar('SELECT appointment_system.record_order_creation(' + pair + ",'SyntheticMerchant','test','fixture','order_Ours1');", role=WEB)
        ours = self.inbox('evt_Ours1', {'event': 'order.paid', 'order_id': 'order_Ours1'}, merchant='OtherMerchant')
        self.assertEqual(self.close('evt_Ours1', ours, 'OtherMerchant'), 'f')
        self.assertEqual(self.saved('evt_Ours1')['payload'], {'event': 'order.paid', 'order_id': 'order_Ours1'})
        self.db.scalar('SELECT appointment_system.observe_payment(' + pair + ",'SyntheticMerchant','test','fixture','pay_Ours1','order_Ours1','" + 'a' * 64 +
                       "','authorized',60000,'INR',0,true);", role=WEB)
        paid = self.inbox('evt_Ours2', {'event': 'payment.failed', 'payment_id': 'pay_Ours1'})
        self.assertEqual(self.close('evt_Ours2', paid), 'f')
        self.assertFalse(self.saved('evt_Ours2')['processed'])

    def journal(self, merchant, event, payload, digest='f' * 64, mode='test'):
        envelope = {'version': 1, 'bytes': 10, 'sha256': digest, 'chunks': [{}]}
        return self.db.sql('SELECT appointment_system.journal_provider_event(' + ','.join(
            [literal('razorpay'), literal(merchant), literal(mode), literal(event), literal(digest), literal(payload) + '::jsonb',
             literal(envelope) + '::jsonb']) + ');', role='abs_journal', check=False)

    def test_the_journal_accepts_a_merchant_on_any_of_her_rows(self):
        self.configure('asha', 'AshaWaiting1', None)
        self.retire('asha')
        for merchant in ('SyntheticMerchant', 'AshaWaiting1', 'SyntheticMerchantBina'):
            with self.subTest(merchant=merchant):
                result = self.journal(merchant, 'evt_' + merchant, {'event': 'refund.processed'})
                self.assertEqual((result.returncode, result.stdout.strip()), (0, 'f' * 64), result.stderr)
        for merchant, mode in (('StrangerMerchant', 'test'), ('SyntheticMerchant', 'live')):
            with self.subTest(refused=merchant, mode=mode):
                result = self.journal(merchant, 'evt_Refused', {'event': 'refund.processed'}, mode=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('provider account not registered', result.stderr)

    def test_a_repeat_of_a_closed_foreign_notice_answers_its_hash(self):
        result = self.journal('SyntheticMerchant', 'evt_Foreign3', {'event': 'payment.captured', 'order_id': 'order_Elsewhere'})
        self.assertEqual(result.returncode, 0, result.stderr)
        token = str(uuid4())
        self.db.sql("UPDATE appointment_system.provider_inbox SET lease_token=" + literal(token) + ",lease_expires_at=clock_timestamp()+interval '5 minutes' "
                    "WHERE event_id='evt_Foreign3';")
        self.assertEqual(self.close('evt_Foreign3', token), 't')
        again = self.journal('SyntheticMerchant', 'evt_Foreign3', {'event': 'payment.captured', 'order_id': 'order_Elsewhere'})
        self.assertEqual((again.returncode, again.stdout.strip()), (0, 'f' * 64))
        other = self.journal('SyntheticMerchant', 'evt_Foreign3', {'event': 'payment.captured', 'order_id': 'order_Elsewhere'}, digest='d' * 64)
        self.assertEqual((other.returncode, other.stdout.strip()), (0, ''))


class InstallationAccountSQL(AccountFixture):
    """C5 (format 3): the installation's one account is gone with versions 1 and 2; the due row."""

    def test_the_installation_s_account_is_refused_under_format_3(self):
        before = self.db.value("SELECT jsonb_build_array(merchant_id,payment_mode,credential_version) FROM appointment_system.intake_settings;")
        # 073 drops `configure_payment_account` (the installation's one account was version 1's; before 073 it refused a
        # format 3 site with P0422): the call is refused as a missing function, for every login (`test_sql_v12_retired`).
        self.refused('42883', 'function appointment_system.configure_payment_account(unknown, unknown, unknown) does not exist',
                     "SELECT appointment_system.configure_payment_account('InstallMerchant1','test','i1');", role='postgres')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE proname='configure_payment_account' "
                                        "AND pronamespace='appointment_system'::regnamespace;"), '0')
        self.assertEqual(self.db.value("SELECT jsonb_build_array(merchant_id,payment_mode,credential_version) FROM appointment_system.intake_settings;"), before)

    def due_row(self):
        return self.db.value("SELECT coalesce(jsonb_agg(floor(extract(epoch FROM due)*1000)::bigint),'[]'::jsonb) FROM appointment_system.recovery_due_work "
                             "WHERE lane='payment' AND resource='order' AND due IS NOT NULL;")

    def test_the_due_row_follows_her_marked_account_while_she_is_online(self):
        self.db.sql('TRUNCATE appointment_system.provider_inbox;')
        baseline = self.due_row()
        self.mark('asha', 'SyntheticMerchant', 'fixture')
        expected = int(self.db.scalar("SELECT floor(extract(epoch FROM next_check_at)*1000)::bigint FROM " + TABLE + " WHERE provider_id='asha' AND state='active';"))
        self.assertIn(expected, self.due_row())
        archived = json.loads(json.dumps(self.document))
        archived['providers'][0]['status'] = 'archived'
        self.use(archived)
        self.assertEqual(self.due_row(), baseline)
        self.use(self.document)
        self.assertIn(expected, self.due_row())
        # The mix-up alarm has no re-check and wakes nothing.
        self.db.scalar("SELECT appointment_system.api_note_payment_account_mismatch('SyntheticMerchant','SyntheticMerchantBina','test');", role='abs_worker')
        self.assertEqual(self.due_row(), baseline)


SIGNATURES = {
    'configure_provider_payment_account(text,text,text,text)': ('v', False, []),
    'retire_provider_payment_account(text)': ('v', False, []),
    'provider_payment_account_state(text)': ('s', False, []),
    'expire_provider_unattempted_holds(text,text,text,text,timestamp with time zone)': ('v', False, []),
    'provider_payment_route_online(text)': ('s', False, []),
    'entry_note_provider_payment_problem(text,text,text,text,text)': ('v', True, []),
    'api_note_provider_payment_problem(text,text,text,text,text)': ('v', True, ['appointment_system_web_access', 'appointment_system_worker_access']),
    'entry_note_payment_account_mismatch(text,text,text)': ('v', True, []),
    'api_note_payment_account_mismatch(text,text,text)': ('v', True, ['appointment_system_worker_access']),
    'api_claim_provider_payment_check()': ('v', True, ['appointment_system_worker_access']),
    'entry_finish_provider_payment_check(text,text,text,text,boolean)': ('v', True, []),
    'api_finish_provider_payment_check(text,text,text,text,boolean)': ('v', True, ['appointment_system_worker_access']),
    'api_active_provider_payment_accounts()': ('v', True, ['appointment_system_worker_access']),
    'api_find_order_any_merchant(text)': ('v', True, ['appointment_system_worker_access']),
    'api_booking_exists(uuid)': ('v', True, ['appointment_system_worker_access']),
    'entry_close_foreign_payment_event(text,text,text,uuid)': ('v', True, []),
    'api_close_foreign_payment_event(text,text,text,uuid)': ('v', True, ['appointment_system_worker_access']),
    'protect_provider_payment_account()': ('v', False, []),
}


class AttributesSQL(AccountFixture):
    """C6: owner, grants, `SECURITY DEFINER`, `search_path` and volatility of every function 049 adds."""

    def test_each_function(self):
        for signature, (volatility, definer, grantees) in SIGNATURES.items():
            with self.subTest(function=signature):
                facts = self.db.value("SELECT jsonb_build_object('volatility',p.provolatile,'definer',p.prosecdef,'owner',pg_get_userbyid(p.proowner),"
                                      "'public',has_function_privilege('public',p.oid,'EXECUTE'),'config',p.proconfig,'grantees',(SELECT coalesce(jsonb_agg("
                                      "DISTINCT pg_get_userbyid(a.grantee) ORDER BY pg_get_userbyid(a.grantee)),'[]'::jsonb) FROM aclexplode(p.proacl) a "
                                      "WHERE a.privilege_type='EXECUTE' AND a.grantee<>p.proowner)) FROM pg_proc p WHERE p.oid="
                                      "'appointment_system." + signature + "'::regprocedure;")
                self.assertEqual((facts['volatility'], facts['definer'], facts['owner'], facts['public']), (volatility, definer, 'appointment_system_owner', False))
                self.assertEqual(facts['grantees'], grantees)
                self.assertEqual(facts['config'], ['search_path=pg_catalog, appointment_system, pg_temp'])
