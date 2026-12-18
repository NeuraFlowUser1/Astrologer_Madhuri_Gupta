"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §L S1.1): each body migration 047 re-makes is its latest
copy, byte for byte, except the change its own comment names.

Chunk 03's ledger row P2 L S1.1 (`E/ledger.md`). 047 copied six definitions (its header, lines 7-8); each is compared with
the latest definition before it, in the pattern of `test_sql_meet_v3.CopiedBodiesSource`. Later migrations re-make some
of these again (052, 065), each under its own check; this one pins 047's own file.
"""
import re
import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).parents[1] / 'engine/appointment_system/migrations'
SOURCE = next(MIGRATIONS.glob('047_*.sql'))


def definition(name, text):
    """The last definition of a function in a migration's text, from CREATE to its closing quote."""
    starts = [match.start() for match in re.finditer(r'^CREATE (OR REPLACE )?FUNCTION appointment_system\.' + name + r'\(', text, re.M)]
    if not starts:
        return None
    tag = re.search(r'AS (\$[a-z_]*\$)', text[starts[-1]:]).group(1)
    opened = text.index(tag, starts[-1])
    return text[starts[-1]:text.index(tag, opened + len(tag)) + len(tag)]


def view(name, text):
    starts = [match.start() for match in re.finditer(r'^CREATE (OR REPLACE )?VIEW appointment_system\.' + name + ' AS', text, re.M)]
    if not starts:
        return None
    return text[starts[-1]:text.index(';\n', starts[-1]) + 1]


REPLACE = ('CREATE OR REPLACE FUNCTION', 'CREATE FUNCTION')
CHANGES = {
    # B2a: her consent finished refreshes the read when a calendar grant was installed.
    'finish_resource_consent': ('001_initial_schema.sql', [
        REPLACE,
        (" IF installed AND a.resource ~ '^calendar_' THEN PERFORM appointment_system.refresh_public_read(); END IF;\n", '')]),
    # B2b: only `last_error_code` can change her readiness; a passing failure keeps a not-ready code.
    'finish_google_resource_refresh': ('040_private_resource_calendars.sql', [
        ('g appointment_system.google_resource_grants%ROWTYPE;was_ready boolean;', 'g appointment_system.google_resource_grants%ROWTYPE;'),
        (" was_ready:=g.last_error_code IS NULL OR g.last_error_code='google_request_failed';\n", ''),
        ("refresh_revision=NULL,\n   last_error_code=CASE WHEN p_resource ~ '^calendar_' AND NOT was_ready AND p_error='google_request_failed' "
         "THEN g.last_error_code ELSE p_error END WHERE id=p_id;\n"
         "  IF p_resource ~ '^calendar_' AND was_ready AND p_error<>'google_request_failed' THEN PERFORM appointment_system.refresh_public_read(); END IF;\n",
         'refresh_revision=NULL,last_error_code=p_error WHERE id=p_id;\n'),
        (" IF p_resource ~ '^calendar_' AND NOT was_ready THEN PERFORM appointment_system.refresh_public_read(); END IF;\n", '')]),
    # B2d: the wrapper runs today's entry first, then the marking, and answers the entry's result.
    'cleanup_temporary_records': ('001_initial_schema.sql', [
        REPLACE,
        ("DECLARE result jsonb;\nBEGIN PERFORM appointment_system.require_registered_caller(ARRAY['worker']); "
         "result:=appointment_system.entry_cleanup_temporary_records();\n PERFORM appointment_system.mark_expired_calendar_connections(); RETURN result; END $$",
         "BEGIN PERFORM appointment_system.require_registered_caller(ARRAY['worker']); RETURN appointment_system.entry_cleanup_temporary_records(); END $$")]),
    # B3a: a format 3 history row with a birth cell filled is refused.
    'entry_assign_sheet_row': ('026_current_sheet_records.sql', [
        (" IF jsonb_array_length(p_values) IN (33,36)\n"
         "  AND (p_values->14 IS DISTINCT FROM '\"\"'::jsonb OR p_values->15 IS DISTINCT FROM '\"\"'::jsonb OR p_values->16 IS DISTINCT FROM '\"\"'::jsonb)\n"
         "  AND EXISTS(SELECT 1 FROM appointment_system.delivery_jobs j JOIN appointment_system.bookings b ON b.id=j.booking_id WHERE j.id=p_job\n"
         "   AND (j.payload#>'{service_snapshot,settings_version}'='3'::jsonb\n"
         "    OR EXISTS(SELECT 1 FROM appointment_system.booking_policies p WHERE p.version=b.policy_version AND p.specification->'version'='3'::jsonb)))\n"
         " THEN RETURN NULL; END IF;\n", '')]),
    # B3b: the current-record copy of the same rule.
    'approve_sheet_projection': ('026_current_sheet_records.sql', [
        REPLACE,
        (" IF p_kind='booking' AND (p_values->>13<>'' OR p_values->>14<>'' OR p_values->>15<>'')\n"
         "  AND (chosen.snapshot#>'{service_snapshot,settings_version}'='3'::jsonb\n"
         "   OR EXISTS(SELECT 1 FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version\n"
         "    WHERE b.id=chosen.booking_id AND p.specification->'version'='3'::jsonb)) THEN RETURN 'invalid';END IF;\n", '')])}


class Migration047Copies(unittest.TestCase):

    def latest(self, name, finder):
        return [path.name for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
                if path.name < SOURCE.name and finder(name, path.read_text())]

    def test_each_function_is_its_latest_copy_with_only_the_stated_change(self):
        text = SOURCE.read_text()
        for name, (source, changes) in CHANGES.items():
            with self.subTest(function=name):
                self.assertEqual(self.latest(name, definition)[-1], source)
                body = definition(name, text)
                for new, old in changes:
                    self.assertEqual(body.count(new), 1, new[:60])
                    body = body.replace(new, old)
                self.assertEqual(body, definition(name, (MIGRATIONS / source).read_text()))

    def test_the_due_work_view_gains_one_row_at_its_end(self):
        """B2e: the view is 026's, with the expiry row last."""
        self.assertEqual(self.latest('recovery_due_work', view)[-1], '026_current_sheet_records.sql')
        old = view('recovery_due_work', (MIGRATIONS / '026_current_sheet_records.sql').read_text())
        new = view('recovery_due_work', SOURCE.read_text())
        row = ("\nUNION ALL SELECT 'maintenance','temporary',min(greatest(g.grant_expires_at,coalesce(g.refresh_lease_until,g.grant_expires_at))) "
               "FROM appointment_system.google_resources r\n JOIN appointment_system.google_resource_grants g ON g.id=r.grant_id\n"
               " WHERE r.resource ~ '^calendar_' AND g.revoked_at IS NULL AND g.last_error_code IS DISTINCT FROM 'google_reconnect_required';")
        self.assertTrue(new.endswith(row))
        self.assertEqual(new[:-len(row)] + ';', old)

    def test_the_new_marking_function_is_047_s_own(self):
        self.assertEqual(self.latest('mark_expired_calendar_connections', definition), [])
        self.assertIsNotNone(definition('mark_expired_calendar_connections', SOURCE.read_text()))

    def test_no_other_function_is_re_made(self):
        made = set(re.findall(r'^CREATE (?:OR REPLACE )?FUNCTION appointment_system\.([a-z_0-9]+)\(', SOURCE.read_text(), re.M))
        self.assertEqual(made, set(CHANGES) | {'mark_expired_calendar_connections'})
        self.assertEqual(len(re.findall(r'^CREATE (?:OR REPLACE )?VIEW ', SOURCE.read_text(), re.M)), 1)
