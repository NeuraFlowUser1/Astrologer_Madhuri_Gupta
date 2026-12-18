"""Chunk 04, B1 and B4 in the Python message layer (lane W): Hinglish (`hi-Latn`) as a pack language, SMS parts counted
by encoding, the frozen names of build map §3.5 and §3.7, and the booker, relation, age and guardian values.

No database: packs come from `owed_message_pack` (rebuilt here with a third language) and the default words; facts
from `owed_facts`, invented only.
"""
from copy import deepcopy
import unittest

from appointment_system import message_layout
from appointment_system import message_pack as mp
from . import owed_facts as of
from . import owed_message_pack as packs

LATN = 'hi-Latn'


def three_languages():
    """The synthetic pack with Hinglish beside English and Hindi: its words copied from English (Latin letters)."""
    pack = packs.build()
    pack['languages'] = ['en', 'hi', LATN]
    for name in ('brand', 'foot', 'cal', 'mailFoot'):
        pack[name][LATN] = deepcopy(pack[name]['en'])
    pack['formats'][LATN] = deepcopy(pack['formats']['en'])
    pack['formats'][LATN]['time'] = {'morning': 'subah {t}', 'afternoon': 'dopahar {t}', 'evening': 'shaam {t}',
                                     'night': 'raat {t}'}
    for link in pack['links'].values():
        link[LATN] = link['en']
    for section in ('people', 'courses'):
        for entry in pack[section].values():
            for words in entry.values():
                words[LATN] = words['en']
    pack['facts']['officer'][LATN] = pack['facts']['officer']['en']
    for key, item in list(pack['templates'].items()):
        if item['language'] != 'en':
            continue
        kind, channel, _, short = key.split('.')
        copy = dict(item, language=LATN)
        new = '.'.join((kind, channel, LATN, short))
        pack['templates'][new] = copy
        if key in pack['registered']:
            pack['registered'][new] = deepcopy(pack['registered'][key])
    for entry, keys in list(pack['index'].items()):
        kind, channel, language, state = entry.split('|')
        if language == 'en':
            pack['index']['|'.join((kind, channel, LATN, state))] = [k.replace('.en.', '.' + LATN + '.') for k in keys]
    return packs.redigest(pack)


class FrozenNames(unittest.TestCase):
    def test_the_build_map_s_constants(self):
        self.assertEqual(mp.LANGUAGES, ('en', 'hi', 'hi-Latn'))
        self.assertIn('booking_reminder', mp.GRIDS)
        self.assertEqual(mp.LIMIT_KEYS[-1], 'smsPartsHiLatn')
        self.assertEqual((mp.CONDS['booker'], mp.CONDS['minor']), ('booker', 'minor'))
        self.assertEqual(mp.STATE_KEYS[-2:], ('booker', 'minor'))
        self.assertEqual(mp.RELATIONS, ('parent', 'child', 'spouse', 'sibling', 'other_family', 'friend', 'ward'))

    def test_booker_and_minor_read_back_from_an_index_key(self):
        kind = mp.Kind('bookingTeacher', 'her', ('email',), 'booking_new', ('booker', 'minor', 'q'))
        state = mp.state_from_key(kind, 'booker+minor')
        self.assertEqual(state, {'booker': True, 'minor': True, 'q': False})
        self.assertEqual(mp.state_key(kind, {'booker': True}), 'booker')
        self.assertEqual(mp.state_key(kind, {}), '-')
        with self.assertRaises(mp.PackInvalid):
            mp.state_from_key(kind, 'birth')


class HinglishPack(unittest.TestCase):
    def setUp(self):
        self.raw = three_languages()
        self.pack = mp.parse(self.raw)

    def test_a_three_language_pack_parses(self):
        self.assertEqual(self.pack.languages, ('en', 'hi', LATN))

    def test_an_unknown_language_is_refused(self):
        raw = deepcopy(self.raw)
        raw['languages'] = ['en', 'hi-Deva']
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'languages')

    def test_the_limits_need_the_hinglish_sms_part_limit(self):
        raw = deepcopy(self.raw)
        del raw['limits']['smsPartsHiLatn']
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'limits')

    def test_a_hinglish_booking_renders_on_every_channel_with_latin_words(self):
        facts = of.facts(booking=of.booking(language=LATN, meet_url=of.MEET))
        sms = mp.render(self.pack, of.job('booking', 'sms', LATN, 'online', snapshot=facts))
        self.assertIn('subah 9...', sms['text'])  # a value cut at `smsValue` with GSM-7 dots, never "…"
        self.assertTrue(mp.gsm(sms['text']))
        wa = mp.render(self.pack, of.job('booking', 'whatsapp', LATN, 'online', snapshot=facts))
        self.assertIn('subah 9:30', wa['text'])
        mail = mp.render(self.pack, of.job('booking', 'email', LATN, 'online', snapshot=facts))
        self.assertIn('lang="hi-Latn"', mail['html'])
        self.assertIn('line-height:1.6', mail['html'])

    def test_a_hinglish_sms_value_cut_keeps_gsm_7(self):
        long_name = 'Kavyashree ' * 6
        fit = mp.prep(self.pack, {'name': long_name}, 'sms', LATN, {})
        self.assertTrue(fit['name'].endswith('...'))
        self.assertTrue(mp.gsm(fit['name']))
        hindi = mp.prep(self.pack, {'name': long_name}, 'sms', 'hi', {})
        self.assertTrue(hindi['name'].endswith(mp.ELLIPSIS))


class SmsParts(unittest.TestCase):
    LIMITS = dict(packs.LIMITS, smsPartsEn=1, smsPartsHi=2, smsPartsHiLatn=2)

    def test_parts_follow_the_encoding(self):
        self.assertEqual(mp.sms_count('a' * 306)['parts'], 2)
        self.assertEqual(mp.sms_count('a' * 307)['parts'], 3)
        self.assertEqual(mp.sms_count('क' * 134)['parts'], 2)
        self.assertEqual(mp.sms_count('क' * 135)['parts'], 3)

    def test_each_language_has_its_own_limit(self):
        self.assertEqual([mp.sms_parts_limit(self.LIMITS, lang) for lang in mp.LANGUAGES], [1, 2, 2])
        latin = 'Aapki booking pakki ho gayi hai. ' * 9  # 297 GSM-7 letters: two parts
        self.assertTrue(mp.sms_fits(self.LIMITS, LATN, latin))
        self.assertFalse(mp.sms_fits(self.LIMITS, 'en', latin))
        self.assertFalse(mp.sms_fits(self.LIMITS, LATN, latin + 'क'))  # one Devanagari letter: UCS-2
        self.assertTrue(mp.sms_fits(self.LIMITS, 'hi', 'क' * 134))


class PrivateLink(unittest.TestCase):
    def setUp(self):
        self.raw = packs.build()

    def test_a_template_using_the_link_needs_links_my_booking(self):
        raw = deepcopy(self.raw)
        key, item = packs.template('code', 'sms', 'body', 'en', 'Code {code}. Booking {link} here.')
        raw['templates'][key] = item
        raw['vars'] += [{'name': 'link', 'len': 300, 'waCut': None, 'alt': {}}]
        raw['index']['code|sms|en|-'] = [key]
        raw['registered'] = {}
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'links.myBooking')
        raw['links']['myBooking'] = {lang: packs.SITE + '/my-booking#k={linkKey}' for lang in packs.LANGUAGES}
        self.assertIn('myBooking', mp.parse(packs.redigest(raw)).links)

    def test_the_link_is_the_page_with_the_token(self):
        raw = deepcopy(self.raw)
        raw['links']['myBooking'] = {'en': packs.SITE + '/my-booking#k={linkKey}', 'hi': packs.SITE + '/hi/b#k={linkKey}'}
        pack = mp.parse(packs.redigest(raw))
        self.assertEqual(mp.link_values(pack, 'hi', {'linkKey': 'l1.k1.abc.mac0'}),
                         {'link': packs.SITE + '/hi/b#k=l1.k1.abc.mac0'})
        self.assertEqual(mp.link_values(pack, 'en', {}), {})
        self.assertEqual(mp.link_values(pack, 'en', {'linkKey': 'x', 'link': 'given'}), {})
        plain = mp.parse(packs.build())
        self.assertEqual(mp.link_values(plain, 'en', {'linkKey': 'x'}), {})
        values = mp._values_for(pack, 'booking', of.facts(), 'en', 'email', {'pay': 'online'}, {'linkKey': 'tok.1'})
        self.assertEqual(values['link'], packs.SITE + '/my-booking#k=tok.1')


class PeopleValues(unittest.TestCase):
    def setUp(self):
        raw = packs.build()
        for lang, words in (('en', {'bookedBy': '{name} ({relation})', 'nameAge': '{name}, {age} years',
                                    'contactBoth': '{mobile}, {email}', 'birthsPair': '{name}: {birth}; {name2}: {birth2}',
                                    'meetingInternal': 'Arranged directly', 'siteAccount': 'The website account'}),
                            ('hi', {})):
            raw['formats'][lang]['forms'].update(words)
        raw['formats']['en']['relations'] = {code: code.replace('_', ' ') for code in mp.RELATIONS}
        self.raw = packs.redigest(raw)
        self.pack = mp.parse(self.raw)

    def values(self, language='en', **booking):
        facts = of.facts(booking=of.booking(**booking))
        return mp.booking_values(self.pack, facts, language, 'whatsapp', {'pay': 'online'}, 'booking')

    def test_relations_must_name_every_code(self):
        raw = deepcopy(self.raw)
        raw['formats']['en']['relations'].pop('ward')
        with self.assertRaises(mp.PackInvalid) as caught:
            mp.parse(packs.redigest(raw))
        self.assertEqual(caught.exception.where, 'formats.en.relations')
        raw['formats']['en']['relations'] = 'parent'
        with self.assertRaises(mp.PackInvalid):
            mp.parse(packs.redigest(raw))

    def test_a_guardian_booking_carries_every_detail(self):
        found = self.values(booker_name=' Ravi  Verma ', relation='parent', age_years=9,
                            guardian_at='2026-12-15T04:10:00+00:00')
        self.assertEqual(found['bookerName'], 'Ravi Verma')
        self.assertEqual(found['bookedBy'], 'Ravi Verma (parent)')
        self.assertEqual(found['relationWord'], 'parent')
        self.assertEqual((found['ageYears'], found['nameAge']), ('9', 'Synthetic Visitor, 9 years'))
        self.assertEqual(found['guardianAgreed'], '15 December 2026 at 9:40 am')
        self.assertEqual(found['visitorContact'], found['mobile'] + ', visitor@example.test')
        self.assertTrue(found['herPhone'].startswith('+91'))

    def test_what_was_not_given_gives_no_value(self):
        found = self.values(email=None, preparation={'notes': ''})
        for name in ('bookerName', 'bookedBy', 'relationWord', 'ageYears', 'guardianAgreed', 'births'):
            self.assertNotIn(name, found)
        self.assertEqual(found['nameAge'], 'Synthetic Visitor')
        self.assertEqual(found['visitorContact'], found['mobile'])
        self.assertNotIn('visitorContact', self.values(email=None, phone=None))

    def test_a_relation_without_the_words_or_the_form_keeps_the_name(self):
        hindi = self.values('hi', booker_name='Ravi Verma', relation='friend', age_years=200)
        self.assertEqual(hindi['bookedBy'], 'Ravi Verma')
        self.assertNotIn('relationWord', hindi)
        self.assertNotIn('ageYears', hindi)
        self.assertEqual(self.values(booker_name='Ravi Verma', relation='cousin')['bookedBy'], 'Ravi Verma')
        self.assertNotIn('nameAge', self.values(full_name='', age_years=30))

    def test_both_people_s_births_and_the_pair(self):
        preparation = {'birth_date': '1990-04-12', 'birth_time': '06:30', 'birth_place': 'Pune', 'notes': '',
                       'person2': {'name': 'Second Person', 'birth_date': '1991-05-01', 'birth_time': '',
                                   'birth_place': 'Nashik'}}
        found = self.values(preparation=preparation)
        self.assertTrue(found['births'].startswith('Synthetic Visitor: 12 April 1990'))
        self.assertIn('; Second Person: 1 May 1991', found['births'])
        one = self.values(preparation=dict(preparation, person2=None))
        self.assertEqual(one['births'], one['birth'])
        hindi = self.values('hi', preparation=preparation)
        self.assertEqual(hindi['births'], hindi['birth'])  # no `birthsPair` form in Hindi: the first person's line

    def test_her_phone_falls_back_to_her_whatsapp_then_her_seller_phone(self):
        nb = mp.NB.sub
        self.assertEqual(nb(' ', mp.her_phone(of.contact(), {})), '+91 98765 43211')
        no_phone = of.contact(phone={'shown': False, 'value': '+919876543211', 'second': None})
        self.assertEqual(nb(' ', mp.her_phone(no_phone, {})), '+91 98765 43210')
        none_shown = dict(no_phone, whatsapp={'shown': False, 'value': '+919876543210'})
        self.assertEqual(nb(' ', mp.her_phone(none_shown, of.seller())), '+91 98000 00001')
        self.assertIsNone(mp.her_phone(none_shown, {}))
        self.assertIsNone(mp.her_phone(none_shown, None))

    def test_the_interest_carries_her_phone(self):
        found = mp.interest_values(self.pack, of.interest_facts(), 'en', 'sms')
        self.assertIn('herPhone', found)
        quiet = of.interest_facts(teacher={'id': 'asha', 'names': {}, 'contact': {}, 'seller': {}})
        self.assertNotIn('herPhone', mp.interest_values(self.pack, quiet, 'en', 'sms'))

    def test_an_internal_booking_has_its_meeting_line_when_the_pack_has_one(self):
        service = dict(of.booking()['service_snapshot'], meeting='internal')
        self.assertEqual(mp.meeting_values(self.pack, 'en', service, {})['meeting'], 'Arranged directly')
        self.assertNotIn('meeting', mp.meeting_values(self.pack, 'hi', service, {}))

    def test_the_website_s_own_account_notice(self):
        facts = {'notice': 'account', 'provider': None, 'at': of.START}
        self.assertEqual(mp.team_values(self.pack, facts, 'en')['astro'], 'The website account')
        self.assertNotIn('astro', mp.team_values(self.pack, facts, 'hi'))
        named = mp.team_values(self.pack, dict(facts, provider={'id': 'asha', 'names': {}}), 'en')
        self.assertEqual(named['astro'], 'Asha ji')
        self.assertNotIn('astro', mp.team_values(self.pack, {'notice': 'meet_waiting'}, 'en'))


class EmailFrame(unittest.TestCase):
    def test_hinglish_uses_its_own_links_and_latin_line_height(self):
        def fill(text, values, state):
            return text
        html = message_layout.email_html(language=LATN, brand='Brand', site='https://site.example.com',
                                         parts={'subject': 's', 'preview': 'p', 'heading': 'h', 'foot': ['f'],
                                                'button': {'t': 'Go', 'u': 'go'}},
                                         values={}, state={}, links={'go': {LATN: 'https://site.example.com/hinglish'}}, fill=fill)
        self.assertIn('lang="hi-Latn"', html)
        self.assertIn('https://site.example.com/hinglish', html)
        self.assertNotIn('line-height:1.7', html)
        self.assertIn('line-height:1.7', message_layout.email_html(
            language='hi', brand='B', site='https://s.example.com', parts={'subject': 's', 'preview': 'p', 'heading': 'h',
                                                                  'lead': 'l', 'foot': []},
            values={}, state={}, links={}, fill=fill))
        other = message_layout.email_html(language='xx', brand='B', site='https://s.example.com',
                                          parts={'subject': 's', 'preview': 'p', 'heading': 'h', 'foot': []},
                                          values={}, state={}, links={}, fill=fill)
        self.assertIn('lang="hi"', other)


if __name__ == '__main__':
    unittest.main()
