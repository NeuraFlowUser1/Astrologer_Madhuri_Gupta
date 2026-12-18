"""Owed by P2 (register `2026-11-23-v2-p2-end/tests-owed.md` §H, §I, §L S3, §M3): her next openings and the day
answer, all invented.

Chunk 03's ledger rows P2 H1-H4, H6, I1-I4, L S3.1-S3.3, S3.6 and M3 (`E/ledger.md`), against the running definitions:
`provider_day_starts`, `entry_available_times_v3` and `public_openings` (048), `resource_schedule_starts` (043), the
caller check `require_registered_caller` (058) and `availability.available_times` (Python). H5 and L S3.5 (the light
entry) ride on `test_public_read_entry`, which is lane T3's.
"""
from datetime import datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import re
import time
from uuid import uuid4
from appointment_system.availability import available_times
from tools.checks.sql_target import literal
from .settings_v3_cases import provider,service
from .sql_public_read import READER,PublicReadFixture
from .sql_settings_v3 import LOCAL_STARTS,WEB,WEEK,BookingV3Fixture,booking_profile,full_profile
from .sql_store import IsolatedStore

MIGRATIONS=Path(__file__).parents[1]/'engine/appointment_system/migrations'
ZONE=ZoneInfo('Asia/Kolkata')
INSTANT=re.compile(r'\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00\Z')


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


def definition(name,text):
    """The last definition of a function in a migration's text, from CREATE to its closing quote (as
    `test_sql_meet_v3.definition`)."""
    starts=[match.start() for match in re.finditer(r'^CREATE (OR REPLACE )?FUNCTION appointment_system\.'+name+r'\(',text,re.M)]
    if not starts:return None
    tag=re.search(r'AS (\$[a-z_]*\$)',text[starts[-1]:]).group(1)
    opened=text.index(tag,starts[-1])
    return text[starts[-1]:text.index(tag,opened+len(tag))+len(tag)]


class OpeningsFixture(BookingV3Fixture,PublicReadFixture):
    """Two bookable astrologers (her and Bina), the read's login, and the free-times answer as the oracle."""

    def setUp(self):
        super().setUp()
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.use(self.document);self.fill('bina',booking_profile());self.bookable('bina')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def openings(self,role=READER):
        return self.db.value('SELECT appointment_system.public_openings();',role=role)

    def window(self,identifier):
        timing=self.db.value('SELECT appointment_system.provider_timing(appointment_system.current_business(),'+literal(identifier)+');')
        return timing['horizon_days']

    def oracle(self,service_id,identifier):
        """Her first three free starts by the free-times answer, day by day through her window (C11)."""
        found=[]
        for days in range(self.window(identifier)):
            answer=self.available(service_id,day=self.local_day(days))
            for slot in answer['slots']:
                local=datetime.fromisoformat(slot['starts_at']).astimezone(ZONE)
                found.append({'date':local.strftime('%Y-%m-%d'),'time':local.strftime('%H:%M')})
            if len(found)>=3:break
        return found[:3]

    def close_day(self,identifier,day):
        start=datetime.combine(day,datetime.min.time(),ZONE)
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),"
                    "'Synthetic leave',"+literal(start.isoformat())+','+literal((start+timedelta(days=1)).isoformat())+','+literal(identifier)+');')


class OpeningsContractSQL(OpeningsFixture):
    """H1, H2 and L S3.3: the answer's shape and its agreement with the free times."""

    def test_the_shape_revision_and_providers(self):
        self.document['providers']+=[provider('cara',names=names('Cara')),provider('devi',shown=False,names=names('Devi'))]
        self.document['services']+=[service('cara-first','cara'),service('devi-first','devi')]
        self.use(self.document);self.fill('cara',booking_profile());self.fill('devi',booking_profile())
        # Cara has her account but no calendar (not ready); Devi is hidden.
        self.connect_account('cara','SyntheticMerchantCara');self.bookable('devi')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        answer=self.openings()
        self.assertEqual(set(answer),{'contract','revision','providers'})
        self.assertEqual(answer['contract'],1)
        self.assertEqual(answer['revision'],self.stored())
        self.assertEqual(set(answer['providers']),{'asha','bina'})
        self.assertEqual({item['id'] for item in self.answer()['providers'] if item['booking']},{'asha','bina'})
        for identifier,listed in answer['providers'].items():
            with self.subTest(provider=identifier):
                self.assertLessEqual(len(listed),3)
                self.assertEqual(listed,sorted(listed,key=lambda item:(item['date'],item['time'])))
                for item in listed:
                    self.assertEqual(set(item),{'date','time'})
                    self.assertRegex(item['date'],r'\A\d{4}-\d{2}-\d{2}\Z');self.assertRegex(item['time'],r'\A\d{2}:\d{2}\Z')
                self.assertEqual(listed,self.oracle(identifier+'-first',identifier))

    def test_the_document_s_time_zone_and_her_window(self):
        self.document['timezone']='Asia/Dubai';self.use(self.document)
        answer=self.openings()['providers']['asha']
        local=[datetime.combine(datetime.fromisoformat(item['date']).date(),datetime.strptime(item['time'],'%H:%M').time(),ZoneInfo('Asia/Dubai')) for item in answer]
        self.assertTrue(all(item.strftime('%H:%M') in LOCAL_STARTS for item in local))
        # Her own window of 1 day is today alone: today's starts in this zone are inside her notice or gone, or free.
        self.document['providers'][0]['timing']={'notice_minutes':None,'horizon_days':1,'buffer_after_minutes':None}
        self.document['timezone']='Asia/Kolkata';self.use(self.document)
        listed=self.openings()['providers']['asha']
        self.assertTrue(all(item['date']==str(self.local_day(0)) for item in listed))
        self.assertEqual(listed,self.oracle('asha-first','asha'))

    def test_nothing_free_is_an_empty_list(self):
        for days in range(22):self.close_day('bina',self.local_day(days))
        answer=self.openings()['providers']
        self.assertEqual(answer['bina'],[])
        self.assertEqual(len(answer['asha']),3)

    def test_her_shortest_enabled_service_decides_and_a_disabled_one_is_ignored(self):
        """H2 and L S3.1: a disabled 15-minute service is ignored; her 30-minute one decides."""
        self.document['services']+=[service('asha-quick','asha',duration_minutes=30),service('asha-tiny','asha',duration_minutes=15,enabled=False)]
        self.use(self.document)
        self.assertEqual(self.openings()['providers']['asha'],self.oracle('asha-quick','asha'))

    def test_a_booking_at_her_first_opening_moves_it_on_and_her_leave_is_respected(self):
        first=self.openings()['providers']['asha']
        start=datetime.combine(datetime.fromisoformat(first[0]['date']).date(),datetime.strptime(first[0]['time'],'%H:%M').time(),ZONE)
        self.day=start.date()
        self.confirmed(start=start.isoformat())
        moved=self.openings()['providers']['asha']
        self.assertNotIn(first[0],moved)
        self.assertEqual(moved,self.oracle('asha-first','asha'))
        # Leave for a whole day with no booking on it (a day-long leave cannot overlap her booking's claim).
        leave=sorted({item['date'] for item in moved}-{str(self.day)})[0]
        self.close_day('asha',datetime.fromisoformat(leave).date())
        after=self.openings()['providers']['asha']
        self.assertNotIn(leave,{item['date'] for item in after})
        self.assertEqual(after,self.oracle('asha-first','asha'))

    def test_the_switch_a_revoked_calendar_and_a_missing_revision(self):
        """L S3.3."""
        self.db.sql("UPDATE appointment_system.google_resource_grants SET revoked_at=clock_timestamp() WHERE id=(SELECT grant_id FROM "
                    "appointment_system.google_resources WHERE resource='calendar_bina');")
        self.assertEqual(set(self.openings()['providers']),{'asha'})
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.control_product_state SET enabled=true;')
        self.assertEqual(self.openings()['providers'],{})
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=true;UPDATE appointment_system.public_read_state SET revision=NULL;')
        self.addCleanup(self.db.scalar,'SELECT appointment_system.refresh_public_read();')
        result=self.db.sql('\\set VERBOSITY verbose\nSELECT appointment_system.public_openings();',role=READER,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('P0422: settings version not supported here',result.stderr)


class OpeningsAccessSQL(OpeningsFixture):
    """H3, H4 and L S3.3: who may call it, its attributes, the caller check first and the maintenance barrier."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Every login the refusals name is provisioned here (as `test_sql_owed_p2_sheets` provisions the worker's), so the
        # module stands alone instead of leaning on an earlier module's logins.
        for role, purpose in (('abs_company', 'company'), ('abs_worker', 'worker')):
            cls.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')

    def test_attributes_and_grants(self):
        facts=self.db.value("SELECT jsonb_build_object('volatility',p.provolatile,'definer',p.prosecdef,'owner',pg_get_userbyid(p.proowner),"
                            "'public',has_function_privilege('public',p.oid,'EXECUTE'),'config',p.proconfig,'grantees',(SELECT jsonb_agg(DISTINCT "
                            "pg_get_userbyid(a.grantee)) FROM aclexplode(p.proacl) a WHERE a.privilege_type='EXECUTE' AND a.grantee<>p.proowner)) "
                            "FROM pg_proc p WHERE p.oid='appointment_system.public_openings()'::regprocedure;")
        self.assertEqual((facts['volatility'],facts['definer'],facts['owner'],facts['public']),('v',True,'appointment_system_owner',False))
        self.assertEqual(facts['grantees'],['appointment_system_public_read_access'])
        # `jit` off, kept (without it every call paid about 0.4 s compiling).
        self.assertIn('jit=off',facts['config'])
        for signature in ('provider_day_starts(jsonb,text,integer,date,timestamp with time zone)','entry_available_times_v3(text,date,integer)'):
            with self.subTest(function=signature):
                self.assertEqual(self.db.scalar("SELECT has_function_privilege('public','appointment_system."+signature+"'::regprocedure,'EXECUTE');"),'f')

    def test_the_read_login_in_a_read_only_transaction_and_no_other_login(self):
        output=self.db.sql('BEGIN TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY;SELECT appointment_system.public_openings() IS NOT NULL;COMMIT;',
                           role=READER).stdout.split()
        self.assertEqual(output,['t'])
        for role in (WEB,'abs_company','abs_worker'):
            with self.subTest(role=role):
                result=self.db.sql('SELECT appointment_system.public_openings();',role=role,check=False)
                self.assertNotEqual(result.returncode,0);self.assertIn('permission denied',result.stderr)
        for statement in ("SELECT count(*) FROM appointment_system.provider_day_starts(appointment_system.current_business(),'asha',45,current_date,clock_timestamp());",
                          "SELECT appointment_system.entry_available_times_v3('asha-first',current_date,1);"):
            with self.subTest(statement=statement[:60]):
                result=self.db.sql(statement,role=READER,check=False)
                self.assertNotEqual(result.returncode,0);self.assertIn('permission denied',result.stderr)

    def test_the_caller_check_runs_first_and_a_disabled_registration_closes_it(self):
        source=self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.public_openings()'::regprocedure;")
        lines=[line.strip() for line in source.splitlines() if line.strip()]
        self.assertEqual(lines[lines.index('BEGIN')+1],"PERFORM appointment_system.require_registered_caller(ARRAY['public_read']);")
        self.db.sql('UPDATE appointment_system.caller_logins SET enabled=false WHERE login_role='+literal(READER)+';')
        result=self.db.sql('\\set VERBOSITY verbose\nSELECT appointment_system.public_openings();',role=READER,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('42501: registered caller required',result.stderr)

    def test_a_call_behind_maintenance_answers_what_maintenance_left(self):
        before=self.openings()
        self.assertEqual(set(before['providers']),{'asha','bina'})
        # Maintenance holds the barrier while it closes booking; the read login queues behind it.
        thread,outcome=self.holding('SELECT pg_advisory_xact_lock(83124,5);UPDATE appointment_system.control_product_state SET enabled=false;'
                                    'SELECT appointment_system.refresh_public_read();')
        self.addCleanup(self.db.sql,'UPDATE appointment_system.control_product_state SET enabled=true;')
        started=time.monotonic()
        answer=self.openings()
        waited=time.monotonic()-started
        self.committed(thread,outcome)
        self.assertGreater(waited,1.5)
        self.assertEqual(answer['providers'],{})
        self.assertEqual(answer['revision'],self.stored())
        self.assertNotEqual(answer['revision'],before['revision'])

    def test_it_gives_up_at_the_lock_timeout(self):
        self.holding('SELECT pg_advisory_xact_lock(83124,5);',seconds=4)
        result=self.db.sql("SET lock_timeout='500ms';SELECT appointment_system.public_openings();",role=READER,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('lock timeout',result.stderr)


class OpeningsBoundSQL(OpeningsFixture):
    """H6: fifty astrologers with three weeks each and nothing free stay inside the light entry's 3-second limit
    (recorded 1.3-2.1 s at session 3.1; year-long windows reach 503 by design, `048` header)."""

    def test_fifty_closed_astrologers(self):
        people=['p%02d'%number for number in range(50)]
        self.document['providers']=[provider(identifier,names=names(identifier.upper())) for identifier in people]
        self.document['services']=[service(identifier+'-first',identifier) for identifier in people]
        self.document['offers']=[]
        self.use(self.document)
        for identifier in people:
            self.fill(identifier,booking_profile())
            self.connect_account(identifier,'SyntheticMerchant'+identifier.upper());self.calendar(identifier)
        start=datetime.combine(self.local_day(0),datetime.min.time(),ZONE)
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),"
                    "'Synthetic leave',"+literal(start.isoformat())+'::timestamptz,'+literal((start+timedelta(days=22)).isoformat())+'::timestamptz,p '
                    'FROM unnest('+literal('{'+','.join(people)+'}')+'::text[]) p;')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')
        self.addCleanup(self.forget_format_3)
        answer=self.db.value('SELECT appointment_system.public_openings();',role=READER)
        self.assertEqual(answer['providers'],{identifier:[] for identifier in people})
        # The register's bound: within the 3-second limit, or the limit stops it (the route's 503). Timed inside the
        # database; the measured times are recorded in `notes-t1.md` (a recorded bound, not a timing race).
        limited=self.db.sql("SET statement_timeout='3s';WITH read AS MATERIALIZED (SELECT appointment_system.public_openings() AS body) "
                            'SELECT extract(epoch FROM clock_timestamp()-statement_timestamp()) FROM read WHERE body IS NOT NULL;',
                            role=READER,check=False)
        if limited.returncode==0:
            self.assertLess(float(limited.stdout.strip().splitlines()[-1]),3.0)
        else:
            self.assertIn('canceling statement due to statement timeout',limited.stderr)


class DayAnswerSQL(OpeningsFixture):
    """I1, I2, L S3.2 and M3: the day's state and its taken starts."""

    def at_day(self,local,days):
        return self.at(local,self.local_day(days))

    def local(self,values):
        return [datetime.fromisoformat(value).astimezone(ZONE).strftime('%H:%M') for value in values]

    def test_each_state(self):
        self.assertEqual(self.available(day=self.local_day(2))['day'],'open')
        self.assertEqual(self.available(day=self.local_day(-1))['day'],'off')
        self.assertEqual(self.available(day=self.local_day(21))['day'],'off')
        # Her day off: no hours on that weekday.
        weekday=self.local_day(3).weekday()
        self.fill('asha',booking_profile()|{'hours':[window for window in WEEK if window['weekday']!=weekday]})
        off=self.available(day=self.local_day(3))
        self.assertEqual((off['slots'],off['taken'],off['day']),([],[],'off'))
        self.fill('asha',booking_profile())
        # Whole-day leave reads off, never full.
        self.close_day('asha',self.local_day(4))
        self.assertEqual((self.available(day=self.local_day(4))['day'],self.available(day=self.local_day(4))['slots']),('off',[]))
        # A fully booked day reads full, with every start taken.
        for start in ('10:00','11:00'):self.confirmed(start=self.at_day(start,5))
        full=self.available(day=self.local_day(5))
        self.assertEqual((full['day'],full['slots'],self.local(full['taken'])),('full',[],['10:00','10:30','11:00','11:15']))
        # Inside her notice (or already gone) reads passed: her own notice of a week.
        self.document['providers'][0]['timing']={'notice_minutes':10080,'horizon_days':None,'buffer_after_minutes':None};self.use(self.document)
        for days in (0,2):
            with self.subTest(passed=days):
                answer=self.available(day=self.local_day(days))
                self.assertEqual((answer['day'],answer['slots'],answer['taken']),('passed',[],[]))

    def test_taken(self):
        self.document['services']+=[service('asha-long','asha',duration_minutes=60),service('asha-short','asha',duration_minutes=30)]
        self.use(self.document)
        before=self.available('asha-long',day=self.local_day(2))
        self.assertEqual(self.local_starts(before),['10:00','10:30','11:00'])
        strings={self.local([slot['starts_at']])[0]:slot['starts_at'] for slot in before['slots']}
        self.confirmed(start=self.at_day('11:00',2),service_id='asha-short',promise=self.promise('asha','asha-short'))
        answer=self.available('asha-long',day=self.local_day(2))
        # 10:30 meets the 30-minute booking itself; 10:00 is closed only by the gap after it, so it is not taken.
        self.assertEqual(answer['taken'],[strings['10:30'],strings['11:00']])
        self.assertEqual((answer['slots'],answer['day']),([],'full'))
        for value in answer['taken']:self.assertRegex(value,INSTANT)
        for mark in ('Synthetic Visitor','+919876543212','1990-04-12','Synthetic town'):self.assertNotIn(mark,str(answer))
        # Her leave alone is never taken.
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),'Synthetic leave',"+
                    literal(self.at_day('10:00',3))+','+literal(self.at_day('10:30',3))+",'asha');")
        leave=self.available('asha-long',day=self.local_day(3))
        # Her leave 10:00-10:30 closes 10:00 alone; it is never taken.
        self.assertEqual((leave['taken'],self.local_starts(leave)),([],['10:30','11:00']))
        # A held booking whose hold has run out takes nothing.
        held=self.place_booking('asha',state='held',starts="interval '0'",hold="-interval '1 minute'")
        self.db.sql('UPDATE appointment_system.bookings SET starts_at='+literal(self.at_day('10:00',4))+'::timestamptz,ends_at='+
                    literal(self.at_day('10:45',4))+'::timestamptz,receipt_expires_at='+literal(self.at_day('10:45',4))+"::timestamptz+interval '2 days' WHERE id="+literal(held)+';'
                    'INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),'+literal(held)+','+
                    literal(self.at_day('10:00',4))+','+literal(self.at_day('10:55',4))+",'asha');")
        lapsed=self.available(day=self.local_day(4))
        self.assertEqual((lapsed['taken'],self.local_starts(lapsed),lapsed['day']),([],LOCAL_STARTS,'open'))

    def gap_only_day(self,days):
        """A day closed only by gaps (M3): her own gap of 120 minutes after a 22:00 booking the evening before reaches
        past her one start, 00:10, of the next day; that start meets no booking itself."""
        self.document['providers'][0]['timing']={'notice_minutes':None,'horizon_days':None,'buffer_after_minutes':120};self.use(self.document)
        evening,day=self.local_day(days-1),self.local_day(days)
        window={'start_grace_minutes':0,'extra_starts':[]}
        self.fill('asha',booking_profile()|{'hours':[window|{'weekday':evening.weekday(),'start':'22:00','end':'22:45'},
                                                     window|{'weekday':day.weekday(),'start':'00:10','end':'00:55'}]})
        self.assertEqual(self.local_starts(self.available(day=evening)),['22:00'])
        self.confirmed(start=self.at('22:00',evening))

    def test_a_day_closed_only_by_gaps_reads_full_with_nothing_taken(self):
        """M3 and L S3.2."""
        self.gap_only_day(3)
        answer=self.available(day=self.local_day(3))
        self.assertEqual((answer['day'],answer['slots'],answer['taken']),('full',[],[]))
        states=self.db.value("SELECT jsonb_agg(jsonb_build_array(to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI'),state) ORDER BY starts_at) "
                             "FROM appointment_system.provider_day_starts(appointment_system.current_business(),'asha',45,"+
                             literal(str(self.local_day(3)))+'::date,clock_timestamp());')
        self.assertEqual(states,[['00:10','gap']])
        # The evening itself is full with its start taken.
        evening=self.available(day=self.local_day(2))
        self.assertEqual((evening['day'],self.local(evening['taken'])),('full',['22:00']))

    def test_python_passes_both_fields_through(self):
        """I4: `availability.available_times` hands the database's answer on unchanged, `taken` and `day` included."""
        self.confirmed(start=self.at_day('10:00',2))
        store=IsolatedStore(self.db,WEB)
        answer=available_times(store,'asha-first',self.local_day(2),1)
        direct=self.available(day=self.local_day(2))
        self.assertEqual({key:value for key,value in answer.items() if key!='server_now'},{key:value for key,value in direct.items() if key!='server_now'})
        self.assertEqual((self.local(answer['taken']),answer['day']),(['10:00','10:30'],'open'))


class DayStartsSQL(OpeningsFixture):
    """L S3.1: the helper's state order, and its free list equal to 043's rule."""

    def states(self,duration,day,instant):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI'),state) ORDER BY starts_at),'[]'::jsonb) "
                             "FROM appointment_system.provider_day_starts(appointment_system.current_business(),'asha',"+str(duration)+','+
                             literal(str(day))+'::date,'+literal(instant)+'::timestamptz);')

    def test_booked_beats_closed_beats_passed_beats_gap(self):
        day=self.local_day(2)
        self.confirmed(start=self.at('10:00',day))
        # Her booking holds 10:00-10:55 (the website's gap of 10); her leave 11:00-11:10 touches no claim.
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),'Synthetic leave',"+
                    literal(self.at('11:00',day))+','+literal(self.at('11:10',day))+",'asha');")
        # Long before the day: 10:00 and 10:30 meet the booking itself (10:30's own gap also meets the leave: booked
        # beats closed); 11:00 meets the leave only; 11:15 is free.
        early=datetime.now(ZONE).isoformat()
        self.assertEqual(self.states(45,day,early),[['10:00','booked'],['10:30','booked'],['11:00','closed'],['11:15','free']])
        # At 10:50 on the day with a notice of 120, every start is inside the notice: booked yields to passed (10:00),
        # closed still beats passed (10:30, 11:00).
        late=self.at('10:50',day)
        self.assertEqual(self.states(45,day,late),[['10:00','passed'],['10:30','closed'],['11:00','closed'],['11:15','passed']])

    def test_passed_beats_gap(self):
        day=self.local_day(2)
        self.document['providers'][0]['timing']={'notice_minutes':None,'horizon_days':None,'buffer_after_minutes':60};self.use(self.document)
        self.confirmed(start=self.at('10:00',day))
        self.assertEqual(self.states(45,day,datetime.now(ZONE).isoformat()),[['10:00','booked'],['10:30','booked'],['11:00','gap'],['11:15','gap']])
        # Her booking holds 10:00-11:45 (her own gap of 60). At 09:15 her notice (the website's 120) reaches 11:15:
        # 10:30 is booked and 11:00 in the gap, yet both read passed; 11:15 is outside it and reads gap.
        self.assertEqual(self.states(45,day,self.at('09:15',day)),[['10:00','passed'],['10:30','passed'],['11:00','passed'],['11:15','gap']])
        self.assertEqual(self.states(45,day,self.at('07:45',day)),[['10:00','booked'],['10:30','booked'],['11:00','gap'],['11:15','gap']])

    def test_the_free_list_equals_043_s_rule(self):
        """For several instants, lengths and days, `free` is exactly what resource_schedule_starts offers less every
        live claim (the free times before 048)."""
        self.confirmed(start=self.at('10:30',self.local_day(3)))
        self.close_day('asha',self.local_day(5))
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(gen_random_uuid(),'Synthetic leave',"+
                    literal(self.at('11:00',self.local_day(4)))+','+literal(self.at('11:20',self.local_day(4)))+",'asha');")
        compared=0
        for hours in (0,6,30,49):
            instant=(datetime.now(ZONE)+timedelta(hours=hours)).isoformat()
            for duration in (15,30,45,60,90):
                for days in range(-1,8):
                    day=self.local_day(days)
                    free=self.db.value("SELECT coalesce(jsonb_agg(starts_at ORDER BY starts_at),'[]'::jsonb) FROM appointment_system.provider_day_starts("
                                       "appointment_system.current_business(),'asha',"+str(duration)+','+literal(str(day))+'::date,'+literal(instant)+
                                       "::timestamptz) WHERE state='free';")
                    rule=self.db.value("SELECT coalesce(jsonb_agg(o.starts_at ORDER BY o.starts_at),'[]'::jsonb) FROM appointment_system.resource_schedule_starts("
                                       "appointment_system.current_business(),'asha',"+str(duration)+','+literal(str(day))+'::date,'+literal(instant)+
                                       "::timestamptz) o WHERE NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c LEFT JOIN appointment_system.bookings b "
                                       "ON b.id=c.booking_id WHERE c.released_at IS NULL AND c.resource_id='asha' AND NOT coalesce(b.state='held' AND "
                                       "b.hold_expires_at<="+literal(instant)+"::timestamptz,false) AND tstzrange(c.starts_at,c.ends_at,'[)') && "
                                       "tstzrange(o.occupied_start,o.occupied_end,'[)'));")
                    with self.subTest(hours=hours,duration=duration,days=days):self.assertEqual(free,rule)
                    compared+=1
        self.assertEqual(compared,4*5*9)


class CopiedBodySQL(OpeningsFixture):
    """I3 and L S3.6: 048's copy of the free-times answer is 043's, byte for byte, but for the stated change: the
    declare line, the one statement that fills `slots`, `taken` and `day` from `provider_day_starts`, and the two keys."""

    CHANGES=[
        ('CREATE OR REPLACE FUNCTION','CREATE FUNCTION'),
        ('slots jsonb; taken jsonb; day_state text;','slots jsonb;'),
        ("   ORDER BY offer.starts_at) FILTER (WHERE offer.state='free'),'[]'::jsonb),\n"
         "  coalesce(jsonb_agg(offer.starts_at ORDER BY offer.starts_at) FILTER (WHERE offer.state='booked'),'[]'::jsonb),\n"
         "  CASE WHEN count(*)=0 OR bool_and(offer.state='closed') THEN 'off'\n"
         "   WHEN bool_or(offer.state='free') THEN 'open'\n"
         "   WHEN bool_and(offer.state IN ('closed','passed')) THEN 'passed'\n"
         "   ELSE 'full' END\n"
         " INTO slots,taken,day_state\n"
         " FROM appointment_system.provider_day_starts(spec,service->>'provider_id',(service->>'duration_minutes')::integer,p_day,instant) offer;\n",
         "  ORDER BY offer.starts_at),'[]'::jsonb) INTO slots\n"
         " FROM appointment_system.resource_schedule_starts(spec,service->>'provider_id',(service->>'duration_minutes')::integer,p_day,instant) offer\n"
         " WHERE NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c\n"
         "  LEFT JOIN appointment_system.bookings b ON b.id=c.booking_id\n"
         "  WHERE c.released_at IS NULL AND c.resource_id=service->>'provider_id'\n"
         "   AND NOT coalesce(b.state='held' AND b.hold_expires_at<=instant,false)\n"
         "   AND tstzrange(c.starts_at,c.ends_at,'[)') && tstzrange(offer.occupied_start,offer.occupied_end,'[)'));\n"),
        ("'slots',slots,\n  'taken',taken,'day',day_state);","'slots',slots);")]

    def test_the_body_is_043_s_with_only_the_stated_change(self):
        latest=[path.name for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
                if path.name<'048' and definition('entry_available_times_v3',path.read_text())]
        self.assertEqual(latest[-1],'043_format_3_booking.sql')
        body=definition('entry_available_times_v3',next(MIGRATIONS.glob('048_*.sql')).read_text())
        for new,old in self.CHANGES:
            self.assertEqual(body.count(new),1,new[:60]);body=body.replace(new,old)
        self.assertEqual(body,definition('entry_available_times_v3',(MIGRATIONS/'043_format_3_booking.sql').read_text()))
        # 048 is the last migration to re-make it.
        self.assertEqual([path.name[:3] for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
                          if definition('entry_available_times_v3',path.read_text())],['043','048'])

    def test_the_running_body_is_048_s_and_reads_one_query(self):
        running=self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.entry_available_times_v3(text,date,integer)'::regprocedure;")
        new=definition('entry_available_times_v3',next(MIGRATIONS.glob('048_*.sql')).read_text())
        tag=re.search(r'AS (\$[a-z_]*\$)',new).group(1)
        # Edges aside: one target's installation leaves the body without its first newline and last space.
        self.assertEqual(new[new.index(tag)+len(tag):new.rindex(tag)].strip(),running.strip())
        self.assertEqual(running.count('provider_day_starts('),1)
        self.assertNotIn('resource_schedule_starts',running)
        self.assertIn(' INTO slots,taken,day_state\n',running)
        # Under available_times' locks: the wrapper takes the barrier and the caller check before it.
        wrapper=self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid='appointment_system.available_times(text,date,integer)'::regprocedure;")
        self.assertLess(wrapper.index('pg_advisory_xact_lock_shared(83124,5)'),wrapper.index('require_registered_caller'))
        self.assertLess(wrapper.index('require_registered_caller'),wrapper.index('entry_available_times_v3'))
