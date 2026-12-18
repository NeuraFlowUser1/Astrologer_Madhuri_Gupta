"""S19: the light entry sends the database's read, answers 503 on any failure and is never cached.

Since session 3.1 (C6, R1) one module answers two addresses, `/api/public-read` and `/api/openings`, and a request must
name the installation's own website address first (421 `website_address_required`); since the first installation's session 2.3 (C6)
an optional site key (`BOOKING_PUBLIC_READ_KEY`, sent as `X-Site-Read`) is checked after the path and before the method;
the entry binds through `runtime.hosted_release` (the strict check; D-116's value refused since 2.0.0-rc.2). The order is host, path, key, method (P2 H5, L S3.5;
booking panel A1, G3).
"""
import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import certifi
import psycopg
from appointment_system import connection as declared_connection
from appointment_system import public_read
from appointment_system.connection import StorageUnavailable
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .fixtures import installation
from .sql_public_read import READER,TARGET as READ_TARGET,PublicReadFixture

TARGET={'host':'db.example.test','database':'booking','role':'booking_public_read','port':5432,'pooling':True}
DSN='host=db.example.test dbname=booking user=booking_public_read password=synthetic sslmode=require'
BODY={'contract':1,'site':{'booking':True,'languages':['hi','en'],'provider_word':{'hi':'ज्योतिषी','en':'Astrologer'}},
      'providers':[],'offers':[]}
OPENINGS={'contract':1,'revision':'b'*64,'providers':{'asha':[{'date':'2030-01-02','time':'10:00'},
          {'date':'2030-01-02','time':'15:30'},{'date':'2030-01-03','time':'10:00'}],'ravi':[]}}
PRODUCTION={'VERCEL':'1','VERCEL_ENV':'production','BOOKING_PUBLIC_READ_DATABASE_URL':DSN}
# The website's own address as a browser names it (the bound installation's origin, `hosting.CanonicalHost`'s rule).
SITE=installation()['origin'].split('://',1)[1]
KEY='k'*43
READ='/api/public-read'
OPEN='/api/openings'


def facts(target=TARGET,**changes):
    value=installation();value['database_targets']['public_read']=target
    return value|changes


class Connection:
    def __init__(self,value):self.value,self.statements,self.read_only=value,[],False
    def __enter__(self):return self
    def __exit__(self,*_):return False
    def execute(self,statement):
        self.statements.append(statement)
        return SimpleNamespace(fetchone=lambda:(self.value,))


def call(application,method='GET',path=READ,*,host=SITE,key=None,query=None):
    seen={}
    def start(status,headers):seen.update(status=status,headers=headers)
    environ={'REQUEST_METHOD':method,'PATH_INFO':path}
    if host is not None:environ['HTTP_HOST']=host
    if key is not None:environ['HTTP_X_SITE_READ']=key
    if query is not None:environ['QUERY_STRING']=query
    body=b''.join(application(environ,start))
    return seen['status'],dict(seen['headers']),body


class EntryFixture(unittest.TestCase):
    def setUp(self):
        declared=patch.object(declared_connection,'installation',return_value=facts())
        declared.start();self.addCleanup(declared.stop)

    def connected(self,value):
        self.connection=Connection(value)
        connect=patch.object(public_read.psycopg,'connect',return_value=self.connection)
        self.connect=connect.start();self.addCleanup(connect.stop)

    def assertUnavailable(self,answer):
        self.assertRefused(answer,'503 Service Unavailable','temporarily_unavailable')

    def assertRefused(self,answer,status,code):
        given,headers,body=answer
        self.assertEqual(given,status)
        self.assertEqual(json.loads(body)['code'],code)
        self.assertEqual((headers['Cache-Control'],headers['Referrer-Policy'],headers['X-Content-Type-Options']),
                         ('no-store','no-referrer','nosniff'))
        self.assertEqual(int(headers['Content-Length']),len(body))


class AnswerTests(EntryFixture):
    def test_it_sends_the_body_with_the_revision_the_database_gave_and_is_never_cached(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        status,headers,body=call(public_read.PublicRead(DSN,TARGET))
        self.assertEqual(status,'200 OK')
        self.assertEqual(json.loads(body),BODY|{'revision':fingerprint(BODY)})
        self.assertIn('ज्योतिषी'.encode(),body)
        self.assertEqual(headers,{'Content-Type':'application/json','Content-Length':str(len(body)),'Cache-Control':'no-store',
                                  'Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})

    def test_it_connects_as_the_declared_login_with_the_engines_tls_and_one_read(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        call(public_read.PublicRead(DSN,TARGET))
        self.connect.assert_called_once_with(host='db.example.test',dbname='booking',user='booking_public_read',password='synthetic',
            sslmode='verify-full',sslrootcert=certifi.where(),connect_timeout=3,prepare_threshold=None)
        self.assertEqual(self.connection.statements,["SET LOCAL statement_timeout='3s'","SET LOCAL lock_timeout='2s'",
                                                     'SELECT appointment_system.public_read()'])
        # One READ ONLY transaction (S16, C12).
        self.assertIs(self.connection.read_only,True)

    def test_a_query_string_is_ignored(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        status,_,body=call(public_read.PublicRead(DSN,TARGET),query='provider=asha&fresh=1')
        self.assertEqual((status,json.loads(body)),('200 OK',BODY|{'revision':fingerprint(BODY)}))

    def test_the_openings_address_sends_the_database_s_answer_in_one_read_only_query(self):
        self.connected(OPENINGS)
        status,headers,body=call(public_read.PublicRead(DSN,TARGET),path=OPEN)
        self.assertEqual(status,'200 OK')
        self.assertEqual(body,json.dumps(OPENINGS,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
        self.assertEqual((headers['Cache-Control'],int(headers['Content-Length'])),('no-store',len(body)))
        self.assertEqual(self.connection.statements[-1],'SELECT appointment_system.public_openings()')
        self.assertIs(self.connection.read_only,True)
        status,headers,body=call(public_read.PublicRead(DSN,TARGET),'HEAD',OPEN)
        self.assertEqual((status,body),('200 OK',b''))

    def test_head_has_the_same_headers_and_no_body(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        status,headers,body=call(public_read.PublicRead(DSN,TARGET),'HEAD')
        self.assertEqual((status,body,headers['Cache-Control']),('200 OK',b'','no-store'))
        self.assertEqual(int(headers['Content-Length']),len(json.dumps(BODY|{'revision':fingerprint(BODY)},ensure_ascii=False,separators=(',',':')).encode()))

    def test_other_methods_are_refused_without_a_database_call(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        for path in (READ,OPEN):
            for method in ('POST','PUT','PATCH','DELETE','OPTIONS',None):
                with self.subTest(path=path,method=method):
                    status,headers,body=call(public_read.PublicRead(DSN,TARGET),method,path)
                    self.assertEqual((status,headers['Allow'],headers['Cache-Control']),('405 Method Not Allowed','GET, HEAD','no-store'))
                    self.assertEqual(json.loads(body),{'code':'method_not_allowed'})
        self.connect.assert_not_called()


class AddressTests(EntryFixture):
    """Session 3.1 (C6, R1): exactly the website's own host, checked first; then one of the two paths."""

    def test_any_other_host_or_none_answers_421_before_the_path_and_the_method(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        application=public_read.PublicRead(DSN,TARGET)
        for host in (None,'','other.example.test',SITE+':443',SITE.upper(),SITE+','+SITE,'www.'+SITE,SITE+'.',' '+SITE):
            for method,path in (('GET',READ),('GET',OPEN),('POST',READ),('GET','/unknown')):
                with self.subTest(host=host,method=method,path=path):
                    answer=call(application,method,path,host=host)
                    self.assertRefused(answer,'421 Misdirected Request','website_address_required')
                    self.assertNotIn('Allow',answer[1])
        self.connect.assert_not_called()

    def test_any_other_path_answers_404_before_the_method(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        application=public_read.PublicRead(DSN,TARGET)
        for path in ('/api/openings/','/api/public-read/','/api/public-read.py','/api/openings.py','/api/index','','/',None):
            for method in ('GET','POST'):
                with self.subTest(path=path,method=method):
                    self.assertRefused(call(application,method,path),'404 Not Found','not_found')
        self.connect.assert_not_called()


class SiteKeyTests(EntryFixture):
    """The first installation's session 2.3 (C6): with `BOOKING_PUBLIC_READ_KEY` set, both addresses need it in `X-Site-Read`."""

    def test_the_value_is_unset_empty_or_43_to_128_safe_characters(self):
        self.assertIsNone(public_read.site_key({}));self.assertIsNone(public_read.site_key({'BOOKING_PUBLIC_READ_KEY':''}))
        for value in (KEY,'A-_9'*11,'z'*128):
            with self.subTest(value=value):self.assertEqual(public_read.site_key({'BOOKING_PUBLIC_READ_KEY':value}),value.encode())
        for value in ('k'*42,'k'*129,'k'*42+'=','k'*42+' ','k'*42+'é',b'k'*43,43):
            with self.subTest(value=value),self.assertRaises(ValueError):public_read.site_key({'BOOKING_PUBLIC_READ_KEY':value})

    def test_without_the_right_key_both_addresses_answer_the_unknown_address_s_404_without_a_connection(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        application=public_read.PublicRead(DSN,TARGET,KEY.encode())
        for path in (READ,OPEN):
            for key in (None,'','k'*42,'k'*44,'K'*43):
                for method in ('GET','POST'):
                    with self.subTest(path=path,key=key,method=method):
                        self.assertRefused(call(application,method,path,key=key),'404 Not Found','not_found')
        self.connect.assert_not_called()

    def test_with_the_right_key_the_entry_answers_as_without_one(self):
        self.connected({'body':BODY,'revision':fingerprint(BODY)})
        application=public_read.PublicRead(DSN,TARGET,KEY.encode())
        status,_,body=call(application,key=KEY)
        self.assertEqual((status,json.loads(body)),('200 OK',BODY|{'revision':fingerprint(BODY)}))
        self.connected(OPENINGS)
        self.assertEqual(call(application,path=OPEN,key=KEY)[0],'200 OK')
        connections=self.connect.call_count
        # The order is host, path, key, method: the key never opens another host or path, and a right key with
        # another method is still 405.
        answer=call(application,'POST',key=KEY)
        self.assertEqual((answer[0],answer[1]['Allow']),('405 Method Not Allowed','GET, HEAD'))
        self.assertRefused(call(application,key=KEY,host='other.example.test'),'421 Misdirected Request','website_address_required')
        self.assertRefused(call(application,'GET','/api/index',key=KEY),'404 Not Found','not_found')
        self.assertEqual(self.connect.call_count,connections)


class FailureTests(EntryFixture):
    def test_any_database_failure_answers_503_without_its_detail(self):
        for path,stage in ((READ,'read'),(OPEN,'openings')):
            for error in (psycopg.OperationalError('synthetic connection detail'),psycopg.errors.RaiseException('settings version not supported here'),
                          RuntimeError('synthetic')):
                with self.subTest(path=path,error=type(error).__name__),patch.object(public_read.psycopg,'connect',side_effect=error):
                    log=io.StringIO()
                    with redirect_stderr(log):answer=call(public_read.PublicRead(DSN,TARGET),path=path)
                    self.assertUnavailable(answer);self.assertNotIn(b'synthetic',answer[2]);self.assertNotIn(b'settings',answer[2])
                    # One line in the host's log: the fixed stage and the class name, never the message (review (b) 2).
                    self.assertEqual(log.getvalue(),'appointment-system: the public read is unavailable ('+stage+'): '
                                     +type(error).__name__+'\n')

    def test_openings_of_the_wrong_shape_answer_503(self):
        good=OPENINGS
        for value in (None,[],'text',{k:v for k,v in good.items() if k!='contract'},good|{'extra':1},good|{'contract':True},
                      good|{'contract':2},good|{'revision':'B'*64},good|{'revision':None},good|{'providers':[]},
                      good|{'providers':{'Asha':[]}},good|{'providers':{'-asha':[]}},good|{'providers':{'a'*81:[]}},
                      good|{'providers':{'asha':None}},
                      good|{'providers':{'asha':[{'date':'2030-01-02','time':'10:00'}]*2}},
                      good|{'providers':{'asha':[{'date':'2030-01-03','time':'10:00'},{'date':'2030-01-02','time':'10:00'}]}},
                      good|{'providers':{'asha':[{'date':'2030-01-0%d'%n,'time':'10:00'} for n in range(1,5)]}},
                      good|{'providers':{'asha':[{'date':'2030-01-02'}]}},
                      good|{'providers':{'asha':[{'date':'2030-01-02','time':'10:00','taken':True}]}},
                      good|{'providers':{'asha':[{'date':'2/1/2030','time':'10:00'}]}},
                      good|{'providers':{'asha':[{'date':'2030-01-02','time':'10am'}]}},
                      good|{'providers':{'asha':[{'date':20300102,'time':'10:00'}]}},
                      good|{'providers':{'asha':['2030-01-02 10:00']}}):
            with self.subTest(value=value):
                self.connected(value)
                self.assertUnavailable(call(public_read.PublicRead(DSN,TARGET),path=OPEN))

    def test_an_answer_of_the_wrong_shape_answers_503(self):
        good={'body':BODY,'revision':fingerprint(BODY)}
        for value in (None,[],'text',{'body':BODY},good|{'extra':1},good|{'revision':fingerprint(BODY).upper()},good|{'revision':'a'*63},
                      good|{'revision':None},good|{'body':[]},good|{'body':BODY|{'contract':2}},good|{'body':{k:v for k,v in BODY.items() if k!='contract'}},
                      good|{'body':BODY|{'revision':'a'*64}}):
            with self.subTest(value=value):
                self.connected(value)
                self.assertUnavailable(call(public_read.PublicRead(DSN,TARGET)))

    def test_a_connection_that_stops_matching_the_declared_target_answers_503(self):
        application=public_read.PublicRead(DSN,TARGET);self.connected({'body':BODY,'revision':fingerprint(BODY)})
        with patch.object(declared_connection,'installation',return_value=facts(TARGET|{'host':'other.example.test'})):
            self.assertUnavailable(call(application))
        self.connect.assert_not_called()

    def test_a_connection_string_that_does_not_match_is_refused_at_start(self):
        for dsn in ('',DSN.replace('booking_public_read','booking_web'),DSN.replace('password=synthetic ',''),
                    DSN.replace('sslmode=require','sslmode=disable'),DSN+' options=-csearch_path=public'):
            with self.subTest(dsn=dsn),self.assertRaises(StorageUnavailable):public_read.PublicRead(dsn,TARGET)

    def test_the_unavailable_answer(self):
        self.assertUnavailable(call(public_read.unavailable))


class StartTests(EntryFixture):
    def setUp(self):
        super().setUp()
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.project=Path(temp.name)/'client';(self.project/'appointment-settings').mkdir(parents=True)
        self.file=self.project/'appointment-settings/project.json'
        # The entry binds its copy through `runtime.hosted_release` (root, digest), the strict check (BP A1).
        released=patch.object(public_read,'hosted_release',return_value=(self.project/'appointment-system','d'*64))
        self.binding=released.start();self.addCleanup(released.stop)
        self.facts=facts(environment='production')
        loaded=patch.object(public_read,'load',side_effect=lambda path:SimpleNamespace(installation=SimpleNamespace(document=self.facts)))
        self.load=loaded.start();self.addCleanup(loaded.stop)

    def test_the_production_host_with_its_own_settings_gets_the_read(self):
        application=public_read.create_public_read(self.file,PRODUCTION)
        self.assertIsInstance(application,public_read.PublicRead)
        self.assertEqual((application.dsn,application.host),(DSN,'db.example.test'))
        self.assertIsNone(application.key);self.assertEqual(application.site,SITE)
        self.load.assert_called_once_with(self.file)
        self.binding.assert_called_once_with(self.file,PRODUCTION)

    def test_d116_s_value_answers_503_before_the_copy_or_its_settings_are_read(self):
        # 2.0.0-rc.2 (RD-72): the real binding refuses the value in every form, so the read never starts.
        from appointment_system import runtime
        for value in ('synthetic','',json.dumps({'installation_id':installation()['installation_id']})):
            with self.subTest(value=value),patch.object(public_read,'hosted_release',runtime.hosted_release):
                log=io.StringIO()
                with redirect_stderr(log):
                    entry=public_read.create_public_read(self.file,PRODUCTION|{'BOOKING_DEVELOPMENT_HOSTING':value})
                self.assertIs(entry,public_read.unavailable)
                self.assertEqual(log.getvalue(),'appointment-system: the public read is unavailable (release): DevelopmentHostingRefused\n')
        self.load.assert_not_called()

    def test_the_site_key_is_bound_at_the_start_and_a_malformed_one_answers_503_on_every_request(self):
        application=public_read.create_public_read(self.file,PRODUCTION|{'BOOKING_PUBLIC_READ_KEY':KEY})
        self.assertEqual(application.key,KEY.encode())
        self.assertIsNone(public_read.create_public_read(self.file,PRODUCTION|{'BOOKING_PUBLIC_READ_KEY':''}).key)
        log=io.StringIO()
        with redirect_stderr(log):
            entry=public_read.create_public_read(self.file,PRODUCTION|{'BOOKING_PUBLIC_READ_KEY':'k'*42})
        self.assertIs(entry,public_read.unavailable)
        self.assertEqual(log.getvalue(),'appointment-system: the public read is unavailable (site key): ValueError\n')
        for path in (READ,OPEN,'/unknown'):
            for key in (None,'k'*42,KEY):
                with self.subTest(path=path,key=key):self.assertUnavailable(call(entry,path=path,key=key))

    def test_anything_else_answers_503_from_the_start(self):
        cases={'another settings file':(self.project/'other.json',PRODUCTION),
               'not on the host':(self.file,PRODUCTION|{'VERCEL':'0'}),
               'a preview':(self.file,PRODUCTION|{'VERCEL_ENV':'preview'}),
               'no connection string':(self.file,{k:v for k,v in PRODUCTION.items() if k!='BOOKING_PUBLIC_READ_DATABASE_URL'}),
               'a connection string for another login':(self.file,PRODUCTION|{'BOOKING_PUBLIC_READ_DATABASE_URL':DSN.replace('booking_public_read','x')})}
        for name,(path,environment) in cases.items():
            with self.subTest(name):self.assertIs(public_read.create_public_read(path,environment),public_read.unavailable)
        for name,value in (('a test installation',facts(environment='test')),('no declared read login',installation()|{'environment':'production'})):
            with self.subTest(name):
                self.facts=value
                self.assertIs(public_read.create_public_read(self.file,PRODUCTION),public_read.unavailable)

    def test_a_linked_settings_path_answers_503(self):
        real=self.project.parent/'real';real.mkdir();self.project.rename(real/'client');self.project.symlink_to(real/'client')
        self.assertIs(public_read.create_public_read(self.file,PRODUCTION),public_read.unavailable)
        self.load.assert_not_called()

    def test_settings_that_do_not_load_answer_503(self):
        self.load.side_effect=ValueError('Explicit project settings are required.')
        self.assertIs(public_read.create_public_read(self.file,PRODUCTION),public_read.unavailable)

    def test_a_copy_that_fails_its_check_answers_503(self):
        self.binding.side_effect=ValueError('Development builds are refused.')
        log=io.StringIO()
        with redirect_stderr(log):self.assertIs(public_read.create_public_read(self.file,PRODUCTION),public_read.unavailable)
        self.assertEqual(log.getvalue(),'appointment-system: the public read is unavailable (release): ValueError\n')
        self.load.assert_not_called()


class NativeEntrySQL(PublicReadFixture):
    """The entry against the real function and login, over the target's own socket (no TLS claim)."""

    def native(self,seen):
        socket=self.db.native_socket();real=psycopg.connect
        def connect(**config):
            seen.update(config)
            return real(host=socket,dbname=config['dbname'],user=config['user'])
        stack=patch.object(public_read.psycopg,'connect',side_effect=connect);stack.start();self.addCleanup(stack.stop)
        declared=patch.object(declared_connection,'installation',return_value=facts(READ_TARGET));declared.start();self.addCleanup(declared.stop)
        return public_read.PublicRead('host=localhost dbname=postgres user='+READER+' password=synthetic sslmode=require',READ_TARGET)

    def test_behind_the_maintenance_barrier_it_gives_up_after_its_lock_timeout_and_answers_503(self):
        application=self.native({})
        thread=self.held('SELECT pg_advisory_xact_lock(83124,5);',role='postgres',seconds=6)
        started=time.monotonic();status,headers,_=call(application);waited=time.monotonic()-started
        self.assertEqual((status,headers['Cache-Control']),('503 Service Unavailable','no-store'))
        self.assertGreater(waited,1.5);self.assertLess(waited,5)
        thread.join()
        self.assertEqual(call(application)[0],'200 OK')

    def test_the_entry_sends_exactly_what_the_database_read_answers_and_fails_closed_after_it(self):
        seen={};application=self.native(seen)
        status,headers,body=call(application)
        self.assertEqual((status,headers['Cache-Control']),('200 OK','no-store'))
        self.assertEqual(json.loads(body),self.answer())
        self.assertEqual((seen['sslmode'],seen['sslrootcert'],seen['user']),('verify-full',certifi.where(),READER))
        # A document that is not format 3 answers 503 (P2 H5). Versions 1 and 2 leave the engine with 073 (plan §8),
        # after which no such document can be saved and V's gate tests the refusal. Lane VR's fixture names the
        # version 1 save `forget_to_version_1` (its `forget_format_3` saves the format 3 twin); before VR lands, the
        # older `forget_format_3` saves version 1 itself.
        getattr(self,'forget_to_version_1',self.forget_format_3)()
        status,headers,body=call(application)
        self.assertEqual((status,headers['Cache-Control']),('503 Service Unavailable','no-store'))

    def test_the_openings_address_sends_exactly_what_the_database_answers(self):
        application=self.native({})
        status,headers,body=call(application,path=OPEN)
        self.assertEqual((status,headers['Cache-Control']),('200 OK','no-store'))
        self.assertEqual(json.loads(body),self.db.value('SELECT appointment_system.public_openings();',role=READER))

    def test_the_read_s_own_login_unregistered_answers_503(self):
        # The database refuses the call (the stopped-database case of P2 H5): the entry answers 503 and says nothing.
        application=self.native({})
        self.assertEqual(call(application)[0],'200 OK')
        self.db.sql('DELETE FROM appointment_system.caller_logins WHERE login_role='+literal(READER)+';')
        log=io.StringIO()
        with redirect_stderr(log):status,headers,body=call(application)
        self.assertEqual((status,headers['Cache-Control'],json.loads(body)['code']),
                         ('503 Service Unavailable','no-store','temporarily_unavailable'))
        self.assertTrue(log.getvalue().startswith('appointment-system: the public read is unavailable (read): '))
