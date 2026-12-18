"""S5-S8, S11, S12: the owner's format 3 save, its refusals and its one-way door."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4
from appointment_system.serialization import fingerprint
# Chunk 03 (J10, lane VP): the engine refuses a version 1 or 2 document; its reader moved, unchanged, to tools/format3/legacy.py.
from tools.format3 import legacy
from tools.checks.sql_target import literal
from .fixtures import business
from .settings_v3_cases import between_measures,largest,offer,over_ceiling,provider,service
from .sql_settings_v3 import UNSUPPORTED,SettingsV3Fixture,full_profile
from .test_resource_booking import resource_business

REASON='Owner explained this change'


class SavingSQL(SettingsV3Fixture):
    def test_saving_moves_the_policy_and_keeps_who_when_before_and_the_document(self):
        before=self.settings();changed=deepcopy(self.document);changed['notice_minutes']=60
        operation=str(uuid4());result=self.save(changed,operation=operation)
        digest=fingerprint(changed)
        self.assertEqual(result,{'saved':True,'revision':str(int(before['revision'])+1),'quote_version':digest,'upcoming_bookings':[]})
        self.assertEqual(self.settings()['settings'],changed)
        row=self.db.value("SELECT to_jsonb(a) FROM appointment_system.company_configuration_actions a WHERE operation_id="+literal(operation)+";")
        self.assertEqual((row['specification'],row['reason'],row['settings_digest'],row['previous_settings_digest'],row['result']),
                         (changed,None,digest,before['quote_version'],result))
        self.assertEqual(row['expected_revision'],int(before['revision']))
        self.assertTrue(row['actor'])

    # Chunk 02's security review L2 (068): `test_the_older_save_records_what_came_before_too` went with the version 1/2
    # save's grant (no login reaches it; OneWaySQL below proves the refusal).

    def test_a_replay_answers_as_the_first_save_did_and_anything_changed_is_refused(self):
        first=deepcopy(self.document);first['notice_minutes']=60;operation=str(uuid4());revision=self.settings()['revision']
        saved=self.save(first,operation=operation,revision=revision,reason='  '+REASON+' ')
        self.assertEqual(self.save(first,operation=operation,revision=revision,reason=REASON),saved)
        self.assertEqual(self.save(first,operation=operation,revision=revision,reason='\t'+REASON+' '),saved)
        other=deepcopy(first);other['notice_minutes']=90
        for statement in (self.save_statement(other,operation=operation,revision=revision,reason=REASON),
                          self.save_statement(first,operation=operation,revision=revision,reason='A different reason'),
                          self.save_statement(first,operation=operation,revision=revision),
                          self.save_statement(first,operation=operation,revision=int(revision)+1,reason=REASON)):
            self.refused('P0409','configuration operation changed',statement)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.company_configuration_actions WHERE operation_id='+literal(operation)+';'),'1')

    def test_a_replay_from_someone_else_is_refused(self):
        operation=str(uuid4());revision=self.settings()['revision'];changed=deepcopy(self.document);changed['notice_minutes']=60
        self.save(changed,operation=operation,revision=revision)
        self.db.sql("UPDATE appointment_system.company_configuration_actions SET actor='somebody-else' WHERE operation_id="+literal(operation)+";")
        self.refused('P0409','configuration operation changed',self.save_statement(changed,operation=operation,revision=revision))

    def test_an_empty_reason_replays_as_no_reason(self):
        first=deepcopy(self.document);first['notice_minutes']=60;operation=str(uuid4());revision=self.settings()['revision']
        saved=self.save(first,operation=operation,revision=revision,reason='')
        self.assertEqual(self.save(first,operation=operation,revision=revision,reason='   '),saved)
        self.assertEqual(self.save(first,operation=operation,revision=revision),saved)
        self.assertEqual(self.db.scalar('SELECT reason IS NULL FROM appointment_system.company_configuration_actions WHERE operation_id='+literal(operation)+';'),'t')

    def test_a_stale_revision_is_refused_with_its_own_message(self):
        revision=self.settings()['revision'];changed=deepcopy(self.document);changed['notice_minutes']=60
        self.save(changed,revision=revision)
        self.refused('P0409','settings changed',self.save_statement(self.document,revision=revision))

    def test_a_document_or_request_that_fails_a_check_never_reaches_the_policy(self):
        before=self.settings();broken=deepcopy(self.document);broken['timezone']='Example/Nowhere'
        self.refused('P0422','invalid business settings',self.save_statement(broken))
        for statement in (self.save_statement(self.document,revision=0),self.save_statement(self.document,revision=9223372036854775807)):
            self.refused('P0422','invalid business settings',statement)
        self.refused('P0422','invalid business settings','SELECT appointment_system.company_save_settings('+literal(self.token)+','+literal(self.csrf)+',NULL,1,'+literal(self.document)+'::jsonb,NULL);')
        self.refused('P0422','invalid business settings','SELECT appointment_system.company_save_settings('+literal(self.token)+','+literal(self.csrf)+','+literal(str(uuid4()))+',NULL,'+literal(self.document)+'::jsonb,NULL);')
        self.assertEqual(self.settings()['revision'],before['revision'])

    def test_too_large_has_its_own_message_and_the_size_between_the_measures_counts(self):
        self.refused('P0422','settings too large',self.save_statement(over_ceiling()))
        self.refused('P0422','settings too large',self.save_statement(between_measures()))

    def test_only_format_3_goes_through_this_save(self):
        older=legacy.parse(business())
        self.refused('P0422',UNSUPPORTED,self.save_statement(older))
        self.refused('P0422',UNSUPPORTED,'SELECT appointment_system.company_save_settings('+literal(self.token)+','+literal(self.csrf)+','+literal(str(uuid4()))+',1,NULL,NULL);')

    def test_it_needs_a_current_session_the_token_for_it_and_a_fresh_password_for_new_work(self):
        changed=deepcopy(self.document);changed['notice_minutes']=60
        wrong=self.save_statement(changed).replace(literal(self.token),"'"+'b'*64+"'")
        self.refused('P0401','company session rejected',wrong)
        forged=self.save_statement(changed).replace(literal(self.csrf),"'"+'b'*64+"'")
        self.refused('P0401','company session rejected',forged)
        self.refused('P0422','invalid business settings',self.save_statement(changed).replace(literal(self.csrf),'NULL'))
        operation=str(uuid4());revision=self.settings()['revision'];saved=self.save(changed,operation=operation,revision=revision)
        self.stale_session()
        self.assertEqual(self.save(changed,operation=operation,revision=revision),saved)
        self.refused('P0401','company session rejected',self.save_statement(self.document))

    def test_the_realistic_largest_document_saves_inside_the_request_budget(self):
        document=largest();self.document=document;self.use(document)
        self.db.sql('UPDATE appointment_system.provider_profiles SET hours='+literal(full_profile()['hours'])+'::jsonb,contact_hours='+
                    literal(full_profile()['contact_hours'])+"::jsonb WHERE updated_by='test';")
        changed=deepcopy(document);changed['notice_minutes']=60
        script="BEGIN;SET LOCAL statement_timeout='5s';"+self.save_statement(changed)+"COMMIT;"
        self.db.sql(script,role='abs_company')
        self.assertEqual(self.settings()['settings'],changed)

    def test_two_saves_from_one_revision_have_one_winner(self):
        revision=self.settings()['revision'];barrier=Barrier(2)
        def change(value):
            updated=deepcopy(self.document);updated['notice_minutes']=value;barrier.wait()
            try:return self.save(updated,revision=revision)
            except AssertionError as error:
                self.assertIn('settings changed',str(error));return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(change,[45,60]))
        self.assertEqual(sum(result is not None for result in results),1)
        self.assertEqual(int(self.settings()['revision']),int(revision)+1)

    def test_one_operation_sent_twice_at_once_saves_once(self):
        revision=self.settings()['revision'];operation=str(uuid4());barrier=Barrier(2)
        updated=deepcopy(self.document);updated['notice_minutes']=75
        def send(_):
            barrier.wait();return self.save(updated,operation=operation,revision=revision)
        with ThreadPoolExecutor(max_workers=2) as pool:first,second=pool.map(send,range(2))
        self.assertEqual(first,second)
        self.assertEqual(int(self.settings()['revision']),int(revision)+1)


class ReasonSQL(SettingsV3Fixture):
    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',full_profile())

    def turned(self,*changes):
        document=deepcopy(self.document)
        for path,value in changes:
            target=document
            for step in path[:-1]:target=target[step]
            target[path[-1]]=value
        return document

    BIG=((('site','online_payment'),False),(('site','offers'),False),(('site','enquiry'),False),
         (('providers',1,'shown'),False),(('providers',1,'booking'),False),(('providers',1,'payment','online'),False))

    def test_each_big_change_is_refused_without_a_reason_and_saved_with_one(self):
        for change in self.BIG:
            with self.subTest(change):
                document=self.turned(change)
                self.refused('P0422','reason required',self.save_statement(document))
                self.refused('P0422','reason required',self.save_statement(document,reason='   '))
                operation=str(uuid4());self.save(document,operation=operation,reason=REASON)
                self.assertEqual(self.db.scalar('SELECT reason FROM appointment_system.company_configuration_actions WHERE operation_id='+literal(operation)+';'),REASON)
                self.document=document;self.use(document)
                self.save(self.turned((change[0],True)))
                self.document=self.settings()['settings']

    def test_archiving_needs_a_reason_from_active_and_from_draft(self):
        archived=self.turned((('providers',1,'status'),'archived'),(('providers',1,'shown'),False))
        self.refused('P0422','reason required',self.save_statement(archived))
        self.document['providers'].append(provider('chitra',status='draft',shown=False));self.use(self.document)
        discarded=self.turned((('providers',2,'status'),'archived'))
        self.refused('P0422','reason required',self.save_statement(discarded))

    def test_small_changes_and_turning_things_on_need_no_reason(self):
        self.document['site']['offers']=False;self.document['providers'][1]['shown']=False;self.document['providers'][1]['booking']=False
        self.document['providers'][1]['payment']['online']=False;self.use(self.document)
        on=self.turned((('site','offers'),True),(('providers',1,'shown'),True),(('providers',1,'booking'),True),
                       (('providers',1,'payment','online'),True),(('site','birth_details'),False),(('notice_minutes',),60))
        self.assertTrue(self.save(on)['saved'])

    def test_her_last_enabled_service_going_off_counts_as_closing_her_booking(self):
        off=self.turned((('services',1,'enabled'),False))
        self.refused('P0422','reason required',self.save_statement(off))
        self.assertTrue(self.save(off,reason=REASON)['saved'])

    def test_one_service_of_several_going_off_needs_no_reason(self):
        self.document['services'].append(service('bina-second','bina'));self.use(self.document)
        self.assertTrue(self.save(self.turned((('services',1,'enabled'),False)))['saved'])

    def test_a_service_going_off_needs_no_reason_where_the_public_could_not_book_anyway(self):
        for closed in (('shown',False),('booking',False),('status','draft')):
            with self.subTest(closed=closed):
                self.document['providers'][1]=provider('bina',**dict([closed],shown=False if closed[0]!='booking' else True))
                self.document['services'][1]['enabled']=True;self.use(self.document)
                self.assertTrue(self.save(self.turned((('services',1,'enabled'),False)))['saved'])

    def test_the_last_enabled_offer_going_off_counts_as_the_offers_switch(self):
        off=self.turned((('offers',0,'enabled'),False))
        self.refused('P0422','reason required',self.save_statement(off))
        self.assertTrue(self.save(off,reason=REASON)['saved'])

    def test_one_offer_of_several_or_a_list_already_off_needs_no_reason(self):
        self.document['offers'].append(offer('second-course'));self.use(self.document)
        self.assertTrue(self.save(self.turned((('offers',0,'enabled'),False)))['saved'])
        self.document['site']['offers']=False;self.use(self.document)
        self.assertTrue(self.save(self.turned((('offers',0,'enabled'),False),(('offers',1,'enabled'),False)))['saved'])

    def test_a_reason_given_must_fit_even_when_none_was_needed(self):
        changed=self.turned((('notice_minutes',),60))
        for reason in ('four','n'*301,'Long enough\nbut split','Long enough\u0085too'):
            with self.subTest(reason=reason[:20]):
                self.refused('P0422','invalid business settings',self.save_statement(changed,reason=reason))
        self.assertTrue(self.save(changed,reason='  '+'n'*300+'  ')['saved'])

    def test_a_short_reason_is_not_stretched_by_its_spaces(self):
        self.refused('P0422','invalid business settings',self.save_statement(self.turned((('notice_minutes',),60)),reason='  abc  '))


class ProvidersSQL(SettingsV3Fixture):
    def people(self,*entries):
        document=deepcopy(self.document)
        document['providers']+=list(entries)
        return document

    def test_every_status_move_is_allowed_or_refused_as_s5_lists(self):
        moves={('draft','active'):True,('active','archived'):True,('archived','active'):True,('draft','archived'):True,
               ('draft','draft'):True,('active','active'):True,('archived','archived'):True,
               ('active','draft'):False,('archived','draft'):False}
        for (before,after),allowed in moves.items():
            with self.subTest(before=before,after=after):
                self.use(self.people(provider('mover',status=before,shown=False)))
                self.document['providers']=self.document['providers'][:1]
                document=self.people(provider('mover',status=after,shown=False))
                if allowed:self.assertTrue(self.save(document,reason=REASON)['saved'])
                else:self.refused('P0422','provider status move not allowed',self.save_statement(document,reason=REASON))
                self.use(self.document,rows=False)

    def test_a_new_provider_starts_as_draft_and_her_empty_row_comes_with_the_save(self):
        draft=self.people(provider('bina',status='draft',shown=False))
        self.save(draft);self.document=draft
        row=self.db.value("SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id='bina';")
        self.assertEqual((row['revision'],row['hours'],row['contact_hours'],row['answering_phone']),(1,[],[],False))
        self.assertTrue(row['updated_by'])
        self.assertEqual(self.save_profile({'hours':[],'contact_hours':[],'contact':row['contact'],'answering_phone':False},provider='bina')['revision'],'2')
        for status,shown in (('active',False),('archived',False)):
            with self.subTest(status=status):
                self.refused('P0422','new provider must start as draft',self.save_statement(self.people(provider('chitra',status=status,shown=shown)),reason=REASON))
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.provider_profiles WHERE provider_id='chitra';"),'0')

    def test_a_refused_save_leaves_no_row_behind(self):
        document=self.people(provider('bina',status='draft',shown=False));document['offers']=[]
        self.refused('P0409','removed offer must be archived or switched off',self.save_statement(document))
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.provider_profiles WHERE provider_id='bina';"),'0')

    def test_a_provider_is_never_removed(self):
        self.use(self.people(provider('bina',status='draft',shown=False)))
        self.refused('P0409','removed provider must be archived or switched off',self.save_statement(self.document))

    def test_an_offer_is_switched_off_not_removed(self):
        document=deepcopy(self.document);document['offers']=[]
        self.refused('P0409','removed offer must be archived or switched off',self.save_statement(document))
        document=deepcopy(self.document);document['offers'][0]['enabled']=False
        self.assertTrue(self.save(document,reason=REASON)['saved'])

    def test_a_service_leaves_only_if_no_booking_ever_named_it(self):
        two=deepcopy(self.document);two['services'].append(service('asha-second'));self.use(two)
        self.assertTrue(self.save(self.document)['saved'])
        self.use(two);self.place_booking('asha',service='asha-second',state='cancelled')
        self.refused('P0409','removed booked service must be archived or switched off',self.save_statement(self.document))
        off=deepcopy(two);off['services'][1]['enabled']=False
        self.assertTrue(self.save(off)['saved'])

    def hours_only(self):
        row=dict(full_profile(),contact_hours=[]);row['contact']=dict(full_profile()['contact'])
        row['contact']['whatsapp']={'shown':False,'value':None};row['contact']['map']={'shown':False,'kind':None,'label':None,'url':None}
        return row

    def test_completeness_of_an_active_shown_provider(self):
        cases=(('a service goes on with no conversation hours',dict(full_profile(),hours=[]),False,True,False),
               ('her last service goes off with no shown line',self.hours_only(),True,False,False),
               ('a service and hours, no lines',self.hours_only(),True,True,True),
               ('lines and contact hours, no service',dict(full_profile(),hours=[]),False,False,True))
        for name,row,before,after,complete in cases:
            with self.subTest(name):
                self.fill('asha',row);self.document['services'][0]['enabled']=before;self.use(self.document)
                document=deepcopy(self.document);document['services'][0]['enabled']=after;document['notice_minutes']+=5
                if complete:self.assertTrue(self.save(document,reason=REASON)['saved'])
                else:self.refused('P0422','provider incomplete',self.save_statement(document,reason=REASON))

    def test_a_shown_line_with_no_contact_hours_no_longer_stops_her_being_shown(self):
        # S7 since session 3.1 (C2, D-109; provider_complete, 041): contact hours are not required, her hours are.
        self.document['providers'].append(provider('bina',shown=False));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',dict(full_profile(),contact_hours=[]))
        shown=deepcopy(self.document);shown['providers'][1]['shown']=True
        self.assertTrue(self.save(shown)['saved'])

    def test_each_way_of_becoming_active_and_shown_is_checked(self):
        for status,shown in (('draft',False),('active',False),('archived',False)):
            with self.subTest(status=status,shown=shown):
                self.document['providers']=self.document['providers'][:1]+[provider('bina',status=status,shown=shown)]
                self.document['services']=self.document['services'][:1]+[service('bina-first','bina')]
                self.use(self.document)
                now=deepcopy(self.document);now['providers'][1].update(status='active',shown=True)
                self.refused('P0422','provider incomplete',self.save_statement(now))

    def test_someone_else_being_incomplete_blocks_no_save(self):
        self.document['providers'].append(provider('bina'));self.use(self.document)
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.assertTrue(self.save(changed)['saved'])
        hidden=deepcopy(changed);hidden['providers'][0]['shown']=False
        self.assertTrue(self.save(hidden,reason=REASON)['saved'])

    def test_she_may_stay_incomplete_but_no_save_may_make_her_so(self):
        # Row without hours and without a service: incomplete, and a service going on changes nothing.
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('bina-first','bina',enabled=False))
        self.use(self.document)
        on=deepcopy(self.document);on['services'][1]['enabled']=True
        self.assertTrue(self.save(on)['saved'])
        complete=deepcopy(on);complete['services'][1]['enabled']=False
        self.fill('bina',dict(full_profile(),hours=[]))
        self.use(complete)
        self.refused('P0422','provider incomplete',self.save_statement(on))

    def test_a_booked_service_stays_with_its_provider(self):
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('asha-second'))
        self.use(self.document);self.fill('bina',full_profile());self.place_booking('asha',service='asha-second',state='cancelled')
        moved=deepcopy(self.document);moved['services'][1]['provider_id']='bina'
        self.refused('P0409','booked service cannot change provider',self.save_statement(moved))
        self.assertEqual(self.settings()['settings'],self.document)

    def test_a_service_nobody_has_booked_may_move(self):
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('asha-second'))
        self.use(self.document);self.fill('bina',full_profile())
        moved=deepcopy(self.document);moved['services'][1]['provider_id']='bina'
        self.assertTrue(self.save(moved)['saved'])

    def test_a_hidden_or_draft_provider_needs_nothing_yet_and_becoming_shown_is_checked(self):
        document=self.people(provider('bina',status='draft',shown=False));document['services'].append(service('bina-first','bina'))
        self.assertTrue(self.save(document)['saved'])
        shown=deepcopy(document);shown['providers'][1].update(status='active',shown=True)
        self.refused('P0422','provider incomplete',self.save_statement(shown))
        active=deepcopy(document);active['providers'][1].update(status='active')
        self.assertTrue(self.save(active)['saved'])
        self.fill('bina',full_profile())
        self.assertTrue(self.save(shown)['saved'])

    def test_the_last_active_shown_provider_cannot_go(self):
        document=deepcopy(self.document);document['providers'][0]['shown']=False
        self.refused('P0422','no provider active and shown',self.save_statement(document,reason=REASON))
        document=self.people(provider('bina',status='draft',shown=False));document['providers'][0].update(status='archived',shown=False)
        self.refused('P0422','no provider active and shown',self.save_statement(document,reason=REASON))

    def test_a_malformed_providers_list_gets_the_plain_refusal_not_rule_u6(self):
        # P1-R4: U6 is named only for a valid list; nothing here says she was the last one shown.
        for providers in ('none',[],[{'id':'asha'}],[provider(shown=False)|{'status':'unknown'}]):
            with self.subTest(providers=providers):
                self.refused('P0422','invalid business settings',self.save_statement(deepcopy(self.document)|{'providers':providers},reason=REASON))

    def test_hiding_is_allowed_with_upcoming_bookings_and_lists_nothing(self):
        self.document['providers'].append(provider('bina'));self.use(self.document);self.fill('bina',full_profile())
        self.place_booking('bina')
        hidden=deepcopy(self.document);hidden['providers'][1]['shown']=False
        self.assertEqual(self.save(hidden,reason=REASON)['upcoming_bookings'],[])

    def test_archiving_with_upcoming_bookings_is_allowed_and_returns_them(self):
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',full_profile())
        later=self.place_booking('bina',service='bina-first',starts="interval '3 days'")
        sooner=self.place_booking('bina',service='bina-first',state='held',starts="interval '1 day'")
        for skipped in (self.place_booking('bina',service='bina-first',starts="interval '-1 day'",hold="interval '-2 days'"),
                        self.place_booking('bina',service='bina-first',state='cancelled'),
                        self.place_booking('bina',service='bina-first',state='held',hold="interval '-1 minute'"),
                        self.place_booking('asha')):
            self.assertTrue(skipped)
        archived=deepcopy(self.document);archived['providers'][1].update(status='archived',shown=False)
        operation=str(uuid4());revision=self.settings()['revision']
        result=self.save(archived,operation=operation,revision=revision,reason=REASON)
        listed=result['upcoming_bookings']
        self.assertEqual([item['booking_id'] for item in listed],[sooner,later])
        self.assertEqual(set(listed[0]),{'booking_id','reference','provider_id','service_id','state','starts_at'})
        self.assertEqual((listed[0]['provider_id'],listed[0]['state']),('bina','held'))
        self.assertEqual(self.save(archived,operation=operation,revision=revision,reason=REASON),result)
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id='+literal(later)+';'),'confirmed')

    def test_saving_again_while_archived_lists_nothing_new(self):
        self.document['providers'].append(provider('bina',status='archived',shown=False));self.use(self.document)
        self.place_booking('bina')
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.assertEqual(self.save(changed)['upcoming_bookings'],[])


class OneWaySQL(SettingsV3Fixture):
    # Chunk 02's security review L2 (068, changed behaviour): nothing calls the version 1/2 save, so the company login no
    # longer reached it. Chunk 03 (lane V, plan 8.1, changed behaviour): 073 drops that save, so every older save below
    # meets no function at all, before and after format 3 (one way); and 072 gives the first format 3 save over an older
    # document to the operator alone (the move's step 6, the maintenance login's `operator_save_settings`): the company
    # session is refused it (`test_sql_v12_retired`, and `test_the_company_session_cannot_make_the_first_format_3_save`
    # here), so the first save's rules below are proven through the operator's save.
    GONE='function appointment_system.company_save_business_settings(unknown, unknown, unknown, integer, jsonb, unknown) does not exist'

    @classmethod
    def setUpClass(cls):
        super().setUpClass();cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def first_save_statement(self,document,*,reason=None):
        return ('SELECT appointment_system.operator_save_settings('+literal(str(uuid4()))+','+literal(document)+'::jsonb,'+
                literal(reason)+');')

    def first_save(self,document,**changes):
        return self.db.value(self.first_save_statement(document,**changes),role='abs_maintenance')

    def older_save(self,settings,**changes):
        revision=changes.get('revision',self.settings()['revision']);operation=changes.get('operation',str(uuid4()))
        return ('SELECT appointment_system.company_save_business_settings('+literal(self.token)+','+literal(self.csrf)+','+
                literal(operation)+','+str(revision)+','+literal(settings)+"::jsonb,'Older format change');")

    def older_policy(self):
        # Chunk 03 (lane VR, MR-8): `forget_format_3` rests on the format 3 twin now, so the older document is saved here.
        self.forget_format_3();older=legacy.parse(business());self.use(older,rows=False)
        return older

    def test_once_format_3_is_saved_the_older_save_refuses_an_older_document(self):
        self.refused('42883',self.GONE,self.older_save(legacy.parse(business())))

    def test_the_older_save_never_takes_format_3(self):
        self.refused('42883',self.GONE,self.older_save(self.document))
        self.older_policy()
        self.refused('42883',self.GONE,self.older_save(self.document,revision=1))

    def test_no_older_save_before_or_after_format_3_arrives(self):
        older=self.older_policy()
        saved=self.settings();updated=deepcopy(older);updated['notice_minutes']=45;operation=str(uuid4())
        statement=self.older_save(updated,revision=saved['revision'],operation=operation)
        self.refused('42883',self.GONE,statement)
        self.assertEqual(self.settings()['revision'],saved['revision'])
        self.use(self.document)
        self.refused('42883',self.GONE,statement)

    def test_set_up_refuses_an_older_document_after_format_3(self):
        statement='SELECT appointment_system.configure_installation('+literal(self.declared)+'::jsonb,'+literal(legacy.parse(business()))+'::jsonb,true);'
        self.refused('P0422',UNSUPPORTED,statement,role='postgres')

    def test_the_first_format_3_save_needs_no_reason_creates_every_row_and_may_start_active(self):
        self.older_policy()
        self.document['site']['offers']=False
        self.document['providers'].append(provider('bina',status='draft',shown=False))
        result=self.first_save(self.document)
        self.assertTrue(result['saved'])
        self.assertEqual(self.db.scalar('SELECT string_agg(provider_id,\',\' ORDER BY provider_id) FROM appointment_system.provider_profiles;'),'asha,bina')

    def test_providers_the_first_document_left_empty_block_no_later_save(self):
        self.older_policy()
        self.document['providers'].append(provider('bina'));self.assertTrue(self.first_save(self.document)['saved'])
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.assertTrue(self.save(changed)['saved'])

    def test_older_claims_block_the_first_format_3_save_until_they_end(self):
        self.older_policy()
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES('"+str(uuid4())+
                    "','Synthetic closure',clock_timestamp()+interval '1 day',clock_timestamp()+interval '2 days','default');")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.slot_claims WHERE closure_reason='Synthetic closure';")
        self.refused('P0409','provider with active claims cannot be removed',self.first_save_statement(self.document),role='abs_maintenance')
        self.db.sql("UPDATE appointment_system.slot_claims SET released_at=clock_timestamp() WHERE closure_reason='Synthetic closure';")
        self.assertTrue(self.first_save(self.document)['saved'])

    def test_a_claim_on_a_listed_provider_lets_the_first_save_through(self):
        self.older_policy()
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES('"+str(uuid4())+
                    "','Synthetic closure',clock_timestamp()+interval '1 day',clock_timestamp()+interval '2 days','asha');")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.slot_claims WHERE closure_reason='Synthetic closure';")
        self.assertTrue(self.first_save(self.document)['saved'])

    def test_a_second_format_claim_must_name_a_provider_of_the_new_document(self):
        older=legacy.parse(resource_business())
        self.forget_format_3();self.use(older,rows=False)
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES('"+str(uuid4())+
                    "','Synthetic closure',clock_timestamp()+interval '1 day',clock_timestamp()+interval '2 days','first');")
        self.addCleanup(self.db.sql,"DELETE FROM appointment_system.slot_claims WHERE closure_reason='Synthetic closure';")
        self.document['services']+=[service(item['id'],'asha',enabled=False) for item in older['services']]
        self.refused('P0409','provider with active claims cannot be removed',self.first_save_statement(self.document),role='abs_maintenance')
        self.document['providers'].append(provider('first',status='draft',shown=False))
        self.assertTrue(self.first_save(self.document)['saved'])
        self.refused('42883',self.GONE,self.older_save(older))

    def test_a_booked_older_service_stays_in_the_first_format_3_document(self):
        self.older_policy()
        self.place_booking('default',service='consultation',state='cancelled')
        self.refused('P0409','removed booked service must be archived or switched off',self.first_save_statement(self.document),role='abs_maintenance')
        self.document['services'].append(service('consultation','asha',enabled=False))
        self.assertTrue(self.first_save(self.document)['saved'])

    def test_the_company_session_cannot_make_the_first_format_3_save(self):
        # 072 (plan 8.1): the one-way save is the operator's alone; nothing is written.
        older=self.older_policy()
        revision=self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings WHERE singleton;')
        self.refused('P0422',UNSUPPORTED,self.save_statement(self.document,revision=int(revision)))
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'),older)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profiles;'),'0')

    def test_a_calendar_map_that_fails_its_own_check_stops_the_save(self):
        initial=self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.installation SET specification='+literal(initial)+'::jsonb WHERE singleton;')
        self.db.sql('UPDATE appointment_system.installation SET specification='+literal(initial|{'resource_calendars':'not a map'})+'::jsonb WHERE singleton;')
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.refused('P0422','calendar resources must remain declared',self.save_statement(changed))

    def test_a_format_3_calendar_map_of_provider_ids_is_kept_and_refused_only_for_its_own_faults(self):
        # Since 046 (plan chunk 04, A1a) the map names providers on format 3; it used to refuse it by name.
        initial=self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.installation SET specification='+literal(initial)+'::jsonb WHERE singleton;')
        def install(notifications,calendars):
            self.db.sql('UPDATE appointment_system.installation SET specification='+literal(initial|{'resource_notifications':notifications,
                        'resource_calendars':calendars})+'::jsonb WHERE singleton;')
        mapped={'asha':'asha@example.test'}
        install(mapped,mapped)
        changed=deepcopy(self.document);changed['notice_minutes']=60
        self.assertTrue(self.save(changed)['saved'])
        expected=self.db.scalar('SELECT appointment_system.settings_digest(specification) FROM appointment_system.installation WHERE singleton;')
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')
        answer=self.db.value('SELECT appointment_system.configure_resource_calendars('+literal(expected)+','+literal(mapped)+'::jsonb);')
        self.assertEqual(answer['resource_calendars'],mapped)
        for notifications,calendars in (({'bina':'bina@example.test'},{'bina':'bina@example.test'}),
                                        ({'asha':'Asha@example.test'},{'asha':'Asha@example.test'}),
                                        ({'asha':'other@example.test'},{'asha':'asha@example.test'})):
            with self.subTest(calendars=calendars,notifications=notifications):
                install(notifications,calendars)
                changed['notice_minutes']+=5
                self.refused('P0422','calendar resources must remain declared',self.save_statement(changed))


class SetUpSQL(SettingsV3Fixture):
    """Inside one rolled-back transaction, so the shared database keeps its settings."""

    def fresh(self,document,*,after='',manifest=None):
        return ("BEGIN;DELETE FROM appointment_system.provider_profile_actions;DELETE FROM appointment_system.provider_profiles;DELETE FROM appointment_system.intake_settings;"
                "SELECT appointment_system.configure_installation("+literal(manifest or self.declared)+"::jsonb,"+literal(document)+"::jsonb,true);"+after+"ROLLBACK;")

    def test_set_up_with_format_3_creates_her_rows_and_a_provider_may_start_active(self):
        output=self.db.sql(self.fresh(self.document,after="SELECT provider_id,revision,updated_by FROM appointment_system.provider_profiles;")).stdout.split()
        self.assertEqual(output[-1],'asha|1|installation')

    def test_a_repeat_run_keeps_what_she_saved_and_changes_no_policy(self):
        statement='SELECT appointment_system.configure_installation('+literal(self.declared)+'::jsonb,'+literal(self.document)+'::jsonb,true);'
        self.db.sql(statement)
        self.assertEqual(self.profile_revision(),1)
        self.assertEqual(self.db.value('SELECT hours FROM appointment_system.provider_profiles;'),full_profile()['hours'])
        other=deepcopy(self.document);other['notice_minutes']=60;other['providers'].append(provider('bina',status='draft',shown=False))
        self.db.sql('SELECT appointment_system.configure_installation('+literal(self.declared)+'::jsonb,'+literal(other)+'::jsonb,true);')
        self.assertEqual(self.settings()['settings'],self.document)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profiles;'),'1')

    def test_set_up_is_refused_when_no_provider_is_active_and_shown(self):
        document=deepcopy(self.document);document['providers'][0]['shown']=False
        self.refused('P0422','no provider active and shown',self.fresh(document),role='postgres')
        self.refused('23514','invalid installation settings',self.fresh(deepcopy(self.document)|{'providers':'none'}),role='postgres')

    def test_set_up_with_a_format_3_calendar_map_of_provider_ids_is_accepted_and_refused_only_for_its_own_faults(self):
        # Since 046 (plan chunk 04, A1a); it used to refuse format 3 by name. The saved installation is
        # given the same manifest inside the rolled-back transaction, so only the map can refuse it.
        def fresh(manifest,after=''):
            return self.fresh(self.document,manifest=manifest,after=after).replace('BEGIN;','BEGIN;UPDATE appointment_system.installation SET specification='+
                                                                                literal(manifest)+'::jsonb WHERE singleton;',1)
        mapped=self.declared|{'resource_notifications':{'asha':'asha@example.test'},'resource_calendars':{'asha':'asha@example.test'}}
        output=self.db.sql(fresh(mapped,"SELECT provider_id||':'||(SELECT specification->'resource_calendars'->>'asha' FROM appointment_system.installation) FROM appointment_system.provider_profiles;")).stdout.split()
        self.assertEqual(output[-1],'asha:asha@example.test')
        for faulty in (mapped|{'resource_notifications':{'bina':'asha@example.test'},'resource_calendars':{'bina':'asha@example.test'}},
                       mapped|{'resource_notifications':{'asha':'Asha@example.test'},'resource_calendars':{'asha':'Asha@example.test'}},
                       mapped|{'resource_notifications':{'asha':'other@example.test'}}):
            with self.subTest(manifest=faulty):
                self.refused('23514','invalid installation settings',fresh(faulty),role='postgres')
        self.assertEqual(self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;'),self.declared)

    def test_other_invalid_format_3_documents_stay_invalid_settings(self):
        document=deepcopy(self.document);document['timezone']='Example/Nowhere'
        self.refused('23514','invalid installation settings',self.fresh(document),role='postgres')
