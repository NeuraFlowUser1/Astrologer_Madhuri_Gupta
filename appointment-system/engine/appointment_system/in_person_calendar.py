"""Private in-person calendar copies, confined to one declared doctor account.

The booking journal is authoritative. This adapter never sends invitations,
creates conferencing, reads other calendars, or retries a create blindly.
"""
import re
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .booking_format import format_3
from .configuration import installation, label, project_id
from .google_workspace import WorkspaceFailure, event_id
from .provider_calendar import ProviderCalendar
from .receipt_view import timestamp


def calendar_resource(booking):
    """Only the immutable booking's configured resource selects a destination."""
    try:
        resource = booking['resource_id']
        if (type(resource) is not str or resource not in installation().get('resource_calendars', {})
                or booking['service_snapshot']['resource_id'] != resource
                or booking['service_snapshot']['meeting'] != 'in_person'
                or booking.get('calendar_protocol', 'v1') != 'v1'):
            raise ValueError()
        return 'calendar_' + resource
    except (KeyError, TypeError, ValueError):
        raise WorkspaceFailure('google_calendar_binding_invalid') from None


class InPersonCalendar(ProviderCalendar):
    def __init__(self, access, resource, *, transport=None):
        # Byte-identical requests: POST and DELETE carry only sendUpdates=none.
        super().__init__(access, resource, post_params={'sendUpdates': 'none'},
                         delete_params={'sendUpdates': 'none'}, transport=transport)

    def body(self, booking):
        if calendar_resource(booking) != self.resource:
            raise WorkspaceFailure('google_calendar_binding_invalid')
        try:
            reference_id = UUID(str(booking['request_id']))
            if reference_id.int == 0 or UUID(str(booking['id'])).int == 0:
                raise ValueError()
            reference = str(reference_id)
            start, end = timestamp(booking['starts_at']), timestamp(booking['ends_at'])
            if end <= start or type(booking['practice_timezone']) is not str:
                raise ValueError()
            ZoneInfo(booking['practice_timezone'])
            identifier = event_id(booking['id'], booking['revision'])
        except (KeyError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
            raise WorkspaceFailure('google_calendar_binding_invalid') from None
        summary, description = (label() + ' · Clinic appointment',
                                'Appointment reference: ' + reference + '\nDetails stay in the clinic’s private appointment record.')
        if format_3(booking):
            # A format 3 visit (chunk 02, G1b; main agent's ruling on G1-5): any kind of business, so neutral words and
            # the booking's own number; versions 1 and 2 keep the clinic's words.
            number = booking.get('booking_number')
            if type(number) is not str or not re.fullmatch(r'[1-9][0-9]{7}', number):
                raise WorkspaceFailure('google_calendar_binding_invalid')
            summary = label() + ' · Appointment ' + number
            description = 'Appointment reference: ' + reference + '\nDetails stay in the private appointment record.'
        return {
            'id': identifier,
            'summary': summary,
            'description': description,
            'start': {'dateTime': start.isoformat(), 'timeZone': booking['practice_timezone']},
            'end': {'dateTime': end.isoformat(), 'timeZone': booking['practice_timezone']},
            'visibility': 'private', 'reminders': {'useDefault': False},
            'guestsCanInviteOthers': False, 'guestsCanModify': False, 'guestsCanSeeOtherGuests': False,
            'extendedProperties': {'private': {
                'installation': installation()['installation_id'], 'project': project_id(),
                'booking': str(UUID(str(booking['id']))), 'revision': str(booking['revision']),
                'resource': booking['resource_id']
            }}
        }

    def validate(self, event, booking):
        expected = self.body(booking)
        try:
            if (event['id'] != expected['id'] or event.get('status') == 'cancelled'
                    or event['organizer']['email'].lower() != self.owner
                    or event['extendedProperties']['private'] != expected['extendedProperties']['private']
                    or timestamp(event['start']['dateTime']) != timestamp(booking['starts_at'])
                    or timestamp(event['end']['dateTime']) != timestamp(booking['ends_at'])
                    or event.get('visibility') != 'private' or event.get('attendees', []) != []
                    or event.get('attendeesOmitted') is True or event.get('conferenceData') or event.get('hangoutLink')):
                raise ValueError()
        except (KeyError, TypeError, ValueError, AttributeError):
            raise WorkspaceFailure('google_event_mismatch') from None

    def ensure_visit(self, booking):
        body = self.body(booking)
        url = self.events + '/' + body['id']
        status, event = self.request('GET', url, statuses=(200, 404))
        if status == 404:
            status, event = self.request('POST', self.events, body=body, statuses=(200, 201, 409))
            if status == 409:
                _, event = self.request('GET', url)
        self.validate(event, booking)
        return {'state': 'ready', 'event_id': body['id']}

    def cancel_visit(self, booking):
        expected = self.body(booking)
        url = self.events + '/' + expected['id']
        status, event = self.request('GET', url, statuses=(200, 404, 410))
        if status in (404, 410):
            return
        if event.get('status') == 'cancelled':
            if event.get('id') != expected['id']:
                raise WorkspaceFailure('google_event_mismatch')
            return
        self.validate(event, booking)
        if not isinstance(event.get('etag'), str):
            raise WorkspaceFailure('google_event_mismatch')
        status, _ = self.request('DELETE', url, headers={'If-Match': event['etag']}, statuses=(204, 404, 410, 412))
        if status == 412:
            raise WorkspaceFailure('google_event_mismatch')
