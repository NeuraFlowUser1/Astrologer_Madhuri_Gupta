"""The plug's two hosting values (contract `docs/room-plug.md` §21 and Appendix A).

`BOOKING_PLUG_ISSUER` is the room's origin (`https://` + host, no path, no trailing slash) and `BOOKING_PLUG_KEYS` one
or two public P-256 keys as JWKs, each `kid` equal to its RFC 7638 thumbprint. While either is absent, empty or
unusable the plug is not configured and every `/api/plug/*` address answers as an
address this website does not have. The website never fetches anything from the room: these values are its keys.
"""
import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec

ISSUER = 'BOOKING_PLUG_ISSUER'
KEYS = 'BOOKING_PLUG_KEYS'
MAX_VALUE = 8192
JWK_MEMBERS = frozenset({'kty', 'crv', 'x', 'y', 'kid', 'alg', 'use'})
DNS = re.compile(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?\Z')
BASE64URL = re.compile(r'[A-Za-z0-9_-]+\Z')


@dataclass(frozen=True, repr=False)
class PlugConfig:
    """What the plug checks against: the room's origin, this website's audience (`plug:<installation_id>`), this
    website's configured origin and the room's public keys by `kid`."""
    issuer: str
    audience: str
    origin: str
    keys: Mapping[str, ec.EllipticCurvePublicKey] = field(repr=False)


def b64url_decode(text):
    """Strict base64url without padding: the only form the contract uses. Raises ValueError otherwise."""
    if type(text) is not str or not BASE64URL.fullmatch(text) or len(text) % 4 == 1:
        raise ValueError('base64url')
    # The alphabet and the length are checked above, so decoding cannot fail; a non-canonical last character can.
    value = base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    if b64url_encode(value) != text:
        raise ValueError('base64url')
    return value


def b64url_encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def thumbprint(jwk):
    """RFC 7638 SHA-256 thumbprint of a P-256 public JWK (Appendix A): the required members in this order."""
    members = {name: jwk[name] for name in ('crv', 'kty', 'x', 'y')}
    if any(type(value) is not str for value in members.values()):
        raise ValueError('jwk')
    text = json.dumps(members, separators=(',', ':'), ensure_ascii=False, sort_keys=False)
    return b64url_encode(hashlib.sha256(text.encode('utf-8')).digest())


def _issuer(value):
    if type(value) is not str or not 9 <= len(value) <= 255:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname
    if (parsed.scheme != 'https' or not host or parsed.username is not None or parsed.password is not None
            or parsed.path or parsed.query or parsed.fragment or value != f'https://{parsed.netloc}'
            or parsed.netloc != parsed.netloc.lower() or not DNS.fullmatch(host) or port == 443):
        return None
    return value


def _public_key(jwk):
    if (type(jwk) is not dict or set(jwk) != JWK_MEMBERS or jwk['kty'] != 'EC' or jwk['crv'] != 'P-256'
            or jwk['alg'] != 'ES256' or jwk['use'] != 'sig' or type(jwk['kid']) is not str):
        raise ValueError('jwk')
    x, y = b64url_decode(jwk['x']), b64url_decode(jwk['y'])
    if len(x) != 32 or len(y) != 32 or thumbprint(jwk) != jwk['kid']:
        raise ValueError('jwk')
    return ec.EllipticCurvePublicNumbers(int.from_bytes(x, 'big'), int.from_bytes(y, 'big'), ec.SECP256R1()).public_key()


def _pairs(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError('duplicate')
        result[name] = value
    return result


def _keys(value):
    if type(value) is not str or not 1 <= len(value) <= MAX_VALUE:
        return None
    try:
        document = json.loads(value, object_pairs_hook=_pairs, parse_float=_refuse, parse_constant=_refuse)
        if type(document) is not dict or set(document) != {'keys'} or type(document['keys']) is not list:
            return None
        if not 1 <= len(document['keys']) <= 2:
            return None
        keys = {}
        for jwk in document['keys']:
            key = _public_key(jwk)
            if jwk['kid'] in keys:
                return None
            keys[jwk['kid']] = key
        return keys
    except (ValueError, TypeError, RecursionError):
        return None


def _refuse(value):
    raise ValueError('number')


def config_from_environment(environment):
    """The plug's configuration, or None when the keys are absent, empty or unusable, or the issuer is missing or
    malformed (contract §4 step 1, §21)."""
    from .configuration import installation
    try:
        facts = installation()
    except Exception:
        return None
    issuer = _issuer(environment.get(ISSUER))
    if issuer is None:
        return None
    keys = _keys(environment.get(KEYS))
    if keys is None:
        return None
    return PlugConfig(issuer, 'plug:' + facts['installation_id'], facts['origin'], MappingProxyType(keys))


def evidence(config):
    """What the configuration evidence may say: whether the plug is configured and how many keys it holds."""
    if not isinstance(config, PlugConfig):
        return {'configured': False, 'keys': 0}
    return {'configured': True, 'keys': len(config.keys)}
