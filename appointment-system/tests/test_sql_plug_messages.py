"""Chunk 04, lane M (plan section 11 C3; build map 11 sections 7 and 8, row 080; RD-91): the plug's message actions on a
real database. All invented.

080's three functions (`plug_messages_state`, `plug_messages_record`, `plug_messages_pack`) are reached only by the
company login, in the master's owner scope: a client key's lease answers `not_allowed`, any other session
`access_unavailable`, and nothing changes. The handlers of `plug_actions_messages` run here on a checked context, as
`plug_routes` hands it over, with MSG91 stood in for (`test_owed_p4_message_connections.Connector`): the three connection
steps record through the team's own writer (`configure_message_connection`), a pack loaded through the plug is the pack
the team's `load` saves (same revision, digest, content and reason), a repeat adds no revision, `messages.ids` records
the approved ids exactly as `python -m tools.messages ids` does, and the database's own refusals answer their codes (the
missing meeting line named as the Python check names it).
"""
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from appointment_system import plug_actions_messages as pm
from appointment_system.message_registration import RegistrationRefused, meeting_words
from appointment_system.msg91 import Msg91Failure
from appointment_system.plug_token import PlugRefused
from tools.checks.sql_target import literal
from tools.messages import with_ids as tools_with_ids
from . import owed_message_pack as packs
from .owed_outbox import FORGET
from .plug_fixtures import lease
from .test_owed_p4_message_connections import SENDER_NUMBER, Connector, practice
from .test_plug_days_off import Company
from .test_sql_owed_outbox_events import EventsFixture

REASON = 'Loaded from the room'
FUNCTIONS = ('appointment_system.plug_messages_state(text,text,text)',
             'appointment_system.plug_messages_record(text,text,text,text,text,text,text)',
             'appointment_system.plug_messages_pack(text,text,text,jsonb,text)')
ACCESS = ('appointment_system_web_access', 'appointment_system_staff_access', 'appointment_system_worker_access',
          'appointment_system_backup_access', 'appointment_system_maintenance_access',
          'appointment_system_public_read_access', 'appointment_system_provider_access', 'appointment_system_company_access')
ROWS = ('SELECT coalesce(jsonb_agg(jsonb_build_array(revision,digest,pack,reason) ORDER BY revision),\'[]\'::jsonb) '
        'FROM appointment_system.message_packs;')
CONNECTIONS = ('SELECT coalesce(jsonb_object_agg(channel,jsonb_build_array(state,mode,sender)),\'{}\'::jsonb) '
               'FROM appointment_system.message_connections;')


class Jsonless(Company):
    """The company login as `wiring.company`, taking the handlers' `Jsonb` values as the JSON they carry."""

    def call(self, statement, arguments=()):
        return super().call(statement, tuple(getattr(value, 'obj', value) for value in arguments))


class PlugMessagesFixture(EventsFixture):
    """EventsFixture's document (one astrologer, google_meet, her notification address), with no pack, no connection
    and no queued message at the start of every test (OutboxFixture's FORGET), and the master's lease."""

    def setUp(self):
        super().setUp()
        self.db.sql(FORGET)
        self.master = (self.token, self.csrf, self.client_id, self.place)

    def call(self, name, *values, holder=None, role='abs_company'):
        session, _, client, place = holder or self.master
        return self.db.value('SELECT appointment_system.' + name + '(' + ','.join(
            'NULL' if value is None else literal(value) for value in (session, client, place, *values)) + ');', role=role)

    def context(self, body, *, holder=None, rol='master', connector=None, mode=None):
        session, csrf, client, place = holder or self.master
        return SimpleNamespace(
            body=body, claims=SimpleNamespace(rol=rol, grt=None), scope='owner', session=session, csrf=csrf, client=client,
            place=place, features=None,
            wiring=SimpleNamespace(company=Jsonless(self.db), portal_store=None, wake=None, publisher=None, studio=None,
                                   messages=pm.MessageHost(connector or Connector(), mode or practice())))

    def act(self, action, body, **context):
        return pm.HANDLERS[action](self.context(body, **context))

    @staticmethod
    def step(channel='whatsapp'):
        return {'operation_id': str(uuid4()), 'channel': channel, 'reason': 'Connected from the room'}

    @staticmethod
    def loading(pack, reason=REASON):
        return {'operation_id': str(uuid4()), 'pack': pack, 'reason': reason}

    def rows(self):
        return self.db.value(ROWS)

    def connections(self):
        return self.db.value(CONNECTIONS)


class Grants(PlugMessagesFixture):
    def test_only_the_company_login_runs_them_and_nobody_reaches_the_due_time_writer(self):
        for function in FUNCTIONS:
            granted = {role for role in ACCESS if self.db.scalar(
                'SELECT has_function_privilege(' + literal(role) + ',' + literal(function) + ",'EXECUTE');") == 't'}
            self.assertEqual(granted, {'appointment_system_company_access'}, function)
            self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p,aclexplode(p.proacl) a WHERE p.oid=" +
                                            literal(function) + '::regprocedure AND a.grantee=0;'), '0', function)
            self.assertEqual(self.db.scalar('SELECT p.prosecdef FROM pg_proc p WHERE p.oid=' + literal(function) +
                                            '::regprocedure;'), 't')
        writer = ('appointment_system.queue_message_row_at(text,uuid,uuid,text,integer,text,text,text,text,text,text,jsonb,'
                  'jsonb,text,jsonb,boolean,text,timestamp with time zone)')
        self.assertEqual({role for role in ACCESS if self.db.scalar(
            'SELECT has_function_privilege(' + literal(role) + ',' + literal(writer) + ",'EXECUTE');") == 't'}, set())
        self.failed("SELECT appointment_system.plug_messages_state('a','b','c');", 'permission denied',
                    role='appointment_system_web')


class OnlyTheMaster(PlugMessagesFixture):
    def test_a_client_key_and_any_other_session_are_refused_and_nothing_changes(self):
        owner = lease(self.db, role='client_owner')
        staff = lease(self.db, role='client_staff', provider='asha')
        unknown = ('f' * 64, None, self.client_id, self.place)
        pack = packs.build()
        for holder, code in ((owner, 'not_allowed'), (staff, 'access_unavailable'), (unknown, 'access_unavailable')):
            with self.subTest(code=code, holder=holder[3]):
                self.assertEqual(self.call('plug_messages_state', holder=holder), {'code': code})
                self.assertEqual(self.call('plug_messages_record', 'whatsapp', 'ready', 'practice', None, holder=holder),
                                 {'code': code})
                self.assertEqual(self.call('plug_messages_pack', pack, REASON, holder=holder), {'code': code})
                self.assertEqual(self.call('plug_messages_pack', None, None, holder=holder), {'code': code})
        self.assertEqual((self.rows(), self.connections()), ([], {}))

    def test_the_handlers_refuse_a_client_key_and_the_engine_refuses_a_session_that_is_not_the_master_s(self):
        owner = lease(self.db, role='client_owner')
        with self.assertRaises(PlugRefused) as caught:
            self.act('messages.state', {}, holder=owner, rol='client_owner')
        self.assertEqual((caught.exception.code, caught.exception.status), ('not_allowed', 403))
        # A master's token over a client owner's lease (never handed out by plug_open): the engine says no.
        with self.assertRaises(PlugRefused) as caught:
            self.act('messages.pack_load', self.loading(packs.build()), holder=owner)
        self.assertEqual((caught.exception.code, caught.exception.status), ('not_allowed', 403))
        with self.assertRaises(PlugRefused) as caught:
            self.act('messages.connect', self.step(), holder=('e' * 64, None, self.client_id, self.place))
        self.assertEqual((caught.exception.code, caught.exception.status), ('lease_ended', 409))
        self.assertEqual((self.rows(), self.connections()), ([], {}))


class State(PlugMessagesFixture):
    def test_nothing_set_up(self):
        spec = self.db.value('SELECT appointment_system.current_business();')
        answer = self.call('plug_messages_state')
        empty = {'connection': None, 'mode': None, 'sender': None, 'checked_at': None}
        self.assertEqual(answer['channels'], {'whatsapp': empty, 'sms': empty})
        self.assertIsNone(answer['pack'])
        self.assertEqual(answer['today'], {'sent': 0, 'limit': spec['messages'].get('daily_limit')})
        self.assertEqual(answer['phone_code'], {'switch': spec.get('booking_verification', {}).get('sms') is True,
                                                'effective': False})
        status, shown = self.act('messages.state', {}, connector=Connector(channels=('sms',)))
        self.assertEqual((status, shown['channels']['whatsapp']['declared'], shown['channels']['sms']['declared']),
                         (200, False, True))

    def test_the_pack_the_channels_and_today(self):
        pack = packs.build()
        self.load(pack)
        self.connect('whatsapp', sender=SENDER_NUMBER)
        self.use(self.spec(daily_limit=250))
        answer = self.call('plug_messages_state')
        current = self.db.value('SELECT to_jsonb(p) FROM appointment_system.message_pack_now() p;')
        bodies = [t for t in pack['templates'].values() if t['part'] == 'body']
        self.assertEqual(answer['pack'] | {'loaded_at': None}, {
            'revision': current['revision'], 'digest': pack['digest'], 'loaded_at': None, 'languages': pack['languages'],
            'templates': {channel: sum(1 for t in bodies if t['channel'] == channel) for channel in ('whatsapp', 'sms')},
            'registered': {channel: sum(1 for entry in pack['registered'].values() if isinstance(entry.get(channel), dict))
                           for channel in ('whatsapp', 'sms')}})
        self.assertEqual(answer['channels']['whatsapp'] | {'checked_at': None},
                         {'connection': 'ready', 'mode': 'practice', 'sender': SENDER_NUMBER, 'checked_at': None})
        self.assertIsNone(answer['channels']['sms']['connection'])
        self.assertEqual(answer['today'], {'sent': 0, 'limit': 250})
        self.assertNotIn('authkey', str(answer).lower())


class Steps(PlugMessagesFixture):
    def test_connect_check_and_disconnect_record_through_the_team_s_writer(self):
        status, answer = self.act('messages.connect', self.step())
        self.assertEqual((status, answer), (200, {'code': 'connected', 'channel': 'whatsapp', 'mode': 'practice',
                                                  'sender': SENDER_NUMBER}))
        self.assertEqual(self.connections(), {'whatsapp': ['ready', 'practice', SENDER_NUMBER]})
        # The same step again (a replay) answers the same words and leaves one row.
        self.assertEqual(self.act('messages.connect', self.step()), (status, answer))
        self.assertEqual(self.act('messages.connect', self.step('sms'))[1]['sender'], 'EXMPLE')
        self.assertEqual(self.act('messages.check', self.step()),
                         (200, {'code': 'checked', 'channel': 'whatsapp', 'state': 'ready', 'mode': 'practice'}))
        # An outage changes nothing; a refused key records the channel disconnected.
        self.assertEqual(self.act('messages.check', self.step(), connector=Connector(answer=False)),
                         (503, {'code': 'provider_unavailable'}))
        refused = Connector(answer=Msg91Failure('message_credentials_rejected'))
        self.assertEqual(self.act('messages.check', self.step(), connector=refused), (422, {'code': 'credentials_refused'}))
        self.assertEqual(self.connections()['whatsapp'][0], 'disconnected')
        self.assertEqual(self.act('messages.check', self.step()), (409, {'code': 'not_connected'}))
        self.assertEqual(self.act('messages.disconnect', self.step('sms')), (200, {'code': 'disconnected', 'channel': 'sms'}))
        self.assertEqual(self.connections(), {'whatsapp': ['disconnected', 'practice', SENDER_NUMBER],
                                              'sms': ['disconnected', 'practice', 'EXMPLE']})

    def test_a_value_the_writer_refuses_changes_nothing(self):
        # Outside production `live` is refused by the writer (053).
        self.assertEqual(self.call('plug_messages_record', 'whatsapp', 'ready', 'live', SENDER_NUMBER),
                         {'code': 'connection_refused'})
        self.assertEqual(self.call('plug_messages_record', 'whatsapp', 'ready', 'practice', 'not a sender'),
                         {'code': 'connection_refused'})
        self.assertEqual(self.connections(), {})
        saved = self.call('plug_messages_record', 'sms', 'ready', 'practice', 'EXMPLE')
        self.assertEqual((saved['code'], saved['state'], saved['mode'], saved['sender']), ('ok', 'ready', 'practice', 'EXMPLE'))


class Packs(PlugMessagesFixture):
    def test_a_pack_through_the_plug_is_the_pack_the_team_s_load_saves(self):
        pack = packs.build()
        self.assertEqual(self.call('plug_messages_pack', None, None), {'code': 'ok', 'pack': None})
        status, answer = self.act('messages.pack_load', self.loading(pack))
        self.assertEqual((status, answer['code'], answer['digest']), (200, 'loaded', pack['digest']))
        through_plug = self.rows()
        self.assertEqual(self.call('plug_messages_pack', None, None),
                         {'code': 'ok', 'pack': {'revision': answer['revision'], 'digest': pack['digest'], 'pack': pack}})
        # A replay with another operation id, or the same pack again: the same revision, nothing added.
        self.assertEqual(self.act('messages.pack_load', self.loading(pack)), (status, answer))
        self.assertEqual(self.rows(), through_plug)
        self.db.sql(FORGET)
        local = self.load(pack, REASON)
        self.assertEqual({'revision': local['revision'], 'digest': local['digest']},
                         {'revision': answer['revision'], 'digest': answer['digest']})
        self.assertEqual(self.rows(), through_plug)
        changed = packs.redigest(deepcopy(pack) | {'brand': {'en': 'Another brand', 'hi': 'दूसरा ब्रांड'}})
        self.assertEqual(self.act('messages.pack_load', self.loading(changed))[1]['revision'], answer['revision'] + 1)

    def test_ids_record_the_approved_ids_as_the_team_s_step_does(self):
        pack = packs.build()
        self.act('messages.pack_load', self.loading(pack))
        key, template = next((k, t) for k, t in sorted(pack['templates'].items())
                             if t['channel'] == 'whatsapp' and t['part'] == 'body')
        rows = [{'pack_template_key': key, 'submit_digest': template['submit_digest'], 'name': 'booking_confirmed_a1',
                 'language': 'en'}]
        body = {'operation_id': str(uuid4()), 'rows': rows, 'reason': 'Approved ids'}
        status, answer = self.act('messages.ids', body)
        expected = tools_with_ids(pack, rows)
        self.assertEqual((status, answer), (200, {'code': 'loaded', 'revision': 2, 'digest': expected['digest'], 'recorded': 1}))
        saved = self.rows()[-1][2]
        self.assertEqual(saved, expected)
        self.assertEqual(saved['registered'][key]['whatsapp'],
                         {'name': 'booking_confirmed_a1', 'language': 'en', 'digest': template['submit_digest']})
        # The same rows again: the same pack, the same revision.
        self.assertEqual(self.act('messages.ids', body | {'operation_id': str(uuid4())}), (status, answer))
        self.assertEqual(len(self.rows()), 2)
        changed = [rows[0] | {'submit_digest': '0' * 64}]
        self.assertEqual(self.act('messages.ids', body | {'rows': changed}), (422, {'code': 'messages_ids_wording_changed'}))
        self.db.sql(FORGET)
        self.assertEqual(self.act('messages.ids', body), (409, {'code': 'message_pack_missing'}))

    def test_the_database_s_refusals_answer_their_codes_and_load_nothing(self):
        good = packs.build()
        wrong = deepcopy(good) | {'site': 'https://other.example.test'}
        self.assertEqual(self.call('plug_messages_pack', packs.redigest(wrong), REASON), {'code': 'message_pack_invalid'})
        self.assertEqual(self.call('plug_messages_pack', good, 'ab'), {'code': 'invalid_request'})
        self.assertEqual(self.call('plug_messages_pack', good, None), {'code': 'invalid_request'})
        status, answer = self.act('messages.pack_load', self.loading(packs.redigest(wrong)))
        self.assertEqual((status, answer), (422, {'code': 'message_pack_invalid'}))
        bad_digest = deepcopy(good) | {'digest': 'a' * 64}
        status, answer = self.act('messages.pack_load', self.loading(bad_digest))
        self.assertEqual((status, answer['code']), (422, 'message_pack_invalid'))
        self.assertIsInstance(answer['place'], str)
        # The saved document's services offer Google Meet and a phone call: a pack without the Meet words is refused,
        # naming the line Python names.
        offered = deepcopy(self.document)
        for entry in offered['services']:
            entry['meetings'] = ['google_meet', 'phone']
        self.use(offered)
        missing = deepcopy(good)
        for language in missing['languages']:
            missing['formats'][language]['forms'].pop('meetingMeet')
        missing = packs.redigest(missing)
        document = self.db.value('SELECT appointment_system.current_business();')
        with self.assertRaises(RegistrationRefused) as caught:
            meeting_words(missing, document)
        place = caught.exception.place
        self.assertEqual(self.call('plug_messages_pack', missing, REASON),
                         {'code': 'message_pack_meeting_words_missing', 'place': place})
        self.assertEqual(self.act('messages.pack_load', self.loading(missing)),
                         (422, {'code': 'message_pack_meeting_words_missing', 'place': place}))
        self.assertEqual(self.rows(), [])

    def test_the_private_link_only_in_the_fragment_of_the_website(self):
        # Security review 04, L2: the database refuses what `message_pack.my_booking_address` refuses (080's trigger
        # `message_packs_private_link`), whoever loads the pack.
        good = packs.build()
        site = good['site']
        for address, loaded in ((site + '/my-booking#k={linkKey}', True), (site + '/#k={linkKey}', True),
                                (site + '/my-booking?k={linkKey}', False), (site + '/b?x=1#k={linkKey}', False),
                                (site + '/my-booking#x#k={linkKey}', False), (site + '/{meetCode}#k={linkKey}', False),
                                (site + '/my-booking#t={linkKey}', False), (site + '#k={linkKey}', False),
                                (site + '.other.example/b#k={linkKey}', False),
                                ('https://other.example.test/my-booking#k={linkKey}', False)):
            with self.subTest(address=address):
                pack = deepcopy(good)
                pack['links']['myBooking'] = {language: address for language in pack['languages']}
                answer = self.call('plug_messages_pack', packs.redigest(pack), REASON)
                self.assertEqual(answer['code'], 'loaded' if loaded else 'message_pack_invalid')
                self.db.sql(FORGET)
        for links in ({'en': site + '/b#k={linkKey}', 'hi': site + '/b?k={linkKey}'},  # one language is enough
                      {'en': site + '/b#k={linkKey}'},                                  # a language without it
                      site + '/b#k={linkKey}'):                                         # not one per language
            with self.subTest(links=links):
                pack = deepcopy(good)
                pack['links']['myBooking'] = links
                self.failed('SELECT appointment_system.configure_message_pack(' + literal(packs.redigest(pack)) + '::jsonb,' +
                            literal(REASON) + ');', 'P0422: invalid message pack')
        self.assertEqual(self.rows(), [])

    def test_the_link_trigger_leaves_a_pack_without_links_to_the_other_checks(self):
        # Chunk 04's consolidated check, real bug 2: with no `links` member the trigger's first test was NULL and fell
        # through to a refusal, against its own rule ("a pack without links.myBooking is unchanged"). The trigger
        # function is run alone on a scratch table (one session per statement batch), so only its own decision is seen.
        probe = ('CREATE TEMP TABLE pack_probe (pack jsonb);'
                 'CREATE TRIGGER pack_probe_link BEFORE INSERT ON pack_probe FOR EACH ROW '
                 'EXECUTE FUNCTION appointment_system.refuse_pack_link_outside_fragment();')
        for pack in ({'site': 'https://clinic.example.com'}, {'site': 'https://clinic.example.com', 'links': {}}):
            with self.subTest(pack=pack):
                self.assertEqual(self.db.value(probe + 'INSERT INTO pack_probe VALUES (' + literal(json.dumps(pack)) +
                                               '::jsonb); SELECT count(*) FROM pack_probe;'), 1)
        self.failed(probe + 'INSERT INTO pack_probe VALUES (' + literal(json.dumps({
            'site': 'https://clinic.example.com', 'languages': ['en'],
            'links': {'myBooking': {'en': 'https://clinic.example.com/b?k={linkKey}'}}})) + '::jsonb);',
            'P0422: invalid message pack')
