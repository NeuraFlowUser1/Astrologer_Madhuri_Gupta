"""The handlers of the room's plug, part B (contract `docs/room-plug.md` §15.3; room map §9.2, the catalogue of record).

Six actions are new: `site.state`, `site.retry`, `bookings.free_times`, `inquiries.list`, `inquiries.answered` and
`payments.list`. Four of part A's actions gain a form or a part here, and their handlers here replace part A's in
`plug_routes` (`HANDLERS` is laid over `plug_actions.HANDLERS`): `bookings.find` (the search by mobile, email or name),
`payments.done` (the kind `refund_owed`, ruling P-R2), `website.read` (the master's payment accounts) and
`connections.finish` (the spreadsheet's workbook step, CR-S10). The forms part A already had run part A's handler.

Everything else is as in `plug_actions`: `plug_routes` calls a handler only after the token, the role, the features, the
body (`check_request`, step 6) and `plug_open` have passed; every handler checks its body again, makes the engine call of
its row (owner scope through the company login, provider scope through the provider login, never the company login),
and answers `(status, body)`. Room map §9.6 rule 4 (CR-S8): `site.retry`'s item key decides its feature, in Python here
(before the database and in the handler), in `plug_open` and in the engine function. `site.state`'s feature filters run
here and in the engine (contract §17; security review L3): `studio_site_state` reads the features `plug_open` last
judged for the lease, and the same filter runs again here on its answer.
"""
import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import owner_operations as owner
from . import plug_actions as part_a
from .plug_catalogue import effective
from .plug_filters import strip_agency
from .plug_token import PlugRefused
from .service_control import ControlError

# ---------- body shapes (contract §15.1) ----------

WRITE = part_a.WRITE
REASON = part_a.REASON
FIND_SEARCH = ({'mobile': ('text', True)}, {'email': ('text', True)}, {'name': ('text', True)})
REFUND_OWED = WRITE | {'kind': ('text', True), 'reference': ('uuid', True), 'outcome': ('text', True)}
# site.retry: a job or a payment item at its review revision, or a record copy (its sequence is in the item).
RETRY_ITEM = WRITE | {'item': ('text', True), 'expected_revision': ('int', True), 'reason': REASON}
RETRY_RECORD = WRITE | {'item': ('text', True), 'reason': REASON}
SHAPES = {
    'site.state': {},
    'site.retry': (RETRY_ITEM, RETRY_RECORD),
    'bookings.free_times': {'claim_id': ('uuid', True)},
    'bookings.find': part_a.SHAPES['bookings.find'] + FIND_SEARCH,
    'inquiries.list': {'request_id': ('uuid', False)},
    'inquiries.answered': WRITE | {'request_id': ('uuid', True), 'expected_revision': ('int', True), 'reason': REASON},
    'payments.list': {'before': ('text', False)},
    'payments.done': (part_a.SHAPES['payments.done'], REFUND_OWED),
    'website.read': part_a.SHAPES['website.read'],
    'connections.finish': part_a.SHAPES['connections.finish'],
}
UUID_PART = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
ITEM = re.compile(r'(delivery|message|enquiry-delivery|payment):' + UUID_PART)
RECORD = re.compile(r'record:(client|agency):(booking|enquiry):(' + UUID_PART + r'):([1-9][0-9]{0,18})')
# Room map §9.6 rule 4: the feature each item kind needs from a client key (None: the master only).
RETRY_FEATURES = {'delivery': 'bookings.change', 'message': 'bookings.change', 'enquiry-delivery': 'inquiries.answer',
                  'payment': None, 'record': None}


def check_body(action, body):
    """The members of the action's body and their kinds, exactly; a merged action's body fits exactly one of its
    forms (contract §15.1). A mismatch is `plug_refused`."""
    shape = SHAPES.get(action)
    if shape is None or type(body) is not dict:
        raise PlugRefused('plug_refused', 401)
    forms = shape if type(shape) is tuple else (shape,)
    if sum(1 for form in forms if part_a._fits(form, body)) != 1:
        raise PlugRefused('plug_refused', 401)


def retry_allowed(item, role, features):
    """Room map §9.6 rule 4 in Python: `delivery:` and `message:` need `bookings.change`; `enquiry-delivery:` needs
    `inquiries.answer` and the owner scope (never client staff); `record:` and `payment:` the master only. `features`
    are the key's effective features (None: the master)."""
    kind = item.split(':', 1)[0]
    if kind not in RETRY_FEATURES:
        return False
    if role == 'master':
        return True
    needed = RETRY_FEATURES[kind]
    if needed is None or (kind == 'enquiry-delivery' and role != 'client_owner'):
        return False
    return features is not None and needed in features


def check_request(action, claims, body):
    """Step 6 of the order of checks for part B's actions (`plug_routes.lane_body`), and again in every handler: the
    body's shape; `site.retry`'s item, well formed and in its own form (`plug_refused`), and allowed for the key
    (`not_allowed`); `payments.done`'s kind in its own form (`plug_refused`)."""
    check_body(action, body)
    if action == 'site.retry':
        item = body['item']
        record = RECORD.fullmatch(item) is not None
        if not (record or ITEM.fullmatch(item)) or record == ('expected_revision' in body):
            raise PlugRefused('plug_refused', 401)
        if not retry_allowed(item, claims.rol, effective(claims.grt)):
            raise PlugRefused('not_allowed', 403)
    if action == 'payments.done' and (body['kind'] == 'refund_owed') != ('outcome' in body):
        raise PlugRefused('plug_refused', 401)


# ---------- the models (the engine's own rules for each value) ----------

class Reasoned(BaseModel):
    """A write's operation and its standard reason (2 to 500 characters, one line), as the engine's routes take."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    operation_id: UUID
    reason: str = Field(min_length=2, max_length=500)

    @field_validator('reason')
    @classmethod
    def one_line(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Use a single-line reason.')
        return value


class RetryItem(Reasoned):
    item: str
    expected_revision: int = Field(ge=0, lt=2147483647, strict=True)


class RecordItem(Reasoned):
    item: str


class FreeTimes(BaseModel):
    model_config = ConfigDict(extra='forbid')
    claim_id: UUID


class Search(BaseModel):
    """One of a mobile with its country code, an email, or a name of at least three letters (plan §10.2)."""
    model_config = ConfigDict(extra='forbid')
    mobile: str | None = Field(default=None, pattern=r'^\+[1-9][0-9]{6,14}$')
    email: str | None = Field(default=None, min_length=3, max_length=254, pattern=r'^[^\s@<>]+@[^\s@<>]+$')
    name: str | None = Field(default=None, max_length=100)

    @field_validator('name')
    @classmethod
    def three_letters(cls, value):
        if value is not None and (sum(1 for c in value if c.isalpha()) < 3
                                  or any(ord(c) < 32 or ord(c) == 127 for c in value)):
            raise ValueError('A name of at least three letters.')
        return value


class InquiryOpen(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID | None = None


class Answered(Reasoned):
    request_id: UUID
    expected_revision: int = Field(ge=0, lt=2147483647, strict=True)


class PaymentsPage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    before: str | None = Field(default=None, min_length=1, max_length=120)


class RefundOwed(BaseModel):
    """`payments.done` for a refund to make (ruling P-R2): its booking's reference and the master's outcome."""
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    kind: str = Field(pattern=r'^refund_owed$')
    reference: UUID
    outcome: str = Field(pattern=r'^(?:refund_made|no_refund)$')


# ---------- the handlers' frame ----------

def _checked(action):
    """As `plug_actions._checked`, with this module's shapes and `site.retry`'s rule 4."""
    def wrap(handler):
        def handle(ctx):
            check_request(action, ctx.claims, ctx.body)
            part_a._no_agency(ctx, action)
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


def _engine(value, success):
    return part_a._engine(value, success)


# ---------- site.state ----------

# Each Needs a look item kind and the feature a client key needs to see it (None: the master only; the database already
# gives the master-only kinds to the master alone). An unknown kind reaches nobody but the master.
ITEM_FEATURES = {'refund_to_make': None, 'payment_case': None, 'approval': None, 'record': None, 'record_delivery': None,
                 'payment_account': None, 'team_message': None,
                 # Chunk 04 (081; plan C1, D4): the channels and the guard of a pay-at-the-visit booking, the master's.
                 'channel_not_connected': None, 'phone_code_not_ready': None, 'direct_unguarded': None,
                 'google': 'bookings.change',
                 'inside_closed_time': 'bookings.see', 'booking_message': 'bookings.see', 'inquiries': 'inquiries.see',
                 'inquiry_message': 'inquiries.see'}


def guarded(answer, turnstile):
    """Chunk 04 (plan D4): the answer without the engine's `direct_guard` (the master's only, 081: the effective phone
    code and the listed people the read offers `direct`), and, while neither the phone code nor a usable "are you a
    person" check (`turnstile`, the host's, `plug_routes.host_turnstile`) can guard a pay-at-the-visit booking, one
    `direct_unguarded` item for each of those people. Only Python can judge it: the host's value is out of the
    database's sight (contract §17's one-layer list)."""
    if 'direct_guard' not in answer:
        return answer
    guard = answer['direct_guard']
    answer = {name: value for name, value in answer.items() if name != 'direct_guard'}
    if (turnstile is None and isinstance(guard, dict) and guard.get('phone_code') is False
            and isinstance(guard.get('providers'), list)):
        answer['items'] = list(answer.get('items', [])) + [{'kind': 'direct_unguarded', 'provider_id': provider}
                                                           for provider in guard['providers']]
    return answer


def state_for(answer, features):
    """`site.state`'s answer for a key: whole for the master (`features` None); for a client key each item only with
    its kind's feature, the counts only with `bookings.see`, no figures, and never the agency copy or the team's email
    copy of a booking notice (contract §17; security review M1). The engine filters the same way (L3); this is the
    Python layer. The booking state, the time zone, today and the providers reach every key."""
    if features is None:
        return answer
    items = [item for item in answer.get('items', [])
             if ITEM_FEATURES.get(item.get('kind')) is not None and ITEM_FEATURES[item['kind']] in features]
    shown = {name: value for name, value in answer.items() if name not in ('items', 'counts', 'figures')}
    shown['items'] = items
    if 'bookings.see' in features and 'counts' in answer:
        shown['counts'] = answer['counts']
    return strip_agency('site.state', shown)


@_checked('site.state')
def site_state(ctx):
    """The website's head, Needs a look and Home in one read (068's `studio_site_state`), in the key's scope; in owner
    scope with the booking switch's state (`control_control_status`: the generation and revision `site.booking` names).
    The nudge is lane W's (plan §6, build map §15 W-B): in owner scope `owner.booking_state_for` publishes a switch
    change still on its way again, reads the switch again and rings the worker; in provider scope (no switch state)
    `owner.nudged_status` only rings. Neither ever changes the answer."""
    wiring = ctx.wiring
    if ctx.scope == 'owner':
        status, answer = _engine(part_a._staff_call(ctx, 'studio_site_state'), {'ok'})
        if status != 200:
            return status, answer
        switch = owner.booking_state_for(part_a._company(ctx), ctx.session, wiring.publisher, wiring.wake)
        answer = answer | {'booking': answer['booking'] | {'switch': switch}}
    else:
        status, answer = _engine(owner.nudged_status(lambda: part_a._staff_call(ctx, 'studio_site_state'),
                                                     wiring.publisher, wiring.wake), {'ok'})
        if status != 200:
            return status, answer
    return 200, state_for(guarded(answer, getattr(wiring, 'turnstile', None)), ctx.features)


# ---------- site.retry ----------

@_checked('site.retry')
def site_retry(ctx):
    """One Needs a look item tried again (room map §9.6 rule 4): a record copy checked again (`company_sheet_recheck`,
    the master), or a job, message or payment follow-up queued again (068's `studio_site_retry`)."""
    record = RECORD.fullmatch(ctx.body['item'])
    if record is not None:
        company = part_a._company(ctx)
        body = part_a._model(owner.SheetReview, {
            'operation_id': ctx.body['operation_id'], 'record_id': record.group(3), 'role': record.group(1),
            'record_kind': record.group(2), 'sequence': record.group(4), 'reason': ctx.body['reason']})
        return part_a._woken(ctx, _engine(owner.recheck_record_for(company, ctx.session, ctx.csrf, body),
                                          {'check_queued'}))
    body = part_a._model(RetryItem, ctx.body)
    value = part_a._staff_call(ctx, 'studio_site_retry', body.operation_id, body.item, body.expected_revision, body.reason)
    return part_a._woken(ctx, _engine(value, {'retry_queued'}))


# ---------- bookings ----------

@_checked('bookings.free_times')
def free_times(ctx):
    """The move picker: the starts `bookings.move` would accept now for this booking, the next 14 days (068's
    `studio_move_times`); the master's list is free of the late-change limits (RD-60)."""
    body = part_a._model(FreeTimes, ctx.body)
    return _engine(part_a._staff_call(ctx, 'studio_move_times', body.claim_id), {'ok'})


@_checked('bookings.find')
def find(ctx):
    """By booking number or reference as part A finds them; by mobile, email or name (owner scope only, 068's
    `plug_booking_search`, one access record `searched` per search)."""
    if 'number' in ctx.body or 'reference' in ctx.body:
        return part_a.find(ctx)
    part_a._company(ctx)
    body = part_a._model(Search, ctx.body)
    value = part_a._staff_call(ctx, 'plug_booking_search', body.mobile, body.email,
                               body.name.strip() if body.name is not None else None)
    return _engine(value, {'ok'})


# ---------- inquiries ----------

@_checked('inquiries.list')
def inquiries_list(ctx):
    """The inquiries, newest first, and the open one (the one named, else the newest), 068's `plug_inquiries`."""
    part_a._company(ctx)
    body = part_a._model(InquiryOpen, ctx.body)
    return _engine(part_a._staff_call(ctx, 'plug_inquiries', body.request_id), {'ok'})


@_checked('inquiries.answered')
def inquiries_answered(ctx):
    """Marks one inquiry answered (the inbox's review, `studio_inbox_review`, with the room's standard reason)."""
    part_a._company(ctx)
    body = part_a._model(Answered, ctx.body)
    value = part_a._staff_call(ctx, 'studio_inbox_review', body.operation_id, 'enquiry:' + str(body.request_id),
                               body.expected_revision, body.reason)
    return _engine(value, {'review_saved'})


# ---------- payments ----------

@_checked('payments.list')
def payments_list(ctx):
    """The Payments screen (068's `plug_payments`): the master's To do (refunds to make and payment cases), the last 30
    days' figures and the payment lines, newest first; a client key gets no To do."""
    part_a._company(ctx)
    body = part_a._model(PaymentsPage, ctx.body)
    status, answer = _engine(part_a._staff_call(ctx, 'plug_payments', body.before), {'ok'})
    if status == 200 and part_a._client_role(ctx):
        answer = {name: value for name, value in answer.items() if name != 'to_do'}
    return status, answer


@_checked('payments.done')
def payment_done(ctx):
    """The master's To do: part A's `refund` and `dispute` for a payment case, or `refund_owed` for a refund to make
    (068's `plug_refund_close`: `refund_made` or `no_refund`)."""
    if ctx.body['kind'] != 'refund_owed':
        return part_a.payment_done(ctx)
    part_a._company(ctx)
    body = part_a._model(RefundOwed, ctx.body)
    return _engine(part_a._staff_call(ctx, 'plug_refund_close', body.operation_id, body.reference, body.outcome),
                   {'refund_closed'})


# ---------- website ----------

@_checked('website.read')
def website_read(ctx):
    """Part A's Website read, and for the master each person's payment account (068's `plug_payment_accounts`: state,
    mode, problem, next check; never a key) under `connections.payments`."""
    status, answer = part_a.website_read(ctx)
    if status != 200 or part_a._client_role(ctx):
        return status, answer
    accounts_status, accounts = _engine(part_a._staff_call(ctx, 'plug_payment_accounts'), {'ok'})
    if accounts_status != 200:
        return accounts_status, accounts
    return 200, answer | {'connections': answer['connections'] | {'payments': accounts['accounts']}}


@_checked('connections.finish')
def connections_finish(ctx):
    """Part A's finish; for a record spreadsheet the workbook is then prepared (CR-S10). If that step fails the
    approval stays saved and its refusal is answered; the same call with the same attempt runs only the preparation
    again (the finish answers `saved` for an attempt already installed)."""
    status, answer = part_a.connections_finish(ctx)
    if status != 200 or answer.get('resource') not in ('client_sheet', 'agency_sheet'):
        return status, answer
    workbook = owner.workbook_for(part_a._company(ctx), ctx.session, ctx.csrf, ctx.wiring.studio, answer['resource'])
    return 200, answer | workbook


HANDLERS = {
    'site.state': site_state,
    'site.retry': site_retry,
    'bookings.free_times': free_times,
    'bookings.find': find,
    'inquiries.list': inquiries_list,
    'inquiries.answered': inquiries_answered,
    'payments.list': payments_list,
    'payments.done': payment_done,
    'website.read': website_read,
    'connections.finish': connections_finish,
}
