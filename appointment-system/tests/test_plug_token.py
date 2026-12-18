"""The room's token (contract `docs/room-plug.md` §2-§5, steps 3-5 of §4), checked without any database."""
import base64
import hashlib
import json
import time
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from appointment_system.plug_config import b64url_encode
from appointment_system.plug_token import (MAX_TOKEN, PlugClaims, PlugRefused, action_of, body_digest, jti_digest,
                                           verify_request)

from . import plug_room as room

NOW = int(time.time())


def b64(value):
    return b64url_encode(value if type(value) is bytes else room.compact(value))


class TokenFixture(unittest.TestCase):
    config = None

    @classmethod
    def setUpClass(cls):
        cls.config = room.config(room.KEY, room.NEXT_KEY)

    def verify(self, authorization, body=b'{}', *, action='bookings.range', now=NOW, method='POST', query=b'', path=None):
        return verify_request(self.config, method=method, path=path or room.PREFIX + action, query=query,
                              authorization=authorization, body=body, now=now)

    def payload(self, action='bookings.range', body=b'{}', **options):
        return room.claims(action, body, now=options.pop('now', NOW), **options)

    def bearer(self, payload, **options):
        return 'Bearer ' + room.token(payload, **options)

    def refused(self, authorization, body=b'{}', *, signed, **options):
        with self.assertRaises(PlugRefused) as raised:
            self.verify(authorization, body, **options)
        self.assertEqual((raised.exception.code, raised.exception.status), ('plug_refused', 401))
        self.assertIs(raised.exception.signed, signed)
        return raised.exception


class Helpers(unittest.TestCase):
    def test_single_use_digest_and_body_digest(self):
        self.assertEqual(jti_digest('plug:x', 'abc'), hashlib.sha256(b'plug-jti:plug:x:abc').hexdigest())
        self.assertEqual(body_digest(b'{}'), b64url_encode(hashlib.sha256(b'{}').digest()))

    def test_action_of_paths(self):
        self.assertEqual(action_of('/api/plug/v1/bookings.range'), 'bookings.range')
        self.assertEqual(action_of('/api/plug/v1/bookings.close_time'), 'bookings.close_time')
        for path in ('/api/plug/v1/', '/api/plug/v2/plug.hello', '/api/plug/v1/Bookings', '/api/plug/v1/a',
                     '/api/plug/v1/plug.hello/', '/api/plug/v1/plug%2ehello', None, '/api/plugv1/plug.hello'):
            self.assertIsNone(action_of(path), path)

    def test_refusal_carries_code_status_and_wait(self):
        error = PlugRefused('please_wait', 429, 12)
        self.assertEqual((error.code, error.status, error.retry_after, error.signed, str(error)),
                         ('please_wait', 429, 12, False, 'please_wait'))


class Accepted(TokenFixture):
    def test_a_valid_master_token(self):
        body = b'{"day":"2026-12-03"}'
        payload = self.payload(body=body)
        claims, decoded = self.verify(self.bearer(payload), body)
        self.assertIsInstance(claims, PlugClaims)
        self.assertEqual(decoded, {'day': '2026-12-03'})
        self.assertEqual((claims.rol, claims.prv, claims.grt, claims.axn, claims.ver), ('master', None, None, 'bookings.range', 1))
        self.assertEqual(claims.jti_digest, jti_digest(room.AUDIENCE, payload['jti']))
        self.assertEqual(claims.amr, ('pwd',))
        self.assertEqual((claims.sst, claims.sxp), (payload['sst'], payload['sxp']))
        self.assertEqual(set(PlugClaims.__dataclass_fields__),
                         {'iss', 'aud', 'sub', 'rol', 'prv', 'grt', 'sid', 'sst', 'sxp', 'iat', 'exp', 'jti', 'jti_digest',
                          'htm', 'htu', 'bdh', 'axn', 'auth_time', 'amr', 'ver'})

    def test_client_roles_and_optional_members(self):
        payload = self.payload(role='client_staff', provider='a' + '-' * 79, grants=['bookings.see', 'bookings.change'],
                               amr=None)
        claims, _ = self.verify(self.bearer(payload))
        self.assertEqual((claims.prv, claims.grt, claims.amr), ('a' + '-' * 79, ('bookings.change', 'bookings.see'), ()))
        owner, _ = self.verify(self.bearer(self.payload(role='client_owner', grants=['booking.change', 'payments.see'])))
        self.assertEqual(owner.grt, ('booking.change', 'payments.see'))
        owner, _ = self.verify(self.bearer(self.payload(role='client_owner', grants=[])))
        self.assertEqual(owner.grt, ())

    def test_the_second_key_and_the_time_edges(self):
        payload = self.payload(iat=NOW + 5, exp=NOW + 65, sst=NOW + 5, sxp=NOW + 5 + 28800, auth_time=NOW + 5)
        self.verify(self.bearer(payload, key=room.NEXT_KEY))
        self.verify(self.bearer(self.payload(iat=NOW - 59, exp=NOW + 1, sst=NOW - 59, sxp=NOW + 1)))
        # The room session began up to eight hours before its end, and at the latest when the token was made.
        self.verify(self.bearer(self.payload(sst=NOW - 28000, sxp=NOW + 800)))
        self.verify(self.bearer(self.payload(sst=NOW - 100, sxp=NOW - 100 + 28800)))

    def test_a_large_settings_body(self):
        body = room.compact({'settings': {'note': 'आ' * 40000}})
        for action in ('fees.save', 'website.save'):
            with self.subTest(action=action):
                claims, decoded = self.verify(self.bearer(self.payload(action, body)), body, action=action)
                self.assertEqual(len(decoded['settings']['note']), 40000)

    def test_the_largest_legal_token(self):
        """Every claim at its longest (all twelve features, five `amr` strings of 32 characters) fits well within the
        cap."""
        from appointment_system.plug_catalogue import FEATURES
        payload = self.payload('bookings.close_time', role='client_staff', provider='p' * 80, grants=sorted(FEATURES),
                               amr=['x' * 32] * 5)
        token = room.token(payload)
        self.assertLess(len(token), MAX_TOKEN // 4)
        claims, _ = self.verify('Bearer ' + token, action='bookings.close_time')
        self.assertEqual(len(claims.grt), 12)


class HeaderAndSignature(TokenFixture):
    def test_no_or_malformed_authorization(self):
        payload = self.payload()
        token = room.token(payload)
        for authorization in (None, '', token, 'bearer ' + token, 'Basic ' + token, 'Bearer ', 'Bearer  ' + token,
                              'Bearer ' + token + '.x', 'Bearer ' + '.'.join(token.split('.')[:2]),
                              'Bearer ' + token.split('.')[0] + '..' + token.split('.')[2],
                              'Bearer ' + 'a' * (MAX_TOKEN + 1), 'Bearer ' + token[:-1] + '!', 1):
            with self.subTest(authorization=str(authorization)[:20]):
                self.refused(authorization, signed=False)

    def test_header_members_algorithms_and_types(self):
        kid = room.KEY.kid
        for header in ({'alg': 'none', 'typ': 'plug+jwt', 'kid': kid}, {'alg': 'HS256', 'typ': 'plug+jwt', 'kid': kid},
                       {'alg': 'RS256', 'typ': 'plug+jwt', 'kid': kid}, {'alg': 'EdDSA', 'typ': 'plug+jwt', 'kid': kid},
                       {'alg': 'ES384', 'typ': 'plug+jwt', 'kid': kid}, {'alg': 'ES256', 'typ': 'JWT', 'kid': kid},
                       {'alg': 'ES256', 'typ': 'plug+JWT', 'kid': kid}, {'alg': 'ES256', 'kid': kid},
                       {'alg': 'ES256', 'typ': 'plug+jwt'}, {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': 'unknown'},
                       {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': 1}, [], 'x'):
            with self.subTest(header=header):
                self.refused(self.bearer(self.payload(), header=header), signed=False)
        for extra in ('jku', 'jwk', 'x5u', 'x5c', 'x5t', 'x5t#S256', 'crit', 'cty', 'b64', 'zip'):
            with self.subTest(extra=extra):
                header = {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': kid, extra: 'https://room.example.test/k'}
                self.refused(self.bearer(self.payload(), header=header), signed=False)

    def test_header_json_rules(self):
        kid = room.KEY.kid
        duplicate = ('{"alg":"ES256","typ":"plug+jwt","kid":"' + kid + '","kid":"' + kid + '"}').encode()
        for raw in (duplicate, b'\xff', b'{"alg":"ES256","typ":"plug+jwt","kid":1.5}', b'{"alg":NaN}'):
            with self.subTest(raw=raw[:20]):
                self.refused(self.bearer(self.payload(), header=raw), signed=False)

    def test_signatures(self):
        payload = self.payload()
        signing = (b64({'alg': 'ES256', 'typ': 'plug+jwt', 'kid': room.KEY.kid}) + '.' + b64(payload)).encode()
        r, s = decode_dss_signature(room.KEY.private.sign(signing, ec.ECDSA(hashes.SHA256())))
        der = room.KEY.private.sign(signing, ec.ECDSA(hashes.SHA256()))
        for signature in (b'\x00' * 64, room.NEXT_KEY.sign(signing), der, r.to_bytes(32, 'big'), b'',
                          room.KEY.sign(signing + b'x')):
            with self.subTest(length=len(signature)):
                self.refused(self.bearer(payload, signature=signature or b'\x00'), signed=False)
        # The right signature from a key whose kid names another key.
        self.refused(self.bearer(payload, key=room.NEXT_KEY, header={'alg': 'ES256', 'typ': 'plug+jwt',
                                                                     'kid': room.KEY.kid}), signed=False)

    def test_other_algorithms_with_their_own_keys(self):
        payload = room.compact(self.payload())
        secret = hashlib.sha256(b'secret').digest()
        import hmac
        for alg, sign in (('HS256', lambda data: hmac.new(secret, data, hashlib.sha256).digest()),
                          ('RS256', lambda data: rsa.generate_private_key(public_exponent=65537, key_size=2048).sign(
                              data, padding.PKCS1v15(), hashes.SHA256())),
                          ('EdDSA', lambda data: ed25519.Ed25519PrivateKey.generate().sign(data))):
            header = {'alg': alg, 'typ': 'plug+jwt', 'kid': room.KEY.kid}
            signing = (b64(header) + '.' + b64(payload)).encode()
            with self.subTest(alg=alg):
                self.refused('Bearer ' + signing.decode() + '.' + b64(sign(signing)), signed=False)

    def test_the_size_cap(self):
        payload = self.payload(amr=['x'] * 5)
        payload['pad'] = ''
        while len(room.token(dict(payload, pad=payload['pad'] + 'ppp'))) <= MAX_TOKEN:
            payload['pad'] += 'ppp'
        token = room.token(payload)
        self.assertGreater(len(token), MAX_TOKEN - 8)
        self.assertLessEqual(len(token), MAX_TOKEN)
        self.refused('Bearer ' + token, signed=True)  # within the cap: signed, then the extra claim is refused
        payload['pad'] += 'pppp'
        self.assertGreater(len(room.token(payload)), MAX_TOKEN)
        self.refused('Bearer ' + room.token(payload), signed=False)


class Claims(TokenFixture):
    def claim_refused(self, body=b'{}', *, action='bookings.range', **overrides):
        payload = self.payload(action, body, **{name: value for name, value in overrides.items()
                                                 if name in ('role', 'provider', 'grants', 'now')})
        for name, value in overrides.items():
            if name in ('role', 'provider', 'grants', 'now'):
                continue
            if value is None:
                payload.pop(name, None)
            else:
                payload[name] = value
        return self.refused(self.bearer(payload), body, action=action, signed=True)

    def test_each_required_claim_missing(self):
        for name in ('iss', 'aud', 'sub', 'rol', 'sid', 'sst', 'sxp', 'iat', 'exp', 'jti', 'htm', 'htu', 'bdh', 'axn',
                     'auth_time', 'ver'):
            with self.subTest(name=name):
                self.claim_refused(**{name: None})

    def test_wrong_values(self):
        cases = {
            'iss': ('https://other.example.test', room.ROOM_ORIGIN + '/', 1),
            'aud': ('plug:0f8a6c1e-3b2d-4c5e-9a7b-1d2e3f4a5b6c', [room.AUDIENCE], 'plug:' + room.AUDIENCE),
            'sub': (room.MASTER.upper(), 'x', '00000000-0000-0000-0000-000000000000', room.MASTER.replace('-', ''), 1),
            # 070 (review I2): a list (unhashable) is refused as any other wrong value, never an error.
            'rol': ('owner', 'MASTER', None.__class__.__name__, ['master'], {'master': 1}),
            'sid': ('e1' * 31, 'E1' * 32, 'g1' * 32, 1),
            'sxp': (NOW, NOW - 1, room.START + 28801, str(NOW + 60), True, NOW + 0.5),
            'sst': (NOW + 1, room.START - 1, 0, -5, str(room.START), True, room.START + 0.5),
            'iat': (NOW + 6, str(NOW), True),
            'exp': (NOW, NOW - 1, NOW + 61, str(NOW + 60)),
            'jti': ('short', 'a' * 23, 'a' * 21 + '+', 1),
            'htm': ('GET', 'post'),
            'htu': (room.WEBSITE_ORIGIN + '/api/plug/v1/bookings.detail', 'https://other.example.test/api/plug/v1/bookings.range',
                    room.WEBSITE_ORIGIN + '/api/plug/v1/bookings.range/'),
            'bdh': (body_digest(b'{ }'), ''),
            'axn': ('bookings.detail', 'BOOKINGS.RANGE'),
            'auth_time': (NOW + 6, -1, str(NOW), True),
            'amr': ('pwd', ['a'] * 6, [''], ['x' * 33], [1], ['a b']),
            'ver': (2, '1', True, 1.0),
            'extra': (1,),
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.claim_refused(**{name: value})

    def test_iat_and_exp_together(self):
        self.claim_refused(iat=NOW, exp=NOW)
        self.claim_refused(iat=NOW - 30, exp=NOW + 31)
        self.claim_refused(iat=NOW + 5, exp=NOW + 70)

    def test_role_members(self):
        self.claim_refused(role='client_staff', prv=None)
        self.claim_refused(prv='asha')
        self.claim_refused(role='client_staff', prv='Asha')
        self.claim_refused(role='client_staff', prv='-asha')
        self.claim_refused(role='client_staff', prv='a' * 81)
        self.claim_refused(role='client_staff', prv=1)
        self.claim_refused(role='client_owner', grt=None)
        self.claim_refused(grt=[])
        for grants in (['bookings.see', 'bookings.change'], ['bookings.see', 'bookings.see'], ['bookings.everything'],
                       'bookings.see', ['bookings.change'], ['bookings.see', 'hours.change'], ['payments.change'], [1]):
            with self.subTest(grants=grants):
                self.claim_refused(role='client_owner', grt=grants)

    def test_the_action_must_be_in_the_catalogue(self):
        body = b'{}'
        payload = self.payload('bookings.everything', body)
        self.refused(self.bearer(payload), body, action='bookings.everything', signed=True)

    def test_payload_json_rules(self):
        header = {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': room.KEY.kid}
        payload = room.compact(self.payload())
        # PyJWT itself refuses a payload that is not a JSON object, before the signature counts as checked.
        for raw, signed in ((payload[:-1] + b',"iss":"x"}', True), (payload[:-1] + b',"n":1.5}', True),
                            (b'[]', False), (b'\xff\xfe', False), (b'"x"', False)):
            with self.subTest(raw=raw[-12:]):
                self.refused(self.bearer(raw, header=header), signed=signed)


class Request(TokenFixture):
    def test_method_query_path_and_now(self):
        authorization = self.bearer(self.payload())
        self.refused(authorization, method='GET', signed=False)
        self.refused(authorization, query=b'x=1', signed=False)
        self.refused(authorization, query='x=1', signed=False)
        self.refused(authorization, path='/api/plug/v2/bookings.range', signed=False)
        self.refused(authorization, now=float(NOW), signed=False)
        self.verify(authorization, query='')

    def test_the_body_against_its_digest_and_rules(self):
        body = b'{"day":"2026-12-03"}'
        authorization = self.bearer(self.payload(body=body))
        self.refused(authorization, b'{"day":"2026-12-04"}', signed=True)
        self.refused(authorization, body + b' ', signed=True)
        self.refused(authorization, body.decode(), signed=False)
        for bad in (b'{"a":1,"a":1}', b'[]', b'{"a":1.0}', b'\xef\xbb\xbf{}'):
            with self.subTest(bad=bad):
                self.refused(self.bearer(self.payload(body=bad)), bad, signed=True)

    def test_the_body_limit_before_the_token(self):
        body = b'{"x":"' + b'a' * 16380 + b'"}'
        self.refused('Bearer x', body, signed=False)
        large = b'{"x":"' + b'a' * 135162 + b'"}'
        self.assertEqual(len(large), 135170)
        for action in ('fees.save', 'website.save'):
            self.refused('Bearer x', large, action=action, signed=False)


if __name__ == '__main__':
    unittest.main()
