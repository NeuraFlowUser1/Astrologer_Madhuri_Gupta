"""Tests owed by P4 C4 for `tools.messages load` and `ids` (chunk 03, lane T2). No database: the owner transaction
is a recording stand-in, so what is proved is what the tool sends and refuses.

`load`: the strict file read (UTF-8, no BOM, no repeated key, integers only, at most 1 MiB), `parse` first, the owner
transaction, the pack's meeting words named before the database sees it. `ids`: the CSV's columns,
`messages_ids_template_unknown`, `messages_ids_wording_changed` refusing the whole file, a new revision's content
with the digest made again. Both refuse a development build.
"""
from argparse import Namespace
from contextlib import contextmanager, nullcontext
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from appointment_system import message_pack as mp
from tools import messages as tool
from . import owed_message_pack as packs


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def ids_file(self, rows, *, bom=False):
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=['pack_template_key', 'submit_digest', 'name', 'language', 'flow_id'])
        writer.writeheader()
        writer.writerows(rows)
        return self.write('approved.csv', ('﻿' if bom else '') + out.getvalue())


class ReadPack(Files):
    def test_the_exported_pack_reads_back(self):
        pack = packs.build()
        path = self.write('message-pack.json', json.dumps(pack, ensure_ascii=False))
        self.assertEqual(tool.read_pack(path), pack)
        self.assertIsInstance(tool.checked(pack), mp.Pack)

    def test_the_strict_read(self):
        cases = {'bom.json': b'\xef\xbb\xbf{}', 'latin.json': '{"a": "é"}'.encode('latin-1'), 'broken.json': b'{',
                 'big.json': b'{"a": "' + b'x' * (1048576) + b'"}'}
        for name, data in cases.items():
            with self.assertRaises(tool.MessagesError) as caught:
                tool.read_pack(self.write(name, data))
            self.assertEqual(str(caught.exception), 'messages_pack_file_invalid', name)
        with self.assertRaises(tool.MessagesError) as caught:
            tool.read_pack(self.write('twice.json', '{"a": 1, "a": 2}'))
        self.assertEqual(str(caught.exception), 'messages_pack_duplicate_key')
        for text in ('{"a": 1.5}', '{"a": NaN}', '{"a": Infinity}', '{"a": 1e3}'):
            with self.assertRaises(tool.MessagesError) as caught:
                tool.read_pack(self.write('number.json', text))
            self.assertEqual(str(caught.exception), 'messages_pack_number_invalid', text)
        self.assertEqual(tool.read_pack(self.write('edge.json', b'{"a": "' + b'x' * (1048576 - 10) + b'"}'))['a'][:3], 'xxx')

    def test_parse_first_names_the_place(self):
        pack = packs.build()
        pack['brand']['en'] = 'Changed after the digest'
        with self.assertRaises(tool.MessagesError) as caught:
            tool.checked(pack)
        self.assertEqual(str(caught.exception), 'messages_pack_invalid:digest')

    def test_the_reason(self):
        for reason in (None, '', '  ab  ', 'x' * 501, 'tab\there'):
            with self.assertRaises(tool.MessagesError):
                tool._reason(Namespace(reason=reason))
        self.assertEqual(tool._reason(Namespace(reason='  First pack  ')), 'First pack')


class Ids(Files):
    def body(self, pack, entry):
        return next(k for k in pack['index'][entry] if pack['templates'][k]['part'] == 'body')

    def unregistered(self):
        pack = packs.build(unregistered=('booking|whatsapp|en|online', 'booking|sms|hi|direct'))
        return pack, self.body(pack, 'booking|whatsapp|en|online'), self.body(pack, 'booking|sms|hi|direct')

    def test_a_new_revision_s_content_with_the_digest_made_again(self):
        pack, wa, sms = self.unregistered()
        self.assertNotIn(wa, pack['registered'])
        rows = tool.read_ids(self.ids_file([
            {'pack_template_key': wa, 'submit_digest': pack['templates'][wa]['submit_digest'], 'name': 'booking_new_en',
             'language': 'en'},
            {'pack_template_key': ' ' + sms + ' ', 'submit_digest': pack['templates'][sms]['submit_digest'], 'flow_id': 'flowAB12'},
        ], bom=True))
        new = tool.with_ids(pack, rows)
        self.assertEqual(new['registered'][wa], {'whatsapp': {'name': 'booking_new_en', 'language': 'en',
                                                              'digest': pack['templates'][wa]['submit_digest']}, 'sms': None})
        self.assertEqual(new['registered'][sms], {'whatsapp': None, 'sms': {'flow_id': 'flowAB12',
                                                                            'digest': pack['templates'][sms]['submit_digest']}})
        self.assertEqual(list(new['registered']), sorted(new['registered']))
        self.assertEqual(new['digest'], mp.pack_digest(new))
        self.assertNotEqual(new['digest'], pack['digest'])
        self.assertNotIn(wa, pack['registered'])  # the current pack is not changed in place
        parsed = tool.checked(new)
        self.assertEqual(parsed.registration(parsed.templates[wa])['name'], 'booking_new_en')

    def test_every_refusal_refuses_the_whole_file(self):
        pack, wa, sms = self.unregistered()
        good = {'pack_template_key': wa, 'submit_digest': pack['templates'][wa]['submit_digest'], 'name': 'n', 'language': 'en'}
        header = next(k for k in pack['index']['booking|whatsapp|en|online'] if pack['templates'][k]['part'] == 'header')
        email = self.body(pack, 'booking|email|en|online') if any(pack['templates'][k]['part'] == 'body'
                                                                   for k in pack['index']['booking|email|en|online']) else \
            pack['index']['booking|email|en|online'][0]
        cases = [({'pack_template_key': 'booking.sms.en.ffffffffffff'}, 'messages_ids_template_unknown'),
                 ({'pack_template_key': header}, 'messages_ids_template_unknown'),
                 ({'pack_template_key': email}, 'messages_ids_template_unknown'),
                 ({'submit_digest': '0' * 64}, 'messages_ids_wording_changed'),
                 ({'name': 'Has Capitals'}, 'messages_ids_row_invalid'), ({'language': 'english'}, 'messages_ids_row_invalid'),
                 ({'name': ''}, 'messages_ids_row_invalid')]
        for change, code in cases:
            rows = [dict(good), dict(good, **change)]
            with self.assertRaises(tool.MessagesError) as caught:
                tool.with_ids(pack, rows)
            self.assertEqual(str(caught.exception), code, change)
        sms_row = {'pack_template_key': sms, 'submit_digest': pack['templates'][sms]['submit_digest'], 'flow_id': 'has space'}
        with self.assertRaises(tool.MessagesError) as caught:
            tool.with_ids(pack, [sms_row])
        self.assertEqual(str(caught.exception), 'messages_ids_row_invalid')

    def test_the_csv_file(self):
        with self.assertRaises(tool.MessagesError) as caught:
            tool.read_ids(self.write('empty.csv', 'pack_template_key,submit_digest\n'))
        self.assertEqual(str(caught.exception), 'messages_ids_empty')
        for name, data in (('latin.csv', 'a\né'.encode('latin-1')), ('big.csv', b'a\n' + b'x' * 1048576)):
            with self.assertRaises(tool.MessagesError) as caught:
                tool.read_ids(self.write(name, data))
            self.assertEqual(str(caught.exception), 'messages_ids_file_invalid', name)


class Owner:
    """A stand-in for the owner's connection: answers the three statements the pack steps use."""
    def __init__(self, current=None, document=None, answer=None):
        self.current, self.document, self.answer, self.statements = current, document, answer, []

    def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters))
        if 'current_business' in statement:
            value = self.document
        elif 'message_pack_current' in statement:
            value = self.current
        else:
            value = self.answer if self.answer is not None else {'revision': 2, 'digest': parameters[0].obj['digest']}
        return mock.Mock(fetchone=lambda: (value,))


class Steps(Files):
    def run_tool(self, argv, owner, *, development=False):
        out, err, transactions = io.StringIO(), io.StringIO(), []
        profile = mock.Mock()
        profile.installation.document = {'project_id': 'example-practice'}

        @contextmanager
        def owner_transaction(connection, installation):
            transactions.append(connection)
            yield
        release = mock.patch('appointment_system.runtime.contained_release',
                             side_effect=ValueError('development build') if development else None,
                             return_value=(Path('/release/2.0.0'), 'digest'))
        with release, mock.patch('appointment_system.configuration.load', return_value=profile), \
                mock.patch('appointment_system.site_purge.configure'), \
                mock.patch('tools.install.connections.migration_connection', return_value=nullcontext(owner)) as connect, \
                mock.patch.object(tool, 'owner_transaction', side_effect=owner_transaction), \
                mock.patch.object(tool.sys, 'stdout', out), mock.patch.object(tool.sys, 'stderr', err):
            status = tool.main(argv, {'BOOKING_MIGRATION_DATABASE_URL': 'postgresql://owner@db.example.test/x'})
        return status, out.getvalue(), err.getvalue(), transactions, connect

    def document(self):
        return {'services': [{'meetings': ['google_meet', 'phone']}]}

    def test_load(self):
        pack = packs.build()
        path = self.write('message-pack.json', json.dumps(pack, ensure_ascii=False))
        owner = Owner(document=self.document())
        status, out, err, transactions, _ = self.run_tool(['load', str(path), '--reason', 'First pack'], owner)
        self.assertEqual((status, err, transactions), (0, '', [owner]))
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'load', 'revision': 2, 'digest': pack['digest']})
        statement, (sent, reason) = owner.statements[-1]
        self.assertEqual(statement, 'SELECT appointment_system.configure_message_pack(%s,%s)')
        self.assertEqual((sent.obj, reason), (pack, 'First pack'))

    def test_load_refusals_before_the_database(self):
        pack = packs.build()
        broken = dict(pack, brand={'en': 'x', 'hi': 'y'})
        cases = [(['load', '--reason', 'First pack'], 'messages_file_required'),
                 (['load', str(self.write('p.json', json.dumps(pack))), '--reason', 'x'], 'messages_reason_invalid'),
                 (['load', str(self.write('b.json', json.dumps(broken))), '--reason', 'First pack'], 'messages_pack_invalid:digest')]
        for argv, code in cases:
            status, out, err, transactions, connect = self.run_tool(argv, Owner())
            self.assertEqual((status, out, json.loads(err)), (1, '', {'status': 'failed', 'step': 'load', 'code': code}))
            connect.assert_not_called()

    def test_load_names_a_missing_meeting_line_first(self):
        pack = packs.build()
        del pack['formats']['hi']['forms']['meetingPhone']
        packs.redigest(pack)
        owner = Owner(document=self.document())
        status, _, err, _, _ = self.run_tool(['load', str(self.write('p.json', json.dumps(pack))), '--reason', 'First pack'], owner)
        self.assertEqual((status, json.loads(err)['code']), (1, 'messages_pack_meeting_words_missing:formats.hi.forms.meetingPhone'))
        self.assertFalse(any('configure_message_pack' in s for s, _ in owner.statements))

    def test_an_odd_database_answer_is_refused(self):
        path = self.write('p.json', json.dumps(packs.build()))
        status, _, err, _, _ = self.run_tool(['load', str(path), '--reason', 'First pack'],
                                             Owner(document=self.document(), answer={'revision': 2}))
        self.assertEqual((status, json.loads(err)['code']), (1, 'messages_answer_invalid'))

    def test_ids(self):
        pack = packs.build(unregistered=('booking|sms|en|online',))
        body = pack['index']['booking|sms|en|online'][0]
        path = self.ids_file([{'pack_template_key': body, 'submit_digest': pack['templates'][body]['submit_digest'],
                               'flow_id': 'flowNew1'}])
        owner = Owner(current={'revision': 1, 'digest': pack['digest'], 'pack': pack}, document=self.document())
        status, out, err, _, _ = self.run_tool(['ids', str(path), '--reason', 'Approved by MSG91'], owner)
        self.assertEqual((status, err), (0, ''))
        sent = owner.statements[-1][1][0].obj
        self.assertEqual(sent['registered'][body]['sms']['flow_id'], 'flowNew1')
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'ids', 'revision': 2,
                                           'digest': sent['digest'], 'recorded': 1})
        status, _, err, _, _ = self.run_tool(['ids', str(path), '--reason', 'Approved by MSG91'], Owner(current=None))
        self.assertEqual((status, json.loads(err)['code']), (1, 'messages_pack_missing'))
        status, _, err, _, _ = self.run_tool(['ids', '--reason', 'Approved by MSG91'], Owner())
        self.assertEqual(json.loads(err)['code'], 'messages_file_required')

    def test_both_refuse_a_development_build(self):
        pack_path = self.write('p.json', json.dumps(packs.build()))
        ids_path = self.ids_file([{'pack_template_key': 'x', 'submit_digest': 'y'}])
        for argv in (['load', str(pack_path), '--reason', 'First pack'], ['ids', str(ids_path), '--reason', 'Approved']):
            status, out, err, transactions, connect = self.run_tool(argv, Owner(), development=True)
            self.assertEqual((status, out, json.loads(err)['code'], transactions), (1, '', 'messages_failed', []))
            connect.assert_not_called()


if __name__ == '__main__':
    unittest.main()
