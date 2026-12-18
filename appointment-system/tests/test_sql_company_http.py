"""The owner-scope bodies against real purpose SQL, through the real company login and the real error mapping.

2.0 (chunk 01): the company routes, their cookies and the password sign-in are gone; the plug's owner-scope actions
(`fees.read`, `website.read`, `fees.save`, `website.save`, `hours.read`, `hours.save`, part B's `site.state`) run the same
bodies (`owner_operations.py`) with a master lease's session (`plug_fixtures.lease`). These tests keep every engine
check the routes made; the plug's own refusals, body limits and headers are tested with the plug.
"""
from copy import deepcopy
import json
from uuid import uuid4
import psycopg
from appointment_system.owner_operations import BusinessChange,ProfileChange,profile_for,save_profile_for,save_settings_for,settings_for
from appointment_system.plug_body import MAX_BODY,MAX_SETTINGS_BODY
from appointment_system.request_budget import BudgetCursor
from appointment_system.service_control import ControlDatabase,ControlError
from psycopg.types.json import Jsonb
from .fixtures import business
from .settings_v3_cases import base,between_measures,provider,service
from .sql_settings_v3 import SettingsV3Fixture,empty_profile,full_profile
from .test_sql_company import CompanyFixture


class Bridge(ControlDatabase):
    """The real `call`, so real errors meet the real mapping. Only the connection is test-only."""
    def __init__(self,target):self.target=target
    def connect(self):
        return psycopg.connect(host=self.target.native_socket(),dbname=getattr(self.target,'database','postgres'),user='abs_company',
                               cursor_factory=BudgetCursor,prepare_threshold=None)


def compact(value):
    """The room's encoding of a body (contract §1): UTF-8, non-ASCII raw, compact separators."""
    return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode()


class CompanyHTTP(CompanyFixture):
    def setUp(self):
        super().setUp();self.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        # The master lease made by the fixture's own setUp is this test's session (self.token, self.csrf).
        self.company=Bridge(self.db)

    def settings(self):return settings_for(self.company,self.token)

    def save(self,settings,*,csrf=None,**body):
        change=BusinessChange.model_validate({'operation_id':str(uuid4()),'revision':self.settings()['revision'],'settings':settings}|body)
        return save_settings_for(self.company,self.token,csrf or self.csrf,change)

    def profile(self,provider_id,profile,*,csrf=None,**body):
        change=ProfileChange.model_validate({'operation_id':str(uuid4()),'revision':'1','profile':profile}|body)
        return save_profile_for(self.company,self.token,csrf or self.csrf,provider_id,change)

    def assertRefused(self,call,status,code):
        with self.assertRaises(ControlError) as refused:call()
        self.assertEqual((refused.exception.status,refused.exception.code),(status,code))
        self.assertNotIn('refresh',refused.exception.message or '')
        return refused.exception

    def format_3(self,document=None):
        """Saved format 3 with `asha` filled in and every other provider's row left empty."""
        self.addCleanup(SettingsV3Fixture.forget_format_3,self)
        document=document or base();SettingsV3Fixture.use(self,document);SettingsV3Fixture.fill(self,'asha',full_profile())
        return document

    def two_people(self):
        document=base();document['providers'].append(provider('bina'));document['services'].append(service('bina-first','bina'))
        self.format_3(document);SettingsV3Fixture.fill(self,'bina',full_profile());return document

    def test_format_3_saves_through_the_body_and_the_older_format_cannot_follow(self):
        document=self.format_3()
        current=self.settings();self.assertEqual(current['settings'],document)
        changed=deepcopy(document);changed['notice_minutes']=60
        saved=self.save(changed);self.assertEqual(saved['upcoming_bookings'],[])
        self.assertEqual(self.settings()['settings'],changed)
        change=BusinessChange.model_validate({'operation_id':str(uuid4()),'revision':saved['revision'],'settings':business(),
            'reason':'Back to the older format'})
        self.assertRefused(lambda:save_settings_for(self.company,self.token,self.csrf,change),422,'invalid_company_request')

    def test_after_set_up_the_owner_fills_her_row_and_nothing_is_stuck(self):
        document=base();document['providers'].append(provider('bina'));self.format_3(document)
        read=profile_for(self.company,self.token,'bina')
        self.assertEqual(read,{'provider_id':'bina','revision':'1','profile':empty_profile()})
        changed=deepcopy(document);changed['notice_minutes']=60
        self.assertTrue(self.save(changed)['saved'])
        body={'operation_id':str(uuid4()),'revision':read['revision'],'profile':full_profile(),'reason':'  Owner added her hours '}
        saved=save_profile_for(self.company,self.token,self.csrf,'bina',ProfileChange.model_validate(body))
        self.assertEqual(saved,{'saved':True,'provider_id':'bina','revision':'2'})
        self.assertEqual(save_profile_for(self.company,self.token,self.csrf,'bina',ProfileChange.model_validate(body)),saved)
        self.assertEqual(profile_for(self.company,self.token,'bina')['profile'],full_profile())
        self.assertEqual(self.db.scalar("SELECT reason FROM appointment_system.provider_profile_actions WHERE provider_id='bina';"),'Owner added her hours')
        stale=ProfileChange.model_validate(body|{'operation_id':str(uuid4())})
        self.assertRefused(lambda:save_profile_for(self.company,self.token,self.csrf,'bina',stale),409,'company_state_changed')

    def test_her_row_needs_a_live_session_and_its_token(self):
        self.format_3();body={'operation_id':str(uuid4()),'revision':'1','profile':full_profile()}
        with self.assertRaises(ControlError):save_profile_for(self.company,self.token,'f'*64,'asha',ProfileChange.model_validate(body))
        with self.assertRaises(ControlError):profile_for(self.company,'0'*64,'asha')
        self.assertEqual(profile_for(self.company,self.token,'asha')['revision'],'1')

    def test_the_largest_profile_fits_the_plug_body_and_saves(self):
        self.format_3();largest=full_profile()
        largest['hours']=[{'weekday':d%7,'start':f'{d//7:02d}:00','end':f'{d//7:02d}:50','start_grace_minutes':0,
                           'extra_starts':[f'{d//7:02d}:{m:02d}' for m in range(0,48,2)]} for d in range(28)]
        largest['contact_hours']=[{'weekday':d%7,'start':f'{d//7:02d}:00','end':f'{d//7:02d}:30'} for d in range(28)]
        largest['contact']['map']={'shown':True,'kind':'pin','label':'न'*80,'url':'https://maps.example.test/'+'a'*2000}
        body={'operation_id':str(uuid4()),'provider':'asha','revision':'1','profile':largest,'reason':'n'*300}
        self.assertLessEqual(len(compact(body)),MAX_BODY)
        self.assertEqual(self.profile('asha',largest,reason='n'*300)['revision'],'2')

    def test_every_refusal_an_owner_can_act_on_arrives_with_its_own_code_and_words(self):
        document=self.two_people()
        def changed(edit):
            value=deepcopy(document);edit(value);return value
        def hide(value):value['providers'][1]['shown']=False
        def demote(value):value['providers'][1].update(status='draft',shown=False)
        def add(value):value['providers'].append(provider('chitra'))
        def remove(value):value['providers'].pop();value['services'].pop()
        def remove_offer(value):value['offers']=[]
        def last(value):value['providers'][0]['shown']=False;value['providers'][1]['shown']=False
        def note(value):value['providers'][0]['payment']['direct_note']['en']='Call 98765.43210 first'
        self.assertRefused(lambda:self.save(changed(hide)),422,'reason_required')
        self.assertRefused(lambda:self.save(changed(demote),reason='Owner changed her mind'),422,'status_move_refused')
        self.assertRefused(lambda:self.save(changed(add)),422,'provider_must_start_draft')
        self.assertRefused(lambda:self.save(changed(remove),reason='Owner changed her mind'),409,'provider_must_stay')
        self.assertRefused(lambda:self.save(changed(remove_offer)),409,'offer_must_stay')
        self.assertRefused(lambda:self.save(changed(last),reason='Owner changed her mind'),422,'last_shown_provider')
        self.assertRefused(lambda:self.save(changed(note)),422,'direct_note_refused')
        self.assertRefused(lambda:self.save(between_measures()),422,'settings_too_large')
        self.assertRefused(lambda:self.profile('nobody',full_profile()),404,'unknown_provider')
        self.assertRefused(lambda:profile_for(self.company,self.token,'nobody'),404,'unknown_provider')
        self.assertRefused(lambda:self.profile('asha',{'hours':[]}),422,'invalid_provider_profile')
        self.assertRefused(lambda:self.profile('asha',full_profile()|{'note':'Asha\u0000ji'}),422,'invalid_provider_profile')
        self.assertRefused(lambda:self.profile('asha',full_profile()|{'hours':[]}),422,'provider_incomplete')

    def test_the_largest_settings_document_fits_the_settings_body(self):
        document=self.format_3()
        body={'operation_id':str(uuid4()),'revision':'1','settings':document,'reason':'n'*300}
        self.assertLessEqual(len(compact(body)),MAX_SETTINGS_BODY)
        self.assertGreater(MAX_SETTINGS_BODY,MAX_BODY)

    def test_the_shown_provider_refusal_is_worded_neutrally(self):
        document=self.format_3();document['providers'][0]['shown']=False
        refused=self.assertRefused(lambda:self.save(document,reason='Owner changed her mind'),422,'last_shown_provider')
        self.assertEqual(refused.message,'At least one provider must stay active and shown.')

    def test_a_booked_service_and_a_held_time_refuse_by_name(self):
        document=self.two_people();document['services'].append(service('asha-second'));self.format_3(document)
        SettingsV3Fixture.fill(self,'bina',full_profile());SettingsV3Fixture.place_booking(self,'asha',service='asha-second',state='cancelled')
        moved=deepcopy(document);moved['services'][2]['provider_id']='bina'
        self.assertRefused(lambda:self.save(moved),409,'booked_service_stays')
        removed=deepcopy(document);del removed['services'][2]
        self.assertRefused(lambda:self.save(removed),409,'service_must_stay')
        # Chunk 03 (lane VR): `forget_format_3` now leaves the format 3 twin saved; this last check is the first format 3
        # save over a version 1 document (066's set-up branch), so that document is saved here. Chunk 03 (072, plan
        # section 8.1; changed behaviour, build map row V-6): that save is the operator's alone (the move's step 6), so the
        # company session is refused before any claim is judged and nothing is written; the claim rule
        # (`provider_has_claims`) is proven through the operator's save in `test_sql_settings_v3_save` `OneWaySQL`.
        SettingsV3Fixture.forget_to_version_1(self)
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES('"+str(uuid4())+
                    "','Synthetic closure',clock_timestamp()+interval '1 day',clock_timestamp()+interval '2 days','default');")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.slot_claims WHERE closure_reason='Synthetic closure';")
        older=self.db.value('SELECT appointment_system.current_business();');self.assertEqual(older['version'],1)
        self.assertRefused(lambda:self.save(base()),422,'invalid_company_request')
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'),older)

    def test_what_the_parser_would_stop_the_database_refuses_with_the_same_code(self):
        hidden=base();hidden['providers'][0]['shown']=False
        with self.assertRaises(ControlError) as refused:
            self.company.call('SELECT appointment_system.company_save_settings(%s,%s,%s,%s,%s,%s)',(self.token,self.csrf,uuid4(),1,Jsonb(hidden),'Owner changed her mind'))
        self.assertEqual((refused.exception.status,refused.exception.code),(422,'last_shown_provider'))

    def test_an_error_outside_the_list_keeps_the_generic_answer(self):
        self.format_3()
        broken=base()|{'timezone':'Example/Nowhere'}
        refused=self.assertRefused(lambda:self.save(broken),422,'invalid_company_request')
        self.assertIsNone(refused.message)

    def test_a_business_change_checks_the_token_and_the_revision_before_any_write(self):
        # Chunk 02's security review L2: every save is format 3 (the version 1/2 save left the company login), so this
        # runs on a format 3 document.
        self.format_3()
        current=self.settings();spec=deepcopy(current['settings']);spec['notice_minutes']=45
        body={'operation_id':str(uuid4()),'revision':current['revision'],'settings':spec,'reason':'Synthetic settings change'}
        with self.assertRaises(ControlError):save_settings_for(self.company,self.token,'f'*64,BusinessChange.model_validate(body))
        self.assertEqual(self.settings()['revision'],current['revision'])
        first=save_settings_for(self.company,self.token,self.csrf,BusinessChange.model_validate(body));self.assertTrue(first['saved'])
        self.assertEqual(save_settings_for(self.company,self.token,self.csrf,BusinessChange.model_validate(body)),first)
        body['operation_id']=str(uuid4())
        with self.assertRaises(ControlError) as refused:save_settings_for(self.company,self.token,self.csrf,BusinessChange.model_validate(body))
        self.assertEqual(refused.exception.status,409)

    def test_owner_scope_time_reads_left_the_company_login(self):
        client,place=self.client_id,self.place
        # Rulings P-R1 and B4-R (068, changed behaviour): the room converts times with the time zone site.state gives,
        # so studio_resolve_time is dropped; chunk 02's security review L2 (068): nothing calls studio_time_context
        # either, so the company login no longer reaches it.
        with self.assertRaises(ControlError):
            self.company.call('SELECT appointment_system.studio_resolve_time(%s,%s,%s,%s,%s)',
                (self.token,client,place,'2026-11-03T16:00','Asia/Kolkata'))
        with self.assertRaises(ControlError):
            self.company.call('SELECT appointment_system.studio_time_context(%s,%s,%s)',(self.token,client,place))
