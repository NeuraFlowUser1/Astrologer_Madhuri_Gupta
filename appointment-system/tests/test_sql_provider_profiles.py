"""S10: her own rows, saved only through the guarded function."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4
from tools.checks.sql_target import literal
from .settings_v3_cases import provider,service
from .sql_settings_v3 import UNSUPPORTED,SettingsV3Fixture,empty_profile,full_profile

NOTE='Owner updated her hours'


def window(**changes):
    return {'weekday':0,'start':'10:00','end':'12:00','start_grace_minutes':0,'extra_starts':[]}|changes


def plain(**changes):
    return {'weekday':0,'start':'10:00','end':'12:00'}|changes


def contact(name,**changes):
    profile=full_profile();profile['contact'][name]=profile['contact'][name]|changes
    return profile


# 070 (build map 7.4, review M1): a profile that leaves out `contact` or `answering_phone` takes the saved one, so the
# missing part is `hours`.
REFUSED={
 'not an object':[],'missing part':{'contact_hours':[],'contact':empty_profile()['contact'],'answering_phone':False},
 'extra part':empty_profile()|{'photo':'x'},'answering not boolean':empty_profile()|{'answering_phone':'yes'},
 'contact not an object':empty_profile()|{'contact':[]},
 'contact missing a line':empty_profile()|{'contact':{k:v for k,v in empty_profile()['contact'].items() if k!='map'}},
 'contact extra line':empty_profile()|{'contact':empty_profile()['contact']|{'fax':{'shown':False,'value':None}}},
 'hours not a list':empty_profile()|{'hours':{}},'too many hours':empty_profile()|{'hours':[window(weekday=d%7,start=f'{d//7:02d}:00',end=f'{d//7:02d}:30') for d in range(29)]},
 'hours window extra key':empty_profile()|{'hours':[window(note='x')]},'hours window missing key':empty_profile()|{'hours':[plain()]},
 'weekday too high':empty_profile()|{'hours':[window(weekday=7)]},'weekday as text':empty_profile()|{'hours':[window(weekday='1')]},
 'start not a time':empty_profile()|{'hours':[window(start='25:00')]},'start not text':empty_profile()|{'hours':[window(start=10)]},
 'end not a time':empty_profile()|{'hours':[window(end='24:30')]},'grace too long':empty_profile()|{'hours':[window(start_grace_minutes=121)]},
 'extra starts not a list':empty_profile()|{'hours':[window(extra_starts='10:00')]},
 'too many extra starts':empty_profile()|{'hours':[window(start='00:00',end='23:00',extra_starts=[f'{h:02d}:00' for h in range(23)]+['00:30','01:30'])]},
 'end before start':empty_profile()|{'hours':[window(start='12:00',end='10:00')]},'empty window':empty_profile()|{'hours':[window(end='10:00')]},
 'grace past midnight':empty_profile()|{'hours':[window(end='23:30',start_grace_minutes=30)]},'hours ending at 24:00':empty_profile()|{'hours':[window(end='24:00')]},
 'overlap':empty_profile()|{'hours':[window(),window(start='11:00',end='13:00')]},'touching':empty_profile()|{'hours':[window(),window(start='12:00',end='13:00')]},
 'grace reaches the next window':empty_profile()|{'hours':[window(start_grace_minutes=30),window(start='12:30',end='13:00')]},
 'duplicate extra start':empty_profile()|{'hours':[window(extra_starts=['10:15','10:15'])]},
 'extra start not text':empty_profile()|{'hours':[window(extra_starts=[1015])]},'extra start not a time':empty_profile()|{'hours':[window(extra_starts=['99:00'])]},
 'extra start too early':empty_profile()|{'hours':[window(extra_starts=['09:59'])]},'extra start too late':empty_profile()|{'hours':[window(extra_starts=['12:01'])]},
 'contact hours with grace':empty_profile()|{'contact_hours':[window()]},'too many contact hours':empty_profile()|{'contact_hours':[plain(weekday=d%7,start=f'{d//7:02d}:00',end=f'{d//7:02d}:30') for d in range(29)]},
 'contact hours overlap':empty_profile()|{'contact_hours':[plain(),plain(start='11:00')]},
 'phone without plus':contact('phone',value='919876543210'),'phone too short':contact('phone',value='+919876'),'phone too long':contact('phone',value='+9198765432109876'),
 'phone not text':contact('phone',value=919876543210),'whatsapp with a space':contact('whatsapp',value='+91 9876543210'),
 'line missing shown':empty_profile()|{'contact':empty_profile()['contact']|{'phone':{'value':None}}},
 'line extra key':contact('phone',note='x'),'shown not boolean':contact('phone',shown='yes'),'shown without a value':contact('phone',shown=True,value=None),
 'email without at':contact('email',value='asha.example.test'),'email capitals':contact('email',value='Asha@example.test'),
 'email too long':contact('email',value='a'*250+'@b.co'),'email shown without value':contact('email',shown=True,value=None),
 'email with control':contact('email',value='as\u0085ha@example.test'),
 'map missing key':empty_profile()|{'contact':empty_profile()['contact']|{'map':{'shown':False,'kind':None,'label':None}}},
 'map shown not boolean':contact('map',shown=1),'map shown without values':contact('map',shown=True,kind=None,label=None,url=None),
 'map kind unknown':contact('map',kind='city'),'map label empty':contact('map',label=''),'map label too long':contact('map',label='n'*81),
 'map label edge space':contact('map',label=' Area'),'map label control':contact('map',label='Are\na'),
 'map plain http':contact('map',url='http://maps.example.test/a'),'map with a user':contact('map',url='https://me@maps.example.test/a'),
 'map other port':contact('map',url='https://maps.example.test:8443/a'),'map host ends with hyphen':contact('map',url='https://maps.example.test-/a'),
 'map inner space':contact('map',url='https://maps.example.test/a b'),'map partly empty':contact('map',url=None),
}


class ProfileSQL(SettingsV3Fixture):
    def test_saving_moves_the_revision_and_records_before_after_who_and_why(self):
        before=self.db.value("SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id='asha';")
        wanted=full_profile();wanted['answering_phone']=False;wanted['hours'].append(window(weekday=2))
        operation=str(uuid4())
        self.assertEqual(self.save_profile(wanted,operation=operation,reason='  '+NOTE+' '),{'saved':True,'provider_id':'asha','revision':'2'})
        row=self.db.value("SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id='asha';")
        self.assertEqual({key:row[key] for key in wanted},wanted);self.assertEqual(row['revision'],2)
        self.assertNotEqual(row['updated_by'],before['updated_by'])
        action=self.db.value('SELECT to_jsonb(a) FROM appointment_system.provider_profile_actions a WHERE operation_id='+literal(operation)+';')
        self.assertEqual((action['provider_id'],action['expected_revision'],action['revision'],action['after'],action['reason']),('asha',1,2,wanted,NOTE))
        self.assertEqual(action['before'],{key:before[key] for key in wanted})
        self.assertEqual(action['actor'],row['updated_by'])

    def test_the_row_a_save_creates_is_itself_a_valid_profile(self):
        self.db.sql("INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('fresh','test');")
        self.assertEqual(self.db.value("SELECT contact FROM appointment_system.provider_profiles WHERE provider_id='fresh';"),empty_profile()['contact'])
        self.assertEqual(self.db.scalar("SELECT appointment_system.provider_profile_valid(jsonb_build_object('hours',hours,'contact_hours',contact_hours,'contact',contact,'answering_phone',answering_phone)) FROM appointment_system.provider_profiles WHERE provider_id='fresh';"),'t')

    def test_a_shown_line_no_longer_needs_contact_hours_and_valid_contact_lines_are_kept(self):
        # S7 since session 3.1 (C2, D-109; provider_complete, 041): contact hours are not required, her hours are.
        wanted=full_profile()
        self.assertEqual(self.save_profile(wanted,reason=None)['revision'],'2')
        wanted=wanted|{'contact_hours':[]}
        self.assertEqual(self.save_profile(wanted)['revision'],'3')
        self.assertEqual(self.profile_revision(),3)

    def test_everything_s10_allows_is_accepted(self):
        allowed=full_profile()
        allowed['hours']=[window(weekday=d%7,start=f'{d//7:02d}:00',end=f'{d//7:02d}:30') for d in range(28)]
        allowed['contact_hours']=[plain(weekday=d%7,start=f'{d//7:02d}:00',end=f'{d//7:02d}:30') for d in range(28)]
        allowed['contact']['phone']={'shown':True,'value':'+12345678'}
        allowed['contact']['email']={'shown':True,'value':'asha@example.test'}
        allowed['contact']['map']={'shown':True,'kind':'pin','label':'Example place','url':'https://maps.example.test:443/place?id=1'}
        self.assertEqual(self.save_profile(allowed)['revision'],'2')
        last=full_profile();last['hours']=[window(start='23:00',end='23:30',start_grace_minutes=29,extra_starts=['23:59'])];last['contact_hours']=[plain(start='23:00',end='24:00')]
        self.assertEqual(self.save_profile(last)['revision'],'3')

    def test_contact_hours_may_touch_and_conversation_hours_may_not(self):
        touching=full_profile();touching['contact_hours']=[plain(start='09:00',end='12:00'),plain(start='12:00',end='17:00')]
        self.assertEqual(self.save_profile(touching)['revision'],'2')
        touching['contact_hours'].reverse()
        self.assertEqual(self.save_profile(touching)['revision'],'3')
        other_day=full_profile();other_day['hours']=[window(),window(weekday=1,start='12:00',end='13:00')]
        self.assertEqual(self.save_profile(other_day)['revision'],'4')
        self.refused('P0422','invalid provider profile',self.profile_statement(full_profile()|{'hours':[window(),window(start='12:00',end='13:00')]}))

    def test_a_hidden_line_may_keep_its_value_and_an_empty_map_needs_no_kind(self):
        kept=full_profile();kept['contact']['whatsapp']['shown']=False;kept['contact']['map']['shown']=False
        kept['contact']['phone']['shown']=True
        self.assertEqual(self.save_profile(kept)['revision'],'2')

    def test_every_broken_shape_is_refused(self):
        for name,profile in REFUSED.items():
            with self.subTest(name):
                self.refused('P0422','invalid provider profile',self.profile_statement(profile))
        self.assertEqual(self.profile_revision(),1)

    def test_a_replay_answers_as_before_and_anything_changed_is_refused(self):
        wanted=full_profile();operation=str(uuid4());first=self.save_profile(wanted,operation=operation,revision=1,reason=NOTE)
        self.assertEqual(self.save_profile(wanted,operation=operation,revision=1,reason=' '+NOTE+' '),first)
        self.assertEqual(self.profile_revision(),2)
        self.document['providers'].append(provider('bina',status='draft',shown=False));self.use(self.document)
        for statement in (self.profile_statement(wanted|{'answering_phone':False},operation=operation,revision=1,reason=NOTE),
                          self.profile_statement(wanted,operation=operation,revision=1),
                          self.profile_statement(wanted,operation=operation,revision=2,reason=NOTE),
                          self.profile_statement(wanted,operation=operation,revision=1,reason=NOTE,provider='bina')):
            self.refused('P0409','provider profile operation changed',statement)

    def test_a_replay_from_someone_else_is_refused(self):
        operation=str(uuid4());self.save_profile(full_profile(),operation=operation,revision=1)
        self.db.sql("UPDATE appointment_system.provider_profile_actions SET actor='somebody-else' WHERE operation_id="+literal(operation)+";")
        self.refused('P0409','provider profile operation changed',self.profile_statement(full_profile(),operation=operation,revision=1))

    def test_a_stale_revision_is_refused(self):
        self.save_profile(full_profile(),revision=1)
        self.refused('P0409','provider profile changed',self.profile_statement(full_profile(),revision=1))

    def test_requests_that_cannot_be_right_are_refused_before_any_lock(self):
        impatient="SET lock_timeout='100ms';"
        self.held("SELECT pg_advisory_xact_lock(83124,4);SELECT 1 FROM appointment_system.intake_settings FOR UPDATE;",role='postgres',seconds=8)
        for revision in (0,9223372036854775807):
            self.refused('P0422','invalid provider profile',impatient+self.profile_statement(full_profile(),revision=revision))
        for reason in ('four','n'*301,'Split\nreason text'):
            self.refused('P0422','invalid provider profile',impatient+self.profile_statement(full_profile(),reason=reason))
        for broken in ("NULL,'asha',1","'"+str(uuid4())+"',NULL,1","'"+str(uuid4())+"','asha',NULL"):
            self.refused('P0422','invalid provider profile',impatient+'SELECT appointment_system.save_provider_profile('+literal(self.token)+','+literal(self.csrf)+','+broken+','+literal(full_profile())+'::jsonb,NULL);')
        self.refused('P0422','invalid provider profile',impatient+'SELECT appointment_system.save_provider_profile('+literal(self.token)+','+literal(self.csrf)+','+literal(str(uuid4()))+",'asha',1,NULL,NULL);")
        # A request that could be right does wait, so the refusals above never reached the locks.
        self.refused('55P03','canceling statement due to lock timeout',impatient+self.profile_statement(full_profile()))

    def test_only_a_provider_with_a_row_can_be_saved(self):
        self.refused('P0422','unknown provider',self.profile_statement(full_profile(),provider='nobody',revision=1))

    def test_an_older_policy_has_no_rows_to_save(self):
        self.forget_to_version_1()  # chunk 03 (lane VR): the older policy, as `forget_format_3` left before
        self.refused('P0422',UNSUPPORTED,self.profile_statement(full_profile(),revision=1))

    def test_it_needs_a_current_session_the_token_for_it_and_a_fresh_password_for_new_work(self):
        wrong=self.profile_statement(full_profile()).replace(literal(self.token),"'"+'b'*64+"'")
        self.refused('P0401','company session rejected',wrong)
        forged=self.profile_statement(full_profile()).replace(literal(self.csrf),"'"+'b'*64+"'")
        self.refused('P0401','company session rejected',forged)
        self.refused('P0422','invalid provider profile',self.profile_statement(full_profile()).replace(literal(self.csrf),'NULL'))
        operation=str(uuid4());first=self.save_profile(full_profile(),operation=operation,revision=1)
        self.stale_session()
        self.assertEqual(self.save_profile(full_profile(),operation=operation,revision=1),first)
        self.refused('P0401','company session rejected',self.profile_statement(full_profile()))

    def read(self,provider='asha',*,token=None):
        return ('SELECT appointment_system.company_provider_profile('+literal(token or self.token)+','+literal(provider)+');')

    def test_the_owner_reads_her_row_with_the_revision_and_object_the_save_takes(self):
        answer=self.db.value(self.read(),role='abs_company')
        self.assertEqual(answer,{'provider_id':'asha','revision':'1','profile':full_profile()})
        self.assertEqual(self.save_profile(answer['profile'],revision=int(answer['revision']))['revision'],'2')
        self.assertEqual(self.db.value(self.read(),role='abs_company')['revision'],'2')

    def test_the_read_needs_a_session_and_a_provider_with_a_row(self):
        self.refused('P0422','unknown provider',self.read('nobody'))
        self.refused('P0401','company session rejected',self.read(token='b'*64))

    def test_an_incomplete_provider_can_be_filled_in_one_part_at_a_time(self):
        self.document['providers'].append(provider('bina'));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document)
        self.assertEqual(self.save_profile(full_profile()|{'hours':[]},provider='bina')['revision'],'2')
        self.assertEqual(self.save_profile(full_profile(),provider='bina')['revision'],'3')
        self.refused('P0422','provider incomplete',self.profile_statement(full_profile()|{'hours':[]},provider='bina'))

    def test_removing_the_last_hours_of_a_bookable_provider_is_refused_but_a_hidden_one_may(self):
        self.refused('P0422','provider incomplete',self.profile_statement(full_profile()|{'hours':[]}))
        self.refused('P0422','provider incomplete',self.profile_statement(empty_profile()))
        self.document['providers'].append(provider('bina',shown=False));self.document['services'].append(service('bina-first','bina'))
        self.use(self.document)
        self.assertEqual(self.save_profile(empty_profile(),provider='bina')['revision'],'2')


class ProfileRacesSQL(SettingsV3Fixture):
    def test_two_saves_from_one_revision_have_one_winner(self):
        barrier=Barrier(2)
        def change(answering):
            barrier.wait()
            try:return self.save_profile(full_profile()|{'answering_phone':answering},revision=1)
            except AssertionError as error:
                self.assertIn('provider profile changed',str(error));return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(change,[True,False]))
        self.assertEqual(sum(result is not None for result in results),1)
        self.assertEqual(self.profile_revision(),2)

    def test_one_operation_sent_twice_at_once_saves_once(self):
        operation=str(uuid4());barrier=Barrier(2)
        def send(_):
            barrier.wait();return self.save_profile(full_profile(),operation=operation,revision=1)
        with ThreadPoolExecutor(max_workers=2) as pool:first,second=pool.map(send,range(2))
        self.assertEqual(first,second);self.assertEqual(self.profile_revision(),2)

    def test_her_save_waits_for_the_owner_and_then_sees_the_owners_new_service(self):
        # Write skew F3: the owner switches on a service while she removes her last hours.
        self.document['services'][0]['enabled']=False;self.document['services'].append(service('asha-other',enabled=False))
        self.use(self.document);self.fill('asha',full_profile())
        on=deepcopy(self.document);on['services'][0]['enabled']=True
        statement=self.profile_statement(full_profile()|{'hours':[]})
        thread=self.held(self.save_statement(on))
        self.refused('P0422','provider incomplete',statement)
        thread.join()
        self.assertEqual(self.profile_revision(),1)

    def test_the_owner_waits_for_her_save_and_then_sees_her_hours_gone(self):
        self.document['services'][0]['enabled']=False;self.use(self.document);self.fill('asha',full_profile())
        on=deepcopy(self.document);on['services'][0]['enabled']=True
        statement=self.save_statement(on)
        thread=self.held(self.profile_statement(full_profile()|{'hours':[]}))
        self.refused('P0422','provider incomplete',statement)
        thread.join()
        self.assertEqual(self.profile_revision(),2)
