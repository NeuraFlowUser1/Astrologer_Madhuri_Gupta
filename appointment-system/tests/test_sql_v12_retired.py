"""Versions 1 and 2 retired from the running engine (chunk 03 plan section 8; migrations 072 and 073), on a real database.

The state between the move's step 5 and step 6 (migrated, the saved settings document still the 1.x one, booking off) is
arranged directly from the conversion fixtures' saved documents: version 1 (one provider, Google Meet, six services,
1.0.1-rc.5) and version 2 (the clinic, 1.2.0-rc.4). The same state made by the 1.x releases' own tools is the move
proofs' (`tests/test_move_from_1x.py`, `tests/test_move_window.py`). On it:

- every entry point answers its gate (plan J11): the visitors' first meet booking's own admission (`booking disabled`,
  as a 1.x page met it before 072 with booking off; a checkout meets its context first, as before), then
  `service_unavailable` for times, the existing 503 for the policy and `upgrade_required` for a checkout, whose admission
  ends rejected as before; the staff calendar `upgrade_required`, its closure
  `invalid_closure`; a 1.x studio session names no actor; the contact message's check is refused before the code is
  judged; the free starts, the installation and the private calendars refuse a document not of format 3;
- the one-way save is the operator's alone: the company session is refused, and the operator's save (the move's step 6)
  then succeeds;
- `plug.hello` still names the old format (the plug answers `settings_format_old`).

Then 069's hook in V's two re-made saves (build map 10 request M-1): a save whose read would pass 120,000 bytes is
refused with `read too large` and writes nothing, one within it is saved (the shapes of `tests/test_sql_read_limit.py`).
And 073 itself: the eleven functions are gone and no function body names one. All invented.
"""
from copy import deepcopy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from tools.format3.convert import convert

from .sql_settings_v3 import EPOCH, UNSUPPORTED, WEB, SettingsV3Fixture
from .test_sql_read_limit import long_profile, shape

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
SHAPES = {'one-provider-meet-six': 1, 'clinic': 2}
REASON = 'Settings moved to format 3'
TOO_LARGE = 'read too large'
DISABLED = 'booking disabled'
# 073's drops (its section 1), each with its whole signature.
DROPPED = ('entry_available_times(text,date,integer)',
           'entry_reserve_configured_checkout(uuid,uuid,text,text,jsonb,jsonb)',
           'service_quote(jsonb,text,integer)', 'entry_public_policy()',
           'schedule_starts(jsonb,integer,date,timestamp with time zone,timestamp with time zone)',
           'studio_calendar_close(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone)',
           'entry_studio_calendar_close(text,text,text,uuid,text,timestamp with time zone,timestamp with time zone)',
           'close_calendar(uuid,text,text,timestamp with time zone,timestamp with time zone)',
           'company_save_business_settings(text,text,uuid,bigint,jsonb,text)',
           'configure_payment_account(text,text,text)', 'studio_time_context(text,text,text)')


def case(name):
    return json.loads((FIXTURES / (name + '.json')).read_text())


def instant(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


class Unconverted(SettingsV3Fixture):
    """Each test arranges each saved 1.x document in turn (`subTest`), as the move leaves it after its step 5."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def unconverted(self, name, *, booking=False):
        """The saved 1.x document, no format 3 rows, booking off (the move's window) unless `booking`."""
        fixture = case(name)
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;TRUNCATE appointment_system.checkout_contexts CASCADE;'
                    'TRUNCATE appointment_system.resource_closure_actions,appointment_system.booking_refund_items;'
                    'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;')
        self.use(fixture['saved'], rows=False)
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=' + literal(booking) +
                    ',requested_enabled=' + literal(booking) + ';')
        self.assertEqual(self.db.value("SELECT appointment_system.current_business()->'version';"), SHAPES[name])
        return fixture

    def each(self, test, **arrange):
        """`test(name, fixture)` for each saved 1.x document, arranged first."""
        for name in SHAPES:
            with self.subTest(shape=name):
                test(name, self.unconverted(name, **arrange))

    def first_service(self, fixture):
        return fixture['saved']['services'][0]['id']

    def resource(self, fixture):
        return fixture['saved']['resources'][0]['id'] if fixture['saved']['version'] == 2 else 'default'

    # ---------- the plug ----------

    def test_the_plug_still_names_the_old_format(self):
        def check(name, fixture):
            self.assertEqual(self.db.value('SELECT appointment_system.plug_hello_facts();', role='abs_company')['format'],
                             SHAPES[name])
        self.each(check)

    # ---------- the visitors' entry points ----------

    def admitted(self, fixture):
        """A checkout context and its admitted request, as a 1.x page left them before booking went off (placed directly,
        with booking on for that moment only: the tables refuse a new row while it is off); the checkout's statement and
        the request id."""
        context, request, receipt = str(uuid4()), str(uuid4()), 'a' * 64
        payload = {'request_id': request, 'service_id': self.first_service(fixture), 'starts_at': instant(48), 'questions': 1}
        digest = fingerprint(payload)
        state = self.db.scalar('SELECT enabled FROM appointment_system.control_product_state;') == 't'
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true;'
                    'INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES(' +
                    literal(context) + ',' + literal(uuid4().hex * 2) + ",clock_timestamp()+interval '1 hour'," + EPOCH + ');'
                    'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,'
                    'activation_epoch) VALUES(' + ','.join(literal(value) for value in (request, context, receipt, digest)) + ',' +
                    EPOCH + ');UPDATE appointment_system.control_product_state SET enabled=' + literal(state) +
                    ',requested_enabled=' + literal(state) + ';')
        return self.checkout(context, request, receipt, payload), request

    def checkout(self, context, request, receipt, payload):
        return ('SELECT appointment_system.reserve_configured_checkout(' + ','.join(literal(value) for value in
                (context, request, receipt, fingerprint(payload))) + ',' + literal(payload) + "::jsonb,'{}'::jsonb);")

    def outcome(self, request):
        return self.db.scalar('SELECT outcome FROM appointment_system.checkout_admissions WHERE request_id=' + literal(request) + ';')

    def visitor_statements(self, fixture):
        service = literal(self.first_service(fixture))
        return {'times': 'SELECT appointment_system.available_times(' + service + ',current_date+1,1);',
                'range': 'SELECT appointment_system.available_times_range(' + service + ',current_date+1,7,1);',
                'policy': 'SELECT appointment_system.public_policy();',
                'checkout': self.admitted(fixture)[0]}

    def unknown_checkout(self):
        # An unknown context answers `context_expired` before anything else, before 072 and after it.
        return ('SELECT appointment_system.reserve_configured_checkout(gen_random_uuid(),gen_random_uuid(),' +
                literal('a' * 64) + ',' + literal('b' * 64) + ",'{}'::jsonb,'{}'::jsonb);")

    def test_while_booking_is_off_each_visitor_entry_meets_booking_s_own_admission_first(self):
        # Exactly as before 072: a 1.x page in the move's window sees booking off, and a checkout's admission is untouched.
        def check(name, fixture):
            statements = self.visitor_statements(fixture)
            for kind, statement in statements.items():
                with self.subTest(kind=kind):
                    self.refused('P0444', DISABLED, statement, role=WEB)
            self.assertEqual(self.db.scalar('SELECT DISTINCT outcome FROM appointment_system.checkout_admissions;'), 'pending')
            self.assertEqual(self.db.value(self.unknown_checkout(), role=WEB), {'code': 'context_expired'})
        self.each(check)

    def test_with_booking_on_each_visitor_entry_answers_its_gate(self):
        def check(name, fixture):
            statements = self.visitor_statements(fixture)
            self.assertEqual(self.db.value(statements['times'], role=WEB), {'code': 'service_unavailable'})
            self.assertEqual(self.db.value(statements['range'], role=WEB), {'code': 'service_unavailable'})
            self.refused('P0422', UNSUPPORTED, statements['policy'], role=WEB)
            self.assertEqual(self.db.value(self.unknown_checkout(), role=WEB), {'code': 'context_expired'})
            checkout, request = self.admitted(fixture)
            self.assertEqual(self.db.value(checkout, role=WEB), {'code': 'upgrade_required'})
            self.assertEqual(self.outcome(request), 'rejected')
            self.assertEqual(self.db.value(checkout, role=WEB), {'code': 'request_rejected'})
            self.assertEqual(self.db.value(checkout.replace(request, str(uuid4()), 1), role=WEB), {'code': 'request_conflict'})
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.bookings;'), '0')
        self.each(check, booking=True)

    def test_a_booked_request_still_finds_its_booking(self):
        # As before 072: a request already booked under the 1.x document answers `existing` with its booking, and the
        # booking is left as it was.
        def check(name, fixture):
            booking = self.place_booking(self.resource(fixture), service=self.first_service(fixture), state='cancelled')
            request, context = self.db.value('SELECT jsonb_build_array(request_id,context_id) FROM appointment_system.bookings '
                                             'WHERE id=' + literal(booking) + ';')
            payload = {'request_id': request, 'service_id': self.first_service(fixture), 'starts_at': instant(48), 'questions': 1}
            self.db.sql('UPDATE appointment_system.checkout_admissions SET request_fingerprint=' + literal(fingerprint(payload)) +
                        ' WHERE request_id=' + literal(request) + ';')
            statement = self.checkout(context, request, 'b' * 64, payload)
            self.assertEqual(self.db.value(statement, role=WEB), {'code': 'existing', 'booking_id': booking})
            self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id=' + literal(booking) + ';'),
                             'cancelled')
        self.each(check, booking=True)

    def test_free_starts_are_refused_for_a_document_not_of_format_3(self):
        def check(name, fixture):
            self.refused('P0422', UNSUPPORTED, 'SELECT * FROM appointment_system.resource_schedule_starts(' +
                         literal(fixture['saved']) + '::jsonb,' + literal(self.resource(fixture)) +
                         ',30,current_date+1,clock_timestamp());', role='postgres')
        self.each(check)

    # ---------- the staff calendar ----------

    def test_the_staff_calendar_answers_upgrade_required_and_its_closure_invalid_closure(self):
        def check(name, fixture):
            scope = (self.token, self.client_id, self.place)
            listed = self.db.value('SELECT appointment_system.studio_calendar_list(' + ','.join(literal(x) for x in scope) +
                                   ',current_date+1,NULL);', role='abs_company')
            self.assertEqual(listed, {'code': 'upgrade_required'})
            for resource in (self.resource(fixture), '*'):
                closed = self.db.value('SELECT appointment_system.studio_calendar_close_resource(' +
                                       ','.join(literal(x) for x in scope) + ',' + literal(str(uuid4())) +
                                       ",'Synthetic closure'," + literal(instant(30)) + ',' + literal(instant(32)) + ',' +
                                       literal(resource) + ');', role='abs_company')
                self.assertEqual(closed, {'code': 'invalid_closure'}, resource)
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE booking_id IS NULL;'), '0')
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.resource_closure_actions;'), '0')
        self.each(check)

    def test_a_1x_studio_session_names_no_actor_and_the_support_area_still_does(self):
        session, client = uuid4().hex * 2, '123456789-syntheticclient.apps.googleusercontent.com'
        origin = self.db.scalar("SELECT appointment_system.installation_value('origin');")
        self.db.sql("INSERT INTO appointment_system.studio_identities(role,subject) VALUES('client','123456789') "
                    'ON CONFLICT(role) DO UPDATE SET subject=excluded.subject;'
                    'INSERT INTO appointment_system.studio_sessions(digest,role,subject,client_id,origin,expires_at) VALUES (' +
                    literal(session) + ",'client','123456789'," + literal(client) + ',' + literal(origin) +
                    ",clock_timestamp()+interval '1 hour');")
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.studio_sessions WHERE digest=' + literal(session) + ';')
        def check(name, fixture):
            for capability in ('booking', 'enquiry'):
                # Before 072 this session was the client's actor under versions 1 and 2.
                self.assertIsNone(self.db.value('SELECT to_jsonb(appointment_system.staff_actor(' +
                                                ','.join(literal(x) for x in (session, client, origin, capability)) + '));'))
            support = self.db.value('SELECT appointment_system.staff_actor(' + ','.join(
                literal(x) for x in (self.token, self.client_id, self.place, 'booking')) + ');')
            self.assertEqual(support['role'], 'client')
        self.each(check, booking=True)

    # ---------- the contact message ----------

    def enquiry(self, *, verified=False):
        request, receipt = str(uuid4()), uuid4().hex * 2
        code = 'NULL,NULL' if verified else literal('c' * 64) + ',' + literal('d' * 120)
        self.db.sql('INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,'
                    'code_digest,code_ciphertext,code_expires_at,resend_after,verified_at) VALUES(' + literal(request) + ',' +
                    literal('a' * 64) + ',' + literal(receipt) + ',' + literal('b' * 64) + ",'{}'," + code +
                    ",clock_timestamp()+interval '10 minutes',clock_timestamp()," +
                    ('clock_timestamp()' if verified else 'NULL') + ');')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.enquiry_delivery_jobs WHERE request_id=' + literal(request) +
                        ';DELETE FROM appointment_system.enquiries WHERE request_id=' + literal(request) + ';')
        return request, receipt

    def test_the_contact_message_s_check_is_refused_before_the_code_is_judged(self):
        def check(name, fixture):
            request, receipt = self.enquiry()
            for digest in ('c' * 64, 'e' * 64):  # the right code and a wrong one alike
                self.refused('P0422', UNSUPPORTED, 'SELECT appointment_system.verify_enquiry(' + literal(request) + ',' +
                             literal(receipt) + ',1,' + literal(digest) + ');', role=WEB)
            row = self.db.value("SELECT jsonb_build_object('attempts',attempts,'code',code_digest,'verified',verified_at) FROM "
                                'appointment_system.enquiries WHERE request_id=' + literal(request) + ';')
            self.assertEqual(row, {'attempts': 0, 'code': 'c' * 64, 'verified': None})
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.enquiry_delivery_jobs WHERE request_id=' +
                                            literal(request) + ';'), '0')
            # A message already received still answers its view (the completed request is never judged again).
            request, receipt = self.enquiry(verified=True)
            view = self.db.value('SELECT appointment_system.verify_enquiry(' + literal(request) + ',' + literal(receipt) +
                                 ',1,' + literal('c' * 64) + ');', role=WEB)
            expected = self.db.value('SELECT appointment_system.enquiry_view(' + literal(request) + ',' + literal(receipt) +
                                     ');', role=WEB)
            for answer in (view, expected):
                del answer['server_now']  # each read's own clock
            self.assertEqual(view, expected)
            self.assertEqual(view['state'], 'received')
        self.each(check)

    # ---------- the operator tools ----------

    def test_the_installation_and_the_private_calendars_refuse_a_document_not_of_format_3(self):
        def check(name, fixture):
            other = dict(fixture['saved'], horizon_days=fixture['saved']['horizon_days'] - 1)
            self.refused('P0422', UNSUPPORTED, 'SELECT appointment_system.configure_installation(' + literal(self.declared) +
                         '::jsonb,' + literal(other) + '::jsonb,false);', role='postgres')
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.booking_policies WHERE version=' +
                                            literal(fingerprint(other)) + ';'), '0')
            stored = self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
            self.refused('P0422', UNSUPPORTED, 'SELECT appointment_system.configure_resource_calendars(appointment_system.'
                         'settings_digest(' + literal(stored) + "::jsonb),'{}'::jsonb);", role='postgres')
            self.assertEqual(self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;'), stored)
        self.each(check)

    def test_the_company_session_cannot_reach_the_one_way_save_and_the_operator_s_save_then_succeeds(self):
        def check(name, fixture):
            installation = self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
            made = convert(fixture['saved'], installation, fixture['facts'], counts=fixture['counts'],
                           provider_login='abs_provider')
            revision = int(self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings;'))
            operation = str(uuid4())
            self.refused('P0422', UNSUPPORTED, self.save_statement(made.document, operation=operation, revision=revision,
                                                                   reason=REASON))
            self.assertEqual(self.db.value("SELECT appointment_system.current_business()->'version';"), SHAPES[name])
            self.assertEqual(int(self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings;')),
                             revision)
            self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.company_configuration_actions WHERE '
                                            'operation_id=' + literal(operation) + ';'), '0')
            saved = self.db.value('SELECT appointment_system.operator_save_settings(' + literal(str(uuid4())) + ',' +
                                  literal(made.document) + '::jsonb,' + literal(REASON) + ');', role='abs_maintenance')
            self.assertTrue(saved['saved'])
            self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), made.document)
        self.each(check)


class ReadLimitHook(SettingsV3Fixture):
    """069's hook in 072's company save body and installation (build map 10 section 7.1, request M-1)."""

    def arranged(self, people):
        """A saved format 3 document of `people` people, each row at its longest realistic week."""
        document = shape(people)
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;')
        self.use(document)
        for number, item in enumerate(document['providers']):
            self.fill(item['id'], long_profile(number))
        changed = deepcopy(document)
        changed['services'][0]['names']['en'] += ' (renamed)'
        return changed

    def outcome(self, operation, changed):
        return self.db.value("SELECT jsonb_build_object('policy',(SELECT count(*) FROM appointment_system.booking_policies "
                             'WHERE version=' + literal(fingerprint(changed)) + "),'action',(SELECT count(*) FROM "
                             'appointment_system.company_configuration_actions WHERE operation_id=' + literal(operation) +
                             "),'current',appointment_system.current_business()=" + literal(changed) + '::jsonb);')

    def test_a_company_save_whose_read_passes_the_limit_is_refused_and_writes_nothing(self):
        changed, operation = self.arranged(15), str(uuid4())
        revision = int(self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings;'))
        self.refused('P0422', TOO_LARGE, self.save_statement(changed, operation=operation, revision=revision,
                                                             reason='Synthetic rename'))
        self.assertEqual(self.outcome(operation, changed), {'policy': 0, 'action': 0, 'current': False})
        self.assertEqual(int(self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings;')), revision)

    def test_a_company_save_within_the_limit_is_saved(self):
        changed, operation = self.arranged(10), str(uuid4())
        answer = self.save(changed, operation=operation, reason='Synthetic rename')
        self.assertTrue(answer['saved'])
        self.assertEqual(self.outcome(operation, changed), {'policy': 1, 'action': 1, 'current': True})
        self.assertLessEqual(int(self.db.scalar('SELECT appointment_system.public_read_size();')), 120000)

    def first_installation(self, people):
        """The installation's first save of `people` people's document over their kept longest rows, inside one
        transaction that is always rolled back (the fixture's installation stays): the outcome, then whether the
        document is saved and current."""
        document = shape(people)
        document['services'][0]['names']['en'] += ' ' + uuid4().hex  # a document never saved before
        profiles = {item['id']: long_profile(n) for n, item in enumerate(document['providers'])}
        result = self.db.sql(
            "\\set VERBOSITY verbose\nDO $t$ DECLARE outcome text:='saved'; BEGIN "
            'DELETE FROM appointment_system.intake_settings;TRUNCATE appointment_system.provider_profiles CASCADE;'
            'INSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours,contact_hours,contact,answering_phone) '
            "SELECT key,'test',value->'hours',value->'contact_hours',value->'contact',(value->>'answering_phone')::boolean "
            'FROM jsonb_each(' + literal(profiles) + '::jsonb);'
            'BEGIN PERFORM appointment_system.configure_installation(' + literal(self.declared) + '::jsonb,' +
            literal(document) + "::jsonb,true); EXCEPTION WHEN SQLSTATE 'P0422' THEN outcome:=SQLERRM; END; "
            "RAISE EXCEPTION USING ERRCODE='P0001',MESSAGE='first installation: '||outcome||', saved '||(SELECT count(*) FROM "
            'appointment_system.booking_policies WHERE version=' + literal(fingerprint(document)) + ")||', current '||"
            '(SELECT count(*) FROM appointment_system.intake_settings);END $t$;', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), self.document)
        return result.stderr

    def test_a_first_installation_whose_read_passes_the_limit_is_refused_and_writes_nothing(self):
        self.assertIn('P0001: first installation: ' + TOO_LARGE + ', saved 0, current 0', self.first_installation(15))

    def test_a_first_installation_within_the_limit_is_saved(self):
        self.assertIn('P0001: first installation: saved, saved 1, current 1', self.first_installation(10))


class Retired(SettingsV3Fixture):
    """073: the eleven functions are gone, and no function body names one (its `prosrc` check, as a test)."""

    def test_the_eleven_functions_are_gone(self):
        for signature in DROPPED:
            with self.subTest(signature=signature):
                self.assertEqual(self.db.scalar("SELECT to_regprocedure('appointment_system." + signature + "') IS NULL;"), 't')

    def test_no_function_body_names_a_dropped_function(self):
        names = [signature.split('(')[0] for signature in DROPPED]
        found = self.db.value("SELECT coalesce(jsonb_agg(p.proname||':'||d),'[]') FROM pg_proc p CROSS JOIN unnest(ARRAY[" +
                              ','.join(literal(name) for name in names) + "]::text[]) d WHERE "
                              "p.pronamespace='appointment_system'::regnamespace AND "
                              "p.prosrc ~ ('(^|[^A-Za-z0-9_$])(appointment_system\\.)?'||d||'([^A-Za-z0-9_$]|$)');")
        self.assertEqual(found, [])
        from .migration_checks import prosrc_findings
        self.assertEqual(prosrc_findings(self.db.value), [])
