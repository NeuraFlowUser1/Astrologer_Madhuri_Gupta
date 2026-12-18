"""Chunk 04, lane S: migration 076, the frozen format and schema, on a real database (build map 11 section 3, decisions
RD-88 to RD-95; S-1 and S-2 of the map's requests).

Every column, check and index of section 3.2 by name and by behaviour; the four shared helpers (settings_languages_valid,
payment_holder, sms_code_ready, phone_code_effective) with their owner, flags and grants; the functions re-made with one
change each (configure_message_pack, is_email_job, interest_payload_valid; the validators are proved by the shared
vectors of `tests/fixtures/settings-v3/` in `test_sql_settings_v3_fixtures`); receipt numbers in one series per receipt
prefix (booking_facts_guard, S-1) and the restore barrier's counters and gaps by prefix (control_restore_barrier, S-2);
076's own counter step, run from the migration's text over rows in the 075 shape; and the backup's restore invariants
(section 3.6). All invented.
"""
import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from appointment_system.backup.database import INVARIANTS
from tools.checks.sql_target import literal
from . import owed_message_pack
from . import test_sql_owed_booking_facts as facts
from .owed_outbox import OutboxFixture
from .owed_privacy import PrivacyFixture
from .settings_v3_cases import base, bina, every_new_member, in_languages, provider, seller
from .sql_settings_v3 import BookingV3Fixture, booking_profile, full_profile

MIGRATION = next((Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations').glob('076_*.sql'))
HELPERS = ('settings_languages_valid(jsonb)', 'payment_holder(jsonb)', 'sms_code_ready(jsonb,text)', 'phone_code_effective(jsonb)')
LOGINS = ('appointment_system_web_access', 'appointment_system_company_access', 'appointment_system_provider_access',
          'appointment_system_staff_access', 'appointment_system_worker_access', 'appointment_system_public_read_access',
          'appointment_system_maintenance_access', 'appointment_system_backup_access')
THREE = ('hi', 'en', 'hi-Latn')


def denied(test, statement, constraint):
    """The statement refused by the named constraint (psql's verbose error)."""
    result = test.db.sql('\\set VERBOSITY verbose\n' + statement, check=False)
    test.assertNotEqual(result.returncode, 0, statement[:200])
    test.assertIn(constraint, result.stderr)


def definition(test, name):
    return test.db.scalar('SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='
                          "'appointment_system'::regnamespace AND conname=" + literal(name) + ';')


def index(test, name):
    return test.db.scalar("SELECT indexdef FROM pg_indexes WHERE schemaname='appointment_system' AND indexname=" +
                          literal(name) + ';')


def hinglish(pack, *, kinds=None):
    """The synthetic pack with `hi-Latn` beside its languages: every Hindi index entry (of `kinds`, or every kind)
    copied under `hi-Latn`, pointing at the same registered templates; digest made again."""
    pack['languages'] = pack['languages'] + ['hi-Latn']
    for key, keys in list(pack['index'].items()):
        kind, channel, language, state = key.split('|')
        if language == 'hi' and (kinds is None or kind in kinds):
            pack['index']['|'.join((kind, channel, 'hi-Latn', state))] = list(keys)
    return owed_message_pack.redigest(pack)


class Helpers(OutboxFixture):
    def answer(self, statement):
        return self.db.scalar('SELECT ' + statement + ';')

    def test_settings_languages_valid(self):
        for value, valid in ((['hi'], True), (['en'], True), (['hi-Latn'], True), (['hi', 'en', 'hi-Latn'], True),
                             (['hi-Latn', 'en'], True), ([], False), (['hi', 'hi'], False), (['hi-latn'], False),
                             (['hi', 'en', 'hi-Latn', 'en'], False), (['ta'], False), ([1], False), (['en', None], False),
                             ('hi', False), ({'hi': 1}, False), (None, False)):
            with self.subTest(value=value):
                self.assertEqual(self.answer('appointment_system.settings_languages_valid(' + literal(json.dumps(value)) + '::jsonb)'),
                                 't' if valid else 'f')
        self.assertEqual(self.answer('appointment_system.settings_languages_valid(NULL)'), 'f')

    def test_payment_holder(self):
        for item, holder in ((provider(), 'asha'), (provider(payment=provider()['payment'] | {'account': 'own'}), 'asha'),
                             (provider(payment=provider()['payment'] | {'account': 'website'}), '*'),
                             (bina(payment=provider()['payment'] | {'account': 'website'}), '*'), (bina(), 'bina')):
            with self.subTest(item=item['id'], payment=item['payment']):
                self.assertEqual(self.answer('appointment_system.payment_holder(' + literal(item) + '::jsonb)'), holder)

    def ready(self, spec, kind='code'):
        return self.answer('appointment_system.sms_code_ready(' + literal(spec) + '::jsonb,' + literal(kind) + ')')

    def effective(self, spec):
        return self.answer('appointment_system.phone_code_effective(' + literal(spec) + '::jsonb)')

    def test_sms_can_send_a_kind_only_by_configuration_in_every_language(self):
        spec = base() | {'booking_verification': {'email': False, 'sms': True}}
        three = in_languages(*THREE, document=spec)
        self.assertEqual((self.ready(spec), self.effective(spec)), ('f', 'f'))  # no connection, no pack
        self.connect('sms')
        self.assertEqual(self.ready(spec), 'f')  # no pack yet
        self.load(owed_message_pack.build(unregistered=('code|sms|hi|-',)))
        self.assertEqual(self.ready(in_languages('en', document=spec)), 't')
        self.assertEqual((self.ready(spec), self.effective(spec)), ('f', 'f'))  # Hindi's code body is not registered
        self.load()
        self.assertEqual((self.ready(spec), self.effective(spec)), ('t', 't'))
        self.assertEqual(self.effective(base()), 'f')  # the owner's switch off: never the code
        self.assertEqual(self.ready(three), 'f')  # no Hinglish code in the pack
        self.load(hinglish(owed_message_pack.build(), kinds=('code',)), reason='Synthetic Hinglish pack')
        self.assertEqual((self.ready(three), self.effective(three)), ('t', 't'))
        for kind in ('teamNotice', 'nobody'):  # a kind without SMS in the pack, a kind the pack lacks
            self.assertEqual(self.ready(spec, kind), 'f', kind)
        self.assertEqual(self.ready(base() | {'languages': ['hi', 'ta']}), 'f')
        self.assertEqual(self.answer('appointment_system.sms_code_ready(' + literal(spec) + '::jsonb,NULL)'), 'f')
        self.connect('sms', state='disconnected')
        self.assertEqual((self.ready(spec), self.effective(spec)), ('f', 'f'))

    def test_the_four_helpers_are_the_owner_s_closed_to_public_and_granted_to_no_login(self):
        flags = self.db.value("SELECT jsonb_object_agg(p.oid::regprocedure::text,jsonb_build_array(pg_get_userbyid(p.proowner),"
                              "p.provolatile,p.prosecdef,p.proconfig,coalesce(p.proacl::text[],'{}'))) FROM pg_proc p WHERE "
                              "p.pronamespace='appointment_system'::regnamespace AND p.proname IN ('settings_languages_valid',"
                              "'payment_holder','sms_code_ready','phone_code_effective');")
        path = ['search_path=pg_catalog, appointment_system, pg_temp']
        owner = ['appointment_system_owner=X/appointment_system_owner']
        self.assertEqual(flags, {
            'appointment_system.settings_languages_valid(jsonb)': ['appointment_system_owner', 'i', False, path, owner],
            'appointment_system.payment_holder(jsonb)': ['appointment_system_owner', 'i', False, path, owner],
            'appointment_system.sms_code_ready(jsonb,text)': ['appointment_system_owner', 's', True, path, owner],
            'appointment_system.phone_code_effective(jsonb)': ['appointment_system_owner', 's', True, path, owner]})
        for login in LOGINS + ('PUBLIC',):
            for helper in HELPERS:
                with self.subTest(login=login, helper=helper):
                    allowed = self.answer('has_function_privilege(' + (literal(login) if login != 'PUBLIC' else "'public'") +
                                          ",'appointment_system." + helper + "','EXECUTE')")
                    self.assertEqual(allowed, 'f')


class Remade(OutboxFixture):
    def test_a_pack_may_hold_hinglish_and_the_reminder_s_row(self):
        pack = hinglish(owed_message_pack.build())
        pack['kinds'].append({'id': 'reminder', 'to': 'visitor', 'grid': 'booking_reminder', 'channels': ['email'], 'states': []})
        pack = owed_message_pack.redigest(pack)
        self.assertEqual(self.load(pack)['digest'], pack['digest'])
        for change in ({'languages': pack['languages'] + ['ta']},
                       {'kinds': pack['kinds'][:-1] + [dict(pack['kinds'][-1], grid='booking_reminders')]},
                       {'index': dict(pack['index'], **{'code|sms|hi-latn|-': pack['index']['code|sms|hi|-']})}):
            with self.subTest(change=sorted(change)):
                result = self.db.sql('SELECT appointment_system.configure_message_pack(' +
                                     literal(owed_message_pack.redigest(pack | change)) + "::jsonb,'Synthetic pack');", check=False)
                self.assertIn('invalid message pack', result.stderr)

    def test_the_reminder_email_is_an_email_job_and_nothing_else_changed(self):
        cases = {('booking_reminder', 'customer'): 't', ('booking_reminder', 'client'): 'f', ('booking_reminder', 'resource'): 'f',
                 ('booking_ack', 'customer'): 't', ('booking_receipt', 'customer'): 't', ('booking_receipt', 'client'): 'f',
                 ('payment_review', 'client'): 't', ('payment_review', 'customer'): 'f', ('booking_calendar', 'calendar'): 'f'}
        for (kind, role), answer in cases.items():
            with self.subTest(kind=kind, role=role):
                self.assertEqual(self.db.scalar('SELECT appointment_system.is_email_job(' + literal(kind) + ',' + literal(role) + ');'),
                                 answer)

    def test_an_interest_may_be_in_hinglish(self):
        payload = {'format': 3, 'teacher_id': 'asha', 'offer_id': None, 'name': 'Synthetic Learner', 'phone': '+919876543219',
                   'email': '', 'topics': [], 'note': '', 'consent': True, 'subject': 'Course interest: not decided yet · asha',
                   'message': '', 'source': 'course', 'kind': 'interest', 'service_interest': None}
        for language, valid in (('en', 't'), ('hi', 't'), ('hi-Latn', 't'), ('hi-latn', 'f'), ('ta', 'f'), (None, 'f')):
            with self.subTest(language=language):
                self.assertEqual(self.db.scalar('SELECT appointment_system.interest_payload_valid(' +
                                                literal(payload | {'language': language}) + '::jsonb);'), valid)

    def test_a_save_keeps_every_new_member(self):
        document = every_new_member()
        first = deepcopy(document)
        first['providers'][1] |= {'status': 'draft', 'shown': False}  # a new person starts as a draft (S5)
        self.assertIn('revision', self.save(first))
        self.fill('bina', full_profile())
        self.assertIn('revision', self.save(document))
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), document)
        self.refused('P0422', 'invalid business settings', self.save_statement(document | {'direct_per_phone': 2}))


class Schema(facts.Facts):
    def test_bookings_columns_and_checks(self):
        # Who the booking is for is fixed at checkout (protect_booking_resource), so one booking of each kind: hers, and a
        # copy of it made for someone else (as lane P's checkout will insert one).
        source = self.held()
        booking = self.copy(source, booking_for='other')
        own = ' WHERE id=' + literal(source) + ';'
        where = ' WHERE id=' + literal(booking) + ';'
        row = self.db.value('SELECT jsonb_build_object(\'link\',link_epoch,\'name\',booker_name,\'relation\',relation,\'age\',age_years,'
                            "'guardian',guardian_at) FROM appointment_system.bookings" + where)
        self.assertEqual(row, {'link': 1, 'name': None, 'relation': None, 'age': None, 'guardian': None})
        update = 'UPDATE appointment_system.bookings SET '
        for change, constraint in (("booker_name='A'", 'bookings_booker_name_check'),
                                   ("booker_name='  A  '", 'bookings_booker_name_check'),
                                   ("booker_name='" + 'n' * 101 + "'", 'bookings_booker_name_check'),
                                   ("booker_name=E'Ritu\\nS'", 'bookings_booker_name_check'),
                                   ("relation='cousin'", 'bookings_relation_check'),
                                   ('age_years=121', 'bookings_age_years_check'), ('age_years=-1', 'bookings_age_years_check'),
                                   ('link_epoch=0', 'bookings_link_epoch_check'), ('link_epoch=1000001', 'bookings_link_epoch_check'),
                                   ('link_epoch=NULL', 'link_epoch')):
            with self.subTest(change=change):
                denied(self, update + change + where, constraint)
        for change in ("booker_name='Ritu Sharma'", "relation='parent'", 'guardian_at=clock_timestamp()'):
            with self.subTest(own=change):
                denied(self, update + change + own, 'bookings_booker_for_other')
        self.db.sql(update + 'age_years=30,link_epoch=3' + own)  # her own booking may carry her age and a raised link counter
        self.db.sql(update + "booker_name='Ritu Sharma',relation='parent',age_years=9,"
                    'guardian_at=clock_timestamp(),link_epoch=1000000' + where)
        self.db.sql(update + "relation=NULL,age_years=0,link_epoch=2" + where)  # each may stay NULL; age 0 and 120 allowed
        self.db.sql(update + 'age_years=120' + where)
        self.assertEqual(definition(self, 'bookings_erased_booker'),
                         'CHECK (((personal_erased_at IS NULL) OR ((booker_name IS NULL) AND (relation IS NULL) AND (age_years IS NULL))))')
        self.assertEqual(definition(self, 'bookings_language_check'),
                         "CHECK ((language = ANY (ARRAY['en'::text, 'hi'::text, 'hi-Latn'::text])))")
        self.assertEqual(index(self, 'bookings_receipt_number_key'), 'CREATE UNIQUE INDEX bookings_receipt_number_key ON '
                         'appointment_system.bookings USING btree (receipt_number) WHERE (receipt_number IS NOT NULL)')

    def test_payment_accounts_name_one_person_or_the_website_never_both(self):
        self.use(base() | {'providers': [provider(), bina()]})
        insert = ('INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,state) VALUES(')
        # The accounts are kept (no delete); the website's row goes with this test (the next set-up truncates the rest).
        self.addCleanup(self.db.sql, 'SET session_replication_role=replica;DELETE FROM appointment_system.provider_payment_accounts '
                                     'WHERE provider_id IS NULL;SET session_replication_role=origin;')
        self.db.sql(insert + "NULL,'SiteMerchant','test','waiting');")
        self.assertEqual(self.db.scalar("SELECT holder FROM appointment_system.provider_payment_accounts WHERE merchant_id='SiteMerchant';"),
                         '*')
        denied(self, insert + "NULL,'SiteMerchantTwo','test','waiting');", 'provider_payment_current')
        denied(self, insert + "'bina','SiteMerchant','test','waiting');", 'provider_payment_one_holder_per_merchant')
        denied(self, insert + "NULL,'SyntheticMerchant','test','waiting');", 'provider_payment_one_holder_per_merchant')
        denied(self, insert + "'nobody','OtherMerchant','test','waiting');", 'provider_payment_accounts_provider_id_fkey')
        denied(self, 'INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,state,holder) VALUES('
                     "'bina','OtherMerchant','test','waiting','bina');", 'holder')
        self.assertEqual(definition(self, 'provider_payment_one_holder_per_merchant'), 'EXCLUDE USING gist (merchant_id WITH =, holder WITH <>)')
        self.assertEqual(definition(self, 'provider_payment_version_once'), 'UNIQUE (holder, merchant_id, mode, credential_version)')
        self.assertEqual(index(self, 'provider_payment_current'), 'CREATE UNIQUE INDEX provider_payment_current ON '
                         "appointment_system.provider_payment_accounts USING btree (holder) WHERE (state = ANY (ARRAY['waiting'::text, "
                         "'active'::text]))")
        self.assertEqual(index(self, 'provider_payment_recheck'), 'CREATE INDEX provider_payment_recheck ON '
                         'appointment_system.provider_payment_accounts USING btree (next_check_at, holder) WHERE (next_check_at IS NOT NULL)')
        self.assertEqual(definition(self, 'provider_payment_one_provider_per_merchant'), '')

    def test_a_closure_s_public_part(self):
        def closure(selector, kind, names):
            return ('INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,'
                    "ends_at,claim_ids,public_kind,public_names) VALUES(gen_random_uuid(),'synthetic'," + literal(selector) +
                    ",'Synthetic leave',clock_timestamp(),clock_timestamp()+interval '1 day','{}'," +
                    (literal(kind) if kind else 'NULL') + ',' + (literal(names) + '::jsonb' if names is not None else 'NULL') + ');')
        christmas = {'en': 'Christmas', 'hi': 'क्रिसमस'}
        for selector, kind, names in (('asha', None, None), ('asha', 'away', None), ('*', 'closed', christmas), ('*', None, None)):
            self.db.sql(closure(selector, kind, names))
        for selector, kind, names, constraint in (
                ('asha', 'holiday', None, 'resource_closure_actions_public_kind'),
                ('*', 'closed', None, 'resource_closure_actions_public_names'),
                ('asha', 'away', christmas, 'resource_closure_actions_public_names'),
                ('asha', None, christmas, 'resource_closure_actions_public_names'),
                ('*', 'closed', ['Christmas'], 'resource_closure_actions_public_names'),
                ('asha', 'closed', christmas, 'resource_closure_actions_public_selector'),
                ('*', 'away', None, 'resource_closure_actions_public_selector')):
            with self.subTest(selector=selector, kind=kind, names=names):
                denied(self, closure(selector, kind, names), constraint)

    def test_the_phone_code_may_serve_my_booking_and_hinglish(self):
        def challenge(**changes):
            row = {'context_id': str(uuid4()), 'phone': '+919876543212', 'phone_digest': 'a' * 64, 'language': 'en',
                   'code_digest': 'b' * 64, 'digest_key_id': 'key1'} | changes
            columns = ','.join(row)
            values = ','.join(literal(value) for value in row.values())
            return ('INSERT INTO appointment_system.phone_code_challenges(id,' + columns + ",expires_at,turnstile_at) VALUES("
                    'gen_random_uuid(),' + values + ",clock_timestamp()+interval '10 minutes',clock_timestamp());")
        for changes in ({}, {'language': 'hi-Latn'}, {'purpose': 'booking_lookup'}, {'purpose': 'booking_lookup', 'channel': 'email'},
                        {'purpose': 'booking_lookup', 'channel': 'sms', 'language': 'hi'}):
            with self.subTest(changes=changes):
                self.db.sql(challenge(**changes))
        self.assertEqual(self.db.scalar("SELECT string_agg(DISTINCT channel,',') FROM appointment_system.phone_code_challenges "
                                        "WHERE purpose='direct_booking';"), 'sms')
        for changes, constraint in (({'channel': 'email'}, 'phone_code_challenges_channel'),
                                    ({'purpose': 'booking_lookup', 'channel': 'whatsapp'}, 'phone_code_challenges_channel_check'),
                                    ({'purpose': 'sign_in'}, 'phone_code_challenges_purpose_check'),
                                    ({'language': 'hi-latn'}, 'phone_code_challenges_language_check')):
            with self.subTest(changes=changes):
                denied(self, challenge(**changes), constraint)
        grant = ('INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,purpose,expires_at) VALUES('
                 "{},gen_random_uuid(),gen_random_uuid(),'+919876543212',{},clock_timestamp()+interval '30 minutes');")
        self.db.sql(grant.format(literal('c' * 64), "'booking_lookup'"))
        denied(self, grant.format(literal('d' * 64), "'sign_in'"), 'phone_code_grants_purpose_check')
        self.db.sql('TRUNCATE appointment_system.phone_code_grants;DELETE FROM appointment_system.phone_code_challenges;')

    def test_the_lookup_code_and_the_reminder_email_have_their_rows(self):
        def job(**changes):
            row = {'id': str(uuid4()), 'subject': 'code', 'revision': 1, 'event_key': 'challenge:' + str(uuid4()) + ':1',
                   'kind': 'lookupCode', 'recipient': 'visitor', 'channel': 'sms', 'lane': 'verification_sms', 'language': 'hi-Latn',
                   'message_state': '-', 'state': 'not_sent', 'not_sent_reason': 'channel_off', 'redirected': False,
                   'attempts': 0} | changes
            return ('INSERT INTO appointment_system.message_jobs SELECT (jsonb_populate_record(NULL::appointment_system.message_jobs,' +
                    literal(row) + "::jsonb||jsonb_build_object('created_at',clock_timestamp()))).*;")
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.message_jobs;')
        for changes in ({}, {'channel': 'email'}, {'kind': 'code', 'language': 'en'}):
            with self.subTest(changes=changes):
                self.db.sql(job(**changes))
        for changes, constraint in (({'channel': 'whatsapp'}, 'message_jobs_code_lane'), ({'lane': 'messages'}, 'message_jobs_code_lane'),
                                    ({'recipient': 'her'}, 'message_jobs_code_lane'), ({'event_key': 'phone:1'}, 'message_jobs_code_lane'),
                                    ({'kind': 'code', 'channel': 'email'}, 'message_jobs_code_lane'),
                                    ({'subject': 'booking', 'booking_id': str(uuid4()), 'lane': 'messages', 'kind': 'lookupCode',
                                      'channel': 'email', 'event_key': ''}, 'message_jobs_team_by_email'),
                                    ({'language': 'ta'}, 'message_jobs_language_check')):
            with self.subTest(changes=changes):
                denied(self, job(**changes), constraint)
        booking = self.held()
        delivery = ('INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,event_key) '
                    'VALUES(gen_random_uuid(),' + literal(booking) + ",'booking_reminder',{},1,{});")
        self.db.sql(delivery.format("'customer'", "''"))
        for role, event in (("'client'", "''"), ("'customer'", "'reminder:1'")):
            denied(self, delivery.format(role, event), 'delivery_jobs_destination_check')
        self.db.sql('DELETE FROM appointment_system.delivery_jobs WHERE booking_id=' + literal(booking) + ';')


class ReceiptSeries(facts.Facts):
    """S-1 (RD-90): one series per receipt prefix and financial year, whoever's booking it is."""

    def test_two_people_with_one_seller_share_one_series_and_another_prefix_has_its_own(self):
        self.use(base() | {'providers': [provider(), bina()]})
        self.fill('bina', booking_profile())
        first = self.held()
        year = self.year()
        terms = self.snapshot(first)
        hers = self.copy(first, resource_id='bina', service_snapshot=terms | {'resource_id': 'bina'})
        other = self.copy(first, service_snapshot=terms | {'seller': dict(terms['seller'], receipt_prefix='ME')})
        for booking in (first, hers, other):
            self.confirm(booking)
        self.assertEqual([self.row(item)['receipt'] for item in (first, hers, other)],
                         ['AS/' + year + '/0001', 'AS/' + year + '/0002', 'ME/' + year + '/0001'])
        self.assertEqual(self.db.value("SELECT jsonb_object_agg(receipt_prefix||' '||financial_year,last_number) FROM "
                                       'appointment_system.receipt_counters;'), {'AS ' + year: 2, 'ME ' + year: 1})
        # One number per website: the same receipt number twice is refused whoever's booking it is.
        result = self.db.sql('\\set VERBOSITY verbose\nSET session_replication_role=replica;UPDATE appointment_system.bookings SET '
                             'receipt_number=' + literal('AS/' + year + '/0001') + ' WHERE id=' + literal(other) + ';', check=False)
        self.assertIn('bookings_receipt_number_key', result.stderr)
        denied(self, "INSERT INTO appointment_system.receipt_counters VALUES('asha'," + literal(year) + ',1);',
               'receipt_counters_receipt_prefix_check')
        self.assertEqual(definition(self, 'receipt_counters_pkey'), 'PRIMARY KEY (receipt_prefix, financial_year)')


class CounterStep(BookingV3Fixture):
    """076's receipt counter and gap step, run from the migration's own text over rows put back in the 075 shape, inside
    one transaction that is rolled back."""

    BACK = ("ALTER TABLE appointment_system.receipt_counters DROP CONSTRAINT receipt_counters_pkey,"
            "DROP CONSTRAINT receipt_counters_receipt_prefix_check;"
            "ALTER TABLE appointment_system.receipt_counters RENAME COLUMN receipt_prefix TO provider_id;"
            "ALTER TABLE appointment_system.receipt_counters ADD CONSTRAINT receipt_counters_provider_id_check "
            "CHECK (provider_id ~ '^[a-z0-9][a-z0-9-]{0,79}$'),ADD CONSTRAINT receipt_counters_pkey PRIMARY KEY (provider_id,financial_year);"
            "ALTER TABLE appointment_system.receipt_number_gaps DROP CONSTRAINT receipt_number_gaps_pkey,"
            "DROP CONSTRAINT receipt_number_gaps_receipt_prefix_check;"
            "ALTER TABLE appointment_system.receipt_number_gaps RENAME COLUMN receipt_prefix TO provider_id;"
            "ALTER TABLE appointment_system.receipt_number_gaps ADD CONSTRAINT receipt_number_gaps_pkey "
            "PRIMARY KEY (restore_operation,provider_id,financial_year);")

    def step(self):
        text = MIGRATION.read_text()
        start, end = text.index('-- 2. receipt_counters'), text.index('-- 3. provider_payment_accounts')
        return 'SET LOCAL ROLE appointment_system_owner;' + text[start:end] + 'RESET ROLE;'

    def run_step(self, arranged, answer):
        return self.db.sql('\\set VERBOSITY verbose\nBEGIN;DELETE FROM appointment_system.receipt_counters;'
                           'DELETE FROM appointment_system.receipt_number_gaps;' + self.BACK + arranged + self.step() + answer +
                           'ROLLBACK;', check=False)

    def test_counters_from_the_stored_numbers_and_the_earlier_counters_and_gaps_by_prefix(self):
        self.use(base() | {'providers': [provider(), bina(), provider('meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'},
                                                                         seller=seller(receipt_prefix='ME'))]})
        booking = self.reserve(self.draft())['booking_id']
        operation, later = str(uuid4()), str(uuid4())
        arranged = ('SET LOCAL session_replication_role=replica;'
                    "UPDATE appointment_system.bookings SET state='confirmed',receipt_number='AS/25-26/0007' WHERE id=" + literal(booking) + ';'
                    "INSERT INTO appointment_system.receipt_counters VALUES('asha','25-26',5),('bina','25-26',9),('meera','25-26',3),"
                    "('meera','26-27',140);"
                    'INSERT INTO appointment_system.receipt_number_gaps(restore_operation,provider_id,financial_year,from_number,'
                    'to_number,recorded_at) VALUES(' + literal(operation) + ",'asha','25-26',6,105,clock_timestamp()),(" +
                    literal(operation) + ",'bina','25-26',10,109,clock_timestamp()),(" + literal(later) +
                    ",'meera','26-27',41,140,clock_timestamp());SET LOCAL session_replication_role=origin;")
        answer = ("SELECT jsonb_build_object('counters',(SELECT jsonb_object_agg(receipt_prefix||' '||financial_year,last_number) FROM "
                  "appointment_system.receipt_counters),'gaps',(SELECT jsonb_agg(jsonb_build_array(receipt_prefix,financial_year,"
                  "from_number,to_number) ORDER BY receipt_prefix) FROM appointment_system.receipt_number_gaps));")
        result = self.run_step(arranged, answer)
        self.assertEqual(result.returncode, 0, result.stderr[-800:])
        found = json.loads(next(line for line in result.stdout.splitlines() if line.startswith('{')))
        # AS: the stored /0007 is above both earlier counters (5, 9); ME: the earlier counters, in both years.
        self.assertEqual(found['counters'], {'AS 25-26': 9, 'ME 25-26': 3, 'ME 26-27': 140})
        self.assertEqual(found['gaps'], [['AS', '25-26', 6, 109], ['ME', '26-27', 41, 140]])

    def test_a_gap_whose_person_the_settings_do_not_list_stops_the_step(self):
        arranged = ('INSERT INTO appointment_system.receipt_number_gaps(restore_operation,provider_id,financial_year,from_number,'
                    "to_number,recorded_at) VALUES(gen_random_uuid(),'nobody','25-26',1,100,clock_timestamp());")
        result = self.run_step(arranged, '')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('null value in column "receipt_prefix" of relation "receipt_number_gaps" violates not-null constraint',
                      result.stderr)


class Barrier(PrivacyFixture):
    """S-2: the restore barrier raises one counter per receipt prefix and records its gap per prefix."""

    def test_two_prefixes_two_counters_raised_and_two_gaps(self):
        self.use(base() | {'providers': [provider(), bina(), provider('meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'},
                                                                         seller=seller(receipt_prefix='ME'))]})
        fy = self.db.scalar('SELECT appointment_system.receipt_financial_year(clock_timestamp());')
        self.db.sql('DELETE FROM appointment_system.receipt_counters;INSERT INTO appointment_system.receipt_counters VALUES(' +
                    "'AS'," + literal(fy) + ",12),('QZ'," + literal(fy) + ",999950),('QX'," + literal(fy) + ',999999);')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.receipt_counters;DELETE FROM appointment_system.receipt_number_gaps;')
        operation, _ = self.restore()
        after = self.db.value("SELECT jsonb_object_agg(receipt_prefix,last_number) FROM appointment_system.receipt_counters WHERE "
                              'financial_year=' + literal(fy) + ';')
        # AS (Asha and Bina, one seller) and ME get a counter each; a prefix no one names today (QZ) is raised too, to the
        # bound; one already at the bound (QX) is left.
        self.assertEqual(after, {'AS': 112, 'ME': 100, 'QZ': 999999, 'QX': 999999})
        gaps = self.db.value('SELECT jsonb_agg(jsonb_build_array(receipt_prefix,from_number,to_number) ORDER BY receipt_prefix) FROM '
                             'appointment_system.receipt_number_gaps WHERE restore_operation=' + literal(operation) + ';')
        self.assertEqual(gaps, [['AS', 13, 112], ['ME', 1, 100], ['QZ', 999951, 999999]])


class RestoreInvariants(PrivacyFixture):
    """Section 3.6: the backup's invariants read receipt counters by prefix and accept the website's account."""

    def counted(self, *names):
        answer = self.db.value(INVARIANTS)
        return tuple(int(answer[name]) for name in names)

    def test_receipts_by_prefix_and_orders_on_the_website_s_account(self):
        booking = self.booking()
        receipt = self.db.scalar('SELECT receipt_number FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        prefix, year, number = receipt.split('/')
        names = ('receipt_number_out_of_sequence', 'payment_order_not_hers')
        self.assertEqual(self.counted(*names), (0, 0))
        account = " WHERE provider_id='asha' AND merchant_id='SyntheticMerchant'"
        self.arrange('UPDATE appointment_system.provider_payment_accounts SET provider_id=NULL' + account)
        self.assertEqual(self.counted(*names), (0, 0))  # her order on the website's account is hers
        self.use(base() | {'providers': [provider(), bina()]})
        self.arrange("UPDATE appointment_system.provider_payment_accounts SET provider_id='bina' WHERE holder='*'")
        self.assertEqual(self.counted(*names), (0, 1))  # on another person's account it is not
        self.arrange("UPDATE appointment_system.provider_payment_accounts SET provider_id='asha' WHERE provider_id='bina'")
        counter = ' WHERE receipt_prefix=' + literal(prefix) + ' AND financial_year=' + literal(year)
        self.arrange('UPDATE appointment_system.receipt_counters SET last_number=' + str(int(number) - 1) + counter)
        self.assertEqual(self.counted(*names), (1, 0))
        self.arrange('UPDATE appointment_system.receipt_counters SET last_number=' + number + counter)
        self.assertEqual(self.counted(*names), (0, 0))
        self.arrange("UPDATE appointment_system.receipt_counters SET receipt_prefix='QZ'" + counter)
        self.assertEqual(self.counted(*names), (1, 0))  # a number with no counter of its own prefix
        self.arrange("UPDATE appointment_system.receipt_counters SET receipt_prefix=" + literal(prefix) +
                     " WHERE receipt_prefix='QZ' AND financial_year=" + literal(year))
        self.assertEqual(self.counted(*names), (0, 0))
