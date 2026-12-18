"""The plug's answer filters (`plug_filters.py`, contract §7, §15.2, §17): the agency copy is absent from every client
answer and named by no client request, and the team's email copy of a booking notice is absent too (security review
M1); payment observations only with `payments.see`; no booking's history
for anyone (RD-49). Each filter returns a new answer, leaves the given one unchanged, and says nothing about what it
left out."""
from copy import deepcopy
from unittest import TestCase

from appointment_system.plug_filters import names_agency, payments_only_with_payments, strip_agency, without_history
# The answers of the engine functions the plug filters for client roles (contract §17), as they come back.
STATUS = {'resources': [{'resource': 'calendar_asha', 'connected': True, 'label': 'Asha Calendar'},
                        {'resource': 'client_sheet', 'connected': True, 'spreadsheet_id': 'client-copy'},
                        {'resource': 'agency_sheet', 'connected': True, 'spreadsheet_id': 'team-copy'}],
          'pending': [{'attempt_id': 'a', 'resource': 'agency_sheet', 'expires_at': 'later'},
                      {'attempt_id': 'b', 'resource': 'client_sheet', 'expires_at': 'later'}]}
PENDING = [{'attempt_id': 'a', 'resource': 'agency_sheet'}, {'attempt_id': 'b', 'resource': 'calendar_asha'}]
RECORDS = {'records': [{'role': 'agency', 'record_kind': 'booking', 'record_id': '1'},
                       {'role': 'client', 'record_kind': 'booking', 'record_id': '2'}], 'total': 2, 'limited': False}
INCIDENTS = {'version': 1, 'incidents': [{'id': 'i', 'operation': 'site', 'code': 'storage_unavailable'}]}
PROVIDERS = {'providers': [{'id': 'asha', 'calendar': {'resource': 'calendar_asha', 'connected': False}}]}


class AgencyCopy(TestCase):
    def test_every_client_answer_built_from_the_engine_s_google_and_record_reads_leaves_it_out(self):
        for action, answer in (('website.read', STATUS), ('website.read', PENDING), ('website.read', RECORDS),
                               ('site.state', INCIDENTS), ('hours.read', PROVIDERS)):
            with self.subTest(action=action):
                given = deepcopy(answer)
                filtered = strip_agency(action, given)
                self.assertNotIn('agency', str(filtered))
                self.assertNotIn('team-copy', str(filtered))
                self.assertEqual(given, answer)  # never changed in place
        self.assertEqual(strip_agency('website.read', STATUS)['resources'], STATUS['resources'][:2])
        self.assertEqual(strip_agency('website.read', PENDING), PENDING[1:])
        self.assertEqual(strip_agency('site.state', INCIDENTS), INCIDENTS)
        self.assertEqual(strip_agency('hours.read', PROVIDERS), PROVIDERS)
        self.assertEqual(strip_agency('site.state', RECORDS)['records'], RECORDS['records'][1:])
        self.assertEqual(strip_agency('site.state', [{'role': 'agency'}]), [])

    def test_the_team_s_email_copy_of_a_booking_notice_leaves_too(self):
        # Chunk 02's security review M1 (RD-42): site.state's `booking_message` items name their recipient.
        items = {'items': [{'kind': 'booking_message', 'recipient': 'agency'},
                           {'kind': 'booking_message', 'recipient': 'agency_sheet'},
                           {'kind': 'booking_message', 'recipient': 'customer'},
                           {'kind': 'booking_message', 'recipient': 'visitor'}]}
        self.assertEqual(strip_agency('site.state', items)['items'], items['items'][2:])

    def test_answers_without_lists_or_items_pass_unchanged(self):
        for value in ({}, {'code': 'ok'}, 'text', 3, None, [1, 'x', None], {'nested': {'items': [{'kind': 'x'}]}}):
            self.assertEqual(strip_agency('website.read', value), value)

    def test_a_client_request_naming_the_agency_copy_is_recognised(self):
        self.assertTrue(names_agency('connections.link', {'resource': 'agency_sheet'}))
        self.assertTrue(names_agency('connections.link', {'resource': 'agency_sheet', 'reference': 'r'}))
        self.assertTrue(names_agency('site.retry', {'role': 'agency'}))
        for body in ({'resource': 'client_sheet'}, {'role': 'client'}, {}, {'resource_id': 'agency_sheet'}, [], None):
            self.assertFalse(names_agency('connections.link', body))


class Features(TestCase):
    # Security review L2: `reviews_only_with_payments` (the support status's filter) is gone with its reader,
    # `control_obligation_summary`, which no action calls; the plug_filters module no longer has it.
    def test_the_support_status_filter_is_gone(self):
        from appointment_system import plug_filters
        self.assertFalse(hasattr(plug_filters, 'reviews_only_with_payments'))

    def test_payments_only_with_payments(self):
        answer = {'code': 'ok', 'reference': 'r', 'payments': [{'payment_id': 'pay_1'}]}
        self.assertEqual(payments_only_with_payments(answer, frozenset({'bookings.see'})),
                         {'code': 'ok', 'reference': 'r', 'payments': []})
        self.assertIs(payments_only_with_payments(answer, frozenset({'payments.see'})), answer)
        self.assertIs(payments_only_with_payments(answer, None), answer)
        self.assertEqual(payments_only_with_payments({'code': 'ok'}, frozenset()), {'code': 'ok'})
        self.assertIsNone(payments_only_with_payments(None, frozenset()))

    def test_the_old_feature_names_open_nothing(self):
        answer = {'code': 'ok', 'reviews': [1], 'payments': [2]}
        self.assertEqual(payments_only_with_payments(answer, frozenset({'see_payments'}))['payments'], [])

    def test_no_history_for_anyone(self):
        answer = {'code': 'ok', 'state': 'confirmed', 'history': [{'by': 'team', 'reason': 'Team note', 'what': 'moved'}]}
        filtered = without_history(answer)
        self.assertEqual(filtered, {'code': 'ok', 'state': 'confirmed'})
        self.assertIn('history', answer)
        self.assertNotIn('Team note', str(filtered))
        for value in ({'code': 'ok'}, None, [], 'x'):
            self.assertIs(without_history(value), value)
