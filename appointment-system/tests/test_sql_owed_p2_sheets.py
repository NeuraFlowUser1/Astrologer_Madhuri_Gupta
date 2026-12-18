"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §C1, §L S1.7): the database refuses a format 3 booking's
Sheet row with any birth cell filled, recognising format 3 by the job's frozen snapshot or by the saved policy. All
invented.

Chunk 03's ledger rows P2 C1 and L S1.7 (format 3; the version 1/2 survey of the old rows is the second pass's), against
the running `entry_assign_sheet_row` and `approve_sheet_projection` (052), on `BookingFixture`'s format 3 installation.
Since lane VR's format 3 fixture (chunk 03) the booking is format 3 from its birth, so
both marks are on and the visitor gives no birth details: her birth cells are written into the row here, and each
recognition path is proved alone by taking the other mark off; with both off the same row is the control.
"""
from appointment_system.google_records import sheet_values
from appointment_system.serialization import fingerprint
from appointment_system.sheet_projection import values_for
from tools.checks.sql_target import literal
from .sql_store import IsolatedStore
from .test_sql_booking import BookingFixture

BIRTH = {'birth_date': '1992-03-04', 'birth_time': '05:30', 'birth_place': 'Synthetic town'}


class SheetGuardSQL(BookingFixture):
    """On the fixture's own format 3 installation (072 refuses the version 1 document `test_sql_sheet_projection`'s own
    database was set up with)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.restore = lambda: None
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                    'UPDATE appointment_system.sheet_projection_turns SET last_was_current=false;')
        self.worker = IsolatedStore(self.db, 'abs_worker')

    def workbook(self, layout):
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                    "INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,layout_version) "
                    "VALUES('client','synthetic-subject','synthetic-client','synthetic_sheet','ready',1," + str(layout) + ');')

    def job(self, layout):
        """A paid format 3 booking and its claimed history job."""
        self.workbook(layout)
        booking = self.booking()
        self.assertEqual(self.start_order(booking), 't')
        self.assertEqual(self.record_order(booking), 'ready')
        self.assertEqual(self.capture(booking), 'confirmed')
        job = self.worker.claim_google_delivery('client_sheet')
        self.assertIsNotNone(job)
        self.assertEqual(job['payload']['service_snapshot']['settings_version'], 3)
        return booking, job

    def off_snapshot(self, job=None):
        """The snapshot mark taken off: the job's frozen snapshot (history) or the record's (current) without its version."""
        if job is not None:
            self.db.sql("UPDATE appointment_system.delivery_jobs SET payload=payload #- '{service_snapshot,settings_version}' "
                        'WHERE id=' + literal(job['id']) + ';')
        else:
            self.db.sql("UPDATE appointment_system.sheet_current_records SET snapshot=snapshot #- '{service_snapshot,settings_version}' "
                        "WHERE record_kind='booking';")

    def off_policy(self, booking):
        """The policy mark taken off: the booking's saved policy read as a version 2 document, put back after."""
        version = self.db.scalar('SELECT policy_version FROM appointment_system.bookings WHERE id=' + literal(booking['booking']) + ';')
        saved = self.db.value('SELECT specification FROM appointment_system.booking_policies WHERE version=' + literal(version) + ';')
        self.assertEqual(saved['version'], 3)
        restore = 'UPDATE appointment_system.booking_policies SET specification=' + literal(saved) + '::jsonb WHERE version=' + literal(version) + ';'
        self.addCleanup(self.db.sql, restore)
        self.restore = lambda: self.db.sql(restore)
        self.db.sql("UPDATE appointment_system.booking_policies SET specification=jsonb_set(specification,'{version}','2') "
                    'WHERE version=' + literal(version) + ';')

    @staticmethod
    def sealed(row, layout):
        return row[:-1] + [fingerprint(row[:-1])] if layout == 4 else row

    def born(self, values, cells, layout):
        """The row with her birth cells written in (format 3 never fills them)."""
        self.assertEqual([values[index] for index in cells], ['', '', ''])
        row = list(values)
        for index, value in zip(cells, BIRTH.values()):
            row[index] = value
        return self.sealed(row, layout)

    def rows(self):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.sheet_rows;'))

    def variants(self, values, cells, layout):
        """The row with each birth cell alone filled, then with none: the layout 4 hash always matches the row."""
        def sealed(row):
            return self.sealed(row, layout)
        blank = list(values)
        for index in cells:blank[index] = ''
        alone = []
        for index in cells:
            one = list(blank)
            one[index] = values[index]
            alone.append(sealed(one))
        return alone, sealed(blank)

    def test_a_history_row_with_a_birth_cell_is_refused_by_either_mark(self):
        for layout in (3, 4):
            for mark in ('snapshot', 'policy'):
                with self.subTest(layout=layout, mark=mark):
                    self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
                    booking, job = self.job(layout)
                    values = self.born(sheet_values(job, layout), (14, 15, 16), layout)
                    self.off_policy(booking) if mark == 'snapshot' else self.off_snapshot(job)
                    alone, blank = self.variants(values, (14, 15, 16), layout)
                    for row in alone + [values]:
                        self.assertIsNone(self.worker.assign_sheet_row('client', job, row))
                    self.assertEqual(self.rows(), 0)
                    assigned = self.worker.assign_sheet_row('client', job, blank)
                    self.assertIsNotNone(assigned)
                    self.assertEqual(assigned['values'][14:17], ['', '', ''])
                    self.assertEqual(self.rows(), 1)
                    self.restore()

    def test_with_both_marks_off_the_same_row_is_the_control(self):
        booking, job = self.job(4)
        values = self.born(sheet_values(job, 4), (14, 15, 16), 4)
        self.off_policy(booking)
        self.off_snapshot(job)
        assigned = self.worker.assign_sheet_row('client', job, values)
        self.assertIsNotNone(assigned)
        self.assertEqual(assigned['values'][14:17], list(BIRTH.values()))

    def current(self, mark):
        """The 'Appointments' record of a format 3 booking, claimed, with the other mark taken off."""
        booking, job = self.job(4)
        self.assertIsNotNone(self.worker.assign_sheet_row('client', job, sheet_values(job, 4)))
        if mark == 'snapshot':
            self.off_policy(booking)
        claimed = self.worker.claim_sheet_projection('booking', 'client')
        self.assertIsNotNone(claimed)
        if mark == 'policy':
            # The claim builds the record's snapshot from the booking; the mark comes off the snapshot it holds.
            self.off_snapshot()
        return booking, claimed

    def approve(self, claimed, values):
        return self.worker.approve_sheet_projection(claimed, values, fingerprint(values), None)

    def test_a_current_row_with_a_birth_cell_is_invalid_by_either_mark(self):
        for mark in ('snapshot', 'policy'):
            with self.subTest(mark=mark):
                self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
                booking, claimed = self.current(mark)
                filled = values_for({'record_kind': 'booking', 'snapshot': claimed['snapshot']})
                self.assertEqual(len(filled), 22)
                self.assertEqual(filled[-1], self.db.scalar('SELECT booking_number FROM appointment_system.bookings WHERE id=' +
                                                            literal(booking['booking']) + ';'))
                filled = self.born(filled, (13, 14, 15), 3)
                alone, blank = self.variants(filled, (13, 14, 15), 3)
                for row in alone + [filled]:
                    self.assertEqual(self.approve(claimed, row), 'invalid')
                # The mark is seen: a format 3 row is 22 cells, its number last, so the blanked row of 21 is refused and the
                # blanked row of 22 approved. Each refused row above differs from it in its birth cells alone.
                self.assertEqual(self.approve(claimed, blank[:21]), 'invalid')
                self.assertEqual(self.approve(claimed, blank), 'ok')
                self.restore()
