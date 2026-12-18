"""G9, the website's switches and reviews, in Python (contract docs/format-3-gains.md section 10; room map section 9.3;
docs/format-3-site-catalogue.md).

The shared vectors of `tests/fixtures/format-3-gains/catalogue.json` decided by Python (their SQL twin is
`test_sql_site_catalogue`): the settings rules (`site_catalogue.validate_members` through `BusinessSettings.parse`),
the size of the largest document, the member comparison (`plug_features.settings_changes`), a client's merge and read
(`owner_operations.merge_settings` / `settings_projection` through `site_catalogue.merge_client` / `client_members`)
and the plug's `website.save` deciding each save for each kind of key. Invented data only.
"""
import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from appointment_system import owner_operations as owner, site_catalogue
from appointment_system.errors import Rejected
from appointment_system.plug_catalogue import FEATURES
from appointment_system.plug_features import allowed, as_json, require, settings_changes
from appointment_system.plug_token import PlugRefused
from appointment_system.serialization import MAX_DOCUMENT_BYTES, canonical
from appointment_system.settings import BusinessSettings
from . import site_catalogue_cases as cases

FILE = Path(__file__).parent / 'fixtures' / 'format-3-gains' / cases.FILE
VECTORS = json.loads(FILE.read_text(encoding='utf-8'))
WEBSITE_KEY = frozenset({'website.see', 'website.change'})


def answer(document):
    """Python's answer to a document: (valid, the field it names)."""
    try:
        BusinessSettings.parse(document)
        return True, None
    except Rejected as refusal:
        return False, refusal.fields[0]


def largest():
    return cases.document() | deepcopy(VECTORS['largest'])


def words(members):
    """The words budget's count, written out from the contract (a check on `site_catalogue.written`'s sum)."""
    total = 0
    for item in members.get('site_catalogue', []):
        total += sum(site_catalogue.written(text) for text in item['label'].values())
        total += sum(site_catalogue.written(text) for text in (item['off_text'] or {}).values())
    for item in members.get('reviews', []):
        total += site_catalogue.written(item['name']) + (site_catalogue.written(item['place']) if item['place'] else 0)
        total += sum(site_catalogue.written(text) for text in item['text'].values())
    return total


def served(document):
    """What the public read serves of G9, written out from the contract (gains section 10.3)."""
    result = {}
    if isinstance(document.get('site_catalogue'), list):
        result['site_catalogue'] = {item['key']: {'on': item['on'], 'off_text': None if item['on'] else item['off_text']}
                                    for item in document['site_catalogue']}
    if isinstance(document.get('reviews'), list):
        result['reviews'] = [{key: value for key, value in item.items() if key != 'shown'}
                             for item in document['reviews'] if item['shown']]
    return result


class SharedVectors(TestCase):
    def test_the_file_is_the_builder_s(self):
        self.assertEqual(FILE.read_text(encoding='utf-8'), cases.rendered())

    def test_every_document_is_decided_as_the_file_says(self):
        self.assertGreaterEqual(len(VECTORS['documents']), 60)
        for case in VECTORS['documents']:
            with self.subTest(case=case['name']):
                self.assertEqual(answer(cases.case_document(case)), (case['valid'], case['field']))

    def test_the_vectors_cover_both_members_both_ways(self):
        decided = {(case['field'], case['valid']) for case in VECTORS['documents']}
        for field in ('site_catalogue', 'reviews', 'control_characters'):
            self.assertIn((field, False), decided)
        valid = [case for case in VECTORS['documents'] if case['valid']]
        self.assertTrue(any('site_catalogue' in case['members'] for case in valid))
        self.assertTrue(any('reviews' in case['members'] for case in valid))
        self.assertTrue(any(case['base'] == 'en' for case in valid))
        names = [case['name'] for case in VECTORS['documents']]
        self.assertEqual(len(names), len(set(names)))

    def test_the_builder_refuses_a_case_it_cannot_store(self):
        with self.assertRaises(ValueError):
            cases._doc('a member removed', {key: value for key, value in cases.document().items() if key != 'offers'}, False)
        with self.assertRaises(ValueError):
            cases._fill([3, 3], 7)


class Size(TestCase):
    """Gains section 10.3: the largest document the rules admit, Hindi and English, under 131,072 bytes."""

    def test_the_largest_document_is_valid_and_under_the_limit(self):
        document = largest()
        self.assertEqual(answer(document), (True, None))
        self.assertEqual(len(document['site_catalogue']), site_catalogue.MOST_SWITCHES)
        self.assertEqual(len(document['reviews']), site_catalogue.MOST_REVIEWS)
        self.assertEqual(words(document), site_catalogue.WORDS_BUDGET)
        self.assertEqual(VECTORS['largest_words'], site_catalogue.WORDS_BUDGET)
        self.assertTrue(all(len(item['key']) == 40 and item['off_text'] for item in document['site_catalogue']))
        self.assertTrue(all(len(item['id']) == 80 and item['place'] and item['stars'] for item in document['reviews']))
        languages = {language for item in document['reviews'] for language in item['text']}
        self.assertEqual(languages, {'hi', 'en'})
        self.assertTrue(any('"' in text for item in document['reviews'] for text in item['text'].values()))
        size = len(canonical(document))
        self.assertLess(size, MAX_DOCUMENT_BYTES)
        members = len(canonical({name: document[name] for name in site_catalogue.MEMBERS}))
        # The two members at their largest leave the rest of the document about 50,000 bytes.
        self.assertLess(members, 81000)

    def test_one_byte_more_is_refused_by_the_budget(self):
        document = cases.over_budget()
        self.assertEqual(words(document), site_catalogue.WORDS_BUDGET + 1)
        self.assertLess(len(canonical(document)), MAX_DOCUMENT_BYTES)
        self.assertEqual(answer(document), (False, 'catalogue_size'))

    def test_every_item_at_its_own_limit_is_refused_by_the_budget_first(self):
        document = cases.every_limit()
        with self.assertRaises(Rejected) as refusal:
            site_catalogue.validate_members(document, ['hi', 'en'])
        self.assertEqual(refusal.exception.fields, ('catalogue_size',))
        # The whole document is past the document's own limit too, which the parser meets first.
        self.assertEqual(answer(document), (False, 'settings'))

    def test_a_text_is_counted_as_written(self):
        self.assertEqual(site_catalogue.written('ab'), 2)
        self.assertEqual(site_catalogue.written('क'), 3)
        self.assertEqual(site_catalogue.written('a"b\\'), 6)

    def test_the_builder_s_texts_keep_their_own_limits(self):
        self.assertEqual(cases._words(2, hindi=True), '"')
        self.assertEqual(cases._words(4, hindi=True), 'कe')
        self.assertEqual(cases._words(3, hindi=False), 'eee')
        self.assertEqual(cases._words(5, hindi=False), 'Q"ee')


class Members(TestCase):
    def test_validate_members_alone(self):
        site_catalogue.validate_members({}, ['en'])
        site_catalogue.validate_members({'site_catalogue': [cases.switch(label={'en': 'Classes'})]}, ['en'])
        for name in site_catalogue.MEMBERS:
            with self.subTest(member=name), self.assertRaises(Rejected) as refusal:
                site_catalogue.validate_members({name: []}, ['en'])
            self.assertEqual(refusal.exception.fields, (name,))

    def test_the_client_reads_both_members_whole(self):
        document = cases.document(site_catalogue=[cases.switch()], reviews=[cases.review()])
        self.assertEqual(site_catalogue.client_members(document),
                         {'site_catalogue': document['site_catalogue'], 'reviews': document['reviews']})
        self.assertEqual(site_catalogue.client_members(cases.document()), {})
        read = site_catalogue.client_members(document)
        read['reviews'][0]['shown'] = False
        self.assertTrue(document['reviews'][0]['shown'], 'a copy, never the saved document itself')

    def test_the_projection_shows_them_to_the_website_screen_only(self):
        document = cases.document(site_catalogue=[cases.switch()], reviews=[cases.review()])
        for screens in (None, frozenset({'website.see'}), frozenset({'website.see', 'fees.see'})):
            projected = owner.settings_projection(document, screens)
            self.assertEqual((projected['site_catalogue'], projected['reviews']),
                             (document['site_catalogue'], document['reviews']))
        fees = owner.settings_projection(document, frozenset({'fees.see'}))
        self.assertNotIn('site_catalogue', fees)
        self.assertNotIn('reviews', fees)
        self.assertNotIn('reviews', owner.settings_projection(cases.document()))

    def test_every_merge_vector(self):
        for case in VECTORS['merges']:
            with self.subTest(case=case['name']):
                self.assertEqual(site_catalogue.merge_client(case['saved'], case['sent']), case['members'])
                merged = owner.merge_settings(case['saved'], case['sent'], whole=False)
                self.assertEqual({name: merged[name] for name in site_catalogue.MEMBERS if name in merged}, case['members'])
        saved = cases.document(reviews=[cases.review()])
        sent = {'reviews': [cases.review(shown=False)]}
        merged = owner.merge_settings(saved, sent, whole=False)
        sent['reviews'][0]['shown'] = True
        self.assertFalse(merged['reviews'][0]['shown'], 'a copy of what was sent')
        self.assertEqual(owner.merge_settings(saved, {'version': 3}, whole=True), {'version': 3})

    def test_every_public_vector_follows_the_contract(self):
        for case in VECTORS['public']:
            with self.subTest(case=case['name']):
                self.assertEqual(served(case['document']), case['served'])


class Comparison(TestCase):
    """Room map section 9.3's G9 rows in `plug_features` (062's sections table, G9 joined in 067)."""

    def test_every_comparison_vector(self):
        self.assertGreaterEqual(len(VECTORS['comparisons']), 30)
        for vector in VECTORS['comparisons']:
            with self.subTest(vector['name']):
                self.assertEqual(as_json(settings_changes(vector['old'], vector['new'])), vector['expect'])

    def test_who_may_save_each_comparison(self):
        """The master may make every change through website.save alone; a website.change key only a switch's `on` or
        a review's `shown`; a key without website.change none of them."""
        for vector in VECTORS['comparisons']:
            changes = settings_changes(vector['old'], vector['new'])
            members = [tuple(pair) for pair in vector['expect']['members']]
            with self.subTest(vector['name']):
                only_website = all(action == 'website.save' for action, _ in members)
                self.assertEqual(allowed(changes, 'website.save', None), only_website)
                self.assertEqual(allowed(changes, 'website.save', WEBSITE_KEY),
                                 only_website and all(feature == 'website.change' for _, feature in members))
                self.assertEqual(allowed(changes, 'website.save', frozenset(FEATURES) - {'website.change'}),
                                 not members)
                if members and only_website:
                    self.assertFalse(allowed(changes, 'fees.save', None))

    def test_a_client_save_end_to_end(self):
        """What the plug's website.save does for a client key: merge what it sent over the saved document, compare,
        allow, then parse."""
        saved = cases.document(site_catalogue=[cases.switch(), cases.switch('gift-cards', 'offers')],
                               reviews=[cases.review(), cases.review('second', shown=False)])
        shown = owner.settings_projection(saved, frozenset({'website.see'}))
        shown['site_catalogue'][1]['on'] = False
        shown['reviews'][1]['shown'] = True
        merged = owner.merge_settings(saved, shown, whole=False)
        require(settings_changes(saved, merged), 'website.save', WEBSITE_KEY)
        self.assertEqual(BusinessSettings.parse(merged).document['reviews'][1]['shown'], True)
        reworded = deepcopy(shown)
        reworded['reviews'][0]['text']['en'] = 'Changed words.'
        with self.assertRaises(PlugRefused) as refused:
            require(settings_changes(saved, owner.merge_settings(saved, reworded, whole=False)), 'website.save', WEBSITE_KEY)
        self.assertEqual(refused.exception.code, 'not_allowed')
        added = deepcopy(shown)
        added['site_catalogue'].append(cases.switch('home-visits'))
        with self.assertRaises(PlugRefused):
            require(settings_changes(saved, owner.merge_settings(saved, added, whole=False)), 'website.save', WEBSITE_KEY)
        whole = deepcopy(saved)
        whole['site_catalogue'].append(cases.switch('home-visits'))
        whole['reviews'][0]['text']['en'] = 'Changed words.'
        require(settings_changes(saved, owner.merge_settings(saved, whole, whole=True)), 'website.save', None)
        with self.assertRaises(PlugRefused):
            require(settings_changes(saved, merged), 'fees.save', None)
