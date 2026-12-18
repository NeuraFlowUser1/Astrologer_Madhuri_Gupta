"""Chunk 04, A3 (RD-90; plan `chunk-04-every-websites-needs.md` §4 A3, build map 11 §3.2 and §8): one payment account for
several people of a website, on a real database, all invented.

The website's account is a `provider_payment_accounts` row without a provider (076: `holder` '*'). Every account
function that takes a person's id takes `*` for it (078): connect, waiting, retire, her state, the marks, the re-check's
claim and finish, the worker's list; one merchant names one person or the website, never both; the checkout uses the
account that serves her (`payment.account`: `own`, the default, or `website`) and the host's ready list names the
website's account `*`; the payment re-check finds a marked website account while a listed person it serves is paid
online (078 `provider_payment_route_online(NULL)`); the plug lists it with `provider_id: null`.
"""
import json

from tools.checks.sql_target import literal
from .sql_settings_v3 import ACCOUNT, WEB
from .test_sql_owed_p3_accounts import TABLE, AccountFixture

WEBSITE = 'WebsiteMerchant1'
SHARED = ACCOUNT | {'merchant_id': WEBSITE}


class WebsiteFixture(AccountFixture):
    """Asha and Bina both on the website's account (their own accounts retired), which is connected and active."""

    def setUp(self):
        super().setUp()
        for entry in self.document['providers']:
            entry['payment'] = dict(entry['payment'], account='website')
        self.use(self.document)
        for who in ('asha', 'bina'):
            self.retire(who)
        self.connect_website()

    def connect_website(self, merchant=WEBSITE, version='fixture'):
        answer = self.configure('*', merchant, version)
        self.assertIn(answer['code'], ('active', 'rechecked'), answer)
        return answer

    def ready(self):
        """The host's ready list as `payment_readiness.ready_accounts` builds it: the website's record under `*`."""
        return [{'provider_id': '*'} | SHARED]

    def website_row(self):
        return self.db.value('SELECT to_jsonb(a) FROM ' + TABLE + " a WHERE holder='*' AND state IN ('waiting','active');")

    def pay(self, booking, context, order, payment):
        pair = literal(context) + ',' + literal(booking)
        self.assertEqual(self.db.scalar('SELECT appointment_system.start_order_creation(' + pair + ');', role=WEB), 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.record_order_creation(' + pair + ',' + literal(WEBSITE) +
                                        ",'test','fixture'," + literal(order) + ');', role=WEB), 'ready')
        return self.db.scalar('SELECT appointment_system.observe_payment(' + pair + ',' + literal(WEBSITE) + ",'test','fixture'," +
                              literal(payment) + ',' + literal(order) + ",'" + 'a' * 64 + "','captured',60000,'INR',0,true);", role=WEB)


class WebsiteRowSQL(WebsiteFixture):
    def test_it_is_a_row_without_a_provider_held_by_star(self):
        row = self.website_row()
        self.assertEqual((row['provider_id'], row['holder'], row['merchant_id'], row['state']), (None, '*', WEBSITE, 'active'))
        state = self.db.value("SELECT appointment_system.provider_payment_account_state('*');")
        self.assertEqual([(item['merchant_id'], item['state']) for item in state], [(WEBSITE, 'active')])
        self.assertEqual(self.db.value("SELECT appointment_system.provider_payment_account_state('asha');")[0]['state'], 'retired')
        self.assertEqual(self.db.value('SELECT appointment_system.api_active_provider_payment_accounts();', role='abs_worker'),
                         [{'provider_id': '*', 'merchant_id': WEBSITE, 'mode': 'test', 'credential_version': 'fixture', 'problem': None}])

    def test_waiting_then_connected_then_retired(self):
        self.assertEqual(self.retire('*'), {'code': 'retired'})
        self.assertEqual(self.retire('*'), {'code': 'none'})
        self.assertEqual(self.configure('*', 'WebsiteWaiting1', None)['code'], 'waiting')
        self.assertEqual(self.configure('*', 'WebsiteWaiting1', None)['code'], 'waiting')
        answer = self.configure('*', 'WebsiteWaiting1', 'v2')
        self.assertEqual((answer['code'], answer['provider_id']), ('active', '*'))
        self.assertEqual(self.configure('*', 'WebsiteWaiting1', 'v2')['code'], 'rechecked')
        self.refused('P0422', 'version_retired', self.configure_statement('*', WEBSITE, 'fixture'), role='postgres')

    def test_one_merchant_names_one_holder(self):
        self.refused('P0422', 'merchant_taken', self.configure_statement('asha', WEBSITE, 'v9'), role='postgres')
        self.refused('P0422', 'merchant_taken', self.configure_statement('*', 'SyntheticMerchantBina', 'v9'), role='postgres')
        # The table refuses it too (076's exclusion on `holder`).
        result = self.db.sql('INSERT INTO ' + TABLE + "(provider_id,merchant_id,mode,credential_version,state,connected_at,retired_at) VALUES"
                             "('asha'," + literal(WEBSITE) + ",'test','other','retired',now(),now());", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('provider_payment_one_holder_per_merchant', result.stderr)

    def test_the_star_alone_is_accepted_beside_the_ids(self):
        for value in ('**', ' *', 'Website', '', None):
            with self.subTest(value=value):
                self.refused('P0422', 'invalid_account', self.configure_statement(value, 'OtherMerchant1', 'v1'), role='postgres')
                if value is not None:
                    self.refused('P0422', 'invalid_account', 'SELECT appointment_system.retire_provider_payment_account(' + literal(value) +
                                 ');', role='postgres')
        # The website's account needs no person, listed or not.
        self.assertEqual(self.configure('*', 'OtherMerchant1', 'v1')['code'], 'active')


class WebsiteCheckoutSQL(WebsiteFixture):
    def test_two_people_on_it_take_online_bookings_on_its_merchant(self):
        orders = {}
        for who, service_id, start, order, payment in (('asha', 'asha-first', '10:00', 'order_WebA', 'pay_WebA'),
                                                       ('bina', 'bina-first', '10:30', 'order_WebB', 'pay_WebB')):
            draft = self.draft(start=self.at(start), service_id=service_id, promise=self.promise(who, service_id))
            answer = self.reserve(draft)
            self.assertEqual(answer['code'], 'reserved', answer)
            orders[who] = self.db.value("SELECT jsonb_build_object('merchant_id',merchant_id,'mode',mode,'credential_version',credential_version) "
                                        'FROM appointment_system.payment_orders WHERE booking_id=' + literal(answer['booking_id']) + ';')
            self.assertEqual(self.pay(answer['booking_id'], draft['context'], order, payment), 'confirmed')
        self.assertEqual(orders, {'asha': SHARED, 'bina': SHARED})

    def test_the_ready_list_must_name_it_star(self):
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        statement = self.reserve_statement(draft).replace(literal(self.ready()), literal([{'provider_id': 'asha'} | SHARED]))
        self.assertEqual(self.db.value(statement, role=WEB), {'code': 'payment_not_configured', 'provider_id': '*', 'account': SHARED})
        self.assertEqual(self.bookings(), 0)

    def test_her_own_account_is_not_hers_while_she_is_on_the_website_s(self):
        self.retire('*')
        self.connect_account('asha', 'AshaOwn1')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertFalse(self.provider('asha')['booking'])
        self.refused_booking(self.draft(promise=self.promise() or 'a' * 64), 'service_unavailable')
        # Back on her own account, the checkout reads that one: the ready list naming only the website's is not hers.
        self.document['providers'][0]['payment'].pop('account')
        self.use(self.document)
        self.assertEqual(self.reserve(self.draft(promise=self.promise())),
                         {'code': 'payment_not_configured', 'provider_id': 'asha', 'account': ACCOUNT | {'merchant_id': 'AshaOwn1'}})


class WebsiteMarksSQL(WebsiteFixture):
    def claim(self):
        return self.db.value('SELECT appointment_system.api_claim_provider_payment_check();', role='abs_worker')

    def test_a_mark_closes_everyone_it_serves_and_the_re_check_finds_it(self):
        self.assertEqual(self.mark('*', WEBSITE, 'fixture'), 't')
        self.assertEqual(self.mark('*', WEBSITE, 'fixture'), 'f')
        # The team's notice names no person (053's `queue_team_notice` takes a NULL provider; nothing re-made).
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(provider_id,snapshot->'provider',snapshot->>'problem')) "
                                       "FROM appointment_system.message_jobs WHERE subject='team' AND event_key LIKE " +
                                       literal('account:' + self.website_row()['id'] + ':%') + ';'),
                         [[None, None, 'credentials_refused']])
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual((self.provider('asha')['booking'], self.provider('bina')['booking']), (False, False))
        self.assertIsNone(self.claim())
        self.db.sql('UPDATE ' + TABLE + " SET next_check_at=clock_timestamp()-interval '1 minute' WHERE holder='*' AND state='active';")
        self.assertEqual(self.db.scalar('SELECT appointment_system.provider_payment_route_online(NULL);'), 't')
        claimed = self.claim()
        self.assertEqual(claimed, {'provider_id': '*', 'merchant_id': WEBSITE, 'mode': 'test', 'credential_version': 'fixture',
                                   'problem': 'credentials_refused', 'check_attempts': 0})
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_finish_provider_payment_check('*'," + literal(WEBSITE) +
                                        ",'test','fixture',true);", role='abs_worker'), 't')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual((self.provider('asha')['booking'], self.provider('bina')['booking']), (True, True))

    def test_the_re_check_waits_while_nobody_it_serves_is_paid_online(self):
        self.mark('*', WEBSITE, 'fixture')
        self.db.sql('UPDATE ' + TABLE + " SET next_check_at=clock_timestamp()-interval '1 minute' WHERE holder='*' AND state='active';")
        own, archived, direct, site = (json.loads(json.dumps(self.document)) for _ in range(4))
        for entry in own['providers']:
            entry['payment'].pop('account')
        for entry in archived['providers']:
            entry.update(status='archived', shown=False)
        for entry in direct['providers']:
            entry['payment']['online'] = False
        site['site']['online_payment'] = False
        for label, document in (('own accounts', own), ('archived', archived), ('paid directly', direct), ('the site direct', site)):
            with self.subTest(case=label):
                self.use(document)
                self.assertEqual(self.db.scalar('SELECT appointment_system.provider_payment_route_online(NULL);'), 'f')
                self.assertIsNone(self.claim())
        self.use(self.document)
        self.assertEqual(self.claim()['provider_id'], '*')

    def test_a_person_s_own_account_is_rechecked_only_while_it_serves_her(self):
        self.connect_account('asha', 'AshaOwn1')
        self.assertEqual(self.db.scalar("SELECT appointment_system.provider_payment_route_online('asha');"), 'f')
        self.document['providers'][0]['payment'].pop('account')
        self.use(self.document)
        self.assertEqual(self.db.scalar("SELECT appointment_system.provider_payment_route_online('asha');"), 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.provider_payment_route_online(NULL);'), 't')  # Bina still on it

    def test_the_mix_up_alarm_marks_the_website_s_account_by_its_merchant(self):
        self.connect_account('asha', 'AshaOwn1')
        self.assertEqual(self.db.scalar("SELECT appointment_system.api_note_payment_account_mismatch(" + literal(WEBSITE) +
                                        ",'AshaOwn1','test');", role='abs_worker'), '2')
        self.assertEqual(self.website_row()['problem'], 'account_mismatch')

    def test_a_change_of_the_website_s_account_expires_only_its_never_attempted_holds(self):
        held = self.held_booking()
        self.assertEqual(self.state_of(held), ['held', 1, None])
        self.connect_website('WebsiteMerchant2', 'v2')
        self.assertEqual(self.state_of(held), ['expired', 0, 'never_attempted_abandoned'])
        # Retiring it expires the never-attempted holds on it too.
        again = self.held_booking('bina-first', 'bina', '10:30')
        self.assertEqual(self.retire('*'), {'code': 'retired'})
        self.assertEqual(self.state_of(again), ['expired', 0, 'never_attempted_abandoned'])

    def ready(self):
        # The ready list follows the account connected now (the change test connects a second one).
        row = self.website_row() or {'merchant_id': WEBSITE, 'credential_version': 'fixture'}
        return [{'provider_id': '*', 'merchant_id': row['merchant_id'], 'mode': 'test', 'credential_version': row['credential_version']}]


class WebsitePlugSQL(WebsiteFixture):
    def test_the_plug_lists_it_with_no_provider(self):
        answer = self.db.value('SELECT appointment_system.plug_payment_accounts(' + ','.join(map(literal, (self.token, self.client_id, self.place))) +
                               ');', role='abs_company')
        self.assertEqual(answer['code'], 'ok')
        self.assertEqual([(item['provider_id'], item['state']) for item in answer['accounts']], [(None, 'active')])
