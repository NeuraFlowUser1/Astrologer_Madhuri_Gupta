"""Request stream boundaries and provider failures never bypass application guards."""
import asyncio
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock,patch
from fastapi.testclient import TestClient
from appointment_system.access import AccessDenied
from appointment_system.application import RequestBoundary,create_application
from appointment_system.availability import IntakeClosed
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.rate_limit import RateLimited
from appointment_system.request_budget import BudgetExpired
from appointment_system.secret_configuration import booking_settings
from appointment_system.service_control import ControlError
from appointment_system.webhook import InvalidWebhook,EventConflict
from .test_application import environment,PublicStore,Reader


class RequestStreamEdges(TestCase):
    def run_boundary(self,scope,packets):
        received=[],[]
        incoming,sent=received;pending=list(packets)
        async def receive():return pending.pop(0)
        async def send(message):sent.append(message)
        async def app(scope,receive,send):
            if scope['type']!='http':incoming.append(scope);return
            incoming.append(await receive());incoming.append(await receive())
            await send({'type':'http.response.start','status':200,'headers':[(b'cache-control',b'public'),(b'content-type',b'application/json')]})
            await send({'type':'http.response.body','body':b'{}'})
        asyncio.run(RequestBoundary(app)(scope,receive,send));return incoming,sent

    def test_stream_chunks_are_joined_once_and_following_disconnect_is_forwarded(self):
        scope={'type':'http','method':'POST','path':'/api/synthetic','headers':[(b'content-type',b'application/json')]}
        incoming,sent=self.run_boundary(scope,[{'type':'http.request','body':b'{','more_body':True},{'type':'http.request','body':b'}','more_body':False},{'type':'http.disconnect'}])
        self.assertEqual(incoming,[{'type':'http.request','body':b'{}','more_body':False},{'type':'http.disconnect'}])
        self.assertEqual([v for k,v in sent[0]['headers'] if k==b'cache-control'],[b'no-store'])
        self.assertIn((b'referrer-policy',b'no-referrer'),sent[0]['headers'])
        incoming,sent=self.run_boundary(scope,[{'type':'http.disconnect'}]);self.assertEqual((incoming,sent),([],[]))

    def test_non_http_lifecycle_is_forwarded_and_json_limits_remain_independent_of_body_chunks(self):
        scope={'type':'lifespan'};incoming,sent=self.run_boundary(scope,[]);self.assertEqual(incoming,[scope]);self.assertEqual(sent,[])
        base={'type':'http','method':'POST','path':'/api/synthetic','headers':[(b'content-type',b'application/json')]}
        for body,status in [(b'x'*16385,413),(b'{"a":1,"a":2}',422)]:
            incoming,sent=self.run_boundary(base,[{'type':'http.request','body':body,'more_body':False}]);self.assertEqual(incoming,[]);self.assertEqual(sent[0]['status'],status)


class LookupAdmission(TestCase):
    def lookup(self,admission):
        scope={'type':'http','method':'POST','path':'/api/booking/details','headers':[(b'content-type',b'application/json')]}
        sent=[]
        async def receive():return {'type':'http.request','body':b'{}','more_body':False}
        async def send(message):sent.append(message)
        async def app(scope,receive,send):
            await receive()
            await send({'type':'http.response.start','status':200,'headers':[]})
            await send({'type':'http.response.body','body':b'{}'})
        asyncio.run(RequestBoundary(app,lookup_admission=admission)(scope,receive,send))
        return sent[0]['status'],dict(sent[0]['headers'])

    def test_a_refused_lookup_never_reaches_the_route_and_stays_private(self):
        def refusing(error):
            def admit(request):raise error
            return admit
        for admission,status in ((refusing(AccessDenied()),403),(refusing(RateLimited(5)),429),(refusing(ControlError('company_state_changed',409)),409),
                                 (refusing(StorageUnavailable()),503),(refusing(BudgetExpired()),503),(refusing(RuntimeError('private')),503),(None,503)):
            with self.subTest(status=status):
                answer,headers=self.lookup(admission)
                self.assertEqual(answer,status);self.assertEqual(headers[b'cache-control'],b'private, no-store')

    def test_an_admitted_lookup_goes_on_and_is_never_indexed(self):
        answer,headers=self.lookup(lambda request:None)
        self.assertEqual(answer,200);self.assertEqual(headers[b'x-robots-tag'],b'noindex, nofollow')


class MyBookingRoutes(TestCase):
    """Chunk 04 B3 (request K-2): the lookup and link routes are the application's and answer privately; they admit
    themselves (booking_lookup.guard), so the details route's admission is not applied to them."""

    def answer(self,path):
        scope={'type':'http','method':'POST','path':path,'headers':[(b'content-type',b'application/json')]}
        sent=[]
        async def receive():return {'type':'http.request','body':b'{}','more_body':False}
        async def send(message):sent.append(message)
        async def app(scope,receive,send):
            await receive()
            await send({'type':'http.response.start','status':200,'headers':[(b'cache-control',b'public'),(b'x-robots-tag',b'all')]})
            await send({'type':'http.response.body','body':b'{}'})
        asyncio.run(RequestBoundary(app,lookup_admission=None)(scope,receive,send))
        return sent[0]['status'],sent[0]['headers']

    def test_the_lookup_and_link_addresses_are_private_and_admit_themselves(self):
        for path in ('/api/booking/link','/api/booking/lookup/start','/api/booking/lookup/resend','/api/booking/lookup/check',
                     '/api/booking/lookup/list'):
            with self.subTest(path=path):
                status,headers=self.answer(path)
                self.assertEqual(status,200)
                self.assertEqual([v for k,v in headers if k==b'cache-control'],[b'private, no-store'])
                self.assertEqual([v for k,v in headers if k==b'x-robots-tag'],[b'noindex, nofollow'])
        for path in ('/api/booking/links','/api/booking/lookup','/api/booking/lookups/start'):
            with self.subTest(path=path):
                status,headers=self.answer(path)
                self.assertEqual([v for k,v in headers if k==b'cache-control'],[b'no-store'])
                self.assertEqual([v for k,v in headers if k==b'x-robots-tag'],[b'all'])

    def test_create_application_adds_them_with_its_keys(self):
        calls=[]
        def record(app,store,settings,verified,**options):calls.append((store,verified,options))
        keys,code_keys,turnstile=object(),object(),object()
        address=lambda r:'127.0.0.1'
        store=PublicStore()
        with patch('appointment_system.booking_lookup.add_my_booking_routes',record):
            create_application(store,booking_settings(environment()),verified_client_address=address,booking_link_keys=keys,
                               phone_code_keys=code_keys,turnstile=turnstile)
        [(given,verified,options)]=calls
        self.assertIs(given,store);self.assertIs(verified,address)
        self.assertIs(options['link_keys'],keys);self.assertIs(options['phone_code_keys'],code_keys)
        self.assertIs(options['turnstile'],turnstile)
        self.assertEqual(sorted(options),['link_keys','message_mode','phone_code_keys','turnstile','wake'])
        # Chunk 04 B3/B5 (request M-4): the message lanes get the same link ring (they make the visitor's `linkKey`).
        lanes=[]
        def worker_routes(app,store,release,**options):lanes.append(options['messages'])
        with patch('appointment_system.recovery_contract.add_routes',worker_routes):
            create_application(store,booking_settings(environment()),verified_client_address=address,booking_link_keys=keys,
                               message_mode=object())
            create_application(store,booking_settings(environment()),verified_client_address=address,booking_link_keys=keys)
        self.assertIs(lanes[0].link_keys,keys);self.assertIsNone(lanes[1])
        app=create_application(PublicStore(),booking_settings(environment()),verified_client_address=address)
        paths={getattr(route,'path',None) for route in app.routes}-{None}
        self.assertLessEqual({'/api/booking/link','/api/booking/lookup/start','/api/booking/lookup/resend','/api/booking/lookup/check',
                              '/api/booking/lookup/list'},paths)


class RouteFailures(TestCase):
    def setUp(self):self.store=PublicStore()

    def client(self):
        app=create_application(self.store,booking_settings(environment()),verified_client_address=lambda r:'127.0.0.1',projection_reader=Reader(True))
        return TestClient(app,base_url=installation()['origin'],raise_server_exceptions=False)

    def test_each_failure_of_a_route_has_one_fixed_answer(self):
        for failure,code in ((BudgetExpired(),'request_pending'),(RuntimeError('private'),'temporarily_unavailable'),(IntakeClosed(),'booking_unavailable')):
            with self.subTest(code=code):
                self.store.public_policy=Mock(side_effect=failure)
                response=self.client().get('/api/booking-policy')
                self.assertEqual((response.status_code,response.json()['code']),(503,code));self.assertNotIn('private',response.text)

    def test_each_failure_of_the_browsing_check_refuses_a_context(self):
        headers={'Origin':installation()['origin']}
        for failure,code in ((StorageUnavailable(),'temporarily_unavailable'),(BudgetExpired(),'request_pending'),
                             (RuntimeError('private'),'temporarily_unavailable'),(IntakeClosed(),'booking_unavailable')):
            with self.subTest(code=code):
                self.store.booking_browsing_open=Mock(side_effect=failure)
                response=self.client().post('/api/checkout-context',json={},headers=headers)
                self.assertEqual((response.status_code,response.json()['code']),(503,code));self.assertNotIn('private',response.text)
                self.assertNotIn('set-cookie',response.headers)
        self.assertEqual(self.store.contexts,{})

    def test_a_lookup_body_that_fails_validation_names_only_its_known_fields(self):
        self.store.consume_booking_lookup_limits=lambda digest,epoch:{'allowed':True}
        response=self.client().post('/api/booking/details',json={'full_name':1,'unknown':'private'},headers={'Origin':installation()['origin']})
        self.assertEqual((response.status_code,response.json()['code']),(422,'invalid_request'))
        self.assertIn('full_name',response.json()['fields']);self.assertNotIn('private',response.text)

    def test_provider_events_without_their_account_are_unavailable(self):
        client=self.client()
        for path in ('/api/webhooks/razorpay','/api/webhooks/resend'):
            self.assertEqual(client.post(path,json={}).status_code,503,path)

    def test_the_old_staff_pages_and_addresses_are_gone(self):
        # Contract §22: the client pages answer as an address this app lacks, like every old staff data address
        # (with or without the room's address: a client website never points to the room; test_plug_removed_addresses).
        client=self.client();unknown=client.get('/api/plug-unknown')
        for path in ('/studio','/studio/calendar','/enquiries-studio','/api/studio/anything','/api/enquiry-studio/anything',
                     '/api/provider/calendar/list','/api/company/support/status'):
            response=client.get(path)
            self.assertEqual((response.status_code,response.content),(unknown.status_code,unknown.content),path)
            self.assertEqual(response.status_code,404,path)


class ApplicationEdges(TestCase):
    def setUp(self):self.settings=booking_settings(environment());self.store=PublicStore()

    def test_insecure_settings_and_missing_trusted_address_resolver_never_create_an_application(self):
        for value in ('http://example.test','https://user@example.test','https://example.test/path','https://example.test?query','https://example.test#fragment'):
            with self.assertRaises(ValueError):replace(self.settings,origin=value)
        for changes in ({'receipt_key':None},{'context_key':None},{'risk_key':None}):
            with self.assertRaises(ValueError):replace(self.settings,**changes)
        with self.assertRaises(ValueError):create_application(self.store,self.settings,verified_client_address=None)

    def test_invalid_and_conflicting_provider_notifications_return_fixed_safe_results(self):
        mail=Mock();wake=Mock()
        app=create_application(self.store,self.settings,verified_client_address=lambda r:'127.0.0.1',projection_reader=Reader(True),webhook_account=object(),email_webhook=mail,wake_publisher=wake)
        with TestClient(app,base_url=installation()['origin']) as client:
            for failure,status,code in [(InvalidWebhook(),400,'invalid_event'),(EventConflict(),409,'event_conflict')]:
                mail.receive.side_effect=failure
                response=client.post('/api/webhooks/resend',json={});self.assertEqual(response.status_code,status);self.assertEqual(response.json(),{'code':code})
                with patch('appointment_system.application.accept_webhook',side_effect=failure):
                    response=client.post('/api/webhooks/razorpay',json={});self.assertEqual(response.status_code,status);self.assertEqual(response.json(),{'code':code})
            mail.receive.side_effect=None;mail.receive.return_value={'received':True}
            self.assertEqual(client.post('/api/webhooks/resend',json={}).json(),{'received':True})
            self.assertEqual(mail.receive.call_args.kwargs['on_saved'],wake.publish)

    def test_stale_or_invalid_context_gets_a_new_epoch_bound_cookie_and_closed_schedule_refuses_creation(self):
        app=create_application(self.store,self.settings,verified_client_address=lambda r:'127.0.0.1',projection_reader=Reader(True))
        with TestClient(app,base_url=installation()['origin']) as client:
            headers={'Origin':installation()['origin']}
            client.cookies.set('__Host-appointment-checkout','invalid',domain='practice.example.test',path='/')
            response=client.post('/api/checkout-context',json={},headers=headers);self.assertEqual(response.status_code,200)
            saved=next(iter(self.store.contexts.values()));saved['activation_epoch']='different-activation'
            response=client.post('/api/checkout-context',json={},headers=headers);self.assertEqual(response.status_code,200);self.assertEqual(len(self.store.contexts),2)
            for closed in (False,None,'true',1,{'schedule_browsing_open':True}):
                with self.subTest(closed=closed):
                    self.store.booking_browsing_open=lambda closed=closed:closed
                    response=client.post('/api/checkout-context',json={},headers=headers)
                    self.assertEqual((response.status_code,response.json()['code']),(503,'booking_unavailable'))
            self.assertEqual(len(self.store.contexts),2)
