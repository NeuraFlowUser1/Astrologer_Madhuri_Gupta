"""A format-3 booking's Google Meet, made on her own declared calendar (D-69).

She is the organizer and host. The event says little: the service and the
website's name, the booking number and where the booking's details are, in her
message language (the message pack's `cal.gTitle` and `cal.gDesc`), her own default
reminders and, only when the visitor gave an email that is not hers, that email as
the one guest. With no pack loaded the event is still made, in the engine's own few
words (C22): a missing pack stops messages, never the consultation. Google sends no
invitation; the website's own messages carry the link. The owner's calendar is used
only for the legacy provider `default` of a converted one-provider website (G7, chunk
02: its calendar is the website's own `calendar`, with the grant 1.x stored); nothing
here falls back to it for any other provider.

Two levels of checking (D18): while making the meeting the whole shape is
checked; before a delete only the identity is, because she may edit her own
event and the real danger is deleting someone else's.
"""
from datetime import datetime, timezone
import re
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .configuration import installation, label, project_id
from .google_oauth import GoogleFailure, provider_calendar_resource
from .google_workspace import WorkspaceFailure, event_id
from .provider_calendar import ProviderCalendar
from .receipt_view import timestamp

MEET_LINK = r'https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}'
EMAIL = r'[^\s@]+@[^\s@]+\.[^\s@]+'
ICAL_UID = r'[A-Za-z0-9][A-Za-z0-9@._+=-]{2,254}'


def event_words(booking, pack):
    """Her event's title and description from the pack, in her message language; None without a usable pack."""
    if pack is None:
        return None
    from . import message_pack
    try:
        snapshot = booking['service_snapshot']
        language = snapshot.get('message_language')
        if language not in pack.languages:
            return None
        values = {'service': message_pack._localised(snapshot.get('names'), language) or snapshot['name']}
        number = booking.get('booking_number')
        if isinstance(number, str) and re.fullmatch(r'[1-9][0-9]{7}', number):
            values['number'] = message_pack.form(pack, language, 'number', a=number[:4], b=number[4:])
            values['bookingNo'] = number
        words = {}
        for key in pack.index[message_pack.calendar_key(pack, language, 'google_meet')]:
            template = pack.templates[key]
            if template.part in ('gTitle', 'gDesc'):
                if any(values.get(name) in (None, '') for name in template.gaps):
                    return None
                words[template.part] = message_pack.text(pack, template.text, 'other', language, values, {})
        if not words.get('gTitle') or not words.get('gDesc') or len(words['gTitle']) > 300 or len(words['gDesc']) > 4000:
            return None
        return words['gTitle'], words['gDesc']
    except (KeyError, TypeError, ValueError, AttributeError, message_pack.NotSendable, message_pack.PackInvalid):
        return None


def meeting_resource(booking):
    """Her declared calendar, selected only by the immutable format-3 booking itself (G7: through
    provider_calendar_resource; the legacy provider `default` needs no resource_calendars entry and never has one)."""
    try:
        resource = booking['resource_id']
        snapshot = booking['service_snapshot']
        calendars = installation().get('resource_calendars', {})
        if (type(resource) is not str or (resource in calendars) == (resource == 'default')
                or type(snapshot['settings_version']) is not int or snapshot['settings_version'] != 3
                or snapshot['meeting'] != 'google_meet' or snapshot['resource_id'] != resource
                or booking.get('calendar_protocol', 'v1') != 'v1'):
            raise ValueError()
        return provider_calendar_resource(resource)
    except (KeyError, TypeError, ValueError, AttributeError, GoogleFailure):
        raise WorkspaceFailure('google_calendar_binding_invalid') from None


class ProviderMeeting(ProviderCalendar):
    def __init__(self, access, resource, *, transport=None, pack=None, mode=None):
        super().__init__(access, resource, post_params={'conferenceDataVersion': 1, 'sendUpdates': 'none'},
                         delete_params={'sendUpdates': 'none'}, transport=transport, legacy_default=True)
        self.pack = pack
        self.mode = mode

    def identity(self, booking):
        """The event id and private properties; the email plays no part, so a delete never depends on it."""
        if meeting_resource(booking) != self.resource:
            raise WorkspaceFailure('google_calendar_binding_invalid')
        try:
            reference_id = UUID(str(booking['request_id']))
            booking_id = UUID(str(booking['id']))
            if reference_id.int == 0 or booking_id.int == 0:
                raise ValueError()
            start, end = timestamp(booking['starts_at']), timestamp(booking['ends_at'])
            if end <= start or type(booking['practice_timezone']) is not str:
                raise ValueError()
            ZoneInfo(booking['practice_timezone'])
            identifier = event_id(booking['id'], booking['revision'])
        except (KeyError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
            raise WorkspaceFailure('google_calendar_binding_invalid') from None
        private = {'installation': installation()['installation_id'], 'project': project_id(),
                   'booking': str(booking_id), 'revision': str(booking['revision']),
                   'resource': booking['resource_id']}
        return {'id': identifier, 'reference': str(reference_id), 'start': start, 'end': end, 'private': private}

    def guests(self, booking):
        """The visitor's email as the one guest when given and not her own address."""
        email = booking.get('email')
        if email is None:
            return []
        if type(email) is not str or not re.fullmatch(EMAIL, email):
            raise WorkspaceFailure('google_customer_invalid')
        mode = getattr(self, 'mode', None)
        if mode is not None:
            # The message mode (plan §4.5; review (a) A6): in practice the guest is the visitor only when
            # listed, else the allowlist's first email; with nothing sendable, no guest at all.
            from .message_mode import MessageModeRefused
            try:
                email = mode.email(email).to
            except (MessageModeRefused, ValueError):
                return []
        return [] if email.lower() == self.owner else [{'email': email}]

    def body(self, booking):
        identity = self.identity(booking)
        name = booking['service_snapshot'].get('name')
        if type(name) is not str or not name.strip():
            raise WorkspaceFailure('google_calendar_binding_invalid')
        words = event_words(booking, self.pack)
        summary, description = words if words else (
            label() + ' · ' + name,
            'Booking reference: ' + identity['reference'] + '\nThe booking details stay in the website’s booking system.')
        return {
            'id': identity['id'],
            'summary': summary,
            'description': description,
            'start': {'dateTime': identity['start'].isoformat(), 'timeZone': booking['practice_timezone']},
            'end': {'dateTime': identity['end'].isoformat(), 'timeZone': booking['practice_timezone']},
            'visibility': 'private', 'reminders': {'useDefault': True},
            'attendees': self.guests(booking),
            'guestsCanInviteOthers': False, 'guestsCanModify': False, 'guestsCanSeeOtherGuests': False,
            'extendedProperties': {'private': identity['private']},
            'conferenceData': {'createRequest': {'requestId': identity['id'],
                                                 'conferenceSolutionKey': {'type': 'hangoutsMeet'}}},
        }

    def _same_identity(self, event, identity):
        if (event['id'] != identity['id'] or event['organizer']['email'].lower() != self.owner
                or event['extendedProperties']['private'] != identity['private']):
            raise ValueError()

    def validate_identity(self, event, booking):
        """Before a delete: id, private properties and organizer only (she may have edited the rest)."""
        identity = self.identity(booking)
        try:
            self._same_identity(event, identity)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WorkspaceFailure('google_event_mismatch') from None

    def validate_created(self, event, booking):
        """While making the meeting: identity, not cancelled, the same times and the same guests."""
        identity = self.identity(booking)
        expected = {guest['email'].lower() for guest in self.guests(booking)}
        try:
            self._same_identity(event, identity)
            guests = set()
            for attendee in event.get('attendees', []):
                email = attendee['email'].lower()
                if (attendee.get('organizer') is True or attendee.get('self') is True) and email == self.owner:
                    continue  # Google's own entry for her; any other marked entry is a guest
                guests.add(email)
            if (event.get('status') == 'cancelled' or event.get('attendeesOmitted') is True
                    or timestamp(event['start']['dateTime']) != identity['start']
                    or timestamp(event['end']['dateTime']) != identity['end']
                    or guests != expected):
                raise ValueError()
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WorkspaceFailure('google_event_mismatch') from None

    def ensure_meeting(self, booking):
        body = self.body(booking)
        if timestamp(booking['ends_at']) <= datetime.now(timezone.utc):
            raise WorkspaceFailure('google_appointment_ended')
        url = self.events + '/' + body['id']
        status, event = self.request('GET', url, statuses=(200, 404))
        if status == 404:
            status, event = self.request('POST', self.events, body=body, statuses=(200, 201, 409))
            if status == 409:
                _, event = self.request('GET', url)
        self.validate_created(event, booking)
        try:
            conference = event.get('conferenceData', {})
            state = conference.get('createRequest', {}).get('status', {}).get('statusCode')
            if state == 'pending':
                return {'state': 'waiting', 'event_id': body['id'], 'meet_url': None}
            if state != 'success' or conference.get('conferenceSolution', {}).get('key', {}).get('type') != 'hangoutsMeet':
                raise WorkspaceFailure('google_meeting_unavailable')
            videos = [point.get('uri') for point in conference.get('entryPoints', [])
                      if point.get('entryPointType') == 'video']
            if len(videos) != 1 or not isinstance(videos[0], str) or not re.fullmatch(MEET_LINK, videos[0]):
                raise WorkspaceFailure('google_meeting_invalid')
        except (AttributeError, TypeError):
            raise WorkspaceFailure('google_meeting_invalid') from None
        uid = event.get('iCalUID')
        uid = uid if isinstance(uid, str) and re.fullmatch(ICAL_UID, uid) else None
        return {'state': 'ready', 'event_id': body['id'], 'meet_url': videos[0], 'ical_uid': uid}

    def cancel_meeting(self, booking):
        identity = self.identity(booking)
        url = self.events + '/' + identity['id']
        status, event = self.request('GET', url, statuses=(200, 404, 410))
        if status in (404, 410):
            return
        if event.get('status') == 'cancelled':
            if event.get('id') != identity['id']:
                raise WorkspaceFailure('google_event_mismatch')
            return
        self.validate_identity(event, booking)
        if not isinstance(event.get('etag'), str):
            raise WorkspaceFailure('google_event_mismatch')
        status, _ = self.request('DELETE', url, headers={'If-Match': event['etag']}, statuses=(204, 404, 410, 412))
        if status == 412:
            raise WorkspaceFailure('google_event_mismatch')
