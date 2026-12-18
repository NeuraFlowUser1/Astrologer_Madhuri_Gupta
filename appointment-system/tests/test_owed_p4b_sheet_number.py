"""Owed by P4 A5 (register `2026-11-24-v2-p4-end/tests-owed.md` §A5; chunk 03, lane T2): a format 3 'Appointments' row
is exactly 22 cells with `Booking number` last, and a format 3 installation's headers are 22. No database, no Google.

Extends `test_snapshot_readers_v3…test_sheet_rows_read_a_v3_booking` and `test_owed_p2_sheets.CurrentRows` (which pin
the row's cells) with what they do not reach: the headers (`sheet_layout.appointment_headers`,
`sheet_projection.definition`) for every layout; the header and the row agreeing cell by cell;
`booking_number_cell`'s refusals; a new four-tab workbook and a single tab made 22 columns wide (A1:V1); and one whole current-record write
(`run_projection_once`) putting 22 cells into A..V of its row. The SQL check that a v3 row is 22 cells with the
booking's own number at index 21 (052's `approve_sheet_projection`, kept by 078's re-made one) is read from the
migration in force to pin the same numbers.
"""
from pathlib import Path
from unittest import TestCase
from urllib.parse import unquote

from appointment_system.google_workspace import WorkspaceFailure, column_name
from appointment_system.serialization import fingerprint
from appointment_system.sheet_layout import BOOKING_NUMBER_HEADER, appointment_headers, booking_number_cell, prepare_named_tab
from appointment_system.sheet_projection import BOOKING_HEADERS, ENQUIRY_HEADERS, definition, values_for
from . import test_sheet_layout as layout_tests
from . import test_sheet_projection as projection_tests
from .test_owed_p2_sheets import fixed

RELEASE = Path(__file__).resolve().parents[1]
NUMBER = '48271953'


# Chunk 03 (plan section 8.1, RD-69, MR-12): the engine serves format 3 installations only, so `booking_format` reads no
# installation document any more (the per-row rule) and every case below runs on format 3 with no patch. The two cases of
# a version 1 or 2 installation left with it (`E/removed-tests.md`, lane VP); a 1.x tab's widening is
# `test_v12_old_rows`'s.


class Headers(TestCase):
    def test_a_format_3_installation_has_22_headers_with_the_number_last(self):
        headers = appointment_headers()
        for layout in (1, 2, 3, 4):
            with self.subTest(layout=layout):
                self.assertEqual(definition('booking', layout), ('Appointments', 4010, headers))
        self.assertEqual(len(headers), 22)
        self.assertEqual(headers, BOOKING_HEADERS + ['Booking number'])
        self.assertEqual((BOOKING_NUMBER_HEADER, headers.index(BOOKING_NUMBER_HEADER)), ('Booking number', 21))
        self.assertEqual(headers.count(BOOKING_NUMBER_HEADER), 1)
        self.assertEqual(column_name(len(headers)), 'V')

    def test_the_headers_are_a_fresh_list_each_time(self):
        # Appending to the answer (format 3 adds one) must never grow the shared module list.
        headers = appointment_headers()
        self.assertIsNot(headers, BOOKING_HEADERS)
        headers.append('extra')
        self.assertEqual(len(appointment_headers()), 22)
        self.assertEqual(len(BOOKING_HEADERS), 21)

    def test_the_enquiry_headers_do_not_change(self):
        self.assertEqual(definition('enquiry', 4), ('Enquiries', 4011, ENQUIRY_HEADERS))
        self.assertEqual(len(ENQUIRY_HEADERS), 14)
        self.assertNotIn(BOOKING_NUMBER_HEADER, ENQUIRY_HEADERS)


class RowMatchesHeaders(TestCase):
    def test_each_cell_sits_under_its_header(self):
        headers = appointment_headers()
        values = values_for({'record_kind': 'booking', 'snapshot': fixed()})
        self.assertEqual(len(values), len(headers))
        row = dict(zip(headers, values))
        self.assertEqual(row['Booking number'], NUMBER)
        self.assertEqual(row['Reference'], '9a8b7c6d-5e4f-4321-8a9b-0c1d2e3f4a5b')
        self.assertEqual(row['Revision'], '1')
        self.assertEqual((row['Birth date'], row['Birth time'], row['Birth place']), ('', '', ''))
        self.assertEqual(values[-1], NUMBER)
        self.assertEqual(values.count(NUMBER), 1)

    def test_the_number_is_the_snapshot_s_own_never_made_up(self):
        for number in ('10000000', '99999999', '12345678'):
            with self.subTest(number=number):
                self.assertEqual(values_for({'record_kind': 'booking', 'snapshot': fixed(booking_number=number)})[21], number)

    def test_booking_number_cell_refusals(self):
        for number in (None, '', '1234567', '123456789', '01234567', ' 48271953', '48271953 ', '48271953\n', '4827195a',
                       '４８２７１９５３', 48271953, 4.8271953e7, ['48271953']):
            with self.subTest(number=number):
                with self.assertRaises(WorkspaceFailure) as raised:
                    booking_number_cell({'booking_number': number})
                self.assertEqual(str(raised.exception), 'google_row_invalid')
        for snapshot in (None, [], 'booking_number', ('booking_number', NUMBER), {}):
            with self.subTest(snapshot=snapshot), self.assertRaises(WorkspaceFailure):
                booking_number_cell(snapshot)
        self.assertEqual(booking_number_cell({'booking_number': NUMBER}), NUMBER)

    def test_a_bad_number_stops_the_whole_row(self):
        for number in ('1234567', None, 48271953):
            with self.subTest(number=number), self.assertRaises(WorkspaceFailure) as raised:
                values_for({'record_kind': 'booking', 'snapshot': fixed(booking_number=number)})
            self.assertEqual(str(raised.exception), 'google_row_invalid')


class SqlAgrees(TestCase):
    def test_052_checks_the_same_22_cells_and_index_21(self):
        marker = 'FUNCTION appointment_system.approve_sheet_projection'
        defining = [path for path in sorted((RELEASE / 'engine/appointment_system/migrations').glob('*.sql'))
                    if marker in path.read_text()]
        # The definition in force is the last migration's: 078's, re-made from 052's with only the booker's-name guard
        # added (B4, RD-79); the 22 cells and index 21 checked below are 052's, unchanged.
        self.assertEqual([path.name for path in defining][-2:],
                         ['052_format_3_booking_facts.sql', '078_payment_choice_accounts_and_people.sql'])
        text = defining[-1].read_text()
        body = text[text.rindex(marker):]
        body = body[:body.index('END $function$;')]  # 078 is re-made from the running definition (`$function$`).
        self.assertIn("CASE WHEN v3 THEN 22 ELSE 21 END", body)
        self.assertIn("p_values->>21 IS DISTINCT FROM (SELECT b.booking_number", body)
        self.assertIn("p_values->>20 IS DISTINCT FROM chosen.snapshot->>'revision'", body)
        headers = appointment_headers()
        self.assertEqual((len(headers), headers.index(BOOKING_NUMBER_HEADER), headers.index('Revision')), (22, 21, 20))


class Workbook(TestCase):
    """A new four-tab workbook (layout 4) through `Workspace.prepare_workbook`, with test_sheet_layout's pretend Sheets."""

    def fixture(self):
        fixture = layout_tests.FourTabWorkbook('test_new_workbook_uses_four_tabs_and_batched_literal_headers_without_duplicate_creation')
        fixture.setUp()
        return fixture

    def tab(self, fixture, title):
        return next(tab for tab in fixture.tabs if tab['title'] == title)

    def test_format_3_makes_the_appointments_tab_22_columns_with_the_number_header(self):
        fixture = self.fixture()
        fixture.prepare()
        self.assertEqual(self.tab(fixture, 'Appointments')['gridProperties']['columnCount'], 22)
        self.assertEqual(fixture.cells["'Appointments'!A1:V1"], [BOOKING_HEADERS + ['Booking number']])
        self.assertNotIn("'Appointments'!A1:U1", fixture.cells)
        self.assertEqual(fixture.cells["'Enquiries'!A1:N1"], [ENQUIRY_HEADERS])
        # A second preparation finds the 22 headers in place and writes nothing.
        before = len(fixture.requests)
        fixture.prepare()
        self.assertTrue(all(request.method == 'GET' for request in fixture.requests[before:]))

    def test_a_single_tab_is_made_22_wide(self):
        fixture = self.fixture()
        title = prepare_named_tab(fixture.workspace(), 'synthetic_sheet', fixture.saved['intent'], 'Appointments', 4010,
                                  appointment_headers())
        self.assertEqual(title, 'Appointments')
        self.assertEqual(self.tab(fixture, 'Appointments')['gridProperties']['columnCount'], 22)
        self.assertEqual(fixture.cells["'Appointments'!A1:V1"][0][-1], 'Booking number')


class CurrentRecordWrite(TestCase):
    """One booking's current row written by `run_projection_once` with test_sheet_projection's pretend Sheets."""

    def test_a_format_3_booking_is_written_as_22_cells_into_a_to_v(self):
        fixture = projection_tests.CurrentSheets('test_lost_successful_reply_is_read_back_without_another_write')
        fixture.setUp()
        fixture.job['snapshot'] = fixed()
        expected = values_for(fixture.job)
        outcome = fixture.run_once()
        self.assertEqual(outcome, {'processed': 1, 'retry': False, 'attention': False})
        self.assertEqual(len(expected), 22)
        self.assertEqual(fixture.cells, [expected])
        puts = [request for request in fixture.requests if request.method == 'PUT']
        self.assertEqual(len(puts), 1)
        self.assertTrue(unquote(puts[0].url.path).endswith("/values/'Appointments'!A24:V24"))
        job, values, digest, observed = fixture.store.approve_sheet_projection.call_args.args
        self.assertEqual((len(values), values[21], digest, observed), (22, NUMBER, fingerprint(expected), None))
        self.assertEqual(fixture.store.finish_sheet_projection.call_args.args[1:], (fingerprint(expected), None, False))
