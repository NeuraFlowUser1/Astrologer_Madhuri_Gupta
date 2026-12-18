"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `google_oauth.py`'s refusals that `test_google_oauth` leaves.

An unknown role or resource has no scopes; the boundary is never built from anything but its settings or for an
unknown resource; an attempt with another role or a malformed state is refused; historical grant readers are taken
only for this installation, never under the reserved name `v1` and never with a key that is not one; a saved attempt
or grant opened under another flow or client is refused; a refresh needs a grant and a time with its zone; a code
exchange needs a code and an identity token, and neither refusal asks Google twice. All HTTP goes to
`httpx.MockTransport`.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.fernet import Fernet

from appointment_system.configuration import installation
from appointment_system.google_oauth import (
    Attempt, FILE_SCOPE, GoogleFailure, GoogleOAuth, Grant, GrantCipher, OAuthSettings, OWNERS, TOKEN, scopes_for,
    scopes_for_resource,
)
from .test_google_oauth import CLIENT, protected_keys


def refused(test, word):
    return test.assertRaisesRegex(GoogleFailure, '^' + word + '$')


class Scopes(unittest.TestCase):
    def test_an_unknown_role_or_resource_has_no_scopes(self):
        with refused(self, 'google_role_invalid'):
            scopes_for('visitor')
        with refused(self, 'google_resource_invalid'):
            scopes_for_resource('calendar_nobody-listed')
        self.assertIn(FILE_SCOPE, scopes_for('client'))


class Boundary(unittest.TestCase):
    def setUp(self):
        self.settings = OAuthSettings(CLIENT, 'synthetic.client-secret', 'https://practice.example.test')
        self.calls = []

    def oauth(self, answer=None):
        def handler(request):
            self.calls.append(request)
            return answer
        return GoogleOAuth(self.settings, transport=httpx.MockTransport(handler))

    def test_the_boundary_needs_its_settings_and_a_known_resource(self):
        for settings in (None, {'client_id': CLIENT}, 'settings'):
            with self.subTest(settings=settings), refused(self, 'google_configuration_invalid'):
                GoogleOAuth(settings)
        with refused(self, 'google_resource_invalid'):
            GoogleOAuth(self.settings, resource='calendar_nobody-listed')

    def test_an_attempt_has_a_known_role_and_well_formed_secrets(self):
        good = Attempt.new('client')
        self.assertEqual(Attempt('client', good.state, good.nonce, good.verifier), good)
        for role, state, nonce in (('visitor', good.state, good.nonce), ('client', 'short', good.nonce),
                                   ('client', good.state + '!', good.nonce), ('client', None, good.nonce),
                                   ('client', good.state, good.nonce[:-1])):
            with self.subTest(role=role, state=state), refused(self, 'google_attempt_invalid'):
                Attempt(role, state, nonce, good.verifier)

    def test_a_code_exchange_needs_a_code_and_an_identity_token(self):
        attempt = Attempt.new('client')
        oauth = self.oauth(httpx.Response(200, json={'access_token': 'synthetic-access', 'token_type': 'Bearer',
                                                     'expires_in': 3600, 'refresh_token': 'synthetic-refresh'}))
        for code in ('', 'a b', 'x' * 4097, None):
            with self.subTest(code=code), refused(self, 'google_code_invalid'):
                oauth.exchange(attempt, code, now=datetime.now(timezone.utc))
        self.assertEqual(self.calls, [])
        with refused(self, 'google_identity_invalid'):
            oauth.exchange(attempt, 'synthetic-code', now=datetime.now(timezone.utc))
        self.assertEqual([str(call.url) for call in self.calls], [TOKEN], 'one token request, no certificate read')

    def test_a_refresh_needs_a_grant_and_a_zoned_time(self):
        oauth = self.oauth()
        with refused(self, 'google_grant_invalid'):
            oauth.refresh({'refresh_token': 'synthetic-refresh'}, now=datetime.now(timezone.utc))
        grant = Grant('client', 'synthetic-subject', OWNERS['client'], 'synthetic-refresh', scopes_for('client'))
        with refused(self, 'google_time_invalid'):
            oauth.refresh(grant, now=datetime.now())
        self.assertEqual(self.calls, [])


class Cipher(unittest.TestCase):
    def setUp(self):
        self.key = Fernet.generate_key()
        self.facts = installation()

    def legacy(self, **changes):
        reader = {'algorithm': 'fernet-json', 'keys': [Fernet.generate_key().decode()],
                  'grant_purpose': 'historical-grant', 'attempt_purpose': 'historical-attempt'}
        value = {'version': 1, 'installation_id': self.facts['installation_id'], 'environment': self.facts['environment'],
                 'purpose': 'google-grant', 'readers': {'desktop-2025': reader}}
        for name, change in changes.items():
            if name == 'reader':
                reader.update(change)
            elif name == 'readers':
                value['readers'] = change(reader)
            else:
                value[name] = change
        return value

    def test_historical_readers_are_taken_only_for_this_installation_and_with_real_keys(self):
        self.assertIsInstance(GrantCipher(CLIENT, protected_keys([self.key]), self.legacy()), GrantCipher)
        self.assertIsInstance(GrantCipher(CLIENT, protected_keys([self.key]), json.dumps(self.legacy())), GrantCipher)
        for name, changes in (('another installation', {'installation_id': '00000000-0000-4000-8000-000000000001'}),
                              ('another purpose', {'purpose': 'google-attempt'}),
                              ('readers as a list', {'readers': lambda reader: [reader]}),
                              ('the reserved name', {'readers': lambda reader: {'v1': reader}}),
                              ('a bad name', {'readers': lambda reader: {'Desktop': reader}}),
                              ('another algorithm', {'reader': {'algorithm': 'aes-json'}}),
                              ('no keys', {'reader': {'keys': []}}),
                              ('a key twice', {'reader': {'keys': [self.key.decode(), self.key.decode()]}}),
                              ('an empty purpose', {'reader': {'grant_purpose': ''}}),
                              ('a key that is not one', {'reader': {'keys': ['not-a-fernet-key']}})):
            with self.subTest(name=name), refused(self, 'google_encryption_configuration_invalid'):
                GrantCipher(CLIENT, protected_keys([self.key]), self.legacy(**changes))

    def test_a_saved_attempt_for_another_flow_or_client_is_refused(self):
        attempt = Attempt.new('client')
        cipher = GrantCipher(CLIENT, protected_keys([self.key]))
        sealed = cipher.seal_attempt(attempt, 'connect')
        with refused(self, 'google_attempt_invalid'):
            cipher.open_attempt(sealed, state=attempt.state, role='client', purpose='refresh')
        with refused(self, 'google_attempt_invalid'):
            cipher.open_attempt(sealed, state=attempt.state, role='visitor', purpose='connect')
        with refused(self, 'google_attempt_invalid'):
            cipher.seal_attempt(attempt, 'refresh')
        with refused(self, 'google_saved_attempt_invalid'):
            cipher.open_attempt('', state=attempt.state, role='client', purpose='connect')
        with refused(self, 'google_saved_attempt_invalid'):
            cipher.open_attempt(sealed, state=attempt.state, role='client', purpose='connect', format='desktop-2025')

    def test_a_saved_grant_from_another_client_is_refused(self):
        grant = Grant('client', 'synthetic-subject', OWNERS['client'], 'synthetic-refresh', scopes_for('client'),
                      datetime.now(timezone.utc) + timedelta(days=30))
        sealed = GrantCipher(CLIENT, protected_keys([self.key])).seal(grant)
        other = GrantCipher('54321-anotherclient.apps.googleusercontent.com', protected_keys([self.key]))
        with refused(self, 'google_saved_grant_invalid'):
            other.open(sealed, role='client', subject='synthetic-subject', now=datetime.now(timezone.utc))
        self.assertEqual(GrantCipher(CLIENT, protected_keys([self.key])).open(
            sealed, role='client', subject='synthetic-subject', now=datetime.now(timezone.utc)), grant)
        with refused(self, 'google_time_invalid'):
            GrantCipher(CLIENT, protected_keys([self.key])).open(sealed, role='client', subject='synthetic-subject',
                                                                 now=datetime.now())


if __name__ == '__main__':
    unittest.main()
