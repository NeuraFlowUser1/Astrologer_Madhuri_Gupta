"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §D1, D2 and C6's lock order): readiness and checkout on
each astrologer's own account in the database, all invented.

Chunk 03's ledger rows P3 D1 (the online arm; the direct arm's `public_read_direct_ready` is void since 054:360), D2
(the diff against its running predecessor, 054, as the ledger says) and C6's lock order, against the running
`public_read_provider_ready` (065:279) and `entry_reserve_checkout_v3` (065:463).

Chunk 04 (migration 078) re-makes `entry_reserve_checkout_v3` from 065's body: the visitor's route (A1, RD-78/RD-88),
the account of her holder (A3), no per-number limit (A2, RD-80/RD-89) and the booker's fields (B4, RD-79). D2's diff
054 -> 065 is kept as it was (now between the two migrations' texts), and the running body is 078's, whose diff against
065 is exactly those changes.
"""
import difflib
import re
import time
from pathlib import Path

from tools.checks.sql_target import literal
from .settings_v3_cases import provider, service
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import WEB, BookingV3Fixture, booking_profile
from .test_owed_p3_direct import ALLOWED, REFUSED
from .test_sql_company import CompanyFixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine/appointment_system/migrations'
TABLE = 'appointment_system.provider_payment_accounts'
MINE = {'merchant_id': 'SyntheticMerchant', 'mode': 'test', 'credential_version': 'fixture'}


def body(name, migration):
    """The body of a function's last definition in a migration, between its quotes."""
    text = next(MIGRATIONS.glob(migration + '_*.sql')).read_text()
    starts = [match.start() for match in re.finditer(r'^CREATE (OR REPLACE )?FUNCTION appointment_system\.' + name + r'\(', text, re.M)]
    tag = re.search(r'AS (\$[a-z_]*\$)', text[starts[-1]:]).group(1)
    opened = text.index(tag, starts[-1]) + len(tag)
    return text[opened:text.index(tag, opened)]


class HerAccountFixture(BookingV3Fixture, PublicReadFixture):
    """Her and Bina bookable on their own accounts."""

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina', names={'hi': 'Bina जी', 'en': 'Bina ji'}))
        self.document['services'].append(service('bina-first', 'bina'))
        self.use(self.document)
        self.fill('bina', booking_profile())
        self.bookable('bina')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def ready_fn(self, who='asha'):
        return self.db.scalar('SELECT appointment_system.public_read_provider_ready((SELECT specification FROM appointment_system.booking_policies '
                              'WHERE version=(SELECT policy_version FROM appointment_system.intake_settings)),' + literal(who) + ');')

    def set_row(self, assignments, who='asha'):
        self.db.sql('UPDATE ' + TABLE + ' SET ' + assignments + ' WHERE provider_id=' + literal(who) + " AND state='active';")


class ReadinessSQL(HerAccountFixture):
    """D1: online, she is ready only with an active, connected, unmarked row of a mode this installation accepts; the
    read, the promise, the openings and the day answer follow it; the read leaves her account out."""

    def readiness(self):
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        her = self.provider('asha')
        times = self.available(day=self.local_day(2))
        return self.ready_fn(), her['booking'], times.get('day', times.get('code'))

    def test_each_state_of_her_account(self):
        self.assertEqual(self.readiness(), ('t', True, 'open'))
        for problem in ('credentials_refused', 'host_keys_missing'):
            with self.subTest(problem=problem):
                self.set_row("problem='" + problem + "',problem_at=now(),next_check_at=now()")
                self.assertEqual(self.readiness(), ('f', False, 'service_unavailable'))
                self.set_row('problem=NULL,problem_at=NULL,next_check_at=NULL')
        self.set_row("problem='account_mismatch',problem_at=now()")
        self.assertEqual(self.readiness(), ('f', False, 'service_unavailable'))
        self.set_row('problem=NULL,problem_at=NULL')
        self.assertEqual(self.readiness(), ('t', True, 'open'))
        # Waiting, then retired: never ready.
        self.db.value("SELECT appointment_system.configure_provider_payment_account('asha','AshaWaiting1','test',NULL);")
        self.assertEqual(self.readiness(), ('f', False, 'service_unavailable'))
        self.db.value("SELECT appointment_system.retire_provider_payment_account('asha');")
        self.assertEqual(self.readiness(), ('f', False, 'service_unavailable'))
        # Bina is unaffected throughout.
        self.assertEqual((self.ready_fn('bina'), self.provider('bina')['booking']), ('t', True))
        self.assertEqual(self.ready_fn('nobody'), 'f')

    def test_a_live_row_counts_only_in_production(self):
        self.db.value("SELECT appointment_system.retire_provider_payment_account('asha');")
        self.db.sql('INSERT INTO ' + TABLE + "(provider_id,merchant_id,mode,credential_version,state,connected_at) VALUES"
                    "('asha','AshaLive1','live','l1','active',now());")
        self.assertEqual(self.ready_fn(), 'f')
        self.assertEqual(self.db.scalar("SELECT appointment_system.installation_value('environment');"), 'test')

    def test_the_read_leaves_her_account_out(self):
        self.set_row("problem='credentials_refused',problem_at=now(),next_check_at=now()")
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        for who in ('asha', 'bina'):
            text = str(self.provider(who))
            for mark in ('SyntheticMerchant', 'fixture', 'credentials_refused', 'merchant_id', 'credential_version', 'problem', "'test'"):
                with self.subTest(who=who, mark=mark):
                    self.assertNotIn(mark, text)
        self.assertNotIn('SyntheticMerchant', str(self.answer()))


DIFF = [
    ('replace', [' phone_check text; phone_row appointment_system.phone_code_grants%ROWTYPE; number text;'], ['kinds jsonb; chosen text;']),
    ('insert', [], ['meeting']),
    ('insert', [], ['5b. The meeting kind', 'meeting_required', 'meeting_unavailable']),
    ('replace', ['   terms:=appointment_system.booking_terms_v3(spec,service,quantity,promised);'], ['service_meeting_terms(spec,service,chosen)']),
    ('replace', [' -- At most two open direct bookings per number (E3), with any providers: confirmed and not yet ended.'], ['direct_open_limit']),
    ('replace', ["  AND payment_method='direct' AND state='confirmed' AND ends_at>instant)>=2 THEN"], ['>=appointment_system.direct_open_limit(spec) THEN']),
]

# Chunk 04's changes to 065's body (078): (tag, a mark of each removed line, marks of the added lines).
DIFF_078 = [
    ('insert', [], ['her_item jsonb; her_holder text; routes text[]; minor boolean:=false;']),
    ('insert', [], ["e.value='null'::jsonb", "('payment','booker_name','relation','age_years','guardian')"]),
    ('insert', [], ["p_input ? 'payment'", "NOT IN ('online','direct')", "reason:='invalid_request'"]),
    ('insert', [], ['payment_holder(her_item)', 'her_holder']),
    ('replace', ['WHERE provider_id=provider AND state'], ['WHERE holder=her_holder AND state']),
    ('insert', [], ['option_unavailable', 'payment_choice_required']),
    ('replace', ['promised:=appointment_system.booking_promise(provider,'],
     ['public_read_routes(spec,her_item)', "reason:='option_unavailable'", "reason:='payment_choice_required'",
      "booking_promise_route(provider,service->>'id',her_route)"]),
    ('replace', ['the visitor never chooses it'], ['the route the visitor chose']),
    ('replace', ["jsonb_build_object('provider_id',provider,'merchant_id'"], ["jsonb_build_object('provider_id',her_holder,'merchant_id'"]),
    ('replace', ["jsonb_build_object('code',reason,'provider_id',provider)"], ["jsonb_build_object('code',reason,'provider_id',her_holder)"]),
    ('insert', [], ["'booker_name'", "'relation'", "'age_years'", "reason:='guardian_required'", "jsonb_build_array('age_years')"]),
    # Chunk 04's end (RD-41/RD-62, no client named in the package): step 11's comment says when the step runs instead.
    ('replace', ['11. Email verification, as 038'], ["11. Email verification, as 038 (only while the website's settings switch it on)"]),
    ('replace', ['12. Capacity', 'number (E3, C24)', 'two requests for one number queue', "'direct-phone:'"],
     ["no lock on the visitor's number"]),
    ('delete', ['END IF;', 'direct_open_limit (G3', 'any providers', 'never do', 'phone=visitor_phone', 'direct_open_limit(spec)',
                "outcome='rejected'", "'direct_limit_reached'"], []),
    ('insert', [], ['the guardian agreed']),
    ('replace', ['booking_number,language)'], ['booking_number,language,booker_name,relation,age_years,guardian_at)']),
    ('replace', ['booking_language(spec,p_input));'], ["btrim(p_input->>'booker_name')", "(p_input->>'age_years')::integer",
                                                     'CASE WHEN minor THEN instant END']),
]


class CheckoutSQL(HerAccountFixture):
    """D2: the online branch on her account; the diff against its running predecessor."""

    def test_065_s_body_differs_from_054_s_by_g1_and_g3_only(self):
        # Chunk 04 (RD-80/RD-89): the running body is 078's (next test), so 065's is read from its migration.
        before = body('entry_reserve_checkout_v3', '054').strip().splitlines()
        after = body('entry_reserve_checkout_v3', '065').strip().splitlines()
        hunks = [(tag, before[a:b], after[c:d]) for tag, a, b, c, d in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
                 if tag != 'equal']
        self.assertEqual(len(hunks), len(DIFF))
        for (tag, removed, added), (expected_tag, expected_removed, marks) in zip(hunks, DIFF):
            with self.subTest(hunk=marks[0]):
                self.assertEqual(tag, expected_tag)
                self.assertEqual([line.rstrip() for line in removed], [line.rstrip() for line in expected_removed])
                for mark in marks:
                    self.assertIn(mark, '\n'.join(added))
                # Nothing the hunk adds touches payment.
                for word in ('payment_accounts', 'merchant', 'p_expected', 'public_open', 'her_account'):
                    self.assertNotIn(word, '\n'.join(added))

    def test_the_running_body_is_078_s_which_differs_from_065_s_by_chunk_04_only(self):
        running = self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.entry_reserve_checkout_v3(uuid,uuid,text,text,jsonb,jsonb)'::regprocedure;")
        self.assertEqual(running.strip(), body('entry_reserve_checkout_v3', '078').strip())
        before, after = body('entry_reserve_checkout_v3', '065').strip().splitlines(), running.strip().splitlines()
        hunks = [(tag, before[a:b], after[c:d]) for tag, a, b, c, d in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
                 if tag != 'equal']
        self.assertEqual([tag for tag, _, _ in hunks], [tag for tag, _, _ in DIFF_078])
        for (tag, removed, added), (_, removed_marks, marks) in zip(hunks, DIFF_078):
            with self.subTest(hunk=(marks or removed_marks)[0]):
                self.assertEqual(len(removed), len(removed_marks))
                for line, mark in zip(removed, removed_marks):
                    self.assertIn(mark, line)
                for mark in marks:
                    self.assertIn(mark, '\n'.join(added))
                # Nothing 078 adds reads the installation's account or takes a lock or counts a number's bookings.
                for word in ('public_open', 'intake_settings', 'advisory', 'count(*)', 'direct_limit'):
                    self.assertNotIn(word, '\n'.join(added))

    def statement(self, draft, ready):
        return self.reserve_statement(draft).replace(literal(self.ready()), literal(ready))

    def refused(self, ready, answer):
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        before = self.bookings()
        self.assertEqual(self.db.value(self.statement(draft, ready), role=WEB), answer)
        self.assertEqual((self.outcome(draft), self.bookings()), ('rejected', before))

    def test_only_her_own_listed_record_admits_her(self):
        bina = {'provider_id': 'bina', 'merchant_id': 'SyntheticMerchantBina', 'mode': 'test', 'credential_version': 'fixture'}
        named = {'code': 'payment_not_configured', 'provider_id': 'asha', 'account': MINE}
        # Her record listed under Bina's id, Bina's record alone, her record with another version or mode: not hers.
        for ready in ([bina | MINE], [bina], [{'provider_id': 'asha'} | MINE | {'credential_version': 'other'}],
                      [{'provider_id': 'asha'} | MINE | {'mode': 'live'}], [{'provider_id': 'asha'} | MINE | {'extra': 1}], {'provider_id': 'asha'} | MINE,
                      '7', None):
            with self.subTest(ready=ready):
                self.refused(ready, named)

    def test_a_request_made_before_her_account_changed_names_no_account(self):
        """A page read while she was ready, sent after her row was marked, moved to waiting or retired: refused before
        any payment step, naming no account."""
        for change in ("UPDATE " + TABLE + " SET problem='host_keys_missing',problem_at=now(),next_check_at=now() WHERE provider_id='asha' AND state='active';",
                       "SELECT appointment_system.configure_provider_payment_account('asha','AshaWaiting1','test',NULL);",
                       "SELECT appointment_system.retire_provider_payment_account('asha');"):
            with self.subTest(change=change[:60]):
                draft = self.draft()
                self.assertEqual(self.admit(draft), 'pending')
                self.db.sql(change)
                answer = self.db.value(self.reserve_statement(draft), role=WEB)
                self.assertEqual(answer, {'code': 'service_unavailable'})
                self.assertEqual((self.outcome(draft), self.bookings()), ('rejected', 0))
                self.db.sql("SELECT appointment_system.retire_provider_payment_account('asha');")
                self.connect_account('asha', 'AshaBack' + str(len(change)))
                self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def test_her_order_is_on_her_account_and_the_installation_s_is_never_read(self):
        saved = self.db.value('SELECT jsonb_build_array(merchant_id,payment_mode,credential_version,public_open) FROM appointment_system.intake_settings;')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.intake_settings SET merchant_id=' + literal(saved[0]) + ',payment_mode=' + literal(saved[1]) +
                        ',credential_version=' + literal(saved[2]) + ',public_open=' + ('true' if saved[3] else 'false') + ';')
        self.db.sql("UPDATE appointment_system.intake_settings SET merchant_id='InstallMerchant1',payment_mode='test',credential_version='i1',public_open=false;")
        orders = {}
        for who, service_id, start in (('asha', 'asha-first', '10:00'), ('bina', 'bina-first', '10:30')):
            answer = self.reserve(self.draft(start=self.at(start), service_id=service_id, promise=self.promise(who, service_id)))
            self.assertEqual(answer['code'], 'reserved', answer)
            orders[who] = self.db.value("SELECT jsonb_build_object('merchant_id',merchant_id,'mode',mode,'credential_version',credential_version,'state',state) "
                                        'FROM appointment_system.payment_orders WHERE booking_id=' + literal(answer['booking_id']) + ';')
        self.assertEqual(orders, {'asha': MINE | {'state': 'not_attempted'},
                                  'bina': MINE | {'merchant_id': 'SyntheticMerchantBina', 'state': 'not_attempted'}})

    def test_a_held_mark_on_her_account_is_waited_for(self):
        """C6's lock order: checkout reads her row FOR SHARE, so a mark being written finishes first and checkout sees it."""
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        thread, outcome = self.holding("SELECT appointment_system.entry_note_provider_payment_problem('asha','SyntheticMerchant','test','fixture',"
                                       "'credentials_refused');")
        answer = self.db.value(self.reserve_statement(draft), role=WEB)
        self.committed(thread, outcome)
        # It saw the committed mark: her booking is closed (B3's `service_unavailable`), nothing booked.
        self.assertEqual(answer, {'code': 'service_unavailable'})
        self.assertEqual(self.bookings(), 0)

    def test_a_held_checkout_holds_back_a_retire(self):
        """C6's lock order, the other way: a retire waits for a checkout holding her row, and expires the hold it made."""
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        thread, outcome = self.holding(self.reserve_statement(draft), role=WEB)
        retired = self.db.value("SELECT appointment_system.retire_provider_payment_account('asha');")
        self.committed(thread, outcome)
        self.assertEqual(retired, {'code': 'retired'})
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(b.state,o.resolution)) FROM appointment_system.bookings b "
                                       'JOIN appointment_system.payment_orders o ON o.booking_id=b.id;'), [['expired', 'never_attempted_abandoned']])

    # C6's lock order under two sessions (editor pass 03, §2 item 2). Each held transaction keeps its locks for a few
    # seconds; the second session runs meanwhile. No deadlock: both finish without an error (a deadlock aborts one of
    # them with 40P01), and the final state is the one the lock order defines.
    MARK = ("SELECT to_jsonb(appointment_system.entry_note_provider_payment_problem('asha','SyntheticMerchant','test','fixture',"
            "'credentials_refused'));")
    CLAIM = 'SELECT appointment_system.api_claim_provider_payment_check();'

    def timed(self, statement, **options):
        started = time.monotonic()
        answer = self.db.value(statement, **options)
        return answer, time.monotonic() - started

    def her_row(self):
        return self.db.value("SELECT jsonb_build_object('state',state,'problem',problem,'attempts',check_attempts,'due',next_check_at<=now(),"
                             "'later',next_check_at>now()+interval '5 minutes') FROM " + TABLE + " WHERE provider_id='asha' AND state IN ('waiting','active');")

    def test_a_held_checkout_holds_back_a_mark(self):
        """Checkout holds her row FOR SHARE: a mark (FOR UPDATE) waits for it, then marks her; the booking stands."""
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        thread, outcome = self.holding(self.reserve_statement(draft), role=WEB, seconds=4)
        marked, waited = self.timed(self.MARK)
        reserved = self.committed(thread, outcome)
        self.assertGreaterEqual(waited, 1.5)
        self.assertIn('"reserved"', reserved)
        self.assertIs(marked, True)
        self.assertEqual(self.her_row(), {'state': 'active', 'problem': 'credentials_refused', 'attempts': 0, 'due': False, 'later': True})
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(o.merchant_id,o.mode,o.credential_version)) FROM appointment_system.bookings b "
                                       'JOIN appointment_system.payment_orders o ON o.booking_id=b.id;'), [['SyntheticMerchant', 'test', 'fixture']])

    def test_a_held_connection_holds_back_a_checkout(self):
        """The team's connect holds the settings row FOR UPDATE: a checkout waits, then sees her waiting account."""
        draft = self.draft()
        self.assertEqual(self.admit(draft), 'pending')
        thread, outcome = self.holding("SELECT appointment_system.configure_provider_payment_account('asha','AshaWaiting1','test',NULL);", seconds=4)
        answer, waited = self.timed(self.reserve_statement(draft), role=WEB)
        self.committed(thread, outcome)
        self.assertGreaterEqual(waited, 1.5)
        self.assertEqual(answer, {'code': 'service_unavailable'})
        self.assertEqual((self.outcome(draft), self.bookings()), ('rejected', 0))
        self.assertEqual(self.her_row(), {'state': 'waiting', 'problem': None, 'attempts': 0, 'due': None, 'later': None})

    def test_the_re_check_claim_and_a_mark_never_deadlock(self):
        """Her row is marked and due. A held mark (FOR UPDATE, no change) makes the claim skip her at once, never wait;
        once it commits, the claim takes her. The other way, a held claim makes a mark wait, and the mark changes nothing."""
        self.set_row("problem='credentials_refused',problem_at=now(),next_check_at=now()-interval '1 second',check_attempts=0")
        thread, outcome = self.holding(self.MARK, seconds=5)
        skipped = self.db.value(self.CLAIM)
        still_held = thread.is_alive()
        self.committed(thread, outcome)
        self.assertIsNone(skipped)
        self.assertTrue(still_held, 'The claim waited for the held mark instead of skipping her row.')
        self.assertEqual(self.her_row(), {'state': 'active', 'problem': 'credentials_refused', 'attempts': 0, 'due': True, 'later': False})
        self.assertEqual(self.db.value(self.CLAIM), {'provider_id': 'asha', 'merchant_id': 'SyntheticMerchant', 'mode': 'test',
                                                     'credential_version': 'fixture', 'problem': 'credentials_refused', 'check_attempts': 0})
        # The reverse: a held claim of her due row, then a mark.
        self.set_row("next_check_at=now()-interval '1 second'")
        thread, outcome = self.holding(self.CLAIM, seconds=4)
        marked, waited = self.timed(self.MARK)
        claimed = self.committed(thread, outcome)
        self.assertGreaterEqual(waited, 1.5)
        self.assertIn('"provider_id": "asha"', claimed)
        self.assertIs(marked, False)
        self.assertEqual(self.her_row(), {'state': 'active', 'problem': 'credentials_refused', 'attempts': 0, 'due': False, 'later': True})


class BoundsSQL(CompanyFixture):
    """F5's SQL half and H2: her note's pattern in the database refuses exactly what Python's refuses; the bound H2
    records (no index leads with `payment_orders.provider_order_id`: the alarm's look-up reads every order, fine at
    this size; a size test is owed if one is ever added)."""

    def test_the_note_pattern_matches_python_s(self):
        for text, refused in [(text, True) for text in REFUSED] + [(text, False) for text in ALLOWED]:
            with self.subTest(text=text):
                self.assertEqual(self.db.scalar('SELECT ' + literal(text) + ' ~ appointment_system.direct_note_pattern();'), 't' if refused else 'f')

    def test_no_index_leads_with_the_order_id(self):
        leading = self.db.value("SELECT coalesce(jsonb_agg(a.attname ORDER BY a.attname),'[]'::jsonb) FROM pg_index i JOIN pg_attribute a "
                                "ON a.attrelid=i.indrelid AND a.attnum=i.indkey[0] WHERE i.indrelid='appointment_system.payment_orders'::regclass;")
        self.assertNotIn('provider_order_id', leading)
        self.assertTrue(leading)


class MoneyChecksSQL(HerAccountFixture):
    """G1: the backup's two money checks (`backup.database.INVARIANTS`) are 0 on a clean database and count each forged
    row; a booking without format 3 terms is out of their scope."""

    def counts(self):
        from appointment_system.backup.database import INVARIANTS
        found = self.db.value(INVARIANTS.rstrip().rstrip(';') + ';')
        return found['payment_order_not_hers'], found['direct_payment_conflict']

    def forged(self, statement):
        """A row as only a broken writer could leave it: the writers' own triggers are off for this one statement."""
        self.db.sql("BEGIN;SET LOCAL session_replication_role=replica;" + statement + 'COMMIT;')

    def test_each_forged_row_counts(self):
        booking = self.reserve(self.draft())['booking_id']
        bina = self.reserve(self.draft(start=self.at('10:30'), service_id='bina-first', promise=self.promise('bina', 'bina-first')))['booking_id']
        self.assertEqual(self.counts(), (0, 0))
        order = 'UPDATE appointment_system.payment_orders SET {} WHERE booking_id=' + literal(booking) + ';'
        for change, expected in (("merchant_id='SyntheticMerchantBina'", (1, 0)), ("credential_version='never'", (1, 0)),
                                 ("mode='live'", (1, 0))):
            with self.subTest(change=change):
                self.forged(order.format(change))
                self.assertEqual(self.counts(), expected)
                self.forged(order.format("merchant_id='SyntheticMerchant',mode='test',credential_version='fixture'"))
                self.assertEqual(self.counts(), (0, 0))
        # A method that differs from the frozen promise's route.
        promise = "UPDATE appointment_system.bookings SET service_snapshot=jsonb_set(service_snapshot,'{{promise,payment}}',{}) WHERE id=" + literal(bina) + ';'
        self.forged(promise.format("'\"direct\"'"))
        self.assertEqual(self.counts(), (0, 1))
        self.forged(promise.format("'\"online\"'"))
        self.assertEqual(self.counts(), (0, 0))
        # Paid directly (its promise too) while an order row exists.
        self.forged("UPDATE appointment_system.bookings SET payment_method='direct',hold_expires_at=NULL,state='confirmed' WHERE id=" + literal(bina) + ';' +
                    promise.format("'\"direct\"'"))
        self.assertEqual(self.counts(), (0, 1))
        # Without format 3 terms an order is out of the first check's scope.
        self.forged("UPDATE appointment_system.bookings SET service_snapshot=service_snapshot-'settings_version',language=NULL,receipt_number=NULL "
                    'WHERE id=' + literal(booking) + ';' +
                    order.format("credential_version='never'"))
        self.assertEqual(self.counts(), (0, 1))
        self.forged('DELETE FROM appointment_system.payment_orders WHERE booking_id=' + literal(bina) + ';')
        self.assertEqual(self.counts(), (0, 0))
        # The second arm: an accepted payment on a booking paid directly that has no order at all.
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_orders WHERE booking_id=' + literal(bina) + ';'), '0')
        self.forged('INSERT INTO appointment_system.accepted_payments(booking_id,observation_id,merchant_id,mode,payment_id) VALUES(' +
                    literal(bina) + ",gen_random_uuid(),'SyntheticMerchantBina','test','pay_Forged1');")
        self.assertEqual(self.counts(), (0, 1))
        self.forged('DELETE FROM appointment_system.accepted_payments WHERE booking_id=' + literal(bina) + ';')
        self.assertEqual(self.counts(), (0, 0))


class DirectReadSQL(HerAccountFixture):
    """F1: `public_read_payment` from the two switches; the whole site paid directly needs no account row (and no
    Razorpay value: the read never asks the host); the Meet arm still closes a direct astrologer."""

    def route(self, site, her):
        spec = {'site': {} if site is None else {'online_payment': site}}
        entry = {'payment': {} if her is None else {'online': her}}
        return self.db.scalar('SELECT appointment_system.public_read_payment(' + literal(spec) + '::jsonb,' + literal(entry) + '::jsonb);')

    def test_the_switches(self):
        for site in (True, False, None, 'true'):
            for her in (True, False, None, 1):
                with self.subTest(site=site, her=her):
                    self.assertEqual(self.route(site, her), 'online' if site is True and her is True else 'direct')

    def test_the_whole_site_paid_directly(self):
        self.db.sql('TRUNCATE ' + TABLE + ';')
        self.document['site']['online_payment'] = False
        self.use(self.document)
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM ' + TABLE + ';'), '0')
        for who in ('asha', 'bina'):
            with self.subTest(who=who):
                self.assertEqual(self.ready_fn(who), 't')
                self.assertIs(self.provider(who)['booking'], True)
        self.assertEqual(self.available(day=self.local_day(2))['day'], 'open')
        # The Meet arm still closes her: no calendar, no booking, whatever the route.
        self.db.sql("DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';")
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual((self.ready_fn('asha'), self.provider('asha')['booking'], self.ready_fn('bina')), ('f', False, 't'))
