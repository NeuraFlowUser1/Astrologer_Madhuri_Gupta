"""A closure names its provider explicitly (the studio's schedule permissions went with the studio, 2.0 chunk 01)."""
from unittest import TestCase
from appointment_system.studio_calendar import CloseTime


class ScheduleAccess(TestCase):
    def test_closure_uses_explicit_resource_field_and_retains_old_v1_shape(self):
        body={'operation_id':'ce401de9-e465-49bd-b995-588fdac1bdb1','reason':'Planned absence',
            'starts_at':'2026-10-20T10:00:00+05:30','ends_at':'2026-10-20T11:00:00+05:30'}
        self.assertIsNone(CloseTime.model_validate(body).resource_id)
        for resource in ('*','dr-asha-rao','dr-kiran-iyer'):
            self.assertEqual(CloseTime.model_validate(body|{'resource_id':resource}).resource_id,resource)
        for change in ({'resource':'dr-asha-rao'},{'resource_id':''},{'resource_id':'../doctor'},
                {'ends_at':'2026-10-20T09:00:00+05:30'}):
            with self.assertRaises(ValueError):CloseTime.model_validate(body|change)
