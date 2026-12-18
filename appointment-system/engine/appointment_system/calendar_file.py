"""The calendar files a format-3 email carries (RFC 5545; iTIP methods of RFC 5546).

One file holds one event: the consultation's time in UTC, its title and description in
the visitor's language (the message pack's `cal.iTitle` and `cal.iDesc`), a reminder
30 minutes before (`cal.iAlarm`), and the sending mailbox as the organizer, which a
calendar needs before it honours a cancellation. The event's UID is the Google
event's own iCalUID when the meeting is a Google Meet, so a calendar that already
holds the event from Google sees one event, not two.

A move makes a new Google event (D-101), so the moved email carries two files: the
new time with its new UID, and the earlier time marked cancelled (`METHOD:CANCEL`,
`STATUS:CANCELLED`, a SEQUENCE above the original's). What each calendar does with a
cancellation is not established; the words say "for the calendars that accept it".

No name, phone, birth detail or question ever enters a file (chunk 04 D6): the
caller passes only the filled calendar words, which carry the booking number and
the astrologer's short name. A visit's file also names its place (`LOCATION`, chunk
02 G1): the business's own place, never a visitor's detail.
"""
import base64
import re
from dataclasses import dataclass
from datetime import datetime, timezone

PRODUCT = '-//{host}//Bookings//EN'
UID = re.compile(r'[A-Za-z0-9][A-Za-z0-9@._+=-]{0,254}')
HOST = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+')
MAILBOX = re.compile(r'[^\s@<>"]+@[^\s@<>"]+\.[^\s@<>"]+')
FILENAME = re.compile(r'booking-[0-9]{8}(?:-earlier-time|-earlier-event)?\.ics')
METHODS = ('PUBLISH', 'CANCEL')
MAX_TEXT = 2000
MAX_FILE = 16384


class CalendarInvalid(ValueError):
    """A value that cannot go into a calendar file; the email is then not made."""


@dataclass(frozen=True)
class CalendarEvent:
    method: str
    uid: str
    organizer: str
    organizer_name: str
    starts_at: datetime
    ends_at: datetime
    stamp: datetime
    summary: str
    description: str
    alarm: str | None
    sequence: int
    site_host: str
    attendee: str | None = None
    location: str | None = None

    def __post_init__(self):
        if self.method not in METHODS or not UID.fullmatch(self.uid or ''):
            raise CalendarInvalid('calendar_event_invalid')
        if not isinstance(self.organizer, str) or not MAILBOX.fullmatch(self.organizer) or len(self.organizer) > 254:
            raise CalendarInvalid('calendar_event_invalid')
        if not isinstance(self.site_host, str) or not HOST.fullmatch(self.site_host):
            raise CalendarInvalid('calendar_event_invalid')
        for moment in (self.starts_at, self.ends_at, self.stamp):
            if not isinstance(moment, datetime) or moment.utcoffset() is None:
                raise CalendarInvalid('calendar_event_invalid')
        if self.ends_at <= self.starts_at or type(self.sequence) is not int or not 0 <= self.sequence <= 1000:
            raise CalendarInvalid('calendar_event_invalid')
        for value in (self.summary, self.description, self.organizer_name):
            _checked_text(value)
        if self.alarm is not None:
            _checked_text(self.alarm)
        if self.method == 'CANCEL' and self.sequence < 1:
            raise CalendarInvalid('calendar_event_invalid')
        if self.attendee is not None and (not isinstance(self.attendee, str) or len(self.attendee) > 254
                                          or not MAILBOX.fullmatch(self.attendee)):
            raise CalendarInvalid('calendar_event_invalid')
        if self.location is not None:
            _checked_text(self.location)


def _checked_text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise CalendarInvalid('calendar_text_invalid')
    if any((ord(c) < 32 and c != '\n') or ord(c) == 127 for c in value):
        raise CalendarInvalid('calendar_text_invalid')
    return value


def escape_text(value: str) -> str:
    """RFC 5545 §3.3.11: backslash, semicolon and comma escaped; a line break as \\n."""
    return (_checked_text(value).replace('\\', '\\\\').replace(';', '\\;')
            .replace(',', '\\,').replace('\n', '\\n'))


def _parameter(value: str) -> str:
    """A quoted parameter value (RFC 5545 §3.2): no DQUOTE and no control character."""
    if '"' in _checked_text(value) or '\n' in value:
        raise CalendarInvalid('calendar_text_invalid')
    return '"' + value + '"'


def fold(line: str) -> bytes:
    """One content line folded at 75 octets (§3.1), never inside a UTF-8 sequence."""
    raw = line.encode('utf-8')
    if len(raw) <= 75:
        return raw + b'\r\n'
    pieces, start, limit = [], 0, 75
    while start < len(raw):
        end = min(start + limit, len(raw))
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:
            end -= 1  # step back to the start of a character
        pieces.append(raw[start:end])
        start, limit = end, 74  # a continuation line starts with one space
    return b'\r\n '.join(pieces) + b'\r\n'


def utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def render(event: CalendarEvent) -> bytes:
    """The whole file: CRLF line ends, lines folded, text escaped."""
    cancelled = event.method == 'CANCEL'
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:' + PRODUCT.format(host=event.site_host),
             'CALSCALE:GREGORIAN', 'METHOD:' + event.method, 'BEGIN:VEVENT',
             'UID:' + event.uid, 'DTSTAMP:' + utc(event.stamp),
             'DTSTART:' + utc(event.starts_at), 'DTEND:' + utc(event.ends_at),
             'SEQUENCE:' + str(event.sequence),
             'ORGANIZER;CN=' + _parameter(event.organizer_name) + ':mailto:' + event.organizer]
    if event.attendee is not None:
        lines.append('ATTENDEE;RSVP=FALSE:mailto:' + event.attendee)
    lines += [
             'SUMMARY:' + escape_text(event.summary), 'DESCRIPTION:' + escape_text(event.description)]
    if event.location is not None:
        lines.append('LOCATION:' + escape_text(event.location))
    lines += [
             'STATUS:' + ('CANCELLED' if cancelled else 'CONFIRMED'), 'TRANSP:OPAQUE']
    if event.alarm is not None and not cancelled:
        lines += ['BEGIN:VALARM', 'ACTION:DISPLAY', 'TRIGGER:-PT30M',
                  'DESCRIPTION:' + escape_text(event.alarm), 'END:VALARM']
    lines += ['END:VEVENT', 'END:VCALENDAR']
    data = b''.join(fold(line) for line in lines)
    if len(data) > MAX_FILE:
        raise CalendarInvalid('calendar_file_too_large')
    return data


def attachment(filename: str, event: CalendarEvent) -> dict:
    """The Rendered email's attachment shape: {filename, content_b64, content_type}."""
    if not isinstance(filename, str) or not FILENAME.fullmatch(filename):
        raise CalendarInvalid('calendar_filename_invalid')
    return {'filename': filename,
            'content_b64': base64.b64encode(render(event)).decode('ascii'),
            'content_type': 'text/calendar; charset=utf-8; method=' + event.method}


def default_uid(booking_number: str, site_host: str) -> str:
    """The UID of an event that has no Google event (a meeting that is not Google Meet)."""
    if not isinstance(booking_number, str) or not re.fullmatch(r'[1-9][0-9]{7}', booking_number):
        raise CalendarInvalid('calendar_event_invalid')
    return booking_number + '@' + site_host


def parse(data: bytes) -> list[tuple[str, str]]:
    """Unfold and split a file into (name with parameters, value) pairs; used by the evidence check.

    It refuses anything this module would not write: a bare LF, a line over 75 octets,
    or a continuation that does not start with one space.
    """
    if not data.endswith(b'\r\n') or b'\n' in data.replace(b'\r\n', b''):
        raise CalendarInvalid('calendar_file_invalid')
    physical = data[:-2].split(b'\r\n')
    if any(len(line) > 75 for line in physical):
        raise CalendarInvalid('calendar_file_invalid')
    logical: list[bytes] = []
    for line in physical:
        if line.startswith(b' '):
            if not logical:
                raise CalendarInvalid('calendar_file_invalid')
            logical[-1] += line[1:]
        else:
            logical.append(line)
    pairs = []
    for line in logical:
        text = line.decode('utf-8')
        name, sep, value = text.partition(':')
        if not sep:
            raise CalendarInvalid('calendar_file_invalid')
        if name.startswith('ORGANIZER;CN="'):
            close = text.index('"', len('ORGANIZER;CN="'))
            name, value = text[:close + 1], text[close + 2:]
        pairs.append((name, value))
    return pairs


def unescape_text(value: str) -> str:
    out, index = [], 0
    while index < len(value):
        char = value[index]
        if char == '\\' and index + 1 < len(value):
            nxt = value[index + 1]
            out.append('\n' if nxt in 'nN' else nxt)
            index += 2
            continue
        out.append(char)
        index += 1
    return ''.join(out)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


__all__ = ['CalendarEvent', 'CalendarInvalid', 'attachment', 'default_uid', 'escape_text', 'fold', 'now',
           'parse', 'render', 'unescape_text', 'utc']
