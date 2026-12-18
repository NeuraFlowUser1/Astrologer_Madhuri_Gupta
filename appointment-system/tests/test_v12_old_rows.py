"""Old rows after the move (chunk 03, plan sections 8.2 and 8.4; RD-69; the main agent's ruling MR-12).

A website moved from 1.x keeps treating its pre-move bookings as old. A booking is format 3 only when its own frozen
snapshot says `settings_version` 3 (`booking_format.format_3`, the twin of SQL's
`service_snapshot->'settings_version'='3'::jsonb`); the installation's document no longer decides, because every website
2.0 serves has a format 3 document. So, on a moved website:

- an old Meet booking's calendar job goes to the owner's calendar (`Workspace` on the website's own `calendar`
  resource), as 1.x made it, and a format 3 Meet never does;
- an old booking's 'Appointments' row keeps its 21 cells and its birth details; a new one has 22 cells, the booking
  number last, and no birth details (D-104);
- the 1.x 'Appointments' tab (21 columns: 1.x `sheet_layout.py` made each tab exactly as wide as its headers) is widened
  once, the first time the worker prepares it: one column appended, the 22nd header written, both read back; any other
  tab is refused unchanged;
- the fence (plan section 8.2; the survey's section 6, group A): a booking made after the move reaches none of the
  Python readers kept for old rows only.

The first part runs in this process on a pretend Google. The second (`MovedOldRows`) runs on databases made and filled
by the 1.x releases' own tools and moved by `tools/install/move.py`, as `test_move_end_to_end` makes them, only when
asked: `BOOKING_MOVE_PROOF_TARGET` names `abs-implementation-pg16` or `-pg18`, with the older releases beside this one,
`BOOKING_AGE_BINARY` and Node. The older release's tool makes and owns that container and the proof removes it
afterwards; never run it while another tool holds a container of that name.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote
from uuid import uuid4

import httpx

from appointment_system import configuration, sheet_layout
from appointment_system.booking_format import format_3
from appointment_system.configuration import Profile
from appointment_system.google_delivery import run_google_delivery_once
from appointment_system.google_oauth import Access, Grant, OWNERS, RESOURCE_SCOPES, scopes_for
from appointment_system.google_records import sheet_values
from appointment_system.google_workspace import PROJECT, Workspace, WorkspaceFailure, event_id
from appointment_system.settings import BusinessSettings, Installation
from appointment_system.sheet_layout import BOOKING_NUMBER_HEADER, appointment_headers
from appointment_system.sheet_projection import BOOKING_HEADERS, ENQUIRY_HEADERS, run_projection_once, values_for
from .settings_v3_cases import base
from tools.checks.sql_target import literal
from .test_provider_meeting import LINK, conference, declared_installation
from .test_snapshot_readers_v3 import booking, booking_snapshot

NUMBER = '48271953'
BIRTH = {'birth_date': '1990-01-02', 'birth_time': '06:15', 'birth_place': 'Varanasi', 'notes': 'A synthetic note'}


def format_3_profile():
    """The installation every website 2.0 serves: a format 3 document (here the smallest complete one)."""
    return Profile(Installation.parse(declared_installation()), BusinessSettings.parse(base()))


def old_booking(meeting='google_meet', **changes):
    """A booking as a 1.x release froze it (1.x `reserve_configured_checkout`: the service quote as its snapshot, no
    `settings_version`, no booking number), as `booking_snapshot` reads it back."""
    starts = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=4)
    row = {'id': str(uuid4()), 'request_id': str(uuid4()), 'revision': 1, 'state': 'confirmed',
           'service_id': 'consultation', 'policy_version': 'v1-policy',
           'service_snapshot': {'id': 'consultation', 'name': 'Consultation', 'duration_minutes': 30,
                                'amount_paise': 210000, 'questions': 1, 'meeting': meeting},
           'starts_at': starts.isoformat(), 'ends_at': (starts + timedelta(minutes=30)).isoformat(),
           'practice_timezone': 'Asia/Kolkata', 'calendar_protocol': 'v1', 'created_at': '2026-11-01T08:00:00+00:00',
           'cancelled_at': None, 'original_starts_at': None, 'full_name': 'Synthetic Visitor',
           'email': 'visitor@example.test', 'phone': '+919876543210', 'amount_paise': 210000, 'currency': 'INR',
           'preparation': dict(BIRTH), 'verification_policy_revision': 1, 'meet_url': None, 'payment_identity': None,
           'payment_reference': 'pay_synthetic', 'questions': 1}
    return row | changes


def new_booking(meeting='google_meet'):
    """A booking made after the move: format 3's frozen snapshot and its 8-digit number (052)."""
    row = booking_snapshot(booking(meeting)) | {'booking_number': NUMBER}
    row['preparation'] = dict(BIRTH)
    return row


class PerRowRule(unittest.TestCase):
    """RD-69: only the row's own snapshot decides, even on a format 3 installation."""

    def test_only_a_snapshot_that_says_settings_version_3_is_format_3(self):
        with patch.object(configuration, '_profile', format_3_profile()):
            self.assertTrue(format_3(new_booking()))
            self.assertTrue(format_3({'service_snapshot': {'settings_version': 3}}))
            for payload in (old_booking(), {}, {'service_snapshot': {}}, {'service_snapshot': {'settings_version': 2}},
                            {'service_snapshot': {'settings_version': 1}}, {'service_snapshot': {'settings_version': '3'}},
                            {'service_snapshot': {'settings_version': 3.0}}, {'service_snapshot': {'settings_version': True}},
                            {'service_snapshot': {'settings_version': None}}, {'service_snapshot': 'settings_version'},
                            {'service_snapshot': None}, None, ['service_snapshot'], 'settings_version'):
                with self.subTest(payload=payload):
                    self.assertFalse(format_3(payload))


class OldMeetOnTheOwnerCalendar(unittest.TestCase):
    """An old Meet booking's calendar job on a moved website: the owner's calendar, as 1.x made it (the survey's
    section 6, group A: `google_delivery`'s owner path and `google_workspace`'s owner path)."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', format_3_profile())
        bound.start()
        self.addCleanup(bound.stop)
        grant = Grant('client', 'synthetic-owner', OWNERS['client'], 'synthetic-refresh', RESOURCE_SCOPES['calendar'], None,
                      ('calendar',))
        self.owner = Access('synthetic-owner-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)
        self.store = Mock(spec_set=['claim_google_delivery', 'finish_google_delivery'])
        self.store.finish_google_delivery.return_value = True
        self.services = SimpleNamespace(resources=object())
        self.requests, self.events = [], {}

    def google(self, request):
        self.requests.append(request)
        self.assertEqual(request.headers['authorization'], 'Bearer synthetic-owner-access')
        path = unquote(request.url.path)
        self.assertTrue(path.startswith('/calendar/v3/calendars/' + OWNERS['client'] + '/events'), path)
        identifier = path.rsplit('/', 1)[1]
        if request.method == 'POST':
            made = json.loads(request.content)
            self.events[made['id']] = made | {'organizer': {'email': OWNERS['client']}, 'status': 'confirmed',
                                              'etag': '"synthetic-etag"', 'conferenceData': conference()}
            return httpx.Response(200, json=self.events[made['id']])
        if request.method == 'DELETE':
            self.assertEqual(request.headers['if-match'], '"synthetic-etag"')
            self.events.pop(identifier)
            return httpx.Response(204)
        if identifier not in self.events:
            return httpx.Response(404)
        return httpx.Response(200, json=self.events[identifier])

    def run_job(self, payload, kind='booking_calendar'):
        self.store.claim_google_delivery.return_value = {'id': str(uuid4()), 'kind': kind, 'recipient_role': 'calendar',
                                                         'attempts': 1, 'payload': payload}
        with patch('appointment_system.google_delivery.refresh_connection', return_value=self.owner) as owners, \
                patch('appointment_system.google_delivery.refresh_resource_connection') as hers, \
                patch('appointment_system.google_delivery.ProviderMeeting') as provider:
            result = run_google_delivery_once(self.store, self.services, transport=httpx.MockTransport(self.google))
        hers.assert_not_called()
        provider.assert_not_called()
        return result, owners

    def test_an_old_meet_is_made_and_cancelled_on_the_owner_calendar(self):
        old = old_booking()
        result, owners = self.run_job(old)
        self.assertEqual(result, {'processed': 1, 'state': 'done'})
        owners.assert_called_once_with(self.store, self.services, 'client', resource='calendar')
        made = json.loads(self.requests[1].content)
        self.assertEqual(made['id'], event_id(old['id'], 1))
        self.assertEqual(made['extendedProperties']['private']['booking'], old['id'])
        self.assertEqual(made['conferenceData']['createRequest']['conferenceSolutionKey'], {'type': 'hangoutsMeet'})
        self.assertEqual(self.store.finish_google_delivery.call_args.args[1:4], ('done', event_id(old['id'], 1), LINK))
        result, owners = self.run_job(old, kind='booking_cancelled')
        self.assertEqual(result, {'processed': 1, 'state': 'done'})
        owners.assert_called_once_with(self.store, self.services, 'client', resource='calendar')
        self.assertEqual(self.requests[-1].method, 'DELETE')
        self.assertEqual(self.events, {})

    def test_a_format_3_meet_never_reaches_the_owner_calendar(self):
        # The fence's half of RD-69: her declared calendar or attention, whatever the installation.
        self.store.claim_google_delivery.return_value = {'id': str(uuid4()), 'kind': 'booking_calendar',
                                                         'recipient_role': 'calendar', 'attempts': 1,
                                                         'payload': new_booking() | {'resource_id': 'unknown'}}
        with patch('appointment_system.google_delivery.refresh_connection') as owners, \
                patch('appointment_system.google_delivery.Workspace') as owner_calendar:
            result = run_google_delivery_once(self.store, self.services, transport=httpx.MockTransport(self.google))
        self.assertEqual(result, {'processed': 1, 'state': 'attention'})
        owners.assert_not_called()
        owner_calendar.assert_not_called()
        self.assertEqual(self.requests, [])
        with self.assertRaisesRegex(WorkspaceFailure, 'google_calendar_binding_invalid'):
            Workspace(self.owner).calendar_body(new_booking())


class OldSheetRows(unittest.TestCase):
    """An old booking's rows keep 1.x's cells; a new booking's have the number and no birth details."""

    def job(self, snapshot):
        return {'record_kind': 'booking', 'snapshot': snapshot}

    def test_an_old_row_has_21_cells_with_its_birth_details(self):
        with patch.object(configuration, '_profile', format_3_profile()):
            values = values_for(self.job(old_booking()))
            self.assertEqual(len(values), len(BOOKING_HEADERS))
            self.assertEqual(values[13:17], [BIRTH['birth_date'], BIRTH['birth_time'], BIRTH['birth_place'], BIRTH['notes']])
            history = sheet_values({'id': str(uuid4()), 'payload': old_booking()}, 4)
            self.assertEqual(history[14:18], [BIRTH['birth_date'], BIRTH['birth_time'], BIRTH['birth_place'], BIRTH['notes']])

    def test_a_new_row_has_22_cells_ending_with_its_number_and_no_birth_details(self):
        with patch.object(configuration, '_profile', format_3_profile()):
            values = values_for(self.job(new_booking()))
            self.assertEqual(len(values), len(appointment_headers()))
            self.assertEqual(values[-1], NUMBER)
            self.assertEqual(values[13:17], ['', '', '', BIRTH['notes']])
            history = sheet_values({'id': str(uuid4()), 'payload': new_booking()}, 4)
            self.assertEqual(history[14:18], ['', '', '', BIRTH['notes']])
            with self.assertRaisesRegex(WorkspaceFailure, 'google_row_invalid'):
                values_for(self.job(new_booking() | {'booking_number': None}))

    def test_the_tab_headers_are_format_3_s_on_every_installation(self):
        self.assertEqual(appointment_headers(), BOOKING_HEADERS + [BOOKING_NUMBER_HEADER])
        self.assertEqual(len(appointment_headers()), 22)


def column(letters):
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


class Workbook:
    """A pretend Google workbook: tabs with their grids and rows, by Sheets' own rules (a read leaves out trailing empty
    cells; a write past the tab's last column is refused with 400, as Google answers it)."""

    def __init__(self, file, tabs):
        self.file, self.tabs, self.rows, self.requests, self.lose = file, tabs, {}, [], set()

    def tab(self, title):
        return next(t for t in self.tabs if t['title'] == title)

    def address(self, text):
        found = re.fullmatch(r"'?([^'!]+)'?!([A-Z]+)([0-9]+)(?::([A-Z]+)([0-9]+))?", text)
        title, first, row = found.group(1), column(found.group(2)), int(found.group(3))
        last = column(found.group(4)) if found.group(4) else first
        return title, row, first, last

    def read(self, text):
        title, row, first, last = self.address(text)
        cells = (self.rows.get((title, row), []) + [''] * 64)[first - 1:last]
        while cells and cells[-1] == '':
            cells.pop()
        return {'range': text, 'values': [cells]} if cells else {'range': text}

    def write(self, text, values):
        title, row, first, last = self.address(text)
        if len(values) != 1 or len(values[0]) != last - first + 1 or last > self.tab(title)['gridProperties']['columnCount']:
            return False
        cells = self.rows.get((title, row), []) + [''] * 64
        cells[first - 1:last] = values[0]
        while cells and cells[-1] == '':
            cells.pop()
        self.rows[(title, row)] = cells
        return True

    def handle(self, request):
        self.requests.append(request)
        path = unquote(request.url.path)
        if path.startswith('/drive/'):
            return httpx.Response(200, json=self.file)
        if path.endswith('/synthetic_sheet'):
            return httpx.Response(200, json={'sheets': [{'properties': copy.deepcopy(t)} for t in self.tabs]})
        if path.endswith('/synthetic_sheet:batchUpdate'):
            for change in json.loads(request.content)['requests']:
                if 'addSheet' in change:
                    self.tabs.append(change['addSheet']['properties'])
                else:
                    wider = change['appendDimension']
                    assert wider['dimension'] == 'COLUMNS'
                    tab = next(t for t in self.tabs if t['sheetId'] == wider['sheetId'])
                    tab['gridProperties']['columnCount'] += wider['length']
                    if 'appendDimension' in self.lose:
                        self.lose.discard('appendDimension')
                        raise httpx.ReadTimeout('synthetic lost reply')
            return httpx.Response(200, json={})
        if path.endswith('/values:batchGet'):
            return httpx.Response(200, json={'valueRanges': [self.read(r) for r in request.url.params.get_list('ranges')]})
        if path.endswith('/values:batchUpdate'):
            body = json.loads(request.content)
            if not all(self.write(part['range'], part['values']) for part in body['data']):
                return httpx.Response(400, json={})
            return httpx.Response(200, json={})
        address = path.split('/values/', 1)[1]
        if request.method == 'PUT':
            if not self.write(address, json.loads(request.content)['values']):
                return httpx.Response(400, json={})
            if 'header' in self.lose and address.endswith('1'):
                self.lose.discard('header')
                raise httpx.ReadTimeout('synthetic lost reply')
            return httpx.Response(200, json={})
        return httpx.Response(200, json=self.read(address))

    def writes(self, start=0):
        return [r for r in self.requests[start:] if r.method != 'GET']


def old_tab(width=21, headers=None):
    """1.x's 'Appointments' tab: as wide as its 21 headers."""
    return {'sheetId': 4010, 'title': 'Appointments', 'gridProperties': {'rowCount': 10000, 'columnCount': width,
                                                                          'frozenRowCount': 1}}


class WidenedTab(unittest.TestCase):
    """The 1.x 'Appointments' tab, widened once by the worker after the move (client's and agency's alike)."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', format_3_profile())
        bound.start()
        self.addCleanup(bound.stop)
        self.role = 'client'

    def workbook(self, tabs, headers=BOOKING_HEADERS, layout=3):
        grant = Grant(self.role, 'synthetic-subject', OWNERS[self.role], 'synthetic-refresh', scopes_for(self.role))
        self.access = Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)
        self.services = SimpleNamespace(google=SimpleNamespace(settings=SimpleNamespace(client_id='synthetic-client')))
        self.saved = dict(role=self.role, record_kind='booking', lease=str(uuid4()), sequence=1, grant_id=str(uuid4()),
                          subject=grant.subject, client_id='synthetic-client', volume_number=1, layout_version=layout,
                          generation=str(uuid4()), intent=str(uuid4()), spreadsheet_id='synthetic_sheet')
        file = dict(id='synthetic_sheet', trashed=False, mimeType='application/vnd.google-apps.spreadsheet',
                    owners=[{'emailAddress': OWNERS[self.role]}],
                    permissions=[{'type': 'user', 'role': 'owner', 'emailAddress': OWNERS[self.role]}],
                    appProperties=dict(project=PROJECT, role=self.role, intent=self.saved['intent'],
                                       generation=self.saved['generation'], volume='1', layout=str(layout),
                                       installation=configuration.installation()['installation_id']))
        self.sheet = Workbook(file, tabs)
        if headers is not None:
            self.sheet.rows[('Appointments', 1)] = list(headers)
        self.store = Mock()
        self.store.approve_sheet_projection.return_value = 'ok'
        self.store.finish_sheet_projection.return_value = True
        return self.sheet

    def project(self, snapshot, row):
        self.store.claim_sheet_projection.return_value = self.saved | {'record_id': snapshot['id'], 'row_number': row,
                                                                       'snapshot': snapshot}
        with patch('appointment_system.sheet_projection.refresh_connection', return_value=self.access):
            return run_projection_once(self.store, self.services, 'booking', self.role + '_sheet',
                                       transport=httpx.MockTransport(self.sheet.handle))

    def finished(self):
        return self.store.finish_sheet_projection.call_args.args[1:]

    def test_the_1x_tab_is_widened_once_and_takes_old_and_new_rows(self):
        for role in ('client', 'agency'):
            with self.subTest(role=role):
                self.role = role
                sheet = self.workbook([old_tab()])
                old, new = old_booking(), new_booking()
                self.assertEqual(self.project(old, 2), {'processed': 1, 'retry': False, 'attention': False})
                self.assertIsNotNone(self.finished()[0], self.finished())
                appended = [json.loads(r.content) for r in sheet.writes() if r.url.path.endswith(':batchUpdate')]
                self.assertEqual(appended, [{'requests': [{'appendDimension': {'sheetId': 4010, 'dimension': 'COLUMNS',
                                                                               'length': 1}}]}])
                self.assertEqual(sheet.tab('Appointments')['gridProperties']['columnCount'], 22)
                self.assertEqual(sheet.rows[('Appointments', 1)], BOOKING_HEADERS + [BOOKING_NUMBER_HEADER])
                self.assertEqual(sheet.rows[('Appointments', 2)], values_for({'record_kind': 'booking', 'snapshot': old}))
                self.assertEqual(len(sheet.rows[('Appointments', 2)]), 21)
                before = len(sheet.requests)
                self.assertEqual(self.project(new, 3)['processed'], 1)
                self.assertIsNotNone(self.finished()[0], self.finished())
                self.assertEqual([unquote(r.url.path).rsplit('!', 1)[1] for r in sheet.writes(before)], ['A3:V3'])
                self.assertEqual(sheet.rows[('Appointments', 3)][-1], NUMBER)
                self.assertEqual(len(sheet.rows[('Appointments', 3)]), 22)
                before = len(sheet.requests)
                self.assertEqual(self.project(old, 2)['processed'], 1)
                self.assertEqual(sheet.writes(before), [], 'afterwards the preparation only reads')

    def test_without_the_widening_a_new_row_would_not_fit(self):
        # Why the column is appended: Google refuses a 22-cell row on the 1.x tab (as this workbook does).
        sheet = self.workbook([old_tab()])
        self.assertFalse(sheet.write("'Appointments'!A3:V3", [['x'] * 22]))
        self.assertTrue(sheet.write("'Appointments'!A3:U3", [['x'] * 21]))

    def test_a_widening_stopped_before_its_header_is_finished_without_another_column(self):
        sheet = self.workbook([old_tab(width=22)])
        self.project(old_booking(), 2)
        self.assertIsNotNone(self.finished()[0], self.finished())
        self.assertFalse(any(r.url.path.endswith(':batchUpdate') for r in sheet.requests))
        self.assertEqual(sheet.tab('Appointments')['gridProperties']['columnCount'], 22)
        self.assertEqual(sheet.rows[('Appointments', 1)], appointment_headers())

    def test_a_lost_reply_is_finished_by_the_next_turn_with_one_column(self):
        for lost in ('appendDimension', 'header'):
            with self.subTest(lost=lost):
                sheet = self.workbook([old_tab()])
                sheet.lose.add(lost)
                self.project(old_booking(), 2)
                self.assertEqual(self.finished()[:2], (None, 'google_service_unavailable'))
                self.project(old_booking(), 2)
                self.assertIsNotNone(self.finished()[0], self.finished())
                self.assertEqual(sum(r.url.path.endswith(':batchUpdate') for r in sheet.requests), 1)
                self.assertEqual(sheet.tab('Appointments')['gridProperties']['columnCount'], 22)
                self.assertEqual(sheet.rows[('Appointments', 1)], appointment_headers())

    def test_an_unconfirmed_widening_is_never_reported_as_done(self):
        sheet = self.workbook([old_tab()])
        original = sheet.handle

        def unchanged(request):
            if request.url.path.endswith(':batchUpdate'):
                sheet.requests.append(request)
                return httpx.Response(200, json={})
            return original(request)
        sheet.handle = unchanged
        self.project(old_booking(), 2)
        self.assertEqual(self.finished()[:2], (None, 'google_sheet_readback_unresolved'))
        self.assertEqual(sheet.rows[('Appointments', 1)], BOOKING_HEADERS)
        self.assertNotIn(('Appointments', 2), sheet.rows)

    def test_an_unreadable_tab_list_is_a_changed_layout_before_any_widening(self):
        workspace = Mock()
        workspace.validate_workbook.return_value = 'synthetic_sheet'
        for answer in ({}, {'sheets': None}, {'sheets': [{'nothing': 1}]}):
            workspace.request.reset_mock()
            workspace.request.side_effect = [(200, {}), (200, answer)]
            with self.subTest(answer=answer), self.assertRaisesRegex(WorkspaceFailure, 'google_workbook_layout_changed'):
                sheet_layout.prepare_named_tab(workspace, 'synthetic_sheet', str(uuid4()), sheet_layout.APPOINTMENTS,
                                               sheet_layout.APPOINTMENTS_ID, sheet_layout.appointment_headers())
            self.assertEqual(workspace.request.call_count, 2)

    def test_any_other_tab_is_refused_unchanged(self):
        foreign = BOOKING_HEADERS[:-1] + ['Changed']
        for tabs, headers in (([old_tab()], foreign), ([old_tab(width=20)], BOOKING_HEADERS[:20]),
                              ([old_tab(width=23)], BOOKING_HEADERS), ([old_tab(width=22)], foreign),
                              ([old_tab(width=21) | {'gridProperties': {'rowCount': 9999, 'columnCount': 21}}], BOOKING_HEADERS),
                              ([old_tab(), old_tab() | {'sheetId': 4999}], BOOKING_HEADERS),
                              ([old_tab() | {'title': 'Bookings'}], BOOKING_HEADERS)):
            with self.subTest(tabs=tabs, headers=headers):
                sheet = self.workbook(copy.deepcopy(tabs), headers)
                rows = copy.deepcopy(sheet.rows)
                result = self.project(old_booking(), 2)
                self.assertTrue(result['attention'], self.finished())
                self.assertIn(self.finished()[1], ('google_workbook_layout_changed', 'google_row_conflict'))
                self.assertEqual(sheet.writes(), [])
                self.assertEqual((sheet.tabs, sheet.rows), (tabs, rows))

    def test_the_standard_workbook_widens_its_appointments_tab_once(self):
        others = [{'sheetId': tab, 'title': title, 'gridProperties': {'rowCount': 10000, 'columnCount': len(headers)}}
                  for title, tab, headers in self.history()]
        sheet = self.workbook([old_tab()] + copy.deepcopy(others), layout=4)
        for title, _, headers in self.history():
            sheet.rows[(title, 1)] = list(headers)
        workspace = Workspace(self.access, transport=httpx.MockTransport(sheet.handle))
        workspace.bind_volume(self.saved)
        workspace.prepare_workbook('synthetic_sheet', self.saved['intent'])
        self.assertEqual(sheet.tab('Appointments')['gridProperties']['columnCount'], 22)
        self.assertEqual(sheet.rows[('Appointments', 1)], appointment_headers())
        self.assertEqual(sum(r.url.path.endswith('synthetic_sheet:batchUpdate') for r in sheet.requests), 1)
        before = len(sheet.requests)
        workspace.prepare_workbook('synthetic_sheet', self.saved['intent'])
        self.assertEqual(sheet.writes(before), [])
        # A tab the owner changed is still refused, with nothing written.
        sheet = self.workbook([old_tab()] + copy.deepcopy(others), BOOKING_HEADERS[:-1] + ['Changed'], layout=4)
        for title, _, headers in self.history():
            sheet.rows[(title, 1)] = list(headers)
        workspace = Workspace(self.access, transport=httpx.MockTransport(sheet.handle))
        workspace.bind_volume(self.saved)
        with self.assertRaisesRegex(WorkspaceFailure, 'google_workbook_layout_changed'):
            workspace.prepare_workbook('synthetic_sheet', self.saved['intent'])
        self.assertEqual(sheet.writes(), [])

    def test_the_standard_workbook_never_reports_an_unwritten_header(self):
        others = [{'sheetId': tab, 'title': title, 'gridProperties': {'rowCount': 10000, 'columnCount': len(headers)}}
                  for title, tab, headers in self.history()]
        sheet = self.workbook([old_tab(width=22)] + others, layout=4)
        for title, _, headers in self.history():
            sheet.rows[(title, 1)] = list(headers)
        original = sheet.handle

        def unchanged(request):
            if request.url.path.endswith('/values:batchUpdate'):
                sheet.requests.append(request)
                return httpx.Response(200, json={})
            return original(request)
        sheet.handle = unchanged
        workspace = Workspace(self.access, transport=httpx.MockTransport(sheet.handle))
        workspace.bind_volume(self.saved)
        with self.assertRaisesRegex(WorkspaceFailure, 'google_sheet_readback_unresolved') as failure:
            workspace.prepare_workbook('synthetic_sheet', self.saved['intent'])
        self.assertTrue(failure.exception.uncertain)

    def history(self):
        from appointment_system.contact_records import HISTORY_HEADERS as ENQUIRY_HISTORY
        from appointment_system.google_workspace import HISTORY_HEADERS as BOOKING_HISTORY
        return [('Enquiries', 4011, ENQUIRY_HEADERS), ('Appointment history', 4004, BOOKING_HISTORY),
                ('Enquiry history', 4005, ENQUIRY_HISTORY)]


class Fence(unittest.TestCase):
    """Plan section 8.2: a booking made after the move reaches none of the Python readers kept for old rows only (the
    survey's section 6, group A). Each reader is run on the new booking and on an old one, so the check is never empty:
    the old one reaches it, the new one never does. The readers whose gate is the job's own payload (`format: 3` on the
    booking's emails, the contact form's words) are fenced by SQL, which writes that payload; `MovedOldRows` checks it
    on the moved databases."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', format_3_profile())
        bound.start()
        self.addCleanup(bound.stop)

    def reaches(self, reader, row):
        try:
            reader(row)
        except WorkspaceFailure:
            return False
        return True

    def test_no_booking_made_after_the_move_reaches_an_old_only_reader(self):
        from appointment_system.in_person_calendar import InPersonCalendar
        grant = Grant('client', 'synthetic-owner', OWNERS['client'], 'synthetic-refresh', RESOURCE_SCOPES['calendar'], None,
                      ('calendar',))
        owner = Workspace(Access('synthetic-owner-access', datetime.now(timezone.utc) + timedelta(hours=1), grant))
        hers = Grant('doctor-sudha', 'synthetic-sudha', 'sudha@example.test', 'synthetic-refresh',
                     RESOURCE_SCOPES['calendar'], None, ('calendar_sudha',))
        visits = InPersonCalendar(Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), hers),
                                  'calendar_sudha')

        def owner_path(row):
            # google_delivery.py's owner calendar path is taken only by a row the per-row rule calls old, and
            # google_workspace.py's owner body refuses any snapshot that names a settings version.
            if format_3(row):
                raise WorkspaceFailure('format_3')
            owner.calendar_body(row)

        def old_cells(row):
            # sheet_projection.py's 21-cell rows and both sheets' birth cells.
            values = values_for({'record_kind': 'booking', 'snapshot': row})
            if len(values) != len(BOOKING_HEADERS) or values[13] != BIRTH['birth_date']:
                raise WorkspaceFailure('format_3')
            if sheet_values({'id': str(uuid4()), 'payload': row}, 4)[14] != BIRTH['birth_date']:
                raise WorkspaceFailure('format_3')

        def clinic_words(row):
            # in_person_calendar.py's clinic words (versions 1 and 2 only).
            if 'Clinic appointment' not in visits.body(row)['summary']:
                raise WorkspaceFailure('format_3')

        new_visit, old_visit = new_booking('in_person'), old_booking('in_person', resource_id='sudha')
        new_visit['resource_id'] = 'sudha'
        old_visit['service_snapshot']['resource_id'] = 'sudha'
        for name, reader, new, old in (('the owner calendar', owner_path, new_booking(), old_booking()),
                                       ('the old sheet cells', old_cells, new_booking(), old_booking()),
                                       ('the clinic words', clinic_words, new_visit, old_visit)):
            with self.subTest(reader=name):
                self.assertFalse(self.reaches(reader, new), name)
                self.assertTrue(self.reaches(reader, old), name)


# ---- on databases made by the 1.x releases' own tools and moved by tools/install/move.py ----
from .test_move_end_to_end import EndToEnd, REASON, available  # noqa: E402  (the moved proofs' own machinery)


# A client id in Google's own form (001's `google_resource_grants_client_id_check`).
CLIENT_ID = '1000-synthetic.apps.googleusercontent.com'


class MovedOldRows:
    """The old rows of a moved website, through the real worker on its moved database (old rows written by the 1.x
    release's own functions; the move as `test_move_end_to_end` runs it). Arranged directly, each with its own tests
    elsewhere: the website's client workbook (a 1.x workbook's registry row; its four tabs as 1.x made them, on the
    pretend Google) and the worker's access to it."""

    def old_booking_id(self, *, meeting=None):
        where = ("b.state='confirmed' AND b.starts_at>clock_timestamp() AND NOT (b.service_snapshot ? 'settings_version')" +
                 ('' if meeting is None else " AND b.service_snapshot->>'meeting'=" + literal(meeting)))
        found = self.db.scalar('SELECT b.id::text FROM appointment_system.bookings b WHERE ' + where +
                               ' ORDER BY b.starts_at LIMIT 1;')
        self.assertTrue(found, 'the move kept an upcoming 1.x booking')
        return found

    def new_booking_id(self):
        """A booking made after the move, the way each shape's visitors book."""
        if self.direct:
            made = self.book(self.providers[0], 3)
            self.assertEqual(made['code'], 'reserved', made)
            return made['booking_id']
        receipt, _, _ = self.interface('online')
        return self.bookings('b.booking_number=' + literal(receipt['booking_number']))[0]['booking']

    def workbook(self):
        """The website's client workbook as a live 1.x website has it: its registry row (the standard layout, 4) and,
        on the pretend Google, the four tabs 1.x made, each exactly as wide as its headers."""
        from appointment_system.contact_records import HISTORY_HEADERS as ENQUIRY_HISTORY
        from appointment_system.google_workspace import HISTORY_HEADERS as BOOKING_HISTORY
        # The worker's access to the workbook: the website's `client_sheet` connection, as a live 1.x website with a
        # workbook has it (the moved databases hold only the `calendar` grant; build map 10 section 15 row X1-1).
        connection = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format) VALUES(' + literal(connection) + ",'client'," +
                    literal(OWNERS['client']) + ",'synthetic-subject'," + literal(CLIENT_ID) + ",ARRAY['client_sheet']," +
                    literal(sorted(scopes_for('client'))) + '::jsonb,' + literal('synthetic-encrypted' * 20) + ",'v2');"
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,'
                    "grant_id) VALUES('client_sheet'," + literal(OWNERS['client']) + ',' + literal(CLIENT_ID) +
                    ',ARRAY[]::text[],' + literal(connection) + ') ON CONFLICT(resource) DO UPDATE SET '
                    'owner_email=EXCLUDED.owner_email,active_client=EXCLUDED.active_client,grant_id=EXCLUDED.grant_id;')
        self.db.sql("INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,"
                    "connection_revision,layout_version) VALUES('client','synthetic-subject'," + literal(CLIENT_ID) + ','
                    "'synthetic_sheet','ready',1,4);")
        volume = self.db.value("SELECT to_jsonb(v) FROM appointment_system.google_workbook_volumes v WHERE role='client' "
                               'ORDER BY volume_number DESC LIMIT 1;')
        self.assertEqual((volume['layout_version'], volume['spreadsheet_id']), (4, 'synthetic_sheet'), volume)
        grant = Grant('client', 'synthetic-subject', OWNERS['client'], 'synthetic-refresh', scopes_for('client'))
        self.access = Access('synthetic-access', datetime.now(timezone.utc) + timedelta(hours=1), grant)
        marker = Workspace(self.access)
        marker.bind_volume(volume)
        file = dict(id='synthetic_sheet', trashed=False, mimeType='application/vnd.google-apps.spreadsheet',
                    owners=[{'emailAddress': OWNERS['client']}],
                    permissions=[{'type': 'user', 'role': 'owner', 'emailAddress': OWNERS['client']}],
                    appProperties=marker.workbook_markers(volume['intent']))
        tabs = [('Appointments', 4010, BOOKING_HEADERS), ('Enquiries', 4011, ENQUIRY_HEADERS),
                ('Appointment history', 4004, BOOKING_HISTORY), ('Enquiry history', 4005, ENQUIRY_HISTORY)]
        sheet = Workbook(file, [{'sheetId': tab, 'title': title, 'gridProperties': {
            'rowCount': 10000, 'columnCount': len(headers), 'frozenRowCount': 1}} for title, tab, headers in tabs])
        for title, _, headers in tabs:
            sheet.rows[(title, 1)] = list(headers)
        self.services = SimpleNamespace(google=SimpleNamespace(settings=SimpleNamespace(client_id=CLIENT_ID)))
        return sheet

    def sheet_turns(self, booking, sheet):
        """The worker's two Sheet turns for one booking: its history job (`copy_booking_record`, which also gives the
        booking its current row's address), then its current row (`run_projection_once`)."""
        from .sql_store import IsolatedStore
        worker = IsolatedStore(self.db, 'abs_worker')
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=CASE WHEN booking_id=" + literal(booking) +
                    " THEN clock_timestamp() ELSE clock_timestamp()+interval '1 day' END WHERE recipient_role IN "
                    "('client_sheet','agency_sheet') AND state IN ('pending','retry_wait');"
                    "UPDATE appointment_system.sheet_current_records SET due_at=clock_timestamp()+interval '1 day' "
                    'WHERE booking_id<>' + literal(booking) + ';')
        transport = httpx.MockTransport(sheet.handle)
        with patch('appointment_system.google_records.refresh_connection', return_value=self.access):
            history = run_google_delivery_once(worker, self.services, transport=transport, resource='client_sheet')
        self.assertEqual(history, {'processed': 1, 'state': 'done'}, self.db.value(
            "SELECT jsonb_agg(last_error_code) FROM appointment_system.delivery_jobs WHERE recipient_role='client_sheet' "
            'AND booking_id=' + literal(booking) + ';'))
        with patch('appointment_system.sheet_projection.refresh_connection', return_value=self.access):
            current = run_projection_once(worker, self.services, 'booking', 'client_sheet', transport=transport)
        record = self.db.value("SELECT to_jsonb(r) FROM appointment_system.sheet_current_records r WHERE role='client' "
                               "AND record_kind='booking' AND record_id=" + literal(booking) + ';')
        self.assertEqual(current, {'processed': 1, 'retry': False, 'attention': False}, record)
        self.assertEqual((record['last_error_code'], record['attention']), (None, False))
        return sheet.rows[('Appointments', record['row_number'])], record

    def test_old_and_new_rows_on_the_1x_appointments_tab(self):
        sheet = self.workbook()
        old, new = self.old_booking_id(), self.new_booking_id()
        cells, record = self.sheet_turns(old, sheet)
        self.assertEqual(len(cells), len(BOOKING_HEADERS))
        self.assertEqual(cells, values_for({'record_kind': 'booking', 'snapshot': record['snapshot']}))
        self.assertEqual(cells[0], self.db.scalar('SELECT request_id::text FROM appointment_system.bookings WHERE id=' +
                                                  literal(old) + ';'))
        self.assertEqual(sheet.tab('Appointments')['gridProperties']['columnCount'], 22)
        self.assertEqual(sheet.rows[('Appointments', 1)], appointment_headers())
        before = len(sheet.requests)
        cells, record = self.sheet_turns(new, sheet)
        self.assertEqual(record['snapshot']['service_snapshot']['settings_version'], 3)
        self.assertEqual(len(cells), 22)
        self.assertEqual(cells[-1], self.db.scalar('SELECT booking_number FROM appointment_system.bookings WHERE id=' +
                                                   literal(new) + ';'))
        self.assertEqual(cells[13:16], ['', '', ''])
        widenings = [r for r in sheet.requests if r.url.path.endswith('synthetic_sheet:batchUpdate')]
        self.assertEqual(len(widenings), 1)
        self.assertFalse(any(r.url.path.endswith('synthetic_sheet:batchUpdate') for r in sheet.requests[before:]))

    def test_a_booking_made_after_the_move_reaches_no_old_only_reader(self):
        """The fence on the moved data (plan section 8.2): the new booking's snapshot is format 3 (so the per-row rule
        keeps it from the owner's calendar and the old Sheet cells), its calendar protocol is 2.0's own (no legacy
        calendar reader), it is no pay-at-clinic visit (no clinic words), and each email the move's older queue wrote
        for it is one of the four pack kinds or suppressed (053's `hold_format3_confirmation`), which the claim marks
        `format: 3` from the same snapshot, so `email_messages.render_message` (the 1.x words) never reads it. The fourth
        kind is chunk 04's day-before reminder (plan B5, migration 080: `booking_reminder`, the pack's `reminder`; the
        move turns the grid's reminder email on, plan section 9), which 080's claim marks `format: 3` like the others."""
        new = self.new_booking_id()
        row = self.db.value("SELECT jsonb_build_object('snapshot',service_snapshot,'protocol',calendar_protocol,"
                            "'payment',payment_method) FROM appointment_system.bookings WHERE id=" + literal(new) + ';')
        self.assertTrue(format_3({'service_snapshot': row['snapshot']}), row)
        self.assertEqual(row['protocol'], 'v1')
        self.assertNotEqual(row['payment'], 'at_clinic')
        mails = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(kind,state)),'[]') FROM "
                              'appointment_system.delivery_jobs WHERE booking_id=' + literal(new) +
                              " AND appointment_system.is_email_job(kind,recipient_role);")
        # Chunk 04 (plan B5, 080): `booking_reminder` joined the pack kinds (`email_messages.FORMAT_3_KINDS`).
        self.assertTrue(all(kind in ('booking_ack', 'booking_cancelled', 'payment_review', 'booking_reminder')
                            or state == 'suppressed'
                            for kind, state in mails), mails)
        old = self.old_booking_id()
        self.assertFalse(format_3({'service_snapshot': self.db.value(
            'SELECT service_snapshot FROM appointment_system.bookings WHERE id=' + literal(old) + ';')}))


class MovedOldMeet:
    def test_an_old_meet_booking_s_calendar_job_goes_to_the_owner_calendar(self):
        """RD-69 (MR-12): the 1.x Meet booking's job, written by 1.x, is made on the owner's calendar on the website's
        own `calendar` grant, with the owner calendar's own markers (no provider), and the meeting is recorded."""
        from .test_sql_meet_v3 import MEET
        old = self.old_booking_id(meeting='google_meet')
        result, job, events, before, after = self.calendar_delivery(old)
        self.assertEqual(result, {'processed': 1, 'state': 'done'}, job)
        self.assertEqual(job['state'], 'completed')
        self.assertNotIn('settings_version', job['payload']['service_snapshot'])
        self.assertEqual(self.db.value('SELECT jsonb_agg(jsonb_build_array(booking_revision,state,meet_url)) FROM '
                                       'appointment_system.meeting_events WHERE booking_id=' + literal(old) + ';'),
                         [[job['booking_revision'], 'ready', MEET]])
        owner = '/calendar/v3/calendars/' + before['owner_email'] + '/events'
        self.assertTrue(events)
        self.assertTrue(all(unquote(request.url.path).startswith(owner) for request in events))
        made = json.loads([request for request in events if request.method == 'POST'][0].content)
        self.assertEqual(made['extendedProperties']['private'], {
            'installation': self.declared['installation_id'], 'project': PROJECT, 'booking': old,
            'revision': str(job['booking_revision'])})


class MovedOneProviderOldRows(MovedOldMeet, MovedOldRows, EndToEnd, unittest.TestCase):
    release, name, direct = '1.0.1-rc.5', 'one-provider-meet-six', False


class MovedClinicOldRows(MovedOldRows, EndToEnd, unittest.TestCase):
    release, name, direct = '1.2.0-rc.4', 'clinic', True


def load_tests(loader, tests, pattern):
    """This module's own cases; on the moved databases only the old-row cases (the move's and the journeys' own run in
    `test_move_from_1x` and `test_move_end_to_end`), each class only when its older release and target are there."""
    suite = unittest.TestSuite()
    for case in (PerRowRule, OldMeetOnTheOwnerCalendar, OldSheetRows, WidenedTab, Fence):
        suite.addTests(loader.loadTestsFromTestCase(case))
    for case, mixins in ((MovedOneProviderOldRows, (MovedOldMeet, MovedOldRows)), (MovedClinicOldRows, (MovedOldRows,))):
        if available(case.release):
            names = sorted(name for mixin in mixins for name in vars(mixin) if name.startswith('test_'))
            suite.addTests(case(name) for name in names)
    return suite
