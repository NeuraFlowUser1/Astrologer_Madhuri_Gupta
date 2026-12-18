"""The staff handlers of 070 (`plug_actions_staff.py`; contract `docs/room-plug.md` §8, §15.4; build map §7.4) on a
checked context, with no database: the provider login and the company login are recorders. A team member's key in its
own provider scope runs its own path through the provider login only (the staff invariant, §6); every other key runs the
handler beneath unchanged. The SQL behaviour of the same calls is proven in `test_sql_staff_own.py`."""
from inspect import getclosurevars
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from appointment_system import configuration, plug_actions as part_a, plug_actions_b as part_b
from appointment_system import plug_actions_staff as staff
from appointment_system.plug_catalogue import CATALOGUE, FEATURES, PAIRS, effective, scope_for
from appointment_system.plug_filters import payments_only_with_payments
from appointment_system.plug_routes import PlugContext, PlugWiring, handlers_from_lanes
from appointment_system.plug_token import PlugRefused
from appointment_system.serialization import fingerprint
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
EVERY_FEATURE = sorted(FEATURES)
HOURS = [{'weekday': 1, 'start': '10:00', 'end': '12:00'}]
CONTACT = {'phone': {'shown': True, 'value': '+919800000001'}}
SAVED = {'revision': '2', 'hours': [], 'contact_hours': [], 'contact': CONTACT, 'answering_phone': True}
OWN = {'code': 'ok', 'provider': {'id': PROVIDER, 'names': {'en': 'Asha'}, 'status': 'active'}, 'profile': SAVED,
       'calendar': {'resource': 'calendar_' + PROVIDER, 'connected': True, 'reconnect_required': True}}
WHAT = (SESSION, 'provider', STUDIO)

BODIES = {
    'hours.read': {},
    'hours.save': {'operation_id': OP, 'provider': PROVIDER, 'revision': '2', 'reason': 'Hours from the room',
                   'profile': {'hours': HOURS, 'contact_hours': []}},
    'bookings.find': {'name': 'Visitor'},
    'bookings.correct_contact': {'operation_id': OP, 'reference': REFERENCE, 'expected_revision': 1,
                                 'reason': 'Corrected from the room', 'verification_confirmed': True,
                                 'phone': '+919800000002'},
    'connections.link': {'operation_id': OP, 'resource': 'calendar_' + PROVIDER, 'reason': ' Reconnect from the room '},
    'bookings.move': {'operation_id': OP, 'claim_id': CLAIM, 'expected_revision': 2, 'starts_at': STARTS,
                      'reason': 'Moved from the room'},
    'bookings.cancel': {'operation_id': OP, 'claim_id': CLAIM, 'expected_revision': 2, 'reason': 'Cancelled from the room'},
    'bookings.close_time': {'operation_id': OP, 'resource_id': PROVIDER, 'starts_at': STARTS,
                            'ends_at': '2030-01-10T18:00:00+05:30', 'reason': 'Closed from the room'},
    'bookings.open_time': {'operation_id': OP, 'claim_id': CLAIM, 'reason': 'Reopened from the room'},
    'site.retry': {'operation_id': OP, 'item': 'message:' + str(uuid4()), 'expected_revision': 1,
                   'reason': 'Sent again from the room'},
}
# The provider login's success answer for each function a provider-scope handler calls.
ANSWERS = {
    'staff_own_profile': OWN,
    'staff_own_profile_save': {'code': 'saved', 'saved': True, 'provider_id': PROVIDER, 'revision': '3'},
    # As an engine that left the payment facts in would answer (070 leaves both out in provider scope): the handler
    # leaves them out as well (review S7, security review 03 S-2).
    'studio_booking_lookup': {'code': 'ok', 'reference': REFERENCE, 'payment_method': 'direct', 'unresolved_payments': 1,
                              'payments': [{'payment_id': 'pay_Synthetic1'}], 'history': [{'actor': 'x'}]},
    'plug_booking_search': {'code': 'ok', 'items': []},
    'studio_booking_by_number': {'code': 'ok', 'history': []},
    'studio_support_change': {'code': 'contact_corrected', 'revision': 2},
    'staff_resource_connect_link': {'code': 'ok', 'id': OP, 'expires_at': '2030-01-10T10:15:00+00:00'},
    'studio_appointment_reschedule': {'code': 'rescheduled'},
    'studio_appointment_cancel': {'code': 'cancelled'},
    'studio_calendar_close_resource': {'code': 'closed'},
    'studio_calendar_reopen': {'code': 'reopened'},
    'studio_site_retry': {'code': 'retry_queued'},
}


class Store:
    """The provider login's store: answers each named method from `answers`, records every call."""

    def __init__(self):
        self.calls, self.answers = [], dict(ANSWERS)

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)

        def method(*values):
            self.calls.append((name, values))
            answer = self.answers.get(name)
            return answer(values) if callable(answer) else answer
        return method

    def names(self):
        return [name for name, _ in self.calls]


class Fixture(TestCase):
    def setUp(self):
        # Asha's and Meera's calendars declared (the base document's person is Asha).
        bound = patch.object(configuration, '_profile', v3_profile({PROVIDER: 'asha@example.test',
                                                                     'meera': 'meera@example.test'}))
        bound.start()
        self.addCleanup(bound.stop)
        self.company, self.store, self.wake = Database(), Store(), Mock()
        ring = SimpleNamespace(digest=lambda purpose, value: digest(purpose, value.decode()))
        self.studio = SimpleNamespace(resources=SimpleNamespace(resources={}, cipher=SimpleNamespace(ring=ring)),
                                      google=SimpleNamespace(settings=SimpleNamespace(client_id=WEB)))
        self.wiring = PlugWiring(config=None, company_settings=None, company=self.company, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=Mock(), wake=self.wake,
                                 release='2.0.0-rc.1', handlers=handlers_from_lanes())

    def context(self, action, body=None, *, role='client_staff', grants=None, scope='default'):
        rule = CATALOGUE[action]
        grt = None if role == 'master' else tuple(sorted(EVERY_FEATURE if grants is None else grants))
        claims = SimpleNamespace(rol=role, grt=grt, prv=PROVIDER if role == 'client_staff' else None,
                                 sub={'master': MASTER, 'client_owner': OWNER, 'client_staff': STAFF}[role])
        scope = scope_for(rule, role) if scope == 'default' else scope
        provider = scope == 'provider'
        return PlugContext(claims=claims, rule=rule, body=BODIES[action] if body is None else body,
                           features=effective(grt), scope=scope, lease_id=uuid4(), session=SESSION, csrf=CSRF,
                           client='provider' if provider else WEB, place=STUDIO if provider else SUPPORT,
                           settings_format=3, wiring=self.wiring)

    def run_action(self, action, body=None, **options):
        return staff.HANDLERS[action](self.context(action, body, **options))

    def refused(self, code, status, action, body=None, **options):
        with self.assertRaises(PlugRefused) as refusal:
            self.run_action(action, body, **options)
        self.assertEqual((refusal.exception.code, refusal.exception.status), (code, status))

    def answer(self, name, value):
        self.store.answers[name] = value

    def tearDown(self):
        # The staff invariant (contract §6): a team member's key never reaches the company login.
        self.assertEqual(self.company.calls, [])


class Laid(Fixture):
    def test_the_lane_lays_ten_handlers_over_the_two_beneath(self):
        self.assertEqual(set(staff.OWN), {'hours.read', 'hours.save', 'bookings.find', 'bookings.correct_contact',
                                          'connections.link'})
        self.assertEqual(set(staff.HANDLERS), set(staff.OWN) | {'bookings.move', 'bookings.cancel', 'bookings.close_time',
                                                                'bookings.open_time', 'site.retry'})
        self.assertEqual(staff.BENEATH, {**part_a.HANDLERS, **part_b.HANDLERS})
        lanes = handlers_from_lanes()
        for name, handler in staff.HANDLERS.items():
            with self.subTest(action=name):
                self.assertIs(lanes[name], handler)
                captured = getclosurevars(handler).nonlocals
                # Every scope but the provider's runs exactly the handler beneath.
                self.assertIs(captured['beneath'], staff.BENEATH[name])
                if name in staff.OWN:
                    self.assertIs(captured['own'], staff.OWN[name])
                else:
                    self.assertIs(getclosurevars(captured['own']).nonlocals['beneath'], staff.BENEATH[name])
                self.assertEqual(handler.__name__, name.replace('.', '_'))

    def test_an_owner_scope_lease_runs_the_handler_beneath(self):
        class Beneath(Exception):
            pass
        company = Mock()
        company.call.side_effect = Beneath
        self.wiring = PlugWiring(config=None, company_settings=None, company=company, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=Mock(), wake=None,
                                 release='2.0.0-rc.1', handlers={})
        bodies = dict(BODIES, **{'connections.link': dict(BODIES['connections.link'], resource='client_sheet')})
        for name in staff.HANDLERS:
            for role in ('master', 'client_owner'):
                with self.subTest(action=name, role=role):
                    company.call.reset_mock()
                    with self.assertRaises(Beneath):
                        staff.HANDLERS[name](self.context(name, bodies[name], role=role))
                    self.assertEqual(company.call.call_count, 1)
        self.assertEqual(self.store.calls, [])


class HoursRead(Fixture):
    def test_her_own_person_and_hours_never_her_contact_lines(self):
        self.assertEqual(self.run_action('hours.read'), (200, {'providers': [{
            'id': PROVIDER, 'names': {'en': 'Asha'}, 'status': 'active', 'revision': '2', 'hours': [],
            'contact_hours': []}]}))
        self.assertEqual(self.store.calls, [('staff_own_profile', WHAT)])

    def test_no_profile_yet_and_the_lease_s_end(self):
        self.answer('staff_own_profile', OWN | {'profile': None})
        self.assertEqual(self.run_action('hours.read')[1]['providers'][0]['revision'], None)
        self.answer('staff_own_profile', {'code': 'access_unavailable'})
        self.refused('lease_ended', 409, 'hours.read')
        self.answer('staff_own_profile', {'code': 'something_else'})
        self.refused('plug_unavailable', 503, 'hours.read')
        self.answer('staff_own_profile', None)
        self.refused('plug_unavailable', 503, 'hours.read')
        self.refused('plug_refused', 401, 'hours.read', {'extra': 1})


class HoursSave(Fixture):
    def test_her_hours_saved_with_the_contact_lines_left_out(self):
        self.assertEqual(self.run_action('hours.save'), (200, {'saved': True, 'provider_id': PROVIDER, 'revision': '3'}))
        self.assertEqual(self.store.names(), ['staff_own_profile', 'staff_own_profile_save'])
        self.assertEqual(self.store.calls[1][1], WHAT + (UUID(OP), PROVIDER, 2, {'hours': HOURS, 'contact_hours': []},
                                                         'Hours from the room'))

    def test_contact_lines_sent_as_saved_are_no_change(self):
        body = dict(BODIES['hours.save'], profile={'hours': HOURS, 'contact_hours': [], 'contact': CONTACT,
                                                   'answering_phone': True})
        self.assertEqual(self.run_action('hours.save', body)[0], 200)

    def test_a_contact_line_she_changes_is_refused_before_the_save(self):
        for change in ({'contact': {'phone': {'shown': False, 'value': None}}}, {'answering_phone': False}):
            with self.subTest(change=sorted(change)):
                self.store.calls.clear()
                body = dict(BODIES['hours.save'], profile=BODIES['hours.save']['profile'] | change)
                self.refused('not_allowed', 403, 'hours.save', body)
                self.assertEqual(self.store.names(), ['staff_own_profile'])

    def test_her_features_decide_too(self):
        self.refused('not_allowed', 403, 'hours.save', grants=['hours.see'])
        self.assertEqual(self.store.names(), ['staff_own_profile'])

    def test_another_provider_and_bad_values_call_nothing(self):
        for change, code, status in (({'provider': 'meera'}, 'not_allowed', 403),
                                     ({'operation_id': '00000000-0000-0000-0000-000000000000'}, 'invalid_request', 422),
                                     ({'revision': str(2 ** 63)}, 'invalid_request', 422),
                                     ({'profile': [1]}, 'plug_refused', 401),
                                     ({'extra': 1}, 'plug_refused', 401)):
            with self.subTest(change=change):
                self.refused(code, status, 'hours.save', dict(BODIES['hours.save'], **change))
        self.assertEqual(self.store.calls, [])
        # A profile the format reader refuses answers the owner's code.
        self.assertEqual(self.run_action('hours.save', dict(BODIES['hours.save'], profile={'hours': '\x00'})),
                         (422, {'code': 'invalid_provider_profile'}))
        self.assertEqual(self.store.calls, [])

    def test_what_her_saved_profile_says(self):
        self.answer('staff_own_profile', OWN | {'profile': None})
        self.assertEqual(self.run_action('hours.save'), (404, {'code': 'unknown_provider'}))
        self.answer('staff_own_profile', OWN | {'profile': SAVED | {'revision': '5'}})
        self.assertEqual(self.run_action('hours.save'), (409, {'code': 'company_state_changed'}))
        for status in ('draft', 'archived', None):
            with self.subTest(status=status):
                self.answer('staff_own_profile', OWN | {'provider': OWN['provider'] | {'status': status}})
                self.refused('not_allowed', 403, 'hours.save')
        self.answer('staff_own_profile', OWN | {'provider': None})
        self.refused('not_allowed', 403, 'hours.save')
        self.assertNotIn('staff_own_profile_save', self.store.names())

    def test_every_refusal_of_the_save_is_the_owner_s_code(self):
        for code, status in (('company_state_changed', 409), ('invalid_provider_profile', 422),
                             ('provider_incomplete', 422), ('unknown_provider', 404), ('read_too_large', 422)):
            with self.subTest(code=code):
                self.answer('staff_own_profile_save', {'code': code})
                self.assertEqual(self.run_action('hours.save'), (status, {'code': code}))
        self.answer('staff_own_profile_save', {'code': 'not_allowed'})
        self.refused('not_allowed', 403, 'hours.save')
        self.answer('staff_own_profile_save', {'code': 'access_unavailable'})
        self.refused('lease_ended', 409, 'hours.save')
        self.answer('staff_own_profile_save', {'code': 'unknown'})
        self.refused('plug_unavailable', 503, 'hours.save')


class Find(Fixture):
    def test_by_reference_her_own_and_never_payments_or_history(self):
        answer = self.run_action('bookings.find', {'reference': REFERENCE})
        self.assertEqual(answer, (200, {'code': 'ok', 'reference': REFERENCE, 'payment_method': 'direct',
                                        'payments': []}))
        self.assertEqual(self.store.calls, [('studio_booking_lookup', WHAT + (UUID(REFERENCE),))])
        self.answer('studio_booking_lookup', {'code': 'booking_unavailable'})
        self.assertEqual(self.run_action('bookings.find', {'reference': REFERENCE}), (409, {'code': 'booking_unavailable'}))

    def test_the_open_payment_cases_go_with_the_payments(self):
        """Security review 03 S-2: a booking's count of open payment cases reaches only a key with `payments.see` (and the
        master), like its payment observations; an owner key without it gets neither."""
        answer = {'code': 'ok', 'reference': REFERENCE, 'unresolved_payments': 1,
                  'payments': [{'payment_id': 'pay_Synthetic1'}]}
        self.assertEqual(payments_only_with_payments(answer, frozenset({'bookings.see'})),
                         {'code': 'ok', 'reference': REFERENCE, 'payments': []})
        self.assertEqual(payments_only_with_payments({'code': 'ok', 'unresolved_payments': 0}, frozenset()), {'code': 'ok'})
        for features in (None, frozenset({'bookings.see', 'payments.see'})):
            self.assertIs(payments_only_with_payments(answer, features), answer)
        self.assertEqual(answer['unresolved_payments'], 1)

    def test_by_mobile_email_or_name_in_her_scope(self):
        for body, given in (({'name': '  Visitor '}, (None, None, 'Visitor')),
                            ({'mobile': '+919800000002'}, ('+919800000002', None, None)),
                            ({'email': 'visitor@example.test'}, (None, 'visitor@example.test', None))):
            with self.subTest(body=body):
                self.store.calls.clear()
                self.assertEqual(self.run_action('bookings.find', body), (200, {'code': 'ok', 'items': []}))
                self.assertEqual(self.store.calls, [('plug_booking_search', WHAT + given)])
        self.answer('plug_booking_search', {'code': 'invalid_request'})
        self.assertEqual(self.run_action('bookings.find'), (422, {'code': 'invalid_request'}))
        self.refused('invalid_request', 422, 'bookings.find', {'name': 'xy'})

    def test_by_number_as_beneath(self):
        self.assertEqual(self.run_action('bookings.find', {'number': '12345678'}), (200, {'code': 'ok'}))
        self.assertEqual(self.store.calls, [('studio_booking_by_number', WHAT + ('12345678',))])
        self.refused('plug_refused', 401, 'bookings.find', {'number': '1', 'name': 'Visitor'})


# A booking's detail as the engine answers an owner (synthetic): its receipt with the payment facts (the payment
# order's included, MR-39), and what is left of it for a key without `payments.see` (security review 03 S-7).
RECEIPT = {'payment_method': 'online', 'amount_due_paise': 0, 'booking_number': '12345678', 'state': 'confirmed',
           'payment_state': 'needs_attention', 'captured_paise': 60000, 'refunded_paise': 0,
           'payment_checked_at': '2030-01-01T10:00:00+05:30', 'order_state': 'ready',
           'attempted_at': '2030-01-01T09:58:00+05:30', 'provider_order_id': 'order_Synthetic1', 'resolution': 'confirmed',
           'resolved_at': '2030-01-01T10:00:00+05:30', 'paid_at': '2030-01-01T10:00:00+05:30',
           'payment_reference': 'pay_Synthetic1'}
KEPT = {'payment_method': 'online', 'amount_due_paise': 0, 'booking_number': '12345678', 'state': 'confirmed'}
DETAIL = {'code': 'ok', 'claim_id': CLAIM, 'payment_method': 'online', 'receipt': RECEIPT}


class Receipt(Fixture):
    """Security review 03 S-7: `bookings.detail` and `bookings.find` by number answer the receipt's payment facts only to
    the master and a key with `payments.see`; an owner key without it, and a team member's key whatever its features
    say, get the receipt without them, and keep the way of paying."""

    def setUp(self):
        super().setUp()
        # An owner's key runs through the company login: its own recorder (the staff invariant's stays untouched).
        self.owners = Database()
        self.wiring = PlugWiring(config=None, company_settings=None, company=self.owners, portal_store=self.store,
                                 provider_ring=None, studio=self.studio, publisher=Mock(), wake=self.wake,
                                 release='2.0.0-rc.1', handlers=handlers_from_lanes())
        for name in ('studio_appointment_detail', 'studio_booking_by_number'):
            self.owners.answers[name] = DETAIL
            self.answer(name, DETAIL)

    def test_the_receipt_s_payment_facts_only_with_payments_see(self):
        lanes = handlers_from_lanes()
        cases = (('master', None, RECEIPT), ('client_owner', EVERY_FEATURE, RECEIPT),
                 ('client_owner', ['bookings.see'], KEPT), ('client_staff', EVERY_FEATURE, KEPT),
                 ('client_staff', ['bookings.see'], KEPT))
        for action, body in (('bookings.detail', {'claim_id': CLAIM}), ('bookings.find', {'number': '12345678'})):
            for role, grants, receipt in cases:
                with self.subTest(action=action, role=role, grants=grants):
                    self.assertEqual(lanes[action](self.context(action, body, role=role, grants=grants)),
                                     (200, DETAIL | {'receipt': receipt}))
        self.assertEqual(DETAIL['receipt'], RECEIPT)
        self.assertEqual([name for name, _ in self.store.calls], ['studio_appointment_detail'] * 2
                         + ['studio_booking_by_number'] * 2)

    def test_a_refusal_passes_through(self):
        self.answer('studio_appointment_detail', {'code': 'appointment_unavailable'})
        self.assertEqual(handlers_from_lanes()['bookings.detail'](self.context('bookings.detail', {'claim_id': CLAIM})),
                         (409, {'code': 'appointment_unavailable'}))

    def test_the_filter_alone(self):
        for answer in ({'code': 'ok', 'receipt': None}, {'code': 'ok', 'receipt': KEPT}, DETAIL):
            with self.subTest(answer=answer):
                self.assertIs(payments_only_with_payments(answer, frozenset({'bookings.see', 'payments.see'})), answer)
                if answer is not DETAIL:
                    self.assertIs(payments_only_with_payments(answer, frozenset()), answer)
        self.assertEqual(payments_only_with_payments(DETAIL, frozenset()), DETAIL | {'receipt': KEPT})


class Correct(Fixture):
    def test_a_booking_paid_to_her_directly(self):
        self.assertEqual(self.run_action('bookings.correct_contact'), (200, {'code': 'contact_corrected', 'revision': 2}))
        self.assertEqual(self.store.names(), ['staff_own_profile', 'studio_booking_lookup', 'studio_support_change'])
        self.assertEqual(self.store.calls[2][1], WHAT + (UUID(OP), UUID(REFERENCE), 1, 'contact_correction',
                                                         'Corrected from the room', None, None, '+919800000002'))
        self.wake.publish.assert_called_once_with()

    def test_a_booking_paid_online_needs_its_verified_payment(self):
        body = dict(BODIES['bookings.correct_contact'], verified_payment_id='pay_Synthetic1', email='v@example.com')
        self.assertEqual(self.run_action('bookings.correct_contact', body)[0], 200)
        self.assertEqual(self.store.names(), ['staff_own_profile', 'studio_support_change'])
        self.assertEqual(self.store.calls[1][1][-3:], ('pay_Synthetic1', 'v@example.com', '+919800000002'))
        for lookup in ({'code': 'ok', 'payment_method': 'online'}, {'code': 'booking_unavailable'}):
            with self.subTest(lookup=lookup):
                self.store.calls.clear()
                self.answer('studio_booking_lookup', lookup)
                self.refused('invalid_request', 422, 'bookings.correct_contact')
                self.assertNotIn('studio_support_change', self.store.names())

    def test_refusals_and_a_person_not_live(self):
        # Chunk 04 (078, A2, RD-89): `direct_limit_reached` is no longer an engine answer; it answers as nothing foreseen.
        for code in ('support_wait', 'booking_unavailable', 'revision_changed'):
            with self.subTest(code=code):
                self.answer('studio_support_change', {'code': code})
                self.assertEqual(self.run_action('bookings.correct_contact'), (409, {'code': code}))
        self.answer('studio_support_change', {'code': 'direct_limit_reached'})
        self.refused('plug_unavailable', 503, 'bookings.correct_contact')
        self.answer('studio_support_change', {'code': 'not_allowed'})
        self.refused('not_allowed', 403, 'bookings.correct_contact')
        self.answer('studio_support_change', {'code': 'company_state_changed'})
        self.assertEqual(self.run_action('bookings.correct_contact'), (409, {'code': 'company_state_changed'}))
        self.wake.publish.assert_not_called()
        self.answer('staff_own_profile', OWN | {'provider': OWN['provider'] | {'status': 'draft'}})
        self.store.calls.clear()
        self.refused('not_allowed', 403, 'bookings.correct_contact')
        self.assertEqual(self.store.names(), ['staff_own_profile'])

    def test_a_wake_that_fails_keeps_the_answer(self):
        self.wake.publish.side_effect = RuntimeError('queue down')
        self.assertEqual(self.run_action('bookings.correct_contact')[0], 200)


class Link(Fixture):
    def expected(self):
        ring = self.studio.resources.cipher.ring
        secret = ring.digest('google-consent:connect-link', OP.encode())
        access = ring.digest('google-consent:connect-access', secret.encode())
        body = fingerprint({'operation_id': OP, 'resource': 'calendar_' + PROVIDER, 'reason': 'Reconnect from the room'})
        return secret, WHAT + (UUID(OP), 'calendar_' + PROVIDER, 'Reconnect from the room', access, body)

    def test_her_calendar_while_it_needs_approving_again(self):
        secret, given = self.expected()
        self.assertEqual(self.run_action('connections.link'), (200, {
            'id': OP, 'expires_at': '2030-01-10T10:15:00+00:00',
            'connect_link': ORIGIN + '/company/google-repair#connect=' + OP + '.' + secret}))
        self.assertEqual(self.store.calls, [('staff_own_profile', WHAT), ('staff_resource_connect_link', given)])

    def test_never_another_resource_a_booking_or_a_calendar_that_is_well(self):
        for body in (dict(BODIES['connections.link'], resource='calendar_meera'),
                     dict(BODIES['connections.link'], resource='client_sheet'),
                     dict(BODIES['connections.link'], reference=REFERENCE)):
            with self.subTest(body=body):
                self.refused('not_allowed', 403, 'connections.link', body)
        for calendar in (OWN['calendar'] | {'reconnect_required': False}, None,
                         OWN['calendar'] | {'resource': 'calendar_meera'}):
            with self.subTest(calendar=calendar):
                self.answer('staff_own_profile', OWN | {'calendar': calendar})
                self.refused('not_allowed', 403, 'connections.link')
        self.answer('staff_own_profile', OWN | {'provider': OWN['provider'] | {'status': 'archived'}})
        self.refused('not_allowed', 403, 'connections.link')
        self.assertNotIn('staff_resource_connect_link', self.store.names())

    def test_its_inputs_and_the_link_function_s_codes(self):
        self.assertEqual(self.run_action('connections.link', dict(BODIES['connections.link'],
                                                                  operation_id='00000000-0000-0000-0000-000000000000')),
                         (422, {'code': 'google_consent_unavailable'}))
        self.refused('invalid_request', 422, 'connections.link', dict(BODIES['connections.link'], reason='Hi'))
        self.assertNotIn('staff_resource_connect_link', self.store.names())
        for code, status in (('google_consent_unavailable', 409), ('company_state_changed', 409)):
            with self.subTest(code=code):
                self.answer('staff_resource_connect_link', {'code': code})
                self.assertEqual(self.run_action('connections.link'), (status, {'code': code}))
        self.answer('staff_resource_connect_link', {'code': 'not_allowed'})
        self.refused('not_allowed', 403, 'connections.link')
        self.answer('staff_resource_connect_link', {'code': 'access_unavailable'})
        self.refused('lease_ended', 409, 'connections.link')

    def test_no_google_set_up(self):
        self.studio.resources = None
        with self.assertRaises(ControlError) as raised:
            self.run_action('connections.link')
        self.assertEqual((raised.exception.code, raised.exception.status), ('google_resource_setup_required', 503))


class Writes(Fixture):
    def test_every_write_she_had_runs_beneath_once_her_person_is_live(self):
        calls = {'bookings.move': 'studio_appointment_reschedule', 'bookings.cancel': 'studio_appointment_cancel',
                 'bookings.close_time': 'studio_calendar_close_resource', 'bookings.open_time': 'studio_calendar_reopen',
                 'site.retry': 'studio_site_retry'}
        for name, function in calls.items():
            with self.subTest(action=name):
                self.store.calls.clear()
                self.assertEqual(self.run_action(name)[0], 200)
                self.assertEqual(self.store.names(), ['staff_own_profile', function])
        self.answer('staff_own_profile', OWN | {'provider': OWN['provider'] | {'status': 'draft'}})
        for name in sorted(set(staff.HANDLERS) - set(staff.OWN)):
            with self.subTest(action=name, status='draft'):
                self.store.calls.clear()
                self.refused('not_allowed', 403, name)
                self.assertEqual(self.store.names(), ['staff_own_profile'])
        # Reads stay open to her.
        self.store.calls.clear()
        self.assertEqual(self.run_action('hours.read')[0], 200)


class Matrix(Fixture):
    """Every action laid here, for a team member's key with each grant it may hold: an allowed call reaches the provider
    login only and answers; one without its feature never runs (the route checks the catalogue first)."""

    def test_every_staff_action_with_and_without_its_feature(self):
        from appointment_system.plug_catalogue import check_allowed
        bodies = dict(BODIES, **{'bookings.correct_contact': dict(BODIES['bookings.correct_contact'],
                                                                  verified_payment_id='pay_Synthetic1')})
        ran = 0
        for name in sorted(staff.HANDLERS):
            rule = CATALOGUE[name]
            for grants in [[], *(sorted(set([feature]) | {PAIRS[feature]} if feature in PAIRS else {feature})
                                 for feature in sorted(rule.features))]:
                claims = SimpleNamespace(rol='client_staff', grt=tuple(grants))
                with self.subTest(action=name, grants=grants):
                    if not set(grants) & rule.features:
                        with self.assertRaises(PlugRefused):
                            check_allowed(rule, claims)
                        continue
                    check_allowed(rule, claims)
                    self.store.calls.clear()
                    if name == 'site.retry' and 'bookings.change' not in grants:
                        # Room map §9.6 rule 4, beneath: an inquiry's delivery is the owner scope's only.
                        with self.assertRaises(PlugRefused) as refused:
                            staff.HANDLERS[name](self.context(name, dict(bodies[name], item='enquiry-delivery:' +
                                                                         str(uuid4())), grants=grants))
                        self.assertEqual(refused.exception.code, 'not_allowed')
                        continue
                    status, _ = staff.HANDLERS[name](self.context(name, bodies[name], grants=grants))
                    self.assertEqual(status, 200)
                    self.assertTrue(self.store.calls)
                    ran += 1
        self.assertGreaterEqual(ran, len(staff.HANDLERS))
