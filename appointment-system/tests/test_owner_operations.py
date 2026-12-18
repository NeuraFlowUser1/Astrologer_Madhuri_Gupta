"""The owner-scope bodies as plain functions (`owner_operations.py`): each makes exactly the engine call the company
route made, with the lease's session and CSRF hash, and answers the engine's answer. No database, no Google."""
from copy import deepcopy
import hashlib
import hmac
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from appointment_system import configuration, owner_operations as owner
from appointment_system.configuration import Profile
from appointment_system.google_oauth import GoogleFailure
from appointment_system.google_workspace import WorkspaceFailure
from appointment_system.request_budget import BudgetExpired
from appointment_system.service_control import ControlError
from appointment_system.settings import MESSAGE_KINDS, SELF_SERVICE_SWITCHES, BusinessSettings, Installation
from .fixtures import business, installation
from .settings_v3_cases import base as older_base

SESSION = 'a' * 64
CSRF = 'b' * 64
WEB = '123-synthetic.apps.googleusercontent.com'
MAPPED = {'sudha': 'sudha@example.test', 'meera': 'meera@example.test'}
SUDHA_NAMES = {'en': 'Sudha ji', 'hi': 'सुधा जी'}


def base():
    """A valid format 3 document: `settings_v3_cases.base()` with the members its later checks ask for (its own
    copy predates them; that module's cases are owed to chunk 03, D-110)."""
    document = older_base()
    on = {'whatsapp': True, 'sms': True, 'email': True}
    document['messages'] = {'channels': dict(on), 'grid': {kind: dict(on) for kind in MESSAGE_KINDS},
                            'team_copy': False, 'daily_limit': 200, 'code_daily_limit': 50}
    for provider in document['providers']:
        provider['message_language'] = document['languages'][0]
        provider['self_service'] = {name: True for name in SELF_SERVICE_SWITCHES}
        provider['seller'] = {'legal_name': {language: 'Asha Sharma' for language in document['languages']},
                              'address': None, 'phone': '+919800000001', 'email': 'asha@example.test', 'gstin': None,
                              'receipt_prefix': 'AS'}
    return document


CALENDARS = {'first': 'doctor-one@example.test', 'second': 'doctor-two@example.test'}


def calendar_installation():
    return installation() | {'resource_notifications': dict(CALENDARS), 'resource_calendars': dict(CALENDARS)}


def resource_business():
    """A version 2 document with two declared resources (as `test_resource_booking.resource_business`)."""
    spec = business()
    spec.update(version=2, slot_step_minutes=20, meeting='in_person', payment_methods=['online', 'at_clinic'],
                location={'name': 'Test Clinic', 'address': 'Synthetic test address',
                          'maps_url': 'https://maps.example.test/clinic'}, display_duration=False)
    del spec['weekly_windows']
    windows = [{'weekday': day, 'start': start, 'end': end, 'start_grace_minutes': 30, 'extra_starts': [extra]}
               for day in range(7) for start, end, extra in [('10:00', '13:00', '13:30'), ('18:00', '20:00', '20:30')]
               if not (day == 6 and start == '18:00')]
    spec['resources'] = [{'id': name, 'name': 'Doctor ' + name.title(), 'weekly_windows': deepcopy(windows)}
                         for name in ('first', 'second')]
    service = spec['services'][0]
    service['duration_minutes'] = 20
    service['pricing']['amount_paise'] = 80000
    spec['services'] = [{**deepcopy(service), 'id': name, 'resource_id': name} for name in ('first', 'second')]
    return spec


def digest(purpose, value):
    return hmac.new(b'C' * 32, (purpose + ':' + str(value)).encode(), hashlib.sha256).hexdigest()


class Database:
    """Answers each fixed statement by the function it names; records every call."""

    def __init__(self):
        self.calls, self.answers = [], {}

    def call(self, statement, values=(), **named):
        self.calls.append((statement, values, named))
        name = statement.split('appointment_system.')[1].split('(')[0]
        answer = self.answers.get(name)
        return answer(values) if callable(answer) else answer

    def status(self, token):
        return self.call('SELECT appointment_system.control_control_status(%s)', (token,))

    def command(self, *values):
        return self.call('SELECT appointment_system.control_command(%s,%s,%s,%s,%s,%s,%s)', values)


def v3_profile(mapped=MAPPED):
    declared = installation() | {'resource_notifications': dict(mapped), 'resource_calendars': dict(mapped)}
    return Profile(Installation.parse(declared), BusinessSettings.parse(base()))


class Owner(TestCase):
    def setUp(self):
        self.db = Database()
        ring = SimpleNamespace(digest=lambda purpose, value: digest(purpose, value.decode()))
        self.resources = SimpleNamespace(resources={'calendar_sudha': SimpleNamespace(owner_email=MAPPED['sudha']),
                                                    'calendar_meera': SimpleNamespace(owner_email=MAPPED['meera'])},
                                         cipher=SimpleNamespace(ring=ring))
        self.studio = SimpleNamespace(resources=self.resources, google=SimpleNamespace(settings=SimpleNamespace(client_id=WEB)))

    def bind(self, profile):
        bound = patch.object(configuration, '_profile', profile)
        bound.start()
        self.addCleanup(bound.stop)

    def last(self):
        return self.db.calls[-1]


class Switch(Owner):
    def command(self, **extra):
        return owner.Command(**({'operation_id': str(uuid4()), 'generation': str(uuid4()), 'revision': '7',
                                 'enabled': False, 'reason': '  Booking switched off from the room  '} | extra))

    def test_status_is_the_engine_status_and_adds_no_csrf_value(self):
        self.db.answers['control_control_status'] = {'progress': 'effective'}
        self.assertEqual(owner.booking_status_for(self.db, SESSION), {'progress': 'effective'})
        self.assertEqual(self.last()[1], (SESSION,))

    def test_effective_change_publishes_reads_the_result_and_rings(self):
        # Changed behaviour (plan section 6, RD-43, sleep mode): every accepted change rings, an effective one too, so
        # OFF starts its drain at once and ON resumes at once (before: only a change still on its way rang).
        body = self.command()
        self.db.answers['control_command'] = {'progress': 'requested'}
        self.db.answers['control_command_result'] = {'progress': 'effective'}
        publisher, wake = Mock(), Mock()
        self.assertEqual(owner.change_booking_for(self.db, SESSION, CSRF, body, publisher, wake), {'progress': 'effective'})
        publisher.assert_called_once_with()
        wake.publish.assert_called_once_with()
        command = self.db.calls[0][1]
        self.assertEqual(command, (SESSION, CSRF, body.operation_id, body.generation, '7', False,
                                   'Booking switched off from the room'))
        self.assertEqual(self.last()[1], (SESSION, body.operation_id))

    def test_pending_change_rings_once_and_a_failed_publisher_or_ring_is_ignored(self):
        self.db.answers['control_command'] = {'progress': 'requested'}
        self.db.answers['control_command_result'] = {'progress': 'requested'}
        publisher = Mock(side_effect=ControlError('publication_configuration'))
        wake = Mock(); wake.publish.side_effect = RuntimeError('ring failed')
        self.assertEqual(owner.change_booking_for(self.db, SESSION, CSRF, self.command(), publisher, wake),
                         {'progress': 'requested'})
        wake.publish.assert_called_once_with()
        # Without a publisher the command's own answer stands and is not read again.
        self.db.calls.clear()
        self.assertEqual(owner.change_booking_for(self.db, SESSION, CSRF, self.command(), None, None),
                         {'progress': 'requested'})
        self.assertEqual(len(self.db.calls), 1)

    def test_a_spent_request_budget_still_rings_then_answers_as_before(self):
        self.db.answers['control_command'] = {'progress': 'requested'}
        self.db.answers['control_command_result'] = {'progress': 'effective'}
        wake = Mock()
        # During the publication: the result is not read, the ring is tried, then the budget's error stands.
        with self.assertRaises(BudgetExpired):
            owner.change_booking_for(self.db, SESSION, CSRF, self.command(), Mock(side_effect=BudgetExpired('spent')), wake)
        self.assertEqual([call[0].split('appointment_system.')[1].split('(')[0] for call in self.db.calls], ['control_command'])
        wake.publish.assert_called_once_with()
        # While reading the result.
        self.db.calls.clear()
        self.db.answers['control_command_result'] = lambda values: (_ for _ in ()).throw(BudgetExpired('spent'))
        with self.assertRaises(BudgetExpired):
            owner.change_booking_for(self.db, SESSION, CSRF, self.command(), Mock(), wake)
        self.assertEqual(wake.publish.call_count, 2)
        # A refused change rings nothing.
        self.db.answers['control_command'] = lambda values: (_ for _ in ()).throw(ControlError('company_conflict', 409))
        with self.assertRaises(ControlError):
            owner.change_booking_for(self.db, SESSION, CSRF, self.command(), Mock(), wake)
        self.assertEqual(wake.publish.call_count, 2)

    def test_the_state_read_rings_and_republishes_a_change_still_on_its_way(self):
        """`site.state`'s nudge (plan section 6): the answer is the read's, never the ring's."""
        for progress in ('accepted', 'publishing', 'published'):
            with self.subTest(progress=progress):
                answers = iter([{'progress': progress}, {'progress': 'effective'}])
                self.db.calls.clear()
                self.db.answers['control_control_status'] = lambda values: next(answers)
                publisher, wake = Mock(return_value={'processed': 1, 'retry': False}), Mock()
                self.assertEqual(owner.booking_state_for(self.db, SESSION, publisher, wake), {'progress': 'effective'})
                publisher.assert_called_once_with()
                wake.publish.assert_called_once_with()
                self.assertEqual([call[1] for call in self.db.calls], [(SESSION,), (SESSION,)])
        # Settled states: one read, no republication, one ring; a failed ring changes nothing.
        for progress in ('effective', 'requested', 'interrupted'):
            with self.subTest(progress=progress):
                self.db.calls.clear()
                self.db.answers['control_control_status'] = {'progress': progress}
                publisher, wake = Mock(), Mock()
                wake.publish.side_effect = RuntimeError('ring failed')
                self.assertEqual(owner.booking_state_for(self.db, SESSION, publisher, wake), {'progress': progress})
                publisher.assert_not_called()
                wake.publish.assert_called_once_with()
                self.assertEqual(len(self.db.calls), 1)

    def test_an_unconfirmed_republication_does_not_ring_and_keeps_its_answer(self):
        # The publisher reports an unanswered worker as a retry: the state is read again, but nothing rings.
        answers = iter([{'progress': 'accepted'}, {'progress': 'publishing'}])
        self.db.answers['control_control_status'] = lambda values: next(answers)
        wake = Mock()
        self.assertEqual(owner.booking_state_for(self.db, SESSION, Mock(return_value={'processed': 1, 'retry': True}), wake),
                         {'progress': 'publishing'})
        wake.publish.assert_not_called()
        # A refused or out-of-budget republication keeps the first read and does not ring.
        for error in (ControlError('publication_configuration'), BudgetExpired('spent')):
            with self.subTest(error=type(error).__name__):
                self.db.calls.clear()
                self.db.answers['control_control_status'] = {'progress': 'published'}
                self.assertEqual(owner.booking_state_for(self.db, SESSION, Mock(side_effect=error), wake),
                                 {'progress': 'published'})
                self.assertEqual(len(self.db.calls), 1)
                wake.publish.assert_not_called()
        # The second read running out of budget keeps the first read too.
        answers = iter([{'progress': 'accepted'}])
        self.db.answers['control_control_status'] = lambda values: next(answers, None) or (_ for _ in ()).throw(BudgetExpired('x'))
        self.assertEqual(owner.booking_state_for(self.db, SESSION, Mock(return_value={'retry': False}), wake),
                         {'progress': 'accepted'})
        wake.publish.assert_not_called()

    def test_the_nudge_for_any_read_and_without_a_publisher_or_a_ring(self):
        # A read with no switch state (another scope's state) only rings; no publisher: a pending change still rings.
        wake = Mock()
        self.assertIsNone(owner.nudged_status(lambda: None, Mock(), wake))
        self.assertEqual(owner.nudged_status(lambda: {'booking': True}, None, wake), {'booking': True})
        self.assertEqual(owner.nudged_status(lambda: {'progress': 'accepted'}, None, wake), {'progress': 'accepted'})
        self.assertEqual(wake.publish.call_count, 3)
        self.assertEqual(owner.nudged_status(lambda: {'progress': 'accepted'}, None, None), {'progress': 'accepted'})
        owner.ring(None)

    def test_nil_ids_and_an_oversized_revision_are_refused_before_the_engine(self):
        nil = '00000000-0000-0000-0000-000000000000'
        for extra in ({'operation_id': nil}, {'generation': nil}, {'revision': '9223372036854775808'}):
            with self.subTest(extra=extra), self.assertRaises(ControlError) as refused:
                owner.change_booking_for(self.db, SESSION, CSRF, self.command(**extra), None, None)
            self.assertEqual((refused.exception.code, refused.exception.status), ('invalid_company_request', 422))
        self.assertEqual(self.db.calls, [])

    def test_incidents_and_record_reads(self):
        # 068 (ruling B4-R): incidents_for is gone (no room screen reads incidents; the company login no longer can).
        self.assertFalse(hasattr(owner, 'incidents_for'))
        self.db.answers['plug_sheet_status'] = {'records': [], 'total': 0, 'limited': False}
        self.assertEqual(owner.record_status_for(self.db, SESSION)['total'], 0)
        self.assertEqual(self.last()[1], (SESSION, ['client', 'agency']))
        owner.record_status_for(self.db, SESSION, ('client',))
        self.assertEqual(self.last()[1], (SESSION, ['client']))

    def test_recheck_passes_the_trimmed_reason_and_refuses_nil_or_oversized_values(self):
        self.db.answers['company_sheet_recheck'] = {'code': 'check_queued'}
        body = owner.SheetReview(operation_id=str(uuid4()), record_id=str(uuid4()), role='client', record_kind='booking',
                                 sequence='3', reason='  Checked again from the room ')
        self.assertEqual(owner.recheck_record_for(self.db, SESSION, CSRF, body), {'code': 'check_queued'})
        self.assertEqual(self.last()[1], (SESSION, CSRF, body.operation_id, 'client', 'booking', body.record_id, 3,
                                          'Checked again from the room'))
        nil = UUID(int=0)
        for change in ({'operation_id': nil}, {'record_id': nil}, {'sequence': '9223372036854775807'}):
            with self.subTest(change=change), self.assertRaises(ControlError):
                owner.recheck_record_for(self.db, SESSION, CSRF, body.model_copy(update=change))


class Settings(Owner):
    def test_reads_pass_through(self):
        self.db.answers['company_business_settings'] = {'revision': '4', 'settings': base()}
        self.assertEqual(owner.settings_for(self.db, SESSION)['revision'], '4')
        self.db.answers['company_provider_profile'] = {'profile': {}}
        self.assertEqual(owner.profile_for(self.db, SESSION, 'sudha'), {'profile': {}})
        self.assertEqual(self.last()[1], (SESSION, 'sudha'))
        self.db.answers['plug_providers'] = {'providers': []}
        self.assertEqual(owner.providers_for(self.db, SESSION), {'providers': []})

    def test_format_3_save_uses_company_save_settings_with_the_parsed_document(self):
        self.db.answers['company_save_settings'] = {'revision': '5'}
        body = owner.BusinessChange(operation_id=str(uuid4()), revision='4', settings=base(), reason='')
        self.assertEqual(owner.save_settings_for(self.db, SESSION, CSRF, body), {'revision': '5'})
        statement, values, _ = self.last()
        self.assertIn('company_save_settings(', statement)
        self.assertEqual(values[:4], (SESSION, CSRF, body.operation_id, 4))
        self.assertIsInstance(values[4], Jsonb)
        self.assertEqual(values[4].obj, BusinessSettings.parse(base()).document)
        parsed = SimpleNamespace(version=3, document={'already': 'read'})
        owner.save_settings_for(self.db, SESSION, CSRF, body, parsed=parsed)
        self.assertEqual(self.last()[1][4].obj, {'already': 'read'})

    def test_older_formats_are_refused_before_the_engine(self):
        # Chunk 02's security review L2 (changed behaviour): every save is format 3, so the version 1/2 save
        # (company_save_business_settings) left the company login in 068 and an older document is refused here.
        # Chunk 03 (plan section 8.1): the reader itself refuses it (`settings_version_not_supported`), so the older
        # formats' own rule (a reason of five characters for every save) left with them; format 3's stays the
        # database's (its big changes only). With or without a reason, nothing reaches the database.
        older = resource_business()
        for reason in ('', 'Hours changed today'):
            body = owner.BusinessChange(operation_id=str(uuid4()), revision='4', settings=older, reason=reason)
            calls = len(self.db.calls)
            with self.subTest(reason=reason), self.assertRaises(ControlError) as refused:
                owner.save_settings_for(self.db, SESSION, CSRF, body)
            self.assertEqual((refused.exception.code, refused.exception.status), ('invalid_company_request', 422))
            self.assertEqual(len(self.db.calls), calls)
        with self.assertRaises(ValueError):
            owner.BusinessChange(operation_id=str(uuid4()), revision='4', settings=base(), reason='abc')
        self.assertEqual(owner.BusinessChange(operation_id=str(uuid4()), revision='4', settings=base(),
                                              reason=' Hours changed ').reason, 'Hours changed')
        self.assertEqual(owner.BusinessChange(operation_id=str(uuid4()), revision='4', settings=base()).reason, '')

    def test_refusals_before_the_engine_keep_their_meaning(self):
        body = owner.BusinessChange(operation_id=str(UUID(int=0)), revision='4', settings=base(), reason='')
        with self.assertRaises(ControlError) as refused:
            owner.save_settings_for(self.db, SESSION, CSRF, body)
        self.assertEqual(refused.exception.code, 'invalid_company_request')
        broken = base() | {'timezone': 'Nowhere/Never'}
        with self.assertRaises(ControlError) as refused:
            owner.parsed_settings(broken)
        self.assertEqual((refused.exception.code, refused.exception.status), ('invalid_company_request', 422))
        self.assertEqual(self.db.calls, [])

    def test_parser_refusals_an_owner_can_act_on(self):
        cases = {('no_provider_shown',): 'last_shown_provider', ('direct_note_content',): 'direct_note_refused',
                 ('direct_note',): 'direct_note_invalid', ('timezone',): 'invalid_company_request'}
        for fields, code in cases.items():
            with self.subTest(fields=fields):
                self.assertEqual(owner.parser_refusal(SimpleNamespace(fields=fields)).code, code)

    def test_profile_save(self):
        self.db.answers['save_provider_profile'] = {'saved': True, 'revision': '2'}
        profile = {'hours': [], 'contact_hours': [], 'contact': {}, 'answering_phone': False}
        body = owner.ProfileChange(operation_id=str(uuid4()), revision='1', profile=profile, reason='  ')
        self.assertEqual(body.reason, '')
        with patch('appointment_system.settings.provider_profile', return_value={'checked': True}):
            self.assertEqual(owner.save_profile_for(self.db, SESSION, CSRF, 'sudha', body), {'saved': True, 'revision': '2'})
        values = self.last()[1]
        self.assertEqual(values[:5], (SESSION, CSRF, body.operation_id, 'sudha', 1))
        self.assertEqual((values[5].obj, values[6]), ({'checked': True}, ''))
        owner.save_profile_for(self.db, SESSION, CSRF, 'sudha', body, profile={'given': True})
        self.assertEqual(self.last()[1][5].obj, {'given': True})
        with self.assertRaises(ControlError) as refused:
            owner.parsed_profile({'note': 'line\u0007break'})
        self.assertEqual(refused.exception.code, 'invalid_provider_profile')
        with self.assertRaises(ControlError):
            owner.save_profile_for(self.db, SESSION, CSRF, 'sudha', body.model_copy(update={'revision': '9223372036854775807'}))
        with self.assertRaises(ValueError):
            owner.ProfileChange(operation_id=str(uuid4()), revision='1', profile=profile, reason='abc')


class Google(Owner):
    def setUp(self):
        super().setUp()
        self.bind(v3_profile())

    def test_status_names_her_from_the_saved_names_and_pending_borrows_the_label(self):
        items = [{'resource': 'calendar_meera', 'provider_id': 'meera', 'names': None},
                 {'resource': 'calendar_sudha', 'provider_id': 'sudha', 'names': SUDHA_NAMES},
                 {'resource': 'client_sheet'}, {'resource': 'calendar_asha', 'provider_id': 'asha'}]
        self.db.answers['resource_connection_status'] = items
        self.db.answers['pending_resource_consents'] = [{'attempt_id': 'x', 'resource': 'calendar_sudha'},
                                                        {'attempt_id': 'y', 'resource': 'calendar_meera'}]
        result = owner.google_status_for(self.db, SESSION, self.studio)
        meera, sudha, sheet, asha = result['resources']
        self.assertEqual((sudha['label'], sudha['owner_email']), ('सुधा जी Calendar', MAPPED['sudha']))
        self.assertEqual(meera['label'], 'meera Calendar')
        self.assertEqual((sheet, asha), (items[2], items[3]))
        self.assertEqual([item['label'] for item in result['pending']], ['सुधा जी Calendar', 'meera Calendar'])
        self.assertEqual(self.db.calls[0][1], ('company', SESSION, WEB))
        self.assertEqual(self.db.calls[1][1], (SESSION,))

    def test_without_google_resources_every_google_body_is_unavailable(self):
        empty = SimpleNamespace(resources=None, google=self.studio.google)
        link = SimpleNamespace(operation_id=uuid4(), resource='client_sheet', reference=uuid4(), reason='Fix it today')
        for call in (lambda: owner.google_status_for(self.db, SESSION, empty),
                     lambda: owner.repair_link_for(self.db, SESSION, CSRF, empty, link),
                     lambda: owner.connect_link_for(self.db, SESSION, CSRF, empty, link),
                     lambda: owner.workbook_for(self.db, SESSION, CSRF, None, 'client_sheet')):
            with self.assertRaises(ControlError) as refused:
                call()
            self.assertEqual((refused.exception.code, refused.exception.status), ('google_resource_setup_required', 503))
        self.assertEqual(self.db.calls, [])

    def test_pending_reads_the_session_s_attempts(self):
        self.db.answers['pending_resource_consents'] = []
        self.assertEqual(owner.pending_for(self.db, SESSION), [])

    def test_repair_link_is_the_owner_link_with_its_secret_in_the_fragment(self):
        operation, reference = uuid4(), uuid4()
        body = SimpleNamespace(operation_id=operation, resource='client_sheet', reference=reference, reason=' Fix the copy ')
        self.db.answers['issue_resource_owner_link'] = {'id': str(operation), 'expires_at': 'soon'}
        result = owner.repair_link_for(self.db, SESSION, CSRF, self.studio, body)
        secret = digest('google-consent:owner-link', str(operation))
        self.assertEqual(result['owner_link'], configuration.origin() + '/company/google-repair#link=' + str(operation) + '.' + secret)
        values = self.last()[1]
        self.assertEqual(values[:6], (SESSION, CSRF, operation, 'client_sheet', reference, 'Fix the copy'))
        self.assertEqual(values[6], digest('google-consent:owner-access', secret))
        self.db.answers['issue_resource_owner_link'] = None
        with self.assertRaises(ControlError) as refused:
            owner.repair_link_for(self.db, SESSION, CSRF, self.studio, body)
        self.assertEqual((refused.exception.code, refused.exception.status), ('existing_obligation_required', 409))
        body.reference = UUID(int=0)
        with self.assertRaises(ControlError):
            owner.repair_link_for(self.db, SESSION, CSRF, self.studio, body)

    def test_connect_link_has_its_own_secret_purpose_and_fragment(self):
        operation = uuid4()
        body = SimpleNamespace(operation_id=operation, resource='calendar_sudha', reason='Connect her calendar')
        self.db.answers['issue_resource_connect_link'] = {'id': str(operation), 'expires_at': 'soon'}
        result = owner.connect_link_for(self.db, SESSION, CSRF, self.studio, body)
        secret = digest('google-consent:connect-link', str(operation))
        self.assertNotEqual(secret, digest('google-consent:owner-link', str(operation)))
        self.assertEqual(result, {'id': str(operation), 'expires_at': 'soon',
            'connect_link': configuration.origin() + '/company/google-repair#connect=' + str(operation) + '.' + secret})
        values = self.last()[1]
        self.assertEqual(values[:6], (SESSION, CSRF, operation, 'calendar_sudha', 'Connect her calendar',
                                      digest('google-consent:connect-access', secret)))
        self.db.answers['issue_resource_connect_link'] = None
        with self.assertRaises(ControlError) as refused:
            owner.connect_link_for(self.db, SESSION, CSRF, self.studio, body)
        self.assertEqual((refused.exception.code, refused.exception.status), ('google_consent_unavailable', 409))
        body.operation_id = UUID(int=0)
        with self.assertRaises(ControlError) as refused:
            owner.connect_link_for(self.db, SESSION, CSRF, self.studio, body)
        self.assertEqual(refused.exception.status, 422)

    def test_finish_rings_the_worker_whatever_the_engine_answers(self):
        attempt = uuid4()
        self.db.answers['finish_resource_consent'] = {'code': 'saved'}
        wake = Mock(); wake.publish.side_effect = RuntimeError('ring failed')
        self.assertEqual(owner.finish_for(self.db, SESSION, CSRF, attempt, wake), {'code': 'saved'})
        self.assertEqual(self.last()[1], ('company', SESSION, CSRF, attempt))
        wake.publish.assert_called_once_with()
        self.assertEqual(owner.finish_for(self.db, SESSION, CSRF, attempt, None), {'code': 'saved'})
        with self.assertRaises(ControlError) as refused:
            owner.finish_for(self.db, SESSION, CSRF, UUID(int=0), wake)
        self.assertEqual(refused.exception.status, 422)

    def test_workbook_is_prepared_through_the_resource_authority(self):
        def prepare(store, services, role):
            self.assertEqual(role, 'client')
            store._call('SELECT appointment_system.claim_google_workbook_v2(%s,%s)', ('client', WEB))
            return None, {'spreadsheet_id': 'sheet_1'}
        self.db.answers['claim_google_workbook_v2'] = {}
        with patch('appointment_system.google_records.prepare_owner_workbook', side_effect=prepare):
            result = owner.workbook_for(self.db, SESSION, CSRF, self.studio, 'client_sheet')
        self.assertEqual(result, {'workbook_url': 'https://docs.google.com/spreadsheets/d/sheet_1'})
        self.assertEqual(self.last()[2], {'resource_authority': (SESSION, CSRF, WEB, 'client_sheet')})
        with self.assertRaises(ControlError) as refused:
            owner.workbook_for(self.db, SESSION, CSRF, self.studio, 'calendar_sudha')
        self.assertEqual(refused.exception.status, 422)

    def test_workbook_failures_become_engine_style_refusals(self):
        cases = [(WorkspaceFailure('google_workbook_unavailable'), ('google_workbook_unavailable', 409)),
                 (WorkspaceFailure('google_workbook_creation_unresolved', uncertain=True),
                  ('google_workbook_creation_unresolved', 503)),
                 (GoogleFailure('google_reconnect_required'), ('google_reconnect_required', 409)),
                 (GoogleFailure(), ('google_connection_unavailable', 409))]
        for failure, expected in cases:
            with self.subTest(failure=failure), patch('appointment_system.google_records.prepare_owner_workbook',
                                                      side_effect=failure):
                with self.assertRaises(ControlError) as refused:
                    owner.workbook_for(self.db, SESSION, CSRF, self.studio, 'agency_sheet')
                self.assertEqual((refused.exception.code, refused.exception.status), expected)


class Labels(TestCase):
    def test_the_label_picks_the_first_available_language_then_her_id(self):
        self.assertEqual(owner.provider_label({'names': SUDHA_NAMES}, 'sudha', ['en', 'hi']), 'Sudha ji')
        self.assertEqual(owner.provider_label({'names': {'en': 'Sudha ji'}}, 'sudha', ['hi']), 'Sudha ji')
        self.assertEqual(owner.provider_label({'names': {'hi': ' ', 'en': 7}}, 'sudha', ['hi', 'en']), 'sudha')
        for item in ({}, {'names': None}, {'names': ['Sudha']}):
            self.assertEqual(owner.provider_label(item, 'sudha', ['hi']), 'sudha')

    def test_trimmed_reason(self):
        self.assertEqual(owner.trimmed_reason('  '), '')
        self.assertEqual(owner.trimmed_reason(' Hours changed '), 'Hours changed')
        for reason in ('abc', 'x' * 301):
            with self.assertRaises(ValueError):
                owner.trimmed_reason(reason)


def merge_vectors():
    """(saved, sent, whole) cases for `merge_settings` and its SQL twin `plug_settings_merge` (both layers answer the
    same for each: `test_sql_plug_catalogue.ClientReads`)."""
    saved = base()
    shown = owner.settings_projection(saved)
    changed = deepcopy(shown)
    changed['services'][0]['duration_minutes'] = 60
    changed['messages']['channels']['sms'] = False
    changed['providers'][0]['seller'] = {'stolen': True}
    changed['booking_verification'] = {'email': True, 'sms': False}
    added = deepcopy(shown)
    added['providers'].append({'id': 'meera', 'names': {'en': 'Meera'}})
    added['services'] = ['odd', {'names': {'en': 'No id'}}]
    return [(saved, shown, False), (saved, changed, False), (saved, added, False), (saved, {'timezone': 'Asia/Dubai'}, False),
            (saved, {'messages': {'channels': {'sms': False}, 'grid': {}}, 'email_budget': None}, False),
            (saved, changed, True), (saved, 'not a document', False), (None, shown, False),
            (saved | {'messages': 'odd', 'providers': 'odd'}, changed, False),
            ({'required_contacts': ['email', 'phone']}, {'booking_verification': {'email': False}}, False)]


class ClientDocument(TestCase):
    def test_the_projection_follows_the_key_s_screens(self):
        document = base()
        everything = owner.settings_projection(document)
        self.assertEqual(set(everything), {'version', 'timezone', 'languages', 'provider_word', 'offer_word', 'meeting',
            'slot_step_minutes', 'notice_minutes', 'horizon_days', 'buffer_before_minutes', 'buffer_after_minutes',
            'location', 'site', 'booking_verification', 'required_contacts', 'messages', 'providers', 'services'})
        self.assertEqual(set(everything['providers'][0]), {'id', 'names', 'status', 'shown'})
        fees = owner.settings_projection(document, frozenset({'fees.see'}))
        self.assertNotIn('messages', fees)
        website = owner.settings_projection(document, frozenset({'website.see'}))
        self.assertEqual(set(website) - set(fees), {'slot_step_minutes', 'notice_minutes', 'horizon_days',
            'buffer_before_minutes', 'buffer_after_minutes', 'location', 'site', 'booking_verification',
            'required_contacts', 'messages'})
        self.assertEqual(set(website['services'][0]), {'id', 'provider_id', 'names'})
        self.assertEqual(set(fees['services'][0]), {'id', 'provider_id', 'names', 'enabled', 'duration_minutes', 'pricing'})
        self.assertEqual(set(fees['providers'][0]), {'id', 'names', 'status', 'shown'})
        odd = owner.settings_projection({'providers': ['odd'], 'messages': {'grid': {}}, 'services': 'odd'}, frozenset())
        self.assertEqual(odd, {'providers': [{}]})
        self.assertEqual(document, base())

    def test_the_merge_takes_shown_members_from_the_request_and_the_rest_from_the_saved_document(self):
        (saved, shown, _), (_, changed, _), (_, added, _) = merge_vectors()[:3]
        self.assertEqual(owner.merge_settings(saved, shown, whole=False), saved)
        merged = owner.merge_settings(saved, changed, whole=False)
        self.assertEqual(merged['services'][0]['duration_minutes'], 60)
        self.assertFalse(merged['messages']['channels']['sms'])
        self.assertEqual(merged['messages']['grid'], saved['messages']['grid'])
        self.assertEqual(merged['providers'][0]['seller'], saved['providers'][0]['seller'])
        self.assertEqual(merged['required_contacts'], ['email', 'phone'])
        grown = owner.merge_settings(saved, added, whole=False)
        self.assertEqual(grown['providers'][1], {'id': 'meera', 'names': {'en': 'Meera'}})
        self.assertEqual(grown['services'], ['odd', {'names': {'en': 'No id'}}])
        self.assertEqual(owner.merge_settings(saved, changed, whole=True)['providers'][0]['seller'], {'stolen': True})
        self.assertEqual(owner.merge_settings(saved, 'not a document', whole=False), 'not a document')
        self.assertEqual(owner.merge_settings(None, shown, whole=False), shown)
        self.assertEqual(owner.merge_settings({'required_contacts': ['email', 'phone']},
                                              {'booking_verification': {'email': False}}, whole=False)['required_contacts'], ['phone'])
        self.assertEqual(saved, base())

    def test_the_client_read_is_the_plug_s_own_function(self):
        db = Database()
        db.answers['plug_settings'] = {'revision': '1'}
        self.assertEqual(owner.read_settings_for(db, SESSION), {'revision': '1'})
        self.assertEqual(db.calls[-1][1], (SESSION,))
