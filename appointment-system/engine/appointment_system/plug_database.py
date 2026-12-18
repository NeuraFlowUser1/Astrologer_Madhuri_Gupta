"""The plug's own database functions (migration 062), called through the company login.

Every call is one transaction of its own through `ControlDatabase.call`, which checks the installation's company caller
first. Times are passed as NumericDates (seconds) and stored as timestamps; nothing here returns a session or a key.
"""
from datetime import datetime, timezone
from uuid import UUID

from psycopg.types.json import Jsonb


def instant(value):
    """A NumericDate as a timestamp (None stays None)."""
    return None if value is None else datetime.fromtimestamp(value, timezone.utc)


def _uuid(value):
    return None if value is None else str(UUID(str(value)))


class PlugDatabase:
    def __init__(self, company):
        self.company = company

    def open(self, *, jti_digest, sub, role, provider, grants, sid, sst, sxp, auth_time, amr, action, operation_id,
             claim_id, reference, case_id, resource, session_digest, csrf_hash, document, profile_provider, kids,
             revision=None):
        """`plug_open` (062): {code:'ok', lease_id, scope, format} or {code, retry_after?}. `sid` is the room session's
        digest, `sst` its start; `kids` the website's configured room-key thumbprints; `revision` the revision a
        settings or profile save names."""
        return self.company.call(
            'SELECT appointment_system.plug_open(%s::text,%s::uuid,%s::text,%s::text,%s::text[],%s::text,%s::timestamptz,'
            '%s::timestamptz,%s::timestamptz,%s::text[],%s::text,%s::uuid,%s::uuid,%s::uuid,%s::uuid,%s::text,%s::text,'
            '%s::text,%s::jsonb,%s::text,%s::text[],%s::bigint)',
            (jti_digest, sub, role, provider, None if grants is None else list(grants), sid, instant(sst), instant(sxp),
             instant(auth_time), list(amr) if amr else None, action, _uuid(operation_id), _uuid(claim_id),
             _uuid(reference), _uuid(case_id), resource, session_digest, csrf_hash,
             None if document is None else Jsonb(document), profile_provider, list(kids), revision))

    def record(self, jti_digest, outcome):
        """`plug_record` (062): the action's outcome on the request's record."""
        self.company.call('SELECT appointment_system.plug_record(%s::text,%s::text)', (jti_digest, outcome))

    def sign_out(self, *, jti_digest, sub, role, provider, sid, amr, auth_time, kids):
        """`plug_sign_out` (062): {code:'signed_out'} or a refusal."""
        return self.company.call(
            'SELECT appointment_system.plug_sign_out(%s::text,%s::uuid,%s::text,%s::text,%s::text,%s::timestamptz,'
            '%s::text[],%s::text[])',
            (jti_digest, sub, role, provider, sid, instant(auth_time), list(amr) if amr else None, list(kids)))

    def end_lease(self, lease_id, reason):
        """`plug_end_lease` (062): after an engine refusal, `engine_refused`."""
        self.company.call('SELECT appointment_system.plug_end_lease(%s::uuid,%s::text)', (_uuid(lease_id), reason))
