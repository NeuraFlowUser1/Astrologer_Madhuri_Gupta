"""Chunk 04 D2 (RD-74): `/admin`, `/admin/` and `/admin/<anything>` answer one `302` to the room for this website,
`<BOOKING_PLUG_ISSUER>/open/<installation id>`, never cached and sending no referrer; the query string and the rest of
the path are dropped; other methods `405`; booking on or off; while the plug is not configured, an unknown address.
No network: the application is driven in process."""
import unittest

from fastapi.testclient import TestClient

from appointment_system.application import AdminForward, admin_path, create_application
from appointment_system.configuration import installation
from appointment_system.plug_routes import PlugWiring
from appointment_system.secret_configuration import booking_settings
from .test_application import PublicStore, Reader, environment
from . import plug_room

ADDRESSES = ('/admin', '/admin/', '/admin/x/y', '/ADMIN/Bookings', '/admin//deep/../path', '/admin/open/other-website')


def wiring():
    return PlugWiring(plug_room.config(), None, None, None, None, None, None, None, '2.0.0-rc.1', {})


class AdminForwarding(unittest.TestCase):
    def client(self, *, plug, enabled=True):
        app = create_application(PublicStore(), booking_settings(environment()), verified_client_address=lambda request: '127.0.0.1',
                                 projection_reader=Reader(enabled), plug=plug)
        client = TestClient(app, base_url=installation()['origin'])
        self.addCleanup(client.close)
        return client

    def target(self):
        return plug_room.ROOM_ORIGIN + '/open/' + installation()['installation_id']

    def test_one_redirect_to_the_room_for_this_website_booking_on_or_off(self):
        for enabled in (True, False):
            client = self.client(plug=wiring(), enabled=enabled)
            for path in ADDRESSES:
                for method in ('GET', 'HEAD'):
                    with self.subTest(enabled=enabled, path=path, method=method):
                        response = client.request(method, path, follow_redirects=False)
                        self.assertEqual(response.status_code, 302)
                        self.assertEqual(response.headers['location'], self.target())
                        self.assertEqual(response.headers['cache-control'], 'no-store')
                        self.assertEqual(response.headers['referrer-policy'], 'no-referrer')
                        self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
                        self.assertEqual(response.content, b'')

    def test_the_query_and_the_rest_of_the_path_never_reach_the_address(self):
        # The plan's deliberate break: `/admin?x=1` must drop the query (no open redirect).
        client = self.client(plug=wiring())
        for path in ('/admin?x=1', '/admin/?next=https://elsewhere.example.test', '/admin/https:%2F%2Felsewhere.example.test',
                     '/admin?open=' + 'a' * 2000):
            with self.subTest(path=path):
                response = client.get(path, follow_redirects=False)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers['location'], self.target())
                self.assertNotIn('?', response.headers['location'])

    def test_other_methods_are_refused(self):
        client = self.client(plug=wiring())
        for method in ('POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'):
            with self.subTest(method=method):
                response = client.request(method, '/admin/x', follow_redirects=False)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.headers['allow'], 'GET, HEAD')
                self.assertNotIn('location', response.headers)
                self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_without_the_plug_it_is_an_address_the_application_does_not_have(self):
        client = self.client(plug=None)
        unknown = client.get('/never-an-address-here', follow_redirects=False)
        posted = client.post('/never-an-address-here', json={}, headers={'Origin': installation()['origin']})
        for path in ADDRESSES:
            with self.subTest(path=path):
                response = client.get(path, follow_redirects=False)
                self.assertEqual((response.status_code, response.content), (unknown.status_code, unknown.content))
                self.assertNotIn('location', response.headers)
                response = client.post(path, json={}, headers={'Origin': installation()['origin']}, follow_redirects=False)
                self.assertEqual((response.status_code, response.content), (posted.status_code, posted.content))

    def test_only_admin_and_what_is_under_it(self):
        client = self.client(plug=wiring())
        for path in ('/administrator', '/admins', '/api/admin', '/api/admin/x', '/x/admin', '/admin.html'):
            with self.subTest(path=path):
                self.assertNotEqual(client.get(path, follow_redirects=False).status_code, 302)
        self.assertTrue(admin_path('/Admin'))
        self.assertFalse(admin_path('/adminx'))

    def test_other_traffic_passes_through(self):
        seen = []

        async def inner(scope, receive, send):
            seen.append(scope['type'])

        import asyncio
        forward = AdminForward(inner, plug=wiring())
        asyncio.run(forward({'type': 'lifespan'}, None, None))
        asyncio.run(forward({'type': 'http', 'path': '/contact', 'method': 'GET'}, None, None))
        self.assertEqual(seen, ['lifespan', 'http'])
        self.assertIsNone(AdminForward(inner).target)


if __name__ == '__main__':
    unittest.main()
