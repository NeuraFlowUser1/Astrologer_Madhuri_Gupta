"""Tests owed by P4 G1 for the message mode (`message_mode.py`; chunk 03, lane T2). No database, no provider.

Every environment x build x declared value (missing, practice, live, malformed, empty) x allowlist state; the
allowlist parser (1-10, distinct, E.164, email); the routes for phone and email (a listed recipient kept, email
compared without case, an unlisted one to the first, which is the owner's, so the team's messages reach the owner);
the refusals `message_mode_missing` and `practice_recipients_missing`; nothing private in `repr` or evidence; a
development build refuses `live`.
"""
import json
import unittest
from unittest import mock

from appointment_system import message_mode as mm
from . import fixtures

OWNER_PHONE, LISTED_PHONE, VISITOR_PHONE = '+919876543210', '+919876543211', '+919812345678'
OWNER_EMAIL, LISTED_EMAIL = 'owner@example.test', 'listed@example.test'
ALLOW = json.dumps({'phones': [OWNER_PHONE, LISTED_PHONE], 'emails': [OWNER_EMAIL, LISTED_EMAIL]})
# A production installation refuses the reserved `.test` domain as a real address; RFC 2606's `example.com` is
# the neutral domain email_validator accepts there.
ALLOW_PRODUCTION = json.dumps({'phones': [OWNER_PHONE], 'emails': ['owner@example.com']})


def built(environment, *, development=False, mode=None, allow=ALLOW):
    facts = dict(fixtures.installation(), environment=environment)
    values = {}
    if mode is not None:
        values[mm.MODE_VALUE] = mode
    if allow is not None:
        values[mm.PRACTICE_VALUE] = allow
    with mock.patch('appointment_system.configuration.installation', return_value=facts):
        return mm.message_mode(values, development=development)


class Matrix(unittest.TestCase):
    def test_every_environment_build_declaration_and_allowlist(self):
        expected_accepted = {
            # (environment, development, declared value): accepted mode
            ('production', False, None): None, ('production', False, 'practice'): 'practice',
            ('production', False, 'live'): 'live',
        }
        for environment in ('production', 'test', 'development'):
            for development in (False, True):
                for mode in (None, 'practice', 'live', 'LIVE', '', ' live'):
                    for allow in (ALLOW, ALLOW_PRODUCTION, None, '{"phones": []}'):
                        with self.subTest(environment=environment, development=development, mode=mode, allow=allow):
                            item = built(environment, development=development, mode=mode, allow=allow)
                            practice_only = development or environment != 'production'
                            if mode not in (None, 'practice', 'live'):
                                accepted = None
                                self.assertEqual(item.declared, 'invalid')
                            elif practice_only:
                                accepted = None if mode == 'live' else 'practice'
                            else:
                                accepted = expected_accepted[(environment, False, mode)]
                            self.assertEqual(item.accepted, accepted)
                            usable = allow == ALLOW_PRODUCTION or (allow == ALLOW and environment != 'production')
                            self.assertEqual(item.recipients is not None, usable)
                            self.assertEqual(item.recipients_declared, allow is not None)
                            if accepted is None:
                                self.assertEqual(item.sendable(), 'message_mode_missing')
                            elif accepted == 'practice' and not usable:
                                self.assertEqual(item.sendable(), 'practice_recipients_missing')
                            else:
                                self.assertIsNone(item.sendable())

    def test_the_reason_words(self):
        cases = {('production', False, None): 'message_mode_missing',
                 ('production', False, 'live'): 'message_mode_declared',
                 ('production', False, 'practice'): 'message_mode_declared',
                 ('production', True, 'live'): 'live_refused_on_development_build',
                 ('production', True, None): 'development_build_practice_only',
                 ('test', False, 'live'): 'live_refused_outside_production',
                 ('development', False, 'practice'): 'installation_practice_only',
                 ('test', True, 'live'): 'live_refused_on_development_build',
                 ('production', False, 'nonsense'): 'message_mode_invalid'}
        for (environment, development, mode), reason in cases.items():
            self.assertEqual(built(environment, development=development, mode=mode).reason, reason)

    def test_an_unknown_environment_sends_nothing(self):
        self.assertIsNone(mm.MessageMode('staging', False, 'practice', None, False).accepted)
        self.assertIsNone(mm.MessageMode('staging', False, 'live', None, False).accepted)

    def test_development_none_reads_the_copy_s_own_manifest(self):
        facts = dict(fixtures.installation(), environment='production')
        with mock.patch('appointment_system.configuration.installation', return_value=facts), \
                mock.patch('appointment_system.payment_configuration.development_build', return_value=True) as read:
            item = mm.message_mode({mm.MODE_VALUE: 'live', mm.PRACTICE_VALUE: ALLOW})
        read.assert_called_once_with()
        self.assertTrue(item.development)
        self.assertIsNone(item.accepted)
        with mock.patch('appointment_system.configuration.installation', return_value=facts), \
                mock.patch('appointment_system.payment_configuration.development_build', return_value=False):
            self.assertEqual(mm.message_mode({mm.MODE_VALUE: 'live'}).accepted, 'live')


class Allowlist(unittest.TestCase):
    def parse(self, value, production=False):
        return mm.practice_recipients(value if isinstance(value, str) else json.dumps(value), production=production)

    def test_one_to_ten_of_each(self):
        phones = ['+9198765432%02d' % n for n in range(10)]
        emails = ['p%d@example.test' % n for n in range(10)]
        self.assertEqual(self.parse({'phones': phones, 'emails': emails}).counts(), {'phones': 10, 'emails': 10})
        self.assertEqual(self.parse({'phones': phones[:1], 'emails': emails[:1]}).counts(), {'phones': 1, 'emails': 1})
        for bad in ({'phones': phones + ['+919876543299'], 'emails': emails[:1]},
                    {'phones': phones[:1], 'emails': emails + ['x@example.test']},
                    {'phones': [], 'emails': emails[:1]}, {'phones': phones[:1], 'emails': []}):
            with self.assertRaises(ValueError):
                self.parse(bad)

    def test_shape_faults(self):
        good = {'phones': [OWNER_PHONE], 'emails': [OWNER_EMAIL]}
        for bad in ('', 'x' * 8193, '[]', 'null', '{"phones": ["+919876543210"]}',
                    json.dumps(dict(good, extra=[])), '{"phones": ["+919876543210"], "phones": [], "emails": []}',
                    '{"phones": NaN, "emails": []}', '{"phones": "+919876543210", "emails": ["owner@example.test"]}',
                    '[' * 100000, None, b'{}'):
            with self.assertRaises(ValueError, msg=repr(bad)[:60]):
                mm.practice_recipients(bad, production=False)

    def test_numbers_must_be_e164_and_valid_and_distinct(self):
        for phone in ('+91 98765 43210', '919876543210', '+91-9876543210', '+0123456789', '+9198765', '+919876543210;ext=1',
                      '+999123456789', 919876543210):  # +999 is no country
            with self.assertRaises(ValueError, msg=str(phone)):
                self.parse({'phones': [phone], 'emails': [OWNER_EMAIL]})
        with self.assertRaises(ValueError):
            self.parse({'phones': [OWNER_PHONE, OWNER_PHONE], 'emails': [OWNER_EMAIL]})

    def test_emails_must_be_valid_and_distinct_without_case(self):
        for email in ('no-at-sign', 'a b@example.test', 'a@', '\x7f@example.test', 'x' * 250 + '@example.test', 5):
            with self.assertRaises(ValueError, msg=str(email)[:30]):
                self.parse({'phones': [OWNER_PHONE], 'emails': [email]})
        with self.assertRaises(ValueError):
            self.parse({'phones': [OWNER_PHONE], 'emails': [OWNER_EMAIL, OWNER_EMAIL.upper()]})
        # A reserved test domain is a real address only outside production.
        self.assertEqual(self.parse({'phones': [OWNER_PHONE], 'emails': [OWNER_EMAIL]}).emails, (OWNER_EMAIL,))
        with self.assertRaises(ValueError):
            self.parse({'phones': [OWNER_PHONE], 'emails': [OWNER_EMAIL]}, production=True)

    def test_the_allowlist_shows_only_its_counts(self):
        listed = self.parse({'phones': [OWNER_PHONE, LISTED_PHONE], 'emails': [OWNER_EMAIL]})
        self.assertEqual(repr(listed), 'PracticeRecipients(phones=2, emails=1)')


class Routes(unittest.TestCase):
    def setUp(self):
        self.practice = built('test', mode='practice')
        self.live = built('production', mode='live')

    def test_practice_phone_routes(self):
        self.assertEqual(self.practice.phone(LISTED_PHONE), mm.Route(LISTED_PHONE, False))
        self.assertEqual(self.practice.phone(OWNER_PHONE), mm.Route(OWNER_PHONE, False))
        self.assertEqual(self.practice.phone(VISITOR_PHONE), mm.Route(OWNER_PHONE, True))
        self.assertEqual(self.practice.phone('not a number'), mm.Route(OWNER_PHONE, True))

    def test_practice_email_routes_ignore_case_and_send_the_team_s_mail_to_the_owner(self):
        self.assertEqual(self.practice.email('Listed@Example.TEST'), mm.Route('Listed@Example.TEST', False))
        self.assertEqual(self.practice.email('visitor@example.test'), mm.Route(OWNER_EMAIL, True))
        self.assertEqual(self.practice.email(fixtures.installation()['owners']['agency_email']), mm.Route(OWNER_EMAIL, True))
        self.assertEqual(self.practice.email('broken'), mm.Route(OWNER_EMAIL, True))

    def test_live_routes_go_to_the_destination(self):
        self.assertEqual(self.live.phone(VISITOR_PHONE), mm.Route(VISITOR_PHONE, False))
        self.assertEqual(self.live.email('visitor@example.test'), mm.Route('visitor@example.test', False))
        with self.assertRaises(ValueError):
            self.live.phone('+91 98123 45678')

    def test_refusals_carry_the_not_sent_reason(self):
        for item, reason in ((built('production'), 'message_mode_missing'),
                             (built('production', development=True, mode='live'), 'message_mode_missing'),
                             (built('test', mode='practice', allow=None), 'practice_recipients_missing')):
            for send in (item.phone, item.email):
                with self.assertRaises(mm.MessageModeRefused) as caught:
                    send(VISITOR_PHONE if send == item.phone else 'visitor@example.test')
                self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(mm.MessageModeRefused('anything').reason, 'message_mode_missing')

    def test_nothing_private_in_repr_or_evidence(self):
        route = self.practice.phone(VISITOR_PHONE)
        self.assertNotIn(OWNER_PHONE, repr(route))
        words = repr(self.practice) + json.dumps(self.practice.evidence()) + repr(self.live) + json.dumps(self.live.evidence())
        for secret in (OWNER_PHONE, LISTED_PHONE, OWNER_EMAIL, LISTED_EMAIL, 'example.test'):
            self.assertNotIn(secret, words)
        self.assertEqual(self.practice.evidence(), {'declared': 'practice', 'build': 'sealed', 'accepted': 'practice',
                                                    'reason': 'installation_practice_only',
                                                    'practice_recipients': {'phones': 2, 'emails': 2},
                                                    'practice_recipients_declared': True})
        broken = built('production', development=True, mode='live', allow='{')
        self.assertEqual(broken.evidence(), {'declared': 'live', 'build': 'development', 'accepted': None,
                                             'reason': 'live_refused_on_development_build',
                                             'practice_recipients': None, 'practice_recipients_declared': True})


if __name__ == '__main__':
    unittest.main()
