"""Chunk 04, lane M (plan section 11 C3; build map 11 section 7): the plug's message actions in Python
(`plug_actions_messages`), with the engine's answers and MSG91 stood in for. All invented.

The body shapes (`plug_refused`), the master's key only in owner scope (`not_allowed` for every client key and any other
scope), the engine's session and identity refusals (`lease_ended`, `not_allowed`), `messages.state` with the host's
declared channels, the three connection steps through the team's own `MessageConnections` (each refusal with its
status; a refused key recorded disconnected by `check`; a repeat answers the same), `messages.pack_load` (the pack judged
whole first; the engine's refusals with the place; the same digest answers its revision again) and `messages.ids` (the
current pack with the approved ids; its refusals), and that no answer carries a key. The database half is
`test_sql_plug_messages`.
"""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from uuid import uuid4

from appointment_system import plug_actions_messages as pm
from appointment_system.msg91 import Msg91Failure
from appointment_system.plug_token import PlugRefused
from appointment_system.service_control import ControlError
from . import owed_message_pack as packs
from .test_owed_p4_message_connections import SENDER_NUMBER, Connector, practice

REASON = 'Switched on from the room'


class Company:
    """The company login as `wiring.company`: answers each `plug_messages_*` call from its table, keeping the calls."""

    def __init__(self, **answers):
        self.connections = {'whatsapp': None, 'sms': None}
        self.answers, self.calls = answers, []
        self.pack = None

    def state(self):
        return {'code': 'ok', 'channels': {channel: {'connection': row and row['state'], 'mode': row and row['mode'],
                                                     'sender': row and row['sender'], 'checked_at': row and '2026-12-15T10:00:00Z'}
                                           for channel, row in self.connections.items()},
                'pack': None, 'today': {'sent': 3, 'limit': 200}, 'phone_code': {'switch': True, 'effective': False}}

    def call(self, statement, arguments):
        name = statement.split('appointment_system.')[1].split('(')[0]
        self.calls.append((name, arguments))
        answer = self.answers.get(name)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer(arguments) if callable(answer) else answer
        if name == 'plug_messages_state':
            return self.state()
        if name == 'plug_messages_record':
            _, _, _, channel, state, mode, sender = arguments
            self.connections[channel] = {'state': state, 'mode': mode, 'sender': sender}
            return {'code': 'ok', 'channel': channel, 'state': state, 'mode': mode, 'sender': sender,
                    'checked_at': '2026-12-15T10:00:00Z'}
        if name == 'plug_messages_pack':
            pack = arguments[3]
            if pack is None:
                return {'code': 'ok', 'pack': self.pack}
            pack = pack.obj
            if self.pack is None or self.pack['digest'] != pack['digest']:
                self.pack = {'revision': (self.pack or {'revision': 0})['revision'] + 1, 'digest': pack['digest'], 'pack': pack}
            return {'code': 'loaded', 'revision': self.pack['revision'], 'digest': self.pack['digest']}
        raise AssertionError(name)


def context(action_body, *, role='master', scope='owner', company=None, connector=None, mode=None, host=True):
    company = company or Company()
    messages = pm.MessageHost(connector if connector is not None else Connector(), mode or practice()) if host else None
    return SimpleNamespace(body=action_body, claims=SimpleNamespace(rol=role, grt=None if role == 'master' else ('website.change',)),
                           scope=scope, session='a' * 64, csrf='b' * 64, client='client.example.test',
                           place='https://practice.example.test/company/booking-support', features=None,
                           wiring=SimpleNamespace(company=company, portal_store=None, wake=None, publisher=None, studio=None,
                                                  messages=messages))


def step(channel='whatsapp', **changes):
    return {'operation_id': str(uuid4()), 'channel': channel, 'reason': REASON} | changes


def run(action, body, **options):
    ctx = context(body, **options)
    return pm.HANDLERS[action](ctx), ctx


class Shapes(unittest.TestCase):
    def refused(self, action, body, code='plug_refused'):
        with self.assertRaises(PlugRefused) as caught:
            run(action, body)
        self.assertEqual(caught.exception.code, code, (action, body))

    def test_each_body_exactly(self):
        pack = packs.build()
        for action, body in (('messages.state', {'extra': 1}), ('messages.connect', {'channel': 'sms', 'reason': REASON}),
                             ('messages.check', step(extra=True)), ('messages.disconnect', step(channel=5)),
                             ('messages.connect', step(operation_id='not-a-uuid')),
                             ('messages.pack_load', {'operation_id': str(uuid4()), 'pack': 'text', 'reason': REASON}),
                             ('messages.pack_load', {'operation_id': str(uuid4()), 'pack': pack}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': [], 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': [{'pack_template_key': 'k'}], 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': [{'pack_template_key': 'k', 'submit_digest': 1}],
                                               'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': [{'pack_template_key': 'k', 'submit_digest': 'd',
                                                                                         'other': 'x'}], 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': ['row'], 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()),
                                               'rows': [{'pack_template_key': 'k', 'submit_digest': 'd'}] * 1001, 'reason': REASON}),
                             ('messages.ids', {'operation_id': str(uuid4()), 'rows': [{'pack_template_key': 'k', 'submit_digest': 'd'}],
                                               'reason': 5})):
            with self.subTest(action=action):
                self.refused(action, body)
        with self.assertRaises(PlugRefused):
            pm.check_body('messages.unknown', {})
        with self.assertRaises(PlugRefused):
            pm.check_body('messages.state', [])

    def test_values_the_models_refuse_are_input_refusals(self):
        for action, body in (('messages.connect', step(channel='email')), ('messages.check', step(reason='no')),
                             ('messages.disconnect', step(reason='two\nlines')),
                             ('messages.pack_load', {'operation_id': str(uuid4()), 'pack': {}, 'reason': ' x '})):
            with self.subTest(action=action, body=body):
                self.refused(action, body, 'invalid_request')


class OnlyTheMaster(unittest.TestCase):
    def test_every_client_key_and_any_other_scope_is_refused_before_any_call(self):
        bodies = {'messages.state': {}, 'messages.connect': step(), 'messages.check': step(), 'messages.disconnect': step(),
                  'messages.pack_load': {'operation_id': str(uuid4()), 'pack': packs.build(), 'reason': REASON},
                  'messages.ids': {'operation_id': str(uuid4()), 'rows': [{'pack_template_key': 'k', 'submit_digest': 'd'}],
                                   'reason': REASON}}
        for action, body in bodies.items():
            for role, scope in (('client_owner', 'owner'), ('client_staff', 'provider'), ('master', 'provider'), ('master', None)):
                with self.subTest(action=action, role=role, scope=scope):
                    company = Company()
                    with self.assertRaises(PlugRefused) as caught:
                        run(action, body, role=role, scope=scope, company=company)
                    self.assertEqual(caught.exception.code, 'not_allowed')
                    self.assertEqual(company.calls, [])

    def test_the_engine_s_refusals_of_the_session_and_the_identity(self):
        for answer, code in (({'code': 'access_unavailable'}, 'lease_ended'), ({'code': 'not_allowed'}, 'not_allowed'),
                             ({'nothing': True}, 'plug_unavailable'), (None, 'plug_unavailable')):
            with self.subTest(answer=answer):
                company = Company(plug_messages_state=lambda arguments, value=answer: value)
                with self.assertRaises(PlugRefused) as caught:
                    run('messages.state', {}, company=company)
                self.assertEqual(caught.exception.code, code)

    def test_a_raised_engine_refusal_answers_its_code(self):
        company = Company(plug_messages_state=ControlError('company_state_changed', 409))
        (status, answer), _ = run('messages.state', {}, company=company)
        self.assertEqual((status, answer), (409, {'code': 'company_state_changed'}))
        company = Company(plug_messages_state=ControlError('company_session_required', 401))
        with self.assertRaises(ControlError):
            run('messages.state', {}, company=company)


class State(unittest.TestCase):
    def test_what_it_shows(self):
        company = Company()
        company.connections['sms'] = {'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE'}
        (status, answer), ctx = run('messages.state', {}, company=company, connector=Connector(channels=('sms',)))
        self.assertEqual(status, 200)
        self.assertEqual(answer['channels'], {
            'whatsapp': {'declared': False, 'connection': None, 'mode': None, 'sender': None, 'checked_at': None},
            'sms': {'declared': True, 'connection': 'ready', 'mode': 'practice', 'sender': 'EXMPLE',
                    'checked_at': '2026-12-15T10:00:00Z'}})
        self.assertEqual((answer['code'], answer['pack'], answer['today'], answer['phone_code']),
                         ('ok', None, {'sent': 3, 'limit': 200}, {'switch': True, 'effective': False}))
        self.assertEqual(company.calls, [('plug_messages_state', (ctx.session, ctx.client, ctx.place))])
        # Without the host's message values nothing is declared.
        (status, answer), _ = run('messages.state', {}, host=False)
        self.assertEqual({channel: row['declared'] for channel, row in answer['channels'].items()},
                         {'whatsapp': False, 'sms': False})
        self.assertEqual(repr(pm.MessageHost(Connector(), practice())), 'MessageHost()')

    def test_an_answer_of_another_shape_is_unavailable(self):
        for change in ({'code': 'ok', 'channels': {'whatsapp': {}}}, {'code': 'refused', 'channels': {}},
                       {'code': 'ok', 'channels': {'whatsapp': None, 'sms': None}}):
            with self.subTest(change=change):
                with self.assertRaises(PlugRefused) as caught:
                    run('messages.state', {}, company=Company(plug_messages_state=change))
                self.assertEqual(caught.exception.code, 'plug_unavailable')


class Steps(unittest.TestCase):
    def test_connect_check_and_disconnect(self):
        company = Company()
        connector = Connector()
        (status, answer), _ = run('messages.connect', step(), company=company, connector=connector)
        self.assertEqual((status, answer), (200, {'code': 'connected', 'channel': 'whatsapp', 'mode': 'practice',
                                                  'sender': SENDER_NUMBER}))
        self.assertEqual(connector.reads, ['whatsapp'])
        recorded = [arguments[3:] for name, arguments in company.calls if name == 'plug_messages_record']
        self.assertEqual(recorded, [('whatsapp', 'ready', 'practice', SENDER_NUMBER)])
        # A repeat with the same operation sets the same state and answers the same words.
        again = step()
        first, _ = run('messages.connect', again, company=company, connector=connector)
        second, _ = run('messages.connect', again, company=company, connector=connector)
        self.assertEqual(first, second)
        (status, answer), _ = run('messages.check', step(), company=company, connector=connector)
        self.assertEqual((status, answer), (200, {'code': 'checked', 'channel': 'whatsapp', 'state': 'ready', 'mode': 'practice'}))
        (status, answer), _ = run('messages.disconnect', step(), company=company, connector=connector)
        self.assertEqual((status, answer), (200, {'code': 'disconnected', 'channel': 'whatsapp'}))
        self.assertEqual(company.connections['whatsapp']['state'], 'disconnected')
        # After the disconnect, a check finds the channel not connected.
        (status, answer), _ = run('messages.check', step(), company=company, connector=connector)
        self.assertEqual((status, answer), (409, {'code': 'not_connected'}))

    def test_every_refusal_with_its_status(self):
        def ready():
            company = Company()
            company.connections['sms'] = {'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE'}
            return company
        from appointment_system.message_mode import MessageMode
        cases = [
            ('messages.connect', {'host': False}, (422, 'msg91_missing')),
            ('messages.connect', {'connector': Connector(channels=('whatsapp',))}, (422, 'channel_not_declared')),
            ('messages.connect', {'mode': MessageMode('production', False, None, None, False)}, (422, 'mode_not_declared')),
            ('messages.connect', {'mode': MessageMode('test', False, 'practice', None, False)}, (422, 'practice_recipients_missing')),
            ('messages.connect', {'connector': Connector(answer=Msg91Failure('message_credentials_rejected'))},
             (422, 'credentials_refused')),
            ('messages.connect', {'connector': Connector(answer=Msg91Failure('message_provider_unavailable'))},
             (503, 'provider_unavailable')),
            ('messages.connect', {'company': Company(plug_messages_record={'code': 'connection_refused'})},
             (422, 'connection_refused')),
            ('messages.check', {}, (409, 'not_connected')),
            ('messages.disconnect', {}, (409, 'not_connected')),
            ('messages.check', {'company': ready(), 'mode': MessageMode('production', False, 'live', None, False)},
             (409, 'mode_changed')),
        ]
        for action, options, expected in cases:
            with self.subTest(action=action, expected=expected):
                (status, answer), _ = run(action, step('sms'), **options)
                self.assertEqual((status, answer), (expected[0], {'code': expected[1]}))

    def test_a_refused_key_at_check_records_the_channel_disconnected(self):
        company = Company()
        company.connections['sms'] = {'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE'}
        (status, answer), _ = run('messages.check', step('sms'), company=company,
                                  connector=Connector(answer=Msg91Failure('message_credentials_rejected')))
        self.assertEqual((status, answer), (422, {'code': 'credentials_refused'}))
        self.assertEqual(company.connections['sms']['state'], 'disconnected')
        # An outage changes nothing.
        company.connections['sms'] = {'state': 'ready', 'mode': 'practice', 'sender': 'EXMPLE'}
        (status, answer), _ = run('messages.check', step('sms'), company=company,
                                  connector=Connector(answer=Msg91Failure('message_provider_unavailable')))
        self.assertEqual((status, answer, company.connections['sms']['state']), (503, {'code': 'provider_unavailable'}, 'ready'))

    def test_no_answer_carries_a_key(self):
        from .test_owed_p4_msg91 import AUTHKEY, KEYS
        for action in ('messages.connect', 'messages.check', 'messages.disconnect', 'messages.state'):
            body = {} if action == 'messages.state' else step()
            (_, answer), _ = run(action, body)
            for secret in (AUTHKEY, *KEYS):
                self.assertNotIn(secret, repr(answer))


class Packs(unittest.TestCase):
    def body(self, pack, **changes):
        return {'operation_id': str(uuid4()), 'pack': pack, 'reason': REASON} | changes

    def test_a_load_and_its_repeat(self):
        company = Company()
        pack = packs.build()
        (status, answer), ctx = run('messages.pack_load', self.body(pack), company=company)
        self.assertEqual((status, answer), (200, {'code': 'loaded', 'revision': 1, 'digest': pack['digest']}))
        name, arguments = company.calls[-1]
        self.assertEqual((name, arguments[:3], arguments[3].obj, arguments[4]),
                         ('plug_messages_pack', (ctx.session, ctx.client, ctx.place), pack, REASON))
        # The same digest answers its revision again.
        (status, again), _ = run('messages.pack_load', self.body(pack), company=company)
        self.assertEqual(again, answer)

    def test_a_pack_judged_invalid_is_never_sent_to_the_engine(self):
        company = Company()
        pack = packs.build()
        pack['digest'] = '0' * 64
        (status, answer), _ = run('messages.pack_load', self.body(pack), company=company)
        self.assertEqual((status, answer['code'], answer['place']), (422, 'message_pack_invalid', 'digest'))
        self.assertEqual(company.calls, [])

    def test_the_engine_s_refusals(self):
        for answer, expected in (({'code': 'message_pack_meeting_words_missing', 'place': 'en meetingVisit'},
                                  {'code': 'message_pack_meeting_words_missing', 'place': 'en meetingVisit'}),
                                 ({'code': 'message_pack_invalid'}, {'code': 'message_pack_invalid'}),
                                 ({'code': 'invalid_request'}, {'code': 'invalid_request'})):
            with self.subTest(answer=answer):
                (status, body), _ = run('messages.pack_load', self.body(packs.build()),
                                        company=Company(plug_messages_pack=answer))
                self.assertEqual((status, body), (422, expected))
        for odd in ({'code': 'loaded'}, {'code': 'something_else'}):
            with self.subTest(odd=odd):
                with self.assertRaises(PlugRefused) as caught:
                    run('messages.pack_load', self.body(packs.build()), company=Company(plug_messages_pack=odd))
                self.assertEqual(caught.exception.code, 'plug_unavailable')

    def rows(self, pack, channel='whatsapp', **changes):
        found = []
        for key, template in sorted(pack['templates'].items()):
            if template['part'] == 'body' and template['channel'] == channel:
                row = {'pack_template_key': key, 'submit_digest': template['submit_digest']}
                row |= ({'name': 'synthetic_' + key[-6:], 'language': 'en'} if channel == 'whatsapp' else {'flow_id': 'flow' + key[-6:]})
                found.append(row | changes)
                if len(found) == 2:
                    return found

    def test_ids(self):
        company = Company()
        pack = packs.build(unregistered=('booking|whatsapp|en|online',))
        body = {'operation_id': str(uuid4()), 'rows': [], 'reason': REASON}
        # No pack yet.
        (status, answer), _ = run('messages.ids', body | {'rows': self.rows(pack)}, company=company)
        self.assertEqual((status, answer), (409, {'code': 'message_pack_missing'}))
        run('messages.pack_load', {'operation_id': str(uuid4()), 'pack': pack, 'reason': REASON}, company=company)
        rows = self.rows(pack) + self.rows(pack, 'sms')
        (status, answer), _ = run('messages.ids', body | {'rows': rows}, company=company)
        self.assertEqual((status, answer['code'], answer['revision'], answer['recorded']), (200, 'loaded', 2, 4))
        recorded = company.pack['pack']['registered']
        for row in rows:
            self.assertIn(row['pack_template_key'], recorded)
        # The same rows again: the same pack, so the same revision.
        (status, again), _ = run('messages.ids', body | {'rows': rows}, company=company)
        self.assertEqual(again, answer)
        for changed, code in (({'pack_template_key': 'nothing.here'}, 'messages_ids_template_unknown'),
                              ({'submit_digest': 'f' * 64}, 'messages_ids_wording_changed'),
                              ({'name': 'Not Allowed'}, 'messages_ids_row_invalid'),
                              ({'language': 'english'}, 'messages_ids_row_invalid')):
            with self.subTest(code=code):
                (status, answer), _ = run('messages.ids', body | {'rows': self.rows(pack, **changed)}, company=company)
                self.assertEqual((status, answer), (422, {'code': code}))
        (status, answer), _ = run('messages.ids', body | {'rows': self.rows(pack, 'sms', flow_id='no flow')}, company=company)
        self.assertEqual((status, answer), (422, {'code': 'messages_ids_row_invalid'}))

    def test_ids_that_leave_the_pack_invalid(self):
        company = Company()
        pack = packs.build()
        company.pack = {'revision': 1, 'digest': pack['digest'], 'pack': deepcopy(pack) | {'site': 'not a site'}}
        (status, answer), _ = run('messages.ids', {'operation_id': str(uuid4()), 'rows': self.rows(pack), 'reason': REASON},
                                  company=company)
        self.assertEqual((status, answer['code']), (422, 'message_pack_invalid'))


if __name__ == '__main__':
    unittest.main()
