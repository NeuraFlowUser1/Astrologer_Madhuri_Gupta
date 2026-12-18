"""Chunk 04 item D3 on a real database: changing a website's address after installation (migration 082,
`operator_change_address`), all invented.

The shared vectors (`tests/fixtures/change-of-address/cases.json`, built by `tests/change_of_address_cases.py`) get
their answers from the database, under the maintenance login that calls the function in production
(`tools/setup.py change-address`). A real change is stored with booking on (RD-75: nothing asks for booking off), the
product state's own address follows it and the switch's request is published again, the public read is refreshed, and
the same change again changes nothing. The refusals: another installation, a stale copy, an invalid address, a missing
installation, every other login. Afterwards `hosting.CanonicalHost`, the light read entry (`public_read.PublicRead`)
and the worker's signed state (`service_control.snapshot`), bound to the new copy as a fresh process binds its project
file, refuse the old address and accept the new one.

Rows are written directly only to arrange a saved state, and to put the standard installation back afterwards.
"""
import asyncio
import json
from unittest.mock import patch

from appointment_system import configuration, hosting, public_read
from appointment_system.configuration import Profile
from appointment_system.service_control import ControlError, snapshot
from appointment_system.settings import BusinessSettings, Installation, canonical_business_contacts
from tools.checks.sql_target import literal

from .change_of_address_cases import FILE
from .format_3_twin import business_3
from .sql_public_read import READER, TARGET, PublicReadFixture
from .sql_settings_v3 import SettingsV3Fixture

VECTORS = json.loads(FILE.read_text(encoding='utf-8'))
MAINTENANCE = 'abs_maintenance'
# Every other login the test installation declares (as test_sql_converted_sites); the provider and public read
# logins' access groups are covered by the grant checks.
OTHERS = {'web': 'appointment_system_web', 'staff': 'abs_staff', 'worker': 'abs_worker', 'company': 'abs_company',
          'backup': 'abs_backup', 'journal': 'abs_journal'}
GROUPS = ('web', 'staff', 'worker', 'company', 'backup', 'journal', 'public_read', 'provider', 'maintenance')
MOVED = 'https://moved.example.test'
ALIAS = 'https://www.moved.example.test'
REASON = 'Website address changed'
STATE = 'SELECT jsonb_build_object(\'origin\',origin,\'enabled\',enabled,\'requested\',requested_enabled,\'revision\',revision,' \
        '\'operation\',winning_operation) FROM appointment_system.control_product_state;'
DSN = 'host=localhost port=5432 dbname=postgres user=' + READER + ' password=synthetic sslmode=require'


def call_change(old, origin, aliases):
    return ('SELECT appointment_system.operator_change_address(' + literal(old) + '::jsonb,' + literal(origin) + ',' +
            literal(aliases) + '::jsonb);')


class AddressMixin:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for purpose, role in OTHERS.items():
            cls.db.scalar('SELECT appointment_system.provision_login(' + literal(role) + ',' + literal(purpose) + ');')
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def setUp(self):
        super().setUp()
        # First registered among this class's own cleanups, so it runs after every later one: the standard copy and the
        # product state's own address go back whatever a test changed.
        self.addCleanup(self.restore)

    def restore(self):
        self.db.sql('UPDATE appointment_system.installation SET specification=' + literal(self.declared) + '::jsonb WHERE singleton;'
                    'UPDATE appointment_system.control_product_state SET origin=' + literal(self.declared['origin']) + ' WHERE singleton;')

    def stored(self):
        return self.db.value('SELECT specification FROM appointment_system.installation;')

    def state(self):
        return self.db.value(STATE)

    def change(self, old, origin, aliases, *, commit=False, role=MAINTENANCE):
        """(`change`/`unchanged`, the answer) or (the refusal's message, None); rolled back unless `commit`."""
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;' + call_change(old, origin, aliases) + ('COMMIT;' if commit else 'ROLLBACK;'),
                             role=role, check=False)
        if result.returncode:
            line = next(item for item in result.stderr.splitlines() if item.startswith('ERROR:'))
            return line.split(': ', 2)[2], None
        answer = json.loads(result.stdout.strip())
        self.assertEqual(answer['installation_id'], self.declared['installation_id'])
        self.assertEqual(answer['origin'], origin)
        return ('change' if answer['changed'] else 'unchanged'), answer


class AddressFixture(AddressMixin, SettingsV3Fixture):
    """The standard test installation, stored as the shared vectors' `stored`."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.stored(), VECTORS['stored'])


class SharedVectors(AddressFixture):
    def test_every_shared_vector_gets_its_answer_from_the_database(self):
        for case in VECTORS['cases']:
            with self.subTest(case['name']):
                self.assertEqual(self.change(case['old'], case['origin'], case['aliases'])[0], case['sql'])
        self.assertEqual(self.stored(), VECTORS['stored'])
        self.assertEqual(self.state()['origin'], self.declared['origin'])


class ChangeAddress(AddressFixture):
    def test_a_change_with_booking_on_is_stored_published_again_and_read_again(self):
        before = self.state()
        self.assertEqual((before['enabled'], before['requested']), (True, True))
        outcome, answer = self.change(self.declared, MOVED, [ALIAS], commit=True)
        self.assertEqual(outcome, 'change')
        self.assertEqual(self.stored(), self.declared | {'origin': MOVED, 'aliases': [ALIAS]})
        self.assertEqual(self.db.scalar("SELECT appointment_system.installation_value('origin');"), MOVED)
        # The product state follows, and the switch's request (on) is published again: admission waits for the worker.
        after = self.state()
        self.assertEqual((after['origin'], after['requested'], after['enabled'], after['revision']),
                         (MOVED, True, False, before['revision'] + 1))
        self.assertEqual(answer['publication'], after['operation'])
        self.assertIs(answer['booking_requested'], True)
        self.assertEqual(self.db.value("SELECT appointment_system.control_snapshot()->'origin';"), MOVED)
        self.assertEqual(self.db.value(
            "SELECT jsonb_build_array(p.state,c.state,o.actor_subject,o.reason,o.target_enabled,p.snapshot=appointment_system.control_snapshot()) "
            'FROM appointment_system.control_publications p JOIN appointment_system.control_command_progress c USING(operation_id) '
            'JOIN appointment_system.control_operations o ON o.id=p.operation_id WHERE p.operation_id=' + literal(after['operation']) + ';'),
            ['pending', 'accepted', 'operator', REASON, True, True])
        # S16: the read was refreshed at the commit.
        self.assertEqual(self.db.scalar('SELECT revision FROM appointment_system.public_read_state;'),
                         self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.public_read_document());'))
        # The same change again (a lost answer): nothing changes and nothing is published again.
        operations = self.db.scalar('SELECT count(*) FROM appointment_system.control_operations;')
        self.assertEqual(self.change(self.declared, MOVED, [ALIAS], commit=True)[0], 'unchanged')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.control_operations;'), operations)
        self.assertEqual(self.state(), after)
        # The old copy is stale now, for any other address.
        self.assertEqual(self.change(self.declared, 'https://other.example.test', [], commit=True)[0], 'installation changed')
        # The new copy moves on again, and back.
        moved = self.stored()
        self.assertEqual(self.change(moved, self.declared['origin'], [], commit=True)[0], 'change')
        self.assertEqual((self.stored(), self.state()['origin']), (self.declared, self.declared['origin']))

    def test_booking_off_stays_off(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')
        outcome, answer = self.change(self.declared, MOVED, [], commit=True)
        self.assertEqual(outcome, 'change')
        self.assertIs(answer['booking_requested'], False)
        after = self.state()
        self.assertEqual((after['origin'], after['requested'], after['enabled']), (MOVED, False, False))
        self.assertEqual(self.db.value('SELECT snapshot FROM appointment_system.control_publications WHERE operation_id=' +
                                       literal(after['operation']) + ';')['enabled'], False)

    def test_the_answer_of_an_unchanged_address_names_no_publication(self):
        outcome, answer = self.change(self.declared, self.declared['origin'], [], commit=True)
        self.assertEqual((outcome, set(answer)), ('unchanged', {'installation_id', 'changed', 'origin'}))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.control_operations;'), '0')


class Refusals(AddressFixture):
    def refused_change(self, code, message, old, origin, aliases):
        self.refused(code, message, call_change(old, origin, aliases), role=MAINTENANCE)
        self.assertEqual(self.stored(), self.declared)

    def test_another_installation_a_stale_copy_and_an_invalid_address(self):
        self.refused_change('23514', 'installation identity cannot be replaced',
                            self.declared | {'installation_id': '5c2e9a71-4b3d-4f8e-a6c1-2d7b9e0f3a48'}, MOVED, [])
        self.refused_change('P0409', 'installation changed', self.declared | {'label': 'An older copy'}, MOVED, [])
        for origin in ('http://moved.example.test', 'https://moved.example.test/', MOVED.upper(), None):
            with self.subTest(origin=origin):
                self.refused_change('23514', 'invalid installation settings', self.declared, origin, [])
        # A JSON text where the copy or the aliases belong.
        self.refused_change('23514', 'invalid installation settings', '"not a copy"', MOVED, [])
        self.refused_change('23514', 'invalid installation settings', self.declared, MOVED, '"not a list"')

    def test_a_missing_installation_is_refused(self):
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;DELETE FROM appointment_system.installation;' +
                             call_change(self.declared, MOVED, []) + 'ROLLBACK;', check=False)
        self.assertIn('P0409: installation is missing', result.stderr)

    def test_every_other_login_is_refused(self):
        for login in OTHERS.values():
            with self.subTest(login=login):
                result = self.db.sql(call_change(self.declared, MOVED, []), role=login, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('permission denied', result.stderr)
        self.assertIn('permission denied', self.db.sql("SELECT appointment_system.address_origin_valid('https://a.example.test','test');",
                                                       role=MAINTENANCE, check=False).stderr)
        self.assertEqual(self.stored(), self.declared)

    def test_a_registered_login_of_another_purpose_with_the_grant_is_still_refused(self):
        self.db.sql('GRANT EXECUTE ON FUNCTION appointment_system.operator_change_address(jsonb,text,jsonb) TO appointment_system_company_access;')
        self.addCleanup(self.db.sql, 'REVOKE EXECUTE ON FUNCTION appointment_system.operator_change_address(jsonb,text,jsonb) FROM '
                        'appointment_system_company_access;')
        self.refused('42501', 'registered caller required', call_change(self.declared, MOVED, []))

    def test_only_the_maintenance_login_holds_the_grant_and_the_rule_is_owner_only(self):
        for group in GROUPS:
            with self.subTest(group=group):
                self.assertEqual(self.db.scalar("SELECT has_function_privilege('appointment_system_" + group + "_access',"
                                                "'appointment_system.operator_change_address(jsonb,text,jsonb)','EXECUTE');"),
                                 't' if group == 'maintenance' else 'f')
                self.assertEqual(self.db.scalar("SELECT has_function_privilege('appointment_system_" + group + "_access',"
                                                "'appointment_system.address_origin_valid(text,text)','EXECUTE');"), 'f')
        for name, definer in (('operator_change_address', 't'), ('address_origin_valid', 'f')):
            with self.subTest(name):
                self.assertEqual(self.db.scalar(
                    "SELECT jsonb_build_array(prosecdef,'search_path=pg_catalog, appointment_system, pg_temp'=ANY(proconfig),"
                    "pg_get_userbyid(proowner),has_function_privilege('public',oid,'EXECUTE')) FROM pg_proc WHERE proname=" +
                    literal(name) + " AND pronamespace='appointment_system'::regnamespace;"),
                    '[' + ('true' if definer == 't' else 'false') + ', true, "appointment_system_owner", false]')


class HostsFollow(AddressMixin, PublicReadFixture):
    """After the change, the website's own guards, bound to the new copy as a fresh process binds its project file."""

    def bound(self, document):
        business = BusinessSettings.parse(canonical_business_contacts(business_3()), allow_default=True)
        return patch.object(configuration, '_profile', Profile(Installation.parse(document), business))

    def host_answer(self, host):
        """CanonicalHost's status for this Host header, or 'passed' when it reached the application."""
        seen = []

        async def application(scope, receive, send):
            seen.append('passed')

        async def send(message):
            if message['type'] == 'http.response.start':
                seen.append(message['status'])

        async def receive():
            return {'type': 'http.request', 'body': b''}

        asyncio.run(hosting.CanonicalHost(application)({'type': 'http', 'path': '/api/availability', 'method': 'GET',
                                                        'headers': [(b'host', host.encode())]}, receive, send))
        return seen[0]

    def read_answer(self, host):
        seen = {}

        def start(status, headers):
            seen['status'] = status

        reader = public_read.PublicRead(DSN, TARGET)
        body = b''.join(reader({'REQUEST_METHOD': 'GET', 'PATH_INFO': '/api/public-read', 'HTTP_HOST': host}, start))
        return seen['status'], json.loads(body)

    def test_canonical_host_the_read_entry_and_the_signed_state_follow_the_new_address(self):
        old = self.stored()
        self.assertEqual(old, self.manifest())
        self.assertEqual(self.change(old, MOVED, [ALIAS], commit=True)[0], 'change')
        new = self.stored()
        self.assertEqual(new, old | {'origin': MOVED, 'aliases': [ALIAS]})
        hosts = {'old': 'practice.example.test', 'new': 'moved.example.test', 'alias': 'www.moved.example.test'}
        signed = self.db.value('SELECT appointment_system.control_snapshot();')
        database = self.db

        def through_the_reader(self, statement):
            return database.value(statement + ';', role=READER)

        with patch.object(public_read.PublicRead, 'value', through_the_reader):
            with self.bound(new):
                self.assertEqual(self.host_answer(hosts['old']), 421)
                self.assertEqual(self.host_answer(hosts['alias']), 421)
                self.assertEqual(self.host_answer(hosts['new']), 'passed')
                status, body = self.read_answer(hosts['old'])
                self.assertEqual((status, body['code']), ('421 Misdirected Request', 'website_address_required'))
                status, body = self.read_answer(hosts['new'])
                self.assertEqual((status, body), ('200 OK', self.answer()))
                self.assertEqual(snapshot(signed)['origin'], MOVED)
            # The copy bound before the change: the other way round, so the change is what moved them.
            with self.bound(old):
                self.assertEqual(self.host_answer(hosts['old']), 'passed')
                self.assertEqual(self.host_answer(hosts['new']), 421)
                self.assertEqual(self.read_answer(hosts['new'])[0], '421 Misdirected Request')
                with self.assertRaises(ControlError):
                    snapshot(signed)
