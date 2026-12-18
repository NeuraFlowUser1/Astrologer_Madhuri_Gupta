"""Real committed transactions and races, using synthetic bookings only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from threading import Barrier
from uuid import uuid4
import os
import unittest
from unittest import mock
from appointment_system import email_messages
from .fixtures import installation
from .format_3_twin import PROVIDER,SERVICE,business_3,english,hours_3,pack_3
from .plug_fixtures import install,standard
from .sql_settings_v3 import SettingsV3Fixture,booking_profile
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import SQLTarget,literal


@unittest.skipUnless(os.environ.get("BOOKING_SQL_TEST_TARGET"),"Owned isolated SQL target required.")
class BookingFixture(unittest.TestCase):
    """Bookings through the real checkout on the format 3 twin of `fixtures.business()`.

    Chunk 03 (lane VR): versions 1 and 2 leave the engine (plan §8), with the version 1 checkout this fixture used
    (`quote_version`, the installation's one payment account `configure_payment_account`, `schedule_starts`, all
    dropped at 073). The methods, their arguments and their answers are kept; what format 3 shapes differently:
    - the saved document is `format_3_twin.business_3()` (the same service, price, steps, notice and horizon) and the
      weekly windows are her own hours (`asha`'s profile), with her own payment account and her Google calendar
      connected, as `sql_settings_v3.BookingV3Fixture` arranges them;
    - the account is hers, in `test` mode: a test installation accepts test mode only (049 A5); version 1's one
      installation account was `live`;
    - `self.starts` are the free starts the web login is offered (`available_times`); with nothing booked they are
      `schedule_starts`' times;
    - a request carries `promise`, `normalization_version` 3, `booking_for` and `language` instead of `quote_version`;
      `self.version` stays the saved document's digest.

    Session 07 (plan chunk 07 §6.3; the team's rule 8.5, no duplicate path kept): the version 1/2 branch this fixture
    kept for an older `spec` (`older()`, its saved document without provider rows, the installation's one `live`
    account) is gone; nothing booked through it since 073. A version 1 or 2 document as the move leaves it is
    `test_sql_format3_convert.ConvertedSite`'s own (the captured 1.x rows of `tests/old_rows.py`), and on databases the
    1.x releases made themselves it is the move proofs' (`test_move_from_1x`, `test_plug_upgrade_proofs`).
    """
    @classmethod
    def setUpClass(cls):
        cls.db=SQLTarget(os.environ["BOOKING_SQL_TEST_TARGET"])
        cls.db.check_owned()
        declared=installation();declared["database_targets"]["web"]["role"]="appointment_system_web"
        # Whatever an earlier module left; the standard installation is put back after (plug_fixtures).
        install(cls.db,declared,business_3())
        cls.addClassCleanup(standard,cls.db)
        cls.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        cls.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")

    def setUp(self):
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        self.db.sql("TRUNCATE appointment_system.checkout_contexts CASCADE;"
                    "UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true;"
                    "TRUNCATE appointment_system.provider_inbox;")
        # Her rows, accounts, closures and calendars from an earlier test or module go first (sql_settings_v3).
        SettingsV3Fixture.forget_format_3(self);SettingsV3Fixture.forget_meet_calendars(self)
        # They go after each test too, so a later module (or a subclass whose own setUpClass runs instead of this one's)
        # meets none of them, as before; the web login is provisioned here for the same reason.
        self.addCleanup(SettingsV3Fixture.forget_meet_calendars,self);self.addCleanup(SettingsV3Fixture.forget_format_3,self)
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        self.accounts={}
        self.spec=business_3()
        self.set_policy(self.spec)
        SettingsV3Fixture.connect_account(self,PROVIDER)
        SettingsV3Fixture.calendar(self,PROVIDER)
        self.account=self.accounts[PROVIDER]
        self.starts=self.offered_starts()
        self.assertGreaterEqual(len(self.starts),3)

    def set_policy(self,spec):
        """The saved document becomes `spec` (format 3); her row keeps `business()`'s weekly windows as her hours."""
        self.version=fingerprint(spec)
        SettingsV3Fixture.use(self,spec)
        SettingsV3Fixture.fill(self,PROVIDER,booking_profile()|{"hours":hours_3()})
        self.db.scalar("SELECT appointment_system.refresh_public_read();")

    def name_calendar(self):
        """Her calendar named in the installation (`resource_calendars` and `resource_notifications`, as the move names a
        provider's), so that a format 3 calendar job can finish (065: the calendar's owner must be declared); the
        installation is put back after the test. Opt-in: a module that saves documents without her keeps the plain one."""
        initial=self.db.value("SELECT specification FROM appointment_system.installation WHERE singleton;")
        self.addCleanup(lambda:self.db.sql("UPDATE appointment_system.installation SET specification="+literal(initial)+"::jsonb WHERE singleton;"))
        address={PROVIDER:PROVIDER+"@example.test"}
        self.db.sql("UPDATE appointment_system.installation SET specification="+
                    literal(initial|{"resource_notifications":address,"resource_calendars":address})+"::jsonb WHERE singleton;")
        # The worker's own reading of the installation names her too (the email renderer checks her copy's address).
        named=email_messages.installation()|{"resource_notifications":address,"resource_calendars":address}
        patcher=mock.patch.object(email_messages,"installation",return_value=named);patcher.start();self.addCleanup(patcher.stop)

    def with_pack(self):
        """The English twin saved with the move's message pack (`format_3_twin.english`, `pack_3`): format 3 renders every
        email from the pack (`email_delivery`), so the modules that send one use it. The pack goes after the test (a pack
        has no removal; a later test's document need not fit it)."""
        self.spec=english(self.spec);self.set_policy(self.spec)
        self.addCleanup(self.db.sql,"TRUNCATE appointment_system.message_packs CASCADE;")
        self.db.scalar("SELECT appointment_system.configure_message_pack("+literal(pack_3(self.spec))+"::jsonb,'Synthetic pack');")

    def local_day(self,days):
        return self.db.scalar("SELECT ((clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+"+str(days)+")::text;")

    def offered_starts(self,count=8):
        """The first `count` free starts of the next nine local days, as the web login is offered them."""
        starts=[]
        for days in range(1,10):
            answer=self.db.value("SELECT appointment_system.available_times("+literal(SERVICE)+","+literal(self.local_day(days))+
                                 "::date,1);",role="appointment_system_web")
            starts+=[slot["starts_at"] for slot in answer.get("slots",[])]
        return [datetime.fromisoformat(value).isoformat() for value in sorted(starts,key=datetime.fromisoformat)[:count]]

    def promise(self,service=SERVICE):
        return self.db.scalar("SELECT appointment_system.settings_digest(appointment_system.booking_promise("+
                              literal(PROVIDER)+","+literal(service)+"));") or None

    def set_hours(self,windows):
        """Her weekly hours become version 1's `weekly_windows` (a list of weekday, start and end), in format 3's form."""
        hours=[{"weekday":w["weekday"],"start":w["start"],"end":w["end"],"start_grace_minutes":0,"extra_starts":[]} for w in windows]
        SettingsV3Fixture.fill(self,PROVIDER,booking_profile()|{"hours":hours})
        self.db.scalar("SELECT appointment_system.refresh_public_read();")

    def draft(self,*,start=None,context=None,**changes):
        request=str(uuid4());context=context or str(uuid4())
        if self.db.scalar("SELECT EXISTS(SELECT 1 FROM appointment_system.checkout_contexts WHERE id="+literal(context)+"::uuid);")=="f":
            self.db.sql("SELECT appointment_system.api_create_context("+literal(context)+",'"+uuid4().hex*2+"');",
                        role="appointment_system_web")
        payload={"request_id":request,"full_name":"Synthetic Customer","email":"customer@example.test",
                 "phone":"+919876543210","service_id":SERVICE,"promise":self.promise(changes.get("service_id",SERVICE)),
                 "starts_at":start or self.starts[0],"questions":1,"birth_date":None,
                 "birth_time":"","birth_place":"","notes":"","normalization_version":3,"booking_for":"self","language":self.spec["languages"][0]}
        payload.update(changes)
        return {"context":context,"request":request,"receipt":uuid4().hex*2,"payload":payload,"hash":fingerprint(payload)}

    def admit(self,draft):
        return self.db.scalar("SELECT appointment_system.admit_checkout("+",".join(literal(draft[k])
                              for k in ("context","request","receipt","hash"))+");",role="appointment_system_web")

    def ready(self):
        """The host's ready list (050's `p_expected`): her connected account."""
        return [{"provider_id":PROVIDER}|self.account]

    def reserve(self,draft,*,account=True):
        if self.admit(draft) not in ("pending","committed"):
            return {"code":"admission_rejected"}
        parameters=",".join(literal(draft[k]) for k in ("context","request","receipt","hash"))
        return self.db.value("SELECT appointment_system.reserve_configured_checkout("+parameters+","+
                             literal(draft["payload"])+"::jsonb,"+(literal(self.ready())+"::jsonb" if account else "NULL")+");",
                             role="appointment_system_web")

    def booking(self,**changes):
        draft=self.draft(**changes);result=self.reserve(draft)
        self.assertEqual(result["code"],"reserved",result)
        draft["booking"]=result["booking_id"]
        return draft

    def start_order(self,draft):
        return self.db.scalar("SELECT appointment_system.start_order_creation("+literal(draft["context"])+","+
                              literal(draft["booking"])+");",role="appointment_system_web")

    def record_order(self,draft,order="order_synthetic"):
        encoded="NULL" if order is None else literal(order)
        return self.db.scalar("SELECT appointment_system.record_order_creation("+literal(draft["context"])+","+
                              literal(draft["booking"])+","+self.paid_by()+","+encoded+");",
                              role="appointment_system_web")

    def capture(self,draft,*,payment="pay_synthetic",amount=210000,evidence="a"*64):
        return self.db.scalar("SELECT appointment_system.observe_payment("+literal(draft["context"])+","+
                              literal(draft["booking"])+","+self.paid_by()+","+
                              literal(payment)+",'order_synthetic',"+literal(evidence)+",'captured',"+
                              str(amount)+",'INR',0,true);",role="appointment_system_web")

    def paid_by(self):
        """Her account's merchant, mode and credential version, as the order and the payment name them."""
        return ",".join(literal(self.account[key]) for key in ("merchant_id","mode","credential_version"))

class BookingSQL(BookingFixture):
    def test_matching_retry_returns_same_booking_and_changed_body_is_refused(self):
        saved=self.booking()
        self.assertEqual(self.reserve(saved),{"code":"existing","booking_id":saved["booking"]})
        saved["payload"]["full_name"]="Changed Customer"
        result=self.reserve(saved)
        self.assertEqual(result["code"],"request_conflict")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings;"),"1")

    def test_one_context_cannot_create_two_unresolved_orders_but_another_context_is_independent(self):
        first=self.booking()
        blocked=self.reserve(self.draft(context=first["context"],start=self.starts[1]))
        self.assertEqual(blocked["code"],"checkout_in_progress")
        second=self.booking(start=self.starts[1])
        self.assertNotEqual(first["booking"],second["booking"])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings;"),"2")

    def test_concurrent_same_slot_has_one_winner_and_no_deadlock(self):
        drafts=[self.draft() for _ in range(40)]
        start=Barrier(len(drafts),timeout=30)
        def compete(draft):
            start.wait()
            return self.reserve(draft)
        with ThreadPoolExecutor(max_workers=len(drafts)) as executor:
            results=list(executor.map(compete,drafts))
        self.assertEqual(sum(result["code"]=="reserved" for result in results),1)
        self.assertEqual(sum(result["code"]=="time_unavailable" for result in results),39)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings;"),"1")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.slot_claims WHERE released_at IS NULL;"),"1")
        # Admission reserves an intention, not an external payable order.
        # The competitors cannot leave additional provider attempts behind.
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.payment_orders;"),"1")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.payment_orders WHERE attempted_at IS NOT NULL OR provider_order_id IS NOT NULL;"),"0")

    def test_buffer_occupancy_rejects_an_adjacent_start_and_does_not_change_the_appointment(self):
        self.spec["buffer_after_minutes"]=15;self.set_policy(self.spec)
        first=self.booking()
        other=self.reserve(self.draft(start=self.starts[1]))
        self.assertEqual(other["code"],"time_unavailable")
        observed=self.db.value("SELECT jsonb_build_object('appointment',b.ends_at-b.starts_at,'occupied',c.ends_at-c.starts_at)"
                               " FROM appointment_system.bookings b JOIN appointment_system.slot_claims c ON c.booking_id=b.id;")
        self.assertEqual(observed,{"appointment":"00:30:00","occupied":"00:45:00"})
        self.assertEqual(self.start_order(first),"t")

    def test_expiry_releases_capacity_without_clearing_another_context(self):
        first=self.booking()
        self.db.sql("UPDATE appointment_system.bookings SET created_at=clock_timestamp()-interval '15 minutes',hold_expires_at=clock_timestamp()-interval '1 second'"
                    " WHERE id="+literal(first["booking"])+";")
        self.booking()
        self.assertEqual(self.db.scalar("SELECT active_checkout_id::text FROM appointment_system.checkout_contexts"
                                       " WHERE id="+literal(first["context"])+";"),first["booking"])
        self.assertEqual(self.db.scalar("SELECT resolution FROM appointment_system.payment_orders"
                                       " WHERE booking_id="+literal(first["booking"])+";"),"never_attempted_abandoned")

    def test_missing_payment_setup_and_stale_quote_do_not_create_a_hold(self):
        self.assertEqual(self.reserve(self.draft(),account=False)["code"],"payment_not_configured")
        # Chunk 03 (lane VR): format 3's stale price is a stale promise, answered `promise_changed` (version 1's was a
        # stale `quote_version`, answered `quote_changed`).
        self.assertEqual(self.reserve(self.draft(promise="f"*64))["code"],"promise_changed")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings;"),"0")

    def test_quantity_and_optional_phone_are_decided_from_the_same_policy(self):
        # Chunk 03 (lane VR): the format 3 twin's per-question service (was version 1's `business(per_question=True)`).
        self.spec=business_3(per_question=True)
        self.spec["required_contacts"]=["email"];self.set_policy(self.spec)
        saved=self.booking(questions=3,phone="")
        self.assertEqual(self.db.scalar("SELECT amount_paise FROM appointment_system.bookings WHERE id="+
                                       literal(saved["booking"])+";"),"630000")
        # Chunk 03 (lane VR): format 3 refuses more questions than the service takes as invalid details (version 1's
        # quote found no price and answered `service_unavailable`).
        self.assertEqual(self.reserve(self.draft(start=self.starts[1],questions=4))["code"],"invalid_details")

    def test_booking_otp_is_required_when_configured_and_cannot_be_reused(self):
        self.spec["booking_verification"]["email"]=True;self.set_policy(self.spec)
        self.assertEqual(self.reserve(self.draft())["code"],"verification_required")
        allowed=self.draft();grant="d"*64
        self.db.sql("INSERT INTO appointment_system.booking_verification_grants"
                    "(digest,context_id,email,purpose,policy_digest,expires_at) VALUES ("+
                    literal(grant)+","+literal(allowed["context"])+",'customer@example.test','booking',"
                    "appointment_system.verification_policy(appointment_system.current_business()),clock_timestamp()+interval '5 minutes');")
        allowed["payload"]["verification_grant"]=grant;allowed["hash"]=fingerprint(allowed["payload"])
        result=self.reserve(allowed);self.assertEqual(result["code"],"reserved")
        used=self.db.scalar("SELECT consumed_request::text FROM appointment_system.booking_verification_grants WHERE digest="+literal(grant)+";")
        self.assertEqual(used,allowed["request"])

    def test_lost_order_reply_stays_unknown_and_cannot_issue_a_second_create(self):
        saved=self.booking();self.assertEqual(self.start_order(saved),"t")
        self.assertEqual(self.record_order(saved,None),"creation_unknown")
        self.assertEqual(self.start_order(saved),"f")
        self.assertEqual(self.record_order(saved),"ready")
        self.assertEqual(self.start_order(saved),"f")

    def test_captured_payment_confirms_once_and_queues_single_obligations(self):
        saved=self.booking();self.start_order(saved);self.record_order(saved)
        self.assertEqual(self.capture(saved),"confirmed")
        self.assertEqual(self.capture(saved),"confirmed")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.accepted_payments;"),"1")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.delivery_jobs;"),"5")

    def test_capture_after_off_keeps_evidence_and_routes_to_private_review(self):
        saved=self.booking();self.start_order(saved);self.record_order(saved)
        self.db.sql("UPDATE appointment_system.control_product_state SET enabled=false;")
        self.assertEqual(self.capture(saved),"payment_needs_review")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.payment_observations;"),"1")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.accepted_payments;"),"0")
        self.assertEqual(self.db.scalar("SELECT reason FROM appointment_system.payment_cases;"),"booking_disabled")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.slot_claims WHERE released_at IS NULL;"),"0")

    def test_late_capture_does_not_steal_the_reallocated_slot(self):
        late=self.booking();self.start_order(late);self.record_order(late)
        self.db.sql("UPDATE appointment_system.bookings SET created_at=clock_timestamp()-interval '15 minutes',hold_expires_at=clock_timestamp()-interval '1 second'"
                    " WHERE id="+literal(late["booking"])+";")
        current=self.booking()
        self.assertEqual(self.capture(late),"payment_needs_review")
        self.assertEqual(self.db.scalar("SELECT booking_id::text FROM appointment_system.slot_claims WHERE released_at IS NULL;"),
                         current["booking"])
