"""066 on a real database (contract `docs/format-3-gains.md` §4, §6, §9), all invented: the legacy provider id
`default` (G2, with the shared vectors Python reads too), the general contact message under format 3 (G5), the
conversion's operator saves (G10) and the website's payment account (G8).

Rows are written directly only to arrange a saved state the functions under test then read; every behaviour checked
goes through the functions themselves, under the login that calls them in production (the maintenance login for the
operator functions, the web login for the contact form, the company login for the company functions)."""
import hashlib
import json
from copy import deepcopy
from uuid import uuid4

from tools.checks.sql_target import literal

from .format_3_gains_default import FILE, documents
from .format_3_gains_installation import FILE as INSTALLATION_FILE
from .sql_public_read import MAIL
from .sql_settings_v3 import UNSUPPORTED, SettingsV3Fixture, booking_profile, empty_profile

VECTORS = json.loads(FILE.read_text(encoding='utf-8'))
INSTALLATIONS = json.loads(INSTALLATION_FILE.read_text(encoding='utf-8'))
MAINTENANCE = 'abs_maintenance'
# Every other login the test installation declares; the provider and public read logins it does not declare are
# covered by their access groups' grants (OnlyMaintenance).
OTHERS = {'web': 'appointment_system_web', 'staff': 'abs_staff', 'worker': 'abs_worker', 'company': 'abs_company',
          'backup': 'abs_backup', 'journal': 'abs_journal'}
GROUPS = ('web', 'staff', 'worker', 'company', 'backup', 'journal', 'public_read', 'provider')
REASON = 'Synthetic conversion from version 1'
OPERATOR_CALLS = ("operator_save_settings(gen_random_uuid(),'{}'::jsonb,'Synthetic reason')",
                  "operator_save_profile(gen_random_uuid(),'default','{}'::jsonb,'Synthetic reason')",
                  "operator_save_pack('{}'::jsonb,'Synthetic reason')",
                  "operator_adopt_site_account('default')",
                  "operator_replace_installation('{}'::jsonb,'{}'::jsonb)")
BODIES = ("company_save_settings_body(NULL,NULL,NULL,gen_random_uuid(),1,'{}'::jsonb,NULL)",
          "save_provider_profile_body(NULL,NULL,NULL,gen_random_uuid(),'asha',1,'{}'::jsonb,NULL)",
          "configure_provider_payment_account_body(NULL,'asha','SyntheticMerchant','test','fixture')",
          "settings_default_allowed('{}'::jsonb)",
          "configure_installation_checks('{}'::jsonb,'{}'::jsonb,true)")
# The email-code enquiry exactly as the contact routes send it (test_sql_settings_v3_closed.ENQUIRY): the code's
# digest is 'c'*64, so verify_enquiry with that digest verifies it.
RECEIPT, CODE = "repeat('a',64)", "repeat('c',64)"


def start(request):
    return ('SELECT appointment_system.api_start_enquiry(' + literal(request) + ',' + RECEIPT + ",repeat('b',64)," +
            literal({'email': 'visitor@example.test', 'name': 'Synthetic Visitor', 'message': 'Synthetic question'}) +
            "::jsonb," + CODE + ",repeat('d',120)," + literal(uuid4().hex * 2) + ",'receipt-key','code-key');")


def verify(request):
    return 'SELECT appointment_system.verify_enquiry(' + literal(request) + ',' + RECEIPT + ',1,' + CODE + ');'


class ConvertedFixture(SettingsV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for purpose, role in OTHERS.items():
            cls.db.scalar('SELECT appointment_system.provision_login(' + literal(role) + ',' + literal(purpose) + ');')
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def setUp(self):
        super().setUp()
        # The mail connection and the site's 1.x account (her rows and accounts go with forget_format_3). Booking closes
        # with the account: intake_settings_check (001) refuses an open intake without one, and a module that ran before
        # in the same database (any `BookingFixture` module: `configure_payment_account` opens it) leaves it open
        # (MR-20: 38 failures here after `test_sql_format3_convert`).
        self.addCleanup(self.db.sql, "DELETE FROM appointment_system.mail_connection;"
                        "UPDATE appointment_system.intake_settings SET public_open=false,merchant_id=NULL,payment_mode='test',"
                        "credential_version=NULL;")

    def op(self, statement):
        return self.db.value('SELECT appointment_system.' + statement + ';', role=MAINTENANCE)

    def op_refused(self, code, message, statement):
        return self.refused(code, message, 'SELECT appointment_system.' + statement + ';', role=MAINTENANCE)

    def save_as_operator(self, document, *, operation=None, reason=REASON):
        return 'operator_save_settings(' + literal(str(operation or uuid4())) + ',' + literal(document) + '::jsonb,' + \
            literal(reason) + ')'

    def profile_as_operator(self, provider, profile, *, operation=None, reason=REASON):
        return 'operator_save_profile(' + literal(str(operation or uuid4())) + ',' + literal(provider) + ',' + \
            literal(profile) + '::jsonb,' + literal(reason) + ')'

    def saved(self):
        return self.db.value('SELECT appointment_system.current_business();')

    def row(self, provider):
        return self.db.value("SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id=" +
                             literal(provider) + ';')

    def pinned(self, saved, statement):
        """A statement's answer with `saved` as the saved document (None: no saved document), rolled back."""
        if saved is None:
            arrange = 'DELETE FROM appointment_system.intake_settings;'
        else:
            # Any 64-hex version will do for a document only this transaction sees (a decimal version has no canonical
            # digest).
            version = hashlib.sha256(json.dumps(saved, sort_keys=True).encode()).hexdigest()
            arrange = ('INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' + literal(version) +
                       ',' + literal(saved) + '::jsonb) ON CONFLICT DO NOTHING;'
                       'UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ';')
        return self.db.sql('BEGIN;' + arrange + statement + 'ROLLBACK;').stdout.strip()


class LegacyProvider(ConvertedFixture):
    """G2 in SQL: the shared vectors, the table check and both saves."""

    def test_every_shared_vector_gets_its_answer_from_the_validator(self):
        for case in VECTORS['cases']:
            saved, new = VECTORS['saved'][case['saved']], VECTORS['new'][case['new']]
            with self.subTest(saved=case['saved'], new=case['new']):
                answer = self.pinned(saved, 'SELECT appointment_system.validate_business(' + literal(new) + '::jsonb);')
                self.assertEqual(answer, 't' if case['sql'] == 'accept' else 'f')
                rule = self.pinned(saved, 'SELECT appointment_system.settings_default_allowed(appointment_system.current_business());')
                self.assertEqual(rule, 't' if case['allowed'] else 'f')

    def test_the_rule_is_a_whole_number_version_and_a_listed_provider_object(self):
        for saved, answer in (({'version': 1}, 't'), ({'version': 1.0}, 'f'), ({'version': '1'}, 'f'), ({'version': True}, 'f'),
                              ({'version': 3, 'providers': [{'id': 'default'}]}, 't'), ({'version': 3, 'providers': ['default']}, 'f'),
                              ({'version': 3, 'providers': {'id': 'default'}}, 'f'), ({'version': 3}, 'f'), ({'version': 2}, 'f'),
                              ([], 'f'), (None, 'f')):
            with self.subTest(saved=saved):
                self.assertEqual(self.db.scalar('SELECT appointment_system.settings_default_allowed(' +
                                                ('NULL' if saved is None else literal(saved) + '::jsonb') + ');'), answer)

    def test_the_table_check_keeps_the_id_pattern_alone(self):
        self.db.sql("INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('default','test');")
        self.assertEqual(self.row('default')['provider_id'], 'default')
        for bad in ('Default', '-default', 'x' * 81, ''):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.db.sql('INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES(' +
                                                literal(bad) + ",'test');", check=False).returncode, 0)
        self.assertEqual(self.db.scalar("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='provider_profiles_provider_id_check';"),
                         "CHECK ((provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'::text))")

    def test_a_new_document_listing_default_is_refused_at_every_save(self):
        # Saved: a format 3 document without `default` (set-up's), so neither save may add it.
        listed = documents()['default-and-another']
        listed['providers'][0]['id'] = 'asha'
        listed['services'][0]['provider_id'] = 'asha'
        listed['offers'][0]['teachers'][0]['provider_id'] = 'asha'
        listed['providers'][1]['id'] = 'default'
        self.refused('P0422', 'invalid business settings', self.save_statement(listed, reason='Synthetic change'))
        self.op_refused('P0422', 'invalid business settings', self.save_as_operator(listed))
        self.assertIsNone(self.row('default'))
        self.assertEqual(self.saved(), self.document)

    def test_a_saved_version_2_document_cannot_become_one_listing_default(self):
        self.use(VECTORS['saved']['version-2'], rows=False)
        self.op_refused('P0422', 'invalid business settings', self.save_as_operator(documents()['only-default']))
        self.assertIsNone(self.row('default'))

    def test_the_profile_save_takes_default_only_while_the_document_lists_it(self):
        # A `default` row the saved document does not list (arranged directly; no save can make one).
        self.db.sql("INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('default','test');")
        self.refused('P0422', 'unknown provider', self.profile_statement(booking_profile(), provider='default', reason='Synthetic change'))
        self.op_refused('P0422', 'unknown provider', self.profile_as_operator('default', booking_profile()))
        self.assertEqual(self.row('default')['hours'], [])


def converted():
    """A converted one-provider website: the provider `default`, with the version 1 document's service id kept."""
    document = documents()['only-default']
    document['services'][0]['id'] = 'consultation'
    return document


class Conversion(ConvertedFixture):
    """The converter's operator saves (G10) on a website moved from version 1: one provider `default`."""

    def booked(self):
        """Her upcoming version 1 booking with its claim, on the version 1 resource `default`."""
        booking = self.place_booking('default', service='consultation')
        self.db.sql('INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),'
                    'id,starts_at,ends_at,resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        return booking

    def setUp(self):
        super().setUp()
        # The saved document is the version 1 one again, with no provider rows (lane VR: `forget_format_3` now leaves the
        # format 3 twin; the conversion starts from version 1, so this module leaves with 073).
        self.forget_to_version_1()
        self.converted = converted()

    def test_the_operator_saves_write_the_default_row_and_its_hours(self):
        # Her upcoming version 1 booking is on the resource `default`, so the conversion must keep that id.
        booking = self.booked()
        answer = self.op(self.save_as_operator(self.converted))
        self.assertEqual((answer['saved'], answer['upcoming_bookings']), (True, []))
        self.assertEqual(self.saved(), self.converted)
        row = self.row('default')
        self.assertEqual((row['revision'], row['hours'], row['updated_by']), (1, [], 'operator'))
        action = self.db.value("SELECT jsonb_build_object('actor',actor,'reason',reason,'expected',expected_revision) FROM "
                               "appointment_system.company_configuration_actions ORDER BY created_at DESC LIMIT 1;")
        self.assertEqual((action['actor'], action['reason']), ('operator', REASON))
        profile = booking_profile()
        saved = self.op(self.profile_as_operator('default', profile))
        self.assertEqual(saved, {'saved': True, 'provider_id': 'default', 'revision': '2'})
        row = self.row('default')
        self.assertEqual((row['hours'], row['contact_hours'], row['contact'], row['answering_phone'], row['updated_by']),
                         (profile['hours'], profile['contact_hours'], profile['contact'], True, 'operator'))
        # The booking and its claim are unchanged, now owned by the provider `default`.
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.slot_claims WHERE released_at IS NULL AND booking_id=' +
                                        literal(booking) + " AND resource_id='default';"), '1')
        # Now the saved document lists `default`, so the company's own later saves keep it.
        later = deepcopy(self.converted)
        later['providers'][0]['names']['en'] = 'Example practice'
        self.assertTrue(self.save(later, reason='Synthetic change')['saved'])
        self.assertTrue(self.save_profile(booking_profile() | {'answering_phone': False}, provider='default',
                                          reason='Synthetic change')['saved'])

    def test_without_default_the_version_1_bookings_block_the_conversion(self):
        self.booked()
        without = documents()['without-default']
        without['services'][0]['id'] = 'consultation'
        self.op_refused('P0409', 'provider with active claims cannot be removed', self.save_as_operator(without))

    def test_the_same_operation_again_answers_its_first_result_and_a_changed_one_is_refused(self):
        operation = str(uuid4())
        first = self.op(self.save_as_operator(self.converted, operation=operation))
        self.assertEqual(self.op(self.save_as_operator(self.converted, operation=operation)), first)
        changed = deepcopy(self.converted)
        changed['providers'][0]['names']['en'] = 'Another name'
        self.op_refused('P0409', 'configuration operation changed', self.save_as_operator(changed, operation=operation))
        self.op_refused('P0409', 'configuration operation changed',
                        self.save_as_operator(self.converted, operation=operation, reason='Another synthetic reason'))
        profile_operation = str(uuid4())
        saved = self.op(self.profile_as_operator('default', booking_profile(), operation=profile_operation))
        self.assertEqual(self.op(self.profile_as_operator('default', booking_profile(), operation=profile_operation)), saved)
        self.op_refused('P0409', 'provider profile operation changed',
                        self.profile_as_operator('default', empty_profile(), operation=profile_operation))
        self.op_refused('P0409', 'provider profile operation changed',
                        self.profile_as_operator('asha', booking_profile(), operation=profile_operation))
        # A company operation's id is never the operator's.
        self.use(self.converted, rows=False)
        company = str(uuid4())
        self.save(self.converted | {'site': self.converted['site'] | {'offers': False}}, operation=company, reason='Synthetic change')
        self.op_refused('P0409', 'configuration operation changed', self.save_as_operator(self.converted, operation=company))

    def test_the_operator_saves_refuse_what_the_company_saves_refuse(self):
        self.op_refused('P0422', 'settings version not supported here', self.save_as_operator(VECTORS['saved']['version-1']))
        self.op_refused('P0422', 'invalid business settings', self.save_as_operator(self.converted, reason='x'))
        self.op_refused('P0422', 'invalid business settings',
                        'operator_save_settings(NULL,' + literal(self.converted) + "::jsonb,'Synthetic reason')")
        self.op_refused('P0422', 'invalid business settings',
                        "operator_save_settings('00000000-0000-0000-0000-000000000000'," + literal(self.converted) + "::jsonb,'Synthetic reason')")
        self.op(self.save_as_operator(self.converted))
        self.op_refused('P0422', 'unknown provider', self.profile_as_operator('nobody', booking_profile()))
        self.op_refused('P0422', 'invalid provider profile', self.profile_as_operator('default', {'hours': []}))
        self.op_refused('P0422', 'invalid provider profile', "operator_save_profile(gen_random_uuid(),NULL,'{}'::jsonb,'Synthetic reason')")
        self.op_refused('P0422', 'invalid provider profile',
                        "operator_save_profile(NULL,'default'," + literal(booking_profile()) + "::jsonb,'Synthetic reason')")

    def test_the_bodies_take_only_no_principal_or_the_operator_without_a_session(self):
        for principal, session, csrf in (("'team'", 'NULL', 'NULL'), ("'operator'", "'x'", 'NULL'), ("'operator'", 'NULL', "'x'")):
            with self.subTest(principal=principal, session=session, csrf=csrf):
                self.refused('P0422', 'invalid business settings', 'SELECT appointment_system.company_save_settings_body(' + principal + ',' +
                             session + ',' + csrf + ',gen_random_uuid(),1,' + literal(self.converted) + "::jsonb,'Synthetic reason');",
                             role='postgres')
                self.refused('P0422', 'invalid provider profile', 'SELECT appointment_system.save_provider_profile_body(' + principal + ',' +
                             session + ',' + csrf + ",gen_random_uuid(),'default',1," + literal(booking_profile()) +
                             "::jsonb,'Synthetic reason');", role='postgres')
        self.refused('P0422', 'invalid_account', "SELECT appointment_system.configure_provider_payment_account_body('team','default',"
                     "'SyntheticMerchant','test','fixture');", role='postgres')

    def test_the_operator_loads_the_pack_after_the_settings(self):
        origin = self.db.scalar("SELECT appointment_system.installation_value('origin');")
        pack = {'format': 1, 'site': origin, 'brand': {}, 'languages': ['en', 'hi'], 'kinds': [], 'templates': {}, 'index': {},
                'vars': {}, 'formats': {}, 'people': {}, 'facts': {}, 'courses': {}, 'links': {}, 'smsLinks': {}, 'limits': {},
                'cal': {}, 'foot': {}, 'mailFoot': {}, 'registered': {}}
        pack['digest'] = self.db.scalar("SELECT encode(sha256(convert_to(appointment_system.canonical_json(" + literal(pack) +
                                        "::jsonb),'UTF8')),'hex');")
        statement = 'SELECT appointment_system.operator_save_pack(' + literal(pack) + "::jsonb,'Synthetic conversion');"
        # The pack follows the format 3 document (configure_message_pack's own rule).
        self.op_refused('P0422', 'settings version not supported here', statement[len('SELECT appointment_system.'):-1])
        # In one transaction, rolled back: no other module meets this pack (a pack has no removal).
        before = self.db.value('SELECT coalesce(max(revision),0) FROM appointment_system.message_packs;')
        answers = self.db.sql('BEGIN;SELECT appointment_system.' + self.save_as_operator(self.converted) + ' IS NOT NULL;' + statement +
                              statement + 'ROLLBACK;', role=MAINTENANCE).stdout.splitlines()
        self.assertEqual([answers[0]] + [json.loads(answer) for answer in answers[1:]],
                         ['t'] + [{'revision': before + 1, 'digest': pack['digest']}] * 2)
        self.assertEqual(self.db.value('SELECT coalesce(max(revision),0) FROM appointment_system.message_packs;'), before)
        self.op(self.save_as_operator(self.converted))
        self.op_refused('P0422', 'invalid message pack', 'operator_save_pack(' + literal(pack | {'format': 2}) + "::jsonb,'Synthetic conversion')")


class SiteAccount(ConvertedFixture):
    """G8: the website's 1.x account becomes one provider's account, through the body the owner's setup runs."""

    def setUp(self):
        super().setUp()
        self.forget_to_version_1()  # a website moved from version 1 (lane VR: `forget_format_3` leaves the twin)
        self.op(self.save_as_operator(converted()))

    def site_account(self, merchant='SyntheticSite', mode='test', version='site-version'):
        self.db.sql('UPDATE appointment_system.intake_settings SET merchant_id=' + literal(merchant) + ',payment_mode=' +
                    literal(mode) + ',credential_version=' + literal(version) + ';')

    def account_rows(self):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('provider',provider_id,'merchant',merchant_id,'mode',mode,"
                             "'version',credential_version,'state',state) ORDER BY created_at),'[]'::jsonb) FROM "
                             'appointment_system.provider_payment_accounts;')

    def test_the_site_account_becomes_the_provider_s_active_account(self):
        self.site_account()
        answer = self.op("operator_adopt_site_account('default')")
        self.assertEqual(answer, {'code': 'active', 'provider_id': 'default', 'merchant_id': 'SyntheticSite', 'mode': 'test',
                                  'credential_version': 'site-version'})
        self.assertEqual(self.account_rows(), [{'provider': 'default', 'merchant': 'SyntheticSite', 'mode': 'test',
                                            'version': 'site-version', 'state': 'active'}])
        # Again: the same account, rechecked, never a second one.
        self.assertEqual(self.op("operator_adopt_site_account('default')")['code'], 'rechecked')
        self.assertEqual(len(self.account_rows()), 1)

    def test_without_a_version_the_account_waits_as_the_owner_s_setup_leaves_it(self):
        self.site_account(version=None)
        self.assertEqual(self.op("operator_adopt_site_account('default')")['code'], 'waiting')
        self.assertEqual(self.account_rows()[0]['state'], 'waiting')

    def test_the_body_s_own_refusals_answer(self):
        self.op_refused('P0422', 'invalid_account', "operator_adopt_site_account('default')")  # no 1.x account
        self.site_account()
        self.op_refused('P0422', 'provider_unknown', "operator_adopt_site_account('nobody')")
        self.op_refused('P0422', 'invalid_account', 'operator_adopt_site_account(NULL)')
        self.site_account(mode='live')
        self.op_refused('P0422', 'mode_not_allowed', "operator_adopt_site_account('default')")  # a test installation
        self.assertEqual(self.account_rows(), [])

    def test_the_owner_s_setup_answers_as_before(self):
        answer = self.db.value("SELECT appointment_system.configure_provider_payment_account('default','SyntheticOwner','test','fixture');")
        self.assertEqual(answer['code'], 'active')
        # The maintenance login holds no grant on it (owner only), as before.
        self.assertIn('permission denied', self.db.sql("SELECT appointment_system.configure_provider_payment_account("
                                                       "'default','SyntheticOwner','test','fixture');", role=MAINTENANCE,
                                                       check=False).stderr)


class OnlyMaintenance(ConvertedFixture):
    """The operator functions refuse every login but the maintenance login; the bodies and the rule are owner-only."""

    def test_every_other_login_is_refused(self):
        for login in OTHERS.values():
            for statement in OPERATOR_CALLS + BODIES:
                with self.subTest(login=login, statement=statement[:40]):
                    result = self.db.sql('SELECT appointment_system.' + statement + ';', role=login, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('permission denied', result.stderr)

    def test_no_other_access_group_holds_a_grant(self):
        for group in GROUPS:
            for name in ('company_save_settings_body', 'save_provider_profile_body', 'configure_provider_payment_account_body',
                         'settings_default_allowed', 'operator_save_settings', 'operator_save_profile', 'operator_save_pack',
                         'operator_adopt_site_account', 'configure_installation_checks', 'operator_replace_installation'):
                with self.subTest(group=group, name=name):
                    self.assertEqual(self.db.scalar("SELECT bool_or(has_function_privilege('appointment_system_" + group +
                                                    "_access',oid,'EXECUTE')) FROM pg_proc WHERE proname=" + literal(name) +
                                                    " AND pronamespace='appointment_system'::regnamespace;"), 'f')

    def test_the_maintenance_login_runs_only_the_operator_functions(self):
        for statement in BODIES:
            with self.subTest(statement[:40]):
                self.assertIn('permission denied', self.db.sql('SELECT appointment_system.' + statement + ';', role=MAINTENANCE,
                                                               check=False).stderr)
        reach = self.db.value("SELECT jsonb_agg(p.oid::regprocedure::text ORDER BY 1) FROM pg_proc p WHERE "
                              "p.pronamespace='appointment_system'::regnamespace AND p.proname ~ '^operator_' AND "
                              "has_function_privilege('appointment_system_maintenance_access',p.oid,'EXECUTE');")
        self.assertEqual(reach, ['appointment_system.operator_adopt_site_account(text)', 'appointment_system.operator_booking_switch(uuid,boolean,text)',
                                 # 082 (chunk 04 D3): the change of a website's address is the maintenance login's.
                                 'appointment_system.operator_change_address(jsonb,text,jsonb)',
                                 # 069 (build map 7.2): the move's numbering is the maintenance login's.
                                 'appointment_system.operator_number_open_bookings()',
                                 'appointment_system.operator_replace_installation(jsonb,jsonb)',
                                 'appointment_system.operator_save_pack(jsonb,text)', 'appointment_system.operator_save_profile(uuid,text,jsonb,text)',
                                 'appointment_system.operator_save_settings(uuid,jsonb,text)'])

    def test_a_registered_login_of_another_purpose_with_the_grant_is_still_refused(self):
        # The grant is the first wall; require_registered_caller is the second: a company login that somehow held the
        # maintenance group's grant is still not the maintenance login.
        self.db.sql('GRANT EXECUTE ON FUNCTION appointment_system.operator_adopt_site_account(text) TO appointment_system_company_access;')
        self.addCleanup(self.db.sql, 'REVOKE EXECUTE ON FUNCTION appointment_system.operator_adopt_site_account(text) FROM '
                        'appointment_system_company_access;')
        self.refused('42501', 'registered caller required', "SELECT appointment_system.operator_adopt_site_account('default');")

    def test_nothing_new_is_executable_by_public(self):
        self.assertEqual(self.db.scalar("SELECT string_agg(p.oid::regprocedure::text,', ') FROM pg_proc p WHERE "
                                        "p.pronamespace='appointment_system'::regnamespace AND has_function_privilege('public',p.oid,'EXECUTE');"), '')
        for name in ('company_save_settings_body', 'save_provider_profile_body', 'configure_provider_payment_account_body',
                     'operator_save_settings', 'operator_save_profile', 'operator_save_pack', 'operator_adopt_site_account',
                     'operator_replace_installation'):
            with self.subTest(name):
                self.assertEqual(self.db.scalar("SELECT bool_and(prosecdef AND 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(proconfig) "
                                                "AND pg_get_userbyid(proowner)='appointment_system_owner') FROM pg_proc WHERE proname=" +
                                                literal(name) + " AND pronamespace='appointment_system'::regnamespace;"), 't')

    def test_the_company_functions_keep_their_grants(self):
        for signature in ('company_save_settings(text,text,uuid,bigint,jsonb,text)',
                          'save_provider_profile(text,text,uuid,text,bigint,jsonb,text)'):
            with self.subTest(signature):
                self.assertEqual(self.db.scalar("SELECT has_function_privilege('appointment_system_company_access','appointment_system." +
                                                signature + "','EXECUTE');"), 't')
        self.assertEqual(self.db.scalar("SELECT has_function_privilege('appointment_system_maintenance_access',"
                                        "'appointment_system.configure_provider_payment_account(text,text,text,text)','EXECUTE');"), 'f')


class ContactMessage(ConvertedFixture):
    """G5: the email-code enquiry under format 3, switched by `site.enquiry`; its emails follow the enquiry lines."""

    def jobs(self, request):
        return self.db.value("SELECT coalesce(jsonb_agg(kind ORDER BY kind),'[]'::jsonb) FROM appointment_system.enquiry_delivery_jobs "
                             'WHERE request_id=' + literal(request) + ';')

    def mail(self):
        self.db.scalar('SELECT appointment_system.configure_mail_connection(' + literal(MAIL) + '::jsonb,20,600);')

    def admitted(self, document):
        self.use(document, rows=False)
        request = str(uuid4())
        self.assertEqual(self.db.value(start(request), role='appointment_system_web')['code'], 'ok')
        self.assertEqual(self.jobs(request), ['verification'])
        self.assertEqual(self.db.value(verify(request), role='appointment_system_web')['state'], 'received')
        return request

    def test_with_the_switch_on_the_message_is_admitted_verified_and_its_emails_queued(self):
        self.mail()
        request = self.admitted(self.document)
        self.assertEqual(self.jobs(request), ['acknowledgement', 'agency_sheet', 'client_sheet', 'practice_notice', 'verification'])
        # The message names no provider: nothing ties it to one, so only owner-scope lists can show it.
        self.assertEqual(self.db.scalar('SELECT payload ? \'teacher_id\' FROM appointment_system.enquiries WHERE request_id=' +
                                        literal(request) + ';'), 'f')

    def test_with_the_switch_off_every_entry_answers_as_before(self):
        before = self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;')
        self.use(self.document | {'site': self.document['site'] | {'enquiry': False}}, rows=False)
        request = str(uuid4())
        for statement in (start(request), verify(request),
                          'SELECT appointment_system.api_resend_enquiry(' + literal(request) + ',' + RECEIPT +
                          ",gen_random_uuid(),2," + CODE + ",repeat('d',120),'code-key');"):
            with self.subTest(statement[:50]):
                self.refused('P0422', UNSUPPORTED, statement, role='appointment_system_web')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.enquiries;'), before)

    def test_a_message_admitted_while_on_is_not_verified_after_the_switch_goes_off(self):
        self.use(self.document, rows=False)
        request = str(uuid4())
        self.db.value(start(request), role='appointment_system_web')
        self.use(self.document | {'site': self.document['site'] | {'enquiry': False}}, rows=False)
        self.refused('P0422', UNSUPPORTED, verify(request), role='appointment_system_web')

    def test_the_emails_follow_the_document_s_enquiry_lines(self):
        grid = self.document['messages']['grid']
        cases = (('received off', {'enquiry_received': grid['enquiry_received'] | {'email': False}}, True,
                  ['agency_sheet', 'client_sheet', 'practice_notice', 'verification']),
                 ('new off', {'enquiry_new': grid['enquiry_new'] | {'email': False}}, True,
                  ['acknowledgement', 'agency_sheet', 'client_sheet', 'verification']),
                 ('email not ready', {}, False, ['agency_sheet', 'client_sheet', 'verification']))
        for name, lines, ready, expected in cases:
            with self.subTest(name):
                self.db.sql('DELETE FROM appointment_system.mail_connection;')
                if ready:
                    self.mail()
                document = deepcopy(self.document)
                document['messages']['grid'] |= lines
                self.assertEqual(self.jobs(self.admitted(document)), expected)
        self.mail()
        document = deepcopy(self.document)
        document['messages']['channels']['email'] = False
        self.assertEqual(self.jobs(self.admitted(document)), ['agency_sheet', 'client_sheet', 'verification'])

    def test_version_1_keeps_the_code_until_format_3_and_then_its_emails_follow_the_document(self):
        # Chunk 03 (lane V, plan 8.1, 072 item 5): version 1's arm of the check (all four emails always) is retired. Under
        # a version 1 document (a 1.x database in the move window) a message is still admitted, its check is refused
        # before the code is judged and nothing more is queued; once format 3 is saved, the same code is accepted and
        # the emails follow the format 3 document's enquiry lines. The refusal on every 1.x shape: `test_sql_v12_retired`.
        self.forget_to_version_1()  # version 1's document saved (lane VR: `forget_format_3` leaves the twin)
        request = str(uuid4())
        self.assertEqual(self.db.value(start(request), role='appointment_system_web')['code'], 'ok')
        self.refused('P0422', UNSUPPORTED, verify(request), role='appointment_system_web')
        self.assertEqual(self.jobs(request), ['verification'])
        self.assertEqual(self.db.scalar('SELECT attempts FROM appointment_system.enquiries WHERE request_id=' +
                                        literal(request) + ';'), '0')
        self.mail()
        self.use(self.document, rows=False)
        self.assertEqual(self.db.value(verify(request), role='appointment_system_web')['state'], 'received')
        self.assertEqual(self.jobs(request), ['acknowledgement', 'agency_sheet', 'client_sheet', 'practice_notice', 'verification'])

    def test_no_provider_login_function_reads_enquiries(self):
        found = self.db.value("SELECT coalesce(jsonb_agg(p.oid::regprocedure::text ORDER BY 1),'[]'::jsonb) FROM pg_proc p WHERE "
                              "p.pronamespace='appointment_system'::regnamespace AND has_function_privilege('appointment_system_provider_access',p.oid,'EXECUTE') "
                              "AND p.prosrc ~ 'enquir';")
        # Room map section 9.2 (RD-53 onwards): `site.state` and `site.retry` serve both scopes through one function
        # each (068); each reads contact messages only behind its owner-scope guard, which is checked here.
        guards = {'appointment_system.studio_site_retry(text,text,text,uuid,text,integer,text)':
                  "ELSIF p_item LIKE 'enquiry-delivery:%' THEN\n  SELECT kind INTO role FROM appointment_system.enquiry_delivery_jobs "
                  "WHERE id=identity;\n  IF NOT FOUND OR scope->>'kind'<>'owner'",
                  'appointment_system.studio_site_state(text,text,text)':
                  "IF owner AND (master OR 'inquiries.see'=ANY(granted)) THEN\n  SELECT count(*) INTO waiting FROM "
                  'appointment_system.enquiries'}
        self.assertEqual(sorted(found), sorted(guards))
        for function, guard in guards.items():
            source = self.db.scalar("SELECT prosrc FROM pg_proc WHERE oid=" + literal(function) + "::regprocedure;")
            self.assertIn(guard, source, function)


class ReplaceInstallation(ConvertedFixture):
    """The move's stored installation (build map 09 row C-R): the shared vectors, booking closed, the calendar map, a
    real replacement, and configure_installation's answers after its checks moved into configure_installation_checks."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.stored(), INSTALLATIONS['stored'])
        self.close_booking()

    def stored(self):
        return self.db.value('SELECT specification FROM appointment_system.installation;')

    def close_booking(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')

    def restore(self):
        self.db.sql('UPDATE appointment_system.installation SET specification=' + literal(self.declared) + '::jsonb,project_id=' +
                    literal(self.declared['project_id']) + ';')

    def replace(self, old, new, *, commit=False, role=MAINTENANCE):
        """`replace`/`unchanged` from the answer, or the refusal's message; rolled back unless `commit`."""
        statement = ('SELECT appointment_system.operator_replace_installation(' + literal(old) + '::jsonb,' + literal(new) + '::jsonb);')
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;' + statement + ('COMMIT;' if commit else 'ROLLBACK;'), role=role, check=False)
        if result.returncode:
            line = next(item for item in result.stderr.splitlines() if item.startswith('ERROR:'))
            return line.split(': ', 2)[2]
        answer = json.loads(result.stdout.strip())
        self.assertEqual(str(answer['installation_id']), INSTALLATIONS['stored']['installation_id'])
        return 'replace' if answer['replaced'] else 'unchanged'

    def test_every_shared_vector_gets_its_answer_from_the_database(self):
        for case in INSTALLATIONS['cases']:
            with self.subTest(case['name']):
                self.assertEqual(self.replace(case['old'], case['new']), case['sql'])
        self.assertEqual(self.stored(), INSTALLATIONS['stored'])

    def test_a_replacement_is_stored_and_the_same_one_again_changes_nothing(self):
        self.addCleanup(self.restore)
        new = deepcopy(INSTALLATIONS['stored']) | {'label': 'Example practice, moved', 'project_id': 'example-moved'}
        self.assertEqual(self.replace(INSTALLATIONS['stored'], new, commit=True), 'replace')
        self.assertEqual(self.stored(), new)
        self.assertEqual(self.db.scalar('SELECT project_id FROM appointment_system.installation;'), 'example-moved')
        self.assertEqual(self.replace(INSTALLATIONS['stored'], new, commit=True), 'unchanged')
        # The bootstrap's own call answers as before for a copy it did not store.
        self.refused('23514', 'installation identity cannot be replaced', 'SELECT appointment_system.configure_installation(' +
                     literal(self.declared) + '::jsonb,' + literal(self.document) + '::jsonb,true);', role='postgres')

    def test_booking_must_be_closed(self):
        for enabled, requested in ((True, True), (False, True), (True, False)):
            with self.subTest(enabled=enabled, requested=requested):
                self.db.sql('UPDATE appointment_system.control_product_state SET enabled=' + literal(enabled) + ',requested_enabled=' +
                            literal(requested) + ';')
                self.assertEqual(self.replace(INSTALLATIONS['stored'], INSTALLATIONS['cases'][0]['new']), 'booking must be closed')

    def test_the_calendar_map_stays_configure_resource_calendars(self):
        self.addCleanup(self.restore)
        mapped = deepcopy(INSTALLATIONS['stored']) | {'resource_notifications': {'first': 'first@example.test'},
                                                      'resource_calendars': {'first': 'first@example.test'}}
        self.db.sql('UPDATE appointment_system.installation SET specification=' + literal(mapped) + '::jsonb;')
        self.assertEqual(self.replace(mapped, INSTALLATIONS['stored']),
                         'calendar mappings must match existing resources and preserve saved owners')

    def test_a_missing_installation_is_refused(self):
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;DELETE FROM appointment_system.installation;'
                             'SELECT appointment_system.operator_replace_installation(' + literal(INSTALLATIONS['stored']) + '::jsonb,' +
                             literal(INSTALLATIONS['cases'][0]['new']) + '::jsonb);ROLLBACK;', check=False)
        self.assertIn('P0409: installation is missing', result.stderr)

    def test_configure_installation_answers_as_before(self):
        business = self.document  # the saved format 3 document (set-up's)
        for statement, code, message in (
                ('SELECT appointment_system.configure_installation(' + literal(self.declared) + '::jsonb,' + literal(business) + '::jsonb,NULL);',
                 '23514', 'invalid installation settings'),
                ('SELECT appointment_system.configure_installation(' + literal(self.declared | {'installation_id': '0' * 8 + '-0000-0000-0000-' + '0' * 12}) +
                 '::jsonb,' + literal(business) + '::jsonb,true);', '23514', 'invalid installation identity'),
                ('SELECT appointment_system.configure_installation(' + literal(self.declared | {'label': 'Another label'}) + '::jsonb,' +
                 literal(business) + '::jsonb,true);', '23514', 'installation identity cannot be replaced')):
            with self.subTest(message):
                self.refused(code, message, statement, role='postgres')
        self.assertEqual(self.db.value('SELECT appointment_system.configure_installation(' + literal(self.declared) + '::jsonb,' +
                                       literal(business) + '::jsonb,true);')['installation_id'], self.declared['installation_id'])
