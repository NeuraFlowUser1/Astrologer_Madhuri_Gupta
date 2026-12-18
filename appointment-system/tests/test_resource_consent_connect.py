"""The approval page's browser steps (`resource_consent.py`, contract §15.2, §22): `owner-start` and the new
`connect-start` start Google's consent from a one-time link; the callback stages the permission, installs it at once
with the issuing lease's own session when that lease is still alive and fresh, and always returns to the approval
page (`#approved=installed|pending|failed`). Through a stub company database and pretend Google; no session cookie
is read or issued anywhere. The SQL of the same steps is proven in `test_sql_plug_catalogue.py`."""
import sys
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from appointment_system import configuration
from appointment_system.google_oauth import GoogleFailure
from appointment_system.resource_consent import CORRELATION, OwnerAccess, Start, router
from appointment_system.plug_token import PlugRefused
from appointment_system.service_control import ControlError
from .test_owner_operations import WEB, Database, digest, v3_profile

STATE = 'S' * 43
BROWSER = 'B' * 43
SECRET = 'f' * 64
SESSION = 'a' * 64
CSRF = 'b' * 64


class Consent(TestCase):
    def setUp(self):
        bound = patch.object(configuration, '_profile', v3_profile())
        bound.start()
        self.addCleanup(bound.stop)
        self.database = Database()
        self.provider = Mock()
        self.provider.authorization_url.return_value = 'https://accounts.google.com/o/oauth2/v2/auth?synthetic'
        self.grant = SimpleNamespace(subject='google-subject', email='sudha@example.test', scopes={'b', 'a'},
                                     refresh_expires_at=None)
        self.provider.exchange.return_value = SimpleNamespace(grant=self.grant)
        ring = SimpleNamespace(digest=lambda purpose, value: digest(purpose, value.decode()))
        cipher = SimpleNamespace(ring=ring, seal_attempt=Mock(return_value='sealed-attempt'),
                                 open_attempt=Mock(return_value='opened-attempt'), seal=Mock(return_value='sealed-grant'))
        self.resources = SimpleNamespace(cipher=cipher, provider=Mock(return_value=self.provider))
        self.studio = SimpleNamespace(resources=self.resources)
        self.limit, self.wake = Mock(), Mock()
        self.plug = SimpleNamespace(name='wiring')
        self.attempt = str(uuid4())
        self.database.answers.update({
            'owner_resource_link_context': {'resource': 'calendar_sudha', 'client_id': WEB, 'owner_email': 'x'},
            'connect_resource_link_context': {'resource': 'calendar_sudha', 'client_id': WEB, 'owner_email': 'x'},
            'start_owner_resource_consent': {'id': 'saved'}, 'start_connect_resource_consent': {'id': 'saved'},
            'consume_resource_consent': {'id': self.attempt, 'grant_id': str(uuid4()), 'resource': 'calendar_sudha',
                                         'client_id': WEB, 'previous_subject': None, 'delegated': True,
                                         'server_now': '2030-01-10T10:00:00+00:00'},
            'stage_resource_consent': True,
            'plug_attempt_lease': {'sid': 'e1' * 32, 'sub': str(uuid4()), 'role': 'master', 'provider_id': None,
                                   'scope': 'owner', 'session_digest': SESSION},
            'finish_resource_consent': {'code': 'saved', 'resource': 'calendar_sudha'}})
        self.leases = ModuleType('appointment_system.plug_leases')
        self.leases.lease_secrets_for = Mock(return_value=(SESSION, CSRF))
        modules = patch.dict(sys.modules, {'appointment_system.plug_leases': self.leases})
        modules.start()
        self.addCleanup(modules.stop)

    def client(self, **changes):
        options = {'studio': self.studio, 'company_settings': object(), 'company_database': self.database,
                   'limit': self.limit, 'wake': self.wake, 'plug': self.plug} | changes
        app = FastAPI()
        app.include_router(router(options['studio'], options['company_settings'], options['company_database'],
                                  options['limit'], wake=options['wake'], plug=options['plug']))

        @app.exception_handler(ControlError)
        async def control_error(request, error):
            return JSONResponse({'code': error.code}, error.status)
        client = TestClient(app, base_url=configuration.origin(), follow_redirects=False)
        self.addCleanup(client.close)
        return client

    def callback(self, client=None, **query):
        client = client or self.client()
        client.cookies.set(CORRELATION, BROWSER)
        params = {name: value for name, value in ({'state': STATE, 'code': 'google-code'} | query).items() if value is not None}
        return client.get('/api/company/resources/callback', params=params)

    def names(self):
        return [call[0].split('appointment_system.')[1].split('(')[0] for call in self.database.calls]


class Pages(Consent):
    def test_the_approval_page_and_its_script(self):
        client = self.client()
        page = client.get('/company/google-repair')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('CLIENT_NAME', page.text)
        self.assertEqual(page.headers['x-robots-tag'], 'noindex, nofollow')
        script = client.get('/api/company/google-repair.js')
        self.assertEqual((script.status_code, script.headers['content-type'].split(';')[0]), (200, 'text/javascript'))

    def test_no_company_or_studio_resource_route_is_left(self):
        client = self.client()
        for method, path in (('get', '/api/company/resources/status'), ('get', '/api/studio/resources/status'),
                             ('post', '/api/company/resources/owner-link'), ('post', '/api/company/resources/workbook'),
                             ('post', '/api/company/resources/start'), ('post', '/api/studio/resources/start'),
                             ('post', '/api/company/resources/finish'), ('post', '/api/studio/resources/finish'),
                             ('get', '/api/studio/resources/callback')):
            with self.subTest(path=path):
                self.assertEqual(getattr(client, method)(path).status_code, 404)

    def test_the_models_kept_for_other_modules(self):
        self.assertEqual(Start(resource='calendar_sudha').resource, 'calendar_sudha')
        with self.assertRaises(ValueError):
            Start(resource='calendar_nobody')
        with self.assertRaises(ValueError):
            OwnerAccess(operation_id=str(uuid4()), secret='F' * 64)


class Begin(Consent):
    def test_owner_start_and_connect_start_open_google_from_their_own_link(self):
        client = self.client()
        operation = str(uuid4())
        for kind in ('owner', 'connect'):
            with self.subTest(kind=kind):
                answer = client.post('/api/company/resources/' + kind + '-start', json={'operation_id': operation, 'secret': SECRET},
                                     headers={'origin': configuration.origin()})
                self.assertEqual(answer.status_code, 200)
                self.assertEqual(answer.json(), {'authorization_url': 'https://accounts.google.com/o/oauth2/v2/auth?synthetic'})
                self.assertIn(CORRELATION, answer.headers['set-cookie'])
                context, started = self.database.calls[-2:]
                self.assertIn(kind + '_resource_link_context(', context[0])
                self.assertEqual((str(context[1][0]), context[1][1]),
                                 (operation, digest('google-consent:' + kind + '-access', SECRET)))
                self.assertIn('start_' + kind + '_resource_consent(', started[0])
                self.assertEqual(started[1][7], WEB)
        self.assertEqual(self.limit.call_count, 2)
        self.resources.provider.assert_called_with('calendar_sudha', client_id=WEB)

    def test_a_used_expired_or_unknown_link_is_refused(self):
        client = self.client()
        body = {'operation_id': str(uuid4()), 'secret': SECRET}
        headers = {'origin': configuration.origin()}
        self.database.answers['connect_resource_link_context'] = None
        self.assertEqual(client.post('/api/company/resources/connect-start', json=body, headers=headers).json(),
                         {'code': 'google_consent_unavailable'})
        self.database.answers['connect_resource_link_context'] = {'resource': 'calendar_sudha', 'client_id': WEB}
        self.database.answers['start_connect_resource_consent'] = None
        answer = client.post('/api/company/resources/connect-start', json=body, headers=headers)
        self.assertEqual((answer.status_code, answer.json()), (401, {'code': 'google_consent_unavailable'}))

    def test_another_origin_or_content_type_is_refused_before_the_database(self):
        client = self.client()
        body = {'operation_id': str(uuid4()), 'secret': SECRET}
        for headers in ({'origin': 'https://elsewhere.example.test'}, {}):
            answer = client.post('/api/company/resources/connect-start', json=body, headers=headers)
            self.assertEqual((answer.status_code, answer.json()), (403, {'code': 'company_request_rejected'}))
        answer = client.post('/api/company/resources/owner-start', content=b'{"operation_id":"' + body['operation_id'].encode()
                             + b'","secret":"' + SECRET.encode() + b'"}',
                             headers={'origin': configuration.origin(), 'content-type': 'application/x-json'})
        self.assertIn(answer.status_code, (403, 422))
        self.assertEqual(self.database.calls, [])

    def test_without_google_resources_or_the_company_database_nothing_starts(self):
        body = {'operation_id': str(uuid4()), 'secret': SECRET}
        for changes in ({'studio': SimpleNamespace(resources=None)}, {'company_database': None}, {'company_settings': None}):
            with self.subTest(changes=list(changes)):
                answer = self.client(**changes).post('/api/company/resources/connect-start', json=body,
                                                     headers={'origin': configuration.origin()})
                self.assertEqual((answer.status_code, answer.json()), (503, {'code': 'google_resource_setup_required'}))


class Callback(Consent):
    def test_an_answer_in_time_is_installed_at_once_with_the_issuing_lease_s_session(self):
        answer = self.callback()
        self.assertEqual(answer.status_code, 303)
        self.assertEqual(answer.headers['location'], '/company/google-repair#approved=installed')
        self.assertIn(CORRELATION + '=""', answer.headers['set-cookie'])
        self.assertEqual(self.names(), ['consume_resource_consent', 'stage_resource_consent', 'plug_attempt_lease',
                                        'finish_resource_consent'])
        self.assertEqual(self.database.calls[0][1], ('company', digest('google-consent:state', STATE),
                                                     digest('google-consent:browser', BROWSER)))
        self.assertEqual(self.database.calls[2][1], (self.attempt,))
        self.assertEqual(self.database.calls[3][1][:3], ('company', SESSION, CSRF))
        self.assertEqual(str(self.database.calls[3][1][3]), self.attempt)
        self.leases.lease_secrets_for.assert_called_once_with(self.plug, self.database.answers['plug_attempt_lease'])
        self.assertEqual(self.database.calls[1][1][6].obj, ['a', 'b'])
        self.wake.publish.assert_called_once_with()

    def test_an_answer_that_cannot_be_installed_now_waits_for_google_finish(self):
        cases = [('plug_attempt_lease', None), ('finish_resource_consent', {'code': 'consent_changed'}),
                 ('finish_resource_consent', lambda values: (_ for _ in ()).throw(ControlError('company_session_required', 401)))]
        for name, answer in cases:
            with self.subTest(name=name, answer=answer):
                saved = self.database.answers[name]
                self.database.answers[name] = answer
                self.assertEqual(self.callback().headers['location'], '/company/google-repair#approved=pending')
                self.database.answers[name] = saved
        self.leases.lease_secrets_for.side_effect = PlugRefused('lease_ended', 409)  # the ring changed since the link was issued
        self.assertEqual(self.callback().headers['location'], '/company/google-repair#approved=pending')
        self.assertEqual(self.callback(self.client(plug=None)).headers['location'], '/company/google-repair#approved=pending')

    def test_a_refused_or_failed_answer_returns_failed_and_installs_nothing(self):
        self.assertEqual(self.callback(code=None, error='access_denied').headers['location'],
                         '/company/google-repair#approved=failed')
        self.database.answers['stage_resource_consent'] = False
        self.assertEqual(self.callback().headers['location'], '/company/google-repair#approved=failed')
        self.database.answers['stage_resource_consent'] = True
        self.provider.exchange.side_effect = GoogleFailure('google_exchange_failed')
        self.assertEqual(self.callback().headers['location'], '/company/google-repair#approved=failed')
        self.assertNotIn('finish_resource_consent', self.names())

    def test_an_answer_after_the_attempt_stopped_being_current_returns_failed(self):
        self.database.answers['consume_resource_consent'] = {'id': self.attempt, 'expired': True}
        answer = self.callback()
        self.assertEqual((answer.status_code, answer.headers['location']), (303, '/company/google-repair#approved=failed'))
        self.assertIn(CORRELATION + '=""', answer.headers['set-cookie'])
        self.assertEqual(self.names(), ['consume_resource_consent'])
        self.provider.exchange.assert_not_called()

    def test_an_unknown_used_or_malformed_callback_is_refused(self):
        self.database.answers['consume_resource_consent'] = None
        answer = self.callback()
        self.assertEqual((answer.status_code, answer.json()), (401, {'code': 'google_consent_unavailable'}))
        for query in ({'extra': 'x'}, {'error': 'access_denied'}, {'state': 'short'}, {'code': 'x' * 4097}):
            with self.subTest(query=query):
                self.assertEqual(self.callback(**query).status_code, 401)
        client = self.client()
        answer = client.get('/api/company/resources/callback?state=' + STATE + '&state=' + STATE)
        self.assertEqual(answer.status_code, 401)
        answer = client.get('/api/company/resources/callback?state=' + STATE + '&x=' + 'y' * 8200)
        self.assertEqual(answer.status_code, 401)
