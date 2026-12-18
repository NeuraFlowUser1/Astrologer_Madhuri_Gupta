"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §D3 and §L S2.4): the staff move follows her own notice,
window and gap, all invented.

Chunk 03's ledger rows P2 D3 (the move part; the other paths are `test_sql_owed_p2_timing`) and L S2.4 (format 3;
its version 1/2 capacity-lock clause waits for the survey), against the running definitions after lane F's 071:
`entry_studio_appointment_reschedule` and `studio_move_times` (071), `resource_schedule_starts` and `provider_timing`.

Every call runs through the login the plug uses (`test_sql_days_off.DaysOffFixture`). Asha's own `timing` differs from
the website's (notice 120 minutes, window 21 days, gap 10 minutes); Meera keeps the website's, so every assertion on
Asha has its control on Meera under the same arrangement. The hours (10:00-12:00, grace 10, an extra 11:15) offer a
45-minute booking 10:00, 10:30, 11:00 and 11:15.
"""
from datetime import datetime, timedelta

from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from .test_sql_days_off import WEEK, ZONE, DaysOffFixture, document, local

NULLS = {'notice_minutes': None, 'horizon_days': None, 'buffer_after_minutes': None}
WEBSITE_GAP = 10


def local_starts(times, days):
    day = local(days, '10:00')[:10]
    found = [datetime.fromisoformat(item['starts_at']).astimezone(ZONE) for item in times]
    return {start.strftime('%H:%M') for start in found if start.date().isoformat() == day}


class HerValuesOnTheMoveSQL(DaysOffFixture):
    """D3 (the move) and L S2.4: the move's offer, its own check and the claim it writes use her values."""

    def setUp(self):
        self.timing = None
        super().setUp()
        self.addCleanup(self.her)

    def mode(self, name):
        """The days-off document in this change mode, with Asha's own `timing` when one is set."""
        value = document(name)
        if self.timing is not None:
            value['providers'][0]['timing'] = NULLS | self.timing
        value = BusinessSettings.parse(value).document
        self.assertEqual(value['buffer_after_minutes'], WEBSITE_GAP)
        spec = literal(value) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=appointment_system.settings_digest(' + spec +
                    ') WHERE singleton;'
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours) SELECT p,'test',"
                    + literal(WEEK) + "::jsonb FROM unnest(ARRAY['asha','meera']) p ON CONFLICT(provider_id) DO UPDATE SET hours="
                    'excluded.hours;')

    def her(self, **values):
        self.timing = values or None
        self.mode('staff_discretion')

    def claim(self, booking):
        """The booking's live claim against the booking's own times: (start minus claim start, claim end minus end), minutes."""
        return tuple(self.db.value(
            'SELECT jsonb_build_array(extract(epoch FROM b.starts_at-c.starts_at)/60,extract(epoch FROM c.ends_at-b.ends_at)/60) '
            'FROM appointment_system.slot_claims c JOIN appointment_system.bookings b ON b.id=c.booking_id WHERE c.id='
            + literal(booking['claim']) + ' AND c.released_at IS NULL;'))

    def free(self, role, booking):
        return self.call(role, 'studio_move_times', booking['claim'])

    def moved(self, role, booking, starts):
        answer = self.move(role, booking, starts)
        self.assertEqual(answer['code'], 'rescheduled', answer)
        return answer

    def test_the_moved_claim_carries_her_gap_and_the_website_s_for_another(self):
        self.her(buffer_after_minutes=30)
        for provider, gap in (('asha', 30), ('meera', WEBSITE_GAP)):
            with self.subTest(provider=provider):
                booking = self.book(provider, local(3, '10:00'))
                self.assertEqual(self.claim(booking), (0, 0))
                answer = self.moved('master', booking, local(3, '11:15'))
                self.assertEqual(datetime.fromisoformat(answer['ends_at']), datetime.fromisoformat(local(3, '11:15')) + timedelta(minutes=45))
                self.assertEqual(self.claim(booking), (0, gap))

    def test_her_gap_after_another_booking_is_kept_by_the_move_and_its_free_times(self):
        """A booking of hers at 11:00 (moved there, so its claim holds her gap): another of hers cannot move to 10:00
        (10:45 plus her 30 minutes reaches 11:15); Meera's, under the same arrangement, can (10:45 plus 10)."""
        self.her(buffer_after_minutes=30)
        for provider, offered, code in (('asha', set(), 'time_already_reserved'), ('meera', {'10:00'}, 'rescheduled')):
            with self.subTest(provider=provider):
                first = self.book(provider, local(5, '10:00'))
                self.moved('master', first, local(3, '11:00'))
                second = self.book(provider, local(4, '10:00'))
                for role in ('master', 'client_owner'):
                    self.assertEqual(local_starts(self.free(role, second)['times'], 3), offered)
                self.assertEqual(self.move('client_owner', second, local(3, '10:30'))['code'], 'time_already_reserved')
                self.assertEqual(self.move('master', second, local(3, '10:00'))['code'], code)

    def test_her_notice_bounds_the_move_and_its_free_times(self):
        self.her(notice_minutes=4 * 24 * 60)
        for provider, offered, code in (('asha', set(), 'time_unavailable'), ('meera', {'10:00', '10:30', '11:00', '11:15'}, 'rescheduled')):
            with self.subTest(provider=provider):
                booking = self.book(provider, local(6, '10:00'))
                self.assertEqual(local_starts(self.free('master', booking)['times'], 3), offered)
                # Day 5 starts are at least four days and ten hours away: outside her notice whatever the hour.
                self.assertEqual(local_starts(self.free('master', booking)['times'], 5), {'10:00', '10:30', '11:00', '11:15'})
                self.assertEqual(self.move('master', booking, local(3, '10:30'))['code'], code)
                if code != 'rescheduled':
                    self.moved('master', booking, local(5, '11:15'))

    def test_her_window_bounds_the_move_and_its_free_times(self):
        """Her window of 4 days: today and the next three. The website's (21) for Meera."""
        self.her(horizon_days=4)
        for provider, offered, code in (('asha', set(), 'time_unavailable'),
                                        ('meera', {'10:00', '10:30', '11:00', '11:15'}, 'rescheduled')):
            with self.subTest(provider=provider):
                booking = self.book(provider, local(2, '10:00'))
                self.assertEqual(local_starts(self.free('master', booking)['times'], 3), {'10:00', '10:30', '11:00', '11:15'})
                self.assertEqual(local_starts(self.free('master', booking)['times'], 4), offered)
                self.assertEqual(self.move('master', booking, local(4, '10:30'))['code'], code)
