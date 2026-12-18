"""Tests owed by P4 (register `2026-11-24-v2-p4-end/tests-owed.md`) for the message pack in Python (chunk 03, lane T2).

Ledger rows paid here: C1 (`message_pack.parse` refusals, `PackInvalid.where`, `from_store` caching), C3 (registration
digests, Python side), E1 (the toolbox), E2 (`state_key` / `state_from_key`), E3 (every value builder field), E4
(`render` per channel and every `NotSendable`), E5 (the email frame), O3 M2 (a forged WhatsApp digest) and M10 (the
pack cache across revisions). The pack is `tests/owed_message_pack.py`'s synthetic one; no database.
"""
from copy import deepcopy
import hashlib
import re
import unittest

from appointment_system import message_pack as mp
from appointment_system.message_layout import email_html
from . import owed_message_pack as packs
from .owed_facts import EARLIER, EARLIER_END, MEET, NUMBER, booking, contact, facts, interest_facts, job, seller

NBSP = ' '


def parsed(pack=None, revision=None):
    return mp.parse(pack or packs.build(), revision=revision)


def refused_where(test, pack):
    with test.assertRaises(mp.PackInvalid) as caught:
        mp.parse(packs.redigest(pack))
    return caught.exception.where


def first(pack, prefix):
    return next(key for key in pack['templates'] if key.startswith(prefix))


class Parse(unittest.TestCase):
    """C1: every refusal path of `message_pack.parse`; `where` names the place, never a value."""

    def test_the_built_pack_parses_with_both_languages_every_kind_and_the_calendar(self):
        pack = parsed(revision=7)
        self.assertEqual(pack.languages, ('en', 'hi'))
        self.assertEqual(set(pack.kinds), {k[0] for k in packs.KINDS})
        self.assertEqual(pack.revision, 7)
        for language in ('en', 'hi'):
            self.assertIn('cal|calendar|' + language + '|-', pack.index)

    def test_the_top_level_keys_must_be_exactly_the_twenty(self):
        pack = packs.build()
        self.assertEqual(len(mp.TOP_KEYS), 20)
        for key in sorted(mp.TOP_KEYS - {'digest'}):
            changed = deepcopy(pack)
            del changed[key]
            self.assertEqual(refused_where(self, changed), 'keys', key)
        extra = deepcopy(pack)
        extra['extra'] = 1
        self.assertEqual(refused_where(self, extra), 'keys')

    def test_format_digest_and_size(self):
        pack = packs.build()
        wrong = deepcopy(pack)
        wrong['format'] = 2
        self.assertEqual(refused_where(self, wrong), 'format')
        wrong['format'] = True  # a boolean is not the integer 1
        self.assertEqual(refused_where(self, wrong), 'format')
        stale = deepcopy(pack)
        stale['brand']['en'] = 'Another name'  # changed after the digest was made
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(stale)
        self.assertEqual(caught.exception.where, 'digest')
        upper = deepcopy(pack)
        upper['digest'] = pack['digest'].upper()
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(upper)
        self.assertEqual(caught.exception.where, 'digest')
        big = deepcopy(pack)
        big['smsLinks'] = ['x' * 400] * 2700  # past 1 MiB once canonical
        self.assertGreater(len(mp.canonical(big)), mp.MAX_PACK)
        self.assertEqual(refused_where(self, big), 'size')

    def test_each_table_s_key_set(self):
        pack = packs.build()
        cases = {
            'site': lambda p: p.__setitem__('site', 'http://practice.example.test'),
            'languages': lambda p: p.__setitem__('languages', ['en', 'en']),
            'brand': lambda p: p['brand'].pop('hi'),
            'links': lambda p: p['links']['meet'].__setitem__('en', 'https://meet.google.com/{a}{b}'),
            'limits': lambda p: p['limits'].pop('mailPre'),
            'kinds': lambda p: p.__setitem__('kinds', []),
            'kinds[]': lambda p: p['kinds'][0].__setitem__('extra', 1),
            'kinds[].id': lambda p: p['kinds'][1].__setitem__('id', p['kinds'][0]['id']),
            'kinds[].channels': lambda p: p['kinds'][0].__setitem__('channels', ['email', 'whatsapp']),
            'vars[].name': lambda p: p['vars'].append(dict(p['vars'][0])),
            'vars[].alt': lambda p: p['vars'][0].__setitem__('alt', {'unknown': 3}),
            'formats.en.timeBounds': lambda p: p['formats']['en'].__setitem__('timeBounds', [12, 17, 20]),
            'formats.hi.names': lambda p: p['formats']['hi']['dayFull'].pop(),
            'people': lambda p: p['people'].__setitem__('Asha', p['people']['asha']),
            'cal': lambda p: p['cal']['en'].pop('iAlarm'),
            'foot': lambda p: p['foot'].pop('en'),
            'mailFoot': lambda p: p['mailFoot']['hi'].pop('whyH'),
            'facts': lambda p: p['facts'].__setitem__('officerEmail', 'not an address'),
            'courses': lambda p: p['courses']['intro-course'].pop('short'),
        }
        for where, change in cases.items():
            changed = deepcopy(pack)
            change(changed)
            self.assertEqual(refused_where(self, changed), where, where)

    def test_template_keys_and_gaps_are_recomputed(self):
        pack = packs.build()
        key = first(pack, 'booking.sms.en.')
        renamed = deepcopy(pack)
        renamed['templates'][key[:-12] + '0' * 12] = renamed['templates'].pop(key)
        self.assertEqual(refused_where(self, renamed), 'templates.' + key[:-12] + '0' * 12 + '.key')
        reworded = deepcopy(pack)
        reworded['templates'][key]['text'] += ' More words.'
        self.assertEqual(refused_where(self, reworded), 'templates.' + key + '.key')
        gaps = deepcopy(pack)
        gaps['templates'][key]['gaps'] = list(reversed(gaps['templates'][key]['gaps']))
        self.assertEqual(refused_where(self, gaps), 'templates.' + key + '.gaps')

    def test_every_gap_must_be_a_known_variable(self):
        pack = packs.build()
        pack['vars'] = [v for v in pack['vars'] if v['name'] != 'when']
        self.assertTrue(refused_where(self, pack).endswith('.gaps'))

    def test_the_submit_forms_are_recomputed_and_submit_equals_submit_form(self):
        pack = packs.build()
        sms = first(pack, 'booking.sms.en.')
        changed = deepcopy(pack)
        changed['templates'][sms]['submit'] = changed['templates'][sms]['text']
        self.assertEqual(refused_where(self, changed), 'templates.' + sms + '.submit')
        digest = deepcopy(pack)
        digest['templates'][sms]['submit_digest'] = '0' * 64
        self.assertEqual(refused_where(self, digest), 'templates.' + sms + '.submit')
        self.assertEqual(pack['templates'][sms]['submit'].count('{#var#}'), len(pack['templates'][sms]['gaps']))
        header = first(pack, 'booking.whatsapp.en.')
        wa = deepcopy(pack)
        wa['templates'][header]['submit'] = 'Booking {{2}}'
        where = refused_where(self, wa)
        self.assertTrue(where.startswith('templates.booking.whatsapp.en.') and where.endswith('.submit'), where)
        email = first(pack, 'booking.email.en.')
        mail = deepcopy(pack)
        mail['templates'][email]['submit'] = 'x'
        self.assertEqual(refused_where(self, mail), 'templates.' + email + '.submit')

    def test_index_parts_in_order_and_the_required_parts(self):
        pack = packs.build()
        entry = 'booking|email|en|online'
        swapped = deepcopy(pack)
        swapped['index'][entry] = [swapped['index'][entry][1], swapped['index'][entry][0]] + swapped['index'][entry][2:]
        self.assertEqual(refused_where(self, swapped), 'index.' + entry + '.parts')
        missing = deepcopy(pack)
        missing['index'][entry] = [k for k in missing['index'][entry] if missing['templates'][k]['part'] != 'foot']
        self.assertEqual(refused_where(self, missing), 'index.' + entry + '.parts')
        sms = 'booking|sms|en|online'
        other = deepcopy(pack)
        other['index'][sms] = other['index']['booking|sms|en|direct'] + other['index'][sms]
        self.assertEqual(refused_where(self, other), 'index.' + sms + '.parts')
        unknown_state = deepcopy(pack)
        unknown_state['index']['booking|sms|en|birth+online'] = unknown_state['index'][sms]
        self.assertEqual(refused_where(self, unknown_state), 'index.booking|sms|en|birth+online.state')
        unordered = deepcopy(pack)
        unordered['index']['bookingTeacher|sms|en|online+birth'] = unordered['index'].pop('bookingTeacher|sms|en|birth+online')
        self.assertEqual(refused_where(self, unordered), 'index.bookingTeacher|sms|en|online+birth.state')
        cal = deepcopy(pack)
        del cal['index']['cal|calendar|hi|-']
        self.assertEqual(refused_where(self, cal), 'index.cal')
        absent = deepcopy(pack)
        absent['index'][entry] = absent['index'][entry] + ['booking.email.en.ffffffffffff']
        self.assertEqual(refused_where(self, absent), 'index.' + entry + '.templates')

    def test_registration_shapes(self):
        pack = packs.build()
        body = next(k for k, v in pack['registered'].items() if v['whatsapp'])
        sms = next(k for k, v in pack['registered'].items() if v['sms'])
        cases = [(body, lambda e: e['whatsapp'].__setitem__('name', 'Has Capitals')),
                 (body, lambda e: e['whatsapp'].__setitem__('language', 'english')),
                 (body, lambda e: e.__setitem__('sms', {'flow_id': 'x', 'digest': '0' * 64})),
                 (sms, lambda e: e['sms'].__setitem__('flow_id', 'has space')),
                 (sms, lambda e: e['sms'].pop('digest'))]
        for key, change in cases:
            changed = deepcopy(pack)
            change(changed['registered'][key])
            self.assertEqual(refused_where(self, changed), 'registered.' + key)
        header = first(pack, 'booking.whatsapp.en.')
        not_a_body = deepcopy(pack)
        not_a_body['registered'][header] = {'whatsapp': None, 'sms': None}
        self.assertEqual(refused_where(self, not_a_body), 'registered.' + header)

    def test_where_never_carries_a_value(self):
        pack = packs.build()
        hidden = 'value-that-must-not-leak-7f3a'
        pack['brand']['en'] = hidden + '\x01'
        where = refused_where(self, pack)
        self.assertEqual(where, 'brand')
        self.assertNotIn(hidden, where)
        self.assertNotIn(hidden, str(mp.PackInvalid(where)))
        # A key is cut to 80 characters, so a long key cannot carry a long value either.
        long_key = deepcopy(packs.build())
        long_key['templates']['x' * 200] = long_key['templates'][first(long_key, 'booking.sms.en.')]
        self.assertLessEqual(len(refused_where(self, long_key)), len('templates.') + 80 + len('.key'))

    def test_any_other_shape_fault_is_shape(self):
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(None)
        self.assertEqual(caught.exception.where, 'keys')
        pack = packs.build()
        pack['templates'] = []  # not a mapping
        self.assertEqual(refused_where(self, pack), 'templates')
        broken = packs.build()
        broken['vars'][0] = None
        self.assertEqual(refused_where(self, broken), 'vars[]')
        with self.assertRaises(mp.PackInvalid):
            mp.parse(packs.build(), revision=0)


class FromStore(unittest.TestCase):
    """C1 `from_store` caching by revision and digest; O3 M10 the cache across revisions."""

    def setUp(self):
        mp._parsed.clear()
        self.addCleanup(mp._parsed.clear)

    def test_one_parse_per_revision_and_digest(self):
        pack = packs.build()
        row = {'revision': 3, 'digest': pack['digest'], 'pack': pack}
        first_seen = mp.from_store(row)
        self.assertIs(mp.from_store(dict(row)), first_seen)
        self.assertEqual(first_seen.revision, 3)
        self.assertIsNone(mp.from_store(None))
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.from_store({'revision': 3, 'pack': pack})
        self.assertEqual(caught.exception.where, 'store')

    def test_a_digest_that_is_not_the_pack_s_is_refused(self):
        pack = packs.build()
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.from_store({'revision': 1, 'digest': '0' * 64, 'pack': pack})
        self.assertEqual(caught.exception.where, 'store')
        self.assertEqual(mp._parsed, {})

    def test_a_new_revision_gets_its_own_pack_and_at_most_four_are_kept(self):
        older = packs.build()
        newer = packs.build(languages=('en', 'hi'))
        newer['brand']['en'] = 'Example Practice Two'
        packs.redigest(newer)
        one = mp.from_store({'revision': 1, 'digest': older['digest'], 'pack': older})
        two = mp.from_store({'revision': 2, 'digest': newer['digest'], 'pack': newer})
        self.assertIsNot(one, two)
        self.assertEqual((one.brand['en'], two.brand['en']), ('Example Practice', 'Example Practice Two'))
        self.assertIs(mp.from_store({'revision': 1, 'digest': older['digest'], 'pack': older}), one)
        for revision in (3, 4, 5):
            mp.from_store({'revision': revision, 'digest': older['digest'], 'pack': older})
        self.assertEqual(len(mp._parsed), 4)
        self.assertNotIn((1, older['digest']), mp._parsed)  # the oldest left first

    def test_pack_row_reads_the_payload_s_revision_else_the_current(self):
        calls = []

        class Store:
            def message_pack_at(self, revision):
                calls.append(('at', revision))
                return 'at'

            def message_pack_current(self):
                calls.append(('current',))
                return 'current'
        self.assertEqual(mp.pack_row(Store(), {'pack_revision': 4}), 'at')
        self.assertEqual(mp.pack_row(Store(), {'pack_revision': '4'}), 'current')
        self.assertEqual(mp.pack_row(Store(), None), 'current')
        self.assertEqual(calls, [('at', 4), ('current',), ('current',)])


class Registration(unittest.TestCase):
    """C3 (Python side) and O3 M2: sendable only while the registered digest is the current wording's."""

    def test_a_registered_body_answers_its_record(self):
        pack = parsed()
        body = pack.templates[pack.index['booking|whatsapp|en|online'][1]]
        self.assertEqual(body.part, 'body')
        self.assertEqual(pack.registration(body)['digest'], body.submit_digest)
        sms = pack.templates[pack.index['booking|sms|hi|direct'][0]]
        self.assertEqual(pack.registration(sms)['flow_id'][:4], 'flow')

    def test_a_word_change_leaves_it_unregistered(self):
        raw = packs.build()
        key = raw['index']['booking|sms|en|online'][0]
        record = raw['registered'].pop(key)
        item = raw['templates'].pop(key)
        new_key, new_item = packs.template(item['kind'], 'sms', 'body', 'en', item['text'] + ' Thank you.')
        raw['templates'][new_key] = new_item
        raw['index']['booking|sms|en|online'] = [new_key]
        raw['registered'][new_key] = {'whatsapp': None, 'sms': record['sms']}  # the old approval, old digest
        pack = parsed(packs.redigest(raw))
        self.assertNotEqual(record['sms']['digest'], new_item['submit_digest'])
        self.assertIsNone(pack.registration(pack.templates[new_key]))
        with self.assertRaises(mp.NotSendable) as caught:
            mp.render(pack, job('booking', 'sms', 'en', 'online'))
        self.assertEqual(caught.exception.reason, 'template_unregistered')

    def test_the_whatsapp_body_s_digest_covers_header_footer_and_buttons(self):
        raw = packs.build()
        entry = 'booking|whatsapp|en|online'
        keys = raw['index'][entry]
        footer = next(k for k in keys if raw['templates'][k]['part'] == 'footer')
        item = raw['templates'].pop(footer)
        new_key, new_item = packs.template('booking', 'whatsapp', 'footer', 'en', item['text'] + ' Team')
        raw['templates'][new_key] = new_item
        raw['index'][entry] = [new_key if k == footer else k for k in keys]
        # The body keeps its old submit_digest: the recomputed whole-message digest no longer matches (M2).
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'index.' + entry + '.submit_digest')

    def test_a_forged_body_digest_refuses_the_pack(self):
        raw = packs.build()
        entry = 'booking|whatsapp|hi|direct'
        body = next(k for k in raw['index'][entry] if raw['templates'][k]['part'] == 'body')
        item = raw['templates'].pop(body)
        forged = hashlib.sha256(b'forged').hexdigest()
        new_key, new_item = packs.template('booking', 'whatsapp', 'body', 'hi', item['text'], digest=forged)
        raw['templates'][new_key] = new_item
        raw['index'][entry] = [new_key if k == body else k for k in raw['index'][entry]]
        raw['registered'][new_key] = raw['registered'].pop(body)
        raw['registered'][new_key]['whatsapp']['digest'] = forged
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'index.' + entry + '.submit_digest')


class Toolbox(unittest.TestCase):
    """E1: the toolbox port, measured in UTF-16 code units as the website measures them."""

    def test_holds_and_all_hold_for_every_condition(self):
        state = {'pay': 'direct', 'other': True, 'birth': False, 'course': True, 'form': 'nokeys', 'meeting': 'phone',
                 'wa': True}
        expected = {'online': False, 'direct': True, 'self': False, 'other': True, 'birth': False, 'nobirth': True,
                    'course': True, 'nocourse': False, 'account': True, 'nokeys': True, 'refused': False,
                    'meetwait': False, 'meet': False, 'phone': True, 'visit': False, 'wa': True, 'email': False}
        for name, value in expected.items():
            self.assertIs(mp.holds(name, state), value, name)
            self.assertIs(mp.holds('!' + name, state), not value, name)
        self.assertTrue(mp.all_hold('direct,other,!birth', state))
        self.assertFalse(mp.all_hold('direct,birth', state))
        self.assertTrue(mp.holds('online', {}))  # no pay key: online

    def test_cond_and_keep_lines(self):
        state = {'pay': 'online', 'birth': True}
        self.assertEqual(mp.cond('?online|Paid.', state), 'Paid.')
        self.assertIsNone(mp.cond('?direct|Pay her.', state))
        self.assertEqual(mp.cond('Plain line', state), 'Plain line')
        self.assertIsNone(mp.cond(None, state))
        text = 'Hello\n?direct|Pay her.\n?online,birth|Birth kept.\n\n\n\nBye\n?online|\n'
        self.assertEqual(mp.keep_lines(text, state), 'Hello\nBirth kept.\n\nBye')

    def test_flat_takes_breaks_tabs_and_runs_away(self):
        self.assertEqual(mp.flat('  One\nTwo\t\tthree    four\r\n '), 'One Two three four')
        self.assertEqual(mp.flat(None), '')
        self.assertEqual(mp.flat('　Wide　'), 'Wide')  # JavaScript's trim, not Python's
        with self.assertRaises(TypeError):
            mp.flat(5)

    def test_fill_keeps_an_unknown_gap_and_flattens_values(self):
        self.assertEqual(mp.fill('Hi {name}, {unknown}.', {'name': 'A\nB'}, {}), 'Hi A B, {unknown}.')
        self.assertEqual(mp.fill('Hi {name}.', {'name': None}, {}), 'Hi {name}.')
        self.assertEqual(mp.fill(None, {}, {}), '')

    def test_submit_forms(self):
        self.assertEqual(mp.submit_form('{a} and {b} and {a}', 'wa'), '{{1}} and {{2}} and {{1}}')
        self.assertEqual(mp.submit_form('{a} and {b} and {a}', 'sms'), '{#var#} and {#var#} and {#var#}')

    def test_utf16_lengths_and_never_splitting_a_surrogate_pair(self):
        self.assertEqual(mp.js_len('a😀'), 3)
        self.assertEqual(mp.js_head('😀😀😀', 3), '😀')
        self.assertEqual(mp.js_head('😀😀😀', 4), '😀😀')
        self.assertEqual(mp.js_head('abc', 0), '')

    def test_gsm_and_sms_part_counts(self):
        self.assertEqual(mp.sms_count('a' * 160), {'n': 160, 'gsm': True, 'parts': 1})
        self.assertEqual(mp.sms_count('a' * 161), {'n': 161, 'gsm': True, 'parts': 2})
        self.assertEqual(mp.sms_count('a' * 307), {'n': 307, 'gsm': True, 'parts': 3})
        self.assertEqual(mp.sms_count('€' * 80), {'n': 160, 'gsm': True, 'parts': 1})  # an escape counts two
        self.assertEqual(mp.sms_count('स' * 70), {'n': 70, 'gsm': False, 'parts': 1})
        self.assertEqual(mp.sms_count('स' * 71), {'n': 71, 'gsm': False, 'parts': 2})
        self.assertEqual(mp.sms_count('😀' * 35), {'n': 70, 'gsm': False, 'parts': 1})
        self.assertEqual(mp.sms_count('😀' * 36), {'n': 72, 'gsm': False, 'parts': 2})

    def test_prep_cuts_to_len_wa_cut_and_the_sms_value(self):
        pack = parsed()
        cut = mp.prep(pack, {'name': 'Bhagyashree Lakshmi'}, 'other', 'en', {})
        self.assertEqual(cut['name'], 'Bhagyashree…')
        self.assertEqual(mp.js_len(cut['name']), 12)
        emoji = mp.prep(pack, {'name': '😀' * 20}, 'other', 'en', {})
        self.assertEqual(emoji['name'], '😀' * 5 + '…')
        service = 'First consultation about the stars and planets'
        self.assertEqual(mp.prep(pack, {'service': service}, 'other', 'en', {})['service'], service)  # len 80
        self.assertEqual(mp.prep(pack, {'service': service}, 'wa', 'en', {})['service'], 'First consultation about the…')
        # The `alt` length holds for a direct booking (40), then the WhatsApp cut at a word (30).
        self.assertEqual(mp.prep(pack, {'service': service}, 'other', 'en', {'pay': 'direct'})['service'],
                         'First consultation about the stars and…')
        sms = mp.prep(pack, {'learnerFull': 'x' * 40, 'astro': 'Asha' + NBSP + 'ji'}, 'sms', 'en', {})
        self.assertEqual(sms, {'learnerFull': 'x' * 29 + '...', 'astro': 'Asha ji'})
        self.assertEqual(mp.prep(pack, {'learnerFull': 'x' * 40}, 'sms', 'hi', {})['learnerFull'], 'x' * 29 + '…')

    def test_text_fills_after_prep_and_sms_has_plain_spaces(self):
        pack = parsed()
        self.assertEqual(mp.text(pack, 'Dear {name} ({mobile})', 'sms', 'en',
                                 {'name': 'Synthetic', 'mobile': '+91' + NBSP + '98765'}, {}), 'Dear Synthetic (+91 98765)')
        self.assertEqual(mp.text(pack, 'Dear {name}', 'other', 'en', {'name': 'Synthetic'}, {}), 'Dear Synthetic')


class States(unittest.TestCase):
    """E2: `state_key` / `state_from_key` for every kind; the recorded state is never re-derived."""

    def test_every_recorded_state_of_every_kind_reads_back_to_itself(self):
        pack = parsed()
        seen = 0
        for entry in pack.index:
            kind_id, _channel, _language, key = entry.split('|')
            if kind_id == 'cal':
                continue
            kind = pack.kinds[kind_id]
            state = mp.state_from_key(kind, key)
            self.assertEqual(set(state), set(kind.states))
            self.assertEqual(mp.state_key(kind, state), key)
            seen += 1
        self.assertGreater(seen, 100)

    def test_the_booleans_and_forms_read_back(self):
        kinds = {item['id']: mp.Kind(item['id'], item['to'], tuple(item['channels']), item['grid'], tuple(item['states']))
                 for item in packs.build()['kinds']}
        self.assertEqual(mp.state_from_key(kinds['bookingTeacher'], 'birth+direct'), {'pay': 'direct', 'birth': True})
        self.assertEqual(mp.state_from_key(kinds['enqAck'], 'nocourse'), {'course': False})
        self.assertEqual(mp.state_from_key(kinds['teamNotice'], 'account+nokeys'), {'form': 'nokeys'})
        self.assertEqual(mp.state_from_key(kinds['teamNotice'], 'meetwait'), {'form': 'meetwait'})
        self.assertEqual(mp.state_from_key(kinds['code'], '-'), {})
        every = mp.Kind('every', 'visitor', ('email',), 'booking_new',
                        ('pay', 'other', 'birth', 'wa', 'pair', 'ask', 'email', 'q', 'topics', 'note', 'course', 'meeting'))
        state = mp.state_from_key(every, 'ask+birth+course+online+other+pair+phone+q')
        self.assertEqual(state, {'pay': 'online', 'other': True, 'birth': True, 'wa': False, 'pair': True, 'ask': True,
                                 'email': False, 'q': True, 'topics': False, 'note': False, 'course': True,
                                 'meeting': 'phone'})
        self.assertEqual(mp.state_from_key(every, 'nobirth+nocourse+online+self')['meeting'], None)

    def test_impossible_states_are_refused(self):
        kinds = {item['id']: mp.Kind(item['id'], item['to'], tuple(item['channels']), item['grid'], tuple(item['states']))
                 for item in packs.build()['kinds']}
        every = mp.Kind('every', 'visitor', ('email',), 'booking_new', ('pay', 'meeting', 'other'))
        for kind, key in ((kinds['booking'], 'direct+online'), (kinds['booking'], '-'), (kinds['booking'], 'birth+online'),
                          (kinds['teamNotice'], 'refused'), (kinds['teamNotice'], 'account+meetwait'),
                          (kinds['enqAck'], 'course+nocourse'), (every, 'meet+online+phone+self'),
                          (every, 'online+self+other'), (kinds['code'], 'online')):
            with self.assertRaises(mp.PackInvalid, msg=key):
                mp.state_from_key(kind, key)

    def test_render_uses_the_recorded_state_not_the_facts(self):
        pack = parsed()
        online_booking = facts()  # payment_method online
        made = mp.render(pack, job('booking', 'sms', 'en', 'direct', snapshot=online_booking))
        self.assertIn('paid to her directly', made['text'])
        self.assertIn('Rs 600 to Asha', made['text'])
        made = mp.render(pack, job('booking', 'sms', 'en', 'online', snapshot=facts(booking=booking(payment_method='direct'))))
        self.assertIn('Rs 600, paid', made['text'])


class Values(unittest.TestCase):
    """E3: every value builder field in both languages, as the control room writes them."""

    def setUp(self):
        self.pack = parsed()

    def test_day_time_and_when_in_both_languages(self):
        en = mp.booking_values(self.pack, facts(), 'en', 'email', {'pay': 'online'})
        self.assertEqual((en['day'], en['time'], en['when']),
                         ('Thursday 17 December', '9:30 am', 'Thursday 17 December, 9:30 am'))
        self.assertEqual((en['newDay'], en['newWhen'], en['newShort']),
                         ('Thursday 17 December', 'Thursday 17 December, 9:30 am', 'Thu 17 Dec, 9:30 am'))
        self.assertNotIn('short', en)  # only the new time has a short form
        hi = mp.booking_values(self.pack, facts(), 'hi', 'email', {'pay': 'online'})
        self.assertEqual(hi['when'], 'गुरुवार, 17 दिसंबर, सुबह 9:30')
        self.assertEqual(mp.time_words(self.pack, 'en', 0, 5), '12:05 am')
        self.assertEqual(mp.time_words(self.pack, 'hi', 13, 0), 'दोपहर 1:00')
        self.assertEqual(mp.time_words(self.pack, 'hi', 17, 45), 'शाम 5:45')
        self.assertEqual(mp.time_words(self.pack, 'hi', 21, 0), 'रात 9:00')

    def test_a_move_gives_the_earlier_time_and_the_new_one(self):
        moved = facts(previous={'starts_at': EARLIER, 'ends_at': EARLIER_END, 'revision': 1, 'ical_uid': None},
                      change_kind='rescheduled')
        values = mp.booking_values(self.pack, moved, 'en', 'email', {'pay': 'online'}, 'moved')
        self.assertEqual(values['when'], 'Wednesday 16 December, 2:00 pm')
        self.assertEqual(values['newWhen'], 'Thursday 17 December, 9:30 am')
        self.assertEqual(values['newShort'], 'Thu 17 Dec, 9:30 am')
        # A cancellation carries `previous` for its calendar file only: its words name the booking's own time.
        cancelled = mp.booking_values(self.pack, moved, 'en', 'email', {'pay': 'online'}, 'cancelled')
        self.assertEqual(cancelled['when'], 'Thursday 17 December, 9:30 am')

    def test_the_fee_forms_online_and_direct_rupees_and_rs_and_indian_grouping(self):
        online = mp.booking_values(self.pack, facts(), 'en', 'email', {'pay': 'online'})
        self.assertEqual((online['total'], online['fee'], online['feeLine'], online['feeHer']),
                         ('₹600', '₹600, paid', '₹600 paid online', '₹600 paid'))
        direct = mp.booking_values(self.pack, facts(), 'en', 'sms', {'pay': 'direct'})
        self.assertEqual((direct['total'], direct['fee'], direct['feeLine'], direct['feeHer']),
                         ('Rs 600', 'Rs 600 to Asha', 'Rs 600. Pay before the call.', 'Rs 600, she collects'))
        self.assertEqual(direct['directNote'], 'Pay before the call.')
        hi = mp.booking_values(self.pack, facts(), 'hi', 'whatsapp', {'pay': 'direct'})
        self.assertEqual(hi['fee'], '₹600 आशा को')
        for paise, words in ((210000, '₹2,100'), (5000000, '₹50,000'), (9999900, '₹99,999'), (10000000, '₹1,00,000'),
                             (123456789, '₹12,34,567.89'), (1000000000, '₹1,00,00,000'), (99, '₹0.99')):
            self.assertEqual(mp.amount(self.pack, 'en', paise, 'email'), words)
        self.assertEqual(mp.amount(self.pack, 'en', 10000000, 'sms'), 'Rs 1,00,000')
        for bad in (-1, 1.5, '100', None, True):
            with self.assertRaises(ValueError):
                mp.amount(self.pack, 'en', bad, 'email')

    def test_the_number_the_mobile_the_meet_and_the_receipt(self):
        values = mp.booking_values(self.pack, facts(booking=booking(meet_url=MEET, receipt_number='AS/26-27/0042',
                                                                    payment_reference='pay_Synthetic01')),
                                   'en', 'whatsapp', {'pay': 'online'})
        self.assertEqual((values['number'], values['bookingNo'], values['mobile'], values['meetCode']),
                         ('4827 1953', NUMBER, '+91 98765 43212', 'abc-defg-hij'))
        self.assertEqual((values['receipt'], values['ref']), ('AS/26-27/0042', 'pay_Synthetic01'))
        bare = mp.booking_values(self.pack, facts(booking=booking(booking_number='0123', meet_url='https://example.test/x')),
                                 'en', 'whatsapp', {'pay': 'online'})
        self.assertNotIn('number', bare)
        self.assertNotIn('meetCode', bare)
        self.assertEqual(mp.phone_words(self.pack, 'en', '+14155550123'), '+14155550123')
        self.assertEqual(mp.phone_words(self.pack, 'en', ''), '')

    def test_her_contact_line_every_way(self):
        both = mp.booking_values(self.pack, facts(), 'en', 'email', {'pay': 'online'})['herContact']
        self.assertEqual(both, 'WhatsApp +91' + NBSP + '98765' + NBSP + '43210, call +91' + NBSP + '98765' + NBSP
                         + '43211 or email asha@example.test')
        same = facts(contact=contact(phone={'shown': True, 'value': '+919876543210'}, email={'shown': False, 'value': None}))
        self.assertEqual(mp.booking_values(self.pack, same, 'en', 'email', {})['herContact'],
                         'WhatsApp or call +91' + NBSP + '98765' + NBSP + '43210')
        second = facts(contact=contact(phone={'shown': True, 'value': '+919876543211', 'second': '+919876543210'},
                                       email={'shown': False, 'value': None}))
        self.assertEqual(mp.booking_values(self.pack, second, 'hi', 'email', {})['herContact'],
                         'व्हाट्सऐप या कॉल +91' + NBSP + '98765' + NBSP + '43210 या कॉल +91' + NBSP + '98765' + NBSP + '43211')
        off = {'whatsapp': {'shown': False, 'value': '+919876543210'}, 'phone': {'shown': False, 'value': None},
               'email': {'shown': False, 'value': None}}
        nothing = facts(contact=off)
        self.assertEqual(mp.booking_values(self.pack, nothing, 'en', 'email', {})['herContact'],
                         'call +91' + NBSP + '98000' + NBSP + '00001 or email asha@example.test')
        self.assertNotIn('herWaNum', mp.booking_values(self.pack, nothing, 'en', 'email', {}))
        self.assertEqual(mp.booking_values(self.pack, facts(), 'en', 'email', {})['herWaNum'], '919876543210')

    def test_the_birth_lines_with_and_without_time_and_place(self):
        values = mp.booking_values(self.pack, facts(), 'en', 'email', {'pay': 'online'})
        self.assertEqual(values['birth'], '12 April 1990, 6:30 am, Synthetic town')
        no_time = facts(booking=booking(preparation={'birth_date': '1990-04-12', 'birth_place': 'Synthetic town'}))
        self.assertEqual(mp.booking_values(self.pack, no_time, 'hi', 'email', {})['birth'], '12 अप्रैल 1990, Synthetic town')
        no_place = facts(booking=booking(preparation={'birth_date': '1990-04-12', 'birth_time': '18:05'}))
        self.assertEqual(mp.booking_values(self.pack, no_place, 'en', 'email', {})['birth'], '12 April 1990, 6:05 pm')
        none = facts(booking=booking(preparation={'birth_time': '06:30'}))
        self.assertNotIn('birth', mp.booking_values(self.pack, none, 'en', 'email', {}))

    def test_the_second_person_and_the_question(self):
        pair = facts(booking=booking(preparation={'birth_date': '1990-04-12', 'notes': ' About work ',
                                                  'person2': {'name': 'Second Person', 'birth_date': '1992-01-02'}}))
        values = mp.booking_values(self.pack, pair, 'en', 'email', {'pair': True, 'other': True})
        self.assertEqual((values['person1'], values['person2'], values['fullName'], values['name']),
                         ('Synthetic Visitor', 'Second Person', 'Synthetic Visitor and Second Person', 'Synthetic and Second'))
        self.assertEqual(values['birth2'], '2 January 1992')
        self.assertEqual(values['question'], ' About work ')
        alone = mp.booking_values(self.pack, pair, 'en', 'email', {'pair': True, 'other': False})
        self.assertEqual(alone['name'], 'Synthetic')

    def test_the_seller_line_with_and_without_an_address_and_the_officer(self):
        values = mp.booking_values(self.pack, facts(), 'en', 'email', {})
        self.assertEqual(values['seller'], 'Asha Sharma, +91 98000 00001, asha@example.test')
        with_address = facts(booking=booking(service_snapshot=dict(booking()['service_snapshot'], seller=seller(
            address={'en': '1 Example Road, Example City', 'hi': '1 उदाहरण मार्ग'}))))
        self.assertEqual(mp.booking_values(self.pack, with_address, 'hi', 'email', {})['seller'],
                         'आशा शर्मा, 1 उदाहरण मार्ग, +91 98000 00001, asha@example.test')
        self.assertEqual((values['officer'], values['officerEmail']), ('Grievance officer', 'officer@example.test'))
        self.assertEqual(mp.booking_values(self.pack, facts(), 'hi', 'email', {})['officer'], 'शिकायत अधिकारी')
        no_seller = facts(booking=booking(service_snapshot=dict(booking()['service_snapshot'], seller=None)))
        self.assertNotIn('seller', mp.booking_values(self.pack, no_seller, 'en', 'email', {}))

    def test_paid_on_review_and_the_short_name_without_people(self):
        values = mp.booking_values(self.pack, facts(paid_at='2026-12-10T12:15:00+00:00',
                                                    review={'payment_id': 'pay_Review01', 'reason': 'late'}),
                                   'en', 'email', {})
        self.assertEqual(values['paidOn'], '10 December 2026 at 5:45 pm')
        self.assertEqual(values['ref'], 'pay_Review01')
        stranger = facts(booking=booking(service_snapshot=dict(booking()['service_snapshot'], provider_id='kavita',
                                                               provider_names={'en': 'Kavita Rao ji', 'hi': 'कविता जी'})))
        named = mp.booking_values(self.pack, stranger, 'en', 'email', {})
        self.assertEqual((named['astro'], named['astroShort'], named['astroPage']), ('Kavita Rao ji', 'Kavita ji', 'kavita'))

    def test_the_interest_values(self):
        values = mp.interest_values(self.pack, interest_facts(), 'en', 'email')
        self.assertEqual((values['learner'], values['learnerFull'], values['lMobile'], values['lWaNum'], values['lEmail']),
                         ('Synthetic', 'Synthetic Learner', '+91 98765 43213', '919876543213', 'learner@example.test'))
        self.assertEqual((values['topics'], values['note'], values['course'], values['courseS'], values['interestId']),
                         ('Basics, Charts', 'Evenings suit me.', 'Introduction course', 'Intro', '6f1c2b9e'))
        self.assertEqual(values['sentOn'], '17 December 2026, 9:30 am')
        hi = mp.interest_values(self.pack, interest_facts(), 'hi', 'email')
        self.assertEqual((hi['course'], hi['courseS'], hi['astro']), ('परिचय कोर्स', 'परिचय', 'आशा जी'))
        unlisted = mp.interest_values(self.pack, interest_facts(course={'id': 'other', 'names': {'en': 'Other course'}}), 'hi', 'email')
        self.assertEqual((unlisted['course'], unlisted['courseS']), ('Other course', 'Other course'))
        no_course = mp.interest_values(self.pack, interest_facts(course=None, request_id='not-a-uuid'), 'en', 'email')
        self.assertNotIn('course', no_course)
        self.assertNotIn('interestId', no_course)

    def test_the_team_values_carry_no_visitor_detail(self):
        values = mp.team_values(self.pack, {'provider': {'id': 'asha', 'names': {}}, 'at': '2026-12-17T04:00:00+00:00',
                                            'booking_number': NUMBER, 'starts_at': '2026-12-18T04:00:00+00:00',
                                            'service_names': {'en': 'First consultation'}, 'limit': 200,
                                            'full_name': 'Synthetic Visitor', 'phone': '+919876543212'}, 'en')
        self.assertEqual(values, {'astro': 'Asha ji', 'markedAt': '17 December 2026, 9:30 am', 'number': '4827 1953',
                                  'when': 'Friday 18 December, 9:30 am', 'service': 'First consultation', 'limit': '200',
                                  'officer': 'Grievance officer', 'officerEmail': 'officer@example.test'})


class Render(unittest.TestCase):
    """E4: `render` per channel and every `NotSendable`."""

    def setUp(self):
        self.pack = parsed()

    def test_whatsapp_with_its_header_body_and_button_values(self):
        made = mp.render(self.pack, job('booking', 'whatsapp', 'en', 'online',
                                        snapshot=facts(booking=booking(meet_url=MEET))))
        self.assertEqual(made['header'], ['4827 1953'])
        self.assertEqual(made['body'], ['Synthetic', 'Asha ji', 'Thursday 17 December, 9:30 am', '₹600, paid'])
        self.assertEqual(made['buttons'], ['abc-defg-hij'])
        self.assertEqual(made['language'], 'en')
        self.assertTrue(re.fullmatch(r'booking_en_[0-9a-f]{6}', made['template_name']))
        self.assertEqual(made['text'], 'Dear Synthetic, your consultation with Asha ji is confirmed for '
                                       'Thursday 17 December, 9:30 am.\nFee: ₹600, paid.')

    def test_whatsapp_without_its_meet_is_not_made(self):
        with self.assertRaises(mp.NotSendable) as caught:
            mp.render(self.pack, job('booking', 'whatsapp', 'en', 'online'))
        self.assertEqual(caught.exception.reason, 'message_pack_missing')

    def test_sms_in_hindi(self):
        made = mp.render(self.pack, job('cancelled', 'sms', 'hi', 'direct'))
        self.assertTrue(made['flow_id'].startswith('flow'))
        self.assertEqual(made['values'], ['Synthetic', 'गुरुवार, 17 दिसंबर, सुबह 9:30', 'Rs 600 आशा को'])
        self.assertEqual(made['text'], 'Synthetic जी, गुरुवार, 17 दिसंबर, सुबह 9:30 का परामर्श रद्द है। शुल्क: Rs 600 आशा को, सीधे उन्हें।')

    def test_the_code_sms_carries_its_code_twice(self):
        made = mp.render(self.pack, job('code', 'sms', 'en', '-', subject='code', snapshot={'format': 3},
                                        values={'code': '482193'}))
        self.assertEqual(made['values'], ['482193', '482193'])
        self.assertEqual(made['text'], '482193 is your code. Never share 482193.')

    def test_the_interest_and_team_render(self):
        made = mp.render(self.pack, job('enqTeacher', 'sms', 'en', 'course', subject='interest', snapshot=interest_facts()))
        self.assertEqual(made['text'], 'Synthetic Learner asked about a course. Course: Introduction course.')
        team = mp.render(self.pack, job('teamNotice', 'email', 'en', 'meetwait', subject='team',
                                        snapshot={'provider': None, 'booking_number': NUMBER,
                                                  'starts_at': '2026-12-18T04:00:00+00:00',
                                                  'service_names': {'en': 'First consultation'}}))
        self.assertIn('Booking 4827 1953 on Friday 18 December, 9:30 am (First consultation) still waits for its Meet.',
                      team['text'])
        self.assertIsNone(team['reply_to'])
        self.assertEqual(team['attachments'], [])

    def test_every_not_sendable(self):
        unregistered = parsed(packs.build(unregistered=('booking|sms|en|online',)))
        cases = [
            (unregistered, job('booking', 'sms', 'en', 'online'), 'template_unregistered'),
            (self.pack, job('booking', 'sms', 'en', 'birth+online'), 'message_pack_missing'),  # no index entry
            (self.pack, job('nothing', 'sms', 'en', 'online'), 'message_pack_missing'),
            (self.pack, job('teamNotice', 'sms', 'en', 'meetwait', subject='team'), 'message_pack_missing'),
            (self.pack, job('booking', 'sms', 'fr', 'online'), 'message_pack_missing'),
            (self.pack, job('booking', 'sms', 'en', 'online', template_keys=['booking.sms.en.000000000000']),
             'message_pack_missing'),  # recorded keys differing
            (self.pack, job('paymentReview', 'sms', 'en', '-'), 'message_pack_missing'),  # {ref} without a value
            (self.pack, job('booking', 'sms', 'en', 'online', subject='unknown'), 'message_pack_missing'),
            (self.pack, job('booking', 'sms', 'en', 'online', snapshot={'format': 3}), 'message_pack_missing'),
            (None, job('booking', 'sms', 'en', 'online'), 'message_pack_missing'),
        ]
        for pack, item, reason in cases:
            with self.assertRaises(mp.NotSendable, msg=str(item['kind']) + item['state']) as caught:
                mp.render(pack, item)
            self.assertEqual(caught.exception.reason, reason, item['kind'] + ' ' + item['state'])

    def test_a_later_revision_sends_the_recorded_words_only_while_it_still_holds_them(self):
        queued = parsed(packs.build(), revision=1)
        keys = list(queued.index['booking|sms|en|online'])
        same = parsed(packs.build(), revision=2)
        made = mp.render(same, job('booking', 'sms', 'en', 'online', template_keys=keys, pack_revision=1))
        self.assertIn('Synthetic', made['text'])
        raw = packs.build()
        old = raw['index']['booking|sms|en|online'][0]
        item = raw['templates'].pop(old)
        raw['registered'].pop(old)
        new_key, new_item = packs.template('booking', 'sms', 'body', 'en', item['text'] + ' Welcome.')
        raw['templates'][new_key] = new_item
        raw['index']['booking|sms|en|online'] = [new_key]
        raw['registered'][new_key] = {'whatsapp': None, 'sms': {'flow_id': 'flowNew', 'digest': new_item['submit_digest']}}
        changed = parsed(packs.redigest(raw), revision=3)
        with self.assertRaises(mp.NotSendable) as caught:
            mp.render(changed, job('booking', 'sms', 'en', 'online', template_keys=keys, pack_revision=1))
        self.assertEqual(caught.exception.reason, 'message_pack_missing')
        # A row queued under the same revision renders with the pack's own words.
        self.assertIn('Welcome', mp.render(changed, job('booking', 'sms', 'en', 'online', pack_revision=3))['text'])

    def test_not_sendable_keeps_only_known_reasons(self):
        self.assertEqual(mp.NotSendable('daily_limit').reason, 'daily_limit')
        self.assertEqual(mp.NotSendable('anything else').reason, 'message_pack_missing')


class EmailFrame(unittest.TestCase):
    """E5: the email's HTML frame (`message_layout.email_html`), by the rules its port states."""

    def setUp(self):
        self.pack = parsed()
        self.made = mp.render(self.pack, job('booking', 'email', 'hi', 'online', snapshot=facts(booking=booking(language='hi'))))
        self.html = self.made['html']

    def test_language_on_html_and_on_the_body_s_first_children(self):
        self.assertTrue(self.html.startswith('<!doctype html><html lang="hi" dir="ltr"><head>'))
        self.assertEqual(self.html.count(' lang="hi" dir="ltr"'), 3)
        self.assertIn('<title>4827 1953: उदाहरण प्रैक्टिस</title>', self.html)

    def test_the_preview_line_is_hidden_and_padded(self):
        hidden = re.search(r'<div lang="hi" dir="ltr" style="display:none;max-height:0;max-width:0;overflow:hidden;'
                           r'opacity:0;mso-hide:all;">([^<]*)</div>', self.html)
        self.assertIsNotNone(hidden)
        # The pack's preview part is the lead's first line, filled.
        self.assertTrue(hidden.group(1).startswith('Synthetic जी, आशा जी के साथ आपका परामर्श गुरुवार, 17 दिसंबर'))
        self.assertEqual(hidden.group(1).count('&#8199;&#847; '), 40)

    def test_one_h1_presentation_tables_and_nothing_under_15px(self):
        self.assertEqual(self.html.count('<h1'), 1)
        self.assertNotIn('<h2', self.html)  # no sections in this message
        tables = re.findall(r'<table[^>]*>', self.html)
        self.assertTrue(tables)
        self.assertTrue(all('role="presentation"' in t for t in tables))
        sizes = [int(s) for s in re.findall(r'font-size:(\d+)px', self.html)]
        self.assertTrue(sizes)
        self.assertGreaterEqual(min(sizes), 15)
        self.assertIn('.btn{width:100%!important}', self.html)

    def test_facts_button_and_foot_are_filled_and_escaped(self):
        self.assertIn('>4827 1953</td>', self.html)
        self.assertIn('href="https://practice.example.test/hi/booking/48271953"', self.html)
        self.assertIn('व्हाट्सऐप +91', self.html)
        escaped = email_html(language='en', brand='A & B', site='https://practice.example.test',
                             parts={'subject': 'S <x>', 'preview': 'P', 'heading': '{name}', 'foot': ['F']},
                             values={'name': '<script>"x"</script>'}, state={}, links={}, fill=mp.fill)
        self.assertIn('&lt;script&gt;&quot;x&quot;&lt;/script&gt;', escaped)
        self.assertNotIn('<script>', escaped)
        self.assertIn('>A &amp; B</td>', escaped)
        self.assertIn('<div style="height:24px;line-height:24px;font-size:0;">&nbsp;</div>', escaped)  # no button

    def test_sections_links_after_and_attach(self):
        html = email_html(language='en', brand='B', site='https://practice.example.test',
                          parts={'subject': 'S', 'preview': 'P', 'heading': 'H', 'lead': '', 'after': 'After {name}.',
                                 'links': [{'t': 'One', 'u': 'site'}, {'t': 'Two', 'u': 'site'}],
                                 'attach': 'Attached.', 'sections': [{'h': 'Part', 't': ['Line'], 'l': ['Item']}],
                                 'foot': ['F']},
                          values={'name': 'N'}, state={}, links=packs.LINKS, fill=mp.fill)
        self.assertEqual(html.count('<h2'), 1)
        self.assertIn('After N.', html)
        self.assertIn('&middot;', html)
        self.assertIn('<li style=', html)
        self.assertIn('Attached.', html)
        self.assertNotIn('margin:0 0 20px;font-size:17px', html)  # no lead paragraph for an empty lead
        self.assertIn('line-height:1.6', html)

    def test_the_plain_text_follows_the_same_parts(self):
        text = self.made['text']
        self.assertTrue(text.startswith('उदाहरण प्रैक्टिस\n\nSynthetic जी'))
        self.assertIn('बुकिंग: 4827 1953', text)
        self.assertIn('आपकी बुकिंग: https://practice.example.test/hi/booking/48271953', text)


if __name__ == '__main__':
    unittest.main()
