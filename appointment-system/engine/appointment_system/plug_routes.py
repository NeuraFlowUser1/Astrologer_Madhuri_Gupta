"""The plug's address, `POST /api/plug/v1/<action>` (contract `docs/room-plug.md` §1, §4, §5, §9, §16, §19).

`PlugBoundary` (outermost middleware, `/api/plug/*` only) answers as an unknown address while the plug is not
configured, checks the request's shape and body limit, and adds the private headers to every answer. The route then
runs the contract's order of checks: the token and every claim (`plug_token`), role, features and body (Python), then
the database (`plug_open`), the action's handler, and `plug_record`. Everything before the database touches no
database. The room's signed request is the website's only evidence of who is acting (RD-48): the website still
enforces the role, the provider filter and the features itself, in Python and in `plug_open`. A refusal is exactly `{"code": …}` (plus
`retry_after` for `please_wait`); the failure limiter answers `please_wait` for failing requests that are not correctly
signed once 30 failures were seen within a minute.

Interfaces for the other lanes (the build map's §4.1): `PlugContext` is handed to every action handler, `PlugWiring`
carries what the handlers may use, `Handler` maps a context to an answer `(status, body)`, and `engine_answer` turns an
engine function's answer into the contract's answer. `supported_actions(wiring)` names the actions this website takes.
"""
import json
import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from uuid import UUID

from .plug_token import PlugRefused

# The engine's refusals the plug passes on (contract §19), with their HTTP status; moved here from the provider
# portal's routes. Date and input refusals answer 422, conflicts 409.
UNPROCESSABLE = frozenset({'invalid_change', 'invalid_calendar_date', 'invalid_local_time', 'invalid_request',
                           'invalid_cursor', 'invalid_closure', 'invalid_resource',
                           # 069/070 (build map request M-3): a save the public read's size limit refuses.
                           'read_too_large'})
CONFLICT = frozenset({'appointment_unavailable', 'booking_unavailable', 'revision_changed', 'request_conflict',
                      'time_unavailable', 'time_already_reserved', 'late_reschedule_used', 'original_time_passed',
                      'timezone_changed', 'upgrade_required', 'original_time_review_required', 'resource_unavailable',
                      'service_unavailable', 'closure_not_found', 'support_verification_unavailable', 'support_wait',
                      # Chunk 04 (078, A2, RD-89): `direct_limit_reached` is no longer an engine answer.
                      'item_unavailable', 'refund_not_verified', 'resource_not_verified',
                      'record_unavailable', 'check_running', 'consent_unavailable', 'consent_changed',
                      'cancel_not_started', 'cancel_too_late', 'retry_unavailable', 'retry_wait'})
# The engine's answer when it no longer accepts the lease's session.
SESSION_REFUSED = frozenset({'access_unavailable'})


@dataclass(frozen=True, repr=False)
class PlugWiring:
    """What the plug's route and its handlers use. `portal_store` is the provider login's store (not the payment
    provider's ingress store); `provider_ring` the provider-session key ring; `studio` the Google services. Chunk 04:
    `messages` the host's MSG91 connector and message mode for the channel actions (`plug_actions_messages.MessageHost`,
    None without that module), `turnstile` the host's "are you a person" check (`turnstile.Turnstile`, None without a
    usable value) for `site.state`'s `direct_unguarded`."""
    config: Any = field(repr=False)
    company_settings: Any = field(repr=False)
    company: Any = field(repr=False)
    portal_store: Any = field(repr=False)
    provider_ring: Any = field(repr=False)
    studio: Any = field(repr=False)
    publisher: Any = field(repr=False)
    wake: Any = field(repr=False)
    release: str
    handlers: Mapping[str, Callable] = field(repr=False)
    messages: Any = field(default=None, repr=False)
    turnstile: Any = field(default=None, repr=False)


@dataclass(frozen=True, repr=False)
class PlugContext:
    """One checked request, handed to its action's handler.

    `features` the key's effective features (None: the master); `scope` 'owner', 'provider' or None (no lease);
    `session` and `csrf` the lease's session digest and CSRF hash (what the engine functions take); `client` the
    Google client id in owner scope, 'provider' in provider scope; `place` the marker origin the 060 functions expect
    (the website origin + '/company/booking-support' in owner scope, + '/studio' in provider scope); `settings_format`
    1, 2 or 3."""
    claims: Any
    rule: Any
    body: dict
    features: frozenset | None
    scope: str | None
    lease_id: UUID | None
    session: str | None = field(repr=False)
    csrf: str | None = field(repr=False)
    client: str
    place: str
    settings_format: int
    wiring: PlugWiring = field(repr=False)


Answer = tuple
Handler = Callable[[PlugContext], Answer]


def engine_answer(value, success):
    """An engine function's answer as the contract's answer: its own body with 200 when its `code` is a success
    code; 422 or 409 with exactly `{"code"}` for the engine's input and conflict refusals; `lease_ended` (the route
    ends the lease) when the engine no longer accepts the lease's session; anything else `plug_unavailable`."""
    code = value.get('code') if isinstance(value, dict) else None
    if type(code) is not str:
        raise PlugRefused('plug_unavailable', 503)
    if code in success:
        return 200, value
    if code in SESSION_REFUSED:
        raise PlugRefused('lease_ended', 409)
    if code in UNPROCESSABLE:
        return 422, {'code': code}
    if code in CONFLICT:
        return 409, {'code': code}
    raise PlugRefused('plug_unavailable', 503)


# ---------- the answers ----------

STATUS = {'plug_refused': 401, 'plug_shut': 403, 'not_allowed': 403, 'sign_in_required': 403, 'lease_ended': 409,
          'settings_format_old': 409, 'please_wait': 429, 'plug_unavailable': 503, 'invalid_request': 422,
          'request_conflict': 409, 'company_state_changed': 409}
HEADERS = ((b'cache-control', b'private, no-store'), (b'referrer-policy', b'no-referrer'),
           (b'x-content-type-options', b'nosniff'), (b'x-robots-tag', b'noindex, nofollow'))
REPLACED = frozenset(name for name, _ in HEADERS)
PLUG_PREFIX = '/api/plug/'
UNKNOWN_PATH = '/api/plug-unknown'
SUPPORT_PLACE = '/company/booking-support'
PROVIDER_PLACE = '/studio'
OUTCOME = re.compile(r'[a-z][a-z0-9_]{1,63}\Z')
UUID_TEXT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')
REVISION = re.compile(r'[1-9][0-9]{0,18}\Z')
# A provider's calendar resource, the only kind a client owner may ask a link for (room map §9.6 rule 3).
CALENDAR = re.compile(r'calendar(?:_[a-z0-9][a-z0-9-]{0,79})?\Z')
log = logging.getLogger('booking.plug')


def refusal(code, retry_after=None):
    """The contract's refusal answer: (status, body, extra headers)."""
    body = {'code': code}
    headers = {}
    if code == 'please_wait':
        body['retry_after'] = max(1, int(retry_after or 1))
        headers['Retry-After'] = str(body['retry_after'])
    return STATUS.get(code, 503), body, headers


class FailureLimiter:
    """Failed requests seen by this running instance (§5): once `limit` failures fall within `window` seconds,
    further failing requests that are not correctly signed answer `please_wait`."""

    def __init__(self, limit=30, window=60, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.seen = deque()
        self.lock = threading.Lock()

    def answer(self, error):
        """Notes one failure and says how it is answered: (status, body, headers)."""
        with self.lock:
            now = self.clock()
            while self.seen and self.seen[0] <= now - self.window:
                self.seen.popleft()
            wait = None
            if not error.signed and len(self.seen) >= self.limit:
                wait = max(1, int(self.seen[0] + self.window - now + 0.999))
            if error.status in (401, 403):
                self.seen.append(now)
        if wait is not None:
            return refusal('please_wait', wait)
        return refusal(error.code, error.retry_after)


LIMITER = FailureLimiter()


def plug_path(path):
    return type(path) is str and path.startswith(PLUG_PREFIX)


def _content_type(headers):
    values = [value for name, value in headers if name.lower() == b'content-type']
    if len(values) != 1:
        return False
    parts = [part.strip().lower() for part in values[0].split(b';')]
    return parts[0] == b'application/json' and all(part in (b'charset=utf-8', b'charset="utf-8"') for part in parts[1:])


def _encoding(headers):
    values = [value for name, value in headers if name.lower() == b'content-encoding']
    return not values or (len(values) == 1 and values[0].strip().lower() == b'identity')


class PlugBoundary:
    """For `/api/plug/*` only (every other path untouched): while the plug is not configured, the request goes on as
    a request for an address this application does not have (its answer to `POST /api/plug-unknown`, decided before
    the body is read); otherwise the request shape (method, no query string, the content type and encoding, the
    action path) and the body limit are checked here, the body bytes handed on, and every answer gets the private
    headers."""

    def __init__(self, app, wiring=None, limiter=None):
        self.app, self.wiring, self.limiter = app, wiring, limiter or LIMITER

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not plug_path(scope['path']):
            return await self.app(scope, receive, send)
        if self.wiring is None:
            unknown = dict(scope, path=UNKNOWN_PATH, raw_path=UNKNOWN_PATH.encode('ascii'))
            return await self.app(unknown, receive, send)

        async def private_send(message):
            if message['type'] == 'http.response.start':
                message = dict(message)
                message['headers'] = [(name, value) for name, value in message.get('headers', [])
                                      if name.lower() not in REPLACED] + list(HEADERS)
            await send(message)

        from .plug_body import body_limit
        from .plug_token import action_of
        action = action_of(scope['path'])
        headers = scope.get('headers', [])
        if (scope['method'] != 'POST' or scope.get('query_string', b'') or action is None
                or not _content_type(headers) or not _encoding(headers)):
            return await self._refuse(scope, receive, private_send)
        limit = body_limit(action)
        body = bytearray()
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            body.extend(message.get('body', b''))
            if len(body) > limit:
                return await self._refuse(scope, receive, private_send)
            if not message.get('more_body', False):
                break
        sent = False

        async def bounded_receive():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
            return await receive()
        return await self.app(scope, bounded_receive, private_send)

    async def _refuse(self, scope, receive, send):
        from fastapi.responses import JSONResponse
        status, body, headers = self.limiter.answer(PlugRefused('plug_refused', 401))
        return await JSONResponse(body, status, headers=headers)(scope, receive, send)


# ---------- the order of checks ----------

def supported_actions(wiring):
    """The actions this website takes: those with a handler, and `plug.sign_out`, which the route runs itself."""
    from .plug_catalogue import CATALOGUE
    return frozenset(name for name in CATALOGUE if name in wiring.handlers or name == 'plug.sign_out')


def _uuid_member(body, name):
    value = body.get(name)
    if value is None:
        return None
    if type(value) is not str or not UUID_TEXT.fullmatch(value) or UUID(value).int == 0:
        raise PlugRefused('plug_refused', 401)
    return value


def _text_member(body, name):
    value = body.get(name)
    if value is not None and type(value) is not str:
        raise PlugRefused('plug_refused', 401)
    return value


def own_body(action, body):
    """The plug's own action's body, exactly (§15.1): `plug.sign_out` takes `{}`."""
    if action == 'plug.sign_out' and body:
        raise PlugRefused('plug_refused', 401)


def lane_module(name):
    """Another lane's module of this package (`plug_actions`, `plug_filters`), or None when it is not installed; any
    other missing import is raised."""
    import importlib
    try:
        return importlib.import_module('.' + name, __package__)
    except ModuleNotFoundError as error:
        if error.name != __package__ + '.' + name:
            raise
        return None


def lane_body(rule, claims, body):
    """The actions' own body checks at step 6, when their modules are installed: the shapes (`plug_actions.check_body`,
    contract §15.1; part B's actions and forms through `plug_actions_b.check_request`, with `site.retry`'s item rule,
    room map §9.6 rule 4; chunk 04's channel actions through `plug_actions_messages.check_body`) and the agency-copy
    check (`plug_filters.names_agency`, §17)."""
    actions, filters = lane_module('plug_actions'), lane_module('plug_filters')
    part_b, messages = lane_module('plug_actions_b'), lane_module('plug_actions_messages')
    if messages is not None and rule.name in messages.SHAPES:
        messages.check_body(rule.name, body)
    elif part_b is not None and rule.name in part_b.SHAPES:
        part_b.check_request(rule.name, claims, body)
    elif actions is not None and rule.name in actions.SHAPES:
        actions.check_body(rule.name, body)
    if filters is not None and claims.rol != 'master' and filters.names_agency(rule.name, body):
        raise PlugRefused('not_allowed', 403)


@dataclass(frozen=True)
class Facts:
    """What `plug_open` learns from the body: the operation, the booking it concerns, the named resource, and the
    new document or profile of a save with the revision it names."""
    operation_id: str | None
    claim_id: str | None
    reference: str | None
    case_id: str | None
    resource: str | None
    document: Any
    profile_provider: str | None
    revision: int | None = None


# The saves that carry a document (`settings`) or one person's profile (`provider`, `profile`), room map §9.3.
DOCUMENT_SAVES = frozenset({'fees.save', 'website.save'})
PROFILE_SAVES = frozenset({'hours.save', 'website.save'})


def saved_profile(document):
    """A profile save's document as the handler saves it (`settings.provider_profile`, the parser
    `owner_operations.parsed_profile` runs), so `plug_open` judges the very document the engine saves (chunk 02's
    security review L5; chunk 01's M3 did the same for settings). A profile the parser refuses goes as it is: the
    handler refuses it before anything is saved."""
    from .errors import Rejected
    from .settings import provider_profile
    try:
        return provider_profile(document)
    except Rejected:
        return document


def body_facts(rule, claims, body):
    """Step 6's body rules: the members `plug_open` needs, well formed (else `invalid_request`), and nothing named
    outside the role (else `not_allowed`): no client action names the agency copy (`agency_sheet`) or the record role
    `agency`; a staff closure names only the staff member's own provider (never `*`); a client owner's connection
    link names only a provider's calendar (room map §9.6 rule 3; `plug_open` and the handler check the rest).
    Malformed members are `plug_refused`."""
    own_body(rule.name, body)
    lane_body(rule, claims, body)
    resource = _text_member(body, 'resource')
    if rule.name == 'bookings.close_time':
        resource = _text_member(body, 'resource_id')
    if rule.name == 'site.retry':
        # The item key decides the feature in `plug_open` too (room map §9.6 rule 4).
        resource = _text_member(body, 'item')
    if claims.rol != 'master' and resource in ('agency_sheet', 'agency'):
        raise PlugRefused('not_allowed', 403)
    if claims.rol == 'client_staff' and rule.name == 'bookings.close_time' and resource != claims.prv:
        raise PlugRefused('not_allowed', 403)
    # Chunk 04 (B6): a team member's closure is public only as her own leave (`away`), never the website's closed day.
    public = body.get('public') if rule.name == 'bookings.close_time' else None
    if claims.rol == 'client_staff' and isinstance(public, dict) and public.get('kind') != 'away':
        raise PlugRefused('not_allowed', 403)
    if claims.rol == 'client_owner' and rule.name == 'connections.link' and not CALENDAR.fullmatch(resource or ''):
        raise PlugRefused('not_allowed', 403)
    from .google_oauth import provider_calendar_resource
    # 070 (contract §15.4): a team member's key asks a link only for its own provider's calendar, never for a booking's
    # repair, and saves only its own person's hours (`plug_open` and the handler check the rest).
    if claims.rol == 'client_staff' and rule.name == 'connections.link' and (
            body.get('reference') is not None or resource != provider_calendar_resource(claims.prv)):
        raise PlugRefused('not_allowed', 403)
    if claims.rol == 'client_staff' and rule.name == 'hours.save' and _text_member(body, 'provider') != claims.prv:
        raise PlugRefused('not_allowed', 403)
    document, provider, revision = None, None, None
    if rule.name in DOCUMENT_SAVES | PROFILE_SAVES:
        # One part per request: the document, or one person's profile with that person (website.save takes either).
        if rule.name in DOCUMENT_SAVES and 'settings' in body:
            document, readable = body['settings'], True
        elif rule.name in PROFILE_SAVES and 'profile' in body:
            document, provider = saved_profile(body['profile']), _text_member(body, 'provider')
            readable = provider is not None
        else:
            readable = False
        named = body.get('revision')
        if (not readable or document is None or type(named) is not str or not REVISION.fullmatch(named)
                or int(named) >= 2 ** 63):
            raise PlugRefused('plug_refused', 401)
        revision = int(named)
    return Facts(_uuid_member(body, 'operation_id'), _uuid_member(body, 'claim_id'), _uuid_member(body, 'reference'),
                 _uuid_member(body, 'case_id'), resource, document, provider, revision)


def lease_digests(wiring, claims, scope):
    """The session digest and CSRF hash the request's lease carries (§9.1), made from the room session's digest."""
    from .plug_leases import lease_token, owner_digests, provider_digests
    from .plug_token import sid_digest
    if scope == 'owner':
        ring = wiring.company_settings.session_keys
        return owner_digests(wiring.company_settings, lease_token(ring, claims.sub, sid_digest(claims.sid), claims.rol,
                                                                  claims.prv))
    if wiring.provider_ring is None or wiring.portal_store is None:
        raise PlugRefused('plug_unavailable', 503)
    token = lease_token(wiring.provider_ring, claims.sub, sid_digest(claims.sid), claims.rol, claims.prv)
    return provider_digests(wiring.provider_ring, token)


def control_answer(error):
    """An engine ControlError as the contract's answer: a rejected session ends the lease (`lease_ended`); the
    engine's own input and conflict refusals pass through as exactly their code; anything else `plug_unavailable`."""
    from .service_control import REFUSALS
    if error.code == 'company_session_required':
        raise PlugRefused('lease_ended', 409)
    if error.code == 'invalid_company_request':
        return 422, {'code': 'invalid_request'}
    known = {code for code, _, _ in REFUSALS.values()} | {'company_state_changed'}
    if error.code in known and error.status in (404, 409, 422):
        return error.status, {'code': error.code}
    raise PlugRefused('plug_unavailable', 503)


def _run(handler, context):
    from .errors import Rejected
    from .service_control import ControlError
    try:
        status, body = handler(context)
    except PlugRefused:
        raise
    except ControlError as error:
        return control_answer(error)
    except Rejected as error:
        if 400 <= error.status < 500:
            return 422, {'code': 'invalid_request'}
        raise PlugRefused('plug_unavailable', 503) from None
    except Exception:
        # StorageUnavailable, BudgetExpired or a failure nobody foresaw: never its text, only the code.
        raise PlugRefused('plug_unavailable', 503) from None
    if type(status) is not int or not isinstance(body, dict):
        raise PlugRefused('plug_unavailable', 503)
    return status, body


def outcome_of(status, body):
    code = body.get('code')
    if type(code) is str and OUTCOME.fullmatch(code):
        return code
    return 'ok' if status < 400 else 'refused'


def _note(digest, action, outcome):
    log.info(json.dumps({'jti': digest, 'action': action, 'outcome': outcome}, separators=(',', ':')))


def _sign_out(database, claims, kids):
    from .plug_token import sid_digest
    value = database.sign_out(jti_digest=claims.jti_digest, sub=claims.sub, role=claims.rol, provider=claims.prv,
                              sid=sid_digest(claims.sid), amr=claims.amr, auth_time=claims.auth_time, kids=kids)
    code = value.get('code') if isinstance(value, dict) else None
    if code == 'signed_out':
        return 200, {'code': 'signed_out'}
    raise PlugRefused(code if code in STATUS else 'plug_unavailable', STATUS.get(code, 503))


def _open(wiring, database, rule, claims, facts, kids):
    from .plug_catalogue import effective, scope_for
    from .plug_token import sid_digest
    scope = scope_for(rule, claims.rol)
    digest, csrf = lease_digests(wiring, claims, scope) if scope is not None else (None, None)
    opened = database.open(
        jti_digest=claims.jti_digest, sub=claims.sub, role=claims.rol, provider=claims.prv, grants=claims.grt,
        sid=sid_digest(claims.sid), sst=claims.sst, sxp=claims.sxp, kids=kids, auth_time=claims.auth_time,
        amr=claims.amr, action=claims.axn, operation_id=facts.operation_id, claim_id=facts.claim_id,
        reference=facts.reference, case_id=facts.case_id, resource=facts.resource, session_digest=digest,
        csrf_hash=csrf, document=facts.document, profile_provider=facts.profile_provider, revision=facts.revision)
    code = opened.get('code') if isinstance(opened, dict) else None
    if code != 'ok':
        if code in STATUS:
            raise PlugRefused(code, STATUS[code], opened.get('retry_after'))
        raise PlugRefused('plug_unavailable', 503)
    origin = wiring.config.origin
    return PlugContext(
        claims=claims, rule=rule, body=None, features=effective(claims.grt), scope=scope,
        lease_id=UUID(opened['lease_id']) if opened.get('lease_id') else None, session=digest, csrf=csrf,
        client=wiring.company_settings.google_client_id if scope == 'owner' else 'provider',
        place=origin + (PROVIDER_PLACE if scope == 'provider' else SUPPORT_PLACE),
        settings_format=opened.get('format'), wiring=wiring)


def handle(wiring, limiter, *, method, path, query, authorization, body, now):
    """One request, steps 4-9 of §4: (status, body, extra headers)."""
    from dataclasses import replace
    from .connection import StorageUnavailable
    from .plug_catalogue import CATALOGUE, check_allowed
    from .plug_database import PlugDatabase
    from .plug_token import verify_request
    from .request_budget import BudgetExpired
    from .service_control import ControlError
    try:
        claims, decoded = verify_request(wiring.config, method=method, path=path, query=query,
                                         authorization=authorization, body=body, now=now)
    except PlugRefused as error:
        return limiter.answer(error)
    rule = CATALOGUE[claims.axn]
    database = PlugDatabase(wiring.company)
    kids = sorted(wiring.config.keys)
    context = None
    try:
        try:
            if claims.axn not in supported_actions(wiring):
                raise PlugRefused('plug_refused', 401)
            check_allowed(rule, claims)
            facts = body_facts(rule, claims, decoded)
            if wiring.company is None or wiring.company_settings is None:
                raise PlugRefused('plug_unavailable', 503)
            if rule.name == 'plug.sign_out':
                status, answer = _sign_out(database, claims, kids)
                _note(claims.jti_digest, claims.axn, 'signed_out')
                return status, answer, {}
            context = replace(_open(wiring, database, rule, claims, facts, kids), body=decoded)
            status, answer = _run(wiring.handlers[rule.name], context)
        except (StorageUnavailable, BudgetExpired, ControlError):
            raise PlugRefused('plug_unavailable', 503) from None
    except PlugRefused as error:
        error.signed = True
        if error.code == 'lease_ended' and context is not None and context.lease_id is not None:
            try:
                database.end_lease(context.lease_id, 'engine_refused')
            except Exception:
                log.warning(json.dumps({'jti': claims.jti_digest, 'action': claims.axn, 'outcome': 'lease_end_failed'}))
        if context is not None:
            _record(database, claims, error.code)
        _note(claims.jti_digest, claims.axn, error.code)
        return limiter.answer(error)
    outcome = outcome_of(status, answer)
    _record(database, claims, outcome)
    _note(claims.jti_digest, claims.axn, outcome)
    return status, answer, {}


def _record(database, claims, outcome):
    try:
        database.record(claims.jti_digest, outcome)
    except Exception:
        log.warning(json.dumps({'jti': claims.jti_digest, 'action': claims.axn, 'outcome': 'record_failed'}))


def handlers_from_lanes():
    """Every handler: the actions' (`plug_actions`), with part B's (`plug_actions_b`) laid over them (its new actions,
    and the part A actions it extends), and chunk 03's staff handlers (`plug_actions_staff`) over both (a team member's
    key in its own provider scope; every other key runs the handler beneath unchanged), and chunk 04's channel actions
    (`plug_actions_messages`, the master's only); `plug.sign_out` is the route's own."""
    handlers = {}
    for name in ('plug_actions', 'plug_actions_b', 'plug_actions_staff', 'plug_actions_messages'):
        module = lane_module(name)
        if module is not None:
            handlers.update(module.HANDLERS)
    return handlers


def host_messages(environment, *, development=None):
    """The host's MSG91 connector and message mode for the channel actions (chunk 04, plan C3), built as `hosting.py`
    and `tools.messages` build them (`msg91.host_msg91`, `message_mode.message_mode`); None while
    `plug_actions_messages` is not installed."""
    messages = lane_module('plug_actions_messages')
    if messages is None:
        return None
    from .message_mode import message_mode
    from .msg91 import host_msg91
    return messages.MessageHost(host_msg91(environment)[0], message_mode(environment, development=development))


def host_turnstile(environment):
    """The host's "are you a person" check when its value is there and usable (a published test secret never is in
    production, C20), else None: `site.state`'s `direct_unguarded` (chunk 04, plan D4)."""
    from .turnstile import Turnstile
    turnstile = Turnstile.from_environment(environment)
    return turnstile if turnstile is not None and turnstile.usable else None


def wiring_from_environment(environment, *, company_settings, company, portal_store, studio, publisher, wake, release,
                            development=None):
    """The plug's wiring, or None while the plug is not configured (its two hosting values, §21). `development`
    as `hosting.py` passes it to the message mode."""
    from .plug_config import config_from_environment
    from .secret_configuration import ring
    config = config_from_environment(environment)
    if config is None:
        return None
    try:
        provider_ring = ring(environment, 'BOOKING_PROVIDER_SESSION_KEYS', 'provider-session')
    except Exception:
        provider_ring = None
    return PlugWiring(config, company_settings, company, portal_store, provider_ring, studio, publisher, wake, release,
                      handlers_from_lanes(), host_messages(environment, development=development),
                      host_turnstile(environment))


def add_plug_routes(app, wiring, limiter=None):
    """The route `POST /api/plug/v1/{action}` when the plug is configured; nothing otherwise (every `/api/plug/*`
    address then answers as an unknown one, through PlugBoundary)."""
    if wiring is None:
        return
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    limiter = limiter or LIMITER

    @app.post('/api/plug/v1/{action}', include_in_schema=False)
    async def plug(request: Request, action: str):
        body = await request.body()
        try:
            status, answer, headers = await run_in_threadpool(
                handle, wiring, limiter, method=request.method, path=request.url.path,
                query=request.scope.get('query_string', b''), authorization=request.headers.get('authorization'),
                body=body, now=int(time.time()))
        except Exception:
            status, answer, headers = refusal('plug_unavailable')
        return JSONResponse(answer, status, headers=headers)
