"""Chunk 04, A1 and B4 in Python (plan `chunk-04-every-websites-needs.md` §4 A1, §8 B4; build map 11 §5.1): the format 3
checkout body's new members in `models.BookingRequest` and their answers through `checkout.py`, all invented.

A1 (RD-88): `payment` (`online` or `direct`), only with a format 3 promise; the database judges whether it is offered
(`option_unavailable`) and asks for it when two routes are offered (`payment_choice_required`, 422). B4 (RD-79):
`booker_name`, `relation` and `guardian` only for someone else, `age_years` 0-120 (an integer, never text); the
database judges the website's `ages` rule (`guardian_required`, 422; an asked age missing is `invalid_details` naming
`age_years`). A shape this model refuses is `invalid_request` (422) before the database. The SQL halves are
`test_sql_payment_choice` and `test_sql_booker_fields`.
"""
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from appointment_system.application import create_application
from appointment_system.checkout import note_missing_host_keys
from appointment_system.configuration import installation
from appointment_system.models import BookingRequest
from appointment_system.secret_configuration import booking_settings
from . import test_checkout_v3_routes as routes
from .test_application import environment
from .test_booking_request_v3 import BASE, v3

OTHER = {'booking_for': 'other', 'declaration': True}


class Model(unittest.TestCase):
    def valid(self, **changes):
        return BookingRequest.model_validate(v3(request_id=str(uuid4()), **changes))

    def refused(self, body):
        with self.assertRaises(ValidationError):
            BookingRequest.model_validate(body | {'request_id': str(uuid4())})

    def test_the_route(self):
        for route in ('online', 'direct'):
            self.assertEqual(self.valid(payment=route).payment, route)
        self.assertIsNone(self.valid().payment)
        for value in ('cash', 'Online', 1, True, ['online']):
            with self.subTest(value=value):
                self.refused(v3(payment=value))

    def test_someone_else_s_booker(self):
        request = self.valid(**OTHER, booker_name='  Ravi Mehta ', relation='parent', guardian=True, age_years=9)
        self.assertEqual((request.booker_name, request.relation, request.guardian, request.age_years), ('Ravi Mehta', 'parent', True, 9))
        for relation in ('parent', 'child', 'spouse', 'sibling', 'other_family', 'friend', 'ward'):
            self.assertEqual(self.valid(**OTHER, relation=relation).relation, relation)

    def test_bad_values(self):
        for changes in ({'booker_name': 'R'}, {'booker_name': 'x' * 101}, {'booker_name': 'Ravi\u0007'}, {'booker_name': 'Ra\u0085vi'},
                        {'relation': 'cousin'}, {'guardian': False}, {'guardian': 'true'}, {'guardian': 1}):
            with self.subTest(changes=changes):
                self.refused(v3(**OTHER, **changes))
        for value in (-1, 121, 9.5, '9', True):
            with self.subTest(age=value):
                self.refused(v3(age_years=value))
        self.assertEqual(self.valid(age_years=0).age_years, 0)
        self.assertEqual(self.valid(age_years=120).age_years, 120)

    def test_the_booker_s_members_only_for_someone_else(self):
        for changes in ({'booker_name': 'Ravi Mehta'}, {'relation': 'spouse'}, {'guardian': True}):
            with self.subTest(changes=changes):
                self.refused(v3(**changes))
        # The age may come with a booking for oneself (an adult giving her own age).
        self.assertEqual(self.valid(age_years=30).age_years, 30)

    def test_none_of_them_without_a_promise(self):
        old = dict(BASE, email='visitor@example.com', normalization_version=2, payment_method='online')
        BookingRequest.model_validate(old | {'request_id': str(uuid4())})
        for changes in ({'payment': 'online'}, {'booker_name': 'Ravi Mehta'}, {'relation': 'spouse'}, {'age_years': 30},
                        {'guardian': True}):
            with self.subTest(changes=changes):
                self.refused(old | changes)


class AnyStore(routes.CheckoutStore):
    def reserve(self, context_id, draft, secret, key, expected_merchant=None, **keys):
        self.reserved.append((str(context_id), draft, expected_merchant, keys))
        return self.answer


class Answers(unittest.TestCase):
    def setUp(self):
        self.settings = booking_settings(environment())
        self.store = AnyStore()
        app = create_application(self.store, self.settings, verified_client_address=lambda request: '127.0.0.1',
                                 projection_reader=routes.Reader(True))
        self.client = TestClient(app, base_url=installation()['origin'], raise_server_exceptions=False)
        self.headers = {'Origin': installation()['origin'], 'x-booking-receipt': self.settings.receipt_key.issue()}
        patcher = patch('appointment_system.payment_readiness.ready_accounts', Mock(return_value=[routes.READY]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def checkout(self, body):
        self.assertEqual(self.client.post('/api/checkout-context', json={}, headers=self.headers).status_code, 200)
        return self.client.post('/api/checkout', json=body | {'request_id': str(uuid4())}, headers=self.headers)

    def test_the_two_new_refusals(self):
        for code, words in (('payment_choice_required', 'Choose how you want to pay.'),
                            ('guardian_required', 'A parent or guardian must book for a child and agree.')):
            with self.subTest(code=code):
                self.store.answer = {'code': code, 'routes': ['online', 'direct'], 'age_years': 9}
                response = self.checkout(v3())
                self.assertEqual((response.status_code, response.json()), (422, {'code': code, 'message': words}))

    def test_a_missing_age_names_its_field_and_nothing_else_passes(self):
        self.store.answer = {'code': 'invalid_details', 'fields': ['age_years']}
        response = self.checkout(v3())
        self.assertEqual((response.status_code, response.json()),
                         (422, {'code': 'invalid_details', 'message': 'Please check your contact and birth details.', 'fields': ['age_years']}))
        for fields in (['full_name'], ['age_years', 'phone'], 'age_years', None):
            with self.subTest(fields=fields):
                self.store.answer = {'code': 'invalid_details', 'fields': fields}
                self.assertNotIn('fields', self.checkout(v3()).json())

    def test_the_new_members_reach_the_store_as_sent(self):
        self.store.answer = {'code': 'option_unavailable'}
        body = v3(**OTHER, payment='direct', booker_name='Ravi Mehta', relation='parent', age_years=9, guardian=True)
        self.assertEqual(self.checkout(body).status_code, 409)
        draft = self.store.reserved[-1][1]
        self.assertEqual((draft.payment, draft.booker_name, draft.relation, draft.age_years, draft.guardian),
                         ('direct', 'Ravi Mehta', 'parent', 9, True))

    def test_a_shape_the_model_refuses_never_reaches_the_store(self):
        for body in (v3(payment='cash'), v3(booker_name='Ravi Mehta'), v3(**OTHER, guardian=False), v3(age_years='9')):
            with self.subTest(body=str(body)[-60:]):
                response = self.checkout(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_request'))
        self.assertEqual(self.store.reserved, [])


class WebsiteAccountMark(unittest.TestCase):
    """Chunk 04 (A3, RD-90): a refusal naming the website's account (`*`) marks it when this host holds no record of it."""

    def test_star_is_marked_like_a_person(self):
        store = Mock(spec=['note_provider_payment_problem'])
        store.note_provider_payment_problem.return_value = True
        account = {'merchant_id': 'SiteMerchant1', 'mode': 'test', 'credential_version': 'w1'}
        with patch('appointment_system.payment_readiness.usable_record', return_value=False) as usable:
            self.assertTrue(note_missing_host_keys(store, None, None, None, {'provider_id': '*', 'account': account}))
        self.assertEqual(usable.call_args.args[2:6], ('*', 'SiteMerchant1', 'test', 'w1'))
        store.note_provider_payment_problem.assert_called_once_with('*', 'SiteMerchant1', 'test', 'w1', 'host_keys_missing')
