"""Google orchestration preserves ownership, retry identity and uncertain results.

Provider/database ports are synthetic here; transport and native transaction
proofs remain in the existing workspace and SQL resource suites.
"""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from appointment_system.connection import StorageUnavailable
from appointment_system.google_delivery import run_google_delivery_once
from appointment_system.google_oauth import GoogleFailure
from appointment_system.google_records import prepare_owner_workbook, workspace_for_record, copy_booking_record
from appointment_system.google_workspace import WorkspaceFailure

from . import old_rows


class GoogleJobBoundaries(TestCase):
    def setUp(self):
        self.store = Mock(spec_set=['claim_google_delivery', 'finish_google_delivery', 'claim_google_workbook',
            'begin_google_workbook_create', 'finish_google_workbook', 'mapped_google_row', 'assign_sheet_row'])
        self.store.finish_google_delivery.return_value = True
        self.workspace = Mock(spec_set=['cancel_meeting', 'ensure_meeting', 'bind_volume', 'check_capacity',
            'create_workbook', 'find_workbook', 'prepare_workbook', 'write_booking_row', 'workbook_project'])
        self.workspace.workbook_project.return_value = 'synthetic-project'
        self.services = SimpleNamespace(google=SimpleNamespace(settings=SimpleNamespace(client_id='new-google-client')))
        self.access = SimpleNamespace(client_id='retained-google-client', grant=SimpleNamespace(subject='saved-owner'))
        self.job = {'id': str(uuid4()), 'kind': 'booking_calendar', 'recipient_role': 'calendar', 'attempts': 2,
                    'payload': {'synthetic': 'booking'}}
        self.store.claim_google_delivery.return_value = self.job
        self.saved = {'subject': 'saved-owner', 'lease': str(uuid4()), 'intent': str(uuid4()),
                      'action': 'create', 'spreadsheet_id': 'synthetic-sheet'}
        self.store.claim_google_workbook.return_value = self.saved

    def test_empty_resource_queue_does_no_provider_work_and_lost_finish_is_not_done(self):
        self.store.claim_google_delivery.return_value = None
        self.assertEqual(run_google_delivery_once(self.store, self.services, resource='client_sheet'), {'processed': 0})
        self.store.claim_google_delivery.assert_called_once_with('client_sheet')
        self.store.finish_google_delivery.assert_not_called()
        self.store.claim_google_delivery.return_value = self.job | {'kind': 'sheet_booking'}
        with patch('appointment_system.google_delivery.copy_booking_record', return_value='synthetic-sheet'):
            for result in (False, None, 1):
                self.store.finish_google_delivery.return_value = result
                self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 0, 'retry': True})
        self.assertEqual(self.store.finish_google_delivery.call_args.args[1:5], ('done', 'synthetic-sheet', None, None))

    def test_calendar_waiting_completion_and_obsolete_work_keep_distinct_outcomes(self):
        with patch('appointment_system.google_delivery.refresh_connection', return_value=self.access) as refresh, \
                patch('appointment_system.google_delivery.Workspace', return_value=self.workspace):
            for state in ('waiting', 'ready'):
                self.workspace.ensure_meeting.return_value = {'event_id': 'synthetic-event', 'meet_url': None if state == 'waiting' else 'https://meet.google.com/abc-defg-hij', 'state': state}
                result = run_google_delivery_once(self.store, self.services)
                self.assertEqual(result, {'processed': 1, 'state': 'waiting' if state == 'waiting' else 'done'})
                if state == 'waiting':
                    self.assertEqual(self.store.finish_google_delivery.call_args.args[-1], 15)
            refresh.assert_called_with(self.store, self.services, 'client', resource='calendar')
            self.workspace.reset_mock()
            self.store.claim_google_delivery.return_value = self.job | {'obsolete': True}
            self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 1, 'state': 'obsolete'})
            self.workspace.cancel_meeting.assert_called_once_with(self.job['payload'])
            self.workspace.ensure_meeting.assert_not_called()
            self.store.claim_google_delivery.return_value = self.job | {'kind': 'booking_cancelled'}
            self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 1, 'state': 'done'})
            self.assertEqual(self.workspace.cancel_meeting.call_count, 2)

    def test_provider_identity_conflicts_require_attention_and_storage_failure_keeps_lease_unfinished(self):
        with patch('appointment_system.google_delivery.refresh_connection', return_value=self.access), \
                patch('appointment_system.google_delivery.Workspace', return_value=self.workspace):
            for failure, state in [(WorkspaceFailure('google_event_mismatch'), 'attention'),
                                    (WorkspaceFailure('google_workbook_sharing_mismatch'), 'attention'),
                                    (GoogleFailure('google_reconnect_required'), 'failed')]:
                self.workspace.ensure_meeting.side_effect = failure
                self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 1, 'state': state})
                self.assertEqual(self.store.finish_google_delivery.call_args.args[4], str(failure))
            self.store.finish_google_delivery.reset_mock()
            self.workspace.ensure_meeting.side_effect = StorageUnavailable('synthetic unknown commit')
            with self.assertRaises(StorageUnavailable):
                run_google_delivery_once(self.store, self.services)
            self.store.finish_google_delivery.assert_not_called()
        self.store.claim_google_delivery.return_value = self.job | {'kind': 'booking_cancelled', 'recipient_role': 'agency_sheet'}
        self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 1, 'state': 'failed'})
        self.assertEqual(self.store.finish_google_delivery.call_args.args[4], 'google_record_job_invalid')

    def test_workbook_creation_requires_saved_intent_and_uses_retained_google_client(self):
        self.store.begin_google_workbook_create.return_value = True
        self.store.finish_google_workbook.return_value = True
        self.workspace.create_workbook.return_value = 'synthetic-created-sheet'
        with patch('appointment_system.google_records.refresh_connection', return_value=self.access), \
                patch('appointment_system.google_records.Workspace', return_value=self.workspace):
            _, saved = prepare_owner_workbook(self.store, self.services, 'client')
            self.assertEqual(saved['spreadsheet_id'], 'synthetic-created-sheet')
            self.store.claim_google_workbook.assert_called_once_with('client', 'retained-google-client')
            self.workspace.prepare_workbook.assert_called_once_with('synthetic-created-sheet', self.saved['intent'])
            self.workspace.reset_mock()
            self.store.begin_google_workbook_create.return_value = False
            with self.assertRaisesRegex(WorkspaceFailure, 'creation_unresolved'):
                prepare_owner_workbook(self.store, self.services, 'client')
            self.workspace.create_workbook.assert_not_called()
            self.workspace.prepare_workbook.assert_not_called()

    def test_discovery_never_creates_a_second_workbook_or_claims_an_unknown_save_succeeded(self):
        self.saved['action'] = 'discover'
        with patch('appointment_system.google_records.refresh_connection', return_value=self.access), \
                patch('appointment_system.google_records.Workspace', return_value=self.workspace):
            self.workspace.find_workbook.return_value = None
            with self.assertRaisesRegex(WorkspaceFailure, 'creation_unresolved'):
                prepare_owner_workbook(self.store, self.services, 'client')
            self.workspace.prepare_workbook.assert_not_called()
            self.workspace.find_workbook.return_value = 'synthetic-existing-sheet'
            self.store.finish_google_workbook.return_value = False
            with self.assertRaisesRegex(WorkspaceFailure, 'save_uncertain'):
                prepare_owner_workbook(self.store, self.services, 'client')
            self.store.finish_google_workbook.return_value = True
            self.assertEqual(prepare_owner_workbook(self.store, self.services, 'client')[1]['spreadsheet_id'], 'synthetic-existing-sheet')
        self.workspace.create_workbook.assert_not_called()
        self.store.begin_google_workbook_create.assert_not_called()

    def test_unavailable_foreign_or_review_workbook_is_not_prepared(self):
        with patch('appointment_system.google_records.refresh_connection', return_value=self.access), \
                patch('appointment_system.google_records.Workspace', return_value=self.workspace):
            for saved, code in [(None, 'google_workbook_unavailable'),
                                (self.saved | {'subject': 'foreign'}, 'google_workbook_owner_mismatch'),
                                (self.saved | {'action': 'review', 'code': 'saved-review-reason'}, 'saved-review-reason'),
                                (self.saved | {'action': 'unknown'}, 'google_workbook_unavailable')]:
                self.store.claim_google_workbook.return_value = saved
                with self.assertRaisesRegex(WorkspaceFailure, code):
                    prepare_owner_workbook(self.store, self.services, 'client')
            self.store.claim_google_workbook.return_value = self.saved | {'action': 'ready'}
            self.assertEqual(prepare_owner_workbook(self.store, self.services, 'client')[1]['spreadsheet_id'], 'synthetic-sheet')
        self.workspace.check_capacity.assert_not_called()
        self.workspace.prepare_workbook.assert_not_called()

    def test_pinned_record_cannot_move_owner_client_workbook_or_intent(self):
        mapped = self.saved | {'client_id': 'retained-google-client', 'grant_id': str(uuid4()), 'values': ['saved-history']}
        with patch('appointment_system.google_records.refresh_connection', return_value=self.access) as refresh, \
                patch('appointment_system.google_records.Workspace', return_value=self.workspace):
            for changed in ({'subject': 'foreign'}, {'client_id': 'new-google-client'}):
                self.store.mapped_google_row.return_value = mapped | changed
                with self.assertRaisesRegex(WorkspaceFailure, 'owner_mismatch'):
                    workspace_for_record(self.store, self.services, 'client', self.job['id'], 'booking')
            self.store.mapped_google_row.return_value = mapped
            workspace, saved = workspace_for_record(self.store, self.services, 'client', self.job['id'], 'booking')
            refresh.assert_called_with(self.store, self.services, 'client', grant_id=mapped['grant_id'])
            self.assertIs(workspace, self.workspace)
            self.assertEqual(saved, mapped)
        job = self.job | {'kind': 'sheet_booking', 'recipient_role': 'client_sheet'}
        with patch('appointment_system.google_records.workspace_for_record', return_value=(self.workspace, mapped)):
            for assigned in (None, mapped | {'spreadsheet_id': 'foreign-sheet'}, mapped | {'intent': str(uuid4())}):
                self.store.assign_sheet_row.return_value = assigned
                with self.assertRaisesRegex(WorkspaceFailure, 'assignment_unavailable'):
                    copy_booking_record(self.store, self.services, job)
            self.workspace.write_booking_row.assert_not_called()
            self.store.assign_sheet_row.return_value = mapped | {'row': 2}
            self.assertEqual(copy_booking_record(self.store, self.services, job), 'synthetic-sheet')
            # 055 (S6): the row write names the history row it replaces, none here.
            self.workspace.write_booking_row.assert_called_once_with('synthetic-sheet', mapped['intent'], 2, ['saved-history'],
                                                                     replaces=None)
        for changed in ({'kind': 'unknown'}, {'recipient_role': 'calendar'}):
            with self.assertRaisesRegex(WorkspaceFailure, 'job_invalid'):
                copy_booking_record(self.store, self.services, job | changed)


class FormatThreeMeetDispatch(TestCase):
    """Chunk 04 (D4): a format-3 Meet goes to her declared calendar or into attention, never to the owner's."""

    def setUp(self):
        from copy import deepcopy
        from datetime import datetime, timedelta, timezone
        from appointment_system import configuration
        from appointment_system.configuration import Profile
        from appointment_system.google_oauth import Access, Grant, RESOURCE_SCOPES
        from appointment_system.settings import BusinessSettings, Installation
        from .settings_v3_cases import base
        from .test_provider_meeting import declared_installation
        from .test_snapshot_readers_v3 import booking, booking_snapshot
        self.deepcopy = deepcopy
        self.profile = Profile(Installation.parse(declared_installation()), BusinessSettings.parse(base()))
        bound = patch.object(configuration, '_profile', self.profile)
        bound.start()
        self.addCleanup(bound.stop)
        grant = Grant('doctor-sudha', 'synthetic-sudha', 'sudha@example.test', 'synthetic-refresh',
                      RESOURCE_SCOPES['calendar'], None, ('calendar_sudha',))
        self.access = Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)
        self.payload = booking_snapshot(booking())
        self.store = Mock(spec_set=['claim_google_delivery', 'finish_google_delivery'])
        self.store.finish_google_delivery.return_value = True
        self.services = SimpleNamespace(resources=object())
        self.requests = []

    def job(self, **changes):
        return {'id': str(uuid4()), 'kind': 'booking_calendar', 'recipient_role': 'calendar', 'attempts': 1,
                'payload': self.payload} | changes

    def google(self, responses):
        import httpx
        def provider(request):
            self.requests.append(request)
            status, document = responses.pop(0)
            return httpx.Response(status, json=document) if document is not None else httpx.Response(status)
        return httpx.MockTransport(provider)

    def event(self, payload):
        from appointment_system.provider_meeting import ProviderMeeting
        from .test_provider_meeting import conference
        body = ProviderMeeting(self.access, 'calendar_sudha').body(payload)
        return body | {'organizer': {'email': 'sudha@example.test'}, 'etag': '"synthetic-etag"',
                       'conferenceData': conference()}

    def run_job(self, job, responses=(), services=None):
        self.store.claim_google_delivery.return_value = job
        with patch('appointment_system.google_delivery.refresh_resource_connection', return_value=self.access) as hers, \
                patch('appointment_system.google_delivery.refresh_connection') as owners, \
                patch('appointment_system.google_delivery.Workspace') as owner_calendar:
            result = run_google_delivery_once(self.store, services or self.services,
                                              transport=self.google(list(responses)))
        owners.assert_not_called()
        owner_calendar.assert_not_called()
        return result, hers

    def test_a_confirmation_claims_only_her_calendar_and_records_the_link(self):
        from appointment_system.google_workspace import event_id
        result, hers = self.run_job(self.job(), [(404, None), (201, self.event(self.payload))])
        self.assertEqual(result, {'processed': 1, 'state': 'done'})
        hers.assert_called_once_with(self.store, self.services.resources, 'calendar_sudha')
        self.assertEqual(self.store.finish_google_delivery.call_args.args[1:5],
                         ('done', event_id(self.payload['id'], 1), 'https://meet.google.com/abc-defg-hij', None))
        self.assertEqual({request.url.path.split('/events')[0] for request in self.requests},
                         {'/calendar/v3/calendars/sudha@example.test'})

    def test_a_pending_conference_waits_fifteen_seconds(self):
        from .test_provider_meeting import conference
        event = self.event(self.payload) | {'conferenceData': conference('pending', videos=())}
        result, _ = self.run_job(self.job(), [(200, event)])
        self.assertEqual(result['state'], 'waiting')
        self.assertEqual(self.store.finish_google_delivery.call_args.args[-1], 15)

    def test_no_map_entry_needs_attention_without_any_google_request_or_owner_refresh(self):
        payload = self.deepcopy(self.payload)
        payload['resource_id'] = 'asha'
        payload['service_snapshot']['resource_id'] = 'asha'
        for job in (self.job(payload=payload), self.job(payload=payload, kind='booking_cancelled'),
                    self.job(payload=payload, obsolete=True)):
            with self.subTest(kind=job['kind'], obsolete=job.get('obsolete')):
                result, hers = self.run_job(job)
                self.assertEqual(result, {'processed': 1, 'state': 'attention'})
                hers.assert_not_called()
                self.assertEqual(self.store.finish_google_delivery.call_args.args[4], 'google_calendar_binding_invalid')
        self.assertEqual(self.requests, [])

    def test_a_malformed_payload_is_refused_before_any_calendar_is_chosen(self):
        for payload in (None, ['booking'], {'service_snapshot': 'not-an-object'}):
            with self.subTest(payload=payload):
                result, hers = self.run_job(self.job(payload=payload))
                self.assertEqual(result, {'processed': 1, 'state': 'failed'})
                self.assertEqual(self.store.finish_google_delivery.call_args.args[4], 'google_record_job_invalid')
                hers.assert_not_called()

    def test_a_missing_resource_registry_retries_and_never_uses_the_owner(self):
        result, hers = self.run_job(self.job(), services=SimpleNamespace(resources=None))
        self.assertEqual(result, {'processed': 1, 'state': 'failed'})
        self.assertEqual(self.store.finish_google_delivery.call_args.args[4], 'google_connection_unavailable')
        hers.assert_not_called()

    def test_her_broken_connection_retries(self):
        self.store.claim_google_delivery.return_value = self.job()
        with patch('appointment_system.google_delivery.refresh_resource_connection',
                   side_effect=GoogleFailure('google_reconnect_required')), \
                patch('appointment_system.google_delivery.refresh_connection') as owners:
            self.assertEqual(run_google_delivery_once(self.store, self.services), {'processed': 1, 'state': 'failed'})
        owners.assert_not_called()

    def test_a_move_and_a_cancel_remove_her_event(self):
        from appointment_system.google_workspace import event_id
        old = event_id(self.payload['id'], 1)
        for job, state in ((self.job(obsolete=True), 'obsolete'), (self.job(kind='booking_cancelled'), 'done')):
            with self.subTest(state=state):
                self.requests.clear()
                result, hers = self.run_job(job, [(200, self.event(self.payload)), (204, None)])
                self.assertEqual(result, {'processed': 1, 'state': state})
                hers.assert_called_once_with(self.store, self.services.resources, 'calendar_sudha')
                self.assertEqual([request.method for request in self.requests], ['GET', 'DELETE'])
                self.assertEqual(self.requests[1].url.path, '/calendar/v3/calendars/sudha@example.test/events/' + old)
                self.assertEqual(dict(self.requests[1].url.params), {'sendUpdates': 'none'})

    def test_a_contact_correction_makes_the_new_revision_with_the_corrected_guest(self):
        import json
        from appointment_system.google_workspace import event_id
        corrected = self.payload | {'revision': 2, 'email': 'meera.verma@example.test', 'phone': '+919800000000'}
        self.run_job(self.job(kind='booking_cancelled'), [(200, self.event(self.payload)), (204, None)])
        self.assertEqual(self.requests[-1].url.path.rsplit('/', 1)[1], event_id(self.payload['id'], 1))
        self.requests.clear()
        result, _ = self.run_job(self.job(payload=corrected), [(404, None), (201, self.event(corrected))])
        self.assertEqual(result['state'], 'done')
        body = json.loads(self.requests[1].content)
        self.assertEqual(body['id'], event_id(self.payload['id'], 2))
        self.assertEqual(body['attendees'], [{'email': 'meera.verma@example.test'}])
        self.assertNotIn('+919800000000', self.requests[1].content.decode())

    def test_an_unmarked_snapshot_goes_to_the_owner_calendar_on_a_format_3_installation(self):
        # Chunk 03, RD-69 (the main agent's ruling MR-12): a booking is format 3 only when its own snapshot says so,
        # whatever the installation's document. Before, a format 3 installation sent an unmarked snapshot to attention;
        # on a website moved from 1.x that snapshot is an old booking's, whose Meet 1.x made on the owner's calendar,
        # so it goes there: `Workspace` on the website's own `calendar` resource (provider `default`'s on a moved
        # one-provider website, 065:42-47). A format 3 snapshot never does (every other case of this class).
        # Chunk 03 (map row V-8): the old booking is a real one, the calendar job a worker claimed for a version 1 Meet
        # booking (shape `v1-meet-booking`, `tests/old_rows.py`), its snapshot unmarked as 1.x left it.
        payload = old_rows.reads('v1-meet-booking', 'confirmed-meet')['calendar_job']['payload']
        self.assertNotIn('settings_version', payload['service_snapshot'])
        self.store.claim_google_delivery.return_value = self.job(payload=payload)
        workspace = Mock(spec_set=['ensure_meeting', 'cancel_meeting'])
        workspace.ensure_meeting.return_value = {'state': 'ready', 'event_id': 'e', 'meet_url': 'https://meet.google.com/abc-defg-hij'}
        with patch('appointment_system.google_delivery.refresh_connection', return_value='owner-access') as owners, \
                patch('appointment_system.google_delivery.refresh_resource_connection') as hers, \
                patch('appointment_system.google_delivery.Workspace', return_value=workspace) as owner_calendar:
            self.assertEqual(run_google_delivery_once(self.store, self.services)['state'], 'done')
        owners.assert_called_once_with(self.store, self.services, 'client', resource='calendar')
        owner_calendar.assert_called_once_with('owner-access', transport=None)
        workspace.ensure_meeting.assert_called_once_with(payload)
        hers.assert_not_called()

    def test_older_formats_keep_the_owner_path_and_in_person_keeps_her_private_copy(self):
        # Chunk 03 (plan section 8.1, RD-69): no installation serves a version 1 document any more; an older snapshot
        # keeps the owner path on the class's format 3 installation (its own snapshot decides).
        # The older snapshot is a real one: a version 1 Meet booking's calendar job as a worker claimed it (map row V-8,
        # shape `v1-meet-booking`, `tests/old_rows.py`).
        older = old_rows.reads('v1-meet-booking', 'confirmed-meet')['calendar_job']['payload']
        self.assertEqual(older['service_snapshot']['meeting'], 'google_meet')
        self.store.claim_google_delivery.return_value = self.job(payload=older)
        workspace = Mock(spec_set=['ensure_meeting', 'cancel_meeting'])
        workspace.ensure_meeting.return_value = {'state': 'ready', 'event_id': 'e', 'meet_url': 'https://meet.google.com/abc-defg-hij'}
        with patch('appointment_system.google_delivery.refresh_connection', return_value='owner-access') as owners, \
                patch('appointment_system.google_delivery.refresh_resource_connection') as hers, \
                patch('appointment_system.google_delivery.Workspace', return_value=workspace) as owner_calendar:
            self.assertEqual(run_google_delivery_once(self.store, self.services)['state'], 'done')
        owners.assert_called_once_with(self.store, self.services, 'client', resource='calendar')
        owner_calendar.assert_called_once_with('owner-access', transport=None)
        hers.assert_not_called()
        in_person = self.deepcopy(self.payload)
        in_person['service_snapshot']['meeting'] = 'in_person'
        self.store.claim_google_delivery.return_value = self.job(payload=in_person)
        adapter = Mock(spec_set=['ensure_visit', 'cancel_visit'])
        adapter.ensure_visit.return_value = {'event_id': 'private-copy'}
        with patch('appointment_system.google_delivery.refresh_resource_connection', return_value=self.access) as hers, \
                patch('appointment_system.google_delivery.InPersonCalendar', return_value=adapter), \
                patch('appointment_system.google_delivery.ProviderMeeting') as meeting:
            self.assertEqual(run_google_delivery_once(self.store, self.services)['state'], 'done')
        hers.assert_called_once_with(self.store, self.services.resources, 'calendar_sudha')
        meeting.assert_not_called()

    def test_the_owner_calendar_body_refuses_a_format_3_snapshot(self):
        from datetime import datetime, timedelta, timezone
        from appointment_system.google_oauth import Access, Grant, OWNERS, scopes_for
        from appointment_system.google_workspace import Workspace
        grant = Grant('client', 'subject', OWNERS['client'], 'synthetic-refresh', scopes_for('client'))
        owner = Workspace(Access('a', datetime.now(timezone.utc) + timedelta(hours=1), grant),
                          transport=self.google([]))
        for snapshot in (self.payload['service_snapshot'], {'settings_version': None, 'name': 'x'}):
            with self.subTest(snapshot=snapshot.get('settings_version')):
                for operation in (owner.calendar_body, owner.cancel_meeting, owner.ensure_meeting):
                    with self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
                        operation(self.payload | {'service_snapshot': snapshot})
        self.assertEqual(self.requests, [])
