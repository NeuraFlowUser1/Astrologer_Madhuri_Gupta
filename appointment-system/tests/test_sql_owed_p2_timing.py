"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §D, §E, §G, §L S2, §M2): her own notice, window and gap,
the meaning of her hours, the shape rule and her second number, all invented.

Chunk 03's ledger rows P2 D1, D2, D3 (all but the staff move, which waits for lane F's 071), D4 (format 3), E1, E2, E4,
E5, G1, G2, L S2.1, S2.2, S2.3, S2.5 (format 3) and M2 (`E/ledger.md`), against the running definitions:
`provider_timing_valid`, `provider_timing`, `provider_profile_valid`, `weekly_windows_valid` (041),
`settings_provider_valid` (066), `provider_windows` and `resource_schedule_starts` (043), `provider_day_starts` and
`entry_available_times_v3` (048), `entry_reserve_checkout_v3` and `public_read_provider` (065).
"""
from copy import deepcopy
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import json
from appointment_system.errors import Rejected
from appointment_system.serialization import decode
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from .settings_v3_cases import base,provider,service
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import LOCAL_STARTS,WEEK,BookingV3Fixture,SettingsV3Fixture,booking_profile,empty_profile,full_profile

WEBSITE={'notice_minutes':120,'horizon_days':21,'buffer_after_minutes':10}
NULLS={'notice_minutes':None,'horizon_days':None,'buffer_after_minutes':None}
BOUNDS={'notice_minutes':(0,10080),'horizon_days':(1,365),'buffer_after_minutes':(0,120)}


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


def every_day(start,end,**extra):
    return [{'weekday':day,'start':start,'end':end,'start_grace_minutes':0,'extra_starts':[]}|extra for day in range(7)]


def timing_cases():
    """D1: (label, timing member or ABSENT, valid). One document each, changed only in her `timing`."""
    absent=object()
    cases=[('absent',absent,True),('all three null',dict(NULLS),True),('her own values',{'notice_minutes':240,'horizon_days':7,'buffer_after_minutes':25},True)]
    for name,(low,high) in BOUNDS.items():
        cases+=[(name+' at its lower bound',NULLS|{name:low},True),(name+' at its upper bound',NULLS|{name:high},True),
                (name+' below it',NULLS|{name:low-1},False),(name+' above it',NULLS|{name:high+1},False),
                (name+' a fraction',NULLS|{name:low+0.5},False),(name+' a whole number written 1.0',NULLS|{name:float(max(low,1))},False),
                (name+' a text',NULLS|{name:str(max(low,1))},False),(name+' true',NULLS|{name:True},False),
                (name+' a list',NULLS|{name:[max(low,1)]},False),(name+' an object',NULLS|{name:{}},False)]
    cases+=[('an extra key',NULLS|{'buffer_before_minutes':5},False),('a missing key',{'notice_minutes':None,'horizon_days':None},False),
            ('an empty object',{},False),('timing null',None,False),('a list',[],False),('a number',30,False),('a text','30',False)]
    return absent,cases


class TimingValidatorsSQL(SettingsV3Fixture):
    """D1: Python's parser and the database's validator agree on every `timing` shape; D2 and L S2.1: provider_timing."""

    def documents(self):
        absent,cases=timing_cases()
        for label,timing,valid in cases:
            document=base()
            if timing is not absent:document['providers'][0]['timing']=timing
            yield label,document,valid

    def python_accepts(self,document):
        try:BusinessSettings.parse(document)
        except Rejected:return False
        return True

    def sql_accepts(self,document):
        return self.db.scalar('SELECT appointment_system.validate_business('+literal(document)+'::jsonb);')=='t'

    def test_both_validators_give_the_same_answer_on_every_case(self):
        for label,document,valid in self.documents():
            with self.subTest(case=label):
                self.assertEqual((self.python_accepts(document),self.sql_accepts(document)),(valid,valid))

    def test_the_owner_save_takes_her_values_and_refuses_the_rest(self):
        for label,document,valid in self.documents():
            with self.subTest(case=label):
                self.use(base());revision=self.settings()['revision']
                if valid:
                    self.assertTrue(self.save(document)['saved'])
                    self.assertEqual(self.settings()['settings']['providers'][0].get('timing'),document['providers'][0].get('timing'))
                else:
                    self.refused('P0422','invalid business settings',self.save_statement(document))
                    self.assertEqual(self.settings()['revision'],revision)

    def test_an_exponent_is_refused_by_python_s_reader_and_read_as_a_number_by_sql(self):
        """The decision for session 5.2's `1e2` question: pinned as the known difference of the shared fixture list
        (`invalid-s1-exponent-number.json`, one side only), for `timing` as for every integer field. Python's JSON reader
        refuses the text before any rule runs; SQL reads `1e2` as 100, a valid notice."""
        text=json.dumps(base()|{'providers':[provider(timing=NULLS)]},ensure_ascii=False).replace('"notice_minutes": null','"notice_minutes": 1e2')
        self.assertIn('1e2',text)
        with self.assertRaises(Rejected):decode(text.encode())
        self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(text)+'::jsonb);'),'t')
        self.assertEqual(self.db.scalar('SELECT ('+literal(text)+"::jsonb)#>'{providers,0,timing,notice_minutes}';"),'100')

    def timing(self,spec,provider_id):
        return self.db.value('SELECT appointment_system.provider_timing('+literal(spec)+'::jsonb,'+literal(provider_id)+');')

    def test_provider_timing_replaces_only_her_own_numbers(self):
        """D2, L S2.1."""
        spec=base()
        spec['providers'].append(provider('bina',timing={'notice_minutes':240,'horizon_days':7,'buffer_after_minutes':25}))
        spec['providers'].append(provider('cara',timing={'notice_minutes':None,'horizon_days':3,'buffer_after_minutes':None}))
        spec['providers'].append(provider('dina',timing={'notice_minutes':'30','horizon_days':True,'buffer_after_minutes':[5]}))
        self.assertEqual(self.timing(spec,'nobody'),spec)
        self.assertEqual(self.timing(spec,'asha'),spec)
        self.assertEqual(self.timing(spec,'bina'),spec|{'notice_minutes':240,'horizon_days':7,'buffer_after_minutes':25})
        self.assertEqual(self.timing(spec,'cara'),spec|{'horizon_days':3})
        # A value that is not a number is ignored (the validator refuses it on every save).
        self.assertEqual(self.timing(spec,'dina'),spec)
        for name in WEBSITE:
            with self.subTest(replaced=name):
                one=deepcopy(spec);one['providers'][0]['timing']=NULLS|{name:7}
                self.assertEqual(self.timing(one,'asha'),one|{name:7})
        for providers in ({'asha':{}},'asha',None,3):
            with self.subTest(providers=providers):
                odd=spec|{'providers':providers}
                self.assertEqual(self.timing(odd,'asha'),odd)
        self.assertIsNone(self.db.value("SELECT appointment_system.provider_timing(NULL,'asha');"))

    def test_provider_timing_is_immutable_and_closed_to_public(self):
        facts=self.db.value("SELECT jsonb_build_array(provolatile,has_function_privilege('public',oid,'EXECUTE'),pg_get_userbyid(proowner)) "
                            "FROM pg_proc WHERE oid='appointment_system.provider_timing(jsonb,text)'::regprocedure;")
        self.assertEqual(facts,['i',False,'appointment_system_owner'])

    def test_a_scalar_provider_item_is_refused_never_raised(self):
        """L S2.1."""
        for item in ('"asha"','1','null','true','[]','[1]'):
            with self.subTest(item=item):
                self.assertEqual(self.db.scalar('SELECT appointment_system.settings_provider_valid('+literal(item)+"::jsonb,ARRAY['hi','en']);"),'f')
                document=base();document['providers']=[json.loads(item)]
                self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business('+literal(document)+'::jsonb);'),'f')


class WindowsSQL(SettingsV3Fixture):
    """E1 and L S2.3: provider_windows turns "she stops at" into the shared algorithm's last start."""

    def windows(self,hours,duration):
        return self.db.value('SELECT appointment_system.provider_windows('+('NULL' if hours is None else literal(hours)+'::jsonb')+','+
                             ('NULL' if duration is None else str(duration))+');')

    def test_the_end_moves_back_by_the_length(self):
        hours=[{'weekday':0,'start':'10:00','end':'12:00','start_grace_minutes':10,'extra_starts':['11:15','11:30']},
               {'weekday':3,'start':'17:00','end':'20:00'}]
        self.assertEqual(self.windows(hours,30),[hours[0]|{'end':'11:30','extra_starts':['11:15','11:30']},hours[1]|{'end':'19:30'}])
        self.assertEqual(self.windows(hours,45),[hours[0]|{'end':'11:15','extra_starts':['11:15']},hours[1]|{'end':'19:15'}])
        self.assertEqual(self.windows(hours,0),hours)

    def test_a_window_with_no_start_left_is_dropped_and_grace_can_keep_one(self):
        short={'weekday':1,'start':'10:00','end':'10:20','start_grace_minutes':0,'extra_starts':[]}
        self.assertEqual(self.windows([short],30),[])
        self.assertEqual(self.windows([short|{'start_grace_minutes':10}],30),[short|{'start_grace_minutes':10,'end':'09:50'}])
        self.assertEqual(self.windows([short|{'start_grace_minutes':9}],30),[])

    def test_extra_starts_stay_only_while_they_end_by_the_end_plus_grace(self):
        window={'weekday':2,'start':'09:00','end':'12:00','start_grace_minutes':15,'extra_starts':['11:40','11:45','11:46','09:10']}
        self.assertEqual(self.windows([window],60)[0]['extra_starts'],['09:10'])
        self.assertEqual(self.windows([window],30)[0]['extra_starts'],['11:40','11:45','09:10'])
        self.assertEqual(self.windows([window|{'extra_starts':['11:59']}],60)[0]['extra_starts'],[])

    def test_nothing_usable_gives_an_empty_list(self):
        for hours,duration in ((None,30),([],30),({'weekday':0},30),('"10:00"',30),(WEEK,None),(WEEK,-1)):
            with self.subTest(hours=hours,duration=duration):self.assertEqual(self.windows(hours,duration),[])

    def test_the_input_order_is_kept(self):
        hours=[{'weekday':5,'start':'15:00','end':'18:00'},{'weekday':0,'start':'10:00','end':'12:00'},{'weekday':5,'start':'09:00','end':'11:00'}]
        self.assertEqual([item['weekday'] for item in self.windows(hours,30)],[5,0,5])
        self.assertEqual([item['start'] for item in self.windows(hours,30)],['15:00','10:00','09:00'])

    def test_a_new_end_before_midnight_is_written_00_00_with_the_grace_carrying_the_last_start(self):
        """L S2.3 (S2's note): the last start stays end + grace - length."""
        window={'weekday':4,'start':'00:00','end':'00:20','start_grace_minutes':15,'extra_starts':[]}
        self.assertEqual(self.windows([window],30),[window|{'end':'00:00','start_grace_minutes':5}])
        self.assertEqual(self.windows([window],35),[window|{'end':'00:00','start_grace_minutes':0}])
        self.assertEqual(self.windows([window],36),[])


class ShapeRuleSQL(SettingsV3Fixture):
    """E4: her conversation hours may not end at 24:00 nor touch; contact hours may do both."""

    def valid(self,profile):
        return self.db.scalar('SELECT appointment_system.provider_profile_valid('+literal(profile)+'::jsonb);')=='t'

    def test_hours_ending_at_24_00_and_touching_windows_are_refused(self):
        base_profile=full_profile()
        window={'weekday':0,'start':'20:00','end':'23:00','start_grace_minutes':0,'extra_starts':[]}
        self.assertTrue(self.valid(base_profile|{'hours':[window]}))
        self.assertFalse(self.valid(base_profile|{'hours':[window|{'end':'24:00'}]}))
        self.assertFalse(self.valid(base_profile|{'hours':[window|{'end':'23:50','start_grace_minutes':10}]}))
        touching=[window|{'start':'10:00','end':'12:00'},window|{'start':'12:00','end':'14:00'}]
        self.assertFalse(self.valid(base_profile|{'hours':touching}))
        self.assertTrue(self.valid(base_profile|{'hours':[touching[0],touching[1]|{'start':'12:01'}]}))
        apart=[touching[0],touching[1]|{'weekday':1}]
        self.assertTrue(self.valid(base_profile|{'hours':apart}))
        # The same rule through her profile save.
        self.refused('P0422','invalid provider profile',self.profile_statement(base_profile|{'hours':touching}))
        self.refused('P0422','invalid provider profile',self.profile_statement(base_profile|{'hours':[window|{'end':'24:00'}]}))

    def test_contact_hours_may_end_at_24_00_and_touch(self):
        profile=full_profile()|{'contact_hours':[{'weekday':0,'start':'10:00','end':'12:00'},{'weekday':0,'start':'12:00','end':'24:00'}]}
        self.assertTrue(self.valid(profile))
        self.assertIs(self.save_profile(profile)['saved'],True)

    def test_the_casts_are_reached_only_after_the_shape_check(self):
        """M2 (review m7): text-to-time goes through `time_in`, which PostgreSQL marks STABLE (it reads `now`); the
        IMMUTABLE validator reaches its casts only after each value passed its `HH:MM` pattern, so no time-dependent
        input ever gets that far (the record of the decision is in `E/notes-t1.md`)."""
        self.assertEqual(self.db.scalar("SELECT provolatile FROM pg_proc WHERE oid='pg_catalog.time_in(cstring,oid,integer)'::regprocedure;"),'s')
        self.assertEqual(self.db.scalar("SELECT provolatile FROM pg_proc WHERE oid='appointment_system.weekly_windows_valid(jsonb,text[])'::regprocedure;"),'i')
        window={'weekday':0,'start':'10:00','end':'12:00','start_grace_minutes':0,'extra_starts':[]}
        for field,value in (('start','now'),('end','now'),('start','allballs'),('end','allballs'),('start','10:00:00'),('end','12:00 PM'),
                            ('extra_starts',['now']),('extra_starts',['allballs'])):
            with self.subTest(field=field,value=value):
                self.assertFalse(self.valid(full_profile()|{'hours':[window|{field:value}]}))


class TimingPathsSQL(BookingV3Fixture,PublicReadFixture):
    """D3, D4 (format 3) and L S2.5: every format 3 path follows her own values; another astrologer keeps the website's."""

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile());self.bookable('bina')

    def her(self,**values):
        self.document['providers'][0]['timing']=NULLS|values
        self.use(self.document)

    def bina(self,**changes):
        return {'service':'bina-first'}|changes

    def test_her_notice(self):
        self.her(notice_minutes=10080)
        self.assertEqual(self.available()['slots'],[])
        self.assertEqual(self.available()['day'],'passed')
        self.assertEqual(self.local_starts(self.available(day=self.local_day(8))),LOCAL_STARTS)
        self.assertEqual(self.local_starts(self.available('bina-first')),LOCAL_STARTS)
        self.assertEqual(self.provider('asha')['timing'],{'notice_minutes':10080,'horizon_days':21})
        self.assertEqual(self.provider('bina')['timing'],{'notice_minutes':120,'horizon_days':21})
        # Checkout re-checks her notice: the page's time is now inside it.
        self.her()
        draft=self.draft(start=self.at('10:00'))
        self.her(notice_minutes=10080)
        self.refused_booking(draft,'time_unavailable')
        other=self.draft(start=self.at('10:00'),service_id='bina-first',promise=self.promise('bina','bina-first'))
        self.assertEqual(self.reserve(other)['code'],'reserved')

    def test_her_window_is_today_and_the_next_n_minus_one_days(self):
        """D4 (format 3), her own window beside the website's."""
        self.her(horizon_days=5)
        self.assertEqual(self.local_starts(self.available(day=self.local_day(4))),LOCAL_STARTS)
        later=self.available(day=self.local_day(5))
        self.assertEqual((later['slots'],later['day']),([],'off'))
        self.assertEqual(self.local_starts(self.available('bina-first',day=self.local_day(5))),LOCAL_STARTS)
        self.assertEqual(self.local_starts(self.available('bina-first',day=self.local_day(20))),LOCAL_STARTS)
        self.assertEqual(self.available('bina-first',day=self.local_day(21))['slots'],[])
        self.assertEqual(self.provider('asha')['timing'],{'notice_minutes':120,'horizon_days':5})
        draft=self.draft(start=self.at('10:00',self.local_day(5)))
        self.refused_booking(draft,'time_unavailable')

    def test_her_gap_is_stored_with_her_booking_and_a_later_change_leaves_it(self):
        self.her(buffer_after_minutes=30)
        booking=self.confirmed(start=self.at('10:00'))
        claim=self.db.value('SELECT jsonb_build_array(c.starts_at=b.starts_at,extract(epoch FROM c.ends_at-b.ends_at)/60) FROM appointment_system.slot_claims c '
                            'JOIN appointment_system.bookings b ON b.id=c.booking_id WHERE c.id='+literal(booking['claim'])+';')
        self.assertEqual(claim,[True,30])
        answer=self.available()
        self.assertEqual(self.local_starts(answer),['11:15'])
        self.assertEqual([datetime.fromisoformat(item).astimezone(ZoneInfo('Asia/Kolkata')).strftime('%H:%M') for item in answer['taken']],['10:00','10:30'])
        # The website's gap for another astrologer: her booking at 10:00 leaves 11:00 free.
        other=self.draft(start=self.at('10:00'),service_id='bina-first',promise=self.promise('bina','bina-first'))
        reserved=self.reserve(other);self.assertEqual(reserved['code'],'reserved')
        self.assertEqual(self.local_starts(self.available('bina-first')),['11:00','11:15'])
        self.assertEqual(self.db.value('SELECT extract(epoch FROM c.ends_at-b.ends_at)/60 FROM appointment_system.slot_claims c JOIN appointment_system.bookings b '
                                       'ON b.id=c.booking_id WHERE b.id='+literal(reserved['booking_id'])+' AND c.released_at IS NULL;'),10)
        # A changed gap leaves the earlier booking's claim as it was.
        before=self.db.value('SELECT to_jsonb(c) FROM appointment_system.slot_claims c WHERE id='+literal(booking['claim'])+';')
        self.her(buffer_after_minutes=90)
        self.assertEqual(self.db.value('SELECT to_jsonb(c) FROM appointment_system.slot_claims c WHERE id='+literal(booking['claim'])+';'),before)
        self.assertEqual(self.local_starts(self.available()),['11:15'])

    def test_a_window_of_one_day_offers_today_only(self):
        """L S2.5 (format 3): the website's window of 1 day. Her hours cover the whole day in a time zone where it is
        between 02:00 and 20:00 now, so today keeps a free start whatever the hour this runs."""
        for zone in ('Asia/Kolkata','Europe/London','America/New_York','Pacific/Auckland','Asia/Tokyo'):
            if 2<=datetime.now(ZoneInfo(zone)).hour<20:break
        self.document|={'timezone':zone,'horizon_days':1,'notice_minutes':0}
        self.use(self.document)
        self.fill('asha',booking_profile()|{'hours':every_day('00:00','23:30')})
        today,tomorrow=self.local_day(0,zone),self.local_day(1,zone)
        first=self.available(day=today)
        self.assertEqual(first['day'],'open')
        self.assertTrue(first['slots'])
        self.assertTrue(all(datetime.fromisoformat(slot['starts_at'])>=datetime.fromisoformat(first['server_now']) for slot in first['slots']))
        second=self.available(day=tomorrow)
        self.assertEqual((second['slots'],second['day']),([],'off'))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_day_starts(appointment_system.current_business(),'
                                        "'asha',45,"+literal(str(tomorrow))+'::date,clock_timestamp());'),'0')


class HoursMeaningSQL(BookingV3Fixture):
    """E2: format 3 free times for whole examples: she stops at her window's end."""

    def offered(self,duration,start,end,**extra):
        self.document['services'][0]['duration_minutes']=duration;self.use(self.document)
        self.fill('asha',booking_profile()|{'hours':every_day(start,end,**extra)})
        return self.local_starts(self.available())

    def test_the_examples(self):
        self.assertEqual(self.offered(30,'10:00','12:00'),['10:00','10:30','11:00','11:30'])
        self.assertEqual(self.offered(60,'17:00','20:00'),['17:00','17:30','18:00','18:30','19:00'])
        self.assertEqual(self.offered(45,'18:00','21:00'),['18:00','18:30','19:00','19:30','20:00'])
        # The last start is end + grace - length: 14 minutes of grace leave 20:30 out, 15 bring it in.
        self.assertEqual(self.offered(45,'18:00','21:00',start_grace_minutes=14),['18:00','18:30','19:00','19:30','20:00'])
        self.assertEqual(self.offered(45,'18:00','21:00',start_grace_minutes=15),['18:00','18:30','19:00','19:30','20:00','20:30'])
        self.assertEqual(self.offered(45,'18:00','21:00',start_grace_minutes=30),['18:00','18:30','19:00','19:30','20:00','20:30'])
        self.assertEqual(self.offered(45,'18:00','21:00',extra_starts=['20:15','20:20']),['18:00','18:30','19:00','19:30','20:00','20:15'])


class ReadHoursSQL(PublicReadFixture):
    """E5: the read's `hours` are her windows' shape only, sorted, with no grace or extra starts."""

    def test_shape_and_order(self):
        hours=[{'weekday':3,'start':'15:00','end':'18:00','start_grace_minutes':10,'extra_starts':['17:55']},
               {'weekday':1,'start':'09:00','end':'11:00','start_grace_minutes':0,'extra_starts':[]},
               {'weekday':3,'start':'09:30','end':'12:00','start_grace_minutes':5,'extra_starts':[]}]
        self.fill('asha',full_profile()|{'hours':hours})
        self.assertEqual(self.provider()['hours'],[{'weekday':1,'start':'09:00','end':'11:00'},{'weekday':3,'start':'09:30','end':'12:00'},
                                                  {'weekday':3,'start':'15:00','end':'18:00'}])
        text=self.text()
        for mark in ('start_grace_minutes','extra_starts','17:55'):self.assertNotIn(mark,text)

    def test_none_is_an_empty_list(self):
        self.fill('asha',full_profile()|{'hours':[]})
        self.assertEqual(self.provider()['hours'],[])
        self.assertIs(self.provider()['booking'],False)


class SecondNumberSQL(PublicReadFixture):
    """G1, G2, L S2.2: the second number on her phone line."""

    def valid(self,phone,*,line='phone'):
        profile=full_profile();profile['contact'][line]=phone
        return self.db.scalar('SELECT appointment_system.provider_profile_valid('+literal(profile)+'::jsonb);')=='t'

    def test_her_row(self):
        value='+919876543211'
        accepted={'beside a value':{'shown':True,'value':value,'second':'+919876543219'},
                  'hidden beside a value':{'shown':False,'value':value,'second':'+919876543219'},
                  'absent':{'shown':True,'value':value}}
        refused={'with no value':{'shown':False,'value':None,'second':'+919876543219'},
                 'equal to the value':{'shown':True,'value':value,'second':value},
                 'malformed':{'shown':True,'value':value,'second':'98765 43219'},
                 'without its plus':{'shown':True,'value':value,'second':'919876543219'},
                 'null':{'shown':True,'value':value,'second':None},
                 'a number':{'shown':True,'value':value,'second':919876543219},
                 'a list':{'shown':True,'value':value,'second':['+919876543219']},
                 'a trailing newline':{'shown':True,'value':value,'second':'+919876543219\n'},
                 'an extra key':{'shown':True,'value':value,'second':'+919876543219','third':'+919876543218'}}
        for label,phone in accepted.items():
            with self.subTest(accepted=label):self.assertTrue(self.valid(phone))
        for label,phone in refused.items():
            with self.subTest(refused=label):self.assertFalse(self.valid(phone))
        for label,phone in (('a scalar line','+919876543211'),('a null line',None)):
            with self.subTest(refused=label):self.assertFalse(self.valid(phone))
        self.assertFalse(self.valid({'shown':True,'value':'+919876543210','second':'+919876543219'},line='whatsapp'))
        # The default row and the other lines are unchanged.
        self.assertEqual(self.db.scalar('SELECT appointment_system.provider_profile_valid('+literal(empty_profile())+'::jsonb);'),'t')
        self.assertTrue(self.valid({'shown':True,'value':value}))
        # Through her profile save: kept as sent, and refused when it breaks the rule.
        profile=full_profile();profile['contact']['phone']=accepted['beside a value']
        self.assertIs(self.save_profile(profile)['saved'],True)
        self.assertEqual(self.db.value("SELECT contact->'phone' FROM appointment_system.provider_profiles WHERE provider_id='asha';"),accepted['beside a value'])
        profile['contact']['phone']=refused['equal to the value']
        self.refused('P0422','invalid provider profile',self.profile_statement(profile))

    def test_the_read_s_second_number(self):
        def read(phone):
            profile=full_profile();profile['contact']['phone']=phone;self.fill('asha',profile)
            return self.provider()['contact']
        shown=read({'shown':True,'value':'+919876543211','second':'+919876543219'})
        self.assertEqual((shown['phone'],shown['phone_2']),('+919876543211','+919876543219'))
        for label,phone in (('hidden',{'shown':False,'value':'+919876543211','second':'+919876543219'}),
                            ('absent',{'shown':True,'value':'+919876543211'}),
                            ('no number',{'shown':False,'value':None})):
            with self.subTest(case=label):
                contact=read(phone)
                self.assertIn('phone_2',contact)
                self.assertIsNone(contact['phone_2'])
                self.assertNotIn('+919876543219',self.text())
