"""What is left of the company routes: the worker's publication route, and the approval page's headers.

The owner's sign-in, his account, the company pages and the company data routes are gone (2.0, chunk 01; contract
`docs/room-plug.md` §22); their bodies are the plug's owner-scope actions now (`owner_operations.py`, tested in
`test_owner_operations.py`).
"""
import base64
import hashlib
from unittest import TestCase
from unittest.mock import Mock
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from appointment_system.company_control import ASSETS,PRIVATE_HEADERS,re_full_csrf,router
from appointment_system.configuration import origin
from appointment_system.service_control import ControlError


class CompanyControlBoundaries(TestCase):
    def setUp(self):
        self.publisher = Mock(return_value={'published': True})
        self.worker = Mock(spec=['accepts']); self.worker.accepts.return_value = True
        self.client = self.make_client()
        self.addCleanup(self.client.close)

    def make_client(self, publish=True, worker=True):
        app = FastAPI()
        app.include_router(router(publisher=self.publisher if publish else None, worker_key=self.worker if worker else None))
        @app.exception_handler(ControlError)
        async def control_error(request, error):
            return JSONResponse({'code': error.code, 'message': error.message}, error.status)
        return TestClient(app, base_url=origin())

    def test_internal_publication_requires_exact_worker_authority_and_complete_configuration(self):
        route = '/api/internal/service-control/publish'
        for value in (False, None, 1):
            self.worker.accepts.return_value = value
            self.assertEqual(self.client.post(route, json={}).status_code, 401)
        self.publisher.assert_not_called()
        self.worker.accepts.return_value = True
        with self.make_client(publish=False) as client:
            response = client.post(route, json={})
            self.assertEqual((response.status_code, response.json()['code']), (503, 'publication_configuration'))
        with self.make_client(worker=False) as client:
            self.assertEqual(client.post(route, json={}).status_code, 401)
        self.assertEqual(self.client.post(route, json={'extra': 1}).status_code, 422)
        self.publisher.assert_not_called()
        response = self.client.post(route, json={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['published'])
        self.publisher.assert_called_once()

    def test_no_sign_in_page_asset_or_data_route_is_left(self):
        self.assertEqual([route.path for route in router().routes], ['/api/internal/service-control/publish'])
        for path in ('/company/booking-control', '/api/company/assets/control.css', '/api/company/control/status'):
            self.assertEqual(self.client.get(path).status_code, 404)
        for path in ('/api/company/login', '/api/company/sign-in/start', '/api/company/control/change', '/api/company/logout'):
            self.assertEqual(self.client.post(path, json={}).status_code, 404)
        self.assertEqual(sorted(item.name for item in ASSETS.iterdir()), ['google-repair.html', 'google-repair.js'])

    def test_the_private_headers_allow_exactly_the_approval_page_style(self):
        source = (ASSETS / 'google-repair.html').read_text()
        block = source.split('<style>', 1)[1].split('</style>', 1)[0]
        expected = "'sha256-" + base64.b64encode(hashlib.sha256(block.encode()).digest()).decode() + "'"
        policy = PRIVATE_HEADERS['Content-Security-Policy']
        self.assertIn("style-src " + expected + ";", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("'unsafe-inline'", policy)
        self.assertEqual(source.count('<style>'), 1)
        self.assertNotIn('<link', source)
        self.assertEqual(PRIVATE_HEADERS['Cache-Control'], 'private, no-store')
        self.assertEqual(PRIVATE_HEADERS['X-Robots-Tag'], 'noindex, nofollow')

    def test_the_csrf_shape_is_64_lowercase_hex(self):
        self.assertTrue(re_full_csrf('a' * 64))
        for value in ('A' * 64, 'a' * 63, 'a' * 65, None, 7, 'g' * 64):
            self.assertFalse(re_full_csrf(value))
