"""The room runs the channels: the plug's message actions (plan chunk 04 C3; build map 11 section 7; RD-81, RD-91).

Six actions, the master's only (no client key reaches them, in Python here, in `plug_open` by the catalogue's rows and
in the engine's `plug_messages_*` functions, 080): `messages.state`, `messages.connect`, `messages.check`,
`messages.disconnect`, `messages.pack_load` and `messages.ids`. They run the team's own code paths, as
`python -m tools.messages` runs them, with the deployed host values:

- `connect`, `check` and `disconnect` are `message_connections.MessageConnections` (the MSG91 read before any database
  call, never inside one), recording through `plug_messages_record` (the team's `configure_message_connection`, 053);
- `pack_load` judges the pack whole (`message_registration.parsed`) and loads it through `plug_messages_pack` (S's
  `configure_message_pack`, 076, whose trigger names a missing meeting line); `ids` adds the approved ids to the
  current pack (`message_registration.with_ids`) and loads that.

Replays: each is safe to repeat with the same `operation_id` (contract section 16). The three connection steps set a
state (a repeat sets the same state and answers the same words), and a pack whose digest is the current pack's answers
that revision again (`configure_message_pack`), so a repeated load or a repeated `ids` adds no revision. No answer ever
carries a key, the authkey, a report key or a practice recipient.

`plug_routes` calls a handler only after the token, the role, the features, the body and `plug_open` have passed; each
handler checks its body again and refuses any key but the master's (`not_allowed`). The host's MSG91 connector and
message mode come from the plug's wiring (`wiring.messages`, a `MessageHost`); without it every step that needs MSG91
answers `msg91_missing` and `messages.state` shows nothing declared.
"""
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import plug_actions as part_a
from .message_connections import MessageConnectionRefused, MessageConnections
from .message_registration import ID_ROW_MEMBERS, RegistrationRefused, parsed, with_ids
from .plug_token import PlugRefused
from .service_control import ControlError

CHANNELS = ('whatsapp', 'sms')
STEP = part_a.WRITE | {'channel': ('text', True), 'reason': part_a.REASON}
SHAPES = {
    'messages.state': {},
    'messages.connect': STEP,
    'messages.check': STEP,
    'messages.disconnect': STEP,
    'messages.pack_load': part_a.WRITE | {'pack': ('object', True), 'reason': part_a.REASON},
    'messages.ids': part_a.WRITE | {'reason': part_a.REASON},  # and `rows`, checked below
}
MAX_ROWS = 1000
# The team's steps' refusals and their status (build map 11 section 7); `connection_refused` is the writer's own.
STEP_STATUS = {'channel_not_declared': 422, 'msg91_missing': 422, 'mode_not_declared': 422,
               'practice_recipients_missing': 422, 'credentials_refused': 422, 'connection_refused': 422,
               'provider_unavailable': 503, 'not_connected': 409, 'mode_changed': 409}
__all__ = ('HANDLERS', 'SHAPES', 'MessageHost', 'check_body')


@dataclass(frozen=True)
class MessageHost:
    """The host's message values the plug's steps use: MSG91's connector (`msg91.host_msg91`) and the message mode
    (`message_mode.message_mode`), each None when the host has none. Shows nothing."""
    connector: object = field(default=None, repr=False)
    mode: object = field(default=None, repr=False)

    def __repr__(self):
        return 'MessageHost()'


def _rows_fit(rows):
    return (type(rows) is list and 1 <= len(rows) <= MAX_ROWS
            and all(type(row) is dict and {'pack_template_key', 'submit_digest'} <= set(row) <= ID_ROW_MEMBERS
                    and all(type(value) is str for value in row.values()) for row in rows))


def check_body(action, body):
    """The members of the action's body and their kinds, exactly (contract section 15.1); `messages.ids`' `rows` are
    1 to 1,000 objects of the approved-ids sheet's columns, each text. A mismatch is `plug_refused`."""
    shape = SHAPES.get(action)
    if shape is None or type(body) is not dict:
        raise PlugRefused('plug_refused', 401)
    if action == 'messages.ids':
        if not _rows_fit(body.get('rows')):
            raise PlugRefused('plug_refused', 401)
        body = {name: value for name, value in body.items() if name != 'rows'}
    if not part_a._fits(shape, body):
        raise PlugRefused('plug_refused', 401)


class Reason(BaseModel):
    """A write's operation and its reason, as the team's terminal takes it (3 to 500 characters, one line)."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    operation_id: UUID
    reason: str = Field(min_length=3, max_length=500)

    @field_validator('reason')
    @classmethod
    def one_line(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Use a single-line reason.')
        return value


class Step(Reason):
    channel: Literal['whatsapp', 'sms']


class PackLoad(Reason):
    pack: dict


class Ids(Reason):
    rows: list[dict]


# ---------- the frame ----------

def _checked(action):
    """The body (again), the master's key in owner scope (again), then the handler; an engine refusal raised with its
    own fixed code answers that code, as part A's handlers do."""
    def wrap(handler):
        def handle(ctx):
            check_body(action, ctx.body)
            if ctx.claims.rol != 'master':
                raise PlugRefused('not_allowed', 403)
            part_a._company(ctx)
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


def _call(ctx, name, *values):
    """One `plug_messages_*` function through the company login with the lease's session; the engine's refusal of the
    session ends the lease, and of the identity is `not_allowed`."""
    value = part_a._staff_call(ctx, name, *values)
    code = value.get('code') if isinstance(value, dict) else None
    if code == 'access_unavailable':
        raise PlugRefused('lease_ended', 409)
    if code == 'not_allowed':
        raise PlugRefused('not_allowed', 403)
    if type(code) is not str:
        raise PlugRefused('plug_unavailable', 503)
    return value


def _host(ctx):
    host = getattr(ctx.wiring, 'messages', None)
    return host if isinstance(host, MessageHost) else MessageHost()


def _state(ctx):
    value = _call(ctx, 'plug_messages_state')
    channels = value.get('channels')
    if (value['code'] != 'ok' or type(channels) is not dict or set(channels) != set(CHANNELS)
            or any(type(row) is not dict or set(row) != {'connection', 'mode', 'sender', 'checked_at'}
                   for row in channels.values())):
        raise PlugRefused('plug_unavailable', 503)
    return value


def _json(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)


# ---------- messages.state ----------

@_checked('messages.state')
def state(ctx):
    """Each channel's connection (declared by the host's MSG91 value, its recorded state, mode, sender and when), the
    current pack (revision, digest, when loaded, languages, body templates and registered ones per channel), today's
    WhatsApp and SMS against the daily limit, and the phone code's switch and effective state; never a key."""
    value = _state(ctx)
    connector = _host(ctx).connector
    channels = {channel: {'declared': connector is not None and connector.declares(channel), **value['channels'][channel]}
                for channel in CHANNELS}
    return 200, {'code': 'ok', 'channels': channels, 'pack': value.get('pack'), 'today': value.get('today'),
                 'phone_code': value.get('phone_code')}


# ---------- messages.connect, messages.check, messages.disconnect ----------

class _Database:
    """`MessageConnections`' database through the plug: the recorded connection from `plug_messages_state`, the writer
    `plug_messages_record`."""

    def __init__(self, ctx):
        self.ctx = ctx

    def state(self, channel):
        row = _state(self.ctx)['channels'][channel]
        if row['connection'] is None:
            return None
        return {'state': row['connection'], 'mode': row['mode'], 'sender': row['sender']}

    def configure(self, channel, state, mode, sender):
        value = _call(self.ctx, 'plug_messages_record', channel, state, mode, sender)
        if value['code'] != 'ok':
            raise MessageConnectionRefused(value['code'])
        return value


def _step(ctx, step):
    body = part_a._model(Step, ctx.body)
    host = _host(ctx)
    service = MessageConnections(_Database(ctx), host.connector, host.mode)
    try:
        return body.channel, getattr(service, step)(body.channel)
    except MessageConnectionRefused as refusal:
        raise _Refused(STEP_STATUS.get(refusal.code, 422), refusal.code) from None


class _Refused(Exception):
    def __init__(self, status, code, **extra):
        super().__init__(code)
        self.answer = status, {'code': code, **extra}


def _answered(handler):
    def run(ctx):
        try:
            return handler(ctx)
        except _Refused as refused:
            return refused.answer
    run.__name__ = handler.__name__
    run.__doc__ = handler.__doc__
    return run


@_checked('messages.connect')
@_answered
def connect(ctx):
    """One authenticated MSG91 read, then the channel recorded ready in the mode the installation accepts."""
    channel, answer = _step(ctx, 'connect')
    return 200, {'code': 'connected', 'channel': channel, 'mode': answer['mode'], 'sender': answer['sender']}


@_checked('messages.check')
@_answered
def check(ctx):
    """The read again: a refused authkey records the channel disconnected; an outage changes nothing."""
    channel, answer = _step(ctx, 'check')
    return 200, {'code': 'checked', 'channel': channel, 'state': answer['state'], 'mode': answer['mode']}


@_checked('messages.disconnect')
@_answered
def disconnect(ctx):
    """The channel recorded disconnected: from then on its messages are recorded as not sent."""
    channel, _ = _step(ctx, 'disconnect')
    return 200, {'code': 'disconnected', 'channel': channel}


# ---------- messages.pack_load, messages.ids ----------

def _load(ctx, pack, reason):
    try:
        parsed(pack)
    except RegistrationRefused as refusal:
        raise _Refused(422, refusal.code, place=refusal.place) from None
    value = _call(ctx, 'plug_messages_pack', _json(pack), reason)
    if value['code'] == 'loaded' and type(value.get('revision')) is int and type(value.get('digest')) is str:
        return value
    if value['code'] == 'message_pack_meeting_words_missing':
        raise _Refused(422, value['code'], place=value.get('place'))
    if value['code'] in ('message_pack_invalid', 'invalid_request'):
        raise _Refused(422, value['code'])
    raise PlugRefused('plug_unavailable', 503)


@_checked('messages.pack_load')
@_answered
def pack_load(ctx):
    """A new pack revision (the same digest as the current pack answers its revision again)."""
    body = part_a._model(PackLoad, ctx.body)
    loaded = _load(ctx, body.pack, body.reason)
    return 200, {'code': 'loaded', 'revision': loaded['revision'], 'digest': loaded['digest']}


@_checked('messages.ids')
@_answered
def ids(ctx):
    """The current pack with the approved template ids recorded, as a new revision."""
    body = part_a._model(Ids, ctx.body)
    current = _call(ctx, 'plug_messages_pack', None, None).get('pack')
    if not isinstance(current, dict) or not isinstance(current.get('pack'), dict):
        raise _Refused(409, 'message_pack_missing')
    try:
        pack = with_ids(current['pack'], body.rows)
    except RegistrationRefused as refusal:
        raise _Refused(422, refusal.code) from None
    loaded = _load(ctx, pack, body.reason)
    return 200, {'code': 'loaded', 'revision': loaded['revision'], 'digest': loaded['digest'], 'recorded': len(body.rows)}


HANDLERS = {
    'messages.state': state,
    'messages.connect': connect,
    'messages.check': check,
    'messages.disconnect': disconnect,
    'messages.pack_load': pack_load,
    'messages.ids': ids,
}
