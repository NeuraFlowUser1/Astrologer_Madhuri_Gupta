"""Private setting changes are fenced, replayable and preserve accepted work."""
from copy import deepcopy
from uuid import uuid4
from .test_sql_company import CompanyFixture
from .test_sql_booking import BookingFixture
from tools.checks.sql_target import literal

class BusinessSettingsSQL(CompanyFixture,BookingFixture):
    def setUp(self):
        BookingFixture.setUp(self);CompanyFixture.setUp(self)
        self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")

    def settings(self):
        return self.db.value('SELECT appointment_system.company_business_settings('+literal(self.token)+');',role='abs_company')

    def save(self,settings,*,operation=None,revision=None,reason='Synthetic business settings change'):
        operation=operation or str(uuid4());revision=revision or self.settings()['revision']
        return self.db.value('SELECT appointment_system.company_save_business_settings('+literal(self.token)+','+
            literal(self.csrf)+','+literal(str(operation))+','+str(revision)+','+literal(settings)+'::jsonb,'+literal(reason)+');',role='abs_company')

    # Chunk 02's security review L2 (068, changed behaviour): every save is format 3 and nothing calls the version 1/2
    # save, so company_save_business_settings left the company login. Its four rule tests here (an accepted fee kept,
    # a replay, one winner from one revision, fresh password for new work) went with it; the format 3 save keeps its own
    # replay, stale-revision, one-winner and fresh-password tests (test_sql_settings_v3_save). Chunk 03 (lane V, plan
    # 8.1, changed behaviour): 073 drops the older save itself, so the company login meets no function.
    def test_the_company_login_no_longer_reaches_the_older_save(self):
        old=self.settings();updated=deepcopy(old['settings']);updated['notice_minutes']=45
        with self.assertRaisesRegex(AssertionError,'function appointment_system.company_save_business_settings\\(.*\\) does not exist'):
            self.save(updated)
        self.assertEqual(self.settings()['revision'],old['revision'])
        self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system.company_save_business_settings("
            "text,text,uuid,bigint,jsonb,text)') IS NULL;"),'t')

    def test_malformed_or_foreign_scope_configuration_cannot_write_and_public_role_cannot_edit(self):
        old=self.settings();invalid=deepcopy(old['settings']);invalid['timezone']='Unreal/Timezone'
        with self.assertRaises(AssertionError):self.save(invalid)
        self.assertEqual(self.settings()['revision'],old['revision'])
        attempted=self.db.sql('SELECT appointment_system.company_business_settings('+literal(self.token)+');',role='appointment_system_web',check=False)
        self.assertNotEqual(attempted.returncode,0)
