"""Chunk 03's handlers for a team member's key (contract `docs/room-plug.md` §8, §15.4; migration 070).

A team member's key (`client_staff`, a lease in provider scope) reaches four things more, only for its own provider: its
own hours (`hours.read`, and `hours.save` for `hours` and `contact_hours` only), finding its own bookings by reference and
by name, mobile or email (`bookings.find`), correcting a contact on its own bookings (`bookings.correct_contact`) and a link
for its own calendar while that calendar's connection needs approving again (`connections.link`). It never sees or changes
anyone's contact lines, inquiries or payments.

`plug_routes.handlers_from_lanes` lays these handlers over part A's and part B's (the last lane wins). A lease in owner
scope (the master, a client owner) runs the handler beneath unchanged; a lease in provider scope runs the provider
session's own database function through the provider login, never the company login (the staff invariant, §6). Each
provider-scope function answers its refusals as codes (070); the ones an owner key meets as raised engine errors answer
here with the owner's code and status (§15.4: "exactly the codes an owner key gets for the same case").

A person who is not live (archived, or a draft the master has not made live) is refused every write (`not_allowed`), here
as in `plug_open` (review S3): every write a team member's key reaches reads her person through the provider login first.
"""
from . import owner_operations as owner
from . import plug_actions as part_a
from . import plug_actions_b as part_b
from .appointment_facts import PAID_OUTSIDE
from .contact_correction import SupportChange
from .google_oauth import provider_calendar_resource
from .plug_catalogue import CATALOGUE
from .plug_filters import payments_only_with_payments
from .plug_token import PlugRefused
from .service_control import ControlError

STAFF = 'client_staff'
MAX_BIGINT = 2 ** 63
# The handlers beneath this lane's, as `plug_routes.handlers_from_lanes` lays them.
BENEATH = dict(part_a.HANDLERS) | dict(part_b.HANDLERS)
# The provider-scope functions' refusals an owner key meets as raised engine errors (`service_control.REFUSALS`, the
# engine's generic P0409, and the owner's unmade Google link): the same code and status for a team member's key.
OWNER_CODES = {'company_state_changed': 409, 'invalid_provider_profile': 422, 'provider_incomplete': 422,
               'unknown_provider': 404, 'read_too_large': 422, 'google_consent_unavailable': 409}
PROFILE_MEMBERS = ('hours', 'contact_hours', 'contact', 'answering_phone')


def _coded(value, success):
    """A provider-scope function's answer as an owner's: `not_allowed` is the plug's own refusal; the codes an owner key
    meets as raised errors answer with the owner's status (`_checked` turns them into the answer); anything else as
    `plug_routes.engine_answer` answers it."""
    code = value.get('code') if isinstance(value, dict) else None
    if code == 'not_allowed':
        raise PlugRefused('not_allowed', 403)
    if code in OWNER_CODES:
        raise ControlError(code, OWNER_CODES[code])
    return part_a._engine(value, success)


def _own(ctx):
    """Her person, her profile and her calendar's state (070's `staff_own_profile`, through the provider login)."""
    return _coded(part_a._staff_call(ctx, 'staff_own_profile'), {'ok'})[1]


def _live(own):
    """Review S3: a write only for a person who is live."""
    person = own.get('provider')
    if not isinstance(person, dict) or person.get('status') != 'active':
        raise PlugRefused('not_allowed', 403)
    return own


# ---------- the provider scope's own paths ----------

@part_a._checked('hours.read')
def _hours_read(ctx):
    """Her own person, as `hours.read` answers each person to an owner key: never her contact lines."""
    own = _own(ctx)
    person, saved = own.get('provider') or {}, own.get('profile') or {}
    return 200, {'providers': [{'id': person.get('id'), 'names': person.get('names'), 'status': person.get('status'),
                                'revision': saved.get('revision'), 'hours': saved.get('hours'),
                                'contact_hours': saved.get('contact_hours')}]}


@part_a._checked('hours.save')
def _hours_save(ctx):
    """Her own profile at its revision: only `hours` and `contact_hours` may change; a contact line left out is kept as
    saved and one that is sent must be the saved one (`plug_features.filled_profile`); 070's save checks it all again
    under its own lock, and there, as before 083, a profile without `hours` and `contact_hours` answers
    `invalid_provider_profile` (her own Hours save always sends both)."""
    from .plug_features import filled_profile, profile_changes, require
    body = part_a._model(part_a.ProfileSave, ctx.body)
    if body.provider != ctx.claims.prv:
        raise PlugRefused('not_allowed', 403)
    if body.operation_id.int == 0 or int(body.revision) >= MAX_BIGINT:
        raise PlugRefused('invalid_request', 422)
    sent = owner.parsed_profile(body.profile)
    own = _live(_own(ctx))
    saved = own.get('profile')
    if not isinstance(saved, dict):
        raise ControlError('unknown_provider', 404)
    part_a._same_revision(saved, body.revision)
    whole = {name: saved.get(name) for name in PROFILE_MEMBERS}
    require(profile_changes(whole, filled_profile(whole, sent)), 'hours.save', ctx.features)
    value = part_a._staff_call(ctx, 'staff_own_profile_save', body.operation_id, body.provider, int(body.revision), sent,
                               body.reason)
    status, answer = _coded(value, {'saved'})
    return status, {name: answer[name] for name in ('saved', 'provider_id', 'revision') if name in answer}


@part_b._checked('bookings.find')
def _find(ctx):
    """By booking number as part A finds it; by reference (070's `studio_booking_lookup` in provider scope: her own
    provider's bookings, no payment observations and no count of open payment cases) or by mobile, email or name (070's `plug_booking_search`: her own
    provider's bookings, one access record `searched` per search)."""
    if 'number' in ctx.body:
        return BENEATH['bookings.find'](ctx)
    if 'reference' in ctx.body:
        body = part_a._model(part_a.BookingLookup, ctx.body)
        status, answer = part_a._booking_read(part_a._engine(
            part_a._staff_call(ctx, 'studio_booking_lookup', body.reference), {'ok'}))
        # A team member's key never holds `payments.see` (review S7, security review 03 S-2): no observations and no count
        # of open payment cases, whatever its features say.
        return status, payments_only_with_payments(answer, frozenset()) if status == 200 else answer
    body = part_a._model(part_b.Search, ctx.body)
    value = part_a._staff_call(ctx, 'plug_booking_search', body.mobile, body.email,
                               body.name.strip() if body.name is not None else None)
    return part_a._engine(value, {'ok'})


@part_a._checked('bookings.correct_contact')
def _correct_contact(ctx):
    """The owner's contact correction (part A), on her own provider's bookings, for a person who is live: the same proof
    rule (a booking paid online names its verified payment), caps and per-phone limit, in 070's provider scope."""
    body = part_a._model(SupportChange, ctx.body | {'action': 'contact_correction'})
    _live(_own(ctx))
    if body.verified_payment_id is None:
        saved = part_a._staff_call(ctx, 'studio_booking_lookup', body.reference)
        status, found = part_a._engine(saved, {'ok'})
        if status != 200 or found.get('payment_method') not in PAID_OUTSIDE:
            raise PlugRefused('invalid_request', 422)
    value = part_a._staff_call(ctx, 'studio_support_change', body.operation_id, body.reference, body.expected_revision,
                               body.action, body.reason, body.verified_payment_id,
                               str(body.email) if body.email is not None else None, body.phone)
    return part_a._woken(ctx, _coded(value, {'contact_corrected'}))


@part_a._checked('connections.link')
def _connections_link(ctx):
    """A one-time link for her own calendar while its connection needs approving again, never for a booking's repair
    (070's `staff_resource_connect_link`, whose parent is her lease's provider session); the link and its approval end
    with her lease, and Google's answer is installed at once with her own session (contract §15.2)."""
    from .serialization import fingerprint
    if ctx.body.get('reference') is not None:
        raise PlugRefused('not_allowed', 403)
    body = part_a._model(part_a.GoogleLink, {name: value for name, value in ctx.body.items() if name != 'reference'})
    own = _live(_own(ctx))
    calendar = own.get('calendar')
    if (body.resource != provider_calendar_resource(ctx.claims.prv) or not isinstance(calendar, dict)
            or calendar.get('resource') != body.resource or calendar.get('reconnect_required') is not True):
        raise PlugRefused('not_allowed', 403)
    if body.operation_id.int == 0:
        raise ControlError('google_consent_unavailable', 422)
    resources = owner._resources(ctx.wiring.studio)
    secret = resources.cipher.ring.digest('google-consent:connect-link', str(body.operation_id).encode())
    access = resources.cipher.ring.digest('google-consent:connect-access', secret.encode())
    data = {'operation_id': str(body.operation_id), 'resource': body.resource, 'reason': body.reason.strip()}
    value = part_a._staff_call(ctx, 'staff_resource_connect_link', body.operation_id, body.resource, data['reason'],
                               access, fingerprint(data))
    status, answer = _coded(value, {'ok'})
    from .configuration import origin
    return status, {'id': answer.get('id'), 'expires_at': answer.get('expires_at'),
                    'connect_link': origin() + '/company/google-repair#connect=' + str(body.operation_id) + '.' + secret}


OWN = {'hours.read': _hours_read, 'hours.save': _hours_save, 'bookings.find': _find,
       'bookings.correct_contact': _correct_contact, 'connections.link': _connections_link}


def _live_write(beneath):
    """A write the key already had (move, cancel, time off, `site.retry`): her person live first (review S3)."""
    def handle(ctx):
        _live(_own(ctx))
        return beneath(ctx)
    return handle


def _laid_over(action, own):
    """Provider scope runs `own`; every other scope the handler beneath, unchanged."""
    beneath = BENEATH[action]

    def handle(ctx):
        if ctx.scope == 'provider':
            return own(ctx)
        return beneath(ctx)
    handle.__name__ = action.replace('.', '_')
    handle.__doc__ = own.__doc__
    return handle


# Every write a team member's key reaches checks her person; the five actions above run their own provider-scope path.
_WRITES = sorted(name for name, rule in CATALOGUE.items()
                 if rule.kind == 'write' and STAFF in rule.roles and rule.scope == 'any' and name not in OWN)
HANDLERS = {name: _laid_over(name, OWN.get(name) or _live_write(BENEATH[name])) for name in sorted(OWN) + _WRITES}
