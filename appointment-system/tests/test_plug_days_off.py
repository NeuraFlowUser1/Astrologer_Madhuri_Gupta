"""Time off over booked appointments and who may cancel, through the plug's handlers (decisions RD-49, RD-50, RD-60;
build map 09 §3), on a real database, all invented.

The handlers of `plug_actions` run on a checked context, as `plug_routes` hands it over after the token, the role,
the features and `plug_open` have passed: the company login (owner scope: the master, or the client owner) and the
provider login (provider scope: client staff) are the test target's own logins, reached exactly as the plug reaches
them (`_staff_call`). The rules and their vectors are `test_sql_days_off`'s: what the engine answers there, the plug
answers here, with its own status.
"""
from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

from appointment_system import plug_actions as actions
from appointment_system.plug_token import PlugRefused
from tools.checks.sql_target import literal
from .test_sql_days_off import (CAN_CANCEL_VECTORS, CANCEL_VECTORS, MOVE_VECTORS, ROLES, DaysOffFixture, cancel_start,
                                 local, minutes_from_now)

# The handlers by their catalogue names (room map section 9.2).
CLOSE = ('bookings.close_time',)
REOPEN = ('bookings.open_time',)
STATUS = {'cancelled': 200, 'rescheduled': 200, 'closed': 200, 'reopened': 200, 'ok': 200,
          'cancel_not_started': 409, 'cancel_too_late': 409, 'appointment_unavailable': 409}


def handler(*names):
    for name in names:
        if name in actions.HANDLERS:
            return actions.HANDLERS[name]
    raise LookupError(names)


def _value(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


class Company:
    """The company login, as `wiring.company`: `call(statement, arguments)` with `%s` placeholders."""

    def __init__(self, db):
        self.db = db

    def call(self, statement, arguments=()):
        parts = statement.split('%s')
        text = parts[0] + ''.join(literal(_value(value)) + rest for value, rest in zip(arguments, parts[1:]))
        return self.db.value(text + ';', role='abs_company')


class Portal:
    """The provider login's store, as `wiring.portal_store`: one method per staff function."""

    def __init__(self, db):
        self.db = db

    def __getattr__(self, name):
        if not name.startswith('studio_'):
            raise AttributeError(name)

        def method(*values):
            return self.db.value('SELECT appointment_system.' + name + '(' + ','.join(literal(_value(value)) for value in values)
                                 + ');', role='abs_provider')
        return method


class PlugDaysOff(DaysOffFixture):
    def run_action(self, role, names, body):
        session, csrf, client, place = self.holders[role]
        ctx = SimpleNamespace(
            body=body, claims=SimpleNamespace(rol=role), scope='provider' if role == 'client_staff' else 'owner',
            session=session, csrf=csrf, client=client, place=place, features=None if role == 'master' else frozenset(),
            wiring=SimpleNamespace(company=Company(self.db), portal_store=Portal(self.db), wake=None))
        return handler(*names)(ctx)

    def cancel_body(self, booking, operation=None):
        return {'operation_id': operation or str(uuid4()), 'claim_id': booking['claim'], 'expected_revision': 1,
                'reason': 'Cancelled from the room'}

    def test_who_may_cancel(self):
        for role, when, mode, code in CANCEL_VECTORS:
            with self.subTest(role=role, when=when, mode=mode):
                self.mode(mode)
                booking = self.book('asha', cancel_start(when))
                try:
                    status, answer = self.run_action(role, ('bookings.cancel',), self.cancel_body(booking))
                    self.assertEqual((status, answer['code']), (STATUS[code], code))
                    if code == 'cancelled':
                        self.assertIs(answer['did_not_take_place'], when != 'before')
                    else:
                        self.assertEqual(answer, {'code': code})
                finally:
                    self.forget(booking['booking'])

    def test_the_detail_offers_a_cancel_only_when_the_cancel_works(self):
        # The re-check's N2 (the team's rule 10.11): the plug passes the engine's `can_cancel` on, 29 and 31 days after.
        for role, days, offered, code in CAN_CANCEL_VECTORS:
            with self.subTest(role=role, days=days):
                booking = self.book('asha', minutes_from_now(-days * 24 * 60))
                try:
                    status, detail = self.run_action(role, ('bookings.detail',), {'claim_id': booking['claim']})
                    self.assertEqual((status, detail['can_cancel']), (200, offered))
                    status, answer = self.run_action(role, ('bookings.cancel',), self.cancel_body(booking))
                    self.assertEqual((status, answer['code']), (STATUS[code], code))
                finally:
                    self.forget(booking['booking'])

    def test_who_may_move(self):
        for role, when, mode, code in MOVE_VECTORS:
            with self.subTest(role=role, when=when, mode=mode):
                self.mode(mode)
                booking = self.book('asha', local(3, '10:00') if when == 'before' else minutes_from_now(-30))
                try:
                    status, answer = self.run_action(role, ('bookings.move',), self.cancel_body(booking) | {
                        'starts_at': local(5, '11:00'), 'reason': 'Moved from the room'})
                    self.assertEqual((status, answer['code']), (STATUS[code], code))
                    if code == 'rescheduled':
                        self.assertIs(answer['old_time_closed'], False)
                finally:
                    self.forget(booking['booking'])

    def test_closing_over_a_booking_answers_it_and_moving_it_closes_its_time(self):
        booking = self.book('asha', local(3, '10:00'), name='Farhan Siddiqui', phone='+919800000011')
        for role in ROLES:
            with self.subTest(role=role):
                status, closed = self.run_action(role, CLOSE, {
                    'operation_id': str(uuid4()), 'resource_id': 'asha', 'starts_at': local(3, '09:00'),
                    'ends_at': local(3, '13:00'), 'reason': 'Closed from the room'})
                self.assertEqual((status, closed['code']), (200, 'closed'))
                self.assertEqual([(item['name'], item['mobile']) for item in closed['booked']],
                                 [('Farhan Siddiqui', '+919800000011')])
                status, reopened = self.run_action(role, REOPEN, {
                    'operation_id': str(uuid4()), 'claim_id': closed['claim_ids'][0], 'reason': 'Reopened from the room'})
                self.assertEqual((status, reopened['code']), (200, 'reopened'))
                self.assertEqual(self.closed('asha'), [])
        self.run_action('client_owner', CLOSE, {
            'operation_id': str(uuid4()), 'resource_id': 'asha', 'starts_at': local(3, '09:00'),
            'ends_at': local(3, '13:00'), 'reason': 'Closed from the room'})
        status, moved = self.run_action('client_staff', ('bookings.move',), self.cancel_body(booking) | {
            'starts_at': local(4, '10:30'), 'reason': 'Moved from the room'})
        self.assertEqual((status, moved['code'], moved['old_time_closed']), (200, 'rescheduled', True))

    def test_client_staff_never_close_every_provider(self):
        with self.assertRaises(PlugRefused) as refused:
            self.run_action('client_staff', CLOSE, {
                'operation_id': str(uuid4()), 'resource_id': '*', 'starts_at': local(3, '09:00'),
                'ends_at': local(3, '13:00'), 'reason': 'Closed from the room'})
        self.assertEqual((refused.exception.code, refused.exception.status), ('not_allowed', 403))
        self.assertEqual(self.closed('asha'), [])

    def test_the_master_s_asked_by_is_stored_and_never_answered(self):
        # 071 (build map 10 section 7.3; RD-49) through the plug's handler and the real engine.
        booking, operation = self.book('asha', local(3, '10:00')), str(uuid4())
        body = self.cancel_body(booking, operation) | {'asked_by': 'visitor'}
        status, answer = self.run_action('master', ('bookings.cancel',), body)
        self.assertEqual((status, answer), (200, {'code': 'cancelled', 'revision': 2, 'policy_guidance': 'no_payment_received',
                                                  'did_not_take_place': False}))
        self.assertEqual(self.db.scalar('SELECT asked_by FROM appointment_system.staff_appointment_actions WHERE operation_id='
                                        + literal(operation) + ';'), 'visitor')
        self.assertEqual(self.run_action('master', ('bookings.cancel',), body), (status, answer))
        self.assertEqual(self.run_action('master', ('bookings.cancel',), body | {'asked_by': 'client'}),
                         (409, {'code': 'request_conflict'}))
        for role in ROLES:
            with self.subTest(role=role):
                status, detail = self.run_action(role, ('bookings.detail',), {'claim_id': booking['claim']})
                self.assertEqual((status, detail['state']), (200, 'cancelled'))
                self.assertNotIn('asked_by', str(detail))

    def test_a_client_role_s_or_an_unknown_asked_by_is_refused_and_nothing_is_written(self):
        booking = self.book('asha', minutes_from_now(-90))
        for role, word, refusal in (('client_owner', 'visitor', ('not_allowed', 403)),
                                    ('client_staff', 'support', ('not_allowed', 403)),
                                    ('master', 'someone', ('invalid_request', 422))):
            with self.subTest(role=role, word=word):
                with self.assertRaises(PlugRefused) as refused:
                    self.run_action(role, ('bookings.cancel',), self.cancel_body(booking) | {'asked_by': word})
                self.assertEqual((refused.exception.code, refused.exception.status), refusal)
        self.assertEqual((self.row(booking)['state'], self.row(booking)['revision']), ('confirmed', 1))
        # Without it each role cancels as before (RD-50): "Didn't take place", with nothing recorded about who asked.
        status, answer = self.run_action('client_staff', ('bookings.cancel',), self.cancel_body(booking))
        self.assertEqual((status, answer['did_not_take_place']), (200, True))
        self.assertIsNone(self.db.scalar('SELECT asked_by FROM appointment_system.staff_appointment_actions WHERE booking_id='
                                         + literal(booking['booking']) + ';') or None)

    def test_the_detail_carries_no_history_for_any_role(self):
        booking = self.book('asha', local(3, '10:00'))
        self.run_action('master', ('bookings.move',), self.cancel_body(booking) | {
            'starts_at': local(4, '10:00'), 'reason': 'Moved from the room'})
        for role in ROLES:
            with self.subTest(role=role):
                status, detail = self.run_action(role, ('bookings.detail',), {'claim_id': booking['claim']})
                self.assertEqual((status, detail['code']), (200, 'ok'))
                self.assertNotIn('history', detail)
                self.assertIs(detail['can_cancel'], role == 'master')
