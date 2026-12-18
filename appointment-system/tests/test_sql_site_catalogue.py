"""G9, the website's switches and reviews, on a real database (migration 067; contract docs/format-3-gains.md
section 10; room map section 9.3; docs/format-3-site-catalogue.md).

The SQL twin of `test_site_catalogue`: the same vectors (`tests/fixtures/format-3-gains/catalogue.json`) decided by
`validate_business_v3` (through the hook `settings_catalogue_valid`), `plug_settings_sections`, `plug_settings_merge`,
`plug_settings_projection` and `public_catalogue_members`; then the real settings save and the public read with its
revision, the client company identity's read, and `plug_open` deciding each `website.save` and `fees.save` with the
Python checks bypassed (room map section 9.6 rule 5). Invented data only.
"""
import json
import os
import re
import unittest
from copy import deepcopy

from appointment_system import site_catalogue
from appointment_system.owner_operations import merge_settings, settings_projection
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import SQLTarget, literal
from . import site_catalogue_cases as cases
from .plug_fixtures import install, lease
from .sql_settings_v3 import SettingsV3Fixture
from .test_site_catalogue import VECTORS, largest
from .test_sql_plug_leases import COMPANY, PlugFixture, format_3

LOGINS = ('appointment_system_web_access', 'appointment_system_company_access', 'appointment_system_provider_access',
          'appointment_system_staff_access', 'appointment_system_worker_access', 'appointment_system_public_read_access',
          'appointment_system_maintenance_access', 'appointment_system_backup_access')


def jsonb(value):
    return literal(json.dumps(value, ensure_ascii=False)) + '::jsonb'


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class VectorsSQL(unittest.TestCase):
    """The shared vectors, each answered by the database owner's functions (owner-only, as the engine calls them)."""

    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()

    def truth(self, expression):
        """A boolean answer, read as psql prints it."""
        return {'t': True, 'f': False}[self.db.scalar('SELECT ' + expression + ';')]

    def many(self, expression, rows):
        """One query for many rows: `expression` over `v.a`, `v.b` for each (a, b) pair, in order."""
        values = ','.join('(' + str(n) + ',' + jsonb(a) + ',' + jsonb(b) + ')' for n, (a, b) in enumerate(rows))
        return self.db.value('SELECT jsonb_agg(' + expression + ' ORDER BY v.n) FROM (VALUES ' + values + ') v(n,a,b);')

    def test_every_document_is_decided_as_the_file_says(self):
        documents = VECTORS['documents']
        answers = self.many('appointment_system.validate_business_v3(v.a)',
                            [(cases.case_document(case), None) for case in documents])
        for case, valid in zip(documents, answers):
            with self.subTest(case=case['name']):
                self.assertEqual(valid, case['valid'])
        # The hook alone refuses what it owns, and passes a document refused only by the rest of the rules.
        hook = self.many('appointment_system.settings_catalogue_valid(v.a)',
                         [(cases.case_document(case), None) for case in documents])
        for case, valid in zip(documents, hook):
            with self.subTest(hook=case['name']):
                self.assertEqual(valid, case['valid'] or case['field'] not in site_catalogue.MEMBERS)

    def test_the_largest_document_and_the_budget(self):
        document = largest()
        self.assertTrue(self.truth('appointment_system.validate_business_v3(' + jsonb(document) + ')'))
        size = self.db.value('SELECT octet_length((' + jsonb(document) + ')::text);')
        self.assertLess(size, 131072, 'the database measures the document with its own spaces')
        self.assertFalse(self.truth('appointment_system.validate_business_v3(' + jsonb(cases.over_budget()) + ')'))
        self.assertFalse(self.truth('appointment_system.settings_catalogue_valid(' + jsonb(cases.over_budget()) + ')'))
        every = cases.every_limit()
        self.assertFalse(self.truth('appointment_system.settings_catalogue_valid(' + jsonb(every) + ')'))
        trimmed = deepcopy(every)
        trimmed['reviews'] = trimmed['reviews'][:1]
        trimmed['site_catalogue'] = trimmed['site_catalogue'][:1]
        self.assertTrue(self.truth('appointment_system.settings_catalogue_valid(' + jsonb(trimmed) + ')'),
                        'each item at its own limits is valid; only the budget refuses the whole')

    def test_odd_shapes_answer_false_without_raising(self):
        for value in ('NULL::jsonb', "'[]'::jsonb", "'3'::jsonb", jsonb({'reviews': [cases.review()]}),
                      jsonb({'languages': 'en', 'reviews': [cases.review()]}),
                      jsonb({'languages': ['en', 'en'], 'reviews': [cases.review()]})):
            with self.subTest(value=value[:60]):
                self.assertFalse(self.truth('appointment_system.settings_catalogue_valid(' + value + ')'))
        self.assertTrue(self.truth("appointment_system.settings_catalogue_valid('{}'::jsonb)"))

    def test_every_comparison_vector(self):
        vectors = VECTORS['comparisons']
        answers = self.many('appointment_system.plug_settings_sections(v.a,v.b)', [(v['old'], v['new']) for v in vectors])
        for vector, answer in zip(vectors, answers):
            with self.subTest(vector['name']):
                self.assertEqual(answer, vector['expect'])

    def test_every_merge_vector_and_the_python_twin(self):
        for case in VECTORS['merges']:
            with self.subTest(case=case['name']):
                merged = self.db.value('SELECT appointment_system.plug_settings_merge(' + jsonb(case['saved']) + ',' +
                                       jsonb(case['sent']) + ',false);')
                self.assertEqual({name: merged[name] for name in site_catalogue.MEMBERS if name in merged}, case['members'])
                self.assertEqual(merged, merge_settings(case['saved'], case['sent'], whole=False))

    def test_the_projection_answers_as_its_python_twin(self):
        for case in VECTORS['documents']:
            if case['valid']:
                document = cases.case_document(case)
                with self.subTest(case=case['name']):
                    self.assertEqual(self.db.value('SELECT appointment_system.plug_settings_projection(' + jsonb(document) +
                                                   ');'), settings_projection(document))

    def test_every_public_vector(self):
        for case in VECTORS['public']:
            with self.subTest(case=case['name']):
                self.assertEqual(self.db.value('SELECT appointment_system.public_catalogue_members(' +
                                               jsonb(case['document']) + ')'), case['served'])
        self.assertEqual(self.db.value('SELECT appointment_system.public_catalogue_members(NULL);'), {})

    def test_the_entry_keys_helper(self):
        cases_ = [([{'key': 'a'}, {'key': 'b'}], 'key', ['a', 'b']), ([], 'key', []), ([{'key': 'a'}, {'key': 'a'}], 'key', None),
                  ([{'key': 1}], 'key', None), (['a'], 'key', None), ({'key': 'a'}, 'key', None),
                  ([{'id': 'r'}], 'id', ['r']), ([{'id': 'r'}], 'key', None)]
        for value, field, expect in cases_:
            with self.subTest(value=value, field=field):
                self.assertEqual(self.db.value('SELECT to_jsonb(appointment_system.plug_entry_keys(' + jsonb(value) + ',' +
                                               literal(field) + '));'), expect)
        self.assertIsNone(self.db.value("SELECT to_jsonb(appointment_system.plug_entry_keys(NULL,'key'));"))

    def test_the_functions_keep_their_owner_rights_and_grants(self):
        for name in ('settings_catalogue_valid(jsonb)', 'public_catalogue_members(jsonb)', 'plug_entry_keys(jsonb,text)',
                     'plug_settings_sections(jsonb,jsonb)', 'plug_settings_projection(jsonb)',
                     'plug_settings_merge(jsonb,jsonb,boolean)'):
            with self.subTest(function=name):
                row = self.db.value("SELECT jsonb_build_array(pg_get_userbyid(p.proowner),p.prosecdef,p.provolatile,"
                                    "has_function_privilege('public',p.oid,'EXECUTE'),p.proconfig) FROM pg_proc p "
                                    "WHERE p.oid='appointment_system." + name + "'::regprocedure;")
                self.assertEqual(row, ['appointment_system_owner', True, 'i', False,
                                       ['search_path=pg_catalog, appointment_system, pg_temp']])
                for login in LOGINS:
                    if self.db.scalar('SELECT to_regrole(' + literal(login) + ') IS NOT NULL;') == 't':
                        self.assertEqual(self.db.scalar('SELECT has_function_privilege(' + literal(login) +
                                                        ",'appointment_system." + name + "'::regprocedure,'EXECUTE');"),
                                         'f', login)

    def test_one_definition_of_each_and_plain_ascii(self):
        """067 makes each of its functions once, no other file after 065 makes any of them (gains section 12), and it
        is plain ASCII (RD-34)."""
        from pathlib import Path
        folder = Path(__file__).parent.parent / 'engine' / 'appointment_system' / 'migrations'
        own = folder / '067_format_3_site_catalogue.sql'
        text = own.read_text(encoding='ascii')
        others = [path.read_text(encoding='utf-8') for path in sorted(folder.glob('06[6-9]_*.sql')) if path != own]
        for name in ('settings_catalogue_valid', 'public_catalogue_members', 'plug_settings_sections',
                     'plug_settings_projection', 'plug_settings_merge', 'plug_entry_keys'):
            with self.subTest(function=name):
                made = re.compile(r'CREATE (OR REPLACE )?FUNCTION appointment_system\.' + name + r'\(')
                self.assertEqual(len(made.findall(text)), 1)
                self.assertFalse(any(made.search(other) for other in others))


class SaveAndReadSQL(SettingsV3Fixture):
    """The real settings save and the public read (gains section 10.3): what is served, and its revision following a
    switch."""

    def served(self):
        return self.db.value("SELECT appointment_system.public_read_document()->'site_catalogue';"), \
            self.db.value("SELECT appointment_system.public_read_document()->'reviews';")

    def revision(self):
        return self.db.scalar('SELECT revision FROM appointment_system.public_read_state WHERE singleton;')

    def test_a_save_keeps_both_members_and_the_read_serves_them(self):
        self.assertEqual(self.served(), (None, None), 'a document without the members is read as before')
        document = deepcopy(self.document)
        document['site_catalogue'] = [cases.switch(), cases.switch('gift-cards', 'offers', on=False, off_text=cases.PAUSED)]
        document['reviews'] = [cases.review(), cases.review('second', shown=False)]
        self.save(document)
        saved = self.db.value('SELECT appointment_system.current_business();')
        self.assertEqual((saved['site_catalogue'], saved['reviews']), (document['site_catalogue'], document['reviews']))
        catalogue, reviews = self.served()
        self.assertEqual(catalogue, {'online-classes': {'on': True, 'off_text': None},
                                     'gift-cards': {'on': False, 'off_text': cases.PAUSED}})
        self.assertEqual(reviews, [{key: value for key, value in cases.review().items() if key != 'shown'}])
        before = self.revision()
        document['site_catalogue'][0]['on'] = False
        self.save(document)
        self.assertNotEqual(self.revision(), before, 'a switch turned off reaches the website with a new revision')
        self.assertEqual(self.served()[0]['online-classes'], {'on': False, 'off_text': None})

    def test_the_save_refuses_what_the_rules_refuse(self):
        for document in (self.document | {'site_catalogue': []}, self.document | {'reviews': [cases.review(stars=6)]},
                         cases.over_budget()):
            with self.subTest(members=str({k: document.get(k) for k in site_catalogue.MEMBERS})[:80]):
                self.refused('P0422', 'invalid business settings', self.save_statement(document))

    def test_the_largest_document_is_saved(self):
        document = BusinessSettings.parse(largest()).document
        self.save(document)
        saved = self.db.value('SELECT appointment_system.current_business();')
        self.assertEqual(saved['reviews'], document['reviews'])
        self.assertEqual(len(self.served()[1]), site_catalogue.MOST_REVIEWS)


class PlugSaveSQL(PlugFixture):
    """`plug_open` decides each save from the saved document alone (Python bypassed; room map section 9.6 rule 5), and
    the client company identity reads both members whole."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        document = format_3()
        document['site_catalogue'] = [cases.switch(), cases.switch('gift-cards', 'offers', off_text=deepcopy(cases.PAUSED))]
        document['reviews'] = [cases.review(), cases.review('second', shown=False)]
        cls.document = BusinessSettings.parse(document).document
        install(cls.db, cls.declared, cls.document)

    def changed(self, edit):
        document = deepcopy(self.document)
        edit(document)
        return document

    def test_a_website_change_key_flips_only_on_and_shown(self):
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600;')
        website = ['website.change', 'website.see']
        shown = {name: self.document[name] for name in ('version', 'site_catalogue', 'reviews')}
        flipped = deepcopy(shown)
        flipped['site_catalogue'][0]['on'] = False
        flipped['reviews'][1]['shown'] = True
        self.assertEqual(self.open(action='website.save', grants=website, document=flipped)['code'], 'ok')
        for name, edit in (('reworded', lambda d: d['reviews'][0]['text'].update(en='Other words.')),
                           ('added', lambda d: d['site_catalogue'].append(cases.switch('home-visits'))),
                           ('removed', lambda d: d['reviews'].pop()),
                           ('reordered', lambda d: d['site_catalogue'].reverse()),
                           ('regrouped', lambda d: d['site_catalogue'][0].update(group='other'))):
            sent = deepcopy(shown)
            edit(sent)
            with self.subTest(change=name):
                self.assertEqual(self.open(action='website.save', grants=website, document=sent)['code'], 'not_allowed')
                self.assertEqual(self.master(action='website.save', document=self.changed(
                    lambda d: edit({'site_catalogue': d['site_catalogue'], 'reviews': d['reviews']})))['code'], 'ok')
        self.assertEqual(self.open(action='website.save', grants=['website.see', 'fees.change', 'fees.see'],
                                   document=flipped)['code'], 'not_allowed')
        self.assertEqual(self.open(action='fees.save', grants=['fees.change', 'fees.see'], document=flipped)['code'],
                         'not_allowed')
        self.assertEqual(self.master(action='fees.save', document=self.changed(
            lambda d: d['site_catalogue'][0].update(on=False)))['code'], 'not_allowed')

    def test_the_client_identity_reads_both_members_whole(self):
        session = lease(self.db, role='client_owner')[0]
        master = lease(self.db, role='master')[0]
        read = 'SELECT appointment_system.plug_settings({});'
        client = self.db.value(read.format(literal(session)), role=COMPANY)['settings']
        self.assertEqual((client['site_catalogue'], client['reviews']),
                         (self.document['site_catalogue'], self.document['reviews']))
        self.assertEqual(client, settings_projection(self.document))
        self.assertEqual(self.db.value(read.format(literal(master)), role=COMPANY)['settings'], self.document)
