"""The handlers of the room's plug, part A (contract `docs/room-plug.md` §15.2), except the plug's own action
(`plug.sign_out`, in `plug_routes`).

`plug_routes` calls a handler only after the token, the claims, the role, the features, the body and `plug_open` (the
lease, the limits, the member rules and the settings format) have passed. A handler then checks its body (§15.1), makes
the engine call of its row through the company login (owner scope: the lease's company session and the support marker)
or the provider login (provider scope: the lease's provider session and the provider marker), and answers
`(status, body)`: the engine's answer passed through (minus nothing the engine did not add: no session or CSRF value is
ever added), with the filters of §7 and §17. A contract refusal is a `PlugRefused`; an engine refusal stays the
engine's (`plug_routes.engine_answer` for the coded answers, `ControlError` for the raised ones).

The actions follow the room's screens one to one (room map §9.2, RD-57): a merged action takes one of a few body forms
(`SHAPES` lists the forms), and each form keeps the engine call of the action it replaced.

The staff invariant (§6): a provider-scope handler never touches `wiring.company`; an owner-only handler refuses any
other scope before any call.
"""
import re
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import owner_operations as owner
from . import read_budget
from . import settings as format_3
from .appointment_facts import PAID_OUTSIDE
from .errors import Rejected
from .contact_correction import SupportChange
from .google_oauth import provider_calendar_resource
from .plug_filters import names_agency, payments_only_with_payments, without_history
from .plug_token import PlugRefused
from .serialization import text as bounded_text
from .service_control import ControlError
from .studio_appointments import AppointmentDetail, BookingLookup, CancelAppointment, RescheduleAppointment
from .studio_calendar import CalendarAction, CalendarDay, CalendarMonth, CloseTime, ReopenTime

# ---------- body shapes (contract §15.1) ----------

UUID_TEXT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
TIME_TEXT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-9]{2})')
DATE_TEXT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
REVISION_TEXT = re.compile(r'[1-9][0-9]{0,18}')


def _kind_fits(kind, value):
    if kind == 'uuid':
        return type(value) is str and UUID_TEXT.fullmatch(value) is not None
    if kind == 'time':
        return type(value) is str and TIME_TEXT.fullmatch(value) is not None
    if kind == 'date':
        return type(value) is str and DATE_TEXT.fullmatch(value) is not None
    if kind == 'revision':
        return type(value) is str and REVISION_TEXT.fullmatch(value) is not None
    if kind == 'int':
        return type(value) is int
    if kind == 'bool':
        return type(value) is bool
    if kind == 'object':
        return type(value) is dict
    return type(value) is str  # 'text'


# Each action's members: name -> (kind, required). Optional members may be absent or null. A merged action takes one
# of several forms (a tuple of shapes); a body fits the action when it fits exactly one of them.
REASON = ('text', True)
WRITE = {'operation_id': ('uuid', True)}
DOCUMENT = WRITE | {'revision': ('revision', True), 'settings': ('object', True), 'reason': REASON}
PROFILE = WRITE | {'provider': ('text', True), 'revision': ('revision', True), 'profile': ('object', True),
                   'reason': REASON}
SHAPES = {
    'plug.hello': {},
    'site.booking': WRITE | {'generation': ('uuid', True), 'revision': ('revision', True), 'enabled': ('bool', True),
                             'reason': REASON},
    'bookings.range': ({'from': ('date', True), 'to': ('date', True)},
                       {'day': ('date', True), 'after': ('uuid', False)},
                       {'month': ('date', True)}),
    'bookings.find': ({'number': ('text', True)}, {'reference': ('uuid', True)}),
    'bookings.detail': {'claim_id': ('uuid', True)},
    'bookings.move': WRITE | {'claim_id': ('uuid', True), 'expected_revision': ('int', True),
                              'starts_at': ('time', True), 'reason': REASON},
    'bookings.cancel': WRITE | {'claim_id': ('uuid', True), 'expected_revision': ('int', True), 'reason': REASON,
                                'asked_by': ('text', False)},
    'bookings.correct_contact': WRITE | {'reference': ('uuid', True), 'expected_revision': ('int', True),
                                         'reason': REASON, 'verification_confirmed': ('bool', True),
                                         'verified_payment_id': ('text', False), 'email': ('text', False),
                                         'phone': ('text', False)},
    'bookings.close_time': WRITE | {'resource_id': ('text', True), 'starts_at': ('time', True),
                                    'ends_at': ('time', True), 'reason': REASON, 'public': ('object', False)},
    'bookings.open_time': WRITE | {'claim_id': ('uuid', True), 'reason': REASON},
    'hours.read': {},
    'hours.save': PROFILE,
    'fees.read': {},
    'fees.save': DOCUMENT,
    'payments.done': WRITE | {'kind': ('text', True), 'case_id': ('uuid', True), 'expected_revision': ('int', True),
                              'reason': REASON},
    'website.read': {},
    'website.save': (DOCUMENT, PROFILE),
    'connections.link': WRITE | {'resource': ('text', True), 'reference': ('uuid', False), 'reason': REASON},
    'connections.finish': {'attempt_id': ('uuid', True)},
}


def _fits(shape, body):
    if set(body) - set(shape):
        return False
    for name, (kind, required) in shape.items():
        if name not in body:
            if required:
                return False
            continue
        value = body[name]
        if value is None and not required:
            continue
        if not _kind_fits(kind, value):
            return False
    return True


def check_body(action, body):
    """The members of the action's body and their JSON kinds, exactly (contract §15.1: `additionalProperties: false`,
    lowercase canonical UUIDs, RFC 3339 times with an offset, `YYYY-MM-DD` dates, decimal-string revisions); a merged
    action's body fits exactly one of its forms. `plug_routes` calls it at step 6, before the database; every handler
    calls it again. A mismatch is a request the room should never send: `plug_refused`."""
    shape = SHAPES.get(action)
    if shape is None or type(body) is not dict:
        raise PlugRefused('plug_refused', 401)
    forms = shape if type(shape) is tuple else (shape,)
    if sum(1 for form in forms if _fits(form, body)) != 1:
        raise PlugRefused('plug_refused', 401)


def _model(model, body):
    """The values a well-shaped body carries, read by the engine routes' own models; a value they refuse (a reason
    too long, a closure longer than 31 days, a time with seconds) is an input refusal, `invalid_request`."""
    try:
        return model.model_validate(body)
    except ValidationError:
        raise PlugRefused('invalid_request', 422) from None


# ---------- the models the engine routes did not have ----------

PROVIDER_ID = r'^[a-z0-9][a-z0-9-]{0,79}$'


class ProfileSave(owner.ProfileChange):
    provider: str = Field(pattern=PROVIDER_ID)


def _closed_names(value):
    """A closed day's names (chunk 04 B6), checked like a person's direct note (`settings._provider_payment`): one to
    three of the format's languages, each 1 to 80 characters of one plain line, with no `@`, link or run of digits. The
    database also holds them to the document's own languages (081)."""
    if type(value) is not dict or not 1 <= len(value) <= 3 or not set(value) <= format_3.LANGUAGES:
        return False
    try:
        for word in value.values():
            bounded_text(word, 1, 80)
    except Rejected:
        return False
    return not any(format_3.FORBIDDEN_IN_DIRECT_NOTE.search(word) for word in value.values())


class Closure(CloseTime):
    """A closure always names its provider (or `*`) through the plug. Chunk 04 (B6, contract §15.2): its optional
    public part is `{"kind": "away"}` for one person (her leave, dates only) or `{"kind": "closed", "names": {...}}` for
    every person (`*`, the website's closed day); absent, the closure is private, as before."""
    resource_id: str = Field(pattern=r'^(?:\*|[a-z0-9][a-z0-9-]{0,79})$')
    public: dict | None = None

    @model_validator(mode='after')
    def public_part(self):
        public = self.public
        if public is None or (public == {'kind': 'away'} and self.resource_id != '*') or (
                set(public) == {'kind', 'names'} and public['kind'] == 'closed' and self.resource_id == '*'
                and _closed_names(public['names'])):
            return self
        raise ValueError('Use a public part the website can show.')


class CalendarRange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: date = Field(alias='from')
    to: date


class Cancel(CancelAppointment):
    """`bookings.cancel`: the master may say who asked for the cancellation (071, build map 10 section 7.3); stored on
    the cancel's own record and never answered (RD-49)."""
    asked_by: Literal['visitor', 'client', 'provider', 'support'] | None = None


class BookingNumber(BaseModel):
    model_config = ConfigDict(extra='forbid')
    number: str = Field(pattern=r'^[0-9]{8}$')


class PaymentDone(CalendarAction):
    """`payments.done` for one payment case: a refund made and seen (`refund`) or a dispute reviewed (`dispute`)."""
    kind: str = Field(pattern=r'^(?:refund|dispute)$')
    case_id: UUID
    expected_revision: int = Field(ge=0, lt=2147483647, strict=True)


def _declared(value):
    from .google_oauth import resource_roles
    if value not in resource_roles():
        raise ValueError('Resource is not declared.')
    return value


class GoogleLink(CalendarAction):
    """`connections.link` without a booking: a declared resource and a reason of 5 to 300 characters."""
    resource: str = Field(min_length=1, max_length=89)
    reason: str = Field(min_length=5, max_length=300)

    @field_validator('resource')
    @classmethod
    def declared_resource(cls, value):
        return _declared(value)


class RepairLink(GoogleLink):
    """`connections.link` for one booking's Google repair."""
    reference: UUID


class Attempt(BaseModel):
    model_config = ConfigDict(extra='forbid')
    attempt_id: UUID


# ---------- calling the engine ----------

def _engine(value, success):
    from .plug_routes import engine_answer
    return engine_answer(value, frozenset(success))


def _client_role(ctx):
    return ctx.claims.rol != 'master'


def _company(ctx):
    """The company database, for an owner-scope lease only (the staff invariant, contract §6)."""
    if ctx.scope != 'owner' or ctx.session is None:
        raise PlugRefused('not_allowed', 403)
    return ctx.wiring.company


def _staff_call(ctx, name, *values):
    """One 060 (or 063) staff function, with the lease's session and the marker of its scope: through the company
    login in owner scope, through the provider login in provider scope (never the company login)."""
    arguments = (ctx.session, ctx.client, ctx.place, *values)
    if ctx.scope == 'owner' and ctx.session is not None:
        statement = 'SELECT appointment_system.' + name + '(' + ','.join(['%s'] * len(arguments)) + ')'
        return ctx.wiring.company.call(statement, arguments)
    if ctx.scope == 'provider' and ctx.session is not None:
        store = ctx.wiring.portal_store
        if store is None:
            raise PlugRefused('plug_unavailable', 503)
        return getattr(store, name)(*arguments)
    raise PlugRefused('not_allowed', 403)


def _woken(ctx, answer):
    """A committed change wakes the worker once (the message, calendar and record lanes); the answer stays."""
    wake = ctx.wiring.wake
    if answer[0] == 200 and wake is not None:
        try:
            wake.publish()
        except Exception:
            pass
    return answer


def _no_agency(ctx, action):
    if _client_role(ctx) and names_agency(action, ctx.body):
        raise PlugRefused('not_allowed', 403)


def _booking_read(answer):
    """A booking's answer for every role: never who changed it, or that it was changed (RD-49)."""
    status, body = answer
    return status, without_history(body) if status == 200 else body


def _checked(action):
    """Every handler checks its body and the agency copy first. An engine-style refusal a body raises with its own
    fixed code (a document the format reader refuses, a Google link the engine will not make) answers that code with
    its own status; a rejected session and anything else stay `plug_routes`'s."""
    def wrap(handler):
        def handle(ctx):
            check_body(action, ctx.body)
            _no_agency(ctx, action)
            try:
                return handler(ctx)
            except ControlError as error:
                if error.status in (404, 409, 422) and error.code != 'invalid_company_request':
                    return error.status, {'code': error.code}
                raise
        handle.__name__ = handler.__name__
        handle.__doc__ = handler.__doc__
        return handle
    return wrap


# ---------- the plug ----------

@_checked('plug.hello')
def hello(ctx):
    """The website's facts for the room (contract §15.2); no lease, no session."""
    from .configuration import installation
    from .plug_features import PLUG_FEATURES
    from .plug_routes import supported_actions
    facts = ctx.wiring.company.call('SELECT appointment_system.plug_hello_facts()')
    answer = {'installation_id': installation()['installation_id'], 'release': ctx.wiring.release,
              'settings_format': facts['format'], 'booking': {'enabled': facts['booking_enabled']},
              'actions': sorted(supported_actions(ctx.wiring)), 'features': sorted(PLUG_FEATURES), 'contract': 1}
    if facts['format'] == 3:
        answer['provider_word'] = facts['provider_word']
    return 200, answer


# ---------- the website's head ----------

@_checked('site.booking')
def booking_change(ctx):
    """The booking switch: `200` when it is effective, `202` while it is accepted but not yet effective."""
    body = _model(owner.Command, ctx.body)
    result = owner.change_booking_for(_company(ctx), ctx.session, ctx.csrf, body, ctx.wiring.publisher, ctx.wiring.wake)
    return (200 if result['progress'] == 'effective' else 202), result


# ---------- bookings ----------

@_checked('bookings.range')
def calendar_range(ctx):
    """One read for the list and the calendar: a range of at most 31 days (`from`, `to`), one day's page (`day`,
    `after`) or a month's day counts (`month`)."""
    if 'month' in ctx.body:
        body = _model(CalendarMonth, ctx.body)
        return _engine(_staff_call(ctx, 'studio_calendar_month', body.month), {'ok'})
    if 'day' in ctx.body:
        body = _model(CalendarDay, ctx.body)
        return _engine(_staff_call(ctx, 'studio_calendar_list', body.day, body.after), {'ok'})
    body = _model(CalendarRange, ctx.body)
    return _engine(_staff_call(ctx, 'studio_calendar_range', body.start, body.to), {'ok'})


def _payment_features(ctx):
    """The features a booking's payment facts are shown by: a team member's key's count without `payments.see`, which
    it never holds whatever its `grt` says (`payments.list` is an owner's row; security review 03 S-2 and S-7)."""
    return frozenset() if ctx.claims.rol == 'client_staff' else ctx.features


@_checked('bookings.find')
def find(ctx):
    """By booking number (every role, in its own scope; the receipt's payment facts only with `payments.see`), or by
    reference (owner scope only; the booking's payment observations only with `payments.see`)."""
    if 'number' in ctx.body:
        body = _model(BookingNumber, ctx.body)
        status, answer = _booking_read(_engine(_staff_call(ctx, 'studio_booking_by_number', body.number), {'ok'}))
        return status, payments_only_with_payments(answer, _payment_features(ctx)) if status == 200 else answer
    _company(ctx)
    body = _model(BookingLookup, ctx.body)
    status, answer = _booking_read(_engine(_staff_call(ctx, 'studio_booking_lookup', body.reference), {'ok'}))
    return status, payments_only_with_payments(answer, ctx.features) if status == 200 else answer


@_checked('bookings.detail')
def detail(ctx):
    """One booking, in the key's own scope: the receipt's payment facts only with `payments.see` (security review 03
    S-7; the way of paying stays)."""
    body = _model(AppointmentDetail, ctx.body)
    status, answer = _booking_read(_engine(_staff_call(ctx, 'studio_appointment_detail', body.claim_id), {'ok'}))
    return status, payments_only_with_payments(answer, _payment_features(ctx)) if status == 200 else answer


@_checked('bookings.move')
def move(ctx):
    body = _model(RescheduleAppointment, ctx.body)
    value = _staff_call(ctx, 'studio_appointment_reschedule', body.operation_id, body.claim_id, body.expected_revision,
                        body.reason, body.starts_at)
    return _woken(ctx, _engine(value, {'rescheduled'}))


@_checked('bookings.cancel')
def cancel(ctx):
    """A cancel, or "Didn't take place" (the engine's own rules on when, RD-50, RD-66). `asked_by` is the master's only
    (whose scope is always the owner's, `plug_catalogue.scope_for`): a client role that sends it is refused before the
    database, which refuses it too (071; its `not_allowed` answers 403 here as well); it is passed on only when given,
    so the seven-argument call stays the same."""
    if ctx.body.get('asked_by') is not None and _client_role(ctx):
        raise PlugRefused('not_allowed', 403)
    body = _model(Cancel, ctx.body)
    asked = () if body.asked_by is None else (body.asked_by,)
    value = _staff_call(ctx, 'studio_appointment_cancel', body.operation_id, body.claim_id, body.expected_revision,
                        body.reason, *asked)
    if isinstance(value, dict) and value.get('code') == 'not_allowed':
        raise PlugRefused('not_allowed', 403)
    return _woken(ctx, _engine(value, {'cancelled'}))


@_checked('bookings.correct_contact')
def correct_contact(ctx):
    """The support area's contact correction (`contact_correction.py`): the person confirms the visitor was verified;
    a booking paid online also needs the verified payment's id (contract §15.2)."""
    _company(ctx)
    body = _model(SupportChange, ctx.body | {'action': 'contact_correction'})
    if body.verified_payment_id is None:
        # The same refusal as the field's own check, unless the booking is paid outside the website: to her directly,
        # or at the clinic (a booking made by version 2; the engine's `paid_outside`, 065).
        saved = _staff_call(ctx, 'studio_booking_lookup', body.reference)
        status, found = _engine(saved, {'ok'})
        if status != 200 or found.get('payment_method') not in PAID_OUTSIDE:
            raise PlugRefused('invalid_request', 422)
    value = _staff_call(ctx, 'studio_support_change', body.operation_id, body.reference, body.expected_revision,
                        body.action, body.reason, body.verified_payment_id,
                        str(body.email) if body.email is not None else None, body.phone)
    return _woken(ctx, _engine(value, {'contact_corrected'}))


@_checked('bookings.close_time')
def close(ctx):
    """A closure of one provider, or of every provider not archived (`*`, owner scope only): client staff close only
    their own provider; the database forces the same (062's `plug_open`, 063). Chunk 04 (B6): the optional public part
    (`away` or the closed day's names) is passed on only when given, so a private closure's call stays the same; a team
    member's key reaches only `away` (the database refuses her `*`, 081), and a public closure the read's limit refuses
    answers `read_too_large`."""
    if ctx.claims.rol == 'client_staff' and isinstance(ctx.body.get('public'), dict) \
            and ctx.body['public'].get('kind') != 'away':
        raise PlugRefused('not_allowed', 403)
    body = _model(Closure, ctx.body)
    if ctx.scope == 'provider' and body.resource_id == '*':
        raise PlugRefused('not_allowed', 403)
    public = () if body.public is None else (_json(body.public),)
    value = _staff_call(ctx, 'studio_calendar_close_resource', body.operation_id, body.reason, body.starts_at,
                        body.ends_at, body.resource_id, *public)
    return _engine(value, {'closed', 'existing'})


def _json(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)


@_checked('bookings.open_time')
def reopen(ctx):
    body = _model(ReopenTime, ctx.body)
    value = _staff_call(ctx, 'studio_calendar_reopen', body.operation_id, body.claim_id, body.reason)
    return _engine(value, {'reopened', 'already_open', 'existing'})


# ---------- saves, member by member (room map §9.3) ----------

def _same_revision(saved, sent):
    """The comparison is made against the revision the save names, or not at all (security review M3): a save
    whose revision is not the saved one is refused as the engine refuses a changed revision."""
    if saved.get('revision') != sent:
        raise ControlError('company_state_changed', 409)


def _document_save(ctx, action):
    """`fees.save` and `website.save`'s settings part. A client role sends what it was shown; the saved document fills
    in the rest (`merge_settings`). The merged document is compared member by member with the saved one of the same
    revision (only this save's own members may change, and a client key needs each one's feature), then parsed and
    saved; the engine saves only if the revision is still that one."""
    from .plug_features import require, settings_changes
    company = _company(ctx)
    body = _model(owner.BusinessChange, ctx.body)
    saved = owner.settings_for(company, ctx.session)
    _same_revision(saved, body.revision)
    merged = owner.merge_settings(saved['settings'], body.settings, whole=not _client_role(ctx))
    # 069 (build map 10 section 7.1, request M-4): a document whose public read is certainly too large stops here.
    read_budget.refuse_when_certainly_too_large(merged)
    require(settings_changes(saved['settings'], merged), action, ctx.features)
    parsed = owner.parsed_settings(merged, saved['settings'])
    return 200, owner.save_settings_for(company, ctx.session, ctx.csrf, body, parsed=parsed)


def _profile_save(ctx, action):
    """`hours.save` and `website.save`'s profile part: one person's profile at its revision, of which only this save's
    own members may change; the members it leaves out stay as saved (the contact lines since 070, the hours since 083,
    RD-121), so the Website screen saves contact lines without sending her hours."""
    from .plug_features import filled_profile, profile_changes, require
    company = _company(ctx)
    body = _model(ProfileSave, ctx.body)
    saved = owner.profile_for(company, ctx.session, body.provider)
    _same_revision(saved, body.revision)
    # 070 (build map 7.4, review M1): contact and answering_phone left out keep their saved values; 083 (RD-121): so do
    # hours and contact_hours.
    profile = owner.parsed_profile(filled_profile(saved['profile'], body.profile))
    require(profile_changes(saved['profile'], profile), action, ctx.features)
    return 200, owner.save_profile_for(company, ctx.session, ctx.csrf, body.provider, body, profile=profile)


def _settings(ctx, screen):
    """The saved document: whole for the master; for a client role only the members its screen draws, in both layers
    (063's `plug_settings` for the client identity, then this screen's own members here)."""
    answer = owner.read_settings_for(_company(ctx), ctx.session)
    if _client_role(ctx) and isinstance(answer, dict) and isinstance(answer.get('settings'), dict):
        answer = answer | {'settings': owner.settings_projection(answer['settings'], frozenset({screen}))}
    return answer


def _profiles(ctx):
    """Each person of the saved document, in its order (063's `plug_providers`), with their saved profile's facts:
    [(person, {revision, hours, contact_hours, contact, answering_phone})], every value null while no profile is
    saved for that person."""
    company = _company(ctx)
    found = []
    for item in owner.providers_for(company, ctx.session).get('providers', []):
        saved = owner.profile_for(company, ctx.session, item['id']) if item.get('profile') else None
        facts = dict.fromkeys(('revision', 'hours', 'contact_hours', 'contact', 'answering_phone'))
        if saved is not None:
            facts = facts | {'revision': saved['revision']} | {name: saved['profile'].get(name) for name in
                                                                ('hours', 'contact_hours', 'contact', 'answering_phone')}
        found.append((item, facts))
    return found


# ---------- hours ----------

@_checked('hours.read')
def hours_read(ctx):
    """Each person's weekly hours and contact hours, with the profile's revision (`hours.save` names it)."""
    return 200, {'providers': [
        {'id': item['id'], 'names': item.get('names'), 'status': item.get('status'), 'revision': facts['revision'],
         'hours': facts['hours'], 'contact_hours': facts['contact_hours']} for item, facts in _profiles(ctx)]}


@_checked('hours.save')
def hours_save(ctx):
    return _profile_save(ctx, 'hours.save')


# ---------- services and fees ----------

@_checked('fees.read')
def fees_read(ctx):
    return 200, _settings(ctx, 'fees.see')


@_checked('fees.save')
def fees_save(ctx):
    return _document_save(ctx, 'fees.save')


# ---------- payments ----------

@_checked('payments.done')
def payment_done(ctx):
    """The master's To do for one payment case: `refund` (a refund made, seen in a full-refund observation) or
    `dispute` (a dispute reviewed)."""
    _company(ctx)
    body = _model(PaymentDone, ctx.body)
    name, success = (('studio_inbox_refund_verified', 'refund_verified') if body.kind == 'refund'
                     else ('studio_inbox_resource_reviewed', 'resource_reviewed'))
    value = _staff_call(ctx, name, body.operation_id, 'payment:' + str(body.case_id), body.expected_revision,
                        body.reason)
    return _woken(ctx, _engine(value, {success}))


# ---------- website ----------

@_checked('website.read')
def website_read(ctx):
    """The Website screen: the document's switches and booking rules (whole for the master), each person's contact
    lines with the profile's revision, and for the master the connections (Google and the record copies)."""
    answer = _settings(ctx, 'website.see') | {'contacts': [
        {'provider': item['id'], 'revision': facts['revision'], 'contact': facts['contact'],
         'answering_phone': facts['answering_phone']} for item, facts in _profiles(ctx)]}
    if _client_role(ctx):
        return 200, answer
    company = _company(ctx)
    try:
        google = owner.google_status_for(company, ctx.session, ctx.wiring.studio)
    except ControlError as error:
        if error.code != 'google_resource_setup_required':
            raise
        google = None
    records = owner.record_status_for(company, ctx.session, ('client', 'agency'))
    return 200, answer | {'connections': {'google': google, 'records': records}}


@_checked('website.save')
def website_save(ctx):
    """One part per request: the settings part (`settings`) or one person's profile part (`provider`, `profile`),
    each at its own revision."""
    if 'settings' in ctx.body:
        return _document_save(ctx, 'website.save')
    return _profile_save(ctx, 'website.save')


def _own_stopped_calendar(ctx, company, resource):
    """Room map §9.6 rule 3 (RD-61), the handler's own check (`plug_routes` checked the body's shape and `plug_open`
    the saved document): a client owner asks a link only while the website has exactly one person who is not
    archived, only for that person's calendar, and only while it needs approving again."""
    people = [item for item in owner.providers_for(company, ctx.session).get('providers', [])
              if item.get('status') != 'archived']
    calendar = people[0].get('calendar') if len(people) == 1 else None
    # Build map request P9 (G7): that person's calendar is provider_calendar_resource(her id), the website's own
    # `calendar` for a converted website's `default`, as 065's plug_open and plug_providers name it.
    expected = provider_calendar_resource(people[0].get('id')) if len(people) == 1 and type(people[0].get('id')) is str \
        and people[0]['id'] else None
    if (not isinstance(calendar, dict) or expected is None or resource != expected or calendar.get('resource') != expected
            or calendar.get('reconnect_required') is not True):
        raise PlugRefused('not_allowed', 403)


@_checked('connections.link')
def connections_link(ctx):
    """A one-time approval link: for one booking's Google repair (`reference`), or to connect a resource. A client
    owner reaches only its one person's stopped calendar."""
    company = _company(ctx)
    if ctx.claims.rol == 'client_owner':
        _own_stopped_calendar(ctx, company, ctx.body.get('resource'))
    if ctx.body.get('reference') is not None:
        body = _model(RepairLink, ctx.body)
        return 200, owner.repair_link_for(company, ctx.session, ctx.csrf, ctx.wiring.studio, body)
    body = _model(GoogleLink, {name: value for name, value in ctx.body.items() if name != 'reference'})
    return 200, owner.connect_link_for(company, ctx.session, ctx.csrf, ctx.wiring.studio, body)


@_checked('connections.finish')
def connections_finish(ctx):
    company = _company(ctx)
    body = _model(Attempt, ctx.body)
    return _engine(owner.finish_for(company, ctx.session, ctx.csrf, body.attempt_id, ctx.wiring.wake), {'saved'})


HANDLERS = {
    'plug.hello': hello,
    'site.booking': booking_change,
    'bookings.range': calendar_range,
    'bookings.find': find,
    'bookings.detail': detail,
    'bookings.move': move,
    'bookings.cancel': cancel,
    'bookings.correct_contact': correct_contact,
    'bookings.close_time': close,
    'bookings.open_time': reopen,
    'hours.read': hours_read,
    'hours.save': hours_save,
    'fees.read': fees_read,
    'fees.save': fees_save,
    'payments.done': payment_done,
    'website.read': website_read,
    'website.save': website_save,
    'connections.link': connections_link,
    'connections.finish': connections_finish,
}
