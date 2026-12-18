"""Meetings follow the saved choice; pinned receipt formats reach the order and receipt readers; one capacity winner.

Chunk 03 (073, plan section 8; lane V): the installation's one payment account (`configure_payment_account`, version
1's) is dropped, so this module's three account-change tests left with it; format 3's per-provider account keeps each
rule (`E/removed-tests.md` names the test that keeps it). The rest runs on the format 3 twin (`BookingFixture`).
"""
from concurrent.futures import ThreadPoolExecutor
from .test_sql_booking import BookingFixture
from tools.checks.sql_target import literal

class PaymentConfigurationSQL(BookingFixture):
    def test_internal_meeting_confirms_without_a_google_calendar_obligation(self):
        spec=self.spec;spec['meeting']='internal';self.set_policy(spec)
        booking=self.booking();self.assertEqual(self.start_order(booking),'t');self.record_order(booking)
        self.assertEqual(self.capture(booking),'confirmed')
        self.assertEqual(self.db.scalar('SELECT service_snapshot->>\'meeting\' FROM appointment_system.bookings WHERE id='+literal(booking['booking'])+';'),'internal')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.delivery_jobs WHERE booking_id='+literal(booking['booking'])+';'),'4')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.delivery_jobs WHERE booking_id='+literal(booking['booking'])+" AND kind='booking_calendar';"),'0')

    def test_pinned_external_reference_format_is_returned_to_order_and_receipt_readers(self):
        booking=self.booking()
        for format in ('provider-receipt-v1','astro-order-receipt-v1','sarsa-order-receipt-v1'):
            self.db.sql('UPDATE appointment_system.bookings SET provider_receipt_format='+literal(format)+' WHERE id='+literal(booking['booking'])+';')
            intent=self.db.value('SELECT appointment_system.api_order_intent('+literal(booking['booking'])+','+literal(booking['context'])+');',role='appointment_system_web')
            receipt=self.db.value('SELECT appointment_system.api_receipt_snapshot('+literal(booking['request'])+');',role='appointment_system_web')
            self.assertEqual(intent['provider_receipt_format'],format);self.assertEqual(receipt['booking']['provider_receipt_format'],format)

    def test_eight_independent_requests_for_same_empty_time_have_one_capacity_winner(self):
        drafts=[self.draft() for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(self.reserve,drafts))
        self.assertEqual(sum(row['code']=='reserved' for row in results),1)
        self.assertTrue(all(row['code'] in ('reserved','time_unavailable') for row in results))
