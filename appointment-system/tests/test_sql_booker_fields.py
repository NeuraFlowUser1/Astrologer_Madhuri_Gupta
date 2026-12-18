"""Chunk 04, B4 (RD-79; plan `chunk-04-every-websites-needs.md` §8 B4, build map 11 §5.1): the booker's name, the relation,
the patient's age and the guardian at the format 3 checkout (078 `entry_reserve_checkout_v3`) and in the Google Sheets
guard (078 `approve_sheet_projection`), on a real database, all invented.

The booker's name and relation come only with `booking_for: other`; the age only while the website asks it (`ages`);
under `ages.adult_from` the booking is for someone else, by a named booker who agrees as the parent or guardian
(`guardian: true`), else `guardian_required`. Stored on the booking (076's columns), the guardian's agreement as the
checkout's instant and only for a child. A Sheets row never holds the booker's name (the D-104 guard extended).
"""
from appointment_system.google_records import sheet_values
from appointment_system.serialization import fingerprint
from appointment_system.sheet_projection import values_for
from tools.checks.sql_target import literal
from .sql_settings_v3 import ABSENT, BookingV3Fixture
from .sql_store import IsolatedStore

OTHER = {'booking_for': 'other', 'declaration': True}
RELEASE = 'b' * 64


class BookerFixture(BookingV3Fixture):
    def ages(self, asked=True, adult_from=18):
        self.document['ages'] = {'asked': asked, 'adult_from': adult_from}
        self.use(self.document)

    def other(self, day=2, **changes):
        return self.draft(start=self.at('10:00', self.local_day(day)), **(OTHER | changes))

    def stored(self, booking):
        row = self.booking(booking)
        return {key: row[key] for key in ('booking_for', 'booker_name', 'relation', 'age_years')} | {'guardian': row['guardian_at'] is not None}


class BookerNameSQL(BookerFixture):
    def test_someone_else_s_booking_keeps_the_booker_and_the_relation(self):
        answer = self.reserve(self.other(booker_name='  Ravi Mehta ', relation='spouse'))
        self.assertEqual(answer['code'], 'reserved', answer)
        self.assertEqual(self.stored(answer['booking_id']),
                         {'booking_for': 'other', 'booker_name': 'Ravi Mehta', 'relation': 'spouse', 'age_years': None, 'guardian': False})

    def test_each_is_optional_for_an_adult(self):
        for day, changes in ((2, {}), (3, {'booker_name': 'Ravi Mehta'}), (4, {'relation': 'friend'})):
            with self.subTest(changes=changes):
                self.assertEqual(self.reserve(self.other(day, **changes))['code'], 'reserved')

    def test_bad_values_and_a_self_booking_s_booker_are_invalid_details(self):
        for changes in ({'booker_name': 'R'}, {'booker_name': ' R '}, {'booker_name': 'x' * 101}, {'booker_name': 'Ravi\u0007'},
                        {'booker_name': 7}, {'relation': 'cousin'}, {'relation': 1}, {'guardian': False}, {'guardian': 'true'},
                        {'guardian': 1}):
            with self.subTest(changes=changes):
                self.refused_booking(self.other(**changes), 'invalid_details')
        for changes in ({'booker_name': 'Ravi Mehta'}, {'relation': 'parent'}):
            with self.subTest(self_booking=changes):
                self.refused_booking(self.draft(**changes), 'invalid_details')

    def test_null_members_are_absent(self):
        answer = self.reserve(self.other(booker_name=None, relation=None, age_years=None, guardian=None))
        self.assertEqual(answer['code'], 'reserved', answer)
        self.assertEqual(self.stored(answer['booking_id'])['booker_name'], None)


class LookupSQL(BookerFixture):
    """B4: the visitor's lookup answers (052/056 `booking_details`, the list and the opened booking) and the receipt facts
    never carry the booker, the relation, the age or the guardian's agreement."""

    def test_the_lookup_and_the_receipt_name_no_booker(self):
        self.ages()
        draft = self.other(booker_name='Ravi Mehta', relation='parent', age_years=9, guardian=True)
        answer = self.reserve(draft)
        self.assertEqual(answer['code'], 'reserved', answer)
        epoch = self.db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')
        args = [draft['payload']['full_name'], draft['payload']['phone'], epoch, None, None, None, None, None]
        listed = self.db.value('SELECT appointment_system.booking_details(' + ','.join(literal(x) for x in args) + ');', role='appointment_system_web')
        self.assertEqual(len(listed['items']), 1)
        args[3] = draft['request']
        opened = self.db.value('SELECT appointment_system.booking_details(' + ','.join(literal(x) for x in args) + ');', role='appointment_system_web')
        facts = self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b WHERE b.id=' +
                              literal(answer['booking_id']) + ';')
        for label, value in (('list', listed), ('opened', opened), ('receipt', facts)):
            text = str(value)
            for word in ('Ravi Mehta', 'booker', 'relation', 'parent', 'age_years', 'guardian'):
                with self.subTest(answer=label, word=word):
                    self.assertNotIn(word, text)


class AgesSQL(BookerFixture):
    def test_the_age_and_the_guardian_only_while_the_website_asks(self):
        for changes in ({'age_years': 30}, {'guardian': True, 'booker_name': 'Ravi Mehta'}):
            with self.subTest(changes=changes):
                self.refused_booking(self.other(**changes), 'option_unavailable')
        self.ages(asked=False)
        self.refused_booking(self.other(age_years=30), 'option_unavailable')

    def test_an_asked_age_is_required_and_bounded(self):
        self.ages()
        for value in (ABSENT, -1, 121, 30.5, '30', True):
            with self.subTest(value=value):
                draft = self.other(age_years=value)
                answer = self.reserve(draft)
                self.assertEqual(answer, {'code': 'invalid_details', 'fields': ['age_years']})
                self.assertEqual(self.outcome(draft), 'rejected')
        for day, age in ((2, 0), (3, 120)):
            with self.subTest(age=age):
                changes = {'booker_name': 'Ravi Mehta', 'guardian': True} if age < 18 else {}
                answer = self.reserve(self.other(day, age_years=age, **changes))
                self.assertEqual((answer['code'], self.stored(answer['booking_id'])['age_years']), ('reserved', age))

    def test_an_adult_books_for_herself_with_her_age(self):
        self.ages()
        answer = self.reserve(self.draft(age_years=18))
        self.assertEqual(answer['code'], 'reserved', answer)
        self.assertEqual(self.stored(answer['booking_id']),
                         {'booking_for': 'self', 'booker_name': None, 'relation': None, 'age_years': 18, 'guardian': False})

    def test_a_child_is_booked_by_a_named_guardian_who_agrees(self):
        self.ages(adult_from=18)
        refused = ({'booking_for': 'self'}, OTHER, OTHER | {'booker_name': 'Ravi Mehta'}, OTHER | {'guardian': True},
                   OTHER | {'guardian': True, 'relation': 'parent'})
        for changes in refused:
            with self.subTest(changes=changes):
                self.refused_booking(self.draft(age_years=17, **changes), 'guardian_required')
        # An adult's own booking carries no guardian.
        self.refused_booking(self.draft(age_years=30, guardian=True), 'invalid_details')
        before = self.db.scalar('SELECT clock_timestamp();')
        answer = self.reserve(self.other(age_years=17, booker_name='Ravi Mehta', relation='parent', guardian=True))
        self.assertEqual(answer['code'], 'reserved', answer)
        self.assertEqual(self.stored(answer['booking_id']),
                         {'booking_for': 'other', 'booker_name': 'Ravi Mehta', 'relation': 'parent', 'age_years': 17, 'guardian': True})
        self.assertEqual(self.db.scalar('SELECT guardian_at>=' + literal(before) + "::timestamptz AND guardian_at<=clock_timestamp() "
                                        'FROM appointment_system.bookings WHERE id=' + literal(answer['booking_id']) + ';'), 't')

    def test_the_adult_age_follows_the_website(self):
        self.ages(adult_from=12)
        answer = self.reserve(self.draft(age_years=12))
        self.assertEqual(answer['code'], 'reserved', answer)
        self.refused_booking(self.draft(start=self.at('10:00', self.local_day(3)), age_years=11), 'guardian_required')
        # An adult's guardian tick is kept as the booker's statement, but no agreement time is stored.
        answer = self.reserve(self.other(4, age_years=40, booker_name='Ravi Mehta', guardian=True))
        self.assertEqual(self.stored(answer['booking_id'])['guardian'], False)


class SheetGuardSQL(BookerFixture):
    """The D-104 guard extended (B4): a format 3 'Appointments' row naming the booker in any cell but the patient's own name
    is refused (the record claimed as the worker claims it, `test_sql_owed_p2_sheets`' path)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.db.scalar('SELECT appointment_system.configure_worker_release(' + literal(RELEASE) + ');')
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                    'UPDATE appointment_system.sheet_projection_turns SET last_was_current=false;'
                    "INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,layout_version) "
                    "VALUES('client','synthetic-subject','synthetic-client','synthetic_sheet','ready',1,4);")
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;')
        self.worker = IsolatedStore(self.db, 'abs_worker')

    def claimed(self, **changes):
        """A paid booking's 'Appointments' record, claimed; its 22 cells as the worker makes them."""
        self.paid(**changes)
        job = self.worker.claim_google_delivery('client_sheet')
        self.assertIsNotNone(job)
        self.assertIsNotNone(self.worker.assign_sheet_row('client', job, sheet_values(job, 4)))
        claimed = self.worker.claim_sheet_projection('booking', 'client')
        self.assertIsNotNone(claimed)
        values = values_for({'record_kind': 'booking', 'snapshot': claimed['snapshot']})
        self.assertEqual(len(values), 22)
        return claimed, values

    def approve(self, claimed, values):
        return self.worker.approve_sheet_projection(claimed, values, fingerprint(values), None)

    def test_no_cell_holds_the_booker_s_name(self):
        claimed, values = self.claimed(booking_for='other', declaration=True, booker_name='Ravi Mehta', relation='spouse')
        self.assertNotIn('Ravi Mehta', values)
        for index in (4, 16, 17):
            with self.subTest(index=index):
                named = list(values)
                named[index] = ' Ravi Mehta '
                self.assertEqual(self.approve(claimed, named), 'invalid')
        # The patient's own name may be the same as the booker's (a parent and child of one name).
        same = list(values)
        same[3] = 'Ravi Mehta'
        self.assertEqual(self.approve(claimed, same), 'ok')

    def test_a_booking_without_a_booker_is_unaffected(self):
        claimed, values = self.claimed()
        noted = list(values)
        noted[16] = 'Ravi Mehta'
        self.assertEqual(self.approve(claimed, noted), 'ok')
