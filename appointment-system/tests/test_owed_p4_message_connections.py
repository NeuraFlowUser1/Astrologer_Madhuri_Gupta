"""Tests owed by P4 G6, Python side (`message_connections.py`, `tools.messages connect|check|disconnect`; chunk 03, lane T2).

The owner check and the `SET LOCAL` limits as `OwnerConnection` issues them; a refused key or a missing value
recorded `disconnected`; an outage unchanged; `mode_changed` refused; the local `check` refusing `msg91_missing`
without recording anything; the hidden prompts; the output filter; the development-build refusal. The SQL side
(`configure_message_connection`: owner only, `live` refused outside production) is in `test_sql_owed_message_setup`.
"""
from contextlib import contextmanager, nullcontext
import getpass
import io
import json
from pathlib import Path
import unittest
from unittest import mock

import psycopg

from appointment_system import message_connections as mc
from appointment_system.connection import StorageUnavailable
from appointment_system.message_mode import MessageMode, PracticeRecipients
from appointment_system.msg91 import Msg91Failure
from tools import messages as tool

SENDER_NUMBER = '919800000099'


def practice():
    return MessageMode('test', False, 'practice', PracticeRecipients(['+919876543210'], ['owner@example.test']), True)


class Database:
    def __init__(self, saved=None, answer=None):
        self.saved, self.records, self.answer = dict(saved or {}), [], answer

    def configure(self, channel, state, mode, sender):
        self.records.append((channel, state, mode, sender))
        if self.answer is not None:
            return self.answer
        self.saved[channel] = {'state': state, 'mode': mode, 'sender': sender, 'checked_at': '2026-12-08T10:00:00Z'}
        return dict(self.saved[channel], channel=channel)

    def state(self, channel):
        return self.saved.get(channel)


class Connector:
    def __init__(self, channels=('whatsapp', 'sms'), answer=True):
        self.channels, self.answer, self.reads = channels, answer, []

    def declares(self, channel):
        return channel in self.channels

    def address(self, channel):
        return {'whatsapp': SENDER_NUMBER, 'sms': 'EXMPLE'}[channel]

    def check(self, channel):
        self.reads.append(channel)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def ready(channel='whatsapp', mode='practice'):
    return {channel: {'state': 'ready', 'mode': mode, 'sender': SENDER_NUMBER}}


class Steps(unittest.TestCase):
    def refused(self, call, *arguments):
        with self.assertRaises(mc.MessageConnectionRefused) as caught:
            call(*arguments)
        return caught.exception.code

    def test_connect_records_ready_in_the_accepted_mode_with_its_sender(self):
        database, connector = Database(), Connector()
        answer = mc.MessageConnections(database, connector, practice()).connect('whatsapp')
        self.assertEqual(answer, {'code': 'ready', 'channel': 'whatsapp', 'state': 'ready', 'mode': 'practice',
                                  'sender': SENDER_NUMBER})
        self.assertEqual((database.records, connector.reads), ([('whatsapp', 'ready', 'practice', SENDER_NUMBER)], ['whatsapp']))
        answer = mc.MessageConnections(Database(), Connector(), practice()).connect('sms')
        self.assertEqual(answer['sender'], 'EXMPLE')

    def test_connect_refusals_record_nothing(self):
        cases = [('email', Connector(), practice(), 'channel_invalid'),
                 ('whatsapp', None, practice(), 'msg91_missing'),
                 ('sms', Connector(channels=('whatsapp',)), practice(), 'channel_not_declared'),
                 ('whatsapp', Connector(), None, 'mode_not_declared'),
                 ('whatsapp', Connector(), MessageMode('production', False, None, None, False), 'mode_not_declared'),
                 ('whatsapp', Connector(), MessageMode('test', False, 'practice', None, False), 'practice_recipients_missing'),
                 ('whatsapp', Connector(answer=Msg91Failure('message_credentials_rejected')), practice(), 'credentials_refused'),
                 ('whatsapp', Connector(answer=Msg91Failure('message_provider_unavailable')), practice(), 'provider_unavailable'),
                 ('whatsapp', Connector(answer=False), practice(), 'provider_unavailable')]
        for channel, connector, mode, code in cases:
            database = Database()
            self.assertEqual(self.refused(mc.MessageConnections(database, connector, mode).connect, channel), code)
            self.assertEqual(database.records, [], code)
        # A database answer that is not the state asked for is refused.
        for answer in ('ready', {'state': 'disconnected'}):
            self.assertEqual(self.refused(mc.MessageConnections(Database(answer=answer), Connector(), practice()).connect,
                                          'whatsapp'), 'connection_refused')

    def test_check_passes_without_writing(self):
        database = Database(ready())
        answer = mc.MessageConnections(database, Connector(), practice()).check('whatsapp')
        self.assertEqual(answer, {'code': 'passed', 'channel': 'whatsapp', 'state': 'ready', 'mode': 'practice',
                                  'sender': SENDER_NUMBER})
        self.assertEqual(database.records, [])

    def test_a_refused_key_or_a_missing_value_records_disconnected(self):
        for connector, code in ((Connector(answer=Msg91Failure('message_credentials_rejected')), 'credentials_refused'),
                                (None, 'msg91_missing'), (Connector(channels=('sms',)), 'channel_not_declared')):
            database = Database(ready())
            self.assertEqual(self.refused(mc.MessageConnections(database, connector, practice()).check, 'whatsapp'), code)
            self.assertEqual(database.records, [('whatsapp', 'disconnected', 'practice', SENDER_NUMBER)], code)

    def test_an_outage_or_a_changed_mode_changes_nothing(self):
        for connector, mode, code in ((Connector(answer=Msg91Failure('delivery_unknown')), practice(), 'provider_unavailable'),
                                      (Connector(), MessageMode('production', False, 'live', None, False), 'mode_changed'),
                                      (Connector(), None, 'mode_not_declared')):
            database = Database(ready())
            self.assertEqual(self.refused(mc.MessageConnections(database, connector, mode).check, 'whatsapp'), code)
            self.assertEqual(database.records, [], code)
        for saved in ({}, {'whatsapp': {'state': 'disconnected', 'mode': 'practice', 'sender': None}}, {'whatsapp': 'odd'}):
            self.assertEqual(self.refused(mc.MessageConnections(Database(saved), Connector(), practice()).check, 'whatsapp'),
                             'not_connected')

    def test_disconnect_and_state(self):
        database = Database(ready())
        service = mc.MessageConnections(database, None, None)
        self.assertEqual(service.disconnect('whatsapp'), {'code': 'disconnected', 'channel': 'whatsapp',
                                                          'state': 'disconnected', 'mode': 'practice', 'sender': SENDER_NUMBER})
        self.assertEqual(service.state('whatsapp')['state'], 'disconnected')
        self.assertEqual(service.state('sms'), {'code': 'state', 'channel': 'sms', 'state': None, 'mode': None, 'sender': None})
        self.assertEqual(self.refused(service.disconnect, 'sms'), 'not_connected')
        self.assertEqual(self.refused(service.state, 'telegram'), 'channel_invalid')

    def test_fixed_words(self):
        for code, words in mc.MessageConnectionRefused.MESSAGES.items():
            refusal = mc.MessageConnectionRefused(code)
            self.assertEqual((refusal.code, refusal.message), (code, words))
        self.assertEqual(mc.MessageConnectionRefused('invalid message connection').code, 'connection_refused')


class FakeResult:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, owner=True, value=None, error=None):
        self.statements, self.owner, self.value, self.error, self.transactions = [], owner, value, error, 0

    @contextmanager
    def transaction(self):
        self.transactions += 1
        yield

    def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters))
        if statement.startswith('SELECT pg_has_role'):
            return FakeResult((self.owner,))
        if statement.startswith('SET LOCAL'):
            return FakeResult(None)
        if self.error is not None:
            raise self.error
        return FakeResult((self.value,))


class Owner(unittest.TestCase):
    def test_limits_then_the_owner_check_then_the_statement_in_one_transaction(self):
        connection = FakeConnection(value={'state': 'ready'})
        self.assertEqual(mc.OwnerConnection(connection).configure('sms', 'ready', 'practice', 'EXMPLE'), {'state': 'ready'})
        self.assertEqual(connection.transactions, 1)
        self.assertEqual([s for s, _ in connection.statements],
                         ["SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'",
                          "SELECT pg_has_role(session_user,'appointment_system_owner','MEMBER')",
                          'SELECT appointment_system.configure_message_connection(%s,%s,%s,%s)'])
        self.assertEqual(connection.statements[2][1], ('sms', 'ready', 'practice', 'EXMPLE'))
        connection = FakeConnection(value=None)
        self.assertIsNone(mc.OwnerConnection(connection).state('whatsapp'))
        self.assertIn("to_jsonb(c)-'channel'", connection.statements[2][0])

    def test_a_given_transaction_is_used(self):
        used = []

        @contextmanager
        def transaction():
            used.append(True)
            yield
        connection = FakeConnection(value={})
        mc.OwnerConnection(connection, transaction=transaction).state('sms')
        self.assertEqual((used, connection.transactions), ([True], 0))

    def test_not_the_owner(self):
        connection = FakeConnection(owner=False)
        with self.assertRaises(mc.MessageConnectionRefused) as caught:
            mc.OwnerConnection(connection).state('sms')
        self.assertEqual(caught.exception.code, 'owner_required')
        self.assertEqual(len(connection.statements), 2)  # the statement itself never ran

    def test_database_errors(self):
        refused = psycopg.errors.RaiseException('x')
        with mock.patch.object(type(refused), 'sqlstate', 'P0422'), \
                mock.patch.object(type(refused), 'diag', mock.PropertyMock(return_value=mock.Mock(message_primary=' mode_changed '))):
            with self.assertRaises(mc.MessageConnectionRefused) as caught:
                mc.OwnerConnection(FakeConnection(error=refused)).state('sms')
        self.assertEqual(caught.exception.code, 'mode_changed')
        with self.assertRaises(StorageUnavailable):
            mc.OwnerConnection(FakeConnection(error=psycopg.OperationalError('down'))).state('sms')


class Tool(unittest.TestCase):
    def test_the_output_filter(self):
        answer = {'code': 'ready', 'channel': 'sms', 'state': 'ready', 'mode': 'live', 'sender': 'EXMPLE',
                  'authkey': 'never', 'checked_at': 'x'}
        self.assertEqual(tool.shown(answer), {'code': 'ready', 'channel': 'sms', 'state': 'ready', 'mode': 'live',
                                              'sender': 'EXMPLE'})
        with self.assertRaises(tool.MessagesError):
            tool.shown(['ready'])

    def test_run_dispatches_each_step(self):
        service = mock.Mock()
        for step in tool.CONNECTION_STEPS:
            getattr(service, step).return_value = {'code': step, 'secret': 'x'}
            self.assertEqual(tool.run(service, step, 'sms'), {'code': step})
            getattr(service, step).assert_called_once_with('sms')
        with self.assertRaises(tool.MessagesError):
            tool.run(service, 'load', 'sms')

    def test_the_local_check_refuses_without_a_value_and_records_nothing(self):
        database = Database(ready())
        service = tool.local_service(database, None, practice(), message_connections=mc)
        with self.assertRaises(mc.MessageConnectionRefused) as caught:
            service.check('whatsapp')
        self.assertEqual((caught.exception.code, database.records), ('msg91_missing', []))
        with self.assertRaises(mc.MessageConnectionRefused) as caught:
            service.check('fax')
        self.assertEqual(caught.exception.code, 'channel_invalid')
        self.assertEqual(tool.local_service(Database(ready()), Connector(), practice(), message_connections=mc)
                         .check('whatsapp')['code'], 'passed')

    def test_hidden_prompts_never_echo(self):
        with mock.patch.object(tool.sys, 'stdin', io.StringIO('typed')):
            with self.assertRaises(tool.MessagesError) as caught:
                tool.hidden('Value: ')
        self.assertEqual(str(caught.exception), 'messages_private_terminal_required')
        terminal = mock.Mock(isatty=lambda: True)
        with mock.patch.object(tool.sys, 'stdin', terminal), \
                mock.patch.object(tool.getpass, 'getpass', side_effect=lambda prompt: __import__('warnings').warn(
                    'echo', getpass.GetPassWarning)):
            with self.assertRaises(tool.MessagesError):
                tool.hidden('Value: ')
        with mock.patch.object(tool.sys, 'stdin', terminal), mock.patch.object(tool.getpass, 'getpass', return_value='v') as ask:
            self.assertEqual(tool.hidden('Value: '), 'v')
        ask.assert_called_once_with('Value: ')

    def main(self, argv, environment, **patches):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tool.sys, 'stdout', out), mock.patch.object(tool.sys, 'stderr', err):
            status = tool.main(argv, environment)
        return status, out.getvalue(), err.getvalue()

    def test_a_channel_is_required_and_failures_are_one_fixed_line(self):
        status, out, err = self.main(['connect'], {})
        self.assertEqual((status, out, json.loads(err)), (1, '', {'status': 'failed', 'step': 'connect',
                                                                   'code': 'messages_channel_required'}))

    def test_a_development_build_is_refused_before_anything_is_read(self):
        hidden = 'authkey-that-must-not-print-0123'
        with mock.patch('appointment_system.runtime.contained_release', side_effect=ValueError('development build')), \
                mock.patch('tools.install.connections.migration_connection') as connected:
            status, out, err = self.main(['connect', '--channel', 'sms'], {'BOOKING_MSG91': hidden})
        self.assertEqual((status, out), (1, ''))
        self.assertEqual(json.loads(err), {'status': 'failed', 'step': 'connect', 'code': 'messages_failed'})
        connected.assert_not_called()
        self.assertNotIn(hidden, err)

    def connection_step(self, argv, environment, *, service_answer=None, refusal=None, prompts=()):
        profile = mock.Mock()
        profile.installation.document = {'project_id': 'example-practice'}
        seen = {}

        def local(database, connector, mode, *, message_connections):
            seen['database'], seen['connector'], seen['mode'] = database, connector, mode
            service = mock.Mock()
            for step in tool.CONNECTION_STEPS:
                if refusal is not None:
                    getattr(service, step).side_effect = mc.MessageConnectionRefused(refusal)
                else:
                    getattr(service, step).return_value = service_answer
            return service

        def migration(address, installation):
            seen['address'] = address
            return nullcontext(mock.Mock())
        asked = list(prompts)
        loaded = []
        with mock.patch('appointment_system.runtime.contained_release', return_value=(Path('/release/2.0.0'), 'digest')), \
                mock.patch('appointment_system.configuration.load', side_effect=lambda path: loaded.append(path) or profile), \
                mock.patch('appointment_system.site_purge.configure') as purge, \
                mock.patch('appointment_system.msg91.host_msg91', side_effect=lambda source: (source.get('BOOKING_MSG91'), None, {})), \
                mock.patch('appointment_system.message_mode.message_mode', return_value='mode'), \
                mock.patch('tools.install.connections.migration_connection', side_effect=migration), \
                mock.patch.object(tool, 'local_service', side_effect=local), \
                mock.patch.object(tool, 'hidden', side_effect=lambda prompt: asked.pop(0)) as hidden:
            result = self.main(argv, environment)
        seen['hidden'] = [c.args[0] for c in hidden.call_args_list]
        seen['purged_with'] = purge.call_args.args[0]
        self.assertEqual(loaded, [Path('/release/appointment-settings/project.json')])
        return result, seen

    def test_the_step_prints_only_the_shown_words(self):
        environment = {'BOOKING_MIGRATION_DATABASE_URL': 'postgresql://owner:secret@db.example.test/x', 'BOOKING_MSG91': 'value'}
        answer = {'code': 'ready', 'channel': 'sms', 'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE', 'authkey': 'k'}
        (status, out, err), seen = self.connection_step(['connect', '--channel', 'sms'], environment, service_answer=answer)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'connect', 'code': 'ready', 'channel': 'sms',
                                           'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE'})
        self.assertEqual((seen['address'], seen['connector'], seen['mode'], seen['hidden']),
                         (environment['BOOKING_MIGRATION_DATABASE_URL'], 'value', 'mode', []))
        self.assertEqual(seen['purged_with'], {})  # the copied environment was cleared once read
        self.assertNotIn('secret', out)

    def test_the_hidden_value_and_the_hidden_address(self):
        (status, out, _), seen = self.connection_step(['check', '--channel', 'whatsapp', '--hidden-value'], {},
                                                      service_answer={'code': 'passed'},
                                                      prompts=['typed-msg91-value', 'postgresql://typed'])
        self.assertEqual(status, 0)
        self.assertEqual(seen['hidden'], ['The protected MSG91 value (input hidden): ', 'Database owner address (input hidden): '])
        self.assertEqual((seen['connector'], seen['address']), ('typed-msg91-value', 'postgresql://typed'))
        self.assertNotIn('typed', out)

    def test_a_refusal_is_one_line_on_stderr(self):
        (status, out, err), _ = self.connection_step(['disconnect', '--channel', 'sms'],
                                                     {'BOOKING_MIGRATION_DATABASE_URL': 'postgresql://x'}, refusal='not_connected')
        self.assertEqual((status, out), (1, ''))
        self.assertEqual(json.loads(err), {'status': 'refused', 'step': 'disconnect', 'code': 'not_connected',
                                           'message': 'This channel is not connected.'})

    def test_cancelled(self):
        with mock.patch.object(tool, 'connection_step', side_effect=KeyboardInterrupt):
            status, out, err = self.main(['check', '--channel', 'sms'], {})
        self.assertEqual((status, err.strip()), (1, 'Message step cancelled.'))


if __name__ == '__main__':
    unittest.main()
