"""Tests owed by the booking panel register (BP D1, D2, D3, D4, A5's Python half and K7's HTTP half; chunk 03,
lane T2). No database: the store is a stub at the application's own store seam, as `test_application` does.

D1: `/api/availability`'s range form — the form-shape refusals before the limit (no allowance used), the shared
`availability` rate scope, 404/503 parity with the day form, `Cache-Control: no-store`. D2:
`availability.available_range`'s types and its 1–366 bound before the database. D3: every refusal of `panel_facts`
and `booking_facts`. D4 and A5 (lookup): a list row carries `service_id` and `booking_number` both or neither. A5
(launch): `resume_checkout`'s `mode` on format 3 (test, live, a bad saved mode → 503), key order `key_id, order_id,
amount_paise, currency, mode[, email_optional]`; versions 1/2 unchanged. K7: a replay of a refused booking answers 409
`request_rejected` with its own words and nothing else. Every person, number and account is invented.
"""
from datetime import date, datetime, timezone
import unittest
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from appointment_system import appointment_facts as af
from appointment_system import availability
from appointment_system.application import create_application
from appointment_system.checkout import resume_checkout
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.policy import InvalidSelection
from appointment_system.secret_configuration import booking_settings
from appointment_system.service_control import ControlError
from . import test_checkout_v3_routes as routes
from .owed_facts import NUMBER, seller
from .test_application import PublicStore, Reader, environment
from .test_booking_request_v3 import v3

ORIGIN = installation()['origin']
DAY = date(2026, 12, 17)
RANGE = {'settings_version': 3, 'server_now': '2026-12-16T04:00:00Z', 'days': [{'date': '2026-12-17', 'state': 'open'}]}
DAY_ANSWER = {'settings_version': 3, 'server_now': '2026-12-16T04:00:00Z', 'slots': []}


class TimesStore(PublicStore):
    def __init__(self):
        super().__init__()
        self.range_answer, self.day_answer = RANGE, DAY_ANSWER

    @staticmethod
    def _answer(value):
        if isinstance(value, Exception):
            raise value
        return value

    def available_range(self, service_id, start, days, questions=1):
        self.calls.append(('range', service_id, start, days, questions))
        return self._answer(self.range_answer)

    def available_times(self, service_id, day, questions=1):
        self.calls.append(('day', service_id, day, questions))
        return self._answer(self.day_answer)


def client(store, reader=None):
    app = create_application(store, booking_settings(environment()), verified_client_address=lambda request: '127.0.0.1',
                             projection_reader=reader or Reader(True))
    return TestClient(app, base_url=ORIGIN, raise_server_exceptions=False)


class AvailabilityRoute(unittest.TestCase):
    """D1."""

    def setUp(self):
        self.store = TimesStore()
        self.client = client(self.store)

    def get(self, **params):
        return self.client.get('/api/availability', params={'service_id': 'asha-first', **params})

    def limits(self):
        return [call for call in self.store.calls if call[0] == 'limit']

    def test_the_range_form_answers_the_store_s_window_under_the_shared_scope(self):
        response = self.get(**{'from': '2026-12-17', 'days': 21, 'questions': 2})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), RANGE)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(self.store.calls, [('limit', 'availability'), ('range', 'asha-first', DAY, 21, 2)])
        self.assertEqual(self.get(**{'from': '2026-12-17', 'days': 1}).status_code, 200)
        self.assertEqual(self.store.calls[-1], ('range', 'asha-first', DAY, 1, 1))
        # The day form shares the one scope.
        self.assertEqual(self.get(day='2026-12-17').status_code, 200)
        self.assertEqual([call[1] for call in self.limits()], ['availability'] * 3)

    def test_a_request_that_is_neither_exactly_one_form_uses_no_allowance(self):
        for params in ({}, {'day': '2026-12-17', 'from': '2026-12-17', 'days': 3}, {'day': '2026-12-17', 'days': 3},
                       {'day': '2026-12-17', 'from': '2026-12-17'}, {'from': '2026-12-17'}, {'days': 3},
                       {'from': 'tomorrow', 'days': 3}, {'from': '2026-12-17', 'days': 'many'},
                       {'from': '2026-12-17', 'days': '2.5'}, {'from': '2026-12-17T10:30:00', 'days': 3}):
            with self.subTest(params=params):
                response = self.get(**params)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'))
                self.assertEqual(set(response.json()), {'code', 'message'})
        self.assertEqual(self.store.calls, [])

    def test_a_count_outside_one_to_366_is_refused_after_the_limit_and_before_the_store(self):
        for days in (0, -1, 367, 10000):
            with self.subTest(days=days):
                response = self.get(**{'from': '2026-12-17', 'days': days})
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'))
        self.assertEqual(self.store.calls, [('limit', 'availability')] * 4)
        self.assertEqual(self.get(**{'from': '2026-12-17', 'days': 366}).status_code, 200)

    def test_both_forms_answer_every_outcome_alike(self):
        outcomes = {'service unavailable': ({'code': 'service_unavailable', 'detail': 'private'}, 422, 'invalid_request'),
                    'booking switched off': ({'code': 'booking_disabled'}, 503, 'booking_unavailable'),
                    'not an object': (['private'], 503, 'temporarily_unavailable'),
                    'storage unavailable': (StorageUnavailable('private'), 503, 'temporarily_unavailable'),
                    'switched off in the database': (ControlError('booking_disabled', 404), 404, 'booking_disabled'),
                    'activation changed': (ControlError('booking_activation_changed', 409), 409, 'booking_activation_changed')}
        for name, (answer, status, code) in outcomes.items():
            with self.subTest(name=name):
                self.store.range_answer = self.store.day_answer = answer
                ranged = self.get(**{'from': '2026-12-17', 'days': 7})
                daily = self.get(day='2026-12-17')
                self.assertEqual((ranged.status_code, ranged.json()['code']), (status, code))
                self.assertEqual((ranged.status_code, ranged.json()), (daily.status_code, daily.json()))
                self.assertNotIn('private', ranged.text)

    def test_with_the_site_switched_off_neither_form_reaches_the_store(self):
        reader = Reader(False)
        store = TimesStore()
        off = client(store, reader)
        ranged = off.get('/api/availability', params={'service_id': 'asha-first', 'from': '2026-12-17', 'days': 7})
        daily = off.get('/api/availability', params={'service_id': 'asha-first', 'day': '2026-12-17'})
        self.assertEqual(ranged.status_code, 404)
        self.assertEqual((ranged.status_code, ranged.content), (daily.status_code, daily.content))
        self.assertEqual(store.calls, [])


class Store:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def available_range(self, *arguments):
        self.calls.append(arguments)
        return self.answer


class AvailableRange(unittest.TestCase):
    """D2."""

    def test_types_and_bound_are_checked_before_the_database(self):
        store = Store(RANGE)
        self.assertEqual(availability.available_range(store, 'asha-first', DAY, 1), RANGE)
        self.assertEqual(availability.available_range(store, 'asha-first', DAY, 366, 3), RANGE)
        self.assertEqual(store.calls, [('asha-first', DAY, 1, 1), ('asha-first', DAY, 366, 3)])
        store.calls.clear()
        refused = ((datetime(2026, 12, 17, tzinfo=timezone.utc), 7, 1), ('2026-12-17', 7, 1), (None, 7, 1),
                   (DAY, 0, 1), (DAY, 367, 1), (DAY, -3, 1), (DAY, True, 1), (DAY, 7.0, 1), (DAY, '7', 1), (DAY, None, 1),
                   (DAY, 7, True), (DAY, 7, 1.0), (DAY, 7, '1'), (DAY, 7, None))
        for start, days, questions in refused:
            with self.subTest(start=start, days=days, questions=questions):
                with self.assertRaisesRegex(InvalidSelection, 'valid appointment date'):
                    availability.available_range(store, 'asha-first', start, days, questions)
        self.assertEqual(store.calls, [])

    def test_the_answer_is_passed_through_or_refused(self):
        for answer, error in ((None, StorageUnavailable), ([], StorageUnavailable), ('text', StorageUnavailable),
                              ({'code': 'service_unavailable'}, InvalidSelection),
                              ({'code': 'booking_disabled'}, availability.IntakeClosed)):
            with self.subTest(answer=answer), self.assertRaises(error):
                availability.available_range(Store(answer), 'asha-first', DAY, 7)
        other = {'code': 'something_new', 'days': []}
        self.assertIs(availability.available_range(Store(other), 'asha-first', DAY, 7), other)

    def test_the_day_form_keeps_the_same_checks(self):
        class DayStore:
            def __init__(self, answer):
                self.answer, self.calls = answer, []

            def available_times(self, *arguments):
                self.calls.append(arguments)
                return self.answer

        store = DayStore(DAY_ANSWER)
        for day, questions in ((datetime(2026, 12, 17, tzinfo=timezone.utc), 1), ('2026-12-17', 1), (DAY, True), (DAY, '1')):
            with self.subTest(day=day, questions=questions), self.assertRaises(InvalidSelection):
                availability.available_times(store, 'asha-first', day, questions)
        self.assertEqual(store.calls, [])
        self.assertIs(availability.available_times(store, 'asha-first', DAY, 2), DAY_ANSWER)
        for answer, error in ((None, StorageUnavailable), ({'code': 'service_unavailable'}, InvalidSelection),
                              ({'code': 'booking_disabled'}, availability.IntakeClosed)):
            with self.subTest(answer=answer), self.assertRaises(error):
                availability.available_times(DayStore(answer), 'asha-first', DAY)


def online(**changes):
    row = {'booking_number': NUMBER, 'receipt_number': 'AS/26-27/0042', 'seller': seller(), 'payment_method': 'online',
           'payment_state': 'captured', 'state': 'confirmed', 'service_id': 'asha-first',
           'paid_at': '2026-12-16T05:00:00+00:00', 'payment_reference': 'pay_Synthetic01', 'cancelled_at': None}
    row.update(changes)
    return row


class PanelFacts(unittest.TestCase):
    """D3."""

    def test_the_four_facts_of_a_paid_and_of_a_cancelled_booking(self):
        self.assertEqual(af.panel_facts(online()), {'service_id': 'asha-first', 'paid_at': '2026-12-16T05:00:00+00:00',
                                                   'payment_reference': 'pay_Synthetic01', 'cancelled_at': None})
        cancelled = af.panel_facts(online(state='cancelled', cancelled_at='2026-12-16T06:30:00+05:30'))
        self.assertEqual(cancelled['cancelled_at'], '2026-12-16T06:30:00+05:30')
        unpaid = af.panel_facts(online(paid_at=None, payment_reference=None, payment_state='unobserved'))
        self.assertEqual((unpaid['paid_at'], unpaid['payment_reference']), (None, None))
        direct = af.panel_facts(online(payment_method='direct', payment_state='due_to_provider', paid_at=None,
                                       payment_reference=None, receipt_number=None))
        self.assertEqual(direct['service_id'], 'asha-first')
        moment = af.panel_facts(online(paid_at=datetime(2026, 12, 16, 5, tzinfo=timezone.utc)))
        self.assertEqual(moment['paid_at'], '2026-12-16T05:00:00+00:00')

    def test_every_partial_or_contradictory_set_is_refused(self):
        cases = {
            'partial: no service': ({'service_id': None}, 'Partial booking facts'),
            'partial: no reference key': ({'payment_reference': None}, 'Partial booking facts'),
            'bad service id': ({'service_id': 'Asha-First'}, 'Invalid saved service'),
            'service id too long': ({'service_id': 'a' * 81}, 'Invalid saved service'),
            'service id a number': ({'service_id': 7}, 'Invalid saved service'),
            'paid without reference': ({'payment_reference': None}, 'Invalid saved payment reference'),
            'reference without paid': ({'paid_at': None}, 'Invalid saved payment reference'),
            'bad reference': ({'payment_reference': 'order_Synthetic01'}, 'Invalid saved payment reference'),
            'reference not text': ({'payment_reference': 7}, 'Invalid saved payment reference'),
            'reference too long': ({'payment_reference': 'pay_' + 'A' * 65}, 'Invalid saved payment reference'),
            'naive paid time': ({'paid_at': '2026-12-16T05:00:00'}, 'Invalid saved booking time'),
            'unreadable paid time': ({'paid_at': 'yesterday'}, 'Invalid saved booking time'),
            'paid time a number': ({'paid_at': 1800000000}, 'Invalid saved booking time'),
            'reference on a direct booking': ({'payment_method': 'direct'}, 'Contradictory direct payment facts'),
            'reference on a booking paid at the consultation': ({'payment_state': 'due_to_provider'}, 'Contradictory direct payment facts'),
            'reference at the clinic': ({'payment_state': 'due_at_clinic'}, 'Contradictory direct payment facts'),
            'cancelled time without cancellation': ({'cancelled_at': '2026-12-16T06:00:00+00:00'}, 'Contradictory cancellation facts'),
            'cancellation without its time': ({'state': 'cancelled'}, 'Contradictory cancellation facts'),
            'naive cancelled time': ({'state': 'cancelled', 'cancelled_at': '2026-12-16T06:00:00'}, 'Invalid saved booking time'),
        }
        for name, (changes, words) in cases.items():
            with self.subTest(name=name):
                row = online(**changes)
                if name.startswith('partial'):
                    row.pop(next(iter(changes)))
                with self.assertRaisesRegex(ValueError, words):
                    af.panel_facts(row)

    def test_booking_facts_carry_the_four_with_the_three_or_none_at_all(self):
        facts = af.booking_facts(online())
        self.assertEqual(list(facts), ['booking_number', 'receipt_number', 'seller', 'service_id', 'paid_at',
                                       'payment_reference', 'cancelled_at'])
        self.assertEqual(af.booking_facts({'state': 'confirmed'}), {})
        for key in af.PANEL_FIELDS:
            with self.subTest(only=key), self.assertRaisesRegex(ValueError, 'Partial booking facts'):
                af.booking_facts({key: None, 'state': 'confirmed'})
        for key in af.BOOKING_FIELDS:
            row = online()
            row.pop(key)
            with self.subTest(without=key), self.assertRaisesRegex(ValueError, 'Partial booking facts'):
                af.booking_facts(row)
        for key in af.PANEL_FIELDS:
            row = online()
            row.pop(key)
            with self.subTest(without=key), self.assertRaisesRegex(ValueError, 'Partial booking facts'):
                af.booking_facts(row)

    def test_the_panel_keys_are_never_completed_from_the_booking_number(self):
        for changes, words in (({'booking_number': '01234567'}, 'Invalid saved booking number'),
                               ({'booking_number': 48271953}, 'Invalid saved booking number'),
                               ({'receipt_number': 'XY/26-27/0042'}, 'Invalid saved receipt number'),
                               ({'receipt_number': 'AS/26-27/0042', 'payment_method': 'direct', 'payment_reference': None,
                                 'paid_at': None}, 'Invalid saved receipt number'),
                               ({'service_id': 'Bad Service'}, 'Invalid saved service'),
                               ({'payment_reference': 'pay_x', 'payment_method': 'direct', 'receipt_number': None},
                                'Contradictory direct payment facts')):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, words):
                af.booking_facts(online(**changes))


class LookupStore(PublicStore):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def consume_booking_lookup_limits(self, digest, epoch):
        self.calls.append(('lookup limit',))
        return {'allowed': True}

    def booking_details(self, full_name, phone, epoch, request_id, *cursor):
        self.calls.append(('details', full_name, phone))
        return {'server_now': '2026-12-16T04:00:00Z', 'as_of': '2026-12-16T04:00:00Z', 'items': self.rows}


def summary(**changes):
    row = {'request_id': str(uuid4()), 'booking_revision': 'r' * 8, 'service_name': 'First consultation',
           'starts_at': '2026-12-17T04:00:00+00:00', 'ends_at': '2026-12-17T04:45:00+00:00', 'timezone': 'Asia/Kolkata',
           'appointment_state': 'confirmed', 'bucket': 0}
    row.update(changes)
    return {key: value for key, value in row.items() if value is not None}


class LookupRows(unittest.TestCase):
    """D4 and A5's lookup half."""

    def lookup(self, rows):
        response = client(LookupStore(rows)).post('/api/booking/details',
                                                  json={'full_name': 'Synthetic Visitor', 'phone': '+919876543212'},
                                                  headers={'Origin': ORIGIN})
        return response

    def test_a_format_3_row_carries_its_number_and_its_service(self):
        response = self.lookup([summary(booking_number=NUMBER, service_id='asha-first'), summary()])
        self.assertEqual(response.status_code, 200, response.text)
        first, second = response.json()['items']
        self.assertEqual((first['booking_number'], first['service_id']), (NUMBER, 'asha-first'))
        self.assertNotIn('booking_number', second)
        self.assertNotIn('service_id', second)
        self.assertNotIn('bucket', first)

    def test_one_without_the_other_or_a_malformed_one_is_never_passed_on(self):
        for changes in ({'booking_number': NUMBER}, {'service_id': 'asha-first'},
                        {'booking_number': NUMBER, 'service_id': 'Asha First'}, {'booking_number': NUMBER, 'service_id': 7},
                        {'booking_number': '0' + NUMBER[1:], 'service_id': 'asha-first'},
                        {'booking_number': int(NUMBER), 'service_id': 'asha-first'},
                        {'booking_number': NUMBER, 'service_id': 'a' * 81}):
            with self.subTest(changes=changes):
                response = self.lookup([summary(**changes)])
                self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))
                self.assertNotIn(NUMBER, response.text)


class Adapter:
    def __init__(self, row):
        self.credentials = mock.Mock(key_id='rzp_test_A1')
        self.order_answer = {'id': row['provider_order_id'], 'entity': 'order', 'receipt': 'rcpt-synthetic',
                             'amount': row['amount_paise'], 'currency': 'INR', 'partial_payment': False, 'status': 'created',
                             'amount_paid': 0, 'amount_due': row['amount_paise']}

    def order(self, order_id):
        return dict(self.order_answer)

    def order_payments(self, order_id):
        return {'entity': 'collection', 'count': 0, 'items': []}


class ResumeStore:
    def __init__(self, row):
        self.row = row

    def receipt_snapshot(self, request_id):
        return {'booking': dict(self.row)}

    def claim_checkout_resume(self, booking_id):
        return {'recovery_cursor': 0, 'order_search_skip': 0}

    def finish_checkout_resume(self, job, delay, cursor, skip, error=None):
        return True

    def checkout_launchable(self, booking_id):
        return True


def booking_row(**changes):
    row = {'booking_id': str(uuid4()), 'context_id': str(uuid4()), 'order_state': 'ready', 'resolved_at': None,
           'provider_order_id': 'order_Synthetic01', 'amount_paise': 60000, 'currency': 'INR', 'mode': 'test',
           'merchant_id': 'SyntheticMerchant', 'credential_version': 'fixture', 'has_booking_email': False}
    row.update(changes)
    return {key: value for key, value in row.items() if value != 'absent'}


class LaunchMode(unittest.TestCase):
    """A5 (D5's Python half): the format 3 launch names the order's own mode."""

    def launch(self, row, *, format_3=True):
        view = {'appointment_state': 'held', 'payment_state': 'unobserved', 'request_id': 'r'}
        if format_3:
            view['booking_number'] = NUMBER
        settings = mock.Mock(receipt_key='receipt key')
        with mock.patch('appointment_system.checkout.receipt_view', return_value=view), \
                mock.patch('appointment_system.checkout.reading', return_value=Adapter(row)), \
                mock.patch('appointment_system.checkout.saved_order_receipt', return_value='rcpt-synthetic'):
            return resume_checkout(ResumeStore(row), mock.Mock(), settings, uuid4(), 'secret', None)

    def test_a_format_3_launch_names_its_order_s_mode_in_the_agreed_key_order(self):
        for mode in ('test', 'live'):
            with self.subTest(mode=mode):
                answer = self.launch(booking_row(mode=mode))
                self.assertEqual(list(answer['checkout']), ['key_id', 'order_id', 'amount_paise', 'currency', 'mode',
                                                            'email_optional'])
                self.assertEqual(answer['checkout'], {'key_id': 'rzp_test_A1', 'order_id': 'order_Synthetic01',
                                                      'amount_paise': 60000, 'currency': 'INR', 'mode': mode,
                                                      'email_optional': True})
                self.assertEqual(answer['receipt']['next_actions'], ['resume_payment', 'check_status'])
        answer = self.launch(booking_row(has_booking_email='absent'))
        self.assertEqual(list(answer['checkout']), ['key_id', 'order_id', 'amount_paise', 'currency', 'mode'])
        self.assertIs(self.launch(booking_row(has_booking_email=True))['checkout']['email_optional'], False)

    def test_a_bad_saved_mode_on_format_3_is_unavailable_never_guessed(self):
        for mode in ('absent', None, 'Live', 'production', 1, ''):
            with self.subTest(mode=mode), self.assertRaisesRegex(StorageUnavailable, 'temporarily unavailable'):
                self.launch(booking_row(mode=mode))

    def test_versions_1_and_2_launch_unchanged(self):
        for mode in ('test', 'live', 'absent', 'nonsense'):
            with self.subTest(mode=mode):
                answer = self.launch(booking_row(mode=mode), format_3=False)
                self.assertEqual(list(answer['checkout']), ['key_id', 'order_id', 'amount_paise', 'currency', 'email_optional'])
                self.assertNotIn('mode', answer['checkout'])

    def test_a_bad_saved_mode_answers_503_over_http(self):
        row = booking_row(mode='nonsense')
        store = routes.CheckoutStore()
        for name in ('receipt_snapshot', 'claim_checkout_resume', 'finish_checkout_resume', 'checkout_launchable'):
            setattr(store, name, getattr(ResumeStore(row), name))
        view = {'appointment_state': 'held', 'payment_state': 'unobserved', 'booking_number': NUMBER}
        settings = booking_settings(environment())
        with mock.patch('appointment_system.checkout.receipt_view', return_value=view), \
                mock.patch('appointment_system.checkout.reading', return_value=Adapter(row)), \
                mock.patch('appointment_system.checkout.saved_order_receipt', return_value='rcpt-synthetic'):
            response = client(store).post('/api/checkout/resume', json={'request_id': str(uuid4())},
                                          headers={'Origin': ORIGIN, 'x-booking-receipt': settings.receipt_key.issue()})
        self.assertEqual((response.status_code, response.json()['code']), (503, 'temporarily_unavailable'))
        self.assertNotIn('order_Synthetic01', response.text)
        self.assertNotIn('rzp_test', response.text)


class RefusedReplay(unittest.TestCase):
    """K7: the same request id sent again after the database refused it answers 409 `request_rejected`."""

    def test_the_replay_of_a_refused_booking_is_a_conflict_with_its_own_words(self):
        class ReplayStore(routes.CheckoutStore):
            def __init__(self):
                super().__init__()
                self.answers = [{'code': 'time_unavailable'},
                                {'code': 'request_rejected', 'booking_id': 'private-id', 'grant': 'private-grant'}]

            def reserve(self, context_id, draft, secret, key, expected_merchant=None, **keys):
                self.reserved.append(str(draft.request_id))
                return self.answers.pop(0)

            def receipt_snapshot(self, request_id):
                raise AssertionError('a refused request has no receipt')

        store = ReplayStore()
        settings = booking_settings(environment())
        headers = {'Origin': ORIGIN, 'x-booking-receipt': settings.receipt_key.issue()}
        http = client(store)
        body = v3() | {'request_id': str(uuid4())}
        with mock.patch('appointment_system.payment_readiness.ready_accounts', mock.Mock(return_value=[routes.READY])), \
                mock.patch('appointment_system.order_creation.create_once', side_effect=AssertionError('no order')):
            self.assertEqual(http.post('/api/checkout-context', json={}, headers=headers).status_code, 200)
            first = http.post('/api/checkout', json=body, headers=headers)
            replay = http.post('/api/checkout', json=body, headers=headers)
        self.assertEqual((first.status_code, first.json()['code']), (409, 'time_unavailable'))
        self.assertEqual(replay.status_code, 409)
        self.assertEqual(replay.json(), {'code': 'request_rejected',
                                         'message': 'This request cannot be reused. Please choose a time again.'})
        self.assertEqual(replay.headers['cache-control'], 'no-store')
        self.assertEqual(store.reserved, [body['request_id'], body['request_id']])
        self.assertNotIn('private', replay.text)


if __name__ == '__main__':
    unittest.main()
