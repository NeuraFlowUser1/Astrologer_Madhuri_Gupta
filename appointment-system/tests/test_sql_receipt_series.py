"""Chunk 04, A3 (RD-90; plan `chunk-04-every-websites-needs.md` §4 A3, build map 11 §3.2): receipt numbers run per receipt
prefix and financial year, on a real database, all invented.

A format 3 booking paid online gets its receipt number when its payment is accepted (076 `booking_facts_guard`, re-made
by lane S under S-1: the counter keyed by the frozen seller's `receipt_prefix`). Two people who share one seller share
one series, so no number repeats; two prefixes run two series; the number is unique across the website (076's index on
`receipt_number`). India's tax invoice rule (CGST Rules 2017, rule 46(b): a consecutive serial number of at most sixteen
characters, in one or more series, unique for a financial year) is what one series per seller serves.
"""
from tools.checks.sql_target import literal
from .settings_v3_cases import seller
from .sql_settings_v3 import WEB
from .test_sql_owed_p3_accounts import AccountFixture

YEAR = "appointment_system.receipt_financial_year(now())"


class SeriesFixture(AccountFixture):
    """Asha and Bina on their own accounts; `seller_of` gives Bina a seller."""

    def seller_of(self, who, details):
        for entry in self.document['providers']:
            if entry['id'] == who:
                entry['seller'] = details
        self.use(self.document)

    def paid_number(self, who, start, tag, day=2):
        service_id = who + '-first'
        merchant = 'SyntheticMerchant' + ('' if who == 'asha' else who.capitalize())
        draft = self.draft(start=self.at(start, self.local_day(day)), service_id=service_id, promise=self.promise(who, service_id))
        answer = self.reserve(draft)
        self.assertEqual(answer['code'], 'reserved', answer)
        booking = answer['booking_id']
        pair = literal(draft['context']) + ',' + literal(booking)
        order, payment = 'order_' + tag, 'pay_' + tag
        self.assertEqual(self.db.scalar('SELECT appointment_system.start_order_creation(' + pair + ');', role=WEB), 't')
        self.assertEqual(self.db.scalar('SELECT appointment_system.record_order_creation(' + pair + ',' + literal(merchant) +
                                        ",'test','fixture'," + literal(order) + ');', role=WEB), 'ready')
        self.assertEqual(self.db.scalar('SELECT appointment_system.observe_payment(' + pair + ',' + literal(merchant) + ",'test','fixture'," +
                                        literal(payment) + ',' + literal(order) + ",'" + 'a' * 64 + "','captured',60000,'INR',0,true);",
                                        role=WEB), 'confirmed')
        return self.db.scalar('SELECT receipt_number FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')

    def year(self):
        return self.db.scalar('SELECT ' + YEAR + ';')

    def counters(self):
        return self.db.value("SELECT coalesce(jsonb_object_agg(receipt_prefix,last_number),'{}'::jsonb) FROM appointment_system.receipt_counters "
                             'WHERE financial_year=' + YEAR + ';')


class ReceiptSeriesSQL(SeriesFixture):
    def setUp(self):
        super().setUp()
        self.db.sql('TRUNCATE appointment_system.receipt_counters;')

    def test_one_seller_shared_by_two_people_runs_one_series(self):
        self.seller_of('bina', seller())
        numbers = [self.paid_number('asha', '10:00', 'SeriesA1'), self.paid_number('bina', '10:30', 'SeriesB1'),
                   self.paid_number('asha', '11:00', 'SeriesA2')]
        year = self.year()
        self.assertEqual(numbers, ['AS/%s/0001' % year, 'AS/%s/0002' % year, 'AS/%s/0003' % year])
        self.assertEqual(self.counters(), {'AS': 3})

    def test_two_prefixes_run_two_series(self):
        self.seller_of('bina', seller(legal_name={'hi': 'बीना वर्मा', 'en': 'Bina Verma'}, email='bina@example.test',
                                      phone='+919800000002', receipt_prefix='BV'))
        numbers = [self.paid_number('asha', '10:00', 'TwoA1'), self.paid_number('bina', '10:30', 'TwoB1'),
                   self.paid_number('bina', '10:30', 'TwoB2', day=3)]
        year = self.year()
        self.assertEqual(numbers, ['AS/%s/0001' % year, 'BV/%s/0001' % year, 'BV/%s/0002' % year])
        self.assertEqual(self.counters(), {'AS': 1, 'BV': 2})

    def test_a_receipt_number_is_unique_across_the_website(self):
        self.seller_of('bina', seller())
        number = self.paid_number('asha', '10:00', 'OnceA1')
        other = self.paid_number('bina', '10:30', 'OnceB1')
        self.assertNotEqual(number, other)
        # A second row carrying the same number is refused by the index, whoever's booking it is.
        result = self.db.sql("BEGIN;SET LOCAL session_replication_role=replica;UPDATE appointment_system.bookings SET receipt_number=" +
                             literal(number) + ' WHERE receipt_number=' + literal(other) + ';COMMIT;', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bookings_receipt_number_key', result.stderr)
