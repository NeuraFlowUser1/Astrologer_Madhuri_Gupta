"""Real staff capacity changes, idempotency, configured hours and private OFF settlement.

2.0 (chunk 01, security review L3): the studio's staff login reaches nothing, so these engine checks run as the plug
runs them in owner scope: the company login, a master lease's session and the support marker (`ORIGIN` below).
"""
import hashlib
from datetime import datetime
from uuid import uuid4
from .test_sql_booking import BookingFixture
from .format_3_twin import PROVIDER
from .sql_settings_v3 import SettingsV3Fixture,booking_profile
from .plug_fixtures import lease
from tools.checks.sql_target import literal
from .sql_store import IsolatedStore

CLIENT='123456789-syntheticclient.apps.googleusercontent.com'
SITE='https://practice.example.test'
# The owner scope's marker (contract §15.1): the plug calls the staff functions with it and the Google client id.
ORIGIN=SITE+'/company/booking-support'

class StaffFixture(BookingFixture):
    def setUp(self):
        super().setUp()
        for role,purpose in [('abs_staff','staff'),('abs_company','company')]:
            self.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')
        self.db.sql("TRUNCATE appointment_system.studio_sessions CASCADE;TRUNCATE appointment_system.control_company_sessions;"
            "TRUNCATE appointment_system.plug_leases;"
            'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;')
        self.session,self.csrf,client,place=lease(self.db,role='master')
        self.assertEqual((client,place),(CLIENT,ORIGIN))
        self.staff=IsolatedStore(self.db,'abs_company')

    def confirmed(self,**changes):
        booking=self.booking(**changes);self.assertEqual(self.start_order(booking),'t');self.assertEqual(self.record_order(booking),'ready')
        self.assertEqual(self.capture(booking),'confirmed')
        booking['claim']=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(booking['booking'])+';')
        return booking

    def move(self,booking,start,*,operation=None,revision=1,store=None,session=None,origin=ORIGIN):
        return (store or self.staff).studio_appointment_reschedule(session or self.session,CLIENT,origin,
            uuid4() if operation is None else operation,booking['claim'],revision,'Synthetic reschedule',datetime.fromisoformat(start))

class StaffSQL(StaffFixture):
    def test_reschedule_uses_accepted_duration_and_preserves_all_record_fields_after_service_retirement(self):
        booking=self.confirmed(notes='Saved preparation',birth_place='Saved location')
        self.spec['services'][0]['enabled']=False;self.spec['services'][0]['duration_minutes']=60;self.set_policy(self.spec)
        changed=self.move(booking,self.starts[2]);self.assertEqual(changed['code'],'rescheduled')
        snapshot=self.db.value('SELECT appointment_system.booking_snapshot('+literal(booking['booking'])+');')
        self.assertEqual((datetime.fromisoformat(snapshot['ends_at'])-datetime.fromisoformat(snapshot['starts_at'])).total_seconds(),1800)
        self.assertEqual(snapshot['preparation']['notes'],'Saved preparation');self.assertEqual(snapshot['payment_reference'],'pay_synthetic')
        self.assertEqual(snapshot['request_id'],booking['request']);self.assertEqual(snapshot['currency'],'INR')

    def test_two_moves_from_same_revision_cannot_both_win_and_replay_keeps_same_result(self):
        booking=self.confirmed();operation=uuid4();first=self.move(booking,self.starts[2],operation=operation)
        self.assertEqual(first['code'],'rescheduled');self.assertEqual(self.move(booking,self.starts[2],operation=operation),first)
        self.assertEqual(self.move(booking,self.starts[3],operation=operation)['code'],'request_conflict')
        self.assertEqual(self.move(booking,self.starts[3])['code'],'revision_changed')

    def test_blocked_hours_and_expired_claims_are_handled_without_clearing_foreign_contexts(self):
        booking=self.confirmed();held=self.booking(start=self.starts[2])
        self.assertEqual(self.move(booking,self.starts[2])['code'],'time_already_reserved')
        self.db.sql('UPDATE appointment_system.bookings SET created_at=clock_timestamp()-interval \'15 minutes\',hold_expires_at=clock_timestamp()-interval \'1 second\' WHERE id='+literal(held['booking'])+';')
        self.assertEqual(self.move(booking,self.starts[2])['code'],'rescheduled')
        self.assertEqual(self.db.scalar('SELECT active_checkout_id::text FROM appointment_system.checkout_contexts WHERE id='+literal(held['context'])+';'),held['booking'])

    def test_cancel_replay_releases_capacity_once_and_never_creates_a_refund(self):
        booking=self.confirmed();operation=uuid4()
        def cancel():return self.staff.studio_appointment_cancel(self.session,CLIENT,ORIGIN,operation,booking['claim'],1,'Synthetic cancellation')
        first=cancel();self.assertEqual(first['code'],'cancelled');self.assertEqual(cancel(),first)
        self.assertEqual(self.db.scalar('SELECT cancelled_at IS NOT NULL FROM appointment_system.bookings WHERE id='+literal(booking['booking'])+';'),'t')
        self.assertEqual(self.db.scalar('SELECT released_at IS NOT NULL FROM appointment_system.slot_claims WHERE id='+literal(booking['claim'])+';'),'t')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.accepted_payments;'),'1')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.payment_observations WHERE status='refunded';"),'0')

    def test_month_marks_confirmed_days_and_day_view_uses_appointment_time_not_buffer_time(self):
        self.spec['buffer_before_minutes']=15;self.set_policy(self.spec)
        booking=self.confirmed();start=datetime.fromisoformat(self.starts[0]);day=start.date()
        result=self.staff.studio_calendar_month(self.session,CLIENT,ORIGIN,day)
        marker=next(row for row in result['days'] if row['date']==str(day));self.assertEqual(marker['appointments'],1)
        row=self.staff.studio_calendar_list(self.session,CLIENT,ORIGIN,day,None)['items'][0]
        self.assertEqual(datetime.fromisoformat(row['starts_at']),start)

    def test_the_owner_scope_resolves_a_paid_appointment_while_off_and_the_old_staff_login_reaches_nothing(self):
        booking=self.confirmed()
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        with self.assertRaisesRegex(AssertionError,'permission denied'):
            self.move(booking,self.starts[2],store=IsolatedStore(self.db,'abs_staff'))
        self.assertEqual(self.move(booking,self.starts[2])['code'],'rescheduled')

    # Chunk 03 (073, plan section 8; RD-60; lane V): version 1's late-move rules (the original deadline beyond the horizon,
    # the unknown original time, the used late allowance) ran on version 1's document through `schedule_starts`, dropped by
    # 073; on format 3 the master is free of the limits (RD-60) and a version 1 booking keeps its own rule:
    # `test_sql_frozen_rules` (F). The three tests are listed in `E/removed-tests.md`.


    def test_current_business_hours_and_notice_apply_to_moves_as_well_as_new_bookings(self):
        # Chunk 03 (lane VR, F-3): on format 3 the hours are hers, so her hours close (version 1 emptied `weekly_windows`).
        booking=self.confirmed();SettingsV3Fixture.fill(self,PROVIDER,booking_profile()|{'hours':[]})
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.move(booking,self.starts[2])['code'],'time_unavailable')
        self.assertEqual(self.db.scalar('SELECT revision FROM appointment_system.bookings WHERE id='+literal(booking['booking'])+';'),'1')


