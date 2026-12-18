"""AR-1 (session 07 attack, 04's N5 widened): `tools/install/host.py` `routing_checks` misses `vercel.json` forms that
send `/admin`, a package booking address or a protected address (`/api/plug`, `/api/webhooks`) somewhere other than
`api/index.py`.

Plan chunk 07 §6.5 (N5): `routes` entries mentioning `admin` in any form (anchors, groups, `has`/`missing`) are refused;
`_under` strips `$` and groups. Each form below sends one of the package's addresses elsewhere and is still accepted
today; every one must be refused (`PackageError`). The protected prefixes come from the same contract file
(`contracts/surfaces.json` `protected_prefixes`): the plug's signed requests and the payment provider's signed events
must never be rewritten to another host. No account, no network; all invented.
"""
import json
from pathlib import Path
import tempfile
import unittest

from tools.install.host import routing_checks
from tools.install.package import PackageError

ELSEWHERE = 'https://elsewhere.example.com/'
FORMS = {
    # `/admin` (N5's own examples, and their neighbours)
    'routes anchored admin': {'routes': [{'src': '^/admin$', 'dest': ELSEWHERE}]},
    'routes grouped admin': {'routes': [{'src': '/(admin)', 'dest': ELSEWHERE}]},
    'routes alternation admin': {'routes': [{'src': '/(?:admin|team)(/.*)?', 'dest': ELSEWHERE}]},
    'routes optional letters admin': {'routes': [{'src': '/a(dmin)?', 'dest': ELSEWHERE}]},
    'routes character class admin': {'routes': [{'src': '/[a]dmin', 'dest': ELSEWHERE}]},
    'rewrites named group admin': {'rewrites': [{'source': '/:p(admin)', 'destination': ELSEWHERE}]},
    'redirects split admin': {'redirects': [{'source': '/adm:rest*', 'destination': ELSEWHERE}]},
    # a package booking address (`booking_api_prefixes`)
    'routes anchored checkout': {'routes': [{'src': '^/api/checkout$', 'dest': ELSEWHERE}]},
    'routes grouped booking': {'routes': [{'src': '^/api/(booking|checkout)(/.*)?$', 'dest': ELSEWHERE}]},
    'rewrites every api address': {'rewrites': [{'source': '/api/:path*', 'destination': ELSEWHERE + 'api/:path*'}]},
    # a protected address (`protected_prefixes`), not checked at all today
    'rewrites plug': {'rewrites': [{'source': '/api/plug/:path*', 'destination': ELSEWHERE + ':path*'}]},
    'rewrites payment events': {'rewrites': [{'source': '/api/webhooks/:path*', 'destination': ELSEWHERE + ':path*'}]},
}


class RoutingForms(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_every_form_that_sends_a_package_address_elsewhere_is_refused(self):
        accepted = []
        for name, document in FORMS.items():
            (self.root / 'vercel.json').write_text(json.dumps(document))
            try:
                routing_checks(self.root)
            except PackageError:
                continue
            accepted.append(name)
        self.assertEqual(accepted, [], 'forms accepted although they send a package address elsewhere')

    def test_a_conditional_admin_line_is_not_counted_as_forwarding(self):
        # Forwarded only when a header is present: `/admin` without it falls through to the page rewrites.
        forward = [{'source': '/admin', 'destination': '/api/index.py', 'has': [{'type': 'header', 'key': 'x-team'}]},
                   {'source': '/admin/:path*', 'destination': '/api/index.py', 'missing': [{'type': 'query', 'key': 'a'}]}]
        (self.root / 'vercel.json').write_text(json.dumps({'rewrites': forward}))
        try:
            answer = routing_checks(self.root)
        except PackageError:
            return
        self.assertFalse(answer['admin_forwarding'])
