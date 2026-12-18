"""The kept calendar and appointment request models refuse what the studio's routes refused.

The studio's routes are gone (2.0, chunk 01); these models stay, read by the plug's actions, and their refusals happen
before any storage call.
"""
from datetime import datetime,timezone
from unittest import TestCase
from uuid import uuid4
from pydantic import ValidationError
from appointment_system.studio_appointments import ActionResult,AppointmentDetail,BookingLookup,CancelAppointment,RescheduleAppointment
from appointment_system.studio_calendar import CalendarDay,CalendarMonth,CloseTime,EmptyRequest,LocalTime,PendingAction,ReopenTime


class StaffActionBoundaries(TestCase):
    def setUp(self):
        self.base={'operation_id':str(uuid4()),'reason':'Synthetic reason'}
        self.appointment=self.base|{'claim_id':str(uuid4()),'expected_revision':1}

    def refused(self,model,body):
        with self.subTest(model=model.__name__,body=body):
            with self.assertRaises(ValidationError):model.model_validate(body)

    def test_moves_and_cancels_need_a_zoned_whole_minute_and_an_integer_revision(self):
        moved=RescheduleAppointment.model_validate(self.appointment|{'starts_at':'2026-10-09T10:00:00Z'})
        self.assertEqual(moved.starts_at,datetime(2026,10,9,10,0,tzinfo=timezone.utc))
        self.assertEqual(CancelAppointment.model_validate(self.appointment).expected_revision,1)
        for changed in ({'starts_at':'2026-10-09T10:00:00'},{'starts_at':'2026-10-09T10:00:01Z'},
                        {'starts_at':'2026-10-09T10:00:00.000001Z'},{'expected_revision':True},{'expected_revision':0},
                        {'expected_revision':2147483647},{'reason':'bad\nreason'},{'reason':'x'},{'reason':'x'*501},{'other':1}):
            self.refused(RescheduleAppointment,self.appointment|{'starts_at':'2026-10-09T10:00:00Z'}|changed)
        self.refused(CancelAppointment,self.appointment|{'claim_id':'not-a-uuid'})

    def test_closures_are_bounded_zoned_intervals_for_one_provider_or_all(self):
        body=self.base|{'starts_at':'2026-10-09T10:00:00Z','ends_at':'2026-10-09T10:20:00Z'}
        self.assertIsNone(CloseTime.model_validate(body).resource_id)
        self.assertEqual(CloseTime.model_validate(body|{'resource_id':'*'}).resource_id,'*')
        self.assertEqual(CloseTime.model_validate(body|{'resource_id':'asha'}).resource_id,'asha')
        self.assertEqual(CloseTime.model_validate(body|{'ends_at':'2026-11-09T10:00:00Z'}).ends_at.day,9)
        for change in ({'ends_at':body['starts_at']},{'ends_at':'2026-11-10T10:00:00Z'},{'starts_at':'2026-10-09T10:00:00'},
                       {'starts_at':'2026-10-09T10:00:01Z'},{'resource_id':'Asha'},{'resource_id':'-a'},{'resource_id':'a'*81}):
            self.refused(CloseTime,body|change)
        self.assertEqual(str(ReopenTime.model_validate(self.base|{'claim_id':str(uuid4())}).operation_id),self.base['operation_id'])
        self.refused(ReopenTime,self.base)

    def test_reads_take_only_their_own_members(self):
        self.assertEqual(LocalTime.model_validate({'local':'2026-10-09T10:00','timezone':'Asia/Kolkata'}).local,'2026-10-09T10:00')
        for body in ({'local':'2026-10-09 10:00','timezone':'Asia/Kolkata'},{'local':'2026-10-09T10:00','timezone':''}):
            self.refused(LocalTime,body)
        self.assertIsNone(CalendarDay.model_validate({'day':'2026-10-09'}).after)
        self.assertEqual(CalendarMonth.model_validate({'month':'2026-10-01'}).month.month,10)
        for model,body in ((EmptyRequest,{'x':1}),(CalendarDay,{'day':'2026-10-09','x':1}),(PendingAction,{}),(ActionResult,{}),
                           (AppointmentDetail,{'claim_id':'x'}),(BookingLookup,{'reference':'x'})):
            self.refused(model,body)
