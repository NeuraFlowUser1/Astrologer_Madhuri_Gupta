"""The two message lanes and MSG91's delivery reports (plan §4.3, §4.4, §4.5).

Lane `verification_sms` sends the visitor's phone code (one `message_jobs` row, channel `sms`) and her
"My booking" code (kind `lookupCode`, chunk 04 B3, 079: by SMS, or by email through the Resend sender to the
address on her number's latest booking); lane `messages` sends every other `message_jobs` row: WhatsApp and
SMS through MSG91, and the team's emails through the existing Resend sender. One unit of work per turn, as
every lane.

Each turn claims one due row (`api_claim_message_job`, `053`), applies the message mode to its
destination (practice: a listed destination keeps its message, every other one goes to the
allowlist's first phone or email, `redirected: true`), renders it from the pack revision and the
template keys frozen at queue time (`message_pack.render`, lane S5), sends it once and finishes the
row (`api_finish_message_job`). Nothing is sent when the mode, the pack, the template's registration,
the connection or the destination is missing: the row is closed as not sent with its reason, never
due again. MSG91 offers no idempotency key, so a send whose answer is lost is `delivery_unknown` and
is never sent again by itself.

A visitor's booking message (her confirmation, move, cancellation or day-before reminder, chunk 04) also carries
`linkKey`, the private link's token (`booking_link.LinkKeys`, lane K) made from the booking's `link_epoch` frozen in
the row's snapshot (080), from which the pack makes `{link}`; without the link ring there is no token, and a template
that needs one is not sent (`message_pack_missing`).

Reports (`POST /api/webhooks/msg91`) are hints: they only set `message_jobs.delivery`; the body is
never stored.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import re
from uuid import UUID

from .message_mode import MessageModeRefused
from .msg91 import Msg91Failure

LANE_CHANNELS = {'verification_sms': ('sms', 'email'), 'messages': ('whatsapp', 'sms', 'email')}
RECIPIENTS = ('visitor', 'her', 'team')
NOT_SENT = ('channel_off', 'cell_off', 'not_connected', 'message_pack_missing', 'template_unregistered',
            'no_destination', 'daily_limit', 'message_mode_missing', 'practice_recipients_missing')
REPORTED = {'delivered': 'delivered', 'read': 'read', 'failed': 'failed', 'rejected': 'failed',
            'undelivered': 'failed'}
SMS_STATUS = {'1': 'delivered', '2': 'failed', '9': 'failed', '16': 'failed', '17': 'failed',
              '20': 'failed', '25': 'failed'}
REQUEST_ID = re.compile(r'[A-Za-z0-9_.:-]{1,100}\Z')
MAX_REPORTS = 20
MAX_REPORT_BYTES = 131072
INDIA = timezone(timedelta(hours=5, minutes=30))
__all__ = ('MessageLanes', 'Report', 'note_reports', 'reports', 'run_message_job_once')


@dataclass(frozen=True)
class MessageLanes:
    """What the two lanes need from the host. Holds the connector and keys; shows only channels."""
    mode: object = field(repr=False)
    connector: object = field(default=None, repr=False)
    sender: object = field(default=None, repr=False)
    code_keys: object = field(default=None, repr=False)
    # Chunk 04 (B3/B5): the private link's ring (`booking_link.LinkKeys`, `BOOKING_BOOKING_LINK_KEYS`), or None.
    link_keys: object = field(default=None, repr=False)

    def __repr__(self):
        channels = self.connector.channels if self.connector is not None else ()
        return 'MessageLanes(channels=%r, email=%s)' % (channels, self.sender is not None)


class _Closed(Exception):
    """The row's outcome is decided without a send."""
    def __init__(self, outcome, error=None, *, attention=False):
        super().__init__(outcome)
        self.outcome, self.error, self.attention = outcome, error, attention


def _uuid(value):
    try:
        parsed = UUID(str(value))
        return type(value) is str and str(parsed) == value and bool(parsed.int)
    except (ValueError, TypeError, AttributeError):
        return False


def _field(value, name):
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _by_email(job):
    """Who may be emailed: the team, and the visitor her "My booking" code (079)."""
    return job['recipient'] == 'team' or (job.get('subject') == 'code' and job.get('kind') == 'lookupCode'
                                          and job['recipient'] == 'visitor')


def _checked(job, lane):
    """The claimed row's own shape; a row the lane cannot read is failed, never sent."""
    # The team's notices go by email only; besides them only the visitor's lookup code may go by email. Hinglish is
    # `hi-Latn` (RD-95).
    if (job.get('channel') not in LANE_CHANNELS[lane] or job.get('recipient') not in RECIPIENTS
            or (job['recipient'] == 'team' and job['channel'] != 'email')
            or (job['channel'] == 'email' and not _by_email(job))
            or job.get('language') not in ('en', 'hi', 'hi-Latn')):
        raise _Closed('failed', 'message_job_invalid', attention=True)
    if lane == 'verification_sms' and not isinstance(job.get('values_ciphertext'), str):
        raise _Closed('failed', 'message_values_invalid', attention=True)


def _route(lanes, job):
    destination = job.get('destination')
    if type(destination) is not str or not destination:
        raise _Closed('not_sent', 'no_destination')
    try:
        return (lanes.mode.email if job['channel'] == 'email' else lanes.mode.phone)(destination)
    except MessageModeRefused as refusal:
        raise _Closed('not_sent', refusal.reason) from None
    except ValueError:
        raise _Closed('not_sent', 'no_destination') from None


def _pack(store, job):
    """The pack revision the row recorded when it was queued (plan §4.1: a pack loaded later never
    changes a queued message); checked once per process and revision (`message_pack.from_store`)."""
    from . import message_pack
    from .connection import StorageUnavailable
    revision = job.get('pack_revision')
    if type(revision) is not int or revision < 1:
        raise _Closed('not_sent', 'message_pack_missing')
    try:
        row = store.message_pack_at(revision)
    except StorageUnavailable:
        # Nothing was sent: the row waits for its next attempt instead of being held as uncertain.
        raise _Closed('retry', 'message_storage_unavailable') from None
    if row is None:
        raise _Closed('not_sent', 'message_pack_missing')
    try:
        pack = message_pack.from_store(row)
    except message_pack.NotSendable as refusal:
        raise _Closed('not_sent', _reason(refusal)) from None
    except (ValueError, TypeError, KeyError):
        raise _Closed('failed', 'message_pack_invalid', attention=True) from None
    if pack is None or pack.revision != revision:
        raise _Closed('not_sent', 'message_pack_missing')
    return pack


def _reason(refusal):
    reason = getattr(refusal, 'reason', None) or (refusal.args[0] if refusal.args else None)
    return reason if reason in NOT_SENT else 'message_pack_missing'


def _link(lanes, job):
    """A visitor's booking message: `linkKey`, the token of her private link at the epoch its snapshot froze (080).
    No ring, no epoch or no booking id: no token (the pack then makes no `{link}`)."""
    from .booking_link import LinkKeys
    snapshot = job.get('snapshot')
    booking = snapshot.get('booking') if isinstance(snapshot, dict) else None
    epoch = booking.get('link_epoch') if isinstance(booking, dict) else None
    if not isinstance(lanes.link_keys, LinkKeys) or type(epoch) is not int or not _uuid(job.get('booking_id')):
        return None
    try:
        return {'linkKey': lanes.link_keys.token(job['booking_id'], epoch)}
    except ValueError:
        return None


def _values(lanes, job):
    # Chunk 04: a visitor's booking message carries its private link's token (no sealed values).
    if job.get('subject') == 'booking' and job.get('recipient') == 'visitor' and job.get('values_ciphertext') is None:
        return _link(lanes, job)
    # Only the visitor's codes carry values now (phone_code: the booking code by SMS, the lookup code by SMS or
    # email). A provider account message queued before 064 (subject `account`) carries values nothing can open any
    # more: it is failed, never sent without them.
    if not isinstance(job.get('values_ciphertext'), str):
        return None
    if job.get('subject') == 'account':
        raise _Closed('failed', 'message_values_invalid', attention=True)
    if job['channel'] != 'sms' and job.get('subject') != 'code':
        return None
    if lanes.code_keys is None:
        raise _Closed('failed', 'message_values_unavailable', attention=True)
    from .phone_code import open_values
    try:
        values = open_values(lanes.code_keys, job)
    except (ValueError, TypeError, KeyError):
        raise _Closed('failed', 'message_values_invalid', attention=True) from None
    if not isinstance(values, dict):
        raise _Closed('failed', 'message_values_invalid', attention=True)
    return values


def _render(pack, job, values):
    from . import message_pack
    subject = {key: value for key, value in job.items() if key != 'values_ciphertext'}
    subject['values'] = values
    try:
        return message_pack.render(pack, subject)
    except message_pack.NotSendable as refusal:
        raise _Closed('not_sent', _reason(refusal)) from None
    except (ValueError, TypeError, KeyError):
        raise _Closed('failed', 'message_render_failed', attention=True) from None


def _send_msg91(lanes, job, route, rendered):
    channel = job['channel']
    if lanes.connector is None or not lanes.connector.declares(channel):
        raise _Closed('not_sent', 'not_connected')
    try:
        if channel == 'whatsapp':
            name = _field(rendered, 'template_name')
            if name is None:
                raise _Closed('not_sent', 'template_unregistered')
            return lanes.connector.send_whatsapp(name, _field(rendered, 'language'), route.to,
                                                 _field(rendered, 'header') or (), _field(rendered, 'body') or (),
                                                 _field(rendered, 'buttons') or ())
        flow = _field(rendered, 'flow_id')
        if flow is None:
            raise _Closed('not_sent', 'template_unregistered')
        return lanes.connector.send_sms(flow, route.to, _field(rendered, 'values') or ())
    except Msg91Failure as failure:
        if failure.code == 'message_provider_unavailable':
            raise _Closed('retry', failure.code) from None
        if failure.code == 'delivery_unknown':
            raise _Closed('delivery_unknown', 'message_send_unconfirmed', attention=True) from None
        raise _Closed('failed', failure.code, attention=True) from None
    except ValueError:
        # Refused before any request: nothing left this process.
        raise _Closed('failed', 'message_payload_invalid', attention=True) from None


def _send_email(lanes, job, route, rendered):
    """A team notice through the existing Resend sender (its own idempotency key per row)."""
    from .mail_identity import MailIdentity, tags_for
    from .resend_email import EmailFailure, resend_attachments
    if lanes.sender is None:
        raise _Closed('retry', 'mail_connection_unavailable')
    identity = MailIdentity.current()
    reply = _field(rendered, 'reply_to')
    payload = {'from': identity.sender, 'to': [route.to], 'subject': _field(rendered, 'subject'),
               'text': _field(rendered, 'text'), 'html': _field(rendered, 'html'), 'tags': tags_for(job['id'], 1)}
    if reply is not None:
        payload['reply_to'] = reply
    first = job.get('created_at') or datetime.now(timezone.utc)
    try:
        attachments = _field(rendered, 'attachments') or []
        if attachments:
            payload['attachments'] = resend_attachments(attachments)
        binding = lanes.sender.binding({'id': job['id']}, payload)
        # The format 3 path: reply-to only when the message declares one (the team's notices: none).
        return lanes.sender.send(payload, job['id'], first, binding=binding, expected_reply_to=reply, per_message=True)
    except EmailFailure as failure:
        if failure.code == 'email_retry_window_closed':
            raise _Closed('delivery_unknown', failure.code, attention=True) from None
        if failure.definitely_rejected:
            raise _Closed('failed', failure.code, attention=True) from None
        # Resend keeps this row's idempotency key, so a later attempt cannot send it twice.
        raise _Closed('retry', failure.code) from None


def _deliver(store, lane, lanes, job):
    """(outcome, provider request id, error code, redirected, attention) for one claimed row."""
    redirected = False
    try:
        _checked(job, lane)
        route = _route(lanes, job)
        redirected = route.redirected
        pack = _pack(store, job)
        rendered = _render(pack, job, _values(lanes, job))
        identifier = (_send_email if job['channel'] == 'email' else _send_msg91)(lanes, job, route, rendered)
        return 'sent', identifier, None, redirected, False
    except _Closed as closed:
        return closed.outcome, None, closed.error, redirected, closed.attention


def run_message_job_once(store, lane, lanes):
    """One unit of work of lane `verification_sms` or `messages`."""
    if lane not in LANE_CHANNELS:
        raise ValueError('lane_invalid')
    job = store.claim_message_job(lane)
    if job is None:
        return {'processed': 0}
    if not isinstance(job, dict) or not _uuid(job.get('id')) or not _uuid(job.get('lease_token')):
        raise ValueError('message_job_invalid')
    outcome, identifier, error, redirected, attention = _deliver(store, lane, lanes, job)
    saved = store.finish_message_job(job, outcome, identifier, error, redirected)
    return {'processed': int(saved is True), 'retry': outcome == 'retry' or saved is not True,
            'attention': attention or saved is not True}


# --- MSG91's delivery reports ---

@dataclass(frozen=True)
class Report:
    request_id: str
    status: str
    failure: str | None
    reported_at: datetime | None


def _status(entry):
    event = entry.get('eventName')
    if isinstance(event, str) and event.strip().lower() in REPORTED:
        return REPORTED[event.strip().lower()]
    code = entry.get('status')
    if type(code) is int:
        code = str(code)
    if isinstance(code, str):
        lowered = code.strip().lower()
        return SMS_STATUS.get(lowered) or REPORTED.get(lowered)
    return None


def _failure(entry, status):
    if status != 'failed':
        return None
    for name in ('failureReason', 'reason'):
        value = entry.get(name)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            words = re.sub(r'[^a-z0-9]+', '_', str(value).lower()).strip('_')[:64]
            if words:
                return words
    code = entry.get('status')
    if isinstance(code, (str, int)) and not isinstance(code, bool) and str(code).strip() in SMS_STATUS:
        return 'sms_status_' + str(code).strip()
    return None


def _time(entry, now):
    for name in ('deliveryTime', 'ts', 'requestedAt'):
        value = entry.get(name)
        moment = None
        try:
            if isinstance(value, (int, float)) and not isinstance(value, bool) or (
                    isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 16):
                number = float(value)
                moment = datetime.fromtimestamp(number / 1000 if number > 1e11 else number, timezone.utc)
            elif isinstance(value, str) and 10 <= len(value) <= 40:
                moment = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
                if moment.tzinfo is None:
                    # MSG91's panel and reports give India time without an offset.
                    moment = moment.replace(tzinfo=INDIA)
        except (ValueError, OverflowError, OSError):
            moment = None
        if moment is not None and datetime(2020, 1, 1, tzinfo=timezone.utc) <= moment <= now + timedelta(days=1):
            return moment
    return None


def reports(body, *, now=None):
    """The reports this body names (at most 20): request id, status, a short failure code, the time.

    Anything else in the body is ignored and nothing of it is kept. A body that is not JSON, or
    names no `delivered`, `read` or `failed` report, gives an empty list.
    """
    if not isinstance(body, (bytes, bytearray)) or len(body) > MAX_REPORT_BYTES:
        return []
    try:
        data = json.loads(bytes(body))
    except (ValueError, UnicodeError, RecursionError):
        return []
    entries = data if isinstance(data, list) else [data]
    instant = now or datetime.now(timezone.utc)
    found = []
    for entry in entries[:100]:
        if not isinstance(entry, dict):
            continue
        identifier = entry.get('requestId')
        status = _status(entry)
        if type(identifier) is not str or not REQUEST_ID.fullmatch(identifier) or status is None:
            continue
        report = Report(identifier, status, _failure(entry, status), _time(entry, instant))
        if report not in found:
            found.append(report)
        if len(found) == MAX_REPORTS:
            break
    return found


def note_reports(store, found):
    """Record each report (duplicates are ignored by the database). Returns how many were new."""
    noted = 0
    for report in found:
        noted += store.note_message_delivery(report.request_id, report.status, report.failure,
                                             report.reported_at) is True
    return noted
