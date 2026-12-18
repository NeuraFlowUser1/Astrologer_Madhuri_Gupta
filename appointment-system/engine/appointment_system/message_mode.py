"""The message mode: practice messages reach only the declared practice recipients (plan §4.5, C16).

Two protected host values, read on their own and never shown:
`BOOKING_MESSAGE_MODE` (`practice` or `live`) and `BOOKING_MESSAGE_PRACTICE_TO`
(`{"phones": [1-10 E.164 numbers], "emails": [1-10 addresses]}`; the first phone and the first
email are the owner's and receive every message whose own destination is not on the list).

The rule, as the money session's payment mode (its C3): a development build sends practice only,
in any installation; a `test` or `development` installation sends practice only; a sealed release in
a `production` installation sends only the mode it declares. A missing or malformed declaration where
one is needed, or `live` where it is not allowed, sends nothing (`message_mode_missing`); practice
with no usable allowlist sends nothing (`practice_recipients_missing`). One check covers every
channel: WhatsApp, SMS and every email (both email outboxes and the email codes, through
`resend_email.py`).
"""
from dataclasses import dataclass, field
import json
import re

MODE_VALUE = 'BOOKING_MESSAGE_MODE'
PRACTICE_VALUE = 'BOOKING_MESSAGE_PRACTICE_TO'
MODES = ('practice', 'live')
MAX_RECIPIENTS = 10
MAX_VALUE_BYTES = 8192
PHONE = re.compile(r'\+[1-9][0-9]{6,14}\Z')
REASONS = ('message_mode_missing', 'practice_recipients_missing')
__all__ = ('MODE_VALUE', 'PRACTICE_VALUE', 'MessageMode', 'MessageModeRefused', 'PracticeRecipients',
           'Route', 'message_mode', 'normal_email', 'normal_phone', 'practice_recipients')


class MessageModeRefused(Exception):
    """Nothing may be sent; `reason` is a `message_jobs.not_sent_reason` value."""
    def __init__(self, reason):
        if reason not in REASONS:
            reason = 'message_mode_missing'
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Route:
    """Where one message really goes. The address never appears in `repr`."""
    to: str = field(repr=False)
    redirected: bool


def normal_phone(value):
    """A mobile number as E.164 (`+` and digits), or None. Spaces and dashes are not accepted."""
    if type(value) is not str or not PHONE.fullmatch(value):
        return None
    import phonenumbers
    try:
        number = phonenumbers.parse(value, None)
    except phonenumbers.NumberParseException:
        return None
    if number.extension or not phonenumbers.is_valid_number(number):
        return None
    formatted = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    return formatted if formatted == value else None


def normal_email(value, *, production):
    """An email address in the form compared against the allowlist (lower-cased), or None."""
    if type(value) is not str or not 3 <= len(value) <= 254 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        return None
    from email_validator import EmailNotValidError, validate_email
    try:
        checked = validate_email(value, check_deliverability=False, test_environment=not production)
    except EmailNotValidError:
        return None
    return checked.normalized.lower()


class PracticeRecipients:
    """The declared practice allowlist. Shows only how many of each it holds."""
    __slots__ = ('phones', 'emails')

    def __init__(self, phones, emails):
        self.phones, self.emails = tuple(phones), tuple(emails)

    def __repr__(self):
        return 'PracticeRecipients(phones=%d, emails=%d)' % (len(self.phones), len(self.emails))

    def counts(self):
        return {'phones': len(self.phones), 'emails': len(self.emails)}


def practice_recipients(value, *, production):
    """Parse `BOOKING_MESSAGE_PRACTICE_TO`; any fault raises ValueError (nothing is sent)."""
    if type(value) is not str or not 0 < len(value.encode('utf8')) <= MAX_VALUE_BYTES:
        raise ValueError('Practice recipients are missing or oversized.')
    try:
        config = json.loads(value, object_pairs_hook=_unique, parse_constant=_refuse)
    except (ValueError, TypeError, RecursionError):
        raise ValueError('Practice recipients are not valid JSON.') from None
    if type(config) is not dict or set(config) != {'phones', 'emails'}:
        raise ValueError('Practice recipients need exactly phones and emails.')
    phones, emails = config['phones'], config['emails']
    for listed in (phones, emails):
        if type(listed) is not list or not 1 <= len(listed) <= MAX_RECIPIENTS:
            raise ValueError('Practice recipients need 1 to 10 phones and 1 to 10 emails.')
    numbers = [normal_phone(phone) for phone in phones]
    addresses = [normal_email(email, production=production) for email in emails]
    if (None in numbers or None in addresses or len(set(numbers)) != len(numbers)
            or len(set(addresses)) != len(addresses)):
        raise ValueError('Practice recipients must be distinct, valid mobile numbers and email addresses.')
    return PracticeRecipients(numbers, addresses)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def _refuse(value):
    raise ValueError('number_constant')


@dataclass(frozen=True)
class MessageMode:
    """The installation's message mode as its host values declare it; never raises when built."""
    environment: str
    development: bool
    declared: str | None
    recipients: PracticeRecipients | None = field(repr=False, compare=False)
    recipients_declared: bool = field(repr=False)

    @property
    def accepted(self):
        """`practice`, `live` or None (nothing is sent)."""
        if self.declared not in (None, *MODES) or self.environment not in ('production', 'test', 'development'):
            return None
        if self.development or self.environment != 'production':
            return 'practice' if self.declared in (None, 'practice') else None
        return self.declared

    @property
    def reason(self):
        if self.declared not in (None, *MODES):
            return 'message_mode_invalid'
        if self.development:
            return 'live_refused_on_development_build' if self.declared == 'live' else 'development_build_practice_only'
        if self.environment != 'production':
            return 'live_refused_outside_production' if self.declared == 'live' else 'installation_practice_only'
        return 'message_mode_missing' if self.declared is None else 'message_mode_declared'

    def sendable(self):
        """None when messages may be sent; otherwise the `not_sent_reason` for every message."""
        if self.accepted is None:
            return 'message_mode_missing'
        if self.accepted == 'practice' and self.recipients is None:
            return 'practice_recipients_missing'
        return None

    def phone(self, destination):
        """The route of one WhatsApp message or SMS to `destination` (E.164)."""
        refused = self.sendable()
        if refused is not None:
            raise MessageModeRefused(refused)
        number = normal_phone(destination)
        if self.accepted == 'live':
            if number is None:
                raise ValueError('Message destination is not a valid mobile number.')
            return Route(number, False)
        if number is not None and number in self.recipients.phones:
            return Route(number, False)
        return Route(self.recipients.phones[0], True)

    def email(self, destination):
        """The route of one email to `destination`."""
        refused = self.sendable()
        if refused is not None:
            raise MessageModeRefused(refused)
        if self.accepted == 'live':
            return Route(destination, False)
        address = normal_email(destination, production=self.environment == 'production')
        if address is not None and address in self.recipients.emails:
            return Route(destination, False)
        return Route(self.recipients.emails[0], True)

    def evidence(self):
        """Fixed words and counts only: never a number or an address."""
        return {'declared': self.declared, 'build': 'development' if self.development else 'sealed',
                'accepted': self.accepted, 'reason': self.reason,
                'practice_recipients': self.recipients.counts() if self.recipients is not None else None,
                'practice_recipients_declared': self.recipients_declared}


def message_mode(environment, *, development=None):
    """The one message mode of a host: what `hosting.py` and `tools.messages` both build.

    `development` None reads this copy's own verified manifest (`payment_configuration.development_build`),
    so a development build is practice only without any host value saying so.
    """
    from .configuration import installation
    from .payment_configuration import development_build
    facts = installation()
    value = environment.get(MODE_VALUE)
    declared = None if value is None else value if value in MODES else 'invalid'
    raw = environment.get(PRACTICE_VALUE)
    recipients = None
    if raw is not None:
        try:
            recipients = practice_recipients(raw, production=facts['environment'] == 'production')
        except ValueError:
            recipients = None
    build = development_build() if development is None else development is not False
    return MessageMode(facts['environment'], build, declared, recipients, raw is not None)
