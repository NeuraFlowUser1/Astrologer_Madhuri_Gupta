"""The part A handlers (`plug_actions.py`) on a checked context: the body rules of contract §15.1 (one form, or one of
a merged action's forms), the engine call each row makes in each scope (the staff invariant: a provider-scope handler
never touches the company login), the answers and their filters (§7, §17), and each save's own members (room map
§9.3). No database: the company login and the provider login are recorders. The SQL behaviour of the same calls is
proven in `test_sql_plug_catalogue.py`."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from appointment_system import configuration, plug_actions as actions, read_budget
from appointment_system.owner_operations import settings_projection
from appointment_system.plug_catalogue import CATALOGUE, FEATURES, PAIRS, effective, scope_for
from appointment_system.plug_routes import PlugContext, PlugWiring, handlers_from_lanes
from appointment_system.plug_token import PlugRefused
from appointment_system.service_control import ControlError
from .plug_room import MASTER, OWNER, PROVIDER, STAFF
from .test_owner_operations import WEB, Database, base, digest, v3_profile

SESSION = 'c' * 64
CSRF = 'd' * 64
ORIGIN = configuration.origin()
SUPPORT = ORIGIN + '/company/booking-support'
STUDIO = ORIGIN + '/studio'
OP = str(uuid4())
CLAIM = str(uuid4())
REFERENCE = str(uuid4())
STARTS = '2030-01-10T10:00:00+05:30'
ENDS = '2030-01-10T18:00:00+05:30'
EVERY_FEATURE = sorted(FEATURES)
PROFILE = {'hours': [], 'contact_hours': [], 'contact': {'phone': {'shown': False, 'value': None}},
           'answering_phone': False}

# One well-formed body per action (contract §15.2); a merged action's other forms are in FORMS.
BODIES = {
    'plug.hello': {},
    'site.booking': {'operation_id': OP, 'generation': str(uuid4()), 'revision': '3', 'enabled': False,
                     'reason': 'Booking switched off from the room'},
    'bookings.range': {'from': '2030-01-10', 'to': '2030-01-30'},
    'bookings.find': {'number': '12345678'},
    'bookings.detail': {'claim_id': CLAIM},
    'bookings.move': {'operation_id': OP, 'claim_id': CLAIM, 'expected_revision': 2, 'starts_at': STARTS,
                      'reason': 'Moved from the room'},
    'bookings.cancel': {'operation_id': OP, 'claim_id': CLAIM, 'expected_revision': 2, 'reason': 'Cancelled from the room'},
    'bookings.correct_contact': {'operation_id': OP, 'reference': REFERENCE, 'expected_revision': 1,
                                 'reason': 'Corrected from the room', 'verification_confirmed': True,
                                 'verified_payment_id': 'pay_Synthetic1', 'email': 'visitor@example.com',
                                 'phone': '+919800000002'},
    'bookings.close_time': {'operation_id': OP, 'resource_id': 'asha', 'starts_at': STARTS, 'ends_at': ENDS,
                            'reason': 'Closed from the room'},
    'bookings.open_time': {'operation_id': OP, 'claim_id': CLAIM, 'reason': 'Reopened from the room'},
    'hours.read': {},
    'hours.save': {'operation_id': OP, 'provider': 'asha', 'revision': '2',
                   'profile': PROFILE | {'hours': [{'weekday': 1, 'start': '10:00', 'end': '12:00'}]}, 'reason': ''},
    'fees.read': {},
    'fees.save': {'operation_id': OP, 'revision': '4', 'settings': base(), 'reason': ''},
    'payments.done': {'operation_id': OP, 'kind': 'refund', 'case_id': CLAIM, 'expected_revision': 0,
                      'reason': 'Refund made, seen at Razorpay'},
    'website.read': {},
    'website.save': {'operation_id': OP, 'revision': '4', 'settings': base(), 'reason': ''},
    'connections.link': {'operation_id': OP, 'resource': 'calendar_sudha', 'reason': 'Connect from the room'},
    'connections.finish': {'attempt_id': CLAIM},
}
FORMS = {
    'bookings.range': [{'day': '2030-01-10'}, {'day': '2030-01-10', 'after': CLAIM}, {'month': '2030-01-01'}],
    'bookings.find': [{'reference': REFERENCE}],
    'website.save': [{'operation_id': OP, 'provider': 'asha', 'revision': '2',
                      'profile': PROFILE | {'answering_phone': True}, 'reason': ''}],
    'connections.link': [{'operation_id': OP, 'resource': 'calendar_sudha', 'reference': REFERENCE,
                          'reason': 'Repair from the room'}],
    'payments.done': [{'operation_id': OP, 'kind': 'dispute', 'case_id': CLAIM, 'expected_revision': 0,
                       'reason': 'Dispute reviewed'}],
}

# The 060/063 staff function each `any` row's body calls, with its success code.
STAFF_CALLS = {
    'bookings.close_time': ('studio_calendar_close_resource', 'closed', None),
    'bookings.open_time': ('studio_calendar_reopen', 'reopened', None),
    'bookings.range': ('studio_calendar_range', 'ok', None),
    'bookings.range/day': ('studio_calendar_list', 'ok', FORMS['bookings.range'][0]),
    'bookings.range/month': ('studio_calendar_month', 'ok', FORMS['bookings.range'][2]),
    'bookings.detail': ('studio_appointment_detail', 'ok', None),
    'bookings.find': ('studio_booking_by_number', 'ok', None),
    'bookings.move': ('studio_appointment_reschedule', 'rescheduled', None),
    'bookings.cancel': ('studio_appointment_cancel', 'cancelled', None),
}


def pair(*features):
    """Features with the see values they need."""
    return sorted(set(features) | {PAIRS[name] for name in features if name in PAIRS})


class Store:
    """The provider login's store: answers each named staff method, records every call."""

    def __init__(self):
        self.calls, self.answers = [], {}

    def __getattr__(self, name):
        if not name.startswith('studio_'):
            raise AttributeError(name)

        def method(*values):
            self.calls.append((name, values))
            answer = self.answers.get(name)
            return answer(values) if callable(answer) else answer
        return method


class Handlers(TestCase):
    def setUp(self):
        bound = patch.object(configuration, '_profile', v3_profile())
        bound.start()
        self.addCleanup(bound.stop)
        self.company, self.store, self.wake, self.publisher = Database(), Store(), Mock(), Mock()
        ring = SimpleNamespace(digest=lambda purpose, value: digest(purpose, value.decode()))
        self.studio = SimpleNamespace(
            resources=SimpleNamespace(resources={'calendar_sudha': SimpleNamespace(owner_email='sudha@example.test')},
                                      cipher=SimpleNamespace(ring=ring)),
            google=SimpleNamespace(settings=SimpleNamespace(client_id=WEB)))
        self.wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=self.publisher, wake=self.wake,
                                 release='2.0.0-rc.1', handlers=handlers_from_lanes())

    def context(self, action, body=None, *, role='master', grants=None, wiring=None, scope='default'):
        rule = CATALOGUE[action]
        grt = None if role == 'master' else tuple(sorted(EVERY_FEATURE if grants is None else grants))
        claims = SimpleNamespace(rol=role, grt=grt, prv=PROVIDER if role == 'client_staff' else None,
                                 sub={'master': MASTER, 'client_owner': OWNER, 'client_staff': STAFF}[role])
        scope = scope_for(rule, role) if scope == 'default' else scope
        provider = scope == 'provider'
        return PlugContext(claims=claims, rule=rule, body=BODIES[action] if body is None else body,
                           features=effective(grt), scope=scope, lease_id=None if scope is None else uuid4(),
                           session=None if scope is None else SESSION, csrf=None if scope is None else CSRF,
                           client='provider' if provider else WEB, place=STUDIO if provider else SUPPORT,
                           settings_format=3, wiring=wiring or self.wiring)

    def run_action(self, action, body=None, **options):
        return actions.HANDLERS[action](self.context(action, body, **options))

    def refused(self, code, status, action, body=None, **options):
        with self.assertRaises(PlugRefused) as refusal:
            self.run_action(action, body, **options)
        self.assertEqual((refusal.exception.code, refusal.exception.status), (code, status))

    def names(self):
        return [call[0].split('appointment_system.')[1].split('(')[0] for call in self.company.calls]


class Shapes(Handlers):
    def test_every_action_but_the_plug_s_own_has_a_handler_and_a_shape(self):
        # Part B's six new actions are `plug_actions_b`'s (068).
        part_b = {'site.state', 'site.retry', 'bookings.free_times', 'inquiries.list', 'inquiries.answered',
                  'payments.list'}
        # Chunk 04's six channel actions are `plug_actions_messages`' (081 rows, lane M's handlers).
        channels = {name for name in CATALOGUE if name.startswith('messages.')}
        self.assertEqual(len(channels), 6)
        self.assertEqual(set(actions.HANDLERS), set(CATALOGUE) - {'plug.sign_out'} - part_b - channels)
        self.assertEqual(set(actions.SHAPES), set(actions.HANDLERS))
        self.assertEqual(set(BODIES), set(actions.HANDLERS))
        for action, body in BODIES.items():
            for form in [body] + FORMS.get(action, []):
                with self.subTest(action=action, form=sorted(form)):
                    actions.check_body(action, form)

    def test_missing_extra_and_wrongly_typed_members_are_plug_refused(self):
        wrong = {'uuid': ['ABCDEF00-0000-4000-8000-000000000000', 'abcdef000000400080000000000000000', 7],
                 'time': ['2030-01-10 10:00:00+05:30', '2030-01-10T10:00:00', 1893456000],
                 'date': ['10-01-2030', '2030-1-10', 20300110], 'revision': ['0', '01', 3, '1' * 20],
                 'int': ['2', 2.0, True], 'bool': ['true', 1], 'object': [[], 'x'], 'text': [5, None, ['x']]}
        for action, shape in actions.SHAPES.items():
            for form in (shape if type(shape) is tuple else (shape,)):
                body = next(b for b in [BODIES[action]] + FORMS.get(action, []) if actions._fits(form, b))
                for name, (kind, required) in form.items():
                    for value in wrong[kind]:
                        if value is None and not required:
                            continue
                        with self.subTest(action=action, member=name, value=value), \
                                self.assertRaises(PlugRefused) as refusal:
                            actions.check_body(action, body | {name: value})
                        self.assertEqual((refusal.exception.code, refusal.exception.status), ('plug_refused', 401))
                    if required:
                        with self.subTest(action=action, missing=name), self.assertRaises(PlugRefused):
                            actions.check_body(action, {key: value for key, value in body.items() if key != name})
                with self.subTest(action=action, extra=True), self.assertRaises(PlugRefused):
                    actions.check_body(action, body | {'extra': 1})
        for body in ([], None, 'x'):
            with self.assertRaises(PlugRefused):
                actions.check_body('plug.hello', body)
        with self.assertRaises(PlugRefused):
            actions.check_body('plug.unknown', {})

    def test_a_merged_action_takes_exactly_one_of_its_forms(self):
        mixed = [('bookings.range', {'from': '2030-01-10', 'to': '2030-01-11', 'day': '2030-01-10'}),
                 ('bookings.range', {'month': '2030-01-01', 'day': '2030-01-10'}), ('bookings.range', {}),
                 ('bookings.find', {'number': '12345678', 'reference': REFERENCE}), ('bookings.find', {}),
                 ('website.save', BODIES['website.save'] | {'provider': 'asha', 'profile': PROFILE}),
                 ('website.save', {key: value for key, value in BODIES['website.save'].items() if key != 'settings'})]
        for action, body in mixed:
            with self.subTest(action=action, body=sorted(body)), self.assertRaises(PlugRefused) as refusal:
                actions.check_body(action, body)
            self.assertEqual(refusal.exception.code, 'plug_refused')

    def test_optional_members_may_be_absent_or_null(self):
        actions.check_body('bookings.range', {'day': '2030-01-10', 'after': None})
        actions.check_body('connections.link', BODIES['connections.link'] | {'reference': None})
        minimal = {key: value for key, value in BODIES['bookings.correct_contact'].items()
                   if key not in ('verified_payment_id', 'email')}
        actions.check_body('bookings.correct_contact', minimal | {'email': None})

    def test_a_value_the_engine_routes_refuse_is_an_input_refusal_before_any_call(self):
        cases = [('bookings.close_time', {'ends_at': '2030-03-10T18:00:00+05:30'}),  # longer than 31 days
                 ('bookings.close_time', {'starts_at': '2030-01-10T10:00:30+05:30'}),  # not a whole minute
                 ('bookings.cancel', {'reason': 'x'}), ('bookings.cancel', {'expected_revision': 0}),
                 ('bookings.find', {'number': '1234'}), ('hours.save', {'provider': 'Asha'}),
                 ('site.booking', {'reason': 'Off'}), ('connections.link', {'resource': 'calendar_nobody'}),
                 ('connections.link', {'reason': 'x' * 301}), ('bookings.correct_contact', {'verification_confirmed': False}),
                 ('bookings.correct_contact', {'phone': '98000'}), ('payments.done', {'kind': 'other'}),
                 ('payments.done', {'expected_revision': -1}), ('bookings.range', {'from': '2030-02-30'})]
        for action, change in cases:
            with self.subTest(action=action, change=change):
                self.refused('invalid_request', 422, action, BODIES[action] | change)
        self.assertEqual((self.company.calls, self.store.calls), ([], []))


class StaffScope(Handlers):
    def test_every_any_row_runs_through_the_provider_login_with_the_provider_marker(self):
        for key, (name, success, body) in STAFF_CALLS.items():
            self.store.answers[name] = {'code': success}
        for key, (name, success, body) in STAFF_CALLS.items():
            action = key.split('/')[0]
            with self.subTest(key=key):
                status, _ = self.run_action(action, body, role='client_staff')
                self.assertEqual(status, 200)
                called, values = self.store.calls[-1]
                self.assertEqual((called, values[:3]), (name, (SESSION, 'provider', STUDIO)))
        # The staff invariant: the company login is never used in provider scope.
        self.assertEqual(self.company.calls, [])

    def test_owner_only_handlers_and_forms_refuse_any_other_scope_before_any_call(self):
        for action in actions.HANDLERS:
            if CATALOGUE[action].scope != 'owner':
                continue
            for body in [BODIES[action]] + FORMS.get(action, []):
                with self.subTest(action=action, body=sorted(body)):
                    self.refused('not_allowed', 403, action, body, role='client_staff', scope='provider')
        # A booking by its reference is the owner's form of bookings.find.
        self.refused('not_allowed', 403, 'bookings.find', FORMS['bookings.find'][0], role='client_staff')
        self.refused('not_allowed', 403, 'bookings.detail', scope=None)
        self.assertEqual((self.company.calls, self.store.calls), ([], []))

    def test_a_staff_closure_for_every_provider_is_refused(self):
        self.refused('not_allowed', 403, 'bookings.close_time', BODIES['bookings.close_time'] | {'resource_id': '*'},
                     role='client_staff')
        self.assertEqual(self.store.calls, [])

    def test_without_the_provider_login_the_plug_is_unavailable(self):
        wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=None,
                            provider_ring=None, studio=None, publisher=None, wake=None, release='x', handlers={})
        self.refused('plug_unavailable', 503, 'bookings.range', FORMS['bookings.range'][2], role='client_staff',
                     wiring=wiring)

    def test_staff_values_reach_the_engine_in_its_order(self):
        self.store.answers['studio_calendar_close_resource'] = {'code': 'closed', 'claim_ids': [CLAIM], 'active': True}
        self.run_action('bookings.close_time', role='client_staff')
        name, values = self.store.calls[-1]
        self.assertEqual(str(values[3]), OP)
        self.assertEqual(values[4], 'Closed from the room')
        self.assertEqual((values[5].isoformat(), values[6].isoformat(), values[7]), (STARTS, ENDS, 'asha'))
        self.store.answers['studio_appointment_reschedule'] = {'code': 'rescheduled'}
        self.run_action('bookings.move', role='client_staff')
        name, values = self.store.calls[-1]
        self.assertEqual((str(values[3]), str(values[4]), values[5], values[6], values[7].isoformat()),
                         (OP, CLAIM, 2, 'Moved from the room', STARTS))
        self.store.answers['studio_calendar_list'] = {'code': 'ok'}
        self.run_action('bookings.range', FORMS['bookings.range'][1], role='client_staff')
        self.assertEqual((self.store.calls[-1][1][3].isoformat(), str(self.store.calls[-1][1][4])), ('2030-01-10', CLAIM))
        self.store.answers['studio_calendar_range'] = {'code': 'ok'}
        self.run_action('bookings.range', role='client_staff')
        self.assertEqual([value.isoformat() for value in self.store.calls[-1][1][3:]], ['2030-01-10', '2030-01-30'])


class OwnerScope(Handlers):
    def test_every_any_row_runs_through_the_company_login_with_the_support_marker(self):
        for key, (name, success, body) in STAFF_CALLS.items():
            self.company.answers[name] = {'code': success}
        for key, (name, success, body) in STAFF_CALLS.items():
            with self.subTest(key=key):
                status, _ = self.run_action(key.split('/')[0], body)
                self.assertEqual(status, 200)
                statement, values, _ = self.company.calls[-1]
                self.assertIn('appointment_system.' + name + '(', statement)
                self.assertEqual(statement.count('%s'), len(values))
                self.assertEqual(values[:3], (SESSION, WEB, SUPPORT))
        self.company.answers['studio_booking_lookup'] = {'code': 'ok'}
        self.assertEqual(self.run_action('bookings.find', FORMS['bookings.find'][0])[0], 200)
        self.assertEqual(self.names()[-1], 'studio_booking_lookup')
        self.assertEqual(self.store.calls, [])

    def test_successful_changes_wake_the_worker_once_and_a_failed_ring_is_ignored(self):
        cases = {('bookings.move', None): ('studio_appointment_reschedule', 'rescheduled'),
                 ('bookings.cancel', None): ('studio_appointment_cancel', 'cancelled'),
                 ('bookings.correct_contact', None): ('studio_support_change', 'contact_corrected'),
                 ('payments.done', None): ('studio_inbox_refund_verified', 'refund_verified'),
                 ('payments.done', 0): ('studio_inbox_resource_reviewed', 'resource_reviewed')}
        self.wake.publish.side_effect = RuntimeError('ring failed')
        for (action, form), (name, success) in cases.items():
            body = None if form is None else FORMS[action][form]
            with self.subTest(action=action, name=name):
                self.wake.publish.reset_mock()
                self.company.answers[name] = {'code': success}
                self.assertEqual(self.run_action(action, body), (200, {'code': success}))
                self.assertEqual(self.names()[-1], name)
                self.wake.publish.assert_called_once_with()
                self.company.answers[name] = {'code': 'revision_changed'}
                self.wake.publish.reset_mock()
                self.assertEqual(self.run_action(action, body), (409, {'code': 'revision_changed'}))
                self.wake.publish.assert_not_called()
        wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=None,
                            provider_ring=None, studio=None, publisher=None, wake=None, release='x', handlers={})
        self.company.answers['studio_appointment_cancel'] = {'code': 'cancelled'}
        self.assertEqual(self.run_action('bookings.cancel', wiring=wiring)[0], 200)

    def test_payment_cases_are_passed_as_payment_items(self):
        self.company.answers['studio_inbox_refund_verified'] = {'code': 'refund_verified'}
        self.run_action('payments.done')
        values = self.company.calls[-1][1]
        self.assertEqual(values[3:], (values[3], 'payment:' + CLAIM, 0, 'Refund made, seen at Razorpay'))
        self.assertEqual(str(values[3]), OP)

    def test_a_contact_correction_without_a_payment_id_needs_a_booking_paid_directly(self):
        body = {key: value for key, value in BODIES['bookings.correct_contact'].items() if key != 'verified_payment_id'}
        self.company.answers['studio_booking_lookup'] = {'code': 'ok', 'payment_method': 'online'}
        self.refused('invalid_request', 422, 'bookings.correct_contact', body)
        self.company.answers['studio_booking_lookup'] = {'code': 'booking_unavailable'}
        self.refused('invalid_request', 422, 'bookings.correct_contact', body)
        self.assertNotIn('studio_support_change', self.names())
        # A booking made at the clinic by version 2 is paid outside the website too (the engine's `paid_outside`).
        self.company.answers['studio_booking_lookup'] = {'code': 'ok', 'payment_method': 'at_clinic'}
        self.company.answers['studio_support_change'] = {'code': 'contact_corrected'}
        self.assertEqual(self.run_action('bookings.correct_contact', body)[0], 200)
        self.company.answers['studio_booking_lookup'] = {'code': 'ok', 'payment_method': 'direct'}
        self.assertEqual(self.run_action('bookings.correct_contact', body)[0], 200)
        values = self.company.calls[-1][1]
        self.assertEqual(values[6:], ('contact_correction', 'Corrected from the room', None, 'visitor@example.com',
                                      '+919800000002'))
        no_email = body | {'email': None}
        self.run_action('bookings.correct_contact', no_email)
        self.assertIsNone(self.company.calls[-1][1][9])

    def test_engine_session_refusals_end_the_lease(self):
        self.company.answers['studio_calendar_month'] = {'code': 'access_unavailable'}
        self.refused('lease_ended', 409, 'bookings.range', FORMS['bookings.range'][2])
        self.company.answers['studio_appointment_detail'] = {'code': 'access_unavailable'}
        self.refused('lease_ended', 409, 'bookings.detail')

    def test_engine_refusals_keep_their_meaning(self):
        """The engine's coded refusals of part A pass through as exactly their code."""
        # Chunk 04 (081, B6): a public closure the read's limit refuses answers `read_too_large` (422).
        cases = {('bookings.close_time', None): ('studio_calendar_close_resource', {'invalid_closure': 422,
                                                 'invalid_resource': 422, 'time_already_reserved': 409,
                                                 'read_too_large': 422}),
                 ('bookings.open_time', None): ('studio_calendar_reopen', {'closure_not_found': 409}),
                 ('bookings.cancel', None): ('studio_appointment_cancel', {'cancel_not_started': 409,
                                             'appointment_unavailable': 409}),
                 ('bookings.move', None): ('studio_appointment_reschedule', {'late_reschedule_used': 409,
                                           'original_time_review_required': 409, 'time_unavailable': 409}),
                 # Chunk 04 (078, A2, RD-89): `direct_limit_reached` is no longer an engine answer (below).
                 ('bookings.correct_contact', None): ('studio_support_change', {'support_verification_unavailable': 409,
                                                      'support_wait': 409}),
                 ('payments.done', None): ('studio_inbox_refund_verified', {'item_unavailable': 409,
                                           'refund_not_verified': 409}),
                 ('payments.done', 0): ('studio_inbox_resource_reviewed', {'resource_not_verified': 409}),
                 ('connections.finish', None): ('finish_resource_consent', {'consent_unavailable': 409,
                                                'consent_changed': 409})}
        for (action, form), (name, codes) in cases.items():
            for code, status in codes.items():
                with self.subTest(action=action, code=code):
                    self.company.answers[name] = {'code': code}
                    self.assertEqual(self.run_action(action, None if form is None else FORMS[action][form]),
                                     (status, {'code': code}))
        # Chunk 04 (078, A2, RD-89): the per-number limit is gone, so its old code is an answer nobody foresaw.
        self.company.answers['studio_support_change'] = {'code': 'direct_limit_reached'}
        self.refused('plug_unavailable', 503, 'bookings.correct_contact')


class Website(Handlers):
    def test_hello_answers_the_website_s_facts_without_a_session(self):
        self.company.answers['plug_hello_facts'] = {'format': 3, 'provider_word': {'en': 'Advisor'},
                                                    'booking_enabled': True}
        status, body = self.run_action('plug.hello', role='client_staff')
        self.assertEqual(status, 200)
        self.assertEqual(body, {'installation_id': configuration.installation()['installation_id'],
                                'release': '2.0.0-rc.1', 'settings_format': 3, 'booking': {'enabled': True},
                                'actions': sorted(CATALOGUE), 'features': ['filled_profile'],
                                'provider_word': {'en': 'Advisor'}, 'contract': 1})
        self.assertEqual(self.company.calls[-1][1], ())
        self.company.answers['plug_hello_facts'] = {'format': 2, 'provider_word': None, 'booking_enabled': False}
        wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=None,
                            provider_ring=None, studio=None, publisher=None, wake=None, release='x',
                            handlers={'plug.hello': actions.hello})
        status, body = self.run_action('plug.hello', wiring=wiring)
        self.assertNotIn('provider_word', body)
        self.assertEqual((body['settings_format'], body['booking'], body['actions'], body['features']),
                         (2, {'enabled': False}, ['plug.hello', 'plug.sign_out'], ['filled_profile']))

    def test_booking_switch_answers_200_when_effective_and_202_while_pending(self):
        self.company.answers['control_command'] = {'progress': 'requested'}
        self.company.answers['control_command_result'] = {'progress': 'effective'}
        self.assertEqual(self.run_action('site.booking')[0], 200)
        self.publisher.assert_called_once_with()
        self.company.answers['control_command_result'] = {'progress': 'requested'}
        self.assertEqual(self.run_action('site.booking'), (202, {'progress': 'requested'}))
        # Every accepted change rings, an effective one too (plan section 6, RD-43, sleep mode; changed behaviour).
        self.assertEqual(self.wake.publish.call_count, 2)

    def test_raised_engine_refusals_pass_through_as_control_errors(self):
        self.company.answers['plug_settings'] = lambda values: (_ for _ in ()).throw(
            ControlError('company_session_required', 401))
        for action in ('fees.read', 'website.read'):
            with self.subTest(action=action), self.assertRaises(ControlError):
                self.run_action(action)
        # The master's connections: only Google not being set up is read as "no Google"; any other refusal stays one.
        self.company.answers['plug_settings'] = {'revision': '4', 'settings': base()}
        self.company.answers['plug_providers'] = {'providers': []}
        self.company.answers['resource_connection_status'] = lambda values: (_ for _ in ()).throw(
            ControlError('company_session_required', 401))
        with self.assertRaises(ControlError) as refused:
            self.run_action('website.read')
        self.assertEqual(refused.exception.code, 'company_session_required')

    def test_a_body_s_own_engine_style_refusal_answers_its_code(self):
        self.company.answers['issue_resource_connect_link'] = None
        self.assertEqual(self.run_action('connections.link'), (409, {'code': 'google_consent_unavailable'}))
        self.company.answers['issue_resource_owner_link'] = None
        self.assertEqual(self.run_action('connections.link', FORMS['connections.link'][0]),
                         (409, {'code': 'existing_obligation_required'}))
        self.assertEqual(self.run_action('connections.finish', {'attempt_id': '00000000-0000-0000-0000-000000000000'}),
                         (422, {'code': 'google_consent_unavailable'}))
        # A rejected session, an unknown request and an unavailable service stay the route's to answer.
        for error in (ControlError('company_session_required', 401), ControlError('invalid_company_request', 422),
                      ControlError()):
            self.company.answers['control_command'] = lambda values, error=error: (_ for _ in ()).throw(error)
            with self.subTest(code=error.code), self.assertRaises(ControlError):
                self.run_action('site.booking')


class Reads(Handlers):
    PEOPLE = {'providers': [{'id': 'asha', 'names': {'en': 'Asha'}, 'status': 'active', 'shown': True,
                             'profile': {'revision': '2', 'updated_at': 'then'}, 'calendar': None},
                            {'id': 'meera', 'names': {'en': 'Meera'}, 'status': 'archived', 'shown': False,
                             'profile': None, 'calendar': None}]}

    def setUp(self):
        super().setUp()
        self.company.answers['plug_providers'] = self.PEOPLE
        self.company.answers['company_provider_profile'] = lambda values: {
            'provider_id': values[1], 'revision': '2', 'profile': PROFILE | {'hours': [{'weekday': 1}]}}
        self.company.answers['plug_settings'] = {'revision': '4', 'quote_version': 'q', 'settings': base()}

    def test_hours_read_answers_each_person_s_hours_with_the_profile_revision(self):
        status, body = self.run_action('hours.read', role='client_owner', grants=['hours.see'])
        self.assertEqual(status, 200)
        self.assertEqual(body, {'providers': [
            {'id': 'asha', 'names': {'en': 'Asha'}, 'status': 'active', 'revision': '2', 'hours': [{'weekday': 1}],
             'contact_hours': []},
            {'id': 'meera', 'names': {'en': 'Meera'}, 'status': 'archived', 'revision': None, 'hours': None,
             'contact_hours': None}]})
        # Only a person with a saved profile is read, through the lease's session.
        self.assertEqual(self.names(), ['plug_providers', 'company_provider_profile'])
        self.assertEqual(self.company.calls[-1][1], (SESSION, 'asha'))

    def test_fees_read_shows_a_client_key_only_the_services_and_fees(self):
        settings = self.run_action('fees.read', role='client_owner', grants=['fees.see'])[1]['settings']
        self.assertEqual(set(settings), {'version', 'timezone', 'languages', 'provider_word', 'offer_word', 'meeting',
                                         'providers', 'services'})
        self.assertEqual(settings['providers'], [{'id': 'asha', 'names': base()['providers'][0]['names'],
                                                  'status': 'active', 'shown': True}])
        self.assertEqual(set(settings['services'][0]),
                         {'id', 'provider_id', 'names', 'enabled', 'duration_minutes', 'pricing'})
        for hidden in ('seller', 'direct_note', 'grid', 'email_budget', 'team_copy', 'cancellation', 'self_service',
                       'notice_minutes', 'site', 'timing'):
            self.assertNotIn(hidden, str(settings))
        self.assertEqual(self.run_action('fees.read')[1]['settings'], base())

    def test_website_read_shows_a_client_key_the_switches_rules_and_contact_lines(self):
        """Security review L5: a website key reads the switches and booking rules, never sellers, payment notes,
        message wording or the connections; the database's `plug_settings` has already cut the client's answer."""
        body = self.run_action('website.read', role='client_owner', grants=['website.see'])[1]
        settings = body['settings']
        self.assertEqual(set(settings), {'version', 'timezone', 'languages', 'provider_word', 'offer_word', 'meeting',
                                         'slot_step_minutes', 'notice_minutes', 'horizon_days', 'buffer_before_minutes',
                                         'buffer_after_minutes', 'location', 'site', 'booking_verification',
                                         'required_contacts', 'messages', 'providers', 'services'})
        self.assertEqual(settings['messages'], {'channels': base()['messages']['channels']})
        self.assertEqual(set(settings['services'][0]), {'id', 'provider_id', 'names'})
        for hidden in ('seller', 'direct_note', 'grid', 'email_budget', 'team_copy', 'cancellation', 'self_service',
                       'duration_minutes', 'pricing'):
            self.assertNotIn(hidden, str(settings))
        self.assertNotIn('offers', settings)  # the offers list (the site switch named `offers` is shown)
        self.assertNotIn('connections', body)
        self.assertEqual(body['contacts'], [
            {'provider': 'asha', 'revision': '2', 'contact': PROFILE['contact'], 'answering_phone': False},
            {'provider': 'meera', 'revision': None, 'contact': None, 'answering_phone': None}])
        self.assertNotIn('resource_connection_status', self.names())

    def test_website_read_gives_the_master_the_whole_document_and_the_connections(self):
        self.company.answers['resource_connection_status'] = [{'resource': 'client_sheet'}, {'resource': 'agency_sheet'}]
        self.company.answers['pending_resource_consents'] = [{'attempt_id': 'a', 'resource': 'agency_sheet'}]
        self.company.answers['plug_sheet_status'] = lambda values: {
            'records': [{'role': role} for role in values[1]], 'total': len(values[1]), 'limited': False}
        body = self.run_action('website.read')[1]
        self.assertEqual(body['settings'], base())
        self.assertIn('agency', str(body['connections']['google']))
        self.assertEqual(body['connections']['records']['total'], 2)
        self.assertEqual(self.company.calls[-1][1], (SESSION, ['client', 'agency']))
        # Without Google set up, the rest of the screen still reads.
        wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=None,
                            provider_ring=None, studio=SimpleNamespace(), publisher=None, wake=None, release='x',
                            handlers={})
        self.assertIsNone(self.run_action('website.read', wiring=wiring)[1]['connections']['google'])
        self.company.answers['plug_settings'] = {'revision': '4', 'settings': None}
        self.assertEqual(self.run_action('website.read', role='client_owner')[1]['settings'], None)

    def test_reads_pass_the_engine_answer_through(self):
        self.assertEqual(self.run_action('fees.read')[1]['revision'], '4')
        self.assertEqual(self.company.calls[-1][1], (SESSION,))
        self.company.answers['studio_booking_lookup'] = {'code': 'ok', 'reference': REFERENCE}
        self.assertEqual(self.run_action('bookings.find', FORMS['bookings.find'][0])[1]['reference'], REFERENCE)


class MemberChecks(Handlers):
    """The saved-document comparison (room map §9.3, `plug_features`) decides, after the lease opens, whether this save
    may make the change for this key; only then is anything saved."""

    def setUp(self):
        super().setUp()
        self.company.answers['company_business_settings'] = {'revision': '4', 'settings': base()}
        self.company.answers['company_save_settings'] = {'revision': '5'}
        self.company.answers['company_provider_profile'] = {'provider_id': 'asha', 'revision': '2', 'profile': PROFILE}
        self.company.answers['save_provider_profile'] = {'saved': True, 'revision': '3'}

    def save(self, action, change, **options):
        document = base()
        change(document)
        return self.run_action(action, BODIES[action] | {'settings': document}, **options)

    def saves(self):
        return [name for name in self.names() if name.startswith(('company_save', 'save_provider'))]

    def test_a_change_inside_the_key_s_features_is_saved(self):
        def longer(document):
            document['services'][0]['duration_minutes'] = 60
        status, body = self.save('fees.save', longer, role='client_owner', grants=pair('fees.change'))
        self.assertEqual((status, body), (200, {'revision': '5'}))
        statement, values, _ = self.company.calls[-1]
        self.assertIn('company_save_settings(', statement)
        self.assertEqual(values[4].obj['services'][0]['duration_minutes'], 60)
        self.assertEqual(self.names()[0], 'company_business_settings')

        def quiet(document):
            document['messages']['channels']['sms'] = False
        self.assertEqual(self.save('website.save', quiet, role='client_owner', grants=pair('website.change')),
                         (200, {'revision': '5'}))

    def test_each_save_changes_only_its_own_members_for_every_role(self):
        def longer(document):
            document['services'][0]['duration_minutes'] = 60

        def quiet(document):
            document['messages']['channels']['sms'] = False
        for role, grants in (('master', None), ('client_owner', EVERY_FEATURE)):
            with self.subTest(role=role):
                self.assertRaises(PlugRefused, self.save, 'website.save', longer, role=role, grants=grants)
                self.assertRaises(PlugRefused, self.save, 'fees.save', quiet, role=role, grants=grants)
                with self.assertRaises(PlugRefused) as refused:
                    self.save('fees.save', lambda d: (longer(d), quiet(d)), role=role, grants=grants)
                self.assertEqual((refused.exception.code, refused.exception.status), ('not_allowed', 403))
        self.assertEqual(self.saves(), [])

    def test_a_member_outside_the_key_s_features_or_the_master_s_own_is_not_allowed(self):
        def longer(document):
            document['services'][0]['duration_minutes'] = 60

        def moved(document):
            document['timezone'] = 'Asia/Dubai'

        def renamed(document):
            document['services'][0]['names']['en'] = 'Renamed'
        self.assertRaises(PlugRefused, self.save, 'fees.save', longer, role='client_owner', grants=pair('website.change'))
        with self.assertRaises(PlugRefused) as refused:
            self.save('website.save', moved, role='client_owner')
        self.assertEqual((refused.exception.code, refused.exception.status), ('not_allowed', 403))
        self.assertRaises(PlugRefused, self.save, 'fees.save', renamed, role='client_owner')
        self.assertEqual(self.save('website.save', moved), (200, {'revision': '5'}))  # the master
        self.assertEqual(self.save('fees.save', renamed), (200, {'revision': '5'}))
        self.assertEqual(len(self.saves()), 2)

    def test_profile_saves_compare_against_the_saved_profile(self):
        hours = PROFILE | {'hours': [{'weekday': 1, 'start': '10:00', 'end': '12:00'}]}
        contact = PROFILE | {'contact': {'phone': {'shown': True, 'value': '+919800000003'}}}
        body = BODIES['hours.save']
        self.assertEqual(self.run_action('hours.save', body | {'profile': hours}, role='client_owner',
                                         grants=pair('hours.change')), (200, {'saved': True, 'revision': '3'}))
        values = self.company.calls[-1][1]
        self.assertEqual((values[3], values[5].obj), ('asha', hours))
        # A contact line is the Website screen's, never the Hours screen's, whatever the key holds.
        self.refused('not_allowed', 403, 'hours.save', body | {'profile': contact}, role='client_owner')
        self.refused('not_allowed', 403, 'hours.save', body | {'profile': contact})
        self.refused('not_allowed', 403, 'website.save', FORMS['website.save'][0] | {'profile': hours})
        self.refused('not_allowed', 403, 'website.save', FORMS['website.save'][0] | {'profile': contact},
                     role='client_owner', grants=pair('hours.change'))
        self.assertEqual(self.run_action('website.save', FORMS['website.save'][0] | {'profile': contact},
                                         role='client_owner', grants=pair('website.change'))[0], 200)
        self.assertEqual(len(self.saves()), 2)

    def test_a_profile_that_leaves_out_its_contact_lines_keeps_the_saved_ones(self):
        # Build map 10 sections 6 and 7.4 (the review's M1): `hours.read` never shows the contact lines, so a key that
        # holds only Hours can save her hours; each line it leaves out is the saved one, a line it sends is compared.
        saved = PROFILE | {'contact': {'phone': {'shown': True, 'value': '+919800000003'}}, 'answering_phone': True}
        self.company.answers['company_provider_profile'] = {'provider_id': 'asha', 'revision': '2', 'profile': saved}
        hours = [{'weekday': 1, 'start': '10:00', 'end': '12:00'}]
        body = BODIES['hours.save']
        for left_out in (('contact', 'answering_phone'), ('contact',), ('answering_phone',)):
            with self.subTest(left_out=left_out):
                sent = {name: value for name, value in saved.items() if name not in left_out} | {'hours': hours}
                self.assertEqual(self.run_action('hours.save', body | {'profile': sent}, role='client_owner',
                                                 grants=pair('hours.change')), (200, {'saved': True, 'revision': '3'}))
                self.assertEqual(self.company.calls[-1][1][5].obj, saved | {'hours': hours})
        # A line that is sent and differs is the Website screen's change, refused for an Hours save.
        for changed in ({'answering_phone': False}, {'contact': PROFILE['contact']}):
            with self.subTest(changed=changed):
                sent = {'hours': hours, 'contact_hours': []} | changed
                self.refused('not_allowed', 403, 'hours.save', body | {'profile': sent}, role='client_owner',
                             grants=pair('hours.change'))
        self.assertEqual(len(self.saves()), 3)

    def test_the_website_screen_saves_contact_lines_without_the_hours(self):
        # 083 (RD-121, plug feature `filled_profile`): `website.save`'s profile part keeps the saved `hours` and
        # `contact_hours` it leaves out, so a key that may change the Website screen but does not see Hours saves her
        # contact lines alone; the whole profile reaches the engine.
        hours = [{'weekday': 1, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 5, 'extra_starts': ['11:30']}]
        saved = PROFILE | {'hours': hours, 'contact_hours': [{'weekday': 1, 'start': '09:00', 'end': '18:00'}]}
        self.company.answers['company_provider_profile'] = {'provider_id': 'asha', 'revision': '2', 'profile': saved}
        body = FORMS['website.save'][0]
        lines = {'contact': {'phone': {'shown': True, 'value': '+919800000004'}}, 'answering_phone': True}
        for sent in (lines, {'answering_phone': True}, lines | {'hours': hours},
                     lines | {'contact_hours': saved['contact_hours']}):
            with self.subTest(sent=sorted(sent)):
                self.assertEqual(self.run_action('website.save', body | {'profile': sent}, role='client_owner',
                                                 grants=pair('website.change'))[0], 200)
                self.assertEqual(self.company.calls[-1][1][5].obj, saved | sent)
        # Hours that are sent and differ are the Hours screen's change, refused for a Website save, the master's too.
        for role, grants in (('client_owner', pair('website.change')), ('master', None)):
            with self.subTest(role=role):
                self.refused('not_allowed', 403, 'website.save', body | {'profile': lines | {'hours': []}}, role=role,
                             grants=grants)
        # And an Hours save that leaves her hours out changes nothing it does not own.
        self.assertEqual(self.run_action('hours.save', BODIES['hours.save'] | {'profile': {'contact_hours': []}},
                                         role='client_owner', grants=pair('hours.change'))[0], 200)
        self.assertEqual(self.company.calls[-1][1][5].obj, saved | {'contact_hours': []})
        self.assertEqual(len(self.saves()), 5)

    def test_a_first_profile_is_saved_as_sent(self):
        # Nobody's profile is saved yet: nothing to keep, so nothing is filled in; a first profile is the master's
        # Website save (`plug_features.profile_changes`).
        self.company.answers['company_provider_profile'] = {'provider_id': 'asha', 'revision': '2', 'profile': None}
        sent = {'hours': [], 'contact_hours': []}
        self.refused('not_allowed', 403, 'hours.save', BODIES['hours.save'] | {'profile': sent}, role='client_owner')
        self.refused('not_allowed', 403, 'hours.save', BODIES['hours.save'] | {'profile': sent})
        self.assertEqual(self.run_action('website.save', FORMS['website.save'][0] | {'profile': sent})[0], 200)
        self.assertEqual(self.company.calls[-1][1][5].obj, sent)

    def test_a_document_whose_read_is_certainly_too_large_is_never_saved(self):
        # 069 (build map 10 section 7.1, request M-4): refused before the comparison and the save, 422 read_too_large.
        for action, role in (('fees.save', 'client_owner'), ('website.save', 'master')):
            with self.subTest(action=action), patch.object(read_budget, 'lower_bound', return_value=read_budget.LIMIT + 1):
                self.assertEqual(self.run_action(action, role=role), (422, {'code': 'read_too_large'}))
        self.assertEqual(self.saves(), [])
        with patch.object(read_budget, 'lower_bound', return_value=read_budget.LIMIT):
            self.assertEqual(self.run_action('website.save'), (200, {'revision': '5'}))

    def test_a_document_the_reader_refuses_is_never_saved(self):
        with self.assertRaises(ControlError) as refused:
            self.run_action('website.save', BODIES['website.save'] | {'settings': {'version': 3}})
        self.assertEqual(refused.exception.code, 'invalid_company_request')
        self.assertEqual(self.saves(), [])

    def test_the_comparison_is_bound_to_the_revision_the_save_names(self):
        """Security review M3: a save naming a revision other than the saved one is refused before any comparison."""
        def longer(document):
            document['services'][0]['duration_minutes'] = 60
        for revision in ('3', '5'):
            with self.subTest(revision=revision):
                for action in ('fees.save', 'website.save'):
                    self.assertEqual(self.run_action(action, BODIES[action] | {'revision': revision},
                                                     role='client_owner'), (409, {'code': 'company_state_changed'}))
                for action, body in (('hours.save', BODIES['hours.save']), ('website.save', FORMS['website.save'][0])):
                    self.assertEqual(self.run_action(action, body | {'revision': revision}, role='client_owner'),
                                     (409, {'code': 'company_state_changed'}))
        self.assertEqual(self.saves(), [])
        self.assertEqual(self.save('fees.save', longer, role='client_owner', grants=pair('fees.change'))[0], 200)

    def test_a_client_saves_what_it_was_shown_and_the_saved_document_fills_in_the_rest(self):
        shown = settings_projection(base(), frozenset({'fees.see'}))
        self.assertNotIn('seller', str(shown))
        shown['services'][0]['duration_minutes'] = 60
        status, _ = self.run_action('fees.save', BODIES['fees.save'] | {'settings': shown}, role='client_owner',
                                    grants=pair('fees.change'))
        self.assertEqual(status, 200)
        written = self.company.calls[-1][1][4].obj
        expected = base()
        expected['services'][0]['duration_minutes'] = 60
        self.assertEqual(written, expected)
        # A hidden member sent anyway is taken from the saved document, never from the request.
        sneaky = deepcopy(shown)
        sneaky['providers'][0]['seller'] = {'legal_name': {'hi': 'x', 'en': 'x'}}
        self.run_action('fees.save', BODIES['fees.save'] | {'settings': sneaky}, role='client_owner',
                        grants=pair('fees.change'))
        self.assertEqual(self.company.calls[-1][1][4].obj['providers'][0]['seller'], base()['providers'][0]['seller'])
        # Leaving a provider out removes her: a change only the master may make.
        self.refused('not_allowed', 403, 'fees.save', BODIES['fees.save'] | {'settings': shown | {'providers': []}},
                     role='client_owner', grants=pair('fees.change'))


class AskedBy(Handlers):
    """`bookings.cancel`'s `asked_by` (071; build map 10 section 7.3; contract section 15.2): the master's only, one of
    four words, passed to the engine's eighth argument; never answered (RD-49)."""

    def setUp(self):
        super().setUp()
        self.company.answers['studio_appointment_cancel'] = {'code': 'cancelled', 'revision': 3,
                                                             'policy_guidance': 'staff_decision', 'did_not_take_place': False}
        self.store.answers['studio_appointment_cancel'] = self.company.answers['studio_appointment_cancel']

    def test_the_master_s_word_reaches_the_engine_as_its_eighth_value(self):
        for word in ('visitor', 'client', 'provider', 'support'):
            with self.subTest(word=word):
                status, answer = self.run_action('bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': word})
                self.assertEqual((status, answer), (200, self.company.answers['studio_appointment_cancel']))
                statement, values, _ = self.company.calls[-1]
                self.assertEqual((statement.count('%s'), values[3:]),
                                 (8, (UUID(OP), UUID(CLAIM), 2, 'Cancelled from the room', word)))

    def test_without_it_or_with_null_the_call_is_the_seven_value_one(self):
        for body in (BODIES['bookings.cancel'], BODIES['bookings.cancel'] | {'asked_by': None}):
            for role in ('master', 'client_owner'):
                with self.subTest(body=body, role=role):
                    self.assertEqual(self.run_action('bookings.cancel', body, role=role)[0], 200)
                    self.assertEqual(self.company.calls[-1][0].count('%s'), 7)
        self.assertEqual(self.run_action('bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': None},
                                         role='client_staff')[0], 200)
        self.assertEqual(self.store.calls[-1], ('studio_appointment_cancel', (SESSION, 'provider', STUDIO, UUID(OP), UUID(CLAIM), 2,
                                                                              'Cancelled from the room')))

    def test_a_client_role_that_sends_it_is_not_allowed_before_any_call(self):
        for role in ('client_owner', 'client_staff'):
            for word in ('visitor', 'unknown'):
                with self.subTest(role=role, word=word):
                    self.refused('not_allowed', 403, 'bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': word},
                                 role=role)
        self.assertEqual((self.company.calls, self.store.calls), ([], []))

    def test_an_unknown_word_is_an_input_refusal_and_a_wrong_kind_a_plug_refusal(self):
        for word in ('', 'Visitor', 'agent', 'visitor '):
            with self.subTest(word=word):
                self.refused('invalid_request', 422, 'bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': word})
        for value in (1, True, ['visitor'], {'who': 'visitor'}):
            with self.subTest(value=value):
                self.refused('plug_refused', 401, 'bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': value})
        self.assertEqual(self.company.calls, [])

    def test_the_database_s_own_refusal_answers_as_python_s(self):
        # Both layers (contract section 15.2): were the role check passed, the engine's `not_allowed` is still a 403.
        self.company.answers['studio_appointment_cancel'] = {'code': 'not_allowed'}
        self.refused('not_allowed', 403, 'bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': 'client'})
        self.wake.assert_not_called()

    def test_the_engine_s_refusals_keep_their_meaning(self):
        for code, status in (('request_conflict', 409), ('cancel_not_started', 409), ('invalid_change', 422)):
            with self.subTest(code=code):
                self.company.answers['studio_appointment_cancel'] = {'code': code}
                self.assertEqual(self.run_action('bookings.cancel', BODIES['bookings.cancel'] | {'asked_by': 'client'}),
                                 (status, {'code': code}))


class ClientFilters(Handlers):
    def test_every_client_action_naming_the_agency_copy_is_refused_before_any_call(self):
        cases = [('connections.link', {'resource': 'agency_sheet'}),
                 ('connections.link', {'resource': 'agency_sheet', 'reference': REFERENCE})]
        for action, change in cases:
            with self.subTest(action=action, change=change):
                self.refused('not_allowed', 403, action, BODIES[action] | change, role='client_owner')
        self.assertEqual(self.company.calls, [])

    def test_payment_observations_only_with_payments_see(self):
        body = FORMS['bookings.find'][0]
        self.company.answers['studio_booking_lookup'] = {'code': 'ok', 'payments': [{'payment_id': 'pay_1'}]}
        self.assertEqual(self.run_action('bookings.find', body, role='client_owner', grants=['bookings.see'])[1]['payments'],
                         [])
        both = ['bookings.see', 'payments.see']
        self.assertEqual(len(self.run_action('bookings.find', body, role='client_owner', grants=both)[1]['payments']), 1)
        self.assertEqual(len(self.run_action('bookings.find', body)[1]['payments']), 1)
        self.company.answers['studio_booking_lookup'] = {'code': 'booking_unavailable'}
        self.assertEqual(self.run_action('bookings.find', body, role='client_owner', grants=['bookings.see']),
                         (409, {'code': 'booking_unavailable'}))

    def test_no_booking_answer_says_who_changed_it_for_any_role(self):
        """RD-49: the history (who moved or cancelled, and why) is left out for everyone, the master included."""
        history = [{'by': 'visitor', 'reason': None}, {'by': 'team', 'reason': 'Team note'}, {'by': 'you', 'reason': 'Mine'}]
        for action, name, body in (('bookings.detail', 'studio_appointment_detail', None),
                                   ('bookings.find', 'studio_booking_by_number', None),
                                   ('bookings.find', 'studio_booking_lookup', FORMS['bookings.find'][0])):
            self.company.answers[name] = {'code': 'ok', 'state': 'confirmed', 'history': history}
            self.store.answers[name] = {'code': 'ok', 'state': 'confirmed', 'history': history}
            for role in ('master', 'client_owner', 'client_staff'):
                if role == 'client_staff' and body is not None:
                    continue
                with self.subTest(action=action, name=name, role=role):
                    answer = self.run_action(action, body, role=role)[1]
                    self.assertEqual(answer, {'code': 'ok', 'state': 'confirmed'})


class Connections(Handlers):
    STOPPED = {'providers': [{'id': 'sudha', 'status': 'active',
                              'calendar': {'resource': 'calendar_sudha', 'connected': True, 'reconnect_required': True}}]}

    def setUp(self):
        super().setUp()
        self.company.answers['issue_resource_owner_link'] = {'id': OP, 'expires_at': 'soon'}
        self.company.answers['issue_resource_connect_link'] = {'id': OP, 'expires_at': 'soon'}
        self.company.answers['finish_resource_consent'] = {'code': 'saved', 'resource': 'calendar_sudha'}

    def test_links_and_finish_use_the_lease_s_session_and_csrf(self):
        self.assertIn('#link=', self.run_action('connections.link', FORMS['connections.link'][0])[1]['owner_link'])
        self.assertEqual(self.company.calls[-1][1][:2], (SESSION, CSRF))
        self.assertIn('#connect=', self.run_action('connections.link')[1]['connect_link'])
        self.assertEqual(self.company.calls[-1][1][:2], (SESSION, CSRF))
        self.assertIn('#connect=', self.run_action('connections.link', BODIES['connections.link'] | {'reference': None})[1]
                      ['connect_link'])
        self.assertEqual(self.run_action('connections.finish'), (200, {'code': 'saved', 'resource': 'calendar_sudha'}))
        self.assertEqual(self.company.calls[-1][1][:3], ('company', SESSION, CSRF))

    def test_a_client_owner_approves_only_its_one_person_s_stopped_calendar(self):
        """Room map §9.6 rule 3 (RD-61), the handler's check with the providers the engine reads."""
        self.company.answers['plug_providers'] = self.STOPPED
        for body in (BODIES['connections.link'], FORMS['connections.link'][0]):
            with self.subTest(form=sorted(body)):
                self.assertEqual(self.run_action('connections.link', body, role='client_owner',
                                                 grants=pair('bookings.change'))[0], 200)
        refusals = {
            'two people': {'providers': self.STOPPED['providers'] + [{'id': 'meera', 'status': 'active', 'calendar': None}]},
            'still working': {'providers': [self.STOPPED['providers'][0] | {'calendar': {
                'resource': 'calendar_sudha', 'connected': True, 'reconnect_required': False}}]},
            'no calendar': {'providers': [{'id': 'sudha', 'status': 'active', 'calendar': None}]},
            'another resource': {'providers': [self.STOPPED['providers'][0] | {'calendar': {
                'resource': 'calendar_other', 'connected': False, 'reconnect_required': True}}]},
            'nobody active': {'providers': [self.STOPPED['providers'][0] | {'status': 'archived'}]},
        }
        for label, people in refusals.items():
            self.company.answers['plug_providers'] = people
            with self.subTest(label):
                before = len(self.company.calls)
                self.refused('not_allowed', 403, 'connections.link', role='client_owner', grants=pair('bookings.change'))
                self.assertEqual([call[0].split('appointment_system.')[1].split('(')[0]
                                  for call in self.company.calls[before:]], ['plug_providers'])
        # One archived person beside the active one still leaves exactly one.
        self.company.answers['plug_providers'] = {'providers': self.STOPPED['providers'] + [
            {'id': 'meera', 'status': 'archived', 'calendar': None}]}
        self.assertEqual(self.run_action('connections.link', role='client_owner', grants=pair('bookings.change'))[0], 200)
        # The master is not held by the rule.
        self.company.answers['plug_providers'] = refusals['two people']
        self.assertEqual(self.run_action('connections.link')[0], 200)


class Matrix(Handlers):
    """Every action × every role × with and without its feature (plan §19.3): the catalogue decides who may call
    (`check_allowed`, `plug_routes` step 6), and every allowed call reaches its engine function and answers."""
    ANSWERS = {
        'plug_hello_facts': {'format': 3, 'provider_word': {'en': 'Advisor'}, 'booking_enabled': True},
        'control_command': {'progress': 'effective'}, 'control_command_result': {'progress': 'effective'},
        'company_business_settings': {'revision': '4', 'settings': base()}, 'company_save_settings': {'revision': '5'},
        'plug_settings': {'revision': '4', 'settings': base()},
        'plug_providers': Connections.STOPPED, 'company_provider_profile': {'revision': '2', 'profile': PROFILE},
        'save_provider_profile': {'saved': True}, 'studio_calendar_close_resource': {'code': 'closed'},
        'studio_calendar_reopen': {'code': 'reopened'}, 'studio_calendar_list': {'code': 'ok', 'items': []},
        'studio_calendar_range': {'code': 'ok', 'items': []}, 'studio_calendar_month': {'code': 'ok'},
        'studio_appointment_detail': {'code': 'ok'}, 'studio_booking_by_number': {'code': 'ok'},
        'studio_booking_lookup': {'code': 'ok'}, 'studio_appointment_reschedule': {'code': 'rescheduled'},
        'studio_appointment_cancel': {'code': 'cancelled'}, 'studio_support_change': {'code': 'contact_corrected'},
        'studio_inbox_refund_verified': {'code': 'refund_verified'},
        'studio_inbox_resource_reviewed': {'code': 'resource_reviewed'}, 'resource_connection_status': [],
        'pending_resource_consents': [], 'issue_resource_owner_link': {'id': OP}, 'issue_resource_connect_link': {'id': OP},
        'finish_resource_consent': {'code': 'saved'}, 'plug_sheet_status': {'records': [], 'total': 0, 'limited': False}}

    def test_every_action_for_every_role_with_and_without_its_feature(self):
        from appointment_system.plug_catalogue import check_allowed
        self.company.answers.update(self.ANSWERS)
        self.store.answers.update(self.ANSWERS)
        bodies = dict(BODIES)
        bodies['fees.save'] = BODIES['fees.save'] | {'settings': base() | {'services': [
            base()['services'][0] | {'duration_minutes': 60}]}}
        bodies['website.save'] = BODIES['website.save'] | {'settings': base() | {'notice_minutes': 180}}
        ran = 0
        for action, rule in CATALOGUE.items():
            if action not in actions.HANDLERS:
                continue
            for role in ('master', 'client_owner', 'client_staff'):
                # 070 (build map 7.4): a team member's key runs plug_actions_staff's handlers for these (the route lays
                # them over part A's); proven in test_plug_staff_own.Matrix.
                if role == 'client_staff' and action in ('hours.read', 'hours.save', 'bookings.correct_contact',
                                                         'connections.link'):
                    continue
                offers = [None] if role == 'master' else [[], *(pair(feature) for feature in sorted(rule.features))]
                for grants in offers:
                    claims = SimpleNamespace(rol=role, grt=None if grants is None else tuple(grants))
                    allowed = role in rule.roles and (role == 'master' or not rule.features or bool(set(grants) & rule.features))
                    with self.subTest(action=action, role=role, grants=grants):
                        if not allowed:
                            with self.assertRaises(PlugRefused) as refused:
                                check_allowed(rule, claims)
                            self.assertEqual(refused.exception.code, 'not_allowed')
                            continue
                        check_allowed(rule, claims)
                        with patch('appointment_system.settings.provider_profile', side_effect=lambda value: value):
                            status, _ = self.run_action(action, bodies[action], role=role,
                                                        grants=[] if grants is None else grants)
                        self.assertIn(status, (200, 202))
                        ran += 1
        self.assertGreater(ran, 40)

    def test_a_client_role_never_reaches_a_master_only_action(self):
        from appointment_system.plug_catalogue import check_allowed
        for action in ('payments.done', 'connections.finish'):
            for role in ('client_owner', 'client_staff'):
                with self.subTest(action=action, role=role), self.assertRaises(PlugRefused) as refused:
                    check_allowed(CATALOGUE[action], SimpleNamespace(rol=role, grt=tuple(EVERY_FEATURE)))
                self.assertEqual(refused.exception.code, 'not_allowed')


class PublicClosure(Handlers):
    """Chunk 04 B6 (081; build map 11 section 7): a closure's optional public part, passed to the engine as its ninth
    argument only when given (a private closure's call keeps eight); `away` for one person, `closed` with its names for
    every person (`*`); a team member's key reaches only her own `away`."""
    NAMES = {'hi': 'क्रिसमस', 'en': 'Christmas'}

    def body(self, public, resource='asha'):
        return BODIES['bookings.close_time'] | {'resource_id': resource, 'public': public}

    def test_the_public_part_reaches_the_engine_as_its_ninth_argument(self):
        self.company.answers['studio_calendar_close_resource'] = {'code': 'closed', 'claim_ids': [CLAIM], 'active': True}
        for public, resource in (({'kind': 'away'}, 'asha'), ({'kind': 'closed', 'names': self.NAMES}, '*')):
            with self.subTest(public=public):
                self.assertEqual(self.run_action('bookings.close_time', self.body(public, resource))[0], 200)
                statement, values, _ = self.company.calls[-1]
                self.assertEqual((statement.count('%s'), len(values)), (9, 9))
                self.assertEqual(values[8].obj, public)
        for body in (BODIES['bookings.close_time'], self.body(None)):
            with self.subTest(body=body):
                self.run_action('bookings.close_time', body)
                statement, values, _ = self.company.calls[-1]
                self.assertEqual((statement.count('%s'), len(values)), (8, 8))
        # Her own leave through the provider login.
        self.store.answers['studio_calendar_close_resource'] = {'code': 'closed', 'claim_ids': [CLAIM], 'active': True}
        self.assertEqual(self.run_action('bookings.close_time', self.body({'kind': 'away'}), role='client_staff')[0], 200)
        self.assertEqual(self.store.calls[-1][1][8].obj, {'kind': 'away'})
        self.store.answers['studio_calendar_close_resource'] = {'code': 'read_too_large'}
        self.assertEqual(self.run_action('bookings.close_time', self.body({'kind': 'away'}), role='client_staff'),
                         (422, {'code': 'read_too_large'}))

    def test_a_public_part_the_website_cannot_show_is_an_input_refusal(self):
        for public, resource in (({'kind': 'away'}, '*'), ({'kind': 'closed', 'names': self.NAMES}, 'asha'),
                                 ({'kind': 'away', 'names': self.NAMES}, 'asha'), ({'kind': 'closed'}, '*'),
                                 ({'kind': 'leave'}, 'asha'), ({}, 'asha'),
                                 ({'kind': 'closed', 'names': {}}, '*'), ({'kind': 'closed', 'names': 'Christmas'}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'x' * 81}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': ' Christmas'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'Line\none'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 7}}, '*'),
                                 ({'kind': 'closed', 'names': {'fr': 'Noel'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'a', 'hi': 'b', 'hi-Latn': 'c', 'x': 'd'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'Mail us@clinic'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'See www.clinic.example'}}, '*'),
                                 ({'kind': 'closed', 'names': {'en': 'Call 9876543210'}}, '*')):
            with self.subTest(public=public, resource=resource):
                self.company.calls.clear()
                self.refused('invalid_request', 422, 'bookings.close_time', self.body(public, resource))
                self.assertEqual(self.company.calls, [])
        # Not an object at all: a request the room never sends.
        self.refused('plug_refused', 401, 'bookings.close_time', self.body('away'))
        # Hinglish and three languages are words the website can show.
        self.company.answers['studio_calendar_close_resource'] = {'code': 'closed', 'claim_ids': [], 'active': True}
        names = {'en': 'Christmas', 'hi': 'क्रिसमस', 'hi-Latn': 'Christmas ki chhutti'}
        self.assertEqual(self.run_action('bookings.close_time', self.body({'kind': 'closed', 'names': names}, '*'))[0], 200)

    def test_a_team_member_s_key_reaches_only_her_own_leave(self):
        for public in ({'kind': 'closed', 'names': self.NAMES}, {'kind': 'leave'}, {}):
            with self.subTest(public=public):
                self.refused('not_allowed', 403, 'bookings.close_time', self.body(public), role='client_staff')
        self.assertEqual(self.store.calls, [])
