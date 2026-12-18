"""Real SQL settings checks, boundaries, DST and capacity proof.

Chunk 03 (lane V, plan 8.1, changed behaviour): 073 drops version 1's own hours (`schedule_starts`) and quote
(`service_quote`), so the free starts' rules below are proven on format 3's `resource_schedule_starts` (her hours are her
profile row's, `format_3_twin`), and the per-question quote's on format 3's own checkout (`test_sql_booking_v3`
`test_per_question_pricing_and_bad_numbers_of_questions`; `removed-tests.md`). `validate_business` keeps its version 1
arm (the move's step 6, plan 8.2 item 1), so its checks of a version 1 document stay as they were."""
from copy import deepcopy
import os
import unittest
from .fixtures import installation, business
from .format_3_twin import PROVIDER, business_3, hours_3
from appointment_system.serialization import fingerprint
# Chunk 03 (J10, lane VP): the engine refuses a version 1 or 2 document; its reader moved, unchanged, to tools/format3/legacy.py.
from tools.format3 import legacy
from tools.checks.sql_target import SQLTarget, literal


@unittest.skipUnless(os.environ.get("BOOKING_SQL_TEST_TARGET"), "Owned isolated SQL target required.")
class SchedulingSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ["BOOKING_SQL_TEST_TARGET"])
        cls.db.check_owned()
        profile = installation()
        profile["database_targets"]["web"]["role"] = "appointment_system_web"
        cls.db.value("SELECT appointment_system.configure_installation("+literal(profile)+
                     "::jsonb,"+literal(business_3())+"::jsonb,true);")

    def query(self, spec, body, *, rollback=True):
        specification = literal(spec)+"::jsonb"
        statement = "BEGIN;\nSET LOCAL TIME ZONE 'UTC';\n"
        statement += "SELECT " + body.replace("SPEC", specification) + ";\n"
        if rollback:
            statement += "ROLLBACK;"
        return self.db.scalar(statement).splitlines()[-1]

    def starts(self, spec, hours, body):
        """`body` with `STARTS(duration, day, now[, deadline])` her free starts under `spec` (format 3) and `hours` (her
        profile row's, written in the same rolled-back transaction)."""
        body = body.replace("STARTS(", "appointment_system.resource_schedule_starts(SPEC," + literal(PROVIDER) + ",")
        return self.query(spec, "1;\nINSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours) VALUES(" +
                          literal(PROVIDER) + ",'test'," + literal(hours) + "::jsonb) ON CONFLICT (provider_id) DO UPDATE "
                          "SET hours=EXCLUDED.hours;\nSELECT " + body)

    def test_json_fingerprint_agrees_with_python_for_unicode_and_order(self):
        for value in [{"a":1,"b":True,"c":None,"name":"हिंदी · é","nested":[{"z":"a\nb","x":2}]},
                      business(), business_3(), installation()]:
            self.assertEqual(self.db.scalar("SELECT appointment_system.settings_digest("+literal(value)+"::jsonb);"),
                             fingerprint(value))

    def test_structural_and_numeric_bad_settings_are_rejected_by_sql(self):
        good = legacy.parse(business())
        self.assertEqual(self.query(good, "appointment_system.validate_business(SPEC)"), "t")
        invalid = []
        for field, value in [("slot_step_minutes",True),("slot_step_minutes",7),("notice_minutes",-1),
                             ("horizon_days",0),("meeting",None),("services",None),("timezone","not/a/zone")]:
            candidate = deepcopy(good); candidate[field] = value; invalid.append(candidate)
        for field, value in [("duration_minutes",31),("enabled",1),("name",123),("id",123)]:
            candidate = deepcopy(good); candidate["services"][0][field]=value; invalid.append(candidate)
        candidate=deepcopy(good);candidate["services"][0]["pricing"]["maximum_questions"]=11;invalid.append(candidate)
        candidate=deepcopy(good);candidate["weekly_windows"].append(candidate["weekly_windows"][0]);invalid.append(candidate)
        for spec in invalid:
            with self.subTest(spec=spec):
                self.assertEqual(self.query(spec,"appointment_system.validate_business(SPEC)"),"f")

    def window(self, weekday, start, end):
        return [{"weekday": weekday, "start": start, "end": end, "start_grace_minutes": 0, "extra_starts": []}]

    def test_slots_anchor_at_window_start_and_whole_duration_fits(self):
        spec=business_3();spec["slot_step_minutes"]=15
        hours=self.window(0,"10:10","11:10")
        offered=self.starts(spec,hours,"coalesce((SELECT jsonb_agg(to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI')"
                            " ORDER BY starts_at) FROM STARTS(40,'2026-10-05','2026-10-05 00:00:00+00')), '[]'::jsonb)::text")
        self.assertEqual(offered,'["10:10", "10:25"]')
        self.assertEqual(self.starts(spec,hours,"(SELECT count(*) FROM STARTS(65,'2026-10-05','2026-10-05 00:00:00+00'))"),"0")

    def test_buffer_range_is_separate_from_appointment_time(self):
        spec=business_3();spec["buffer_before_minutes"]=10;spec["buffer_after_minutes"]=15
        self.assertEqual(self.starts(spec,hours_3(),"(SELECT bool_and(starts_at-occupied_start=interval '10 minutes'"
                                     " AND occupied_end-ends_at=interval '15 minutes') FROM "
                                     "STARTS(30,'2026-10-05','2026-10-05 00:00+00'))"),"t")

    def test_notice_and_ordinary_horizon_do_not_break_late_move_entitlement(self):
        spec=business_3()
        self.assertEqual(self.starts(spec,hours_3(),"(SELECT count(*) FROM STARTS(30,'2026-10-19','2026-10-05 00:00+00'))"),"0")
        self.assertGreater(int(self.starts(spec,hours_3(),"(SELECT count(*) FROM STARTS(30,'2026-10-19','2026-10-05 00:00+00',"
                                           "'2026-10-19 13:00+00'))")),0)
        self.assertEqual(self.starts(spec,hours_3(),"(SELECT count(*) FROM STARTS(30,'2026-10-05','2026-10-05 12:59+05:30',"
                                     "'2026-10-05 13:00+05:30'))"),"0")

    def test_daylight_saving_skips_nonexistent_and_selects_standard_fold(self):
        spec=business_3();spec["timezone"]="America/New_York";spec["horizon_days"]=365
        hours=self.window(6,"01:00","04:00")
        offered=self.starts(spec,hours,"(SELECT jsonb_agg(to_char(starts_at AT TIME ZONE 'America/New_York','HH24:MI')"
                            " ORDER BY starts_at) FROM STARTS(30,'2027-03-14','2027-03-13 00:00+00'))::text")
        self.assertEqual(offered,'["01:00", "03:00", "03:30"]')
        folded=self.starts(spec,hours,"(SELECT to_char(starts_at AT TIME ZONE 'UTC','HH24:MI') FROM "
                           "STARTS(30,'2026-11-01','2026-10-31 00:00+00')"
                           " WHERE to_char(starts_at AT TIME ZONE 'America/New_York','HH24:MI')='01:00')")
        self.assertEqual(folded,"06:00")

    def test_version_1_s_own_hours_and_quote_are_gone(self):
        # 073 (plan 8.1): the version 1 arms leave; format 3 has its own hours (above) and quote.
        for signature in ("schedule_starts(jsonb,integer,date,timestamptz,timestamptz)","service_quote(jsonb,text,integer)"):
            with self.subTest(signature=signature):
                self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system."+signature+"') IS NULL;"),"t")
