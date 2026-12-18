"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §F3, the diff half): the readers migration 051 re-makes,
read from the release's own files, all invented.

Chunk 03's ledger row P3 F3 (review C6: one generic check of each re-made body against its latest copy, the
`test_sql_meet_v3.CopiedBodiesSource` pattern). Each 051 body is its latest copy before 051, byte for byte, except
`paid_outside(...)` in place of `...='at_clinic'` and the stated direct arms; and each reader's running definition (its
last file, 052 to 071 included) still treats a direct booking as paid outside. The behaviour half is
`test_sql_owed_p3_direct_checkout`.
"""
import re
import unittest
from pathlib import Path

from .test_sql_meet_v3 import definition

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine/appointment_system/migrations'
SOURCE = MIGRATIONS / '051_format_3_direct_payment.sql'
PAID_OUTSIDE = re.compile(r'appointment_system\.paid_outside\(([a-z_.]+)\)')
NOTE = ("||CASE WHEN b.payment_method='direct' THEN jsonb_build_object('direct_note',b.service_snapshot->'direct_note') "
        "ELSE '{}'::jsonb END")

# Each re-made body: (its latest copy before 051, the additions 051 states, each once).
CHANGES = {
    'public_read_payment': ('042_public_read.sql', [('CREATE OR REPLACE FUNCTION', 'CREATE FUNCTION'), (" ELSE 'direct'", '')]),
    'booking_snapshot': ('038_resource_in_person_booking.sql', []),
    'booking_receipt_facts': ('038_resource_in_person_booking.sql', [(" WHEN b.payment_method='direct' THEN 'due_to_provider'", ''),
                                                                     (NOTE, '')]),
    'entry_claim_email_delivery': ('038_resource_in_person_booking.sql', [(NOTE, '')]),
    'entry_studio_support_change': ('038_resource_in_person_booking.sql',
                                    [(" WHEN b.payment_method='direct' THEN 'staff_confirmed_direct_booking'", '')]),
    'entry_studio_booking_lookup': ('038_resource_in_person_booking.sql', []),
    'entry_studio_appointment_cancel': ('039_staff_discretion.sql', []),
    'entry_studio_appointment_detail': ('044_format_3_staff.sql', []),
    'entry_studio_appointment_reschedule': ('044_format_3_staff.sql', []),
}
# The readers a direct booking reaches today, each by its running definition (the last file that defines it).
RUNNING = ('booking_snapshot', 'booking_receipt_facts', 'entry_claim_email_delivery', 'entry_studio_support_change',
           'entry_studio_booking_lookup', 'entry_studio_appointment_cancel', 'entry_studio_appointment_reschedule',
           'staff_appointment_answer')
# A bare test of the clinic method is allowed only as an arm that a direct arm follows at once.
ARM = re.compile(r"CASE WHEN b\.payment_method='at_clinic' THEN '([a-z_]+)' WHEN b\.payment_method='direct' THEN '([a-z_]+)'")


def files_defining(name, before=None):
    return [path.name for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
            if (before is None or path.name < before) and definition(name, path.read_text())]


class RemadeBodies(unittest.TestCase):
    """F3's diff: 051's nine re-made readers differ from their latest copies by `paid_outside` and the stated arms only."""

    def test_051_re_makes_exactly_these_and_adds_paid_outside(self):
        made = re.findall(r'^CREATE (?:OR REPLACE )?FUNCTION appointment_system\.([a-z_0-9]+)\(', SOURCE.read_text(), re.M)
        self.assertEqual(sorted(made), sorted(['paid_outside', *CHANGES]))
        self.assertEqual(files_defining('paid_outside', SOURCE.name), [])
        self.assertIn("SELECT p_method IN ('at_clinic','direct')", definition('paid_outside', SOURCE.read_text()))

    def test_each_body_is_its_latest_copy_with_only_the_stated_change(self):
        remade = SOURCE.read_text()
        for name, (source, changes) in CHANGES.items():
            with self.subTest(function=name):
                self.assertEqual(files_defining(name, SOURCE.name)[-1], source)
                body = definition(name, remade)
                for new, old in changes:
                    self.assertEqual(body.count(new), 1, new[:60])
                    body = body.replace(new, old)
                body = PAID_OUTSIDE.sub(r"\1='at_clinic'", body)
                self.assertEqual(body, definition(name, (MIGRATIONS / source).read_text()))

    def test_the_new_codes_appear_only_where_stated(self):
        remade = SOURCE.read_text()
        for code, readers in (('due_to_provider', {'booking_receipt_facts'}),
                              ('staff_confirmed_direct_booking', {'entry_studio_support_change'}),
                              ("'direct_note'", {'booking_receipt_facts', 'entry_claim_email_delivery'})):
            with self.subTest(code=code):
                self.assertEqual({name for name in CHANGES if code in definition(name, remade)}, readers)


class RunningReaders(unittest.TestCase):
    """The later re-makes (052 to 071) kept the direct meaning: paid outside, never a clinic-only test."""

    def test_each_running_reader_treats_direct_as_paid_outside(self):
        for name in RUNNING:
            with self.subTest(function=name):
                latest = files_defining(name)[-1]
                body = definition(name, (MIGRATIONS / latest).read_text())
                self.assertGreaterEqual(len(PAID_OUTSIDE.findall(body)), 1, latest)
                bare = body.count("='at_clinic'")
                arms = ARM.findall(body)
                self.assertEqual(bare, len(arms), latest)
                for clinic, direct in arms:
                    self.assertIn((clinic, direct), {('due_at_clinic', 'due_to_provider'),
                                                     ('staff_confirmed_clinic_booking', 'staff_confirmed_direct_booking')})

    def test_staff_detail_reads_through_the_shared_answer(self):
        latest = files_defining('entry_studio_appointment_detail')[-1]
        body = definition('entry_studio_appointment_detail', (MIGRATIONS / latest).read_text())
        self.assertIn('appointment_system.staff_appointment_answer(', body)
        self.assertNotIn("'at_clinic'", body)

    def test_the_direct_note_rides_where_stated(self):
        for name in ('booking_receipt_facts',):
            with self.subTest(function=name):
                body = definition(name, (MIGRATIONS / files_defining(name)[-1]).read_text())
                self.assertEqual(body.count(NOTE), 1)


if __name__ == '__main__':
    unittest.main()
