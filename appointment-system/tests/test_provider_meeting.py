"""A format-3 booking's Meet is made on her own declared calendar; no provider is contacted.

Chunk 04 Part A (D4, D6, D7, D9, D18). Google is `httpx.MockTransport`; grants are synthetic.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx

from appointment_system import configuration
from appointment_system.configuration import Profile
from appointment_system.google_oauth import Access, Grant, RESOURCE_SCOPES
from appointment_system.google_workspace import WorkspaceFailure, event_id
from appointment_system.in_person_calendar import InPersonCalendar
from appointment_system.provider_calendar import ProviderCalendar
from appointment_system.provider_meeting import ProviderMeeting, meeting_resource
from appointment_system.settings import BusinessSettings, Installation
from .fixtures import installation
from .settings_v3_cases import base
from .test_snapshot_readers_v3 import booking, booking_snapshot

HERS = 'sudha@example.test'
OTHER = 'meera@example.test'
DECLARED = {'sudha': HERS, 'meera': OTHER}
LINK = 'https://meet.google.com/abc-defg-hij'


def declared_installation():
    return installation() | {'resource_notifications': dict(DECLARED), 'resource_calendars': dict(DECLARED)}


def conference(state='success', solution='hangoutsMeet', videos=(LINK,)):
    return {'createRequest': {'status': {'statusCode': state}},
            'conferenceSolution': {'key': {'type': solution}},
            'entryPoints': [{'entryPointType': 'video', 'uri': uri} for uri in videos]
                           + [{'entryPointType': 'phone', 'uri': 'tel:+1-555-0100'}]}


class MeetingFixture(TestCase):
    def setUp(self):
        self.profile = Profile(Installation.parse(declared_installation()), BusinessSettings.parse(base()))
        bound = patch.object(configuration, '_profile', self.profile)
        bound.start()
        self.addCleanup(bound.stop)
        self.resource, self.role, self.owner = 'calendar_sudha', 'doctor-sudha', HERS
        self.grant = Grant(self.role, 'synthetic-sudha', HERS, 'synthetic-refresh', RESOURCE_SCOPES['calendar'], None,
                           (self.resource,))
        self.access = Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), self.grant)
        # The claimed payload: 038 booking_snapshot plus the worker's practice_timezone and calendar_protocol.
        self.booking = booking_snapshot(booking())
        self.requests = []

    def adapter(self, responses, cls=ProviderMeeting):
        def provider(request):
            self.requests.append(request)
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result
            if isinstance(result, httpx.Response):
                return result
            status, document = result
            return httpx.Response(status, json=document) if document is not None else httpx.Response(status)
        return cls(self.access, self.resource, transport=httpx.MockTransport(provider))

    def event(self, **changes):
        """What Google returns: her body, her as organizer (also listed among the attendees) and the Meet."""
        body = ProviderMeeting(self.access, self.resource).body(self.booking)
        attendees = [{'email': HERS, 'organizer': True, 'self': True, 'responseStatus': 'accepted'}]
        attendees += [guest | {'responseStatus': 'needsAction'} for guest in body['attendees']]
        event = body | {'organizer': {'email': HERS, 'self': True}, 'etag': '"synthetic-etag"', 'status': 'confirmed',
                        'attendees': attendees, 'conferenceData': conference(),
                        'hangoutLink': LINK}
        return event | changes

    def private(self):
        return (self.booking['full_name'], self.booking['phone'], '1992-03-04', '05:30', 'Prayagraj',
                'birth_date', 'birth_time', 'birth_place', 'Meera Verma')


class Create(MeetingFixture):
    def test_create_goes_only_to_her_calendar_with_exactly_two_parameters_and_the_agreed_body(self):
        result = self.adapter([(404, None), (201, self.event())]).ensure_meeting(self.booking)
        identifier = event_id(self.booking['id'], 1)
        # 053 (plan section 4.9): the answer also names Google's iCalUID, None when the event carries none.
        self.assertEqual(result, {'state': 'ready', 'event_id': identifier, 'meet_url': LINK, 'ical_uid': None})
        self.assertEqual([request.method for request in self.requests], ['GET', 'POST'])
        for request in self.requests:
            self.assertEqual(request.url.host, 'www.googleapis.com')
            self.assertTrue(request.url.path.startswith('/calendar/v3/calendars/' + HERS + '/events'))
            self.assertEqual(request.headers['authorization'], 'Bearer synthetic-access')
        self.assertEqual(dict(self.requests[0].url.params), {})
        self.assertEqual(self.requests[0].url.path, '/calendar/v3/calendars/' + HERS + '/events/' + identifier)
        post = self.requests[1]
        self.assertEqual(post.url.path, '/calendar/v3/calendars/' + HERS + '/events')
        self.assertEqual(list(post.url.params.multi_items()), [('conferenceDataVersion', '1'), ('sendUpdates', 'none')])
        body = json.loads(post.content)
        starts, ends = self.booking['starts_at'], self.booking['ends_at']
        self.assertEqual(body, {
            'id': identifier, 'summary': 'Example Practice · कुंडली देखना',
            'description': 'Booking reference: ' + self.booking['request_id']
                           + '\nThe booking details stay in the website’s booking system.',
            'start': {'dateTime': datetime.fromisoformat(starts).isoformat(), 'timeZone': 'Asia/Kolkata'},
            'end': {'dateTime': datetime.fromisoformat(ends).isoformat(), 'timeZone': 'Asia/Kolkata'},
            'visibility': 'private', 'reminders': {'useDefault': True},
            'attendees': [{'email': 'meera@example.test'}],
            'guestsCanInviteOthers': False, 'guestsCanModify': False, 'guestsCanSeeOtherGuests': False,
            'extendedProperties': {'private': {
                'installation': installation()['installation_id'], 'project': 'example-practice',
                'booking': self.booking['id'], 'revision': '1', 'resource': 'sudha'}},
            'conferenceData': {'createRequest': {'requestId': identifier,
                                                 'conferenceSolutionKey': {'type': 'hangoutsMeet'}}}})

    def test_nothing_private_about_the_visitor_is_sent(self):
        self.booking['preparation']['notes'] = 'Synthetic private question about marriage'
        self.adapter([(404, None), (201, self.event())]).ensure_meeting(self.booking)
        sent = self.requests[1].content.decode()
        for private in self.private() + ('Synthetic private question',):
            self.assertNotIn(private, sent)
        self.assertNotIn('+91', sent)

    def test_guests_one_for_an_email_none_without_and_none_for_her_own_address(self):
        meeting = ProviderMeeting(self.access, self.resource)
        self.assertEqual(meeting.body(self.booking)['attendees'], [{'email': 'meera@example.test'}])
        self.assertEqual(meeting.body(self.booking | {'email': None})['attendees'], [])
        self.assertEqual(meeting.body({k: v for k, v in self.booking.items() if k != 'email'})['attendees'], [])
        for own in (HERS, 'Sudha@Example.Test', 'SUDHA@EXAMPLE.TEST'):
            with self.subTest(own=own):
                self.assertEqual(meeting.body(self.booking | {'email': own})['attendees'], [])
        for wrong in ('', 'not-an-email', 'two@@example.test', 7, ['x@example.test']):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(WorkspaceFailure, 'google_customer_invalid'):
                meeting.body(self.booking | {'email': wrong})

    def test_a_found_event_is_validated_without_a_second_create(self):
        self.adapter([(200, self.event())]).ensure_meeting(self.booking)
        self.assertEqual([request.method for request in self.requests], ['GET'])

    def test_a_create_conflict_reconciles_the_same_identity(self):
        result = self.adapter([(404, None), (409, None), (200, self.event())]).ensure_meeting(self.booking)
        self.assertEqual(result['state'], 'ready')
        self.assertEqual([request.method for request in self.requests], ['GET', 'POST', 'GET'])
        self.assertEqual(self.requests[0].url, self.requests[2].url)

    def test_an_uncertain_create_is_not_retried_inside_the_attempt(self):
        with self.assertRaises(WorkspaceFailure) as failure:
            self.adapter([(404, None), httpx.ReadTimeout('synthetic')]).ensure_meeting(self.booking)
        self.assertEqual((str(failure.exception), failure.exception.uncertain), ('google_service_unavailable', True))
        self.assertEqual(len(self.requests), 2)

    def test_a_new_revision_is_a_new_event_with_a_new_identity(self):
        moved = self.booking | {'revision': 2}
        body = ProviderMeeting(self.access, self.resource).body(moved)
        self.assertEqual(body['id'], event_id(self.booking['id'], 2))
        self.assertNotEqual(body['id'], event_id(self.booking['id'], 1))
        self.assertEqual(body['extendedProperties']['private']['revision'], '2')
        self.assertEqual(body['conferenceData']['createRequest']['requestId'], body['id'])


class MeetStates(MeetingFixture):
    def test_pending_waits_and_success_with_one_valid_link_is_ready(self):
        waiting = self.adapter([(200, self.event(conferenceData=conference('pending', videos=())))])
        self.assertEqual(waiting.ensure_meeting(self.booking),
                         {'state': 'waiting', 'event_id': event_id(self.booking['id'], 1), 'meet_url': None})
        self.assertEqual(self.adapter([(200, self.event())]).ensure_meeting(self.booking)['meet_url'], LINK)

    def test_a_failed_or_foreign_conference_is_unavailable(self):
        for data in (conference('failure'), conference(solution='eventHangout'), {}, {'createRequest': {}}):
            with self.subTest(data=data), self.assertRaisesRegex(WorkspaceFailure, 'google_meeting_unavailable'):
                self.adapter([(200, self.event(conferenceData=data))]).ensure_meeting(self.booking)

    def test_no_link_two_links_or_a_malformed_link_is_invalid(self):
        for videos in ((), (LINK, 'https://meet.google.com/xyz-abcd-efg'), ('https://meet.google.com/ABC-defg-hij',),
                       ('http://meet.google.com/abc-defg-hij',), ('https://meet.google.com/abc-defg-hij?x=1',), (7,)):
            with self.subTest(videos=videos), self.assertRaisesRegex(WorkspaceFailure, 'google_meeting_invalid'):
                self.adapter([(200, self.event(conferenceData=conference(videos=videos)))]).ensure_meeting(self.booking)
        for data in ('not-an-object', conference() | {'entryPoints': ['not-an-object']}, conference() | {'entryPoints': 7}):
            with self.subTest(data=data), self.assertRaisesRegex(WorkspaceFailure, 'google_meeting_invalid'):
                self.adapter([(200, self.event(conferenceData=data))]).ensure_meeting(self.booking)

    def test_an_ended_appointment_needs_attention_and_contacts_no_one(self):
        start = datetime.now(timezone.utc) - timedelta(hours=2)
        ended = self.booking | {'starts_at': start.isoformat(), 'ends_at': (start + timedelta(minutes=45)).isoformat()}
        with self.assertRaisesRegex(WorkspaceFailure, 'google_appointment_ended'):
            self.adapter([]).ensure_meeting(ended)
        self.assertEqual(self.requests, [])


class CheckingWhileMaking(MeetingFixture):
    def test_another_organizer_identity_time_cancellation_or_guest_set_is_refused(self):
        moved = (datetime.now(timezone.utc) + timedelta(days=9)).isoformat()
        cases = {
            'organizer': {'organizer': {'email': OTHER}},
            'id': {'id': event_id(str(uuid4()), 1)},
            'private': {'extendedProperties': {'private': {'booking': str(uuid4())}}},
            'start': {'start': {'dateTime': moved}},
            'end': {'end': {'dateTime': moved}},
            'cancelled': {'status': 'cancelled'},
            'extra guest': {'attendees': self.event()['attendees'] + [{'email': 'stranger@example.test'}]},
            'missing guest': {'attendees': self.event()['attendees'][:1]},
            'omitted': {'attendeesOmitted': True},
            'attendees not a list': {'attendees': 7},
            'attendee without email': {'attendees': [{'displayName': 'x'}]},
            'no organizer': {'organizer': None},
            'malformed start': {'start': None},
        }
        for name, change in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
                self.adapter([(200, self.event(**change))]).ensure_meeting(self.booking)
            self.assertEqual(self.requests[-1].method, 'GET')

    def test_the_guest_in_another_letter_case_and_googles_own_entry_are_accepted(self):
        event = self.event(attendees=[{'email': 'MEERA@Example.Test'}, {'email': 'Sudha@Example.Test', 'self': True},
                                      {'email': HERS.upper(), 'organizer': True}],
                           organizer={'email': HERS.upper()})
        self.assertEqual(self.adapter([(200, event)]).ensure_meeting(self.booking)['state'], 'ready')
        without = self.booking | {'email': None}
        bare = self.event()
        del bare['attendees']
        meeting = ProviderMeeting(self.access, self.resource)
        meeting.validate_created(bare | {'id': event_id(self.booking['id'], 1)}, without)


    def test_a_marked_entry_with_another_email_is_a_guest_and_is_refused(self):
        for marks in ({'self': True}, {'organizer': True}, {'self': True, 'organizer': True}):
            event = self.event(attendees=self.event()['attendees'] + [{'email': 'someone-else@example.test'} | marks])
            with self.subTest(marks=marks), self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
                ProviderMeeting(self.access, self.resource).validate_created(event, self.booking)
        replaced = self.event(attendees=[{'email': 'meera@example.test', 'self': True}])
        ProviderMeeting(self.access, self.resource).validate_created(replaced, self.booking)
        alone = self.event(attendees=[{'email': 'someone-else@example.test', 'self': True}])
        with self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
            ProviderMeeting(self.access, self.resource).validate_created(alone, self.booking)


class CheckingBeforeDelete(MeetingFixture):
    def test_an_event_she_edited_is_still_deleted_with_its_etag_and_no_mail(self):
        edited = self.event(attendees=self.event()['attendees'] + [{'email': 'cohost@example.test'}],
                            visibility='public', summary='Her own words', reminders={'useDefault': False})
        self.adapter([(200, edited), (204, None)]).cancel_meeting(self.booking)
        self.assertEqual([request.method for request in self.requests], ['GET', 'DELETE'])
        delete = self.requests[1]
        self.assertEqual(delete.headers['if-match'], '"synthetic-etag"')
        self.assertEqual(list(delete.url.params.multi_items()), [('sendUpdates', 'none')])
        self.assertEqual(delete.url.path, '/calendar/v3/calendars/' + HERS + '/events/' + event_id(self.booking['id'], 1))
        self.assertEqual(delete.content, b'')

    def test_someone_elses_event_is_never_deleted(self):
        for change in ({'organizer': {'email': OTHER}}, {'extendedProperties': {'private': {'project': 'other'}}},
                       {'id': event_id(str(uuid4()), 1)}, {'organizer': 'not-an-object'}):
            with self.subTest(change=change), self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
                self.adapter([(200, self.event(**change))]).cancel_meeting(self.booking)
            self.assertEqual(self.requests[-1].method, 'GET')
        missing = self.event()
        del missing['etag']
        with self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
            self.adapter([(200, missing)]).cancel_meeting(self.booking)
        self.assertNotIn('DELETE', [request.method for request in self.requests])

    def test_absent_or_already_cancelled_is_done_without_a_delete(self):
        identifier = event_id(self.booking['id'], 1)
        adapter = self.adapter([(404, None), (410, None), (200, {'id': identifier, 'status': 'cancelled'})])
        for _ in range(3):
            adapter.cancel_meeting(self.booking)
        self.assertEqual([request.method for request in self.requests], ['GET', 'GET', 'GET'])
        with self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
            self.adapter([(200, {'id': event_id(str(uuid4()), 1), 'status': 'cancelled'})]).cancel_meeting(self.booking)

    def test_a_changed_event_at_delete_time_needs_attention(self):
        with self.assertRaisesRegex(WorkspaceFailure, 'google_event_mismatch'):
            self.adapter([(200, self.event()), (412, None)]).cancel_meeting(self.booking)
        self.adapter([(200, self.event()), (404, None)]).cancel_meeting(self.booking)

    def test_a_cancel_does_not_depend_on_the_visitors_email(self):
        self.adapter([(200, self.event()), (204, None)]).cancel_meeting(self.booking | {'email': 'not-an-email'})
        self.assertEqual(self.requests[-1].method, 'DELETE')


class Binding(MeetingFixture):
    def test_only_her_unexpired_single_calendar_grant_is_accepted(self):
        self.assertIsInstance(ProviderMeeting(self.access, self.resource), ProviderCalendar)
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        others = {
            'another role': Access('a', later, Grant('doctor-meera', 's', OTHER, 'r', RESOURCE_SCOPES['calendar'], None,
                                                     ('calendar_meera',))),
            'expired': Access('a', datetime.now(timezone.utc) - timedelta(seconds=1), self.grant),
            'not access': None,
        }
        for name, access in others.items():
            with self.subTest(name=name), self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                ProviderMeeting(access, self.resource)
        for resource in (None, 7, 'calendar', 'calendar_unknown', 'calendar_meera', 'client_sheet'):
            with self.subTest(resource=resource), self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                ProviderMeeting(self.access, resource)

    def test_a_grant_for_another_email_or_another_resource_is_refused(self):
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        email = type('Saved', (), {'role': self.role, 'email': OTHER, 'resources': (self.resource,)})()
        resources = type('Saved', (), {'role': self.role, 'email': HERS, 'resources': ('calendar_meera',)})()
        for grant in (email, resources):
            access = Access('a', later, self.grant)
            object.__setattr__(access, 'grant', grant)
            with self.subTest(grant=vars(type(grant))), self.assertRaisesRegex(WorkspaceFailure, 'binding_invalid'):
                ProviderMeeting(access, self.resource)

    def test_meeting_resource_needs_a_format_3_meet_booking_in_the_map(self):
        self.assertEqual(meeting_resource(self.booking), 'calendar_sudha')
        snapshot = self.booking['service_snapshot']
        refused = {
            'version 2 snapshot': self.booking | {'service_snapshot': {k: v for k, v in snapshot.items()
                                                                       if k != 'settings_version'}},
            'string version': self.booking | {'service_snapshot': snapshot | {'settings_version': '3'}},
            'boolean version': self.booking | {'service_snapshot': snapshot | {'settings_version': True}},
            'in person': self.booking | {'service_snapshot': snapshot | {'meeting': 'in_person'}},
            'no map entry': self.booking | {'resource_id': 'asha',
                                            'service_snapshot': snapshot | {'resource_id': 'asha'}},
            'resource mismatch': self.booking | {'service_snapshot': snapshot | {'resource_id': 'meera'}},
            'legacy protocol': self.booking | {'calendar_protocol': 'legacy-sarsa004'},
            'resource not text': self.booking | {'resource_id': 7},
            'snapshot not object': self.booking | {'service_snapshot': 'x'},
            'no snapshot': {k: v for k, v in self.booking.items() if k != 'service_snapshot'},
            'not a booking': None,
        }
        for name, row in refused.items():
            with self.subTest(name=name), self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                meeting_resource(row)
        self.assertEqual(meeting_resource({k: v for k, v in self.booking.items() if k != 'calendar_protocol'}),
                         'calendar_sudha')

    def test_her_adapter_refuses_another_calendars_booking_and_corrupt_facts(self):
        meeting = self.adapter([])  # any request would fail the test: no response is queued
        meera = deepcopy(self.booking)
        meera['resource_id'] = 'meera'
        meera['service_snapshot']['resource_id'] = 'meera'
        self.assertEqual(meeting_resource(meera), 'calendar_meera')
        identity_faults = {
            'her colleague': (meera, 'google_calendar_binding_invalid'),
            'zero reference': (self.booking | {'request_id': '00000000-0000-0000-0000-000000000000'},
                               'google_calendar_binding_invalid'),
            'zero booking': (self.booking | {'id': '00000000-0000-0000-0000-000000000000'}, 'google_calendar_binding_invalid'),
            'bad reference': (self.booking | {'request_id': 'not-a-uuid'}, 'google_calendar_binding_invalid'),
            'unknown zone': (self.booking | {'practice_timezone': 'Nowhere/Else'}, 'google_calendar_binding_invalid'),
            'no zone': (self.booking | {'practice_timezone': None}, 'google_calendar_binding_invalid'),
            'empty time': (self.booking | {'ends_at': self.booking['starts_at']}, 'google_calendar_binding_invalid'),
            'no start': (self.booking | {'starts_at': None}, 'google_calendar_binding_invalid'),
            'no revision': (self.booking | {'revision': 0}, 'google_revision_invalid'),
        }
        for name, (row, code) in identity_faults.items():
            for operation in (meeting.ensure_meeting, meeting.cancel_meeting):
                with self.subTest(name=name, operation=operation.__name__), self.assertRaisesRegex(WorkspaceFailure, code):
                    operation(row)
        for name in (' ', None, 7):
            row = self.booking | {'service_snapshot': self.booking['service_snapshot'] | {'name': name}}
            with self.subTest(name=name), self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                meeting.ensure_meeting(row)
        self.assertEqual(self.requests, [])


class Confinement(MeetingFixture):
    def test_her_adapter_sends_only_its_two_parameters(self):
        meeting = self.adapter([(201, self.event()), (204, None)])
        event = meeting.events + '/' + event_id(self.booking['id'], 1)
        body = meeting.body(self.booking)
        for method, url, kwargs in [
                ('POST', meeting.events, {'body': body, 'params': {'conferenceDataVersion': 1, 'sendUpdates': 'all'}}),
                ('POST', meeting.events, {'body': body, 'params': {'conferenceDataVersion': 1}}),
                ('POST', meeting.events, {'body': body, 'params': {'conferenceDataVersion': 1, 'sendUpdates': 'none',
                                                                    'maxAttendees': 1}}),
                ('DELETE', event, {'headers': {'If-Match': 'e'}, 'params': {'sendUpdates': 'all'}}),
                ('DELETE', event, {'headers': {'If-Match': 'e'}, 'params': {'conferenceDataVersion': 1,
                                                                             'sendUpdates': 'none'}}),
                ('GET', event, {'params': {'sendUpdates': 'none'}}),
                ('GET', event, {'params': {}})]:
            with self.subTest(method=method, params=kwargs['params']), \
                    self.assertRaisesRegex(WorkspaceFailure, 'google_endpoint_invalid'):
                meeting.request(method, url, **kwargs)
        self.assertEqual(self.requests, [])
        meeting.request('POST', meeting.events, body=body, statuses=(201,),
                        params={'conferenceDataVersion': 1, 'sendUpdates': 'none'})
        meeting.request('DELETE', event, headers={'If-Match': 'e'}, statuses=(204,), params={'sendUpdates': 'none'})
        self.assertEqual([list(request.url.params.multi_items()) for request in self.requests],
                         [[('conferenceDataVersion', '1'), ('sendUpdates', 'none')], [('sendUpdates', 'none')]])

    def test_the_in_person_adapter_refuses_conference_parameters(self):
        with patch.object(configuration, '_profile', self.profile):
            private = self.adapter([], cls=InPersonCalendar)
            for params in ({'conferenceDataVersion': 1, 'sendUpdates': 'none'}, {'conferenceDataVersion': 1},
                           {'sendUpdates': 'all'}):
                with self.subTest(params=params), self.assertRaisesRegex(WorkspaceFailure, 'google_endpoint_invalid'):
                    private.request('POST', private.events, body={'id': 'x'}, params=params)
        self.assertEqual(self.requests, [])

    def test_only_her_events_url_and_one_deterministic_event_are_reachable(self):
        meeting = self.adapter([])
        event = meeting.events + '/' + event_id(self.booking['id'], 1)
        foreign = 'https://www.googleapis.com/calendar/v3/calendars/' + OTHER + '/events'
        for method, url, kwargs in [
                ('PATCH', event, {}), ('PUT', event, {'body': {}}), ('GET', 'https://evil.example.test/', {}),
                ('GET', 'http://www.googleapis.com' + event[len('https://www.googleapis.com'):], {}),
                ('GET', event + '?alt=json', {}), ('GET', event + '#x', {}), ('GET', meeting.events, {}),
                ('GET', foreign + '/' + event_id(self.booking['id'], 1), {}), ('GET', event + 'a', {}),
                ('POST', event, {'body': {}}), ('POST', foreign, {'body': {}}), ('POST', meeting.events, {}),
                ('POST', meeting.events, {'body': {}, 'headers': {'If-Match': 'e'}}),
                ('GET', event, {'headers': {'If-Match': 'e'}}), ('GET', event, {'body': {}}),
                ('DELETE', event, {'headers': {'If-Match': 'bad\n'}}), ('DELETE', event, {'headers': {'If-Match': ''}}),
                ('DELETE', event, {'headers': {'If-Match': 'x' * 1025}}), ('DELETE', event, {'headers': {'If-Match': 7}}),
                ('DELETE', event, {'headers': {'If-Match': 'e', 'X-Other': 'y'}})]:
            with self.subTest(method=method, url=url[-20:], kwargs=str(kwargs)[:40]), \
                    self.assertRaisesRegex(WorkspaceFailure, 'google_endpoint_invalid'):
                meeting.request(method, url, **kwargs)
        self.assertEqual(self.requests, [])

    def test_every_request_of_both_adapters_uses_the_eight_second_provider_timeout(self):
        import appointment_system.provider_calendar as shared
        for cls in (ProviderMeeting, InPersonCalendar):
            with self.subTest(adapter=cls.__name__), \
                    patch.object(shared, 'provider_timeout', wraps=shared.provider_timeout) as timeout:
                adapter = self.adapter([(404, None), (204, None)], cls=cls)
                url = adapter.events + '/' + event_id(self.booking['id'], 1)
                adapter.request('GET', url, statuses=(404,))
                adapter.request('DELETE', url, headers={'If-Match': 'e'}, statuses=(204,))
                self.assertEqual(timeout.call_args_list, [((8,), {}), ((8,), {})])

    def test_an_access_that_expires_before_the_request_is_not_used(self):
        meeting = self.adapter([])
        object.__setattr__(meeting, 'access', Access('a', datetime.now(timezone.utc) - timedelta(seconds=1), self.grant))
        with self.assertRaisesRegex(WorkspaceFailure, 'google_access_unavailable'):
            meeting.request('GET', meeting.events + '/' + event_id(self.booking['id'], 1))
        self.assertEqual(self.requests, [])

    def test_responses_are_bounded_and_uncertain_writes_are_marked(self):
        for response, code in [
                (httpx.Response(302, headers={'location': 'https://evil.example.test'}), 'google_service_unavailable'),
                (httpx.Response(500), 'google_service_unavailable'),
                (httpx.Response(200, text='plain words'), 'google_response_invalid'),
                (httpx.Response(200, json=[]), 'google_response_invalid'),
                (httpx.Response(200, content=b' ' * 262145, headers={'content-type': 'application/json'}),
                 'google_response_invalid'),
                (httpx.Response(200, content=b'{"x":' + b'[' * 40 + b'0' + b']' * 40 + b'}',
                                headers={'content-type': 'application/json'}), 'google_service_unavailable'),
                (httpx.ConnectError('synthetic'), 'google_service_unavailable')]:
            with self.subTest(code=code, response=str(response)[:40]), self.assertRaisesRegex(WorkspaceFailure, code) as failure:
                self.adapter([response]).ensure_meeting(self.booking)
            self.assertFalse(failure.exception.uncertain)
        with self.assertRaises(WorkspaceFailure) as failure:
            self.adapter([(404, None), (500, None)]).ensure_meeting(self.booking)
        self.assertTrue(failure.exception.uncertain)
        with self.assertRaises(WorkspaceFailure) as failure:
            self.adapter([(404, None), httpx.Response(201, text='plain')]).ensure_meeting(self.booking)
        self.assertEqual((str(failure.exception), failure.exception.uncertain), ('google_response_invalid', True))
