"""The member comparison of settings and profile saves (contract `docs/room-plug.md` §7; room map §9.3 and §9.6
rule 5), in both layers.

The vectors in `tests/fixtures/plug/sections.json` carry expectations written from the room map's member table;
`plug_features` and 062's `plug_settings_sections` / `plug_profile_sections` must each answer every one of them, and
`plug_changes_allowed` must decide each save as `plug_features.allowed` does."""
import json
import os
import unittest
from pathlib import Path

from appointment_system.plug_catalogue import FEATURES, PAIRS
from appointment_system.plug_features import (SAVES, Changes, allowed, as_json, filled_profile, profile_changes,
                                              require, same, settings_changes)
from appointment_system.plug_token import PlugRefused

SECTIONS = json.loads((Path(__file__).parent / 'fixtures/plug/sections.json').read_text(encoding='utf-8'))
VECTORS = SECTIONS['vectors']
# 070 (build map §7.4, review M1): the contact lines a profile leaves out, taken from the saved profile.
FILLED = SECTIONS['filled']
# The keys a save is decided for: the master, a key holding everything, one holding each change value with its see
# value, and one holding only the see values.
KEYS = [None, frozenset(FEATURES), frozenset(PAIRS.values())] + [frozenset({change, see}) for change, see in PAIRS.items()]


def python_answer(vector):
    compare = settings_changes if vector['kind'] == 'settings' else profile_changes
    return as_json(compare(vector['old'], vector['new']))


def changes_of(answer):
    return Changes(tuple((action, feature) for action, feature in answer['members']))


class Vectors(unittest.TestCase):
    def test_every_vector_answers_its_expectation(self):
        self.assertGreaterEqual(len(VECTORS), 85)
        for vector in VECTORS:
            with self.subTest(vector['name']):
                self.assertEqual(python_answer(vector), vector['expect'])

    def test_the_names_are_unique(self):
        names = [(vector['kind'], vector['name']) for vector in VECTORS]
        self.assertEqual(len(names), len(set(names)))

    def test_every_member_owner_appears(self):
        found = {tuple(member) for vector in VECTORS for member in vector['expect']['members']}
        self.assertEqual(found, {(None, None), ('fees.save', None), ('fees.save', 'fees.change'), ('website.save', None),
                                 ('website.save', 'website.change'), ('hours.save', 'hours.change')})


class Filling(unittest.TestCase):
    def test_every_filling_vector_answers_its_expectation(self):
        self.assertGreaterEqual(len(FILLED), 12)
        self.assertEqual(len({vector['name'] for vector in FILLED}), len(FILLED))
        for vector in FILLED:
            with self.subTest(vector['name']):
                filled = filled_profile(vector['old'], vector['new'])
                self.assertEqual(filled, vector['filled'])
                self.assertEqual(as_json(profile_changes(vector['old'], filled)), {'members': vector['members']})

    def test_filling_copies_nothing_it_is_given(self):
        saved = {'contact': {'phone': None}, 'answering_phone': True}
        sent = {'hours': []}
        filled = filled_profile(saved, sent)
        self.assertIs(filled['contact'], saved['contact'])
        self.assertEqual(sent, {'hours': []})
        self.assertEqual(saved, {'contact': {'phone': None}, 'answering_phone': True})


class Comparison(unittest.TestCase):
    def test_json_equality_keeps_types_apart(self):
        self.assertTrue(same({'a': [1, {'b': None}]}, {'a': [1, {'b': None}]}))
        self.assertFalse(same(True, 1))
        self.assertFalse(same(0, False))
        self.assertFalse(same([1, 2], [2, 1]))
        self.assertFalse(same([1], [1, 1]))
        self.assertFalse(same({'a': 1}, {'b': 1}))
        self.assertFalse(same('1', 1))

    def test_members_are_sorted_and_unique(self):
        old = {'notice_minutes': 1, 'horizon_days': 1, 'offers': [], 'version': 3}
        new = {'notice_minutes': 2, 'horizon_days': 2, 'offers': [1], 'version': 4}
        self.assertEqual(settings_changes(old, new).members,
                         ((None, None), ('website.save', None), ('website.save', 'website.change')))

    def test_each_save_changes_only_its_own_members(self):
        fees, website = Changes((('fees.save', 'fees.change'),)), Changes((('website.save', 'website.change'),))
        both = Changes((('fees.save', 'fees.change'), ('website.save', 'website.change')))
        for effective in (None, frozenset(FEATURES)):
            self.assertTrue(allowed(fees, 'fees.save', effective))
            self.assertFalse(allowed(fees, 'website.save', effective))
            self.assertFalse(allowed(website, 'fees.save', effective))
            self.assertFalse(allowed(both, 'fees.save', effective))
            self.assertFalse(allowed(both, 'website.save', effective))
            self.assertFalse(allowed(Changes(((None, None),)), 'website.save', effective))
            self.assertTrue(allowed(Changes(()), 'hours.save', effective))

    def test_master_only_members_and_features(self):
        master = Changes((('fees.save', None),))
        self.assertTrue(allowed(master, 'fees.save', None))
        self.assertFalse(allowed(master, 'fees.save', frozenset(FEATURES)))
        fee = Changes((('fees.save', 'fees.change'),))
        self.assertTrue(allowed(fee, 'fees.save', frozenset({'fees.see', 'fees.change'})))
        self.assertFalse(allowed(fee, 'fees.save', frozenset({'fees.see'})))
        self.assertFalse(allowed(fee, 'fees.save', frozenset({'website.see', 'website.change'})))

    def test_require_refuses_as_not_allowed(self):
        with self.assertRaises(PlugRefused) as raised:
            require(Changes((('hours.save', 'hours.change'),)), 'website.save', None)
        self.assertEqual((raised.exception.code, raised.exception.status), ('not_allowed', 403))
        require(Changes((('hours.save', 'hours.change'),)), 'hours.save', frozenset({'hours.see', 'hours.change'}))
        self.assertEqual(SAVES, {'fees.save', 'website.save', 'hours.save'})


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class SQLTwins(unittest.TestCase):
    """062's twins answer the same vectors (owner-only helpers, called as the database owner)."""

    @classmethod
    def setUpClass(cls):
        from tools.checks.sql_target import SQLTarget
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()

    def answers(self, vectors):
        from tools.checks.sql_target import literal
        rows = ','.join('(' + str(index) + ',' + literal(vector['kind']) + ',' + literal(json.dumps(vector['old'])) +
                        '::jsonb,' + literal(json.dumps(vector['new'])) + '::jsonb)'
                        for index, vector in enumerate(vectors))
        return self.db.value(
            'SELECT jsonb_agg(CASE WHEN v.kind=\'settings\' THEN appointment_system.plug_settings_sections(v.old,v.new) '
            'ELSE appointment_system.plug_profile_sections(v.old,v.new) END ORDER BY v.i) FROM (VALUES ' + rows +
            ') v(i,kind,old,new);')

    def test_every_filling_vector_answers_its_expectation_in_sql(self):
        from tools.checks.sql_target import literal
        rows = ','.join('(' + str(index) + ',' + literal(json.dumps(vector['old'])) + '::jsonb,' +
                        literal(json.dumps(vector['new'])) + '::jsonb)' for index, vector in enumerate(FILLED))
        answers = self.db.value(
            "SELECT jsonb_agg(jsonb_build_object('filled',appointment_system.plug_profile_filled(v.old,v.new),'members',"
            "appointment_system.plug_profile_sections(v.old,appointment_system.plug_profile_filled(v.old,v.new))->"
            "'members') ORDER BY v.i) FROM (VALUES " + rows + ') v(i,old,new);')
        for vector, answer in zip(FILLED, answers):
            with self.subTest(vector['name']):
                self.assertEqual(answer, {'filled': vector['filled'], 'members': vector['members']})

    def test_every_vector_answers_its_expectation_in_sql(self):
        for vector, answer in zip(VECTORS, self.answers(VECTORS)):
            with self.subTest(vector['name']):
                self.assertEqual(answer, vector['expect'])

    def test_sql_null_documents_are_the_masters(self):
        self.assertEqual(self.db.value('SELECT appointment_system.plug_settings_sections(NULL,NULL);'),
                         {'members': [['website.save', None]]})
        self.assertEqual(self.db.value('SELECT appointment_system.plug_profile_sections(\'{}\'::jsonb,NULL);'),
                         {'members': [['website.save', None]]})

    def test_sql_decides_each_save_as_python(self):
        from tools.checks.sql_target import literal
        cases = [(vector, action, key) for vector in VECTORS for action in sorted(SAVES) for key in KEYS]
        rows = ','.join('(' + str(index) + ',' + literal(json.dumps(vector['expect'])) + '::jsonb,' + literal(action) +
                        ',' + ('NULL' if key is None else literal('{' + ','.join(sorted(key)) + '}')) + '::text[])'
                        for index, (vector, action, key) in enumerate(cases))
        answers = self.db.value('SELECT jsonb_agg(appointment_system.plug_changes_allowed(v.changes,v.action,v.key) '
                                'ORDER BY v.i) FROM (VALUES ' + rows + ') v(i,changes,action,key);')
        for (vector, action, key), answer in zip(cases, answers):
            with self.subTest(vector=vector['name'], action=action, key=None if key is None else sorted(key)):
                self.assertIs(answer, allowed(changes_of(vector['expect']), action, key))


if __name__ == '__main__':
    unittest.main()
