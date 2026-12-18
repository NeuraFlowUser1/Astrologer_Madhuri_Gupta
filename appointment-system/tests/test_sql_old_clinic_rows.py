"""An old clinic customer's records after the move (chunk 03, map row V-11; plan §8.2 item 2, RD-69).

Since 072/073 no version 2 booking can be made, and the tests that read one (`test_resource_booking`'s clinic) book
format 3 visits instead. The readers of a confirmed version 2 booking paid at the clinic stay, for the live clinic's
existing customers: her receipt facts (nothing paid, the amount due at the clinic, no order, no hold), her booking details
(the list by name and mobile, and the one booking), the staff lookup, a contact correction (confirmed by the staff as a
clinic booking, with no payment to show) and the staff cancel (no payment received). Each is read here over the old row
written by the old-row fixture (shape `v2-clinic-booking`, `tests/old_rows.py`, as 2.0's version 2 checkout made it
before 073) on a format 3 website, and must answer exactly what the version 2 engine answered for it then (the shape's
captured reads), apart from the fresh ids, the moved instants and the answer's own clock.
"""
from uuid import UUID, uuid4

from tools.checks.sql_target import literal

from .old_rows import OldRows, comparable
from .test_sql_staff import CLIENT, ORIGIN, StaffFixture


class OldClinicBooking(StaffFixture):
    def setUp(self):
        super().setUp()
        self.written = OldRows(self.db).write('v2-clinic-booking')
        self.captured = self.written['reads']
        self.booking = self.written['booking']
        self.assertEqual(self.db.value('SELECT jsonb_build_array(state,payment_method,resource_id,service_snapshot->\'settings_version\') '
                                       'FROM appointment_system.bookings WHERE id=' + literal(self.booking) + ';'),
                         ['confirmed', 'at_clinic', 'first', None])
        self.assertEqual(self.db.value("SELECT appointment_system.current_business()->'version';"), 3)

    def facts(self):
        return self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                             'WHERE id=' + literal(self.booking) + ';')

    def details(self, request=None):
        epoch = self.db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')
        args = ['Synthetic Customer', '+919876543210', epoch, request, None, None, None, None]
        return self.db.value('SELECT appointment_system.booking_details(' + ','.join(literal(x) for x in args) + ');',
                             role='appointment_system_web')

    def test_her_receipt_says_nothing_is_paid_and_the_amount_is_due_at_the_clinic(self):
        facts = self.facts()
        self.assertEqual((facts['facts_version'], facts['payment_method'], facts['order_state'], facts['payment_state'],
                          facts['amount_due_paise'], facts['captured_paise'], facts['hold_expires_at'], facts['resource_id']),
                         (2, 'at_clinic', 'not_required', 'due_at_clinic', 80000, 0, None, 'first'))
        self.assertEqual(comparable(facts), comparable(self.captured['receipt_facts']))

    def test_her_booking_details_list_and_her_one_booking(self):
        listed = self.details()
        self.assertEqual([(item['request_id'], item['facts_version'], item['display_duration'], item['resource_id'])
                          for item in listed['items']], [(self.written['request'], 2, False, 'first')])
        self.assertEqual(comparable(listed), comparable(self.captured['details_list']))
        one = self.details(self.written['request'])
        self.assertEqual(one['booking']['payment_method'], 'at_clinic')
        self.assertEqual(comparable(one), comparable(self.captured['details']))

    def test_the_staff_lookup_shows_the_payment_at_the_clinic_and_her_doctor(self):
        found = self.staff.studio_booking_lookup(self.session, CLIENT, ORIGIN, UUID(self.written['request']))
        self.assertEqual((found['code'], found['payment_method'], found['resource_id'], found['amount_due_paise'], found['payments']),
                         ('ok', 'at_clinic', 'first', 80000, []))
        self.assertEqual(comparable(found), comparable(self.captured['lookup']))

    def test_a_contact_correction_needs_no_payment_and_the_cancel_finds_none_received(self):
        corrected = self.staff.studio_support_change(self.session, CLIENT, ORIGIN, uuid4(), UUID(self.written['request']), 1,
                                                    'contact_correction', 'Synthetic correction', None, 'corrected@example.test',
                                                    '+919123456789')
        self.assertEqual(comparable(corrected, without=('operation_id',)),
                         comparable(self.captured['correction'], without=('operation_id',)))
        self.assertEqual(self.db.scalar('SELECT verification_method FROM appointment_system.receipt_recoveries WHERE request_id=' +
                                        literal(self.written['request']) + ';'), 'staff_confirmed_clinic_booking')
        self.assertEqual(self.captured['correction_method'], 'staff_confirmed_clinic_booking')
        claim = self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id=' + literal(self.booking) + ';')
        self.assertEqual(claim, self.written['ids'][self.old_claim()])
        cancelled = self.staff.studio_appointment_cancel(self.session, CLIENT, ORIGIN, uuid4(), claim,
                                                         self.captured['cancel_revision'], 'Synthetic cancellation')
        self.assertEqual((cancelled['code'], cancelled['policy_guidance']), ('cancelled', 'no_payment_received'))
        self.assertEqual(comparable(cancelled), comparable(self.captured['cancel']))
        facts = self.facts()
        self.assertEqual((facts['amount_due_paise'], facts['resource_id'], facts['meeting_state']), (0, 'first', 'cancelled'))
        self.assertEqual(comparable(facts), comparable(self.captured['receipt_facts_cancelled']))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.payment_cases WHERE booking_id=' +
                                        literal(self.booking) + ';'), '0')

    def old_claim(self):
        return OldRows(self.db).scenario('v2-clinic-booking')['claim']
