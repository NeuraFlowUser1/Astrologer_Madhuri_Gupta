"""Session 07 (security review 04 N5 and the outsider's L-2; RD-143): `tools/install/host.py` `routing_checks` reads each
`vercel.json` source as Vercel reads it, so `/admin`, a package booking address and a protected address (`/api/plug`,
`/api/webhooks`, from the same contract file) are never sent anywhere but `api/index.py`, in any spelling. One test per
form the outsider listed; then the forms that stay the website's own (its page addresses and its catch-all fall-backs),
the conditional `/admin` lines, and the pattern reader's own edges. No account, no network; all invented.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.install import host
from tools.install.host import routing_checks
from tools.install.package import PackageError

ELSEWHERE = 'https://elsewhere.example.com/'
FORWARD = [{'source': '/admin', 'destination': '/api/index.py'}, {'source': '/admin/:path*', 'destination': '/api/index.py'}]
ADMIN, BOOKING, PROTECTED = 'Send /admin', 'booking addresses', 'protected addresses'
# The outsider's twelve forms (E7 `attack-booking.md` L-2), each with the refusal it gets.
FORMS = {
    'routes_anchored_admin': ({'routes': [{'src': '^/admin$', 'dest': ELSEWHERE}]}, ADMIN),
    'routes_grouped_admin': ({'routes': [{'src': '/(admin)', 'dest': ELSEWHERE}]}, ADMIN),
    'routes_alternation_admin': ({'routes': [{'src': '/(?:admin|team)(/.*)?', 'dest': ELSEWHERE}]}, ADMIN),
    'routes_optional_letters_admin': ({'routes': [{'src': '/a(dmin)?', 'dest': ELSEWHERE}]}, ADMIN),
    'routes_character_class_admin': ({'routes': [{'src': '/[a]dmin', 'dest': ELSEWHERE}]}, ADMIN),
    'rewrites_named_group_admin': ({'rewrites': [{'source': '/:p(admin)', 'destination': ELSEWHERE}]}, ADMIN),
    'redirects_split_admin': ({'redirects': [{'source': '/adm:rest*', 'destination': ELSEWHERE}]}, ADMIN),
    'routes_anchored_checkout': ({'routes': [{'src': '^/api/checkout$', 'dest': ELSEWHERE}]}, BOOKING),
    'routes_grouped_booking': ({'routes': [{'src': '^/api/(booking|checkout)(/.*)?$', 'dest': ELSEWHERE}]}, BOOKING),
    'rewrites_every_api_address': ({'rewrites': [{'source': '/api/:path*', 'destination': ELSEWHERE + 'api/:path*'}]}, BOOKING),
    'rewrites_plug': ({'rewrites': [{'source': '/api/plug/:path*', 'destination': ELSEWHERE + ':path*'}]}, PROTECTED),
    'rewrites_payment_events': ({'rewrites': [{'source': '/api/webhooks/:path*', 'destination': ELSEWHERE + ':path*'}]},
                                PROTECTED),
}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def check(self, document):
        (self.root / 'vercel.json').write_text(json.dumps(document))
        return routing_checks(self.root)


class OutsiderForms(Fixture):
    """One test per form; each is refused with the words of the address it reaches."""


def _form_test(document, words):
    def test(self):
        with self.assertRaisesRegex(PackageError, words):
            self.check(document)
    return test


for _name, (_document, _words) in FORMS.items():
    setattr(OutsiderForms, 'test_' + _name + '_is_refused', _form_test(_document, _words))


class StaysTheWebsites(Fixture):
    def test_the_same_forms_sent_to_the_application_are_accepted(self):
        for name, (document, _) in FORMS.items():
            if 'redirects' in document:
                continue
            group = next(iter(document))
            rule = dict(document[group][0], **({'dest': '/api/index.py'} if group == 'routes' else {'destination': '/api/index.py'}))
            with self.subTest(form=name):
                self.assertEqual(self.check({group: [rule]}), {'admin_forwarding': False, 'google_repair_forwarding': False})

    def test_catch_all_fall_backs_and_page_rules_are_the_website_s_own(self):
        rules = FORWARD + [{'source': '/api/:path*', 'destination': '/api/index.py'},
                           {'source': '/:slug', 'destination': '/pages/:slug.html'},
                           {'source': '/((?!api/).*)', 'destination': '/index.html'},
                           {'source': '/{about-}:rest?', 'destination': '/about.html'},
                           {'source': '/blog/:post+', 'destination': '/blog.html'},
                           {'source': '/files/*', 'destination': '/files.html'},
                           {'source': '/a\\(b', 'destination': '/odd.html'}]
        self.assertEqual(self.check({'rewrites': rules}), {'admin_forwarding': True, 'google_repair_forwarding': False})
        # A redirect for another host's addresses (the common one-address redirect) is a catch-all too.
        redirect = {'source': '/:path*', 'has': [{'type': 'host', 'value': 'other.example.com'}],
                    'destination': 'https://www.example.com/:path*'}
        self.assertEqual(self.check({'redirects': [redirect], 'rewrites': FORWARD}), {'admin_forwarding': True, 'google_repair_forwarding': False})

    def test_an_unconditional_catch_all_before_the_admin_lines_ends_the_forwarding(self):
        for catch_all in ({'source': '/:slug', 'destination': '/pages/:slug.html'},
                          {'source': '/((?!api/).*)', 'destination': '/index.html'}):
            with self.subTest(rule=catch_all):
                self.assertEqual(self.check({'rewrites': [catch_all] + FORWARD}), {'admin_forwarding': False, 'google_repair_forwarding': False})
        routes = [{'src': '^/', 'dest': '/index.html'}, {'src': '^/admin$', 'dest': '/api/index.py'}]
        self.assertEqual(self.check({'routes': routes, 'rewrites': FORWARD[1:]}), {'admin_forwarding': False, 'google_repair_forwarding': False})


class Conditional(Fixture):
    def test_a_conditional_admin_line_does_not_forward(self):
        for condition in ({'has': [{'type': 'header', 'key': 'x-team'}]}, {'missing': [{'type': 'query', 'key': 'a'}]}):
            with self.subTest(condition=condition):
                rules = [dict(FORWARD[0], **condition), FORWARD[1]]
                self.assertEqual(self.check({'rewrites': rules}), {'admin_forwarding': False, 'google_repair_forwarding': False})
                self.assertEqual(self.check({'rewrites': FORWARD + rules}), {'admin_forwarding': True, 'google_repair_forwarding': False})

    def test_a_conditional_rule_that_sends_a_package_address_elsewhere_is_refused(self):
        rule = {'source': '/api/plug/:path*', 'has': [{'type': 'header', 'key': 'x-a'}], 'destination': ELSEWHERE}
        with self.assertRaisesRegex(PackageError, PROTECTED):
            self.check({'rewrites': [rule]})

    def test_a_conditional_catch_all_does_not_end_the_forwarding(self):
        catch_all = {'source': '/(.*)', 'missing': [{'type': 'cookie', 'key': 'seen'}], 'destination': '/welcome.html'}
        self.assertEqual(self.check({'rewrites': [catch_all] + FORWARD}), {'admin_forwarding': True, 'google_repair_forwarding': False})


class PatternReader(Fixture):
    def test_sources_it_cannot_read_are_refused(self):
        for document in ({'rewrites': [{'source': '/:', 'destination': '/x'}]},
                         {'rewrites': [{'source': '/(admin', 'destination': '/x'}]},
                         {'rewrites': [{'source': '/x\\', 'destination': '/x'}]},
                         {'rewrites': [{'source': '/:p([)', 'destination': '/x'}]},
                         {'routes': [{'src': '/(', 'dest': '/x'}]}):
            with self.subTest(document=document), self.assertRaisesRegex(PackageError, 'cannot be read'):
                self.check(document)

    def test_groups_classes_escapes_and_named_groups_are_read(self):
        refused = [{'rewrites': [{'source': '/{adm}in', 'destination': '/x'}]},
                   {'rewrites': [{'source': '/:p([a\\]]dmin)', 'destination': '/x'}]},
                   {'rewrites': [{'source': '/:p((?:ad)min)', 'destination': '/x'}]},
                   {'rewrites': [{'source': '/\\admin', 'destination': '/x'}]},
                   {'rewrites': [{'source': '/ADMIN/:rest+', 'destination': '/x'}]},
                   {'routes': [{'src': '^/(?<area>admin)(/.*)?$', 'dest': '/x'}]}]
        for document in refused:
            with self.subTest(document=document), self.assertRaisesRegex(PackageError, ADMIN):
                self.check(document)
        # A look-ahead group is a group, not a name.
        lookahead = {'routes': [{'src': '^/(?=admin)admin$', 'dest': '/x'}]}
        with self.assertRaisesRegex(PackageError, ADMIN):
            self.check(lookahead)

    def test_a_contract_whose_lists_are_not_lists_of_addresses_is_unreadable(self):
        broken = self.root / 'surfaces.json'
        for contract in ({'booking_api_prefixes': [], 'protected_prefixes': '/api/plug'},
                         {'booking_api_prefixes': [7], 'protected_prefixes': []},
                         {'booking_api_prefixes': []}):
            broken.write_text(json.dumps(contract))
            with self.subTest(contract=contract), patch.object(host, 'CONTRACT', broken), \
                    self.assertRaisesRegex(PackageError, 'not readable JSON'):
                self.check({})


if __name__ == '__main__':
    unittest.main()
