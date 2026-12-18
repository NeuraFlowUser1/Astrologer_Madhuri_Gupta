"""Chunk 04 B6 through the close (migration 081; build map 11 section 7; plan section 10): `studio_calendar_close_resource`
takes an optional ninth argument, the closure's public part: `{"kind": "away"}` for one person (her leave, dates only)
or `{"kind": "closed", "names": {...}}` for every person (`*`, the website's closed day with its name in every language
of the document, checked like a direct note). Absent, the closure is private, exactly as before. A public closure is
stored in 076's columns, held to the read's limit (`read_too_large`, nothing saved), in the public read at once (its
revision moves), and its reason never reaches the read; a replay must send the same public part; a team member's key
reaches only `away`; reopening a public closure moves the read again. On a real database, through the logins the plug
uses; all invented."""
from unittest import TestCase
from uuid import uuid4

from appointment_system.storage import Store
from tools.checks.sql_target import literal
from .test_sql_plug_catalogue import CatalogueFixture, later

NAMES = {'hi': 'क्रिसमस', 'en': 'Christmas'}
REASON = 'Synthetic private reason'
AWAY = {'kind': 'away'}
CLOSED = {'kind': 'closed', 'names': NAMES}


class ClosurePublic(CatalogueFixture):
    def setUp(self):
        # The fixture removes every closure directly: the stored read is made again on both sides, so each test starts
        # and ends with a read that matches what is stored (a closure the previous test left would otherwise linger).
        self.addCleanup(self.db.sql, 'SELECT appointment_system.refresh_public_read();')
        super().setUp()
        self.db.sql('SELECT appointment_system.refresh_public_read();')

    def public(self, holder, resource, public, *, operation=None, starts=None, ends=None):
        return self.call(holder, 'studio_calendar_close_resource', operation or str(uuid4()), REASON, starts or later(5),
                         ends or later(5, 4), resource, public)

    def read(self):
        return self.db.value('SELECT appointment_system.public_read_document();')

    def revision(self):
        return self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')

    def stored(self, operation):
        return self.db.value("SELECT jsonb_build_object('kind',public_kind,'names',public_names) FROM "
                             'appointment_system.resource_closure_actions WHERE operation_id=' + literal(operation) + ';')

    def people(self):
        return {item['id']: item for item in self.read()['providers']}

    def test_her_leave_is_stored_shown_as_dates_only_and_the_read_moves(self):
        before = self.revision()
        operation = str(uuid4())
        answer = self.public(self.master, 'asha', AWAY, operation=operation)
        self.assertEqual((answer['code'], answer['active']), ('closed', True))
        self.assertEqual(self.stored(operation), {'kind': 'away', 'names': None})
        self.assertNotEqual(self.revision(), before)
        people, read = self.people(), self.read()
        self.assertEqual(len(people['asha']['away']), 1)
        self.assertEqual(set(people['asha']['away'][0]), {'starts_at', 'ends_at'})
        self.assertNotIn('away', people['meera'])
        self.assertNotIn('closed', read['site'])
        for hidden in (REASON, operation, 'company.owner'):
            self.assertNotIn(hidden, str(read))

    def test_a_closed_day_for_everyone_shows_with_its_names(self):
        operation = str(uuid4())
        self.assertEqual(self.public(self.owner, '*', CLOSED, operation=operation)['code'], 'closed')
        self.assertEqual(self.stored(operation), CLOSED)
        read = self.read()
        self.assertEqual([entry['names'] for entry in read['site']['closed']], [NAMES])
        self.assertTrue(all('away' not in item for item in read['providers']))
        self.assertNotIn(REASON, str(read))

    def test_a_private_closure_is_as_before_and_leaves_the_read_alone(self):
        before = self.revision()
        operation = str(uuid4())
        self.assertEqual(self.close(self.master, 'asha', operation=operation)['code'], 'closed')
        self.assertEqual(self.stored(operation), {'kind': None, 'names': None})
        self.assertEqual(self.revision(), before)
        self.assertNotIn('away', self.people()['asha'])

    def test_a_public_part_the_website_cannot_show_is_refused_and_nothing_is_saved(self):
        for resource, public in (('*', AWAY), ('asha', CLOSED), ('asha', {'kind': 'away', 'names': NAMES}),
                                 ('*', {'kind': 'closed'}), ('*', {'kind': 'closed', 'names': {'en': 'Christmas'}}),
                                 ('*', {'kind': 'closed', 'names': NAMES | {'hi-Latn': 'Christmas'}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': ''}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': 'x' * 81}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': ' Christmas'}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': 'Write to us@clinic'}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': 'See https://clinic'}}),
                                 ('*', {'kind': 'closed', 'names': {'hi': 'क्रिसमस', 'en': 'Call 98765 43210'}}),
                                 ('*', {'kind': 'closed', 'names': NAMES, 'extra': True}), ('asha', {'kind': 'leave'}),
                                 # JSON text, an empty object, an array, a JSON string, JSON null.
                                 ('asha', {}), ('asha', []), ('asha', '"away"'), ('asha', 'null')):
            with self.subTest(resource=resource, public=public):
                answer = self.call(self.master, 'studio_calendar_close_resource', str(uuid4()), REASON, later(5),
                                   later(5, 4), resource, public)
                self.assertEqual(answer, {'code': 'invalid_closure'})
        self.assertEqual(self.closures(), [])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.resource_closure_actions;'), '0')

    def test_a_replay_must_send_the_same_public_part(self):
        operation = str(uuid4())
        starts, ends = later(5), later(5, 4)
        self.assertEqual(self.public(self.master, 'asha', AWAY, operation=operation, starts=starts, ends=ends)['code'],
                         'closed')
        self.assertEqual(self.public(self.master, 'asha', AWAY, operation=operation, starts=starts, ends=ends)['code'],
                         'existing')
        self.assertEqual(self.close(self.master, 'asha', operation=operation, starts=starts, ends=ends, reason=REASON),
                         {'code': 'request_conflict'})
        closed = str(uuid4())
        self.assertEqual(self.public(self.master, '*', CLOSED, operation=closed, starts=starts, ends=ends)['code'], 'closed')
        other = {'kind': 'closed', 'names': {'hi': 'नया साल', 'en': 'New Year'}}
        self.assertEqual(self.public(self.master, '*', other, operation=closed, starts=starts, ends=ends),
                         {'code': 'request_conflict'})
        # A private closure replayed with a public part conflicts too.
        private = str(uuid4())
        self.assertEqual(self.close(self.master, 'meera', operation=private, starts=starts, ends=ends,
                                    reason=REASON)['code'], 'closed')
        self.assertEqual(self.public(self.master, 'meera', AWAY, operation=private, starts=starts, ends=ends),
                         {'code': 'request_conflict'})

    def test_a_team_member_reaches_only_her_own_leave(self):
        self.assertEqual(self.public(self.asha, 'asha', AWAY)['code'], 'closed')
        self.assertEqual(len(self.people()['asha']['away']), 1)
        self.assertEqual(self.public(self.asha, '*', CLOSED), {'code': 'invalid_resource'})
        self.assertEqual(self.public(self.asha, 'asha', CLOSED), {'code': 'invalid_closure'})
        self.assertEqual(self.public(self.asha, 'meera', AWAY), {'code': 'invalid_resource'})

    def test_reopening_a_public_closure_moves_the_read(self):
        self.assertEqual(self.public(self.master, '*', CLOSED)['code'], 'closed')
        claims = self.db.value("SELECT jsonb_object_agg(resource_id,id) FROM appointment_system.slot_claims "
                               'WHERE booking_id IS NULL AND released_at IS NULL;')
        before = self.revision()
        self.assertEqual(self.reopen(self.master, claims['meera'])['code'], 'reopened')
        self.assertNotEqual(self.revision(), before)
        people, read = self.people(), self.read()
        # A closed day one covered person reopened shows as leave for the others (077).
        self.assertNotIn('closed', read['site'])
        self.assertEqual(len(people['asha']['away']), 1)
        self.assertNotIn('away', people['meera'])
        # A private closure's reopen leaves the read alone.
        self.close(self.master, 'meera')
        claim = self.db.scalar("SELECT c.id FROM appointment_system.slot_claims c JOIN appointment_system.resource_closure_actions a "
                               "ON c.id=ANY(a.claim_ids) WHERE a.public_kind IS NULL AND c.released_at IS NULL;")
        before = self.revision()
        self.assertEqual(self.reopen(self.master, claim)['code'], 'reopened')
        self.assertEqual(self.revision(), before)

    def test_a_public_closure_the_read_s_limit_refuses_saves_nothing(self):
        """069's guard with the limit set just below today's read (a stand-in, in one rolled-back transaction, as the
        database owner): the public closure answers `read_too_large` and leaves no claim, row or read change; a private
        closure is never held to the limit."""
        session, _, client, place = self.master
        stand_in = ("CREATE OR REPLACE FUNCTION appointment_system.public_read_size_guard() RETURNS void LANGUAGE plpgsql "
                    "SECURITY DEFINER SET search_path=pg_catalog,appointment_system,pg_temp AS $$BEGIN "
                    "IF appointment_system.public_read_size()>0 THEN RAISE EXCEPTION USING ERRCODE='P0422',"
                    "MESSAGE='read too large'; END IF; END$$;")
        close = lambda public, resource: ('SELECT appointment_system.studio_calendar_close_resource(' + ','.join(
            literal(value) for value in (session, client, place, str(uuid4()), REASON, later(5), later(5, 4), resource)) +
            ('' if public is None else ',' + literal(public) + '::jsonb') + ');')
        before = self.revision()
        output = self.db.sql('BEGIN;' + stand_in + close(AWAY, 'asha') + close(CLOSED, '*') +
                             'SELECT count(*) FROM appointment_system.resource_closure_actions;' + close(None, 'asha') +
                             'SELECT count(*) FROM appointment_system.resource_closure_actions;ROLLBACK;').stdout.splitlines()
        self.assertEqual(output[:2], ['{"code": "read_too_large"}', '{"code": "read_too_large"}'])
        self.assertEqual(output[2], '0')
        self.assertIn('"code": "closed"', output[3])
        self.assertEqual(output[4], '1')
        self.assertEqual(self.revision(), before)
        self.assertEqual(self.closures(), [])
        # Any other refusal of the same kind is not the limit's: it is raised, not answered.
        failing = stand_in.replace("MESSAGE='read too large'", "MESSAGE='something else'")
        result = self.db.sql('BEGIN;' + failing + close(AWAY, 'asha') + 'ROLLBACK;', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('something else', result.stderr)

    def test_the_eight_argument_close_is_gone_and_the_nine_argument_one_has_its_grants(self):
        found = self.db.value("SELECT jsonb_agg(jsonb_build_object('signature',p.oid::regprocedure::text,'acl',"
                              "array_to_string(p.proacl,','),'definer',p.prosecdef)) FROM pg_proc p JOIN pg_namespace n "
                              "ON n.oid=p.pronamespace WHERE n.nspname='appointment_system' "
                              "AND p.proname='studio_calendar_close_resource';")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['signature'], 'appointment_system.studio_calendar_close_resource(text,text,text,uuid,text,'
                         'timestamp with time zone,timestamp with time zone,text,jsonb)')
        self.assertTrue(found[0]['definer'])
        self.assertEqual(set(found[0]['acl'].split(',')), {
            'appointment_system_owner=X/appointment_system_owner',
            'appointment_system_company_access=X/appointment_system_owner',
            'appointment_system_provider_access=X/appointment_system_owner'})


class ProviderStore(TestCase):
    """The provider login's store (a team member's key) sends the public part as the ninth argument only when given."""

    def test_eight_or_nine_values(self):
        store, sent = object.__new__(Store), []
        store._call = lambda statement, values: sent.append((statement, values)) or {'code': 'closed'}
        values = ('session', 'provider', 'https://practice.example.test/studio', uuid4(), REASON, later(5), later(5, 4),
                  'asha')
        self.assertEqual(store.studio_calendar_close_resource(*values), {'code': 'closed'})
        store.studio_calendar_close_resource(*values, AWAY)
        self.assertEqual([(statement.count('%s'), len(values)) for statement, values in sent], [(8, 8), (9, 9)])
        self.assertEqual(sent[1][1][8], AWAY)
        self.assertTrue(all(statement.startswith('SELECT appointment_system.studio_calendar_close_resource(')
                            for statement, _ in sent))
