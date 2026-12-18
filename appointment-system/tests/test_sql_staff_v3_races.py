"""P2 staff races on a real database (plan chunk 03 part A, §6): saves and staff moves in flight, all invented.

Each test holds one side's transaction open with its locks (the Docker held()/holding() helpers, so no
native socket is needed) and runs the other side meanwhile: the other side must wait, never deadlock,
and then decide from what was committed. The order is checkout's (S16): the advisory pair,
intake_settings, the context, her row, then the capacity window.
"""
from copy import deepcopy
import json
from uuid import uuid4
from tools.checks.sql_target import literal
from .settings_v3_cases import provider,service
from .sql_settings_v3 import WEB,booking_profile
from .test_resource_booking import resource_business
from .test_sql_staff_v3 import StaffV3Fixture,instant

# Ruling W-R1 (065, changed behaviour): the format 3 policy also carries `read`, the public read's own body.
POLICY_KEYS={'settings_version','server_now','schedule_browsing_open','booking_verification_policy_hash','required_contacts','booking_verification',
             'read'}


class StaffRaceFixture(StaffV3Fixture):
    def answers(self,output):
        return [json.loads(line) for line in output.splitlines() if line.startswith('{')]


class OwnerSaveRaceSQL(StaffRaceFixture):
    """The owner archives her (D-83: her upcoming bookings stay) while a staff member moves one of them."""

    def setUp(self):
        super().setUp()
        # Someone must stay active and shown (U6), so a second astrologer takes the site.
        self.document['providers'].append(provider('bina',names={'hi':'बीना जी','en':'Bina ji'}))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile())
        self.booking=self.confirmed()
        self.archived=deepcopy(self.document)
        self.archived['providers'][0].update(status='archived',shown=False)

    def archive_statement(self):
        return self.save_statement(self.archived,reason='Synthetic archive of an astrologer')

    def test_a_move_in_flight_makes_the_archive_wait_and_both_commit(self):
        thread,outcome=self.holding(self.move_statement(self.booking,'11:00'),role='abs_company')
        saved,waited=self.timed(self.archive_statement(),role='abs_company')
        self.assertTrue(saved['saved']);self.assertGreater(waited,1)
        self.assertEqual(self.answers(self.committed(thread,outcome))[0]['code'],'rescheduled')
        self.assertEqual(instant(self.row(self.booking)['starts_at']),instant(self.at('11:00')))
        # Once she is archived, the moved booking stays and can be cancelled, but not moved again.
        self.assertEqual(self.move(self.booking,'11:30',revision=2),{'code':'resource_unavailable'})
        self.assertEqual(self.cancel(self.booking,revision=2)['code'],'cancelled')

    def test_an_archive_in_flight_is_waited_for_and_then_refuses_the_move(self):
        thread,outcome=self.holding(self.archive_statement(),role='abs_company')
        answer,waited=self.timed(self.move_statement(self.booking,'11:00'))
        self.committed(thread,outcome)
        self.assertEqual(answer,{'code':'resource_unavailable'});self.assertGreater(waited,1)
        self.assertEqual((self.revision(self.booking),self.action(self.booking)),(1,None))


class ProfileSaveRaceSQL(StaffRaceFixture):
    """Her hours change while a staff member moves her booking: the move uses the hours it waited for."""

    def setUp(self):
        super().setUp()
        self.booking=self.confirmed()
        self.later=booking_profile()
        for window in self.later['hours']:window|={'start':'14:00','end':'16:00','extra_starts':[]}

    def test_her_hours_save_in_flight_is_waited_for_and_her_new_hours_decide(self):
        thread,outcome=self.holding(self.profile_statement(self.later),role='abs_company')
        answer,waited=self.timed(self.move_statement(self.booking,'14:00'))
        self.committed(thread,outcome)
        self.assertEqual(answer['code'],'rescheduled');self.assertGreater(waited,1)
        # The old hours are gone for the next move.
        self.assertEqual(self.move(self.booking,'11:00',revision=2),{'code':'time_unavailable'})

    def test_a_move_in_flight_makes_her_hours_save_wait_and_keeps_the_old_hours(self):
        thread,outcome=self.holding(self.move_statement(self.booking,'11:00'),role='abs_company')
        saved,waited=self.timed(self.profile_statement(self.later),role='abs_company')
        self.assertTrue(saved['saved']);self.assertGreater(waited,1)
        self.assertEqual(self.answers(self.committed(thread,outcome))[0]['code'],'rescheduled')
        self.assertEqual(instant(self.row(self.booking)['starts_at']),instant(self.at('11:00')))
        self.assertEqual(self.move(self.booking,'14:00',revision=2)['code'],'rescheduled')


class CutOverStaffRaceSQL(StaffRaceFixture):
    """A v2 to v3 save in flight: the staff time context and the policy wait, then answer format 3 (S12). Since chunk 03
    (plan 8.1, 072's company_save_settings_body) that save is the operator's alone, the move's step 6
    (tools/install/move.py): its settings and her profile in one transaction, as the maintenance login; the company
    session's save over a version 2 document is refused (`test_sql_v12_retired`), as `test_sql_settings_v3_closed`'s
    CutOverSQL already holds it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The maintenance login runs the operator's save (066), registered here so the module stands alone.
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def setUp(self):
        super().setUp()
        self.forget_format_3()
        self.use(resource_business(),rows=False)
        # The first format 3 save creates her empty row; the same transaction fills her hours.
        self.thread,self.saving=self.holding(
            'SELECT appointment_system.operator_save_settings('+literal(str(uuid4()))+','+literal(self.document)+'::jsonb,NULL);'
            'SELECT appointment_system.operator_save_profile('+literal(str(uuid4()))+",'asha',"+literal(booking_profile())+
            "::jsonb,'Settings moved to format 3');",role='abs_maintenance')

    def test_the_site_state_waits_and_answers_in_the_v3_shape(self):
        # Chunk 02's security review L2: the room's staff read of the time zone and today is site.state (068); the time
        # context left the logins. It waits for the save in flight, then answers format 3.
        answer,waited=self.timed(self.statement('studio_site_state'))
        self.committed(self.thread,self.saving)
        self.assertGreater(waited,1)
        self.assertEqual((answer['code'],answer['timezone'],[item['id'] for item in answer['providers']]),
                         ('ok','Asia/Kolkata',['asha']))

    def test_the_policy_waits_and_answers_the_narrow_v3_shape(self):
        answer,waited=self.timed('SELECT appointment_system.public_policy();',role=WEB)
        self.committed(self.thread,self.saving)
        self.assertGreater(waited,1)
        self.assertEqual(set(answer),POLICY_KEYS)
        self.assertEqual((answer['settings_version'],answer['required_contacts']),(3,['phone']))
