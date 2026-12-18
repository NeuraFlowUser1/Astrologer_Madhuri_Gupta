"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §C1, §L S1.7; chunk 03's pass 2, after 073): an old
booking's Sheet rows keep their birth cells. All invented.

The version 1/2 clause of ledger rows P2 C1 and L S1.7, golden on the shared old-row fixture (`tests/old_rows.py`): a
paid booking as the hand-over imported it, with the birth details 1.x asked for, on a database whose saved document is
format 3 (a moved website). Its history row (from the running `booking_snapshot`, through 1.x's own reader
`sheet_values`) is taken by the running `entry_assign_sheet_row` (052) exactly as given, birth cells and all, and its
'Appointments' row (from the running claim's snapshot, through `values_for`) is approved by the running
`approve_sheet_projection` (052) with 21 cells. The format 3 refusals are `test_sql_owed_p2_sheets`'s; here the control
is the same old row with the format 3 mark put on its job, which the guard then refuses.
"""
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from appointment_system import configuration
from appointment_system.google_records import sheet_values
from appointment_system.serialization import fingerprint
from appointment_system.sheet_projection import BOOKING_HEADERS, values_for
from tools.checks.sql_target import SQLTarget
from . import old_rows
from .test_v12_old_rows import format_3_profile

BIRTH = {'birth_date': '1992-03-04', 'birth_time': '05:30', 'birth_place': 'Synthetic town'}


class OldBookingSheetRowsSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.template = old_rows.template(cls.target, 'abs_t1v12')
        cls.addClassCleanup(old_rows.drop, cls.target, cls.template)

    def setUp(self):
        name = old_rows.database(self.target, self.template, 'abs_t1v12')
        self.addCleanup(old_rows.drop, self.target, name)
        self.connection = psycopg.connect(host=self.target.native_socket(), dbname=name, user='postgres', autocommit=True)
        self.addCleanup(self.connection.close)
        old_rows.retained_source(self.connection)
        self.booking, imported = old_rows.historical_booking()
        for table, rows in imported:
            if table == 'bookings':
                rows[0]['preparation'] = dict(BIRTH)
        old_rows.hand_over(self.connection, imported, {})
        self.connection.execute('SELECT appointment_system.configure_worker_release(%s)', ('a' * 64,))

    def one(self, statement, parameters=()):
        return self.connection.execute(statement, parameters).fetchone()[0]

    def workbook(self, layout):
        self.connection.execute('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE')
        self.connection.execute(
            'INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,'
            "layout_version) VALUES('client','synthetic-subject','synthetic-client','synthetic_sheet','ready',1,%s)", (layout,))

    def history_job(self):
        """The booking's pending history job, its payload the running `booking_snapshot` (what 1.x queued)."""
        job = str(uuid4())
        self.connection.execute(
            "INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,payload) "
            "SELECT %s,b.id,'sheet_booking','client_sheet',b.revision,appointment_system.booking_snapshot(b.id) "
            'FROM appointment_system.bookings b WHERE b.id=%s', (job, self.booking))
        return {'id': job, 'payload': self.one('SELECT payload FROM appointment_system.delivery_jobs WHERE id=%s', (job,))}

    def assign(self, job, values):
        return self.one("SELECT appointment_system.entry_assign_sheet_row('client',%s,%s)", (job['id'], Jsonb(values)))

    def test_the_old_booking_is_old_by_its_own_row(self):
        snapshot = self.one('SELECT appointment_system.booking_snapshot(%s)', (self.booking,))
        self.assertNotIn('settings_version', snapshot['service_snapshot'])
        self.assertEqual(snapshot['preparation'], BIRTH)
        self.assertEqual(self.one('SELECT p.specification->\'version\' FROM appointment_system.intake_settings s '
                                  'JOIN appointment_system.booking_policies p ON p.version=s.policy_version'), 3)
        self.assertIsNone(self.one('SELECT p.specification->\'version\' FROM appointment_system.bookings b '
                                   'JOIN appointment_system.booking_policies p ON p.version=b.policy_version WHERE b.id=%s',
                                   (self.booking,)))

    def test_its_history_row_keeps_its_birth_cells(self):
        for layout, width in ((3, 33), (4, 36)):
            with self.subTest(layout=layout):
                self.workbook(layout)
                self.connection.execute('DELETE FROM appointment_system.delivery_jobs')
                job = self.history_job()
                values = sheet_values(job, layout)
                self.assertEqual(len(values), width)
                self.assertEqual(values[1:4], [job['id'], self.booking, '1'])
                self.assertEqual(values[14:17], list(BIRTH.values()))
                if layout == 4:
                    self.assertEqual(values[35], fingerprint(values[:35]))
                assigned = self.assign(job, values)
                self.assertIsNotNone(assigned)
                self.assertEqual(assigned['values'], values)
                self.assertEqual(self.one('SELECT values_json FROM appointment_system.sheet_rows WHERE job_id=%s', (job['id'],)),
                                 values)
                # The same call again answers the row it holds.
                self.assertEqual(self.assign(job, values), assigned)

    def test_the_format_3_mark_on_its_job_refuses_the_same_row(self):
        self.workbook(4)
        job = self.history_job()
        values = sheet_values(job, 4)
        self.connection.execute("UPDATE appointment_system.delivery_jobs SET payload=jsonb_set(payload,"
                                "'{service_snapshot,settings_version}','3') WHERE id=%s", (job['id'],))
        self.assertIsNone(self.assign(job, values))
        self.assertEqual(self.one('SELECT count(*) FROM appointment_system.sheet_rows'), 0)

    def test_its_appointments_row_keeps_21_cells_and_its_birth_cells(self):
        self.workbook(4)
        job = self.history_job()
        self.assertIsNotNone(self.assign(job, sheet_values(job, 4)))
        claimed = self.one("SELECT appointment_system.claim_sheet_projection('booking','client')")
        self.assertEqual(claimed['record_id'], self.booking)
        self.assertNotIn('settings_version', claimed['snapshot']['service_snapshot'])
        with patch.object(configuration, '_profile', format_3_profile()):
            values = values_for({'record_kind': 'booking', 'snapshot': claimed['snapshot']})
        self.assertEqual(len(values), len(BOOKING_HEADERS))
        self.assertEqual(len(values), 21)
        self.assertEqual(values[13:16], list(BIRTH.values()))
        self.assertEqual(values[20], '1')

        def approve(row):
            return self.one('SELECT appointment_system.approve_sheet_projection(%s,%s,%s,%s,%s,%s,%s,%s)',
                            (claimed['role'], claimed['record_kind'], claimed['record_id'], claimed['lease'],
                             claimed['sequence'], Jsonb(row), fingerprint(row), None))
        # An old booking has no number: a 22nd cell is refused, its own 21 approved, birth cells and all.
        self.assertEqual(approve(values + ['10000000']), 'invalid')
        self.assertEqual(approve(values), 'ok')
        self.assertEqual(self.one('SELECT approved_digest FROM appointment_system.sheet_current_records WHERE record_id=%s',
                                  (self.booking,)), fingerprint(values))


if __name__ == '__main__':
    unittest.main()
