"""Chunk 04, B2 (lane W): the pack builder (`tools/format3/pack_builder.py`) and `python -m tools.messages build`.

The states a kind is made in (the booking's own rules leave out impossible ones), conditional lines and items, the
private link's lines left out without `links.myBooking`, `[brand]`, every refusal of a words file (named, never a
value), the limit checks, the strict file read, and the command: its files, its re-run, its refusals. The template
key is the one `message_pack.parse` recomputes, shared with the converter's `words.py`.
"""
from argparse import Namespace
from copy import deepcopy
import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from appointment_system import message_pack as mp
from tools import messages as tool
from tools.format3 import pack_builder as pb
from tools.format3 import words as converter_words

WORDS = Path(__file__).resolve().parents[1] / 'tools' / 'format3' / 'default-words.json'
SITE = 'https://clinic.example.com'


def default():
    return pb.read_words(WORDS.read_bytes())


def small():
    """The default words cut to two kinds and English, enough to reach every refusal quickly."""
    words = default()
    words['languages'] = ['en']
    words['kinds'] = {'booking': words['kinds']['booking'], 'teamNotice': words['kinds']['teamNotice']}
    return words


class Shared(unittest.TestCase):
    def test_the_key_is_the_one_parse_recomputes(self):
        self.assertEqual(pb.template_key('booking', 'sms', 'en', 'body', 'Hi {name}.'),
                         'booking.sms.en.' + hashlib.sha256(b'body\nHi {name}.').hexdigest()[:12])
        self.assertEqual(pb.template_key('booking', 'whatsapp', 'en', 'body', 'x', 'd' * 64),
                         'booking.whatsapp.en.' + hashlib.sha256(('body\nx\n' + 'd' * 64).encode()).hexdigest()[:12])
        self.assertEqual(pb.gap_list('{a} {b} {a}'), ['a', 'b'])
        self.assertIs(converter_words.pack_builder, pb)

    def test_finished_makes_the_digest_again(self):
        made = pb.finished({'a': 1, 'digest': 'old'})
        self.assertEqual(made['digest'], mp.pack_digest({'a': 1}))

    def test_a_template_of_each_channel(self):
        links = {'meet': {'en': 'https://meet.google.com/{meetCode}'}}
        key, sms = pb.template('code', 'sms', 'body', 'en', 'Code {code} and {code}.', links)
        self.assertEqual((sms['gaps'], sms['submit']), (['code', 'code'], 'Code {#var#} and {#var#}.'))
        _, head = pb.template('booking', 'whatsapp', 'header', 'en', 'Booking {number}', links)
        self.assertEqual((head['submit'], head['submit_digest'], head['reply']), ('Booking {{1}}', None, None))
        _, button = pb.template('booking', 'email', 'button', 'en', 'Join', links, items=[{'t': 'Join', 'u': 'meet'}],
                                reply='her')
        self.assertEqual((button['gaps'], button['reply']), (['meetCode'], 'her'))


class States(unittest.TestCase):
    def test_the_product_of_the_state_keys_less_the_impossible(self):
        self.assertEqual(pb.states_of([]), [{}])
        visitor = pb.states_of(['meeting', 'other', 'booker'])
        self.assertEqual(len(visitor), 12)
        self.assertFalse(any(s['booker'] and not s['other'] for s in visitor))
        self.assertEqual({s['meeting'] for s in visitor}, {'google_meet', 'phone', 'in_person', None})
        her = pb.states_of(['booker', 'minor', 'q', 'birth'])
        self.assertEqual(len(her), 16)  # no `other` listed: nothing to leave out
        self.assertEqual(len(pb.states_of(['course', 'email', 'topics', 'note'])), 12)
        self.assertEqual({s['form'] for s in pb.states_of(['form'])}, {'refused', 'nokeys', 'mismatch', 'meetwait',
                                                                        'daylimit'})
        self.assertEqual({s['pay'] for s in pb.states_of(['pay'])}, {'online', 'direct'})


class Words(unittest.TestCase):
    def refused(self, words, where=None, site=SITE):
        with self.assertRaises(pb.WordsInvalid) as caught:
            pb.build(words, site)
        if where is not None:
            self.assertEqual(caught.exception.where, where)
        return caught.exception.where

    def test_a_small_words_file_builds(self):
        built = pb.build(small(), SITE)
        self.assertEqual(built.pack['languages'], ['en'])
        self.assertEqual(built.pack['brand'], {'en': 'Nirmal Care'})
        self.assertEqual(built.pack['links']['site']['en'], SITE)
        self.assertEqual(built.pack['links']['myBooking']['en'], SITE + '/my-booking#k={linkKey}')

    def test_brand_is_written_in(self):
        pack = pb.build(small(), SITE).pack
        self.assertFalse(any('[brand]' in t['text'] for t in pack['templates'].values()))
        self.assertEqual(pack['foot'], {'en': 'Nirmal Care'})

    def test_without_my_booking_no_line_item_or_button_uses_the_link(self):
        words = small()
        del words['links']['myBooking']
        words['kinds']['booking']['email']['en']['facts'][1].append({'k': 'Link', 'v': '{link}'})
        words['kinds']['booking']['email']['en']['after'] += '\nOpen {link}'
        pack = pb.build(words, SITE).pack
        for item in pack['templates'].values():
            self.assertFalse(set(item['gaps']) & {'link', 'linkKey'})
            self.assertNotIn('myBooking', json.dumps(item['items']))
        linked = small()
        linked['kinds']['booking']['email']['en']['facts'][1].append({'k': 'Link', 'v': '{link}'})
        made = pb.build(linked, SITE).pack
        self.assertTrue(any('link' in t['gaps'] for t in made['templates'].values()))

    def test_every_refusal_is_named(self):
        cases = []

        def case(where, change):
            words = small()
            change(words)
            cases.append((where, words))
        case('keys', lambda w: w.pop('notes'))
        case('keys', lambda w: w.update(format='words-0'))
        case('languages', lambda w: w.update(languages=['hi']))
        case('languages', lambda w: w.update(languages=['en', 'fr']))
        case('links', lambda w: w.update(links={}))
        case('links', lambda w: w['links'].update({'bad name': '/x'}))
        case('links.meet', lambda w: w['links'].update(meet={'hi': 'https://x.example.com'}))
        case('brand', lambda w: w.update(brand={'hi': 'x'}))
        case('kinds', lambda w: w.update(kinds={}))
        case('kinds.booking', lambda w: w['kinds']['booking'].update(extra=1))
        case('kinds.booking.to', lambda w: w['kinds']['booking'].update(to='staff'))
        case('kinds.booking.channels', lambda w: w['kinds']['booking'].update(channels=['sms', 'whatsapp']))
        case('kinds.booking.states', lambda w: w['kinds']['booking'].update(states=['mood']))
        case('kinds.booking.languages', lambda w: w['kinds']['booking'].update(languages=['hi']))
        case('kinds.booking.sms', lambda w: w['kinds']['booking'].pop('sms'))
        case('kinds.booking.sms.en', lambda w: w['kinds']['booking'].update(sms={}))
        case('booking.sms.en', lambda w: w['kinds']['booking']['sms'].update(en='Two\nlines'))
        case('booking.sms.en', lambda w: w['kinds']['booking']['sms'].update(en=['not text']))
        case('booking.whatsapp.en', lambda w: w['kinds']['booking']['whatsapp']['en'].update(title='x'))
        case('booking.whatsapp.en', lambda w: w['kinds']['booking']['whatsapp']['en'].pop('header'))
        case('booking.whatsapp.en.buttons', lambda w: w['kinds']['booking']['whatsapp']['en'].update(buttons='x'))
        case('booking.whatsapp.en.buttons', lambda w: w['kinds']['booking']['whatsapp']['en'].update(
            buttons=[{'t': 'Go', 'u': 'nowhere'}]))
        case('booking.whatsapp.en.buttons', lambda w: w['kinds']['booking']['whatsapp']['en'].update(
            buttons=[{'t': 'Go', 'u': 'meet', 'if': 3}]))
        case('booking.email.en', lambda w: w['kinds']['booking']['email']['en'].pop('subject'))
        case('booking.email.en', lambda w: w['kinds']['booking']['email']['en'].update(subject='?meet|Only for Meet'))
        case('booking.email.en.facts', lambda w: w['kinds']['booking']['email']['en'].update(facts=[{'k': 'a'}]))
        case('booking.email.en.foot', lambda w: w['kinds']['booking']['email']['en'].update(foot=[]))
        case('booking.email.en.foot', lambda w: w['kinds']['booking']['email']['en'].update(foot=['?meet|x']))
        case('cal', lambda w: w.update(cal={}))
        case('cal.en', lambda w: w['cal']['en'].pop('iAlarm'))
        case('officer', lambda w: w.update(officer={'name': 'x'}))
        case('mailFoot', lambda w: w.update(mailFoot={}))
        case('formats', lambda w: w.update(formats={}))
        case('vars', lambda w: w.update(vars={}))
        case('vars.name', lambda w: w['vars'].update(name={'size': 3}))
        case('vars.name', lambda w: w['vars'].pop('name'))
        case('pack: vars[].len', lambda w: w['vars']['markedAt'].update(len=5000))
        case('samples.en.name', lambda w: w['samples']['en'].pop('name'))
        case('site', lambda w: None)
        for where, words in cases:
            with self.subTest(where=where):
                self.refused(words, where, site='http://plain.example.com' if where == 'site' else SITE)

    def test_a_message_over_its_limits_is_refused(self):
        changes = {'waVisitor': 100, 'waHead': 5, 'waHeadGaps': 0, 'waFoot': 3, 'waBtn': 4, 'smsGaps': 1,
                   'smsPartsEn': 1, 'mailPre': 5}
        problems = []
        for name, value in changes.items():
            words = small()
            words['limits'][name] = value
            if name == 'waHeadGaps':
                words['kinds']['booking']['whatsapp']['en']['header'] = 'Booking {number}'
            problems.append(self.refused(words))
        for name, where in zip(changes, problems):
            self.assertIn(': ' + name if name not in ('waBtn',) else 'waBtn', where)
        words = small()
        words['kinds']['booking']['whatsapp']['en']['footer'] = '[brand] {number}'
        self.assertIn('waFoot', self.refused(words))
        words = small()
        words['kinds']['booking']['email']['en']['subject'] = 'Booking ' + 'x' * 200
        self.assertIn('subject', self.refused(words))
        words = small()
        words['limits']['waBtns'] = 1
        self.assertIn('waBtn', self.refused(words))

    def test_a_body_starting_or_ending_with_a_value_or_two_values_side_by_side_is_refused(self):
        for channel, text in (('sms', '{number} is your booking.'), ('sms', 'Your booking is {number}'),
                              ('whatsapp', '{name}, hello.'), ('whatsapp', 'Hello {name} {fullName}.')):
            words = small()
            if channel == 'sms':
                words['kinds']['booking']['sms']['en'] = text
            else:
                words['kinds']['booking']['whatsapp']['en']['body'] = text
            self.assertIn('body value at an edge', self.refused(words))

    def test_her_limit_is_1024(self):
        words = small()
        words['kinds']['booking']['to'] = 'her'
        words['limits']['waHer'] = 120
        self.assertIn('waHer', self.refused(words))


class ReadWords(unittest.TestCase):
    def test_the_strict_read(self):
        self.assertEqual(pb.read_words(b'{"a": 1}'), {'a': 1})
        for raw, where in ((b'\xef\xbb\xbf{}', 'file'), (b'{"a": 1, "a": 2}', 'duplicate key'), (b'{"a": 1.5}', 'number'),
                           (b'{"a": NaN}', 'number'), (b'\xff', 'file'), (b'{', 'file')):
            with self.subTest(raw=raw), self.assertRaises(pb.WordsInvalid) as caught:
                pb.read_words(raw)
            self.assertEqual(caught.exception.where, where)

    def test_a_link_given_in_full_stays_as_given(self):
        words = small()
        words['links']['help'] = 'https://help.example.com/page'
        self.assertEqual(pb.build(words, SITE).pack['links']['help']['en'], 'https://help.example.com/page')


class Command(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.words = self.folder / 'words.json'
        self.words.write_bytes(json.dumps(small(), ensure_ascii=False).encode())

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = tool.main(list(argv), environment={})
        return status, out.getvalue(), err.getvalue()

    def test_build_writes_the_files_beside_the_words_and_again_byte_identical(self):
        status, out, err = self.run_main('build', str(self.words), '--site', SITE)
        self.assertEqual((status, err), (0, ''))
        answer = json.loads(out)
        self.assertEqual(answer['files'], ['approved-ids.csv', 'message-pack.json', 'sms-templates.csv',
                                           'whatsapp-templates.json'])
        first = {name: (self.folder / name).read_bytes() for name in answer['files']}
        other = self.folder / 'again'
        self.assertEqual(self.run_main('build', str(self.words), '--site', SITE, '--out', str(other))[0], 0)
        self.assertEqual({name: (other / name).read_bytes() for name in answer['files']}, first)
        pack = tool.read_pack(self.folder / 'message-pack.json')
        self.assertEqual(tool.checked(pack).digest, answer['digest'])

    def test_build_refuses_plainly(self):
        for argv, code in ((('build',), 'messages_file_required'),
                           (('build', str(self.words)), 'messages_site_required'),
                           (('build', str(self.words), '--site', 'https://Bad'), 'messages_words_invalid:site')):
            status, out, err = self.run_main(*argv)
            self.assertEqual((status, json.loads(err)['code']), (1, code))
        big = self.folder / 'big.json'
        big.write_bytes(b' ' * (tool.WORDS_LIMIT + 1))
        self.assertEqual(json.loads(self.run_main('build', str(big), '--site', SITE)[2])['code'],
                         'messages_words_file_invalid')

    def test_a_pack_over_the_file_limit_is_refused(self):
        args = Namespace(file=str(self.words), site=SITE, out=None)
        original = tool.PACK_LIMIT
        tool.PACK_LIMIT = 10
        try:
            with self.assertRaises(tool.MessagesError) as caught:
                tool.build(args, {})
        finally:
            tool.PACK_LIMIT = original
        self.assertEqual(str(caught.exception), 'messages_pack_too_large')


if __name__ == '__main__':
    unittest.main()
