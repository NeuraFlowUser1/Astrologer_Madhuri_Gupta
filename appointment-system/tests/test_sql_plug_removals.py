"""Migration 064 on a real target (contract `docs/room-plug.md` §9.7, §20, §22; plan §13, §15): the website's own sign-ins
are gone, every record stays, the removal pass carries the plug's rows, the restore barrier ends every lease and shuts the
plug, and each login reaches exactly its list.

Run on a target migrated through 064 (a lane applies its scratch copy after `--reset` until the merge point).
"""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from tools.checks.sql_target import literal
from .plug_fixtures import lease
from .test_sql_booking import BookingFixture
from .test_sql_company import CompanyFixture

COMPANY,MAINTENANCE,PROVIDER='abs_company','abs_maintenance','abs_provider'
# The sign-ins' functions and tables 064 drops (a sample of each family; the migration's own check covers every one).
GONE_FUNCTIONS=('company_login_begin','company_login_password','company_second_step_finish','company_set_up_open',
    'company_recover_check','company_credential_begin','company_account_summary','provision_company_password',
    'provision_company_identity','company_session_touch','control_session_end','provider_code_start','provider_password_finish',
    'provider_new_session','provider_end_access','company_invite_provider','queue_provider_invitation','studio_session',
    'studio_logout','staff_signin_start','staff_signin_finish','entry_studio_session')
GONE_TABLES=('provider_accounts','provider_invitations','provider_code_challenges','provider_code_actions',
    'provider_password_attempts','company_second_steps','company_recovery_codes','company_pending_second_steps',
    'company_set_up_links')
KEPT_TABLES=('provider_sessions','provider_sign_in_events','provider_security_events','company_account_events',
    'company_login_attempts','company_credentials','control_company_sessions','studio_sessions','google_attempts')


class RemovalsSQL(CompanyFixture,BookingFixture):
    @classmethod
    def setUpClass(cls):
        BookingFixture.setUpClass.__func__(cls);CompanyFixture.setUpClass.__func__(cls)

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.control_restore_operations CASCADE;'
                    'TRUNCATE appointment_system.plug_requests,appointment_system.plug_sign_outs;'
                    "UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;")
        CompanyFixture.setUp(self);BookingFixture.setUp(self)
        for login,purpose in ((MAINTENANCE,'maintenance'),('abs_worker','worker')):
            self.db.scalar('SELECT appointment_system.provision_login('+literal(login)+','+literal(purpose)+');')
        self.operation=str(uuid4());self.external=self.db.value('SELECT appointment_system.control_snapshot();')

    def tearDown(self):
        self.db.sql('TRUNCATE appointment_system.control_restore_operations CASCADE;'
                    "UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;")

    def count(self,statement):return int(self.db.scalar('SELECT count(*) FROM '+statement+';'))

    def exists(self,name):
        return self.db.scalar("SELECT EXISTS(SELECT 1 FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
                              "AND proname="+literal(name)+");")=='t'

    # ---------- what is gone, what stays ----------

    def test_the_sign_ins_are_gone_and_their_records_stay(self):
        for name in GONE_FUNCTIONS:self.assertFalse(self.exists(name),name)
        for table in GONE_TABLES:
            self.assertEqual(self.db.scalar("SELECT to_regclass('appointment_system."+table+"') IS NULL;"),'t',table)
        for table in KEPT_TABLES:
            self.assertEqual(self.db.scalar("SELECT to_regclass('appointment_system."+table+"') IS NOT NULL;"),'t',table)
        for name in ('control_authorize','provider_session_check','plug_open','resource_parent','company_save_settings',
                     'entry_claim_message_job','privacy_trace_rows','privacy_remove_day','control_restore_barrier'):
            self.assertTrue(self.exists(name),name)

    def test_no_function_body_names_a_dropped_object(self):
        names=GONE_FUNCTIONS+GONE_TABLES
        found=self.db.value("SELECT coalesce(jsonb_agg(p.proname||':'||d),'[]') FROM pg_proc p CROSS JOIN unnest("+
            "ARRAY["+','.join(literal(name) for name in names)+"]::text[]) d WHERE p.pronamespace='appointment_system'::regnamespace AND "
            "p.prosrc ~ ('(^|[^A-Za-z0-9_$])(appointment_system\\.)?'||d||'([^A-Za-z0-9_$]|$)') "
            "AND NOT (p.proname='journal_provider_event' AND d='provider_accounts');")
        self.assertEqual(found,[])
        # The one written exception is real: the payment provider's accounts, a JSON member, not the dropped table.
        self.assertEqual(self.db.scalar("SELECT prosrc ~ 'provider_accounts' FROM pg_proc WHERE "
                                        "pronamespace='appointment_system'::regnamespace AND proname='journal_provider_event';"),'t')

    def test_a_credential_row_can_hold_neither_a_password_nor_a_set_up(self):
        self.db.sql("DELETE FROM appointment_system.company_credentials WHERE username='removal.proof';"
                    "INSERT INTO appointment_system.company_credentials(subject,username,credential_revision,enabled) "
                    "VALUES('plug-client','removal.proof',1,false);")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.company_credentials WHERE username='removal.proof';")
        for change in ("password_hash=repeat('a',100)","set_up_required=true"):
            with self.subTest(change=change),self.assertRaisesRegex(AssertionError,'company_credentials_set_up_check'):
                self.db.sql('UPDATE appointment_system.company_credentials SET '+change+" WHERE username='removal.proof';")
        self.assertEqual(self.count("appointment_system.company_credentials WHERE password_hash IS NOT NULL OR set_up_required"),0)

    # ---------- the logins' reach ----------

    def reach(self,role):
        return set(self.db.value("SELECT coalesce(jsonb_agg(p.proname),'[]') FROM pg_proc p WHERE "
            "p.pronamespace='appointment_system'::regnamespace AND has_function_privilege("+literal(role)+",p.oid,'EXECUTE');"))

    def test_each_login_reaches_exactly_what_the_plug_the_approval_page_and_the_publisher_call(self):
        company=self.reach('appointment_system_company_access')
        for name in ('plug_open','plug_record','plug_sign_out','plug_end_lease','plug_hello_facts',
                     'control_control_status','control_command','control_command_result','company_business_settings',
                     'company_save_settings','save_provider_profile','owner_resource_link_context','start_owner_resource_consent',
                     'connect_resource_link_context','start_connect_resource_consent','consume_resource_consent',
                     'stage_resource_consent','finish_resource_consent','control_claim_publication','control_finish_publication',
                     'studio_calendar_list','studio_appointment_cancel','studio_support_change','validate_caller',
                     # 068 (part B, changed behaviour): inquiries.answered is the inbox's review, granted back.
                     'studio_inbox_review'):
            self.assertIn(name,company)
        # 068 (rulings P-R1 and B-R): no action calls these any more.
        for name in ('studio_resolve_time','studio_action_result','read_operation_incidents'):
            self.assertNotIn(name,company)
        # 068 (chunk 02's security review L2): nothing calls these any more; 073 (chunk 03 plan 8.1) drops the first and
        # the last (`tests/test_sql_v12_retired.py`, `Retired`).
        for name in ('studio_time_context','control_obligation_summary','company_save_business_settings'):
            self.assertNotIn(name,company)
        for name in ('company_login_begin','control_session_end','studio_session','studio_inbox_list',
                     'studio_inbox_retry','studio_inbox_detail','studio_calendar_close','start_resource_consent',
                     'control_obligation_action','control_publication_schedule','company_sheet_status'):
            self.assertNotIn(name,company)
        provider=self.reach('appointment_system_provider_access')
        # 068 (rulings B-R 2 and B4-R): studio_action_result and studio_resolve_time are dropped.
        self.assertEqual(provider,{'studio_appointment_cancel','studio_appointment_detail',
            'studio_appointment_reschedule','studio_booking_by_number','studio_calendar_close_resource','studio_calendar_list',
            'studio_calendar_month','studio_calendar_range','studio_calendar_reopen',
            'validate_caller',
            # 068 (part B): site.state, site.retry and bookings.free_times in provider scope.
            'studio_site_state','studio_site_retry','studio_move_times',
            # 070 (chunk 03 lane S, build map 7.4): a staff key's own hours, bookings and connection link, and the
            # provider scope of bookings.find and bookings.correct_contact.
            'plug_booking_search','staff_own_profile','staff_own_profile_save','staff_resource_connect_link',
            'studio_booking_lookup','studio_support_change'})
        self.assertEqual(self.count("pg_proc WHERE pronamespace='appointment_system'::regnamespace AND "
                                    "has_function_privilege('public',oid,'EXECUTE')"),0)
        # Security review L3: the studio's old staff login reaches nothing, but stays registrable (upgrades keep working).
        self.assertEqual(self.reach('appointment_system_staff_access'),set())
        self.db.scalar("SELECT appointment_system.provision_login('abs_staff','staff');")
        self.assertNotEqual(self.db.sql("SELECT appointment_system.validate_caller(gen_random_uuid(),'test','staff',1);",
                                        role='abs_staff',check=False).returncode,0)

    # ---------- the re-made functions ----------

    def test_the_studio_can_no_longer_be_a_resource_parent(self):
        self.db.scalar("SELECT appointment_system.provision_login('abs_staff','staff');")
        # The old staff login cannot even call the start (L3); 064's resource_parent has no studio branch either
        # (its definition is checked below), so no other login could pass a staff session.
        definition=self.db.scalar("SELECT pg_get_functiondef('appointment_system.resource_parent(text,text,text,text,text,boolean)'::regprocedure);")
        self.assertNotIn('studio',definition);self.assertIn("p_authority='company'",definition)
        with self.assertRaisesRegex(AssertionError,'permission denied'):
            self.db.sql("SELECT appointment_system.start_resource_consent('staff',"+literal('c'*64)+",NULL,'client',"+
                        literal(str(uuid4()))+",'calendar',"+literal('d'*64)+","+literal('e'*64)+",'encrypted',"+
                        literal(str(uuid4()))+",'client');",role='abs_staff')

    def test_a_live_studio_session_names_no_actor_and_a_wrong_place_is_access_unavailable(self):
        # 064 (review L3): even a studio session left live (as an upgrade from 1.0.1 could carry before its revocation)
        # names no actor, and the company login at any place but the support area gets an ordinary refusal.
        session=uuid4().hex*2;client='123456789-syntheticclient.apps.googleusercontent.com'
        origin=self.db.scalar("SELECT appointment_system.installation_value('origin');")
        self.db.sql("INSERT INTO appointment_system.studio_identities(role,subject) VALUES('client','123456789') ON CONFLICT(role) DO UPDATE SET subject=excluded.subject;"
            'INSERT INTO appointment_system.studio_sessions(digest,role,subject,client_id,origin,expires_at) VALUES ('+literal(session)+
            ",'client','123456789',"+literal(client)+','+literal(origin)+",clock_timestamp()+interval '1 hour');")
        self.assertIsNone(self.db.value('SELECT to_jsonb(appointment_system.studio_calendar_actor('+','.join(literal(x) for x in (session,client,origin))+'));'))
        definition=self.db.scalar("SELECT pg_get_functiondef('appointment_system.studio_calendar_actor(text,text,text)'::regprocedure);")
        self.assertNotIn('studio_sessions',definition);self.assertNotIn('control_admission',definition)
        self.db.scalar("SELECT appointment_system.provision_login('abs_company','company');")
        answer=self.db.value('SELECT appointment_system.studio_calendar_list('+','.join(literal(x) for x in (session,client,origin))+
            ",current_date,NULL);",role=COMPANY)
        self.assertEqual(answer,{'code':'access_unavailable'})

    def test_old_provider_code_and_account_messages_are_closed_never_sent(self):
        definition=self.db.scalar("SELECT pg_get_functiondef('appointment_system.entry_claim_message_job(text)'::regprocedure);")
        self.assertIn("closed:='message_code_expired';",definition)
        self.assertIn("closed:='message_invitation_ended';",definition)
        self.assertNotIn('provider_accounts',definition);self.assertNotIn('provider_invitations',definition)

    def test_archiving_her_still_ends_her_sessions(self):
        # Since 066 (G10) the save's text is its body's; company_save_settings calls it with no principal.
        definition=self.db.scalar("SELECT pg_get_functiondef('appointment_system.company_save_settings_body(text,text,text,uuid,bigint,jsonb,text)'::regprocedure);")
        self.assertIn("revoked_reason='archived'",definition);self.assertNotIn('provider_end_access',definition)

    # ---------- the removal pass ----------

    def old_plug_rows(self,days):
        """One row of each plug table, ended or written `days` ago."""
        # One fixed instant (each clock_timestamp() call would differ and break the lease's own time checks).
        instant=literal((datetime.now(timezone.utc)-timedelta(days=days)).isoformat())+'::timestamptz'
        sub=str(uuid4());sid=uuid4().hex*2;lease_id=str(uuid4());jti=uuid4().hex*2
        self.db.sql(
            'INSERT INTO appointment_system.plug_requests(jti_digest,received_at,sub,role,action,kind,sid,outcome,finished_at) VALUES('+
            literal(jti)+','+instant+','+literal(sub)+",'master','plug.hello','read',"+literal(sid)+",'ok',"+instant+');'
            'INSERT INTO appointment_system.plug_sign_outs(sid,signed_out_at) VALUES('+literal(sid)+','+instant+');'
            'INSERT INTO appointment_system.plug_leases(id,sid,sub,role,scope,identity,session_digest,sst,created_at,ends_at,'
            'last_used_at,fresh_until,sxp,ended_at,ended_reason) VALUES('+literal(lease_id)+','+literal(uuid4().hex*2)+','+
            literal(sub)+",'master','owner','plug-team',"+literal(uuid4().hex*2)+','+instant+"-interval '1 hour',"+instant+
            "-interval '1 hour',"+instant+','+instant+"-interval '1 hour',"+instant+"-interval '50 minutes',"+instant+','+instant+
            ",'signed_out');")
        return {'plug_requests':jti,'plug_sign_outs':sid,'plug_leases':lease_id}

    def test_the_removal_pass_removes_the_plug_s_rows_366_days_after_they_end_and_not_before(self):
        old=self.old_plug_rows(400);recent=self.old_plug_rows(30)
        cutoff="clock_timestamp()-interval '366 days'"
        traced=self.db.value("SELECT jsonb_agg(jsonb_build_object('source',source,'key',key)) FROM "
                             "appointment_system.privacy_trace_rows("+cutoff+") WHERE source LIKE 'plug_%';")
        keys={(row['source'],row['key']) for row in traced}
        for source,key in old.items():self.assertIn((source,key),keys,source)
        for source,key in recent.items():self.assertNotIn((source,key),keys,source)
        # RD-48: the plug keeps no people, keys or operations of its own, so its only rows are these three.
        self.assertEqual({row['source'] for row in traced},{'plug_requests','plug_sign_outs','plug_leases'})
        targets=self.db.value("SELECT jsonb_agg(DISTINCT target) FROM appointment_system.privacy_trace_rows("+cutoff+
                              ") WHERE source LIKE 'plug_%';")
        removed=sum(int(self.db.scalar("SELECT appointment_system.privacy_remove_day('message_traces',"+literal(target)+","+
                                       cutoff+");")) for target in targets)  # owner-only: the privacy runner calls it
        self.assertGreaterEqual(removed,3)
        for source,key in old.items():
            column={'plug_requests':'jti_digest','plug_sign_outs':'sid','plug_leases':'id::text'}[source]
            self.assertEqual(self.count('appointment_system.'+source+' WHERE '+column+'='+literal(key)),0,source)
        for source,key in recent.items():
            column={'plug_requests':'jti_digest','plug_sign_outs':'sid','plug_leases':'id::text'}[source]
            self.assertEqual(self.count('appointment_system.'+source+' WHERE '+column+'='+literal(key)),1,source)
        # A live lease is never in the pass; a lease nobody used again for over a year is
        # over (contract §9.5: 30 minutes unused) although its end was never written, and it goes.
        session,_,_,_=lease(self.db,role='master')
        forgotten=lease(self.db,role='client_owner')[0]
        self.db.sql("UPDATE appointment_system.plug_leases SET created_at=created_at-interval '400 days',sst=sst-interval '400 days',"
                    "sxp=sxp-interval '400 days',ends_at=ends_at-interval '400 days',last_used_at=last_used_at-interval '400 days',"
                    "fresh_until=fresh_until-interval '400 days' WHERE session_digest="+literal(forgotten)+';')
        traced=lambda digest:self.count("appointment_system.privacy_trace_rows("+cutoff+") t JOIN appointment_system.plug_leases l "
                                        "ON t.source='plug_leases' AND t.key=l.id::text WHERE l.session_digest="+literal(digest))
        self.assertEqual((traced(session),traced(forgotten)),(0,1))

    # ---------- the restore barrier ----------

    def restore(self):
        return self.db.value('SELECT appointment_system.control_restore_barrier('+literal(self.operation)+','+
                             literal(self.external)+'::jsonb);',role=MAINTENANCE)

    def test_a_restore_ends_every_lease_shuts_the_plug_and_records_its_time(self):
        owner_session,_,_,_=lease(self.db,role='client_owner')
        before=self.db.value("SELECT jsonb_build_object('company',(SELECT count(*) FROM appointment_system.company_account_events "
            "WHERE kind='restore_confirm_again'),'provider',(SELECT count(*) FROM appointment_system.provider_security_events "
            "WHERE kind='restore_confirm_again'));")
        result=self.restore();self.assertFalse(result['replayed'])
        self.assertEqual(self.count('appointment_system.plug_leases WHERE ended_at IS NULL'),0)
        self.assertGreaterEqual(self.count("appointment_system.plug_leases WHERE ended_reason='restore'"),2)
        self.assertEqual(self.count('appointment_system.control_company_sessions WHERE revoked_at IS NULL'),0)
        self.assertEqual(self.db.scalar("SELECT ended_reason FROM appointment_system.control_company_sessions WHERE token_hash="+
                                        literal(owner_session)+";"),'lease_ended')
        state=self.db.value("SELECT to_jsonb(s) FROM appointment_system.plug_state s WHERE singleton;")
        self.assertEqual((state['shut'],state['shut_by']),(True,'restore'))
        self.assertIsNotNone(state['restored_at']);self.assertEqual(state['shut_at'],state['restored_at'])
        self.assertEqual(self.count("appointment_system.google_resource_connect_links WHERE expires_at>clock_timestamp()"),0)
        self.assertEqual(state['shut_reason'],'Restore reconciliation; check the room before reopening')
        self.assertEqual(self.count("appointment_system.google_resource_owner_links WHERE expires_at>clock_timestamp()"),0)
        after=self.db.value("SELECT jsonb_build_object('company',(SELECT count(*) FROM appointment_system.company_account_events "
            "WHERE kind='restore_confirm_again'),'provider',(SELECT count(*) FROM appointment_system.provider_security_events "
            "WHERE kind='restore_confirm_again'));")
        self.assertEqual((after['company'],after['provider']),(before['company']+1,before['provider']+1))
        self.assertTrue(self.restore()['replayed'])
