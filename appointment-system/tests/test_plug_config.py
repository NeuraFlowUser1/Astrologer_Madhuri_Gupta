"""The plug's hosting values (contract `docs/room-plug.md` §21, Appendix A): what makes the plug configured."""
import base64
import hashlib
import json
import unittest
from unittest import mock

from appointment_system import plug_config
from appointment_system.plug_config import (PlugConfig, b64url_decode, b64url_encode, config_from_environment,
                                            evidence, thumbprint)

from . import plug_room as room


def keys_value(*jwks):
    return json.dumps({'keys': list(jwks)})


class Thumbprint(unittest.TestCase):
    def test_rfc_7638_members_in_order_without_whitespace(self):
        jwk = room.KEY.jwk
        text = '{"crv":"P-256","kty":"EC","x":"' + jwk['x'] + '","y":"' + jwk['y'] + '"}'
        expected = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b'=').decode()
        self.assertEqual(thumbprint(jwk), expected)
        self.assertEqual(thumbprint(dict(jwk, extra='ignored')), expected)

    def test_members_must_be_text(self):
        with self.assertRaises(ValueError):
            thumbprint(dict(room.KEY.jwk, x=1))


class Base64URL(unittest.TestCase):
    def test_only_canonical_unpadded_base64url(self):
        self.assertEqual(b64url_decode(b64url_encode(b'\x00\xff\x10')), b'\x00\xff\x10')
        for text in ('', 'a', 'ab=', 'a+b/', 'ab c', 'AB', None, 1):
            with self.subTest(text=text), self.assertRaises(ValueError):
                b64url_decode(text)


class Configuration(unittest.TestCase):
    def test_the_two_values_make_the_configuration(self):
        config = config_from_environment(room.hosting(room.KEY, room.NEXT_KEY))
        self.assertIsInstance(config, PlugConfig)
        self.assertEqual((config.issuer, config.audience, config.origin),
                         (room.ROOM_ORIGIN, room.AUDIENCE, room.WEBSITE_ORIGIN))
        self.assertFalse(hasattr(config, 'rp_id'))
        self.assertEqual(set(config.keys), {room.KEY.kid, room.NEXT_KEY.kid})
        self.assertEqual(evidence(config), {'configured': True, 'keys': 2})
        self.assertNotIn(room.KEY.kid, repr(config))
        with self.assertRaises(TypeError):
            config.keys['new'] = None

    def test_absent_or_empty_values_leave_the_plug_unconfigured(self):
        for name in ('BOOKING_PLUG_ISSUER', 'BOOKING_PLUG_KEYS'):
            for value in (None, ''):
                environment = room.hosting()
                if value is None:
                    del environment[name]
                else:
                    environment[name] = value
                with self.subTest(name=name, value=value):
                    self.assertIsNone(config_from_environment(environment))
        self.assertEqual(evidence(None), {'configured': False, 'keys': 0})

    def test_malformed_issuers(self):
        for issuer in ('http://room.example.test', 'https://room.example.test/', 'https://room.example.test/path',
                       'https://Room.example.test', 'https://user@room.example.test', 'https://room.example.test?x=1',
                       'https://room.example.test#x', 'https://room.example.test:443', 'https://room.example.test:99999',
                       'https://', 'https://room_example.test', 'room.example.test', 'https://' + 'a' * 250 + '.test', 1):
            with self.subTest(issuer=issuer):
                self.assertIsNone(config_from_environment(room.hosting(issuer=issuer)))
        self.assertIsNotNone(config_from_environment(room.hosting(issuer='https://room.example.test:8443')))

    def test_a_passkey_host_value_left_behind_changes_nothing(self):
        """RD-48: the passkey host is no hosting value any more; one left in the environment is never read."""
        environment = dict(room.hosting(), BOOKING_PLUG_RP_ID='other.test')
        self.assertEqual(config_from_environment(environment).issuer, room.ROOM_ORIGIN)

    def test_unusable_keys(self):
        jwk = room.KEY.jwk
        other = room.NEXT_KEY.jwk
        bad = {
            'private member': keys_value(dict(jwk, d='AAAA')),
            'extra member': keys_value(dict(jwk, key_ops=['verify'])),
            'missing member': keys_value({name: value for name, value in jwk.items() if name != 'use'}),
            'wrong kty': keys_value(dict(jwk, kty='RSA')),
            'wrong crv': keys_value(dict(jwk, crv='P-384')),
            'wrong alg': keys_value(dict(jwk, alg='ES384')),
            'wrong use': keys_value(dict(jwk, use='enc')),
            'kid not text': keys_value(dict(jwk, kid=1)),
            'kid not the thumbprint': keys_value(dict(jwk, kid=other['kid'])),
            'short coordinate': keys_value(dict(jwk, x=b64url_encode(b'\x01' * 31))),
            'padded coordinate': keys_value(dict(jwk, x=jwk['x'] + '=')),
            'not on the curve': keys_value(dict(jwk, y=other['y'], kid=thumbprint(dict(jwk, y=other['y'])))),
            'three keys': keys_value(jwk, other, room.RoomKey().jwk),
            'no keys': keys_value(),
            'the same kid twice': keys_value(jwk, jwk),
            'not an object': json.dumps([jwk]),
            'other member': json.dumps({'keys': [jwk], 'more': 1}),
            'keys not a list': json.dumps({'keys': jwk}),
            'a key not an object': keys_value('x'),
            'duplicate member': '{"keys":[],"keys":[' + json.dumps(jwk) + ']}',
            'a fraction': '{"keys":[' + json.dumps(jwk)[:-1] + ',"n":1.5}]}',
            'not JSON': '{keys',
            'too long': keys_value(jwk) + ' ' * plug_config.MAX_VALUE,
        }
        for label, value in bad.items():
            environment = dict(room.hosting(), BOOKING_PLUG_KEYS=value)
            with self.subTest(label):
                self.assertIsNone(config_from_environment(environment))

    def test_no_installation_means_no_plug(self):
        with mock.patch('appointment_system.configuration.installation', side_effect=RuntimeError('none')):
            self.assertIsNone(config_from_environment(room.hosting()))


if __name__ == '__main__':
    unittest.main()
