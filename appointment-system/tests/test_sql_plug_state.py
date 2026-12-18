"""061 on a real database (contract `docs/room-plug.md` §5, §22, §23), all invented: the room keys the website reports,
the rotation every shut makes due, the operator tool's status and limits, and the emergency booking switch.

People, their keys and their passwords live only in the room (RD-48), so nothing here registers a person or a key; the
behaviour these tests keep was tested with the removed people and keys until 2 December 2026. Rows are written
directly only to set up a state the functions under test then read; every behaviour checked goes through the functions
themselves, under the login that calls them in production (the maintenance login for the operator tool; 062's own
functions call the marks, so here they are called as the schema owner)."""
import hashlib
import os
import unittest
from uuid import uuid4

from appointment_system.serialization import canonical
from tools.checks.sql_target import SQLTarget, literal

from .format_3_twin import business_3
from .plug_fixtures import install, lease, standard, standard_declaration

COMPANY, MAINTENANCE, STAFF = 'abs_company', 'abs_maintenance', 'abs_staff'
KID_A, KID_B, KID_C = 'A' * 43, 'B' * 42 + '_', 'c' * 42 + '-'


def array(values):
    return 'ARRAY[' + ','.join(literal(v) for v in values) + ']::text[]' if values else "'{}'::text[]"


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class StateFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()
        # Chunk 03 (lane V's 072 item 6, plan section 8.1): configure_installation refuses a version 1 or 2 document, so
        # the module stands on the format 3 twin of `fixtures.business()`, as lane VR rebased the shared bases; nothing
        # here reads the document's version (the keys, the rotation, the operator tool and the switch are the plug's own).
        install(cls.db, standard_declaration(), business_3())
        cls.addClassCleanup(standard, cls.db)
        for login, purpose in ((COMPANY, 'company'), (MAINTENANCE, 'maintenance'), (STAFF, 'staff')):
            cls.db.scalar('SELECT appointment_system.provision_login(' + literal(login) + ',' + literal(purpose) + ');')
        cls.db.scalar('SELECT appointment_system.plug_provision_identities();')

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.plug_requests,appointment_system.plug_leases,appointment_system.plug_sign_outs;'
                    "DELETE FROM appointment_system.control_company_sessions WHERE device_label='plug';"
                    "DELETE FROM appointment_system.provider_sessions WHERE device_label='plug';"
                    'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,'
                    'restored_at=NULL,sessions_after=NULL,rotation_due_since=NULL,shut_kids=NULL,seen_kids=NULL,'
                    'seen_kids_at=NULL,reads_per_minute=120,writes_per_minute=12,requests_per_hour=600;'
                    "UPDATE appointment_system.control_company_identities SET enabled=true WHERE subject IN "
                    "('plug-team','plug-client');")

    def call(self, statement, role=COMPANY):
        return self.db.value('SELECT ' + statement + ';', role=role)

    def owner(self, statement):
        return self.db.value('SELECT ' + statement + ';')

    def refused(self, statement, role=COMPANY, code=None):
        result = self.db.sql('SELECT ' + statement + ';', role=role, check=False)
        self.assertNotEqual(result.returncode, 0, statement)
        if code:
            self.assertIn(code, result.stderr)
        return result.stderr

    def op(self, statement):
        return self.call('appointment_system.' + statement, role=MAINTENANCE)

    def state(self):
        return self.db.value("SELECT jsonb_build_object('seen',seen_kids,'seen_at',seen_kids_at,'held',shut_kids,"
                             "'due',rotation_due_since,'cutoff',sessions_after) FROM appointment_system.plug_state;")

    def note(self, *kids):
        self.db.sql('SELECT appointment_system.plug_note_kids(' + array(list(kids)) + ');')

    def rotation(self):
        return self.owner('to_jsonb(appointment_system.plug_rotation_state())')


class Operator(StateFixture):
    """The operator tool's functions (contract §23), through the maintenance login."""

    def test_status_names_no_person(self):
        sub = str(uuid4())
        lease(self.db, role='client_owner', sub=sub)
        status = self.op('plug_operator_status()')
        self.assertEqual(status['code'], 'ok')
        self.assertEqual(status['identities'], {'plug-team': True, 'plug-client': True})
        self.assertEqual((status['shut'], status['shut_by'], status['restored_at'], status['sessions_after'],
                          status['rotation'], status['room_keys_at_shut'], status['room_keys_seen'],
                          status['leases_alive'], status['recent']),
                         (False, None, None, None, 'not_needed', None, None, 1, []))
        self.assertEqual(status['limits'], {'reads_per_minute': 120, 'writes_per_minute': 12, 'requests_per_hour': 600})
        self.assertFalse({'people', 'keys', 'policy', 'cool_off_minutes', 'alerts_not_sent'} & set(status))
        self.assertNotIn(sub, str(status))
        self.db.sql("UPDATE appointment_system.control_company_identities SET enabled=false WHERE subject='plug-client';")
        self.assertEqual(self.op('plug_operator_status()')['identities'], {'plug-team': True, 'plug-client': False})

    def test_status_lists_the_last_twenty_requests_without_a_person(self):
        sub = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.plug_requests(jti_digest,received_at,sub,role,provider_id,action,'
                    'kind,sid,auth_time,amr,outcome) SELECT md5(n::text)||md5((n+100)::text),clock_timestamp()-n*interval '
                    "'1 second'," + literal(sub) + "::uuid,'client_staff','provider-7','bookings.range','read',"
                    + literal('d' * 64) + ",clock_timestamp()-interval '1 hour','{pwd}','ok' FROM generate_series(1,25) n;")
        recent = self.op('plug_operator_status()')['recent']
        self.assertEqual(len(recent), 20)
        self.assertEqual({(item['action'], item['outcome']) for item in recent}, {('bookings.range', 'ok')})
        self.assertEqual(recent, sorted(recent, key=lambda item: item['received_at'], reverse=True))
        self.assertNotIn(sub, str(recent))
        self.assertNotIn('provider-7', str(recent))
        self.assertNotIn('d' * 64, str(recent))

    def test_limits(self):
        self.assertEqual(self.op('plug_operator_limits(60,6,300)'),
                         {'code': 'ok', 'reads_per_minute': 60, 'writes_per_minute': 6, 'requests_per_hour': 300})
        self.assertEqual(self.db.value('SELECT jsonb_build_array(reads_per_minute,writes_per_minute,requests_per_hour) '
                                       'FROM appointment_system.plug_state;'), [60, 6, 300])
        self.assertEqual(self.op('plug_operator_limits(6000,600,100000)')['requests_per_hour'], 100000)
        self.assertEqual(self.op('plug_operator_limits(1,1,1)')['reads_per_minute'], 1)
        for arguments in ('0,6,300', '6001,6,300', '60,0,300', '60,601,300', '60,6,0', '60,6,100001', 'NULL,6,300',
                          '60,NULL,300', '60,6,NULL'):
            with self.subTest(arguments=arguments):
                self.refused('appointment_system.plug_operator_limits(' + arguments + ')', role=MAINTENANCE,
                             code='invalid plug request')
        self.assertEqual(self.op('plug_operator_status()')['limits'],
                         {'reads_per_minute': 1, 'writes_per_minute': 1, 'requests_per_hour': 1})

    def test_only_the_maintenance_login_runs_operator_steps(self):
        for login in (COMPANY, STAFF):
            for statement in ('plug_operator_status()', 'plug_operator_limits(60,6,300)',
                              "operator_booking_switch(gen_random_uuid(),false,'Synthetic emergency stop')"):
                with self.subTest(login=login, statement=statement):
                    self.refused('appointment_system.' + statement, role=login, code='permission denied')
        for statement in ('plug_note_kids(' + array([KID_A]) + ')', 'plug_shut_marks()', 'plug_rotation_state()',
                          'plug_rotation_done()'):
            for login in (COMPANY, MAINTENANCE):
                with self.subTest(login=login, statement=statement):
                    self.refused('appointment_system.' + statement, role=login, code='permission denied')


class RoomKeys(StateFixture):
    """The room keys the website reports and the rotation every shut makes due (contract §22, §24). The helpers are
    062's to call (owner-only); here they are called as the schema owner."""

    def test_the_website_reports_its_room_keys_only_when_they_change(self):
        self.note(KID_A, KID_B)
        first = self.state()
        self.assertEqual(first['seen'], [KID_A, KID_B])
        self.note(KID_A, KID_B)
        self.assertEqual(self.state()['seen_at'], first['seen_at'])
        self.note(KID_C)
        self.assertEqual(self.state()['seen'], [KID_C])
        # Byte order, whatever the database's collation: '_' (0x5f) sorts before 'c' (0x63) and after 'B' (0x42).
        self.note('B' * 43, '_' * 43)
        for kids in ([], [KID_A] * 2, [KID_B, KID_A], ['short'], [KID_A, KID_B, KID_C], [KID_A + '=']):
            with self.subTest(kids=kids):
                self.refused('appointment_system.plug_note_kids(' + array(kids) + ')', role='postgres',
                             code='invalid plug request')
        for value in ('ARRAY[NULL]::text[]', 'NULL'):
            with self.subTest(kids=value):
                self.refused('appointment_system.plug_note_kids(' + value + ')', role='postgres',
                             code='invalid plug request')

    def test_a_shut_makes_a_rotation_due_until_the_website_reports_new_keys(self):
        self.note(KID_A, KID_B)
        self.assertEqual(self.rotation(), 'not_needed')
        self.assertIs(self.owner('to_jsonb(appointment_system.plug_rotation_done())'), True)
        self.db.sql('SELECT appointment_system.plug_shut_marks();')
        marked = self.state()
        self.assertEqual((marked['held'], marked['due'] is not None, marked['cutoff'] == marked['due']),
                         ([KID_A, KID_B], True, True))
        self.assertEqual(self.rotation(), 'required')
        self.assertIs(self.owner('to_jsonb(appointment_system.plug_rotation_done())'), False)
        self.note(KID_B, KID_C)  # the old key still configured beside the new one
        self.assertIs(self.owner('to_jsonb(appointment_system.plug_rotation_done())'), False)
        self.db.sql('SELECT appointment_system.plug_shut_marks();')  # a second shut keeps the first held list
        again = self.state()
        self.assertEqual((again['held'], again['due']), ([KID_A, KID_B], marked['due']))
        self.assertGreater(again['cutoff'], marked['cutoff'])
        status = self.op('plug_operator_status()')
        self.assertEqual((status['rotation'], status['room_keys_at_shut'], status['room_keys_seen'],
                          status['sessions_after'] is not None),
                         ('required', [KID_A, KID_B], [KID_B, KID_C], True))
        self.note(KID_C)
        self.assertEqual(self.rotation(), 'recorded')
        self.assertIs(self.owner('to_jsonb(appointment_system.plug_rotation_done())'), True)
        cleared = self.state()
        self.assertEqual((cleared['held'], cleared['due'], cleared['seen']), (None, None, [KID_C]))
        self.assertIsNotNone(cleared['cutoff'])
        self.assertEqual(self.rotation(), 'not_needed')

    def test_keys_never_reported_before_the_shut(self):
        self.db.sql('SELECT appointment_system.plug_shut_marks();')
        self.assertEqual((self.state()['held'], self.rotation()), (None, 'required'))
        self.note(KID_A)
        self.assertEqual(self.rotation(), 'recorded')

    def test_keys_reported_before_the_shut_only_never_count(self):
        self.note(KID_C)
        self.db.sql("UPDATE appointment_system.plug_state SET seen_kids_at=clock_timestamp()-interval '1 hour';")
        self.db.sql('SELECT appointment_system.plug_shut_marks();')
        self.db.sql("UPDATE appointment_system.plug_state SET shut_kids=ARRAY[" + literal(KID_A) + "];")
        self.assertEqual(self.rotation(), 'required')  # a different list, but reported before the rotation fell due


class BookingSwitch(StateFixture):
    """`operator_booking_switch`: the engine's own switch body with the principal `operator` (contract §23)."""

    def setUp(self):
        super().setUp()
        self.db.sql('UPDATE appointment_system.control_product_state SET winning_operation=NULL,enabled=true,'
                    'requested_enabled=true; DELETE FROM appointment_system.control_command_progress;'
                    'DELETE FROM appointment_system.control_publications; DELETE FROM appointment_system.control_operations;')

    def switch(self, enabled, reason='Synthetic emergency stop', operation=None):
        return self.op('operator_booking_switch(' + literal(operation or str(uuid4())) + ','
                       + ('true' if enabled else 'false') + ',' + literal(reason) + ')')

    def product(self):
        return self.db.value("SELECT jsonb_build_object('enabled',enabled,'requested',requested_enabled,'revision',"
                             "revision,'winner',winning_operation) FROM appointment_system.control_product_state;")

    def test_off_then_on_as_the_operator(self):
        before = self.product()
        operation = str(uuid4())
        answer = self.switch(False, operation=operation)
        after = self.product()
        self.assertEqual((after['enabled'], after['requested'], after['revision'], after['winner']),
                         (False, False, before['revision'] + 1, operation))
        self.assertEqual((answer['receipt']['operation_id'], answer['receipt']['requested_enabled'], answer['progress']),
                         (operation, False, 'accepted'))
        self.assertEqual(answer['current']['enabled'], False)
        self.assertNotIn('csrf', str(answer).lower())
        self.assertEqual(self.db.value("SELECT jsonb_build_array(actor_subject,reason) FROM "
                                       "appointment_system.control_operations WHERE id=" + literal(operation) + ';'),
                         ['operator', 'Synthetic emergency stop'])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.control_publications WHERE operation_id='
                                        + literal(operation) + ';'), '1')
        self.assertEqual(self.switch(False, operation=operation), answer)
        conflict = self.refused('appointment_system.operator_booking_switch(' + literal(operation)
                                + ",true,'Synthetic emergency stop')", role=MAINTENANCE)
        self.assertIn('control operation conflict', conflict)
        on = self.switch(True, reason='Synthetic reopening')
        self.assertEqual((on['receipt']['requested_enabled'], self.product()['requested']), (True, True))
        self.assertEqual(self.db.scalar("SELECT state FROM appointment_system.control_command_progress WHERE operation_id="
                                        + literal(operation) + ';'), 'superseded')

    def test_the_company_path_through_a_lease_is_unchanged(self):
        """The re-made entry_control_command answers the company session exactly as before (062's leases)."""
        session, csrf, _, _ = lease(self.db, role='master')
        snap = self.call('appointment_system.control_control_status(' + literal(session) + ')')['snapshot']
        operation = str(uuid4())
        body = {'operation_id': operation, 'generation': snap['restore_generation'], 'revision': snap['revision'],
                'enabled': False, 'reason': 'Synthetic switch test'}
        statement = ('appointment_system.control_command(' + ','.join((
            literal(session), literal(csrf), literal(operation), literal(snap['restore_generation']), snap['revision'],
            'false', literal('Synthetic switch test'), literal(hashlib.sha256(canonical(body)).hexdigest()))) + ')')
        answer = self.call(statement)
        self.assertEqual((answer['receipt']['operation_id'], answer['progress']), (operation, 'accepted'))
        self.assertIn('current', answer)
        self.assertEqual(self.call(statement)['receipt'], answer['receipt'])
        self.assertEqual(self.db.scalar('SELECT actor_subject FROM appointment_system.control_operations WHERE id='
                                        + literal(operation) + ';'), 'plug-team')
        conflict = self.refused('appointment_system.operator_booking_switch(' + literal(operation)
                                + ",false,'Synthetic switch test')", role=MAINTENANCE)
        self.assertIn('control operation conflict', conflict)
        self.refused(statement.replace(literal(csrf), literal('0' * 64)))

    def test_bad_arguments(self):
        for arguments in ("NULL,false,'Synthetic stop'", "'00000000-0000-0000-0000-000000000000',false,'Synthetic stop'",
                          "gen_random_uuid(),NULL,'Synthetic stop'", "gen_random_uuid(),false,'shrt'",
                          "gen_random_uuid(),false,E'Synthetic\\nstop'"):
            with self.subTest(arguments=arguments):
                self.refused('appointment_system.operator_booking_switch(' + arguments + ')', role=MAINTENANCE,
                             code='invalid control command')

    def test_a_company_call_without_a_session_is_refused_as_before(self):
        result = self.refused('appointment_system.control_command(' + literal('0' * 64) + ',' + literal('0' * 64) + ','
                              + literal(str(uuid4())) + ',gen_random_uuid(),1,false,' + literal('Synthetic stop') + ','
                              + literal('a' * 64) + ')')
        self.assertNotIn('invalid control command', result)
        self.assertEqual(self.product()['winner'], None)
        body = self.db.scalar("SELECT pg_get_functiondef('appointment_system.entry_control_command(text,text,uuid,uuid,"
                              "bigint,boolean,text,text)'::regprocedure);")
        self.assertIn('control_command_body(NULL,p_token,p_csrf', body)


if __name__ == '__main__':
    unittest.main()
