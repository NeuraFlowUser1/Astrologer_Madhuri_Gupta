"""What the website no longer has (contract `docs/room-plug.md` §22; plan §19.3), at the application itself.

The pages clients used and every other old company page and staff data address answer as an address the application
lacks, whether or not the room's address is set (the security review's M4: a client website never names the room); the Google
approval page and its steps remain and carry no company words; `/api/plug/*` is the plug or, unconfigured, an unknown
address; and the configuration evidence says whether the plug is configured, never a value.
"""
import unittest
from uuid import uuid4
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from appointment_system import application as application_module
from appointment_system.application import create_application
from appointment_system.company_control import ASSETS,PRIVATE_HEADERS
from appointment_system.configuration import installation
from appointment_system.configuration_evidence import add_configuration_route
from appointment_system.plug_routes import PlugWiring,UNKNOWN_PATH
from appointment_system.secret_configuration import booking_settings
from appointment_system.surfaces import classify
from .test_application import PublicStore,Reader,environment
from . import plug_room

ROOM='https://room.example.test'
ENGINE=Path(application_module.__file__).parent
CLIENT_PAGES=('/studio','/studio/calendar','/enquiries-studio')
# Every old page and staff data address (plan §13), by its own former route.
GONE=('/company/booking-control','/company/booking-support','/api/company/login','/api/company/sign-in/start',
    '/api/company/login/second-step','/api/company/set-up/open','/api/company/recover/check','/api/company/reauthenticate',
    '/api/company/account','/api/company/account/sessions','/api/company/logout','/api/company/sign-out',
    '/api/company/control/status','/api/company/control/change','/api/company/control/incidents','/api/company/settings',
    '/api/company/records/status','/api/company/records/recheck','/api/company/providers/asha/profile',
    '/api/company/providers/asha/sign-in','/api/company/providers/asha/sign-in/invite','/api/company/assets/control.css',
    '/api/company/assets/control.js','/api/company/assets/command-journal.js','/api/company/support.js',
    '/api/company/support/status','/api/company/support/lookup','/api/company/support/cancel','/api/company/staff-actions.js',
    '/api/company/resources/status','/api/company/resources/owner-link','/api/company/resources/start',
    '/api/company/resources/finish','/api/company/resources/workbook',
    '/api/provider/sign-in/password','/api/provider/code/start','/api/provider/calendar/list','/api/provider/bookings/move',
    '/api/provider/time-context','/api/studio/status','/api/studio/interface.js','/api/studio/sign-in/start',
    '/api/studio/sign-in/callback','/api/studio/calendar/list','/api/studio/calendar/close','/api/studio/appointments/cancel',
    '/api/studio/appointments/support','/api/studio/inbox/list','/api/studio/resources/status','/api/studio/resources/start',
    '/api/studio/resources/callback','/api/studio/workbook/prepare','/api/studio/logout','/api/studio/staff-actions.js',
    '/api/enquiry-studio/status','/api/enquiry-studio/inbox/list','/api/enquiry-studio/interface.js',
    '/api/enquiry-studio/sign-in/start','/api/enquiry-studio/staff-actions.js')
COMPANY_WORDS=('Company','company controls','Company support','support','record copy','Owner dashboard',
    'Owner enquiries','sign-in','sign in','Sign in','booking-control','booking-support','/studio','enquiries-studio')


def wiring():
    """A configured plug: the route exists (its handlers are not reached by these tests)."""
    return PlugWiring(plug_room.config(),None,None,None,None,None,None,None,'2.0.0-rc.1',{})


class RemovedAddresses(unittest.TestCase):
    def client(self,**options):
        app=create_application(PublicStore(),booking_settings(environment()),verified_client_address=lambda request:'127.0.0.1',
            projection_reader=Reader(True),**options)
        client=TestClient(app,base_url=installation()['origin']);self.addCleanup(client.close)
        return client

    def unknown(self,client,method='GET'):
        if method=='POST':return client.post(UNKNOWN_PATH,json={},headers={'Origin':installation()['origin']})
        return client.get('/plug-unknown-page')

    def test_the_client_pages_answer_as_unknown_and_never_name_the_room(self):
        # Security review M4: no redirect to the room from a client website, whatever the hosting values say.
        client=self.client();reference=self.unknown(client)
        for path in CLIENT_PAGES:
            for method in ('GET','HEAD','POST','PUT','DELETE','OPTIONS'):
                response=client.request(method,path+'?connection=signed-in',follow_redirects=False)
                expected=client.request(method,'/plug-unknown-page?connection=signed-in',follow_redirects=False)
                self.assertEqual((response.status_code,response.content),(expected.status_code,expected.content),(method,path))
                self.assertNotIn('location',response.headers);self.assertNotIn('room',response.text)
            self.assertEqual(client.get(path).status_code,404)
        self.assertEqual(reference.status_code,404)

    def test_the_application_takes_no_room_address(self):
        import inspect
        self.assertNotIn('plug_issuer',inspect.signature(create_application).parameters)
        for name in ('application.py','hosting.py','surfaces.py'):
            self.assertNotIn('BOOKING_PLUG_ISSUER',(ENGINE/name).read_text(),name)

    def test_the_release_name_comes_from_this_copy_s_manifest(self):
        from unittest.mock import patch
        from appointment_system.hosting import release_name
        self.assertRegex(release_name(),r'^2\.0\.0-')
        with patch('json.loads',side_effect=ValueError('broken')):self.assertEqual(release_name(),'')
        with patch('json.loads',return_value={'release':7}):self.assertEqual(release_name(),'')

    def test_the_google_services_drop_resources_sharing_key_material(self):
        from appointment_system.studio import StudioServices
        from appointment_system.serialization import canonical
        from .test_application import protection
        env={'BOOKING_GOOGLE_CLIENT_ID':'123456789012-synthetic.apps.googleusercontent.com',
             'BOOKING_GOOGLE_CLIENT_SECRET':'GOCSPX-'+'synthetic-test-secret',
             'BOOKING_GOOGLE_TOKEN_KEYS':canonical(protection('google-grant',31)),
             'BOOKING_GOOGLE_RESOURCE_KEYS':canonical(protection('google-resource-grant',31))}
        self.assertIsNone(StudioServices.from_environment(env).resources)
        import json
        from .test_google_resources import spec
        env['BOOKING_GOOGLE_RESOURCES']=json.dumps(spec())
        self.assertIsNone(StudioServices.from_environment(env).resources)
        env['BOOKING_GOOGLE_RESOURCE_KEYS']=canonical(protection('google-resource-grant',33))
        self.assertIsNotNone(StudioServices.from_environment(env).resources)
        with self.assertRaises(ValueError):StudioServices.from_environment({})

    def test_every_old_page_and_staff_data_address_answers_as_unknown(self):
        for options in ({},):
            client=self.client(**options);reference=self.unknown(client);posted=self.unknown(client,'POST')
            for path in GONE:
                response=client.get(path,follow_redirects=False)
                self.assertEqual((response.status_code,response.content),(reference.status_code,reference.content),path)
                response=client.post(path,json={},follow_redirects=False,headers={'Origin':installation()['origin']})
                self.assertEqual((response.status_code,response.content),(posted.status_code,posted.content),path)
                self.assertIn(response.status_code,(404,405),path)

    def test_no_route_of_the_application_is_an_old_address(self):
        app=self.client().app
        paths={getattr(route,'path',None) for route in app.routes}-{None}
        for path in paths:
            self.assertNotIn(path,CLIENT_PAGES)
            self.assertFalse(path.startswith(('/api/provider','/api/studio','/api/enquiry-studio')),path)
            if path.startswith(('/company','/api/company')):
                self.assertIn(path,('/company/google-repair','/api/company/google-repair.js','/api/company/resources/owner-start',
                    '/api/company/resources/connect-start','/api/company/resources/callback'),path)

    def test_the_approval_page_works_and_carries_no_company_words(self):
        client=self.client()
        page=client.get('/company/google-repair');self.assertEqual(page.status_code,200)
        # The application's boundary keeps every private header and narrows the cache rule to plain `no-store`.
        for name,value in PRIVATE_HEADERS.items():
            if name!='Cache-Control':self.assertEqual(page.headers[name],value,name)
        self.assertEqual(page.headers['cache-control'],'no-store')
        for word in COMPANY_WORDS:self.assertNotIn(word,page.text,word)
        self.assertNotIn('<a ',page.text);self.assertNotIn('<form',page.text);self.assertNotIn('<link',page.text)
        self.assertNotIn('CLIENT_NAME',page.text)
        script=client.get('/api/company/google-repair.js');self.assertEqual(script.status_code,200)
        self.assertEqual(script.headers['content-type'].split(';')[0],'text/javascript')
        for word in ('X-Company-CSRF','control/status','owner-link','Company','support'):self.assertNotIn(word,script.text,word)
        for words in ('Approve this permission with the named Google account. The link works once and expires after ten minutes.',
                      'Your approval was received. You can close this page.','The approval was not saved. Please ask for a new link.'):
            self.assertIn(words,script.text)
        self.assertEqual(sorted(path.name for path in ASSETS.iterdir()),['google-repair.html','google-repair.js'])

    def test_the_plug_answers_as_an_unknown_address_until_it_is_configured(self):
        client=self.client();reference=client.post(UNKNOWN_PATH,json={})
        for path in ('/api/plug/v1/plug.hello','/api/plug/v1/fees.save','/api/plug/anything'):
            response=client.post(path,json={})
            self.assertEqual((response.status_code,response.content),(reference.status_code,reference.content),path)
            same=lambda headers:{name:value for name,value in headers.items() if name!='x-booking-reference'}
            self.assertEqual(same(response.headers),same(reference.headers),path)
        configured=self.client(plug=wiring())
        response=configured.post('/api/plug/v1/plug.hello',content=b'{}',headers={'Content-Type':'application/json'})
        self.assertEqual((response.status_code,response.json()),(401,{'code':'plug_refused'}))
        self.assertEqual(response.headers['cache-control'],'private, no-store')
        self.assertEqual(response.headers['x-robots-tag'],'noindex, nofollow')

    def test_the_plug_and_the_approval_page_are_private_addresses_and_the_old_ones_are_not_booking(self):
        for path in ('/api/plug/v1/plug.hello','/company/google-repair','/api/company/resources/callback'):
            self.assertEqual(classify(path),'private',path)
        for path in ('/studio','/api/studio/status','/enquiries-studio','/api/provider/time-context'):
            self.assertNotIn(classify(path),('booking','private'),path)

    def test_no_engine_file_names_the_removed_modules_or_cookies(self):
        removed=('company_auth','second_step','passwords','provider_auth','provider_portal','company_support','staff_browser',
                 'studio_assets','SESSION_COOKIE','BOOKING_STAFF_SESSION_KEYS','BOOKING_COMPANY_SECOND_STEP_KEYS',
                 'BOOKING_PROVIDER_CODE_DIGEST_KEYS','argon2')
        for path in ENGINE.glob('*.py'):
            text=path.read_text()
            for name in removed:self.assertNotIn(name,text,(path.name,name))


class PlugEvidence(unittest.TestCase):
    COMPONENTS={name:False for name in ('worker_connection','company_connection','studio',
        'google_resources','contact_protection','email_sender','email_webhook','payment_accounts','payment_webhook',
        'projection_reader','recovery_contract','wake_publisher')}

    def answer(self,plug):
        class Key:
            def accepts(self,headers):return True
        app=FastAPI();add_configuration_route(app,Key(),self.COMPONENTS,'a'*64,plug=plug)
        return TestClient(app).post('/api/internal/recovery/configuration',json={}).json()

    def test_the_evidence_says_configured_and_how_many_keys_never_a_value(self):
        self.assertNotIn('plug',self.answer(None))
        self.assertEqual(self.answer({'configured':False,'keys':0})['plug'],{'configured':False,'keys':0})
        self.assertEqual(self.answer({'configured':True,'keys':2})['plug'],{'configured':True,'keys':2})
        for value in ({'configured':True,'keys':0},{'configured':False,'keys':1},{'configured':True,'keys':3},
                      {'configured':True,'keys':True},{'configured':1,'keys':1},{'configured':True},
                      {'configured':True,'keys':1,'issuer':ROOM},[],'configured'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                add_configuration_route(FastAPI(),None,self.COMPONENTS,'a'*64,plug=value)
        self.assertNotIn('sign_in',self.answer({'configured':True,'keys':1}))


class RemovedMessages(unittest.TestCase):
    """Her account and sign-in code messages are gone (058's, removed with her sign-in): only the visitor's code SMS
    carries values, only the team's notices go by email, and an old account row is failed, never sent."""
    def job(self,**changes):
        return {'channel':'sms','recipient':'visitor','language':'en','subject':'code','values_ciphertext':'sealed',
                'event_key':'challenge:x:1','snapshot':{}}|changes

    def test_only_the_team_goes_by_email_and_the_team_only_by_email(self):
        from appointment_system.message_delivery import _Closed,_checked
        _checked(self.job(channel='email',recipient='team',subject='team'),'messages')
        _checked(self.job(channel='whatsapp',recipient='her',subject='booking'),'messages')
        _checked(self.job(),'verification_sms')
        for job,lane in ((self.job(channel='email',recipient='her',subject='account',kind='invite'),'messages'),
                         (self.job(channel='email',recipient='visitor'),'messages'),(self.job(channel='sms',recipient='team'),'messages'),
                         (self.job(channel='whatsapp',recipient='team'),'messages'),(self.job(language='fr'),'messages'),
                         (self.job(recipient='someone'),'messages'),(self.job(channel='email'),'verification_sms'),
                         (self.job(values_ciphertext=None),'verification_sms')):
            with self.subTest(job=job,lane=lane),self.assertRaises(_Closed) as closed:_checked(job,lane)
            self.assertEqual(closed.exception.outcome,'failed')

    def test_only_the_visitor_code_sms_opens_values_and_an_old_account_row_is_failed(self):
        from unittest.mock import patch
        from appointment_system.message_delivery import MessageLanes,_Closed,_values
        lanes=MessageLanes(mode=object(),code_keys=object())
        self.assertIsNone(_values(lanes,self.job(values_ciphertext=None)))
        self.assertIsNone(_values(lanes,self.job(channel='whatsapp',subject='booking')))
        for job in (self.job(subject='account'),self.job(subject='account',channel='whatsapp'),self.job(subject='account',channel='email')):
            with self.subTest(job=job),self.assertRaises(_Closed) as closed:_values(lanes,job)
            self.assertEqual((closed.exception.outcome,closed.exception.error),('failed','message_values_invalid'))
        with patch('appointment_system.phone_code.open_values',return_value={'code':'123456'}) as opened:
            self.assertEqual(_values(lanes,self.job()),{'code':'123456'});opened.assert_called_once()
        for answer in (ValueError('x'),['not','a','dict']):
            with patch('appointment_system.phone_code.open_values',side_effect=answer if isinstance(answer,Exception) else None,
                       return_value=None if isinstance(answer,Exception) else answer),self.assertRaises(_Closed) as closed:
                _values(lanes,self.job())
            self.assertEqual(closed.exception.error,'message_values_invalid')
        # A provider sign-in code SMS of 058 cannot be opened as the visitor's code: it is failed, never sent.
        with self.assertRaises(_Closed) as closed:
            _values(lanes,self.job(event_key='provider-challenge:00000000-0000-4000-8000-000000000000:1'))
        self.assertEqual(closed.exception.error,'message_values_invalid')
        with self.assertRaises(_Closed) as closed:_values(MessageLanes(mode=object()),self.job())
        self.assertEqual(closed.exception.error,'message_values_unavailable')

    def test_every_team_row_needs_its_pack_revision(self):
        # RD-48: the plug's key-change alert, the one team row once made without a message pack, is gone; every team
        # row (whatever its kind) now needs its pack, and a row without one is not sent.
        from types import SimpleNamespace
        from unittest.mock import patch
        from appointment_system import message_delivery
        mode=SimpleNamespace(email=lambda destination:SimpleNamespace(to=destination,redirected=False))
        lanes=message_delivery.MessageLanes(mode=mode)
        row={'id':str(uuid4()),'subject':'team','channel':'email','language':'en','pack_revision':None,'state':'-',
             'template_keys':['x'],'snapshot':{},'recipient':'team','destination':'agency@example.test'}
        for kind in ('bookingFailed','plugAlert'):
            with self.subTest(kind=kind),patch.object(message_delivery,'_send_email') as sent:
                outcome=message_delivery._deliver(SimpleNamespace(message_pack_at=lambda revision:None),'messages',
                                                  lanes,row|{'kind':kind})
                self.assertEqual(outcome[:3],('not_sent',None,'message_pack_missing'));sent.assert_not_called()


if __name__=='__main__':unittest.main()
