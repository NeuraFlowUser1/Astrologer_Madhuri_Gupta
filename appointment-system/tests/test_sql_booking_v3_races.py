"""P2 races on a real database (plan chunk 02, §6): saves and checkouts in flight, all invented.

Each test holds one side's transaction open with its locks and runs the other side meanwhile: the
other side must wait, never deadlock, and then decide from what was committed (S16's lock order:
the advisory pair, intake_settings, her row, then the read's state).
"""
from copy import deepcopy
import json
import time
from uuid import uuid4
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .settings_v3_cases import provider,service
from .sql_settings_v3 import ABSENT,LOCAL_STARTS,WEB,BookingV3Fixture,booking_profile
from .test_resource_booking import resource_business

PROMISE={'provider_id':'asha','service_id':'asha-first','payment':'online','amount_paise':60000,'maximum_questions':1,
         'pricing_kind':'fixed','duration_minutes':45,'cancellation':{'rule':'talk','hours':None}}


class RaceFixture(BookingV3Fixture):
    def timed(self,statement,*,role=WEB):
        started=time.monotonic()
        answer=self.db.value(statement,role=role)
        return answer,time.monotonic()-started

    def answers(self,output):
        return [json.loads(line) for line in output.splitlines() if line.startswith('{')]


class OwnerSaveRaceSQL(RaceFixture):
    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina',names={'hi':'बीना जी','en':'Bina ji'}))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile())

    def test_a_checkout_in_flight_makes_the_owner_save_wait_and_both_commit(self):
        draft=self.draft();self.assertEqual(self.admit(draft),'pending')
        thread,outcome=self.holding(self.reserve_statement(draft),role=WEB)
        changed=deepcopy(self.document);changed['services'][0]['pricing']['amount_paise']=70000
        saved,waited=self.timed(self.save_statement(changed),role='abs_company')
        self.assertTrue(saved['saved']);self.assertGreater(waited,1)
        self.assertEqual(self.answers(self.committed(thread,outcome))[0]['code'],'reserved')
        # The booking holds the terms promised when it was taken; the next visitor sees the new fee.
        self.assertEqual(self.db.scalar('SELECT amount_paise FROM appointment_system.bookings;'),'60000')
        self.assertEqual(self.promised()['amount_paise'],70000)

    def test_an_owner_save_in_flight_is_waited_for_and_then_decides(self):
        mine,theirs=self.draft(),self.draft(start=self.at('12:00'))
        for draft in (mine,theirs):self.assertEqual(self.admit(draft),'pending')
        changed=deepcopy(self.document);changed['services'][1]['pricing']['amount_paise']=90000
        thread,outcome=self.holding(self.save_statement(changed),role='abs_company')
        answer,waited=self.timed(self.reserve_statement(mine))
        self.committed(thread,outcome)
        self.assertEqual(answer['code'],'reserved');self.assertGreater(waited,1)
        self.document=changed
        changed=deepcopy(self.document);changed['services'][0]['pricing']['amount_paise']=70000
        thread,outcome=self.holding(self.save_statement(changed),role='abs_company',seconds=4)
        answer,waited=self.timed(self.reserve_statement(theirs))
        self.committed(thread,outcome)
        promise=PROMISE|{'amount_paise':70000}
        self.assertEqual(answer,{'code':'promise_changed','promise':promise,'promise_digest':fingerprint(promise)})
        self.assertGreater(waited,1)


class ProfileSaveRaceSQL(RaceFixture):
    def test_her_profile_save_in_flight_is_waited_for_and_her_new_hours_decide(self):
        draft=self.draft();self.assertEqual(self.admit(draft),'pending')
        later=booking_profile()
        for window in later['hours']:window|={'start':'14:00','end':'16:00','extra_starts':[]}
        thread,outcome=self.holding(self.profile_statement(later),role='abs_company')
        answer,waited=self.timed(self.reserve_statement(draft))
        self.committed(thread,outcome)
        self.assertEqual(answer,{'code':'time_unavailable'});self.assertGreater(waited,1)
        self.assertEqual(self.local_starts(self.available())[0],'14:00')

    def test_a_checkout_in_flight_makes_her_profile_save_wait_and_both_commit(self):
        draft=self.draft();self.assertEqual(self.admit(draft),'pending')
        thread,outcome=self.holding(self.reserve_statement(draft),role=WEB)
        profile=booking_profile();profile['contact']['phone']['shown']=True
        saved,waited=self.timed(self.profile_statement(profile),role='abs_company')
        self.assertTrue(saved['saved']);self.assertGreater(waited,1)
        self.assertEqual(self.answers(self.committed(thread,outcome))[0]['code'],'reserved')


class CutOverRaceSQL(RaceFixture):
    """A v2 to v3 save in flight: the old page's calls wait, then meet format 3 (S12, one way). Since chunk 03 (plan 8.1,
    072's company_save_settings_body) that save is the operator's alone, the move's step 6 (tools/install/move.py): its
    settings and her profile in one transaction, as the maintenance login; the company session's save over a version 2
    document is refused (`test_sql_v12_retired`), as `test_sql_settings_v3_closed`'s CutOverSQL already holds it. A page
    drawn on the version 2 document before step 6 is still the move window's case, so its checkout keeps its meaning."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The maintenance login runs the operator's save (066), registered here so the module stands alone.
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def setUp(self):
        super().setUp()
        self.forget_format_3()
        self.older=resource_business();self.use(self.older,rows=False)
        # A request from a page drawn on the v2 document, as storage sends it (no format 3 fields).
        self.waiting=self.draft(service_id='first',payment_method='online',quote_version=fingerprint(self.older),email='visitor@example.test',
                                normalization_version=2,promise=ABSENT,booking_for=ABSENT)
        self.assertEqual(self.admit(self.waiting),'pending')
        # She is bookable the moment the save commits (as CutOverSQL in test_sql_settings_v3_closed): paid at the
        # consultation, her route needs no account (051, 054), and her calendar is connected for Google Meet (047).
        self.document['site']['online_payment']=False;self.calendar('asha')
        # The first format 3 save creates her empty row; the same transaction fills her hours.
        self.thread,self.saving=self.holding(
            'SELECT appointment_system.operator_save_settings('+literal(str(uuid4()))+','+literal(self.document)+'::jsonb,NULL);'
            'SELECT appointment_system.operator_save_profile('+literal(str(uuid4()))+",'asha',"+literal(booking_profile())+
            "::jsonb,'Settings moved to format 3');",role='abs_maintenance')

    def test_availability_waits_and_answers_in_the_v3_shape(self):
        answer,waited=self.timed("SELECT appointment_system.available_times('asha-first',"+literal(str(self.day))+'::date,1);')
        self.committed(self.thread,self.saving)
        self.assertGreater(waited,1)
        # 051/054: her direct promise names the route and the owner's code switch.
        self.assertEqual((answer['settings_version'],answer['promise']),(3,fingerprint(PROMISE|{'payment':'direct','phone_code':False})))
        self.assertEqual(self.local_starts(answer),LOCAL_STARTS)

    def test_a_v2_shaped_checkout_waits_and_is_told_to_refresh(self):
        answer,waited=self.timed(self.reserve_statement(self.waiting))
        self.committed(self.thread,self.saving)
        self.assertGreater(waited,1)
        self.assertEqual(answer,{'code':'upgrade_required'})
        self.assertEqual((self.outcome(self.waiting),self.bookings()),('rejected',0))

    def test_the_checkout_context_waits_and_stays_open(self):
        answer,waited=self.timed('SELECT to_jsonb(appointment_system.booking_browsing_open());')
        self.committed(self.thread,self.saving)
        self.assertGreater(waited,1)
        self.assertIs(answer,True)
