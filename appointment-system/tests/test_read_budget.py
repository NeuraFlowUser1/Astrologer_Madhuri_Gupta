"""`read_budget` (chunk 03 plan section 5.1; build map 09 section 7.1): the light read's size measure, the lower bound of
the read a settings document certainly makes, and the early refusal the plug's settings save and the move call. The
database's own measure is proven against these in `test_sql_read_limit`. All invented."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from appointment_system import read_budget
from appointment_system.read_budget import LIMIT, lower_bound, refuse_when_certainly_too_large, served_size
from appointment_system.service_control import REFUSALS, ControlError, database_refusal
from .settings_v3_cases import base, provider, service

ANSWER = ('read_too_large', 422, 'These settings would make the booking page too large to load. Shorten something first.')


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


class Measure(unittest.TestCase):
    def test_the_size_is_the_light_read_s_compact_utf_8(self):
        for value in ({}, [], '', {'a': [1, 2.5, None, True]}, {'h': 'आशा जी: नमस्ते, ठीक'}, 'a "q" \\ \n\t \u0001',
                      {'nested': {'x': [{'y': []}]}}):
            with self.subTest(value=value):
                self.assertEqual(served_size(value), size(value))
        # Hindi letters are three bytes each; the escapes JSON needs are counted as sent.
        self.assertEqual(served_size('आ'), 5)
        self.assertEqual(served_size('\n'), 4)
        self.assertEqual(LIMIT, 120000)


class LowerBound(unittest.TestCase):
    def document(self):
        document = base()
        document['providers'] = [provider('asha'), provider('meera', status='draft'), provider('ritu', shown=False)]
        document['services'] = [service('asha-first', 'asha'), service('asha-off', 'asha', enabled=False),
                                service('meera-first', 'meera'), service('ritu-first', 'ritu')]
        document['reviews'] = [{'id': 'one', 'name': 'Ritu S.', 'shown': True, 'stars': 5, 'text': {'en': 'Kind.', 'hi': 'अच्छा'}},
                               {'id': 'two', 'name': 'Anil K.', 'shown': False, 'stars': 4, 'text': {'en': 'Fine.'}}]
        document['site_catalogue'] = [{'key': 'online-classes', 'on': True, 'off_text': None},
                                      {'key': 'home-visits', 'on': False, 'off_text': {'en': 'Not now.', 'hi': 'अभी नहीं'}}]
        return document

    def test_only_what_the_read_copies_whole_is_counted(self):
        """The shown, active people's names; their enabled services' names and prices; the shown reviews without
        `shown`; each switch's key and its words when off. Nothing else of the document."""
        document = self.document()
        asha, first = document['providers'][0], document['services'][0]
        review, switch = document['reviews'][0], document['site_catalogue'][1]
        expected = (size(asha['names']) + size(first['names']) + size(first['pricing']) +
                    size({k: v for k, v in review.items() if k != 'shown'}) + size('online-classes') +
                    size('home-visits') + size(switch['off_text']))
        self.assertEqual(lower_bound(document), expected)
        # The master-only members (sellers, messages, payment notes, cancellation rules) count nothing.
        heavier = deepcopy(document)
        heavier['providers'][0]['seller'] = dict(heavier['providers'][0]['seller'], legal_name='x' * 5000)
        heavier['messages'] = {'words': 'y' * 5000}
        self.assertEqual(lower_bound(heavier), expected)

    def test_a_shape_that_is_not_a_document_counts_nothing_it_cannot_read(self):
        for value in (None, [], 'text', {}, {'providers': 'x', 'services': [1, None], 'reviews': {}, 'site_catalogue': [[]]}):
            with self.subTest(value=value):
                self.assertEqual(lower_bound(value), 0)
        partial = {'providers': [{'id': 'a', 'status': 'active', 'shown': True}],
                   'services': [{'provider_id': 'a', 'enabled': True}], 'site_catalogue': [{}]}
        self.assertEqual(lower_bound(partial), 0)
        # A repeated switch is sent once, with its last item.
        repeated = {'site_catalogue': [{'key': 'a', 'on': False, 'off_text': 'long words'}, {'key': 'a', 'on': True},
                                       {'key': 7, 'on': False, 'off_text': 'x'}]}
        self.assertEqual(lower_bound(repeated), size('a'))


class Refusal(unittest.TestCase):
    def test_a_read_certainly_over_the_limit_is_refused_before_the_database(self):
        document = base()
        document['reviews'] = [{'id': 'long', 'name': 'Ritu S.', 'shown': True, 'stars': 5, 'text': {'en': ''}}]
        padding = LIMIT - lower_bound(document)
        document['reviews'][0]['text']['en'] = 'e' * padding
        self.assertEqual(lower_bound(document), LIMIT)
        self.assertIsNone(refuse_when_certainly_too_large(document))
        document['reviews'][0]['text']['en'] += 'e'
        with self.assertRaises(ControlError) as refused:
            refuse_when_certainly_too_large(document)
        self.assertEqual((refused.exception.code, refused.exception.status, refused.exception.message), ANSWER)

    def test_the_database_s_refusal_has_the_same_answer(self):
        self.assertEqual(read_budget.REFUSAL, ('P0422', 'read too large'))
        self.assertEqual(REFUSALS[read_budget.REFUSAL], ANSWER)
        error = SimpleNamespace(sqlstate='P0422', diag=SimpleNamespace(message_primary='read too large'))
        answer = database_refusal(error)
        self.assertEqual((answer.code, answer.status, answer.message), ANSWER)

    def test_the_set_up_tool_names_the_refusal(self):
        from tools.initialize_profiles import REFUSALS as SETUP
        self.assertEqual(SETUP[('P0422', 'read too large')], 'read_too_large')


if __name__ == '__main__':
    unittest.main()
