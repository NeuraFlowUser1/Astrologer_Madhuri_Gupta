"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `message_pack.py`'s edges.

What lane T2's `test_owed_p4_message_pack` leaves: the toolbox's short cases (`js_head` with room to spare or no
room, `gaps_of` naming a gap once), a message the pack does not hold, a pack whose parts are the wrong kind of value,
a missing form line, an unreadable moment, the value builders when a fact is absent (no gap is invented for it), the
plain text of an email that has `after`, `links`, `attach` and `sections` parts, and a reply-to address that is
missing. Pack and facts: `tests/owed_message_pack.py` and `tests/owed_facts.py` (synthetic, no database).
"""
from copy import deepcopy
import unittest

from appointment_system import message_pack as mp
from appointment_system.message_layout import email_html
from . import owed_message_pack as packs
from .owed_facts import booking, facts, interest_facts, job


def parsed():
    return mp.parse(packs.build())


class Toolbox(unittest.TestCase):
    def test_js_head_keeps_short_text_whole_and_gives_nothing_for_no_room(self):
        self.assertEqual(mp.js_head('Asha', 10), 'Asha')
        self.assertEqual(mp.js_head('Asha', 0), '')
        self.assertEqual(mp.js_head('Asha', -3), '')
        self.assertEqual(mp.js_head('a\U0001F64Fb', 2), 'a', 'never half of a surrogate pair')

    def test_gaps_of_names_each_gap_once_in_order(self):
        self.assertEqual(mp.gaps_of('{code} is your code. Never share {code} with {name}.'), ['code', 'name'])

    def test_a_message_the_pack_does_not_hold_is_not_sendable(self):
        pack = parsed()
        with self.assertRaises(mp.NotSendable) as caught:
            pack.message('booking', 'email', 'fr', {'pay': 'online'})
        self.assertEqual(caught.exception.reason, 'message_pack_missing')

    def test_a_missing_form_line_is_not_sendable(self):
        with self.assertRaises(mp.NotSendable) as caught:
            mp.form(parsed(), 'en', 'noSuchForm', a='1')
        self.assertEqual(caught.exception.reason, 'message_pack_missing')

    def test_an_unreadable_moment_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'time'):
            mp._moment('not a time', mp._zone(None))


class ParseShapes(unittest.TestCase):
    def test_a_part_of_the_wrong_kind_of_value_is_refused_as_its_shape(self):
        for name, change in {'courses as a list': lambda p: p.update(courses=[]),
                             'people as text': lambda p: p.update(people='asha'),
                             'a template as a list': lambda p: p['templates'].update({next(iter(p['templates'])): []})}.items():
            with self.subTest(name=name):
                pack = packs.build()
                change(pack)
                with self.assertRaises(mp.PackInvalid):
                    mp.parse(packs.redigest(pack))

    def test_an_email_sections_part_and_a_part_without_items_are_checked(self):
        pack = packs.build()
        email = next(key for key, value in pack['templates'].items() if value['channel'] == 'email' and value['part'] == 'lead')
        lead = pack['templates'][email]
        self.assertTrue(mp._items_valid('sections', [{'h': 'Before the call', 't': ['Keep your birth details ready.'], 'l': []}], {}))
        self.assertFalse(mp._items_valid('sections', [{'h': 'Before the call', 't': 'not a list', 'l': []}], {}))
        self.assertFalse(mp._items_valid('sections', [], {}))
        self.assertTrue(mp._items_valid('lead', None, {}))
        self.assertFalse(mp._items_valid('lead', ['an item on a part that has none'], {}))
        lead['items'] = ['an item on a part that has none']
        with self.assertRaises(mp.PackInvalid):
            mp.parse(packs.redigest(pack))


class AbsentFacts(unittest.TestCase):
    """A fact that is absent gives no gap: the template that needs it is then not made (`_need_values`)."""

    def setUp(self):
        self.pack = parsed()

    def test_a_booking_without_phone_preparation_or_her_names(self):
        bare = booking(phone=None, email=None, preparation=None)
        bare['service_snapshot'] = dict(bare['service_snapshot'], provider_id='nalini', provider_names={})
        values = mp.booking_values(self.pack, facts(booking=bare), 'en', 'email', {})
        for absent in ('mobile', 'email', 'birth', 'birth2', 'question', 'astro', 'astroShort'):
            self.assertNotIn(absent, values)
        self.assertEqual(values['astroPage'], 'nalini')

    def test_a_second_person_without_birth_details_gives_no_second_birth_line(self):
        second = {'name': 'Synthetic Partner'}
        values = mp.booking_values(self.pack, facts(booking=booking(preparation={'birth_date': '1990-04-12', 'birth_time': '06:30',
                                                                               'birth_place': 'Synthetic town', 'notes': '',
                                                                               'person2': second})),
                                   'en', 'email', {})
        self.assertIn('birth', values)
        self.assertNotIn('birth2', values)
        self.assertEqual(values['person2'], 'Synthetic Partner')

    def test_a_preparation_that_is_not_a_mapping_gives_no_birth_or_question(self):
        values = mp.booking_values(self.pack, facts(booking=booking(preparation=['1990-04-12'])), 'en', 'email', {})
        for absent in ('birth', 'birth2', 'question', 'person2'):
            self.assertNotIn(absent, values)

    def test_an_interest_with_nothing_but_a_name(self):
        bare = interest_facts(teacher={'id': 'nalini'}, course=None, received_at=None, request_id=None)
        bare['interest'] = {'name': 'Synthetic Learner', 'teacher_id': 'nalini'}
        values = mp.interest_values(self.pack, bare, 'en', 'email')
        self.assertEqual((values['learner'], values['learnerFull'], values['astroPage']), ('Synthetic', 'Synthetic Learner', 'nalini'))
        for absent in ('lMobile', 'lWaNum', 'lEmail', 'topics', 'note', 'astro', 'astroShort', 'course', 'courseS',
                       'herWaNum', 'sentOn', 'interestId'):
            self.assertNotIn(absent, values)

    def test_a_team_notice_with_no_facts_carries_only_the_officer(self):
        self.assertEqual(mp.team_values(self.pack, {}, 'en'), {'officer': 'Grievance officer', 'officerEmail': 'officer@example.test'})
        values = mp.team_values(self.pack, {'provider': {'id': 'nalini', 'names': {}}, 'booking_number': '0123',
                                            'limit': '200'}, 'en')
        self.assertEqual(set(values), {'officer', 'officerEmail'})

    def test_a_pack_without_its_officer_facts_is_refused(self):
        # Every parsed pack names the grievance officer in each of its languages and the officer's address, so the
        # officer gaps are never missing from a message.
        for change in ({}, {'officer': {'en': 'Grievance officer'}, 'officerEmail': 'officer@example.test'},
                       {'officer': {'en': 'Grievance officer', 'hi': 'शिकायत अधिकारी'}, 'officerEmail': 'not an address'}):
            with self.subTest(change=change):
                pack = packs.build()
                pack['facts'] = change
                with self.assertRaises(mp.PackInvalid) as caught:
                    mp.parse(packs.redigest(pack))
                self.assertEqual(caught.exception.where, 'facts')

    def test_her_short_name_falls_back_to_her_saved_names(self):
        self.assertEqual(mp._short_name(self.pack, 'nalini', {'en': 'Nalini Verma ji'}, 'en'), 'Nalini ji')
        self.assertEqual(mp._short_name(self.pack, 'nalini', {'en': 'Nalini ji'}, 'en'), 'Nalini ji')
        self.assertIsNone(mp._short_name(self.pack, 'nalini', {}, 'en'))


class Rendering(unittest.TestCase):
    def setUp(self):
        self.pack = parsed()

    def test_recorded_keys_that_are_not_this_packs_for_that_state_are_not_sent(self):
        recorded = job('cancelled', 'sms', 'en', 'online', template_keys=['not-a-key-of-this-state'])
        with self.assertRaises(mp.NotSendable) as caught:
            mp.render(self.pack, recorded)
        self.assertEqual(caught.exception.reason, 'message_pack_missing')

    def test_an_unregistered_sms_body_is_not_sent(self):
        pack = mp.parse(packs.build(unregistered=('cancelled|sms|en|online',)))
        with self.assertRaises(mp.NotSendable) as caught:
            mp.render(pack, job('cancelled', 'sms', 'en', 'online'))
        self.assertEqual(caught.exception.reason, 'template_unregistered')

    def test_the_plain_text_carries_every_part_in_order(self):
        parts = {'heading': 'Your booking', 'lead': 'It is confirmed.', 'facts': [{'k': 'Booking', 'v': '4827 1953', 'num': True}],
                 'button': {'t': 'Join', 'u': 'meet'}, 'after': 'See you soon.',
                 'links': [{'t': 'Her page', 'u': 'meet'}], 'attach': 'The calendar file is attached.',
                 'sections': [{'h': 'Before the call', 't': ['Keep your details ready.'], 'l': ['Birth date', 'Birth time']},
                              {'h': 'Questions', 't': ['Write them down.'], 'l': []}],
                 'foot': ['Example Practice']}
        links = {'meet': {'en': 'https://meet.google.com/abc-defg-hij'}}
        self.assertEqual(mp.plain_template(parts, 'en', links),
                         'Your booking\n\nIt is confirmed.\n\nBooking: 4827 1953\n\nJoin: https://meet.google.com/abc-defg-hij'
                         '\n\nSee you soon.\n\nHer page: https://meet.google.com/abc-defg-hij\n\nThe calendar file is attached.'
                         '\n\nBefore the call\nKeep your details ready.\n- Birth date\n- Birth time\n\nQuestions\nWrite them down.'
                         '\n\nExample Practice')

    def test_a_reply_to_her_without_her_address_sends_no_reply_to(self):
        made = mp.render(self.pack, job('cancelled', 'email', 'en', 'online', snapshot=facts(reply_to=None)))
        self.assertIsNone(made['reply_to'])
        made = mp.render(self.pack, job('cancelled', 'email', 'en', 'online', snapshot=facts(reply_to='')))
        self.assertIsNone(made['reply_to'])
        made = mp.render(self.pack, job('cancelled', 'email', 'en', 'online'))
        self.assertEqual(made['reply_to'], 'asha@example.test')

    def test_an_email_section_without_a_list_has_no_list_markup(self):
        parts = {'subject': 'Your booking', 'preview': '', 'heading': 'Your booking', 'lead': 'It is confirmed.',
                 'sections': [{'h': 'Before the call', 't': ['Keep your details ready.'], 'l': []},
                              {'h': 'Bring', 't': ['These two.'], 'l': ['Birth date', 'Birth time']}],
                 'foot': ['Example Practice']}
        html = email_html(language='en', brand='Example Practice', site='https://practice.example.test', parts=parts,
                          values={}, state={}, links={}, fill=mp.fill)
        self.assertEqual(html.count('<ul '), 1)
        self.assertEqual(html.count('<li '), 2)
        before, after = html.split('Before the call', 1)[1].split('Bring', 1)
        self.assertIn('Keep your details ready.', before)
        self.assertNotIn('<ul', before)
        self.assertIn('Birth date', after)


if __name__ == '__main__':
    unittest.main()
