"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §C2, §C3): birth details stay out of a format 3 booking's
Sheet rows, and the one rule that says which bookings are format 3. All invented.

Chunk 03's ledger rows P2 C2 (format 3; the version 1/2 golden rows wait for the second pass) and C3 (`E/ledger.md`),
against `booking_format.format_3`, `google_records.sheet_values` and `sheet_projection.values_for`.
"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from appointment_system import booking_format, configuration, email_delivery, google_delivery, google_records, sheet_projection
from appointment_system.booking_format import format_3
from appointment_system.google_records import sheet_values
from appointment_system.google_workspace import WorkspaceFailure
from appointment_system.serialization import fingerprint
from appointment_system.sheet_projection import values_for
from .test_snapshot_readers_v3 import booking, booking_snapshot

JOB = '6f9b8a52-31c4-4d0e-9a57-0c2f1d8e4b11'
BIRTH = {'birth_date': '1992-03-04', 'birth_time': '05:30', 'birth_place': 'Prayagraj'}


def fixed(**changes):
    """One format 3 booking's snapshot with every changing value pinned, so its rows can be compared whole."""
    row = booking_snapshot(booking()) | {
        'id': '1d2c3b4a-5e6f-4a7b-8c9d-0e1f2a3b4c5d', 'request_id': '9a8b7c6d-5e4f-4321-8a9b-0c1d2e3f4a5b',
        'starts_at': '2026-12-15T05:30:00+00:00', 'ends_at': '2026-12-15T06:15:00+00:00', 'booking_number': '48271953',
        'created_at': '2026-12-08T08:00:00+00:00', 'policy_version': 'v3-policy'}
    row['preparation'] = BIRTH | {'notes': 'Second marriage question'}
    return row | changes


def v2(row):
    """The same booking as if its snapshot named no settings version."""
    copy = deepcopy(row)
    del copy['service_snapshot']['settings_version']
    return copy


def unread():
    """Chunk 03 (MR-12, RD-69): the rule has no installation arm, so the website's own document is never read."""
    return patch.object(configuration, 'business', side_effect=AssertionError('not read'))


class FormatThreeRule(TestCase):
    """C3: both halves of the rule, and every reader uses the same one."""

    def test_only_a_snapshot_naming_settings_version_3_is_format_3_whatever_the_installation(self):
        # Chunk 03 (MR-12, RD-69): the per-row rule, the twin of SQL's `settings_version`='3'; any other value is old.
        for named, expected in ((3, True), (2, False), (1, False), (None, False), ('3', False), (True, False)):
            with self.subTest(named=named), unread():
                self.assertIs(format_3({'service_snapshot': {'settings_version': named}}), expected)

    def test_without_one_a_booking_is_old_whatever_the_installation(self):
        # Chunk 03 (MR-12, RD-69): a moved website's pre-move bookings stay old, whatever its document says now.
        for payload in ({'service_snapshot': {}}, {'service_snapshot': {'name': 'x'}}, {}, {'service_snapshot': None}):
            with self.subTest(payload=payload), unread():
                self.assertIs(format_3(payload), False)

    def test_every_reader_uses_this_one_rule(self):
        for module in (google_delivery, google_records, sheet_projection):
            with self.subTest(module=module.__name__):
                self.assertIs(module.format_3, booking_format.format_3)
        # The email rule is a separate one, by the job's own fields; it is not this rule.
        self.assertIsNot(email_delivery.format_3, booking_format.format_3)


class HistoryRows(TestCase):
    """C2: the owner's history row (layouts 3 and 4) of a format 3 booking keeps no birth details."""

    def test_layout_3_and_4_rows_with_the_cells_empty(self):
        job = {'id': JOB, 'payload': fixed()}
        three, four = sheet_values(job, 3), sheet_values(job, 4)
        filled = sheet_values({'id': JOB, 'payload': v2(fixed())}, 4)
        self.assertEqual((len(three), len(four)), (33, 36))
        self.assertEqual(three[14:18], ['', '', '', 'Second marriage question'])
        self.assertEqual(four[:33], three)
        self.assertEqual(four[33:35], ['2026-12-15', '11:00'])
        # The layout 4 hash is over the blanked row.
        self.assertEqual(four[35], fingerprint(four[:35]))
        # Golden: the version 2 reading of the same booking differs in exactly the three cells and the hash.
        self.assertEqual(filled[14:17], ['1992-03-04', '05:30', 'Prayagraj'])
        differ = [index for index, (left, right) in enumerate(zip(four, filled)) if left != right]
        self.assertEqual(differ, [14, 15, 16, 35])
        self.assertEqual(filled[35], fingerprint(filled[:35]))

    def test_the_whole_row(self):
        row = sheet_values({'id': JOB, 'payload': fixed()}, 4, project='synthetic-project')
        self.assertEqual(row[:33], [
            'synthetic-project', JOB, '1d2c3b4a-5e6f-4a7b-8c9d-0e1f2a3b4c5d', '1', 'confirmed', 'कुंडली देखना',
            '2026-12-15T05:30:00+00:00', '2026-12-15T06:15:00+00:00', 'Meera Verma', 'meera@example.test', '+919876543210',
            '600', 'INR', '1', '', '', '', 'Second marriage question', '9a8b7c6d-5e4f-4321-8a9b-0c1d2e3f4a5b', '', '', '', '', '',
            '', '', '2026-12-08T08:00:00+00:00', '', 'Asia/Kolkata', 'sudha-kundli', 'v3-policy', '1', 'booking'])

    def test_a_snapshot_without_a_version_keeps_its_cells_whatever_the_installation(self):
        # Chunk 03 (MR-12, RD-69): before, a format 3 installation blanked it; now it is an old booking by its own row.
        job = {'id': JOB, 'payload': v2(fixed())}
        with unread():
            self.assertEqual(sheet_values(job, 3)[14:17], ['1992-03-04', '05:30', 'Prayagraj'])

    def test_each_birth_cell_is_blanked_alone(self):
        for key, index in (('birth_date', 14), ('birth_time', 15), ('birth_place', 16)):
            with self.subTest(key=key):
                payload = fixed()
                payload['preparation'] = {key: BIRTH[key]}
                self.assertEqual(sheet_values({'id': JOB, 'payload': payload}, 3)[14:18], ['', '', '', ''])
                self.assertEqual(sheet_values({'id': JOB, 'payload': v2(payload)}, 3)[index], BIRTH[key])

    def test_old_layouts_carry_no_birth_cells(self):
        for layout in (1, 2):
            with self.subTest(layout=layout):
                values = sheet_values({'id': JOB, 'payload': fixed()}, layout)
                self.assertEqual(len(values), 12)
                for value in BIRTH.values():self.assertNotIn(value, values)
        with self.assertRaises(WorkspaceFailure):
            sheet_values({'id': JOB, 'payload': fixed()}, 5)


class CurrentRows(TestCase):
    """C2: the 'Appointments' row of a format 3 booking keeps no birth details and ends with its number."""

    def test_the_row(self):
        values = values_for({'record_kind': 'booking', 'snapshot': fixed()})
        filled = values_for({'record_kind': 'booking', 'snapshot': v2(fixed())})
        self.assertEqual(len(values), 22)
        self.assertEqual(values, [
            '9a8b7c6d-5e4f-4321-8a9b-0c1d2e3f4a5b', 'confirmed', '2026-12-08T08:00:00+00:00', 'Meera Verma',
            'meera@example.test', '+919876543210', 'कुंडली देखना', '1', '600', 'INR', '2026-12-15', '11:00', 'Asia/Kolkata',
            '', '', '', 'Second marriage question', '', '', '', '1', '48271953'])
        self.assertEqual(len(filled), 21)
        self.assertEqual(filled[13:17], ['1992-03-04', '05:30', 'Prayagraj', 'Second marriage question'])
        self.assertEqual(filled, values[:13] + filled[13:16] + values[16:21])

    def test_a_snapshot_without_a_version_is_old_whatever_the_installation(self):
        # Chunk 03 (MR-12, RD-69): before, a format 3 installation blanked it and asked for its number; now it is an old
        # booking by its own row: its cells stay and no number is asked for. A format 3 row still needs its number.
        without = v2(fixed())
        del without['booking_number']
        with unread():
            values = values_for({'record_kind': 'booking', 'snapshot': without})
        self.assertEqual((len(values), values[13:16]), (21, ['1992-03-04', '05:30', 'Prayagraj']))
        numberless = fixed()
        del numberless['booking_number']
        with self.assertRaises(WorkspaceFailure):
            values_for({'record_kind': 'booking', 'snapshot': numberless})
