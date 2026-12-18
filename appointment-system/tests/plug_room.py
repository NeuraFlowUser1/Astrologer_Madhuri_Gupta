"""A test-only room: its signing keys, its tokens and its requests to the plug (contract `docs/room-plug.md` §1-§3,
§21). Everything here is invented; the room's address is a reserved example name. Never imported by the engine.

`KEY` and `NEXT_KEY` are two room key pairs (the second for rotation); `hosting()` gives a test website's two plug
values; `token(...)` signs any header and payload (also malformed ones, for refusal tests); `claims(...)` builds a
valid payload for one request; `request(...)` builds the headers and the exact body bytes the room would send.
`START` is the room session start every default token carries (one start per room session, contract §2).
"""
import hashlib
import json
import secrets
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from appointment_system.plug_config import b64url_encode, thumbprint

from .fixtures import installation

ROOM_ORIGIN = 'https://room.example.test'
WEBSITE_ORIGIN = installation()['origin']
AUDIENCE = 'plug:' + installation()['installation_id']
PREFIX = '/api/plug/v1/'
MASTER = '6b0f8a2e-1c4d-4e5f-9a8b-7c6d5e4f3a21'
OWNER = '2c9e7d1a-3b5f-4a6c-8d7e-9f0a1b2c3d4e'
STAFF = '9a8b7c6d-5e4f-4321-8fed-cba987654321'
PROVIDER = 'asha'
SESSION = 'e1' * 32
# The default room session's start, the same for every token of a test run (a lease keeps it, CR-S1).
START = int(time.time()) - 60


class RoomKey:
    """One of the room's ES256 signing keys, with its public JWK (kid = RFC 7638 thumbprint)."""

    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        numbers = self.private.public_key().public_numbers()
        jwk = {'kty': 'EC', 'crv': 'P-256', 'x': b64url_encode(numbers.x.to_bytes(32, 'big')),
               'y': b64url_encode(numbers.y.to_bytes(32, 'big')), 'alg': 'ES256', 'use': 'sig'}
        jwk['kid'] = thumbprint(jwk)
        self.jwk, self.kid = jwk, jwk['kid']

    def sign(self, data):
        r, s = decode_dss_signature(self.private.sign(data, ec.ECDSA(hashes.SHA256())))
        return r.to_bytes(32, 'big') + s.to_bytes(32, 'big')


KEY = RoomKey()
NEXT_KEY = RoomKey()


def compact(value):
    """The room's JSON: raw UTF-8, compact separators."""
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def hosting(*keys, issuer=ROOM_ORIGIN):
    """A test website's two plug values (contract §21)."""
    keys = keys or (KEY,)
    return {'BOOKING_PLUG_ISSUER': issuer, 'BOOKING_PLUG_KEYS': json.dumps({'keys': [key.jwk for key in keys]})}


def config(*keys):
    from appointment_system.plug_config import config_from_environment
    return config_from_environment(hosting(*keys))


def token(payload, *, key=KEY, header=None, signature=None):
    """A compact JWS of any header and payload (dicts are written as the room writes JSON; bytes are used as
    they are). `signature` replaces the real one."""
    header = {'alg': 'ES256', 'typ': 'plug+jwt', 'kid': key.kid} if header is None else header
    encoded = [b64url_encode(part if type(part) is bytes else compact(part)) for part in (header, payload)]
    signing = '.'.join(encoded).encode('ascii')
    return '.'.join(encoded + [b64url_encode(key.sign(signing) if signature is None else signature)])


def body_digest(body):
    return b64url_encode(hashlib.sha256(body).digest())


def new_jti():
    return b64url_encode(secrets.token_bytes(16))


def claims(action, body=b'{}', *, role='master', sub=None, provider=None, grants=None, sid=SESSION, now=None,
           origin=WEBSITE_ORIGIN, audience=AUDIENCE, start=None, **overrides):
    """A valid payload for one request; `overrides` replace or add members (None removes one). The room session
    starts at `start` (default `START`, or a minute before `now` when `now` is earlier) and ends eight hours later."""
    now = int(time.time()) if now is None else now
    start = (START if START <= now else now - 60) if start is None else start
    sub = sub or {'master': MASTER, 'client_owner': OWNER, 'client_staff': STAFF}.get(role, MASTER)
    payload = {'iss': ROOM_ORIGIN, 'aud': audience, 'sub': sub, 'rol': role, 'sid': sid, 'sst': start,
               'sxp': start + 28800, 'iat': now, 'exp': now + 60, 'jti': new_jti(), 'htm': 'POST',
               'htu': origin + PREFIX + action, 'bdh': body_digest(body), 'axn': action, 'auth_time': start,
               'amr': ['pwd'], 'ver': 1}
    if role == 'client_staff':
        payload['prv'] = provider or PROVIDER
    if role in ('client_owner', 'client_staff'):
        payload['grt'] = sorted(grants if grants is not None else [])
    for name, value in overrides.items():
        if value is None:
            payload.pop(name, None)
        else:
            payload[name] = value
    return payload


def request(action, body=None, *, key=KEY, header=None, **options):
    """What the room sends: (headers, body bytes). `body` a dict (written as the room writes it) or exact bytes;
    `options` go to `claims`."""
    raw = compact({} if body is None else body) if type(body) is not bytes else body
    payload = claims(action, raw, **options)
    return {'authorization': 'Bearer ' + token(payload, key=key, header=header),
            'content-type': 'application/json'}, raw


def operation():
    return str(uuid4())
