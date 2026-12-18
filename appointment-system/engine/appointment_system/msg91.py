"""MSG91: one bounded request per WhatsApp template or SMS, its connection reads and its report key.

The host value `BOOKING_MSG91` (protected) is read on its own:
`{"version": 1, "installation_id", "environment", "authkey", "whatsapp": {"integrated_number"} | null,
"sms": {"sender": "<6 letters>"} | null, "webhook_keys": [1-2 secrets]}`. It is never shown in `repr`,
logs or evidence; the evidence says only that it parsed and which channels it declares.

Request shapes follow MSG91's own published files (read 24 November 2026): WhatsApp templates through
`POST /api/v5/whatsapp/whatsapp-outbound-message/bulk/` (one recipient per request), SMS through
`POST /api/v5/flow` (the DLT template id and the sender header live on MSG91's template, not in the
call). Two names are not in those files and live only here, to be confirmed on MSG91 before any real
send (plan risk 3): the URL button's component (`URL_BUTTON`) and the SMS variable names (`SMS_VARIABLE`).

MSG91 offers no idempotency key, so this module never retries. An answer is one of: sent (with
MSG91's request id), `message_credentials_rejected` (401/403), `message_rejected` (MSG91 refused the
request; never retried), `message_provider_unavailable` (the request was not taken; retried later) or
`delivery_unknown` (the request may have been taken but its answer was lost; never sent again).
"""
from dataclasses import dataclass, field
import hmac
import json
import re

import httpx

from .request_budget import BudgetExpired, chunks, provider_timeout

API = 'https://control.msg91.com/api/v5/'
WHATSAPP_SEND = API + 'whatsapp/whatsapp-outbound-message/bulk/'
SMS_SEND = API + 'flow'
WHATSAPP_NUMBERS = API + 'whatsapp/whatsapp-activation/'
SMS_FLOWS = API + 'flows'
VALUE_NAME = 'BOOKING_MSG91'
# The two names MSG91's published files do not give (plan risk 3); confirmed at the practice-accounts session.
URL_BUTTON = {'subtype': 'url', 'type': 'text'}
SMS_VARIABLE = 'VAR{}'
CHANNELS = ('whatsapp', 'sms')
MAX_RESPONSE = 65536
MAX_VALUE_BYTES = 16384
MAX_VALUES = 20
MAX_VALUE_LENGTH = 1024
AUTHKEY = re.compile(r'[A-Za-z0-9_-]{16,128}\Z')
INTEGRATED_NUMBER = re.compile(r'[1-9][0-9]{7,14}\Z')
SENDER = re.compile(r'[A-Z]{6}\Z')
TEMPLATE_NAME = re.compile(r'[a-z0-9_]{1,512}\Z')
FLOW_ID = re.compile(r'[A-Za-z0-9]{1,64}\Z')
LANGUAGE = re.compile(r'[a-z]{2,3}(?:_[A-Z]{2})?\Z')
REQUEST_ID = re.compile(r'[A-Za-z0-9_.:-]{1,100}\Z')
E164 = re.compile(r'\+[1-9][0-9]{6,14}\Z')
FAILURES = ('message_credentials_rejected', 'message_rejected', 'message_provider_unavailable', 'delivery_unknown')
__all__ = ('Msg91', 'Msg91Failure', 'Msg91Value', 'Msg91Webhook', 'host_msg91', 'msg91_value', 'recipient')


class Msg91Failure(Exception):
    """A send or read that did not succeed; `code` is one of `FAILURES`."""
    def __init__(self, code):
        if code not in FAILURES:
            code = 'delivery_unknown'
        super().__init__(code)
        self.code = code


def recipient(number):
    """E.164 (`+919876543210`) to MSG91's form (`919876543210`)."""
    if type(number) is not str or not E164.fullmatch(number):
        raise ValueError('Message destination is not a valid mobile number.')
    return number[1:]


def _values(values, minimum=0):
    if (not isinstance(values, (list, tuple)) or not minimum <= len(values) <= MAX_VALUES
            or any(type(v) is not str or not 1 <= len(v) <= MAX_VALUE_LENGTH or '\x00' in v for v in values)):
        raise ValueError('Message values are invalid.')
    return list(values)


@dataclass(frozen=True)
class Msg91:
    """MSG91 for this installation. Holds the authkey; shows only which channels it declares."""
    authkey: str = field(repr=False)
    integrated_number: str | None = field(repr=False)
    sender: str | None = field(repr=False)
    transport: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if (type(self.authkey) is not str or not AUTHKEY.fullmatch(self.authkey)
                or (self.integrated_number is not None and (type(self.integrated_number) is not str
                    or not INTEGRATED_NUMBER.fullmatch(self.integrated_number)))
                or (self.sender is not None and (type(self.sender) is not str or not SENDER.fullmatch(self.sender)))
                or (self.integrated_number is None and self.sender is None)):
            raise ValueError('MSG91 configuration is incomplete.')

    def __repr__(self):
        return 'Msg91(channels=%r)' % (self.channels,)

    @property
    def channels(self):
        return tuple(c for c, v in (('whatsapp', self.integrated_number), ('sms', self.sender)) if v is not None)

    def declares(self, channel):
        return channel in self.channels

    def address(self, channel):
        """What the connection records as its sender: the WhatsApp number or the SMS header (not secrets)."""
        if channel == 'whatsapp':
            return self.integrated_number
        if channel == 'sms':
            return self.sender
        raise ValueError('Unknown message channel.')

    def _headers(self):
        return {'authkey': self.authkey, 'accept': 'application/json', 'content-type': 'application/json'}

    def _exchange(self, method, url, payload=None):
        """One request. Returns (status, parsed JSON or None); classifies transport faults only."""
        raw = None if payload is None else json.dumps(payload, ensure_ascii=False, separators=(',', ':'),
                                                     allow_nan=False).encode()
        if raw is not None and len(raw) > MAX_RESPONSE:
            raise ValueError('Message request is too large.')
        sent = False
        try:
            with httpx.Client(transport=self.transport, timeout=provider_timeout(8), trust_env=False,
                              follow_redirects=False) as client:
                sent = True
                with client.stream(method, url, content=raw, headers=self._headers()) as response:
                    body = bytearray()
                    for chunk in chunks(response):
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE:
                            raise Msg91Failure('delivery_unknown')
                    try:
                        data = json.loads(bytes(body))
                    except (ValueError, UnicodeError, RecursionError):
                        data = None
                    return response.status_code, data
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol):
            # The request never left this process: nothing can have been sent.
            raise Msg91Failure('message_provider_unavailable') from None
        except (BudgetExpired, httpx.HTTPError, UnicodeError):
            raise Msg91Failure('delivery_unknown' if sent else 'message_provider_unavailable') from None

    @staticmethod
    def _outcome(status, data):
        """A send's answer: MSG91's request id, or the failure it means (never retried by this module)."""
        if status in (401, 403):
            raise Msg91Failure('message_credentials_rejected')
        if status in (429, 503):
            raise Msg91Failure('message_provider_unavailable')
        if status in (400, 404, 405, 409, 413, 415, 422):
            raise Msg91Failure('message_rejected')
        if status != 200:
            # 500, 502, 504 and anything else: the request may have been taken.
            raise Msg91Failure('delivery_unknown')
        if not isinstance(data, dict):
            raise Msg91Failure('delivery_unknown')
        if (data.get('hasError') is True or data.get('type') == 'error'
                or (isinstance(data.get('status'), str) and data['status'].lower() in ('fail', 'failed', 'error'))):
            raise Msg91Failure('message_rejected')
        return data

    def send_whatsapp(self, template_name, language, to, header_values=(), body_values=(), button_values=()):
        """One approved WhatsApp template to one number (E.164). Returns MSG91's request id."""
        if self.integrated_number is None:
            raise ValueError('WhatsApp is not declared for this installation.')
        if type(template_name) is not str or not TEMPLATE_NAME.fullmatch(template_name):
            raise ValueError('WhatsApp template name is invalid.')
        if type(language) is not str or not LANGUAGE.fullmatch(language):
            raise ValueError('WhatsApp template language is invalid.')
        header, body = _values(header_values), _values(body_values)
        # One entry per button in template order: a URL button's value, or None for a button that needs none
        # (a fixed link, a reply button); the component keeps the button's own position.
        if not isinstance(button_values, (list, tuple)) or len(button_values) > 10:
            raise ValueError('Message values are invalid.')
        buttons = {i: v for i, v in enumerate(button_values) if v is not None}
        _values(list(buttons.values()))
        if len(header) > 1 or len(buttons) > 2:
            raise ValueError('WhatsApp templates carry at most one header value and two URL button values.')
        components = {}
        components.update({'header_%d' % (i + 1): {'type': 'text', 'value': v} for i, v in enumerate(header)})
        components.update({'body_%d' % (i + 1): {'type': 'text', 'value': v} for i, v in enumerate(body)})
        components.update({'button_%d' % (i + 1): dict(URL_BUTTON, value=v) for i, v in buttons.items()})
        payload = {'integrated_number': self.integrated_number, 'content_type': 'template',
                   'payload': {'messaging_product': 'whatsapp', 'type': 'template',
                               'template': {'name': template_name, 'language': {'code': language, 'policy': 'deterministic'},
                                            'to_and_components': [{'to': [recipient(to)], 'components': components}]}}}
        data = self._outcome(*self._exchange('POST', WHATSAPP_SEND, payload))
        identifier = data.get('request_id')
        if type(identifier) is not str or not REQUEST_ID.fullmatch(identifier):
            raise Msg91Failure('delivery_unknown')
        return identifier

    def send_sms(self, flow_id, to, values=()):
        """One registered SMS template (MSG91 flow) to one number (E.164). Returns MSG91's request id."""
        if self.sender is None:
            raise ValueError('SMS is not declared for this installation.')
        if type(flow_id) is not str or not FLOW_ID.fullmatch(flow_id):
            raise ValueError('SMS template id is invalid.')
        person = {'mobiles': recipient(to)}
        person.update({SMS_VARIABLE.format(i + 1): v for i, v in enumerate(_values(values))})
        payload = {'template_id': flow_id, 'short_url': '0', 'recipients': [person]}
        data = self._outcome(*self._exchange('POST', SMS_SEND, payload))
        identifier = data.get('message')
        if data.get('type') != 'success' or type(identifier) is not str or not REQUEST_ID.fullmatch(identifier):
            raise Msg91Failure('delivery_unknown')
        return identifier

    def check(self, channel):
        """One harmless authenticated read for `channel` (the team's connect and check steps).

        True when MSG91 accepts the authkey; `message_credentials_rejected` on 401/403 or an
        authentication refusal in the answer; any other fault is `message_provider_unavailable`.
        """
        if not self.declares(channel):
            raise ValueError('This channel is not declared for this installation.')
        try:
            status, data = self._exchange('GET', WHATSAPP_NUMBERS if channel == 'whatsapp' else SMS_FLOWS)
        except Msg91Failure:
            raise Msg91Failure('message_provider_unavailable') from None
        if status in (401, 403):
            raise Msg91Failure('message_credentials_rejected')
        if status != 200 or not isinstance(data, (dict, list)):
            raise Msg91Failure('message_provider_unavailable')
        if isinstance(data, dict) and (data.get('hasError') is True or data.get('type') == 'error'
                                       or str(data.get('status', '')).lower() in ('fail', 'failed', 'error')):
            words = json.dumps(data).lower()
            if 'auth' in words:
                raise Msg91Failure('message_credentials_rejected')
            raise Msg91Failure('message_provider_unavailable')
        return True


class Msg91Webhook:
    """The custom header MSG91 sends with every report (MSG91 signs nothing; plan §4.4, C18)."""
    __slots__ = ('_keys',)
    HEADER = 'x-booking-webhook-key'

    def __init__(self, keys):
        keys = tuple(keys)
        if not 1 <= len(keys) <= 2 or len(set(keys)) != len(keys) or any(
                type(k) is not str or not 32 <= len(k) <= 256 or any(ord(c) < 33 or ord(c) > 126 for c in k) for k in keys):
            raise ValueError('Message report keys are invalid.')
        self._keys = tuple(k.encode() for k in keys)

    def __repr__(self):
        return 'Msg91Webhook(keys=%d)' % len(self._keys)

    def accepts(self, headers):
        """Exactly one header whose value equals one of the keys; every key compared in constant time."""
        values = headers.getlist(self.HEADER) if hasattr(headers, 'getlist') else [
            v for k, v in headers.items() if k.lower() == self.HEADER]
        if len(values) != 1 or type(values[0]) is not str or not 1 <= len(values[0]) <= 256:
            return False
        given = values[0].encode('utf8', 'replace')
        matched = False
        for key in self._keys:
            matched |= hmac.compare_digest(given, key)
        return matched


class Msg91Value:
    """The parsed host value: the connector and the report keys. Shows only the declared channels."""
    __slots__ = ('connector', 'webhook')

    def __init__(self, connector, webhook):
        self.connector, self.webhook = connector, webhook

    def __repr__(self):
        return 'Msg91Value(channels=%r)' % (self.connector.channels,)


def msg91_value(value, *, transport=None):
    """Parse `BOOKING_MSG91`; any fault raises ValueError (MSG91 then counts as not set up)."""
    from .configuration import installation
    if type(value) is not str or not 0 < len(value.encode('utf8')) <= MAX_VALUE_BYTES:
        raise ValueError('MSG91 value is missing or oversized.')
    from .errors import Rejected
    from .serialization import decode
    try:
        config = decode(value)
    except Rejected:
        raise ValueError('MSG91 value is not valid JSON.') from None
    facts = installation()
    if (type(config) is not dict or set(config) != {'version', 'installation_id', 'environment', 'authkey',
                                                    'whatsapp', 'sms', 'webhook_keys'}
            or type(config['version']) is not int or config['version'] != 1
            or config['installation_id'] != facts['installation_id'] or config['environment'] != facts['environment']):
        raise ValueError('MSG91 value belongs to a different installation.')
    whatsapp, sms = config['whatsapp'], config['sms']
    if whatsapp is not None and (type(whatsapp) is not dict or set(whatsapp) != {'integrated_number'}):
        raise ValueError('MSG91 WhatsApp entry is invalid.')
    if sms is not None and (type(sms) is not dict or set(sms) != {'sender'}):
        raise ValueError('MSG91 SMS entry is invalid.')
    keys = config['webhook_keys']
    if type(keys) is not list or config['authkey'] in keys:
        raise ValueError('MSG91 report keys are invalid.')
    connector = Msg91(config['authkey'], whatsapp['integrated_number'] if whatsapp else None,
                      sms['sender'] if sms else None, transport=transport)
    return Msg91Value(connector, Msg91Webhook(keys))


def host_msg91(environment, *, transport=None):
    """(connector, webhook, evidence) from this host's environment; never raises."""
    raw = environment.get(VALUE_NAME)
    if raw is None:
        return None, None, {'parsed': False, 'declared': False, 'channels': []}
    try:
        parsed = msg91_value(raw, transport=transport)
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        return None, None, {'parsed': False, 'declared': True, 'channels': []}
    return parsed.connector, parsed.webhook, {'parsed': True, 'declared': True,
                                              'channels': sorted(parsed.connector.channels)}
