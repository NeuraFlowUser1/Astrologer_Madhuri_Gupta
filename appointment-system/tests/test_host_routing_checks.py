"""Chunk 04 D1 and D2: `tools/install/host.py` checks the website's `vercel.json`. `/admin` and `/admin/:path*` go to
`api/index.py` (the booking application answers the one redirect to the room); nothing sends them, or a package
`/api` booking address, anywhere else. The page addresses are the website's own. No account, no network."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from unittest.mock import patch

from tools.install import host
from tools.install.host import ADMIN_ROUTES, prepare, routing_checks
from tools.install.package import PackageError
from . import test_contained_host as contained

RELEASE = Path(__file__).resolve().parents[1]
FORWARD = [{'source': '/admin', 'destination': '/api/index.py'}, {'source': '/admin/:path*', 'destination': '/api/index.py'}]


class RoutingChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def check(self, document):
        (self.root / 'vercel.json').write_text(json.dumps(document) if not isinstance(document, str) else document)
        return routing_checks(self.root)

    def test_no_file_means_no_forwarding_yet(self):
        self.assertEqual(ADMIN_ROUTES, ('/admin', '/admin/:path*'))
        self.assertEqual(routing_checks(self.root), {'admin_forwarding': False, 'google_repair_forwarding': False})

    def test_both_lines_before_any_catch_all_forward_admin(self):
        others = [{'source': '/api/:path*', 'destination': '/api/index.py'}, {'source': '/(.*)', 'destination': '/index.html'}]
        self.assertEqual(self.check({'rewrites': FORWARD + others}), {'admin_forwarding': True, 'google_repair_forwarding': False})
        self.assertEqual(self.check({'rewrites': [FORWARD[0]]}), {'admin_forwarding': False, 'google_repair_forwarding': False})
        self.assertEqual(self.check({'rewrites': [others[1]] + FORWARD}), {'admin_forwarding': False, 'google_repair_forwarding': False})
        self.assertEqual(self.check({'rewrites': [{'source': '/:path*', 'destination': '/index.html'}] + FORWARD}),
                         {'admin_forwarding': False, 'google_repair_forwarding': False})
        self.assertEqual(self.check({'routes': [{'src': '^/admin', 'dest': '/api/index.py'}], 'rewrites': FORWARD}),
                         {'admin_forwarding': True, 'google_repair_forwarding': False})

    def test_the_page_addresses_belong_to_the_website(self):
        pages = [{'source': '/book', 'destination': '/book/index.html'}, {'source': '/my-booking/:path*', 'destination': '/my.html'},
                 {'source': '/booking', 'destination': '/somewhere-else'}]
        self.assertEqual(self.check({'rewrites': pages, 'redirects': [{'source': '/booking-help', 'destination': '/help'}]}),
                         {'admin_forwarding': False, 'google_repair_forwarding': False})

    def test_admin_or_a_booking_address_sent_elsewhere_is_refused(self):
        cases = [
            ({'rewrites': [{'source': '/admin', 'destination': '/admin.html'}]}, '/admin'),
            ({'rewrites': [{'source': '/ADMIN/:path*', 'destination': '/api/other.py'}]}, '/admin'),
            ({'redirects': [{'source': '/admin', 'destination': '/api/index.py'}]}, '/admin'),
            ({'redirects': [{'source': '/admin/(.*)', 'destination': 'https://room.example.test/open'}]}, '/admin'),
            ({'routes': [{'src': '^/admin(.*)', 'dest': '/index.html'}]}, '/admin'),
            ({'rewrites': [{'source': '/api/checkout/:path*', 'destination': '/api/other.py'}]}, 'booking addresses'),
            ({'redirects': [{'source': '/api/phone-code', 'destination': '/api/index.py'}]}, 'booking addresses'),
            ({'rewrites': [{'source': '/assets/appointment-system/:file', 'destination': '/x.js'}]}, 'booking addresses'),
        ]
        for document, message in cases:
            with self.subTest(document=document), self.assertRaisesRegex(PackageError, message):
                self.check(document)

    def test_an_unreadable_file_is_refused(self):
        for document in ('not json', '[]', {'rewrites': {}}, {'rewrites': ['/admin']}, {'routes': 'x'}):
            with self.subTest(document=document), self.assertRaisesRegex(PackageError, 'not readable JSON'):
                self.check(document)
        self.assertEqual(self.check({'rewrites': [{'destination': '/x'}]}), {'admin_forwarding': False, 'google_repair_forwarding': False})
        broken = self.root / 'surfaces.json'
        broken.write_text('{}')
        with patch.object(host, 'CONTRACT', broken), self.assertRaisesRegex(PackageError, 'not readable JSON'):
            self.check({})
        (self.root / 'vercel.json').unlink()
        (self.root / 'vercel.json').symlink_to(broken)
        with self.assertRaisesRegex(PackageError, 'links are forbidden'):
            routing_checks(self.root)


class GoogleRepairRoute(unittest.TestCase):
    """2.0.0-rc.2 (RD-177): the calendar-approval page the websites keep as its own line is reported beside `/admin`,
    and a rule that sends it anywhere but the application, or redirects it, is refused."""
    REPAIR = {'source': '/company/google-repair', 'destination': '/api/index.py'}
    setUp = RoutingChecks.setUp
    check = RoutingChecks.check

    def test_the_route_is_the_application_s_own_approval_page(self):
        from appointment_system.resource_consent import APPROVAL_PAGE
        self.assertEqual(host.GOOGLE_REPAIR, APPROVAL_PAGE)

    def test_the_kept_line_before_any_catch_all_is_reported(self):
        pages = [{'source': '/(.*)', 'destination': '/index.html'}]
        self.assertEqual(self.check({'rewrites': FORWARD + [self.REPAIR] + pages}),
                         {'admin_forwarding': True, 'google_repair_forwarding': True})
        self.assertEqual(self.check({'rewrites': [self.REPAIR]}), {'admin_forwarding': False, 'google_repair_forwarding': True})
        # A wider line that reaches it is forwarding too; a catch-all or a condition first is not.
        wider = {'source': '/company/:path*', 'destination': '/api/index.py'}
        self.assertEqual(self.check({'rewrites': [wider]}), {'admin_forwarding': False, 'google_repair_forwarding': True})
        self.assertEqual(self.check({'rewrites': pages + [self.REPAIR]}),
                         {'admin_forwarding': False, 'google_repair_forwarding': False})
        conditional = dict(self.REPAIR, has=[{'type': 'header', 'key': 'x-team'}])
        self.assertEqual(self.check({'rewrites': [conditional]}), {'admin_forwarding': False, 'google_repair_forwarding': False})
        self.assertEqual(self.check({'routes': [{'src': '^/company/google-repair$', 'dest': '/api/index.py'}]}),
                         {'admin_forwarding': False, 'google_repair_forwarding': True})
        other = {'source': '/company/other', 'destination': '/api/index.py'}
        self.assertEqual(self.check({'rewrites': [other]}), {'admin_forwarding': False, 'google_repair_forwarding': False})

    def test_the_approval_page_sent_elsewhere_or_redirected_is_refused(self):
        cases = [
            {'rewrites': [{'source': '/company/google-repair', 'destination': '/repair.html'}]},
            {'rewrites': [{'source': '/COMPANY/Google-Repair', 'destination': '/api/other.py'}]},
            {'redirects': [{'source': '/company/google-repair', 'destination': '/api/index.py'}]},
            {'redirects': [{'source': '/company/google-:rest', 'destination': 'https://elsewhere.example.com/'}]},
            {'routes': [{'src': '^/company/google-repair$', 'dest': '/index.html'}]},
            {'rewrites': [{'source': '/company/google-repair/:path*', 'destination': '/repair.html'}]},
        ]
        for document in cases:
            with self.subTest(document=document), self.assertRaisesRegex(PackageError, 'Send /company/google-repair'):
                self.check(document)


class PrepareReportsIt(unittest.TestCase):
    setUp = contained.ContainedHost.setUp

    def test_prepare_reports_the_forwarding_and_refuses_a_wrong_line_before_writing(self):
        (self.project / 'vercel.json').write_text(json.dumps({'rewrites': FORWARD}))
        self.assertTrue(prepare(self.project, expected_root=self.project)['admin_forwarding'])
        shutil.rmtree(self.project / 'api')
        (self.project / 'vercel.json').write_text(json.dumps({'rewrites': FORWARD + [GoogleRepairRoute.REPAIR]}))
        answer = prepare(self.project, expected_root=self.project)
        self.assertEqual((answer['admin_forwarding'], answer['google_repair_forwarding']), (True, True))
        shutil.rmtree(self.project / 'api')
        (self.project / 'vercel.json').write_text(json.dumps({'redirects': [{'source': '/admin', 'destination': '/x'}]}))
        with self.assertRaises(PackageError):
            prepare(self.project, expected_root=self.project)
        self.assertFalse((self.project / 'api').exists())


if __name__ == '__main__':
    unittest.main()
