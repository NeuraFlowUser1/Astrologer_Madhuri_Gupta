"""The room's token, checked by the website (contract `docs/room-plug.md` §2-§5, steps 3-5 of §4).

A compact JWS signed with ES256 by one of the room's keys named by `kid`, with exactly the header
`{"alg":"ES256","typ":"plug+jwt","kid":…}` and exactly the claims of §2. The signature is checked with PyJWT against
the one key whose thumbprint is `kid`, with PyJWT's own time and claim checks switched off; the website applies the
contract's rules itself, with no leeway beyond the contract's own five seconds. Every failure is one refusal,
`plug_refused` (401). Nothing here touches the database.
"""
import hashlib
import json
import re
from dataclasses import dataclass
from uuid import UUID

import jwt

from .plug_body import body_limit, decode_body
from .plug_catalogue import CATALOGUE, CLIENT_ROLES, FEATURES, ROLES, effective
from .plug_config import b64url_decode, b64url_encode

MAX_TOKEN = 12288
PREFIX = '/api/plug/v1/'
ACTION = re.compile(r'[a-z][a-z_.]{2,60}\Z')
PROVIDER = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
SID = re.compile(r'[a-f0-9]{64}\Z')
JTI = re.compile(r'[A-Za-z0-9_-]{22}\Z')
AMR = re.compile(r'[!-~]{1,32}\Z')
SESSION_MAX = 28800
LIFETIME_MAX = 60
SKEW = 5
REQUIRED = frozenset({'iss', 'aud', 'sub', 'rol', 'sid', 'sst', 'sxp', 'iat', 'exp', 'jti', 'htm', 'htu', 'bdh',
                      'axn', 'auth_time', 'ver'})
OPTIONAL = frozenset({'prv', 'grt', 'amr'})
PJWT_OPTIONS = {'verify_signature': True, 'verify_exp': False, 'verify_nbf': False, 'verify_iat': False,
                'verify_aud': False, 'verify_iss': False, 'verify_sub': False, 'verify_jti': False, 'require': []}


class PlugRefused(Exception):
    """A contract refusal (§19): the answer is exactly `{"code": code}` (plus `retry_after` for `please_wait`).
    `signed` is set once the token's signature has been verified: the failure limiter never answers for a
    correctly signed request (§5)."""
    signed = False

    def __init__(self, code, status, retry_after=None):
        super().__init__(code)
        self.code, self.status, self.retry_after = code, status, retry_after


@dataclass(frozen=True)
class PlugClaims:
    """The verified claims. `prv` is None for owner roles, `grt` None for the master (else the sorted features),
    `amr` a tuple (empty when absent); `sst` the room session's start (NumericDate)."""
    iss: str
    aud: str
    sub: str
    rol: str
    prv: str | None
    grt: tuple | None
    sid: str
    sst: int
    sxp: int
    iat: int
    exp: int
    jti: str
    jti_digest: str
    htm: str
    htu: str
    bdh: str
    axn: str
    auth_time: int
    amr: tuple
    ver: int


def jti_digest(aud, jti):
    """The single-use digest: hex SHA-256 of "plug-jti:" ‖ aud ‖ ":" ‖ jti (§5)."""
    return hashlib.sha256(('plug-jti:' + aud + ':' + jti).encode('utf-8')).hexdigest()


def sid_digest(sid):
    """What the website keeps of a room session id: hex SHA-256 of "plug-sid:" ‖ sid (security review M1). The session
    id itself is never stored, so neither the database nor a backup gives it to a holder of a stolen signing key."""
    return hashlib.sha256(('plug-sid:' + sid).encode('utf-8')).hexdigest()


def body_digest(body):
    """`bdh`: base64url (no padding) of SHA-256 of the exact body bytes."""
    return b64url_encode(hashlib.sha256(body).digest())


def action_of(path):
    """The action named by a `/api/plug/v1/<action>` path, or None."""
    if type(path) is not str or not path.startswith(PREFIX):
        return None
    action = path[len(PREFIX):]
    return action if ACTION.fullmatch(action) else None


def _refused():
    return PlugRefused('plug_refused', 401)


def _pairs(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError('duplicate')
        result[name] = value
    return result


def _strict_json(segment):
    try:
        return json.loads(b64url_decode(segment).decode('utf-8'), object_pairs_hook=_pairs,
                          parse_float=_number, parse_constant=_number)
    except (ValueError, UnicodeError, RecursionError, TypeError):
        raise _refused() from None


def _number(value):
    raise ValueError('number')


def _integer(value):
    return type(value) is int


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value and UUID(value).int != 0
    except ValueError:
        return False


def _header(token, config):
    if type(token) is not str or not 1 <= len(token) <= MAX_TOKEN:
        raise _refused()
    parts = token.split('.')
    if len(parts) != 3 or not all(parts):
        raise _refused()
    header = _strict_json(parts[0])
    if (type(header) is not dict or set(header) != {'alg', 'typ', 'kid'} or header['alg'] != 'ES256'
            or header['typ'] != 'plug+jwt' or type(header['kid']) is not str or header['kid'] not in config.keys):
        raise _refused()
    return parts, header['kid']


def _signature(token, key):
    try:
        jwt.PyJWT().decode_complete(token, key=key, algorithms=['ES256'], options=PJWT_OPTIONS, leeway=0)
    except (jwt.PyJWTError, ValueError, TypeError):
        raise _refused() from None


def _claims(payload, config, action, body, now):
    if type(payload) is not dict or not REQUIRED <= set(payload) or set(payload) - REQUIRED - OPTIONAL:
        raise _refused()
    role = payload['rol']
    # 070 (review I2): a role that is not a string (a list, say) is refused as any other bad claim, never raised.
    if type(role) is not str or role not in ROLES or ('prv' in payload) != (role == 'client_staff') or ('grt' in payload) != (role in CLIENT_ROLES):
        raise _refused()
    iat, exp, sst, sxp = payload['iat'], payload['exp'], payload['sst'], payload['sxp']
    auth_time = payload['auth_time']
    if (payload['iss'] != config.issuer or type(payload['aud']) is not str or payload['aud'] != config.audience
            or not _uuid(payload['sub']) or type(payload['sid']) is not str or not SID.fullmatch(payload['sid'])
            or not all(_integer(value) for value in (iat, exp, sst, sxp, auth_time)) or iat > now + SKEW
            or not now < exp or not 0 < exp - iat <= LIFETIME_MAX or not 0 < sst <= iat or not now < sxp
            or not 0 < sxp - sst <= SESSION_MAX
            or auth_time < 0 or auth_time > now + SKEW
            or type(payload['jti']) is not str or not JTI.fullmatch(payload['jti'])
            or payload['htm'] != 'POST' or payload['htu'] != config.origin + PREFIX + action
            or payload['bdh'] != body_digest(body) or payload['axn'] != action or action not in CATALOGUE
            or not _integer(payload['ver']) or payload['ver'] != 1):
        raise _refused()
    provider = payload.get('prv')
    if provider is not None and (type(provider) is not str or not PROVIDER.fullmatch(provider)):
        raise _refused()
    grants = payload.get('grt')
    if grants is not None:
        if (type(grants) is not list or any(type(name) is not str or name not in FEATURES for name in grants)
                or grants != sorted(set(grants))):
            raise _refused()
        effective(grants)
    amr = payload.get('amr', [])
    if type(amr) is not list or len(amr) > 5 or any(type(item) is not str or not AMR.fullmatch(item) for item in amr):
        raise _refused()
    return PlugClaims(payload['iss'], payload['aud'], payload['sub'], role, provider,
                      tuple(grants) if grants is not None else None, payload['sid'], sst, sxp, iat, exp,
                      payload['jti'], jti_digest(payload['aud'], payload['jti']), payload['htm'], payload['htu'],
                      payload['bdh'], action, auth_time, tuple(amr), payload['ver'])


def verify_request(config, *, method, path, query, authorization, body, now):
    """Steps 3-5 of §4: the request shape, the token (size, parts, header, signature), every claim, then the body
    (valid JSON by §1's rules within the action's limit; its digest is `bdh`, checked with the claims).
    Answers (PlugClaims, the decoded body) or raises PlugRefused('plug_refused', 401)."""
    action = action_of(path)
    if (method != 'POST' or query not in (b'', '') or action is None or type(body) is not bytes
            or len(body) > body_limit(action) or type(now) is not int):
        raise _refused()
    if type(authorization) is not str or not authorization.startswith('Bearer '):
        raise _refused()
    token = authorization[len('Bearer '):]
    parts, kid = _header(token, config)
    _signature(token, config.keys[kid])
    try:
        claims = _claims(_strict_json(parts[1]), config, action, body, now)
        decoded = decode_body(body, body_limit(action))
    except PlugRefused as error:
        error.signed = True
        raise
    return claims, decoded
