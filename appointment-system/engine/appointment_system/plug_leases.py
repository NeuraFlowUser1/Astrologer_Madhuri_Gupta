"""The lease's session digests (contract `docs/room-plug.md` §9.1).

`lease_token = ring.digest("plug-lease", sub ‖ ":" ‖ sid_digest ‖ ":" ‖ rol ‖ ":" ‖ (prv or ""))`, where `sid_digest` is
what the website keeps of the room session (`plug_token.sid_digest`, never the session id itself), made with the website's own
key ring: the company-session ring in owner scope, the provider-session ring in provider scope. The lease token never
leaves the website and is never stored; its session row keeps exactly the digests the engine's own session routes
made (`ring.digest("session", token)` and `sha256(ring.digest("csrf", token))`), so every engine function that takes a
session runs unchanged. A new active ring key makes a new lease token, which `plug_open` notices (`ring_changed`).
"""
import hashlib
from typing import Mapping

from .keys import KeyRing


def lease_token(ring, sub, sid, rol, prv):
    """`sid` is the room session's digest, as the lease's row keeps it."""
    if not isinstance(ring, KeyRing):
        raise ValueError('A key ring is required.')
    return ring.digest('plug-lease', (sub + ':' + sid + ':' + rol + ':' + (prv or '')).encode('utf-8'))


def _csrf_hash(csrf):
    return hashlib.sha256(csrf.encode('utf-8')).hexdigest()


def owner_digests(company, lease_token):
    """(session digest, CSRF hash) of an owner-scope lease, as the company session routes made them."""
    return company.digest('session', lease_token), _csrf_hash(company.digest('csrf', lease_token))


def provider_digests(ring, lease_token):
    """(session digest, CSRF hash) of a provider-scope lease, as her sign-in made them."""
    value = lease_token.encode('utf-8')
    return ring.digest('session', value), _csrf_hash(ring.digest('csrf', value))


def lease_secrets_for(wiring, lease_row: Mapping):
    """The session digest and CSRF hash of an existing lease, made again from its row (for the Google callback that
    installs a permission with the issuing lease's own session). PlugRefused('lease_ended', 409) when the ring's active
    key has changed since the lease opened (its digests can no longer be made)."""
    from .plug_token import PlugRefused
    owner = lease_row['scope'] == 'owner'
    ring = wiring.company_settings.session_keys if owner else wiring.provider_ring
    token = lease_token(ring, str(lease_row['sub']), lease_row['sid'], lease_row['role'], lease_row['provider_id'])
    digests = owner_digests(wiring.company_settings, token) if owner else provider_digests(ring, token)
    if digests[0] != lease_row['session_digest']:
        raise PlugRefused('lease_ended', 409)
    return digests
