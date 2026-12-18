"""Tests owed by P4 B1-B7 and O6 (SQL) (chunk 03, lane T2): a format 3 booking's own facts on a real database.

B1 the booking number (format, the candidate's spread, a clash drawn again, P0503 after 20 clashes, two checkouts on one
candidate, fixed for ever, required on format 3); B2 the page's language and her message language; B3 her seller details
(both validators agree on every field rule; frozen; carried by the receipt facts); B4/O6 receipt numbers (consecutive per
astrologer and financial year from /0001, the year's boundary in India time, none for a direct booking or without a
frozen seller, kept by a cancellation, the next one after an expiry, the counter's lock under two confirmations, past
9999 and to the counter's bound 999999, the 17-character receipt, never at insert, `zz_booking_facts` the last BEFORE
trigger); B5 the second person (`checkout_details_reason` equal to 043's on every input without one, its own matrix,
`checkout_preparation`, the Sheets helper); B6 the lookup's name rule; B7 052's backfill and `bookings_format_3_facts`.
The version 1/2 clauses wait for 073 (lane notes). All invented.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from appointment_system.errors import Rejected
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from .settings_v3_cases import base, provider, seller, service
from .sql_settings_v3 import EPOCH, WEB, BookingV3Fixture, SettingsV3Fixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
NUMBER = re.compile(r'[1-9][0-9]{7}')
FIXED = 'immutable booking number, language and receipt number'
DRAW = object()


def migration(prefix):
    path, = MIGRATIONS.glob(prefix + '_*.sql')
    return path.read_text(encoding='utf-8')


def older_function(prefix, name, renamed):
    """A function as an earlier migration made it, under another name in pg_temp (a diff against its predecessor)."""
    text = migration(prefix)
    start = text.index('FUNCTION appointment_system.' + name + '(')
    start = text.rindex('CREATE', 0, start)
    tag = re.compile(r'AS (\$[A-Za-z_]*\$)').search(text, start)
    end = text.index(tag.group(1), tag.end()) + len(tag.group(1))
    body = text[start:end]
    return re.sub(r'(CREATE (?:OR REPLACE )?FUNCTION )appointment_system\.' + name + r'\(', r'\1pg_temp.' + renamed + '(',
                  body, count=1) + ';'


class Facts(BookingV3Fixture):
    def setUp(self):
        super().setUp()
        self.db.sql('DELETE FROM appointment_system.receipt_counters;')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.receipt_counters;')

    def row(self, booking):
        return self.db.value("SELECT jsonb_build_object('number',booking_number,'language',language,'receipt',receipt_number,"
                             "'state',state,'method',payment_method) FROM appointment_system.bookings WHERE id=" +
                             literal(booking) + ';')

    def copy(self, source, *, number=DRAW, receipt=None, check=True, **changes):
        """Another booking with `source`'s columns (a held format 3 booking made by the real checkout), as a checkout
        would insert it: its own admission and number."""
        context, request, booking = self.place_context(), str(uuid4()), str(uuid4())
        changes = {'id': booking, 'request_id': request, 'context_id': context, 'receipt_number': receipt} | changes
        drawn = 'appointment_system.new_booking_number()' if number is DRAW else literal(number)
        result = self.db.sql(
            '\\set VERBOSITY verbose\n'
            'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,outcome,'
            'activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" + 'c' * 64 +
            "','committed'," + EPOCH + ');INSERT INTO appointment_system.bookings SELECT (jsonb_populate_record(b,' +
            literal(changes) + "::jsonb||jsonb_build_object('booking_number'," + drawn + '))).* FROM appointment_system.bookings b '
            'WHERE id=' + literal(source) + ';', check=check)
        return booking if check else result

    def held(self, **changes):
        answer = self.reserve(self.draft(**changes))
        self.assertEqual(answer['code'], 'reserved', answer)
        return answer['booking_id']

    def snapshot(self, booking):
        return self.db.value('SELECT service_snapshot FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')

    def confirm(self, booking, *, check=True):
        return self.db.sql("\\set VERBOSITY verbose\nUPDATE appointment_system.bookings SET state='confirmed' WHERE id=" +
                           literal(booking) + ';', check=check)

    def year(self):
        return self.db.scalar('SELECT appointment_system.receipt_financial_year(now());')


class Numbers(Facts):
    def test_b1_b2_a_format_3_booking_s_number_and_language_everywhere(self):
        paid = self.paid()['booking']
        facts = self.row(paid)
        self.assertTrue(NUMBER.fullmatch(facts['number']), facts)
        self.assertEqual((facts['language'], facts['receipt']), ('hi', 'AS/' + self.year() + '/0001'))
        snapshot = self.db.value('SELECT appointment_system.booking_snapshot(' + literal(paid) + ');')
        self.assertEqual((snapshot['booking_number'], snapshot['language'], snapshot['receipt_number']),
                         (facts['number'], 'hi', facts['receipt']))
        receipt = self.db.value('SELECT appointment_system.booking_receipt_facts(b,now()) FROM appointment_system.bookings b '
                                'WHERE id=' + literal(paid) + ';')
        self.assertEqual((receipt['booking_number'], receipt['receipt_number'], receipt['seller']),
                         (facts['number'], facts['receipt'], seller()))
        # Her message language is frozen with her terms (B2).
        self.assertEqual(self.snapshot(paid)['message_language'], 'hi')
        self.assertEqual(self.snapshot(paid)['seller'], seller())
        # A second checkout gets another number.
        other = self.held(start=self.at('11:00'))
        self.assertNotEqual(self.row(other)['number'], facts['number'])
        self.assertTrue(NUMBER.fullmatch(self.row(other)['number']))

    def test_b1_the_candidate_s_spread(self):
        drawn = self.db.value('SELECT jsonb_agg(appointment_system.booking_number_candidate()) FROM generate_series(1,3000);')
        self.assertTrue(all(NUMBER.fullmatch(value) for value in drawn))
        self.assertGreater(len(set(drawn)), 2990)
        self.assertEqual({value[0] for value in drawn}, set('123456789'))
        self.assertLess(max(int(value) for value in drawn), 100000000)

    def replaced_candidate(self, *values):
        """In the caller's transaction only: the candidate drawn from `values` in order (pg_temp)."""
        return ('CREATE TEMP TABLE draws(n serial,v text) ON COMMIT DROP;INSERT INTO draws(v) SELECT unnest(ARRAY[' +
                ','.join(literal(value) for value in values) + ']);CREATE TEMP SEQUENCE drawn;'
                'CREATE OR REPLACE FUNCTION appointment_system.booking_number_candidate() RETURNS text LANGUAGE sql VOLATILE '
                "SET search_path=pg_catalog,appointment_system,pg_temp AS $f$ SELECT v FROM pg_temp.draws "
                "WHERE n=(SELECT nextval('pg_temp.drawn')) $f$;")

    def free_number(self):
        while True:
            value = self.db.scalar('SELECT appointment_system.booking_number_candidate();')
            if self.db.scalar('SELECT count(*) FROM appointment_system.bookings WHERE booking_number=' + literal(value) + ';') == '0':
                return value

    def test_b1_a_clash_draws_again_and_twenty_clashes_refuse(self):
        taken = self.row(self.held())['number']
        free = self.free_number()
        drawn = self.db.scalar('BEGIN;' + self.replaced_candidate(taken, taken, free) +
                               'SELECT appointment_system.new_booking_number();ROLLBACK;')
        self.assertEqual(drawn, free)
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;' + self.replaced_candidate(*[taken] * 21) +
                             'SELECT appointment_system.new_booking_number();ROLLBACK;', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('P0503: booking number unavailable', result.stderr)
        # Nothing was replaced for anyone else.
        self.assertNotEqual(self.db.scalar('SELECT appointment_system.booking_number_candidate();'), taken)

    def test_b1_two_checkouts_drawing_one_number(self):
        source = self.held()
        shared, free = self.free_number(), self.free_number()
        while free == shared:
            free = self.free_number()
        # The first checkout holds the candidate's lock with its booking not yet committed.
        context, request, booking = self.place_context(), str(uuid4()), str(uuid4())
        first = ("SELECT pg_advisory_xact_lock(hashtextextended('booking-number:'||" + literal(shared) + ",0));"
                 'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,'
                 'outcome,activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" +
                 'c' * 64 + "','committed'," + EPOCH + ');INSERT INTO appointment_system.bookings SELECT (jsonb_populate_record(b,' +
                 literal({'id': booking, 'request_id': request, 'context_id': context, 'booking_number': shared}) +
                 '::jsonb)).* FROM appointment_system.bookings b WHERE id=' + literal(source) + ';')
        thread, outcome = self.holding(first, seconds=3)
        second = self.db.scalar('BEGIN;' + self.replaced_candidate(shared, free) +
                                "SELECT appointment_system.new_booking_number()||' '||"
                                'extract(epoch FROM clock_timestamp()-statement_timestamp())::numeric(6,2);ROLLBACK;')
        self.committed(thread, outcome)
        number, waited = second.split()
        self.assertEqual(number, free)  # it saw the first one's booking once that ended
        self.assertGreater(float(waited), 1.0)
        self.assertEqual(self.row(booking)['number'], shared)

    def test_b1_b2_b4_fixed_for_ever(self):
        paid = self.paid()['booking']
        for change in ('booking_number=' + literal(self.free_number()), "language='en'", 'booking_number=NULL',
                       "receipt_number='AS/" + self.year() + "/0002'", 'receipt_number=NULL'):
            with self.subTest(change=change):
                # Even with the move's numbering mark: it allows only a 1.x booking's first number (069).
                result = self.db.sql("\\set VERBOSITY verbose\nBEGIN;SELECT set_config('appointment_system.numbering_open_bookings',"
                                     "'on',true);UPDATE appointment_system.bookings SET " + change + ' WHERE id=' +
                                     literal(paid) + ';COMMIT;', check=False)
                self.assertIn('23514: ' + FIXED, result.stderr)
        self.assertEqual(self.row(paid)['receipt'], 'AS/' + self.year() + '/0001')

    def test_b1_required_on_format_3(self):
        source = self.held()
        for options in ({'number': None}, {'language': None}):
            with self.subTest(options=options):
                result = self.copy(source, check=False, **options)
                self.assertIn('bookings_format_3_facts', result.stderr)
        self.assertEqual(self.db.scalar("SELECT convalidated FROM pg_constraint WHERE conname='bookings_format_3_facts';"), 't')


class Language(SettingsV3Fixture):
    def test_b2_the_page_s_language(self):
        document = base()
        for given, expected in (('hi', 'hi'), ('en', 'en'), ('fr', ''), (7, ''), (None, ''), (['hi'], '')):
            with self.subTest(given=given):
                request = {} if given is None else {'language': given}
                self.assertEqual(self.db.scalar('SELECT appointment_system.booking_language(' + literal(document) + '::jsonb,' +
                                                literal(request) + '::jsonb);'), expected)
        english = base() | {'languages': ['en']}
        self.assertEqual(self.db.scalar('SELECT appointment_system.booking_language(' + literal(english) +
                                        "::jsonb,'{\"language\":\"hi\"}'::jsonb);"), '')  # not listed


class Validators(SettingsV3Fixture):
    """B2, B3: her message language and her seller details, decided alike by SQL and by Python."""

    def agree(self, document):
        sql = self.db.scalar('SELECT appointment_system.validate_business_v3(' + literal(document) + '::jsonb);') == 't'
        try:
            BusinessSettings.parse(document)
            python = True
        except Rejected:
            python = False
        self.assertEqual(sql, python, document['providers'][0])
        return sql

    def with_provider(self, **changes):
        document = base()
        document['providers'] = [provider(**changes)]
        return document

    def test_b2_her_message_language(self):
        self.assertTrue(self.agree(self.with_provider(message_language='en')))
        for value in ('fr', None, 7, '', 'HI', ['hi']):
            with self.subTest(value=value):
                self.assertFalse(self.agree(self.with_provider(message_language=value)))
        document = self.with_provider(message_language='hi')
        del document['providers'][0]['message_language']
        self.assertFalse(self.agree(document))
        english = self.with_provider(message_language='hi')
        english['languages'] = ['en']
        self.assertFalse(self.agree(english))  # not one of the document's languages

    def test_b3_every_seller_rule(self):
        address = {'hi': 'उदाहरण मार्ग 1', 'en': '1 Example Road'}
        accepted = [{}, {'gstin': '27ABCDE1234F1Z5'}, {'gstin': '07AAAAA0000A1ZZ'}, {'address': address},
                    {'legal_name': {'hi': 'आ' * 150, 'en': 'A' * 150}}, {'address': {'hi': 'म' * 300, 'en': 'R' * 300}},
                    {'phone': '+1234567'}, {'phone': '+' + '9' * 15}, {'email': 'a@b.co'},
                    {'email': 'a' * 64 + '@' + 'b' * 180 + '.example'}, {'receipt_prefix': 'A'}, {'receipt_prefix': 'ABCD'}]
        refused = [{'gstin': ''}, {'gstin': '27abcde1234f1z5'}, {'gstin': '27ABCDE1234F0Z5'}, {'gstin': '27ABCDE1234F1Y5'},
                   {'gstin': '27ABCDE1234F1Z'}, {'gstin': 7}, {'address': {'hi': 'उदाहरण मार्ग 1'}}, {'address': ''},
                   {'address': {'hi': 'म' * 301, 'en': 'R'}}, {'address': {'hi': '', 'en': 'Road'}},
                   {'address': {'hi': 'म', 'en': 'Road', 'fr': 'Rue'}}, {'legal_name': {'en': 'Asha Sharma'}},
                   {'legal_name': {'hi': 'आ' * 151, 'en': 'A'}}, {'legal_name': None}, {'legal_name': 'Asha'},
                   {'phone': '9800000001'}, {'phone': '+0123456'}, {'phone': '+123456'}, {'phone': '+' + '9' * 16},
                   {'phone': None}, {'email': 'Asha@example.test'}, {'email': 'asha example.test'}, {'email': 'asha@test'},
                   {'email': 'a@b@c.test'}, {'email': '<a@b.test>'}, {'email': 'आशा@example.test'}, {'email': None},
                   {'receipt_prefix': ''}, {'receipt_prefix': 'ABCDE'}, {'receipt_prefix': 'as'}, {'receipt_prefix': 'A1'},
                   {'receipt_prefix': None}]
        for changes in accepted:
            with self.subTest(accepted=changes):
                self.assertTrue(self.agree(self.with_provider(seller=seller(**changes))))
        for changes in refused:
            with self.subTest(refused=changes):
                self.assertFalse(self.agree(self.with_provider(seller=seller(**changes))))
        for key in ('legal_name', 'address', 'phone', 'email', 'gstin', 'receipt_prefix'):
            with self.subTest(missing=key):
                value = seller()
                del value[key]
                self.assertFalse(self.agree(self.with_provider(seller=value)))
        self.assertFalse(self.agree(self.with_provider(seller=seller(extra=1))))
        self.assertFalse(self.agree(self.with_provider(seller=None)))
        document = self.with_provider()
        del document['providers'][0]['seller']
        self.assertFalse(self.agree(document))

    def test_b3_without_seller_or_message_language_her_terms_are_null(self):
        document = base()

        def terms(spec):
            return self.db.scalar('SELECT appointment_system.booking_terms_v3(' + literal(spec) + '::jsonb,' + literal(service()) +
                                  "::jsonb,1,'{}'::jsonb) IS NULL;")
        self.assertEqual(terms(document), 'f')
        for key in ('seller', 'message_language'):
            changed = base()
            del changed['providers'][0][key]
            self.assertEqual(terms(changed), 't', key)


class Receipts(Facts):
    def test_b4_consecutive_from_0001_and_none_for_a_direct_booking(self):
        first = self.paid(order='order_first', payment='pay_first')['booking']
        second = self.paid(order='order_second', payment='pay_second', start=self.at('11:00'))['booking']
        year = self.year()
        self.assertEqual([self.row(item)['receipt'] for item in (first, second)], ['AS/' + year + '/0001', 'AS/' + year + '/0002'])
        # A direct booking is made confirmed (paid to her at the consultation) and never gets one.
        direct = self.copy(first, state='confirmed', payment_method='direct', hold_expires_at=None)
        self.assertEqual(self.row(direct)['method'], 'direct')
        self.assertIsNone(self.row(direct)['receipt'])
        self.db.sql("UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=now() WHERE id=" + literal(direct) + ';')
        self.confirm(direct)
        self.assertIsNone(self.row(direct)['receipt'])
        result = self.copy(first, check=False, state='confirmed', payment_method='direct', hold_expires_at=None,
                           receipt='AS/' + year + '/0009')
        self.assertIn('23514', result.stderr)  # never at insert, and never on a direct booking
        # Chunk 04 (076, RD-90): the series is the receipt prefix's (her frozen seller's `AS`), not the person's.
        self.assertEqual(self.db.scalar('SELECT last_number FROM appointment_system.receipt_counters WHERE receipt_prefix=' +
                                        "'AS';"), '2')

    def test_b4_never_at_insert_and_the_constraint(self):
        source = self.held()
        result = self.copy(source, check=False, receipt='AS/' + self.year() + '/0001')
        self.assertIn('23514: a receipt number is given only when its payment is accepted', result.stderr)
        self.assertEqual(self.db.scalar("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='bookings_receipt_online';"),
                         "CHECK (((receipt_number IS NULL) OR (payment_method = 'online'::text)))")

    def test_b4_a_cancellation_keeps_its_number_and_an_expired_booking_takes_the_next(self):
        paid = self.paid()['booking']
        self.db.sql("UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=now() WHERE id=" + literal(paid) + ';')
        self.assertEqual(self.row(paid)['receipt'], 'AS/' + self.year() + '/0001')
        expired = self.copy(paid, state='expired', cancelled_at=None)
        self.assertIsNone(self.row(expired)['receipt'])
        self.db.sql("UPDATE appointment_system.bookings SET state='payment_review' WHERE id=" + literal(expired) + ';')
        self.assertIsNone(self.row(expired)['receipt'])
        self.confirm(expired)
        self.assertEqual(self.row(expired)['receipt'], 'AS/' + self.year() + '/0002')
        # Confirmed again later (a revision of the same booking) keeps it.
        self.db.sql('UPDATE appointment_system.bookings SET revision=revision+1 WHERE id=' + literal(expired) + ';')
        self.assertEqual(self.row(expired)['receipt'], 'AS/' + self.year() + '/0002')

    def test_b4_no_frozen_seller_no_receipt(self):
        source = self.held()
        terms = self.snapshot(source)
        for snapshot in ({key: value for key, value in terms.items() if key != 'seller'},
                         terms | {'seller': dict(terms['seller'], receipt_prefix='as')}):
            booking = self.copy(source, service_snapshot=snapshot)
            self.confirm(booking)
            self.assertEqual(self.row(booking)['state'], 'confirmed')
            self.assertIsNone(self.row(booking)['receipt'])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.receipt_counters;'), '0')

    def test_o6_past_9999_and_the_counter_s_bound(self):
        source = self.held()
        terms = self.snapshot(source)
        longest = terms | {'seller': dict(terms['seller'], receipt_prefix='ABCD')}
        year = self.year()
        for last, expected in ((41, 'AS/' + year + '/0042'), (9998, 'AS/' + year + '/9999'), (9999, 'AS/' + year + '/10000'),
                               (99999, 'AS/' + year + '/100000'), (999998, 'ABCD/' + year + '/999999')):
            with self.subTest(last=last):
                # Chunk 04 (076, RD-90): one series per receipt prefix, so the `ABCD` case counts on its own row.
                prefix = expected.split('/')[0]
                self.db.sql("DELETE FROM appointment_system.receipt_counters;INSERT INTO appointment_system.receipt_counters "
                            "VALUES(" + literal(prefix) + ',' + literal(year) + ',' + str(last) + ');')
                booking = self.copy(source, service_snapshot=longest if prefix == 'ABCD' else terms)
                self.confirm(booking)
                self.assertEqual(self.row(booking)['receipt'], expected)
        self.assertEqual(len('ABCD/' + year + '/999999'), 17)
        # The counter's bound: the 1,000,000th payment is never given a number that does not fit (the `ABCD` series, now
        # at 999999; chunk 04, RD-90).
        booking = self.copy(source, service_snapshot=longest)
        result = self.confirm(booking, check=False)
        self.assertIn('receipt_counters_last_number_check', result.stderr)
        self.assertEqual(self.row(booking)['state'], 'held')
        # 052's pattern on the column agrees with Python's (`appointment_facts.RECEIPT_NUMBER`).
        for receipt, valid in (('AS/26-27/0001', True), ('AS/26-27/10000', True), ('AS/26-27/999999', True),
                               ('AS/26-27/01000', False), ('AS/26-27/1000000', False), ('AS/26-27/001', False),
                               ('ABCDE/26-27/0001', False)):
            self.assertEqual(self.db.scalar('SELECT ' + literal(receipt) + " ~ '^[A-Z]{1,4}/[0-9]{2}-[0-9]{2}/([0-9]{4}|[1-9][0-9]{4,5})$';"),
                             't' if valid else 'f', receipt)

    def test_b4_the_financial_year_in_india_time(self):
        for instant, expected in (('2026-03-31 23:59:59+05:30', '25-26'), ('2026-04-01 00:00:00+05:30', '26-27'),
                                  ('2026-03-31 18:29:59+00', '25-26'), ('2026-03-31 18:30:00+00', '26-27'),
                                  ('2099-04-01 00:00:00+05:30', '99-00'), ('2100-03-31 12:00:00+05:30', '99-00'),
                                  ('2000-01-15 12:00:00+05:30', '99-00'), ('2027-12-31 23:00:00+05:30', '27-28')):
            with self.subTest(instant=instant):
                self.assertEqual(self.db.scalar('SELECT appointment_system.receipt_financial_year(' + literal(instant) +
                                                '::timestamptz);'), expected)
        # A counter row of another year never moves this year's.
        # Chunk 04 (076, RD-90): counters are keyed by the receipt prefix.
        self.db.sql("INSERT INTO appointment_system.receipt_counters VALUES('AS','25-26',77);")
        booking = self.paid()['booking']
        self.assertTrue(self.row(booking)['receipt'].endswith('/0001'))
        for year in ('26-28', '2627', '99-01'):
            result = self.db.sql("\\set VERBOSITY verbose\nINSERT INTO appointment_system.receipt_counters VALUES('AS'," +
                                 literal(year) + ',1);', check=False)
            self.assertIn('receipt_counters_financial_year_check', result.stderr)

    def test_b4_two_confirmations_race_for_her_counter(self):
        source = self.held()
        first, second = self.copy(source), self.copy(source)
        thread, outcome = self.holding("UPDATE appointment_system.bookings SET state='confirmed' WHERE id=" + literal(first) + ';',
                                       seconds=3)
        waited = self.db.scalar("UPDATE appointment_system.bookings SET state='confirmed' WHERE id=" + literal(second) +
                                ' RETURNING extract(epoch FROM clock_timestamp()-statement_timestamp())::numeric(6,2);')
        self.committed(thread, outcome)
        self.assertGreater(float(waited), 1.0)
        year = self.year()
        self.assertEqual([self.row(item)['receipt'] for item in (first, second)], ['AS/' + year + '/0001', 'AS/' + year + '/0002'])

    def test_b4_zz_booking_facts_is_the_last_before_trigger(self):
        before = self.db.value("SELECT jsonb_agg(tgname::text ORDER BY tgname) FROM pg_trigger WHERE tgrelid='appointment_system.bookings'"
                               '::regclass AND NOT tgisinternal AND (tgtype&2)=2 AND (tgtype&1)=1;')
        self.assertEqual(before[-1], 'zz_booking_facts')
        self.assertEqual(sorted(before), before)
        definition = self.db.scalar("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname='zz_booking_facts';")
        self.assertIn('BEFORE INSERT OR UPDATE ON appointment_system.bookings FOR EACH ROW', definition)
        # Who can read the counters: the owner and the backup login only.
        for login, allowed in (('appointment_system_backup_access', 't'), ('appointment_system_web_access', 'f'),
                               ('appointment_system_worker_access', 'f'), ('appointment_system_company_access', 'f'),
                               ('appointment_system_maintenance_access', 'f')):
            self.assertEqual(self.db.scalar('SELECT has_table_privilege(' + literal(login) +
                                            ",'appointment_system.receipt_counters','SELECT');"), allowed, login)


PAIR = ['second_person', 'birth_date', 'birth_time']


class SecondPerson(SettingsV3Fixture):
    INSTANT = "'2026-12-10T10:00:00+05:30'::timestamptz"

    def reasons(self, cases, *, older=False):
        """Each case's reason from the running function (and, with `older`, from 043's) in one session."""
        rows = ','.join('(' + str(n) + ',' + literal(spec) + '::jsonb,' + literal(request) + '::jsonb,' + literal(required) +
                        '::jsonb)' for n, (spec, request, required) in enumerate(cases))
        prefix = older_function('043', 'checkout_details_reason', 'reason_043') if older else ''
        compare = ",'older',pg_temp.reason_043(spec,request,required," + self.INSTANT + ')' if older else ''
        return self.db.value(prefix + "SELECT jsonb_agg(jsonb_build_object('n',n,'now',appointment_system.checkout_details_reason("
                             'spec,request,required,' + self.INSTANT + ')' + compare + ') ORDER BY n) FROM (VALUES ' + rows +
                             ') c(n,spec,request,required);')

    def visitor(self, **changes):
        value = {'full_name': 'Synthetic Visitor', 'phone': '+919876543212', 'normalization_version': 3,
                 'birth_date': '1990-04-12', 'birth_time': '06:30', 'birth_place': 'Synthetic town', 'notes': ''}
        value.update(changes)
        return {key: item for key, item in value.items() if item is not ...}

    def test_b5_without_a_second_person_it_answers_as_043_did(self):
        specs = [base(), base() | {'site': dict(base()['site'], birth_details=False)},
                 base() | {'required_contacts': []}, base() | {'booking_verification': {'email': True, 'sms': False}}]
        requests = [self.visitor(), self.visitor(full_name='A'), self.visitor(full_name='  Synthetic  '),
                    self.visitor(full_name='Bad\x01name'), self.visitor(full_name=7), self.visitor(email='v@example.test'),
                    self.visitor(email='not an email'), self.visitor(phone='9876543212'), self.visitor(phone=...),
                    self.visitor(birth_date='2999-01-01'), self.visitor(birth_date='1990-02-30'),
                    self.visitor(birth_date='19900412'), self.visitor(birth_time='24:00'), self.visitor(birth_time=''),
                    self.visitor(birth_place='x' * 201), self.visitor(notes='x' * 4001), self.visitor(birth_date=...),
                    self.visitor(normalization_version=4), self.visitor(normalization_version=2),
                    self.visitor(verification_grant='g'), self.visitor(birth_place=7), self.visitor(notes=None)]
        required = [[], ['birth_date', 'birth_time'], ['birth_date', 'birth_time', 'birth_place'], ['notes']]
        cases = [(spec, request, need) for spec in specs for request in requests for need in required]
        answers = self.reasons(cases, older=True)
        self.assertEqual(len(answers), len(specs) * len(requests) * len(required))
        for answer in answers:
            self.assertEqual(answer.get('now'), answer.get('older'), cases[answer['n']][1:])
        self.assertGreater(len({answer.get('now') for answer in answers}), 2)

    def test_b5_the_second_person_s_matrix(self):
        two = {'name': 'Second Person', 'birth_date': '1992-06-01', 'birth_time': '07:15', 'birth_place': 'Second town'}
        quiet = base() | {'site': dict(base()['site'], birth_details=False)}
        cases = [
            (base(), self.visitor(person2=two), PAIR, None),
            (base(), self.visitor(person2=None), ['birth_date'], None),
            (base(), self.visitor(person2=two), ['birth_date'], 'invalid_details'),  # not a pair service
            (base(), self.visitor(person2='Second'), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, age=30)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, name='S')), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, name='x' * 101)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, name='Bad\nname')), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, name=7)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_date='2999-01-01')), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_date='1992-02-30')), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_date=19920601)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_time='7:15')), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_place='x' * 201)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2=dict(two, birth_place=7)), PAIR, 'invalid_details'),
            (base(), self.visitor(person2={key: value for key, value in two.items() if key != 'name'}), PAIR,
             'preparation_required'),
            (base(), self.visitor(person2=dict(two, name='  ')), PAIR, 'preparation_required'),
            (base(), self.visitor(person2=dict(two, birth_time='')), PAIR, 'preparation_required'),
            (base(), self.visitor(), PAIR, 'preparation_required'),
            (base(), self.visitor(person2={'name': 'Second Person'}), ['second_person'], None),
            (quiet, self.visitor(person2={'name': 'Second Person'}), ['second_person'], None),
            (quiet, self.visitor(person2=two), ['second_person'], 'option_unavailable'),
            (quiet, self.visitor(person2={'name': 'Second Person', 'birth_place': ''}), ['second_person'], None),
        ]
        answers = self.reasons([case[:3] for case in cases])
        for answer, case in zip(answers, cases):
            self.assertEqual(answer.get('now'), case[3], case[1].get('person2'))

    def test_b5_the_preparation_kept(self):
        two = {'name': 'Second Person', 'birth_date': '1992-06-01', 'birth_time': '', 'birth_place': None}
        request = self.visitor(person2=two, notes='About work')

        def kept(spec, required, value=request):
            return self.db.value('SELECT appointment_system.checkout_preparation(' + literal(spec) + '::jsonb,' +
                                 literal(required) + '::jsonb,' + literal(value) + '::jsonb);')
        four = {'birth_date': '1990-04-12', 'birth_time': '06:30', 'birth_place': 'Synthetic town', 'notes': 'About work'}
        self.assertEqual(kept(base(), ['birth_date']), four)
        self.assertEqual(kept(base(), PAIR), four | {'person2': {'name': 'Second Person', 'birth_date': '1992-06-01',
                                                                 'birth_time': ''}})
        quiet = base() | {'site': dict(base()['site'], birth_details=False)}
        self.assertEqual(kept(quiet, ['second_person']), four | {'person2': {'name': 'Second Person'}})
        self.assertEqual(kept(base(), PAIR, self.visitor(notes='About work')), four)
        self.assertEqual(set(kept(base(), [], self.visitor(extra='x', notes='About work'))), set(four))

    def test_b5_no_sheets_cell_holds_her_birth_details(self):
        person2 = {'name': 'Second Person', 'birth_date': '1992-06-01', 'birth_time': '07:15', 'birth_place': 'Second town'}

        def held(values, skip=None, who=person2):
            return self.db.scalar('SELECT appointment_system.sheet_row_has_person2_birth(' + literal(values) + '::jsonb,' +
                                  literal(who) + '::jsonb,' + ('NULL' if skip is None else "ARRAY" + str(skip) + '::integer[]') + ');')
        self.assertEqual(held(['48271953', 'Synthetic Visitor', '1990-04-12']), 'f')
        self.assertEqual(held(['48271953', ' 1992-06-01 ']), 't')
        self.assertEqual(held(['x', 'Second town']), 't')
        self.assertEqual(held(['x', '07:15']), 't')
        self.assertEqual(held(['2026-12-17', '07:15'], [1]), 'f')  # the consultation's own time may equal hers
        self.assertEqual(held(['Second Person']), 'f')  # her name is not a birth detail
        self.assertEqual(held(['', '07:15'], None, {'name': 'Second Person', 'birth_time': ''}), 'f')
        self.assertEqual(held([1992, None]), 'f')
        self.assertEqual(held(['07:15'], None, None), 'f')
        for name in ('entry_assign_sheet_row(text,uuid,jsonb)',
                     'approve_sheet_projection(text,text,uuid,uuid,bigint,jsonb,text,text)'):
            self.assertIn('sheet_row_has_person2_birth', self.db.scalar(
                "SELECT pg_get_functiondef('appointment_system." + name + "'::regprocedure);"), name)


class Lookup(Facts):
    """B6: by the asked-about name, another booking's name on the number, the second person's name; never another
    number's, in the list and in the detail."""

    def lookup(self, name, phone, reference=None):
        epoch = literal(self.db.scalar('SELECT activation_epoch FROM appointment_system.control_product_state;'))
        return self.db.value('SELECT appointment_system.booking_details(' + literal(name) + ',' + literal(phone) + ',' + epoch +
                             ',' + literal(reference) + ',NULL,NULL,NULL,NULL);', role=WEB)

    def listed(self, name, phone):
        return sorted(item['request_id'] for item in self.lookup(name, phone)['items'])

    def test_b6_the_name_rule(self):
        mine = self.held()
        request = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(mine) + ';')
        terms = self.booking(mine)
        prep = dict(terms['preparation'], person2={'name': 'Second Person'})
        theirs = self.copy(mine, full_name='Other Name', preparation=prep)
        elsewhere = self.copy(mine, phone='+919876543299')
        requests = {item: self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(item) + ';')
                    for item in (theirs, elsewhere)}
        both = sorted([request, requests[theirs]])
        phone = '+919876543212'
        self.assertEqual(self.listed('Synthetic Visitor', phone), both)
        self.assertEqual(self.listed('other name', phone), both)
        self.assertEqual(self.listed('SECOND  person', phone), both)
        self.assertEqual(self.listed('Nobody Here', phone), [])
        self.assertEqual(self.listed('Synthetic Visitor', '+919876543299'), [requests[elsewhere]])
        self.assertNotIn(requests[elsewhere], self.listed('Synthetic Visitor', phone))
        for item in self.lookup('Second Person', phone)['items']:
            self.assertTrue(NUMBER.fullmatch(item['booking_number']))
            self.assertEqual(item['service_id'], 'asha-first')
        # The detail: another booking's on the number, never another number's.
        self.assertEqual(self.lookup('Synthetic Visitor', phone, requests[theirs])['booking']['booking_number'],
                         self.row(theirs)['number'])
        self.assertIsNone(self.lookup('Synthetic Visitor', phone, requests[elsewhere])['booking'])
        self.assertIsNone(self.lookup('Nobody Here', phone, request)['booking'])
        self.assertEqual(self.lookup('x', phone), {'code': 'invalid_name'})


class Backfill(Facts):
    """B7: 052's backfill numbers each format 3 booking made before it, with its document's first language."""

    def test_b7_the_backfill(self):
        source = self.held()
        block = migration('052')
        start = block.index('DO $backfill$')
        block = block[start:block.index('END $backfill$;', start) + len('END $backfill$;')]
        before = self.row(source)
        made = json.loads(self.db.scalar(
            'BEGIN;ALTER TABLE appointment_system.bookings DROP CONSTRAINT bookings_format_3_facts;'
            'ALTER TABLE appointment_system.bookings DISABLE TRIGGER zz_booking_facts;'
            'UPDATE appointment_system.bookings SET booking_number=NULL,language=NULL WHERE id=' + literal(source) + ';' +
            block + 'ALTER TABLE appointment_system.bookings ENABLE TRIGGER zz_booking_facts;'
            "SELECT jsonb_build_object('number',booking_number,'language',language) FROM appointment_system.bookings WHERE id=" +
            literal(source) + ';ROLLBACK;'))
        self.assertTrue(NUMBER.fullmatch(made['number']))
        self.assertNotEqual(made['number'], before['number'])
        self.assertEqual(made['language'], 'hi')  # the document's first language
        self.assertEqual(self.row(source), before)  # rolled back


if __name__ == '__main__':
    import unittest
    unittest.main()
