"""Tests owed by the booking panel session (BP A4, C1-C3, C4's format 3 half, C5-C7, E1, E2, E4; chunk 03, lane T2):
migrations 056 and 057 at their running definitions, on a real database.

C1 the range: each date's answer is the day answer for that date (open, off, full, passed, taken starts, before today,
across and past her window, per-question pricing); `p_days` 0, 1, her window, window + 1, NULL; her own `horizon_days`
over the site's. C2 the big switch off (P0444) and a settings save in flight waited for (format 3; the other versions'
gate is V's, with 073). C3 grants, `jit = off`, definer and search path; one range of 21 days with five astrologers
within its bound. C4 the receipt's four keys on format 3 (the versions 1/2 byte-identity is V's). C5 the lookup's rows
carry `service_id` on format 3 only. C6 the message channels' truth table, `channels` within `message_channels`, and
what moves the read (A4: the read's `site` gains them; 056 refreshes the read last). C7 056's catalogue. E1 057's
`initialize_provider_profiles` (every refusal, the writes, the change record, the refresh only when filling, the lock
order), E2 no application login runs it, E4 the read's facts after it. All invented.
"""
import itertools
import re
import time
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from tools.checks.sql_target import literal
from .owed_outbox import OutboxFixture
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import WEB, booking_profile
from .test_sql_owed_p3_direct_checkout import DirectFixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
FOUR = {'service_id', 'paid_at', 'payment_reference', 'cancelled_at'}
LOGINS = ('appointment_system_web_access', 'appointment_system_staff_access', 'appointment_system_worker_access',
          'appointment_system_backup_access', 'appointment_system_maintenance_access', 'appointment_system_public_read_access')


def source(number):
    return next(MIGRATIONS.glob(number + '_*.sql')).read_text(encoding='utf-8')


class PanelFixture(DirectFixture):
    def range(self, service='asha-first', start=None, days=7, questions=1, role=WEB):
        start = 'NULL::date' if start is False else literal(str(start or self.local_day(0))) + '::date'
        return self.db.value('SELECT appointment_system.available_times_range(' + literal(service) + ',' + start + ',' +
                             ('NULL::integer' if days is None else str(days)) + ',' + str(questions) + ');', role=role)

    def one_day(self, when, service='asha-first', questions=1):
        return self.available(service, when, questions)


class Range(PanelFixture):
    """C1, C2."""

    def test_each_date_is_the_day_answer_for_that_date(self):
        for entry in self.document['services']:
            if entry['id'] == 'asha-first':
                entry['pricing'] = {'kind': 'per_question', 'amount_paise': 60000, 'maximum_questions': 3}
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        paid = self.paid(start=self.at('10:00', self.local_day(2)))
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id=' + literal(paid['booking']) + ';'),
                         'confirmed')
        today = date.fromisoformat(str(self.local_day(0)))
        for questions in (1, 2):
            answer = self.range(start=today - timedelta(days=2), days=12, questions=questions)
            self.assertEqual([item['date'] for item in answer['days']], [str(today + timedelta(days=n)) for n in range(-2, 10)])
            states = set()
            for item in answer['days']:
                with self.subTest(questions=questions, date=item['date']):
                    single = self.one_day(item['date'], questions=questions)
                    self.assertEqual((item['day'], item['slots'], item['taken']), (single['day'], single['slots'], single['taken']))
                    self.assertEqual((answer['service'], answer['promise']), (single['service'], single['promise']))
                    states.add(item['day'])
            self.assertEqual(answer['days'][0]['day'], 'off')
            self.assertEqual((answer['days'][0]['slots'], answer['days'][0]['taken']), ([], []))
            self.assertIn('open', states)
            taken = answer['days'][4]['taken']
            self.assertEqual(self.db.scalar('SELECT EXISTS(SELECT 1 FROM jsonb_array_elements_text(' + literal(taken) + '::jsonb) t WHERE '
                                            't::timestamptz=starts_at) FROM appointment_system.bookings WHERE id=' +
                                            literal(paid['booking']) + ';'), 't')
        self.assertEqual([self.range(questions=n)['service']['amount_paise'] for n in (1, 2, 3)], [60000, 120000, 180000])
        self.assertEqual(self.range(questions=4), {'code': 'service_unavailable'})

    def test_a_full_and_a_passed_day(self):
        # Her day made of one start, which is taken: full. Today's starts already behind the notice: passed or off.
        today = date.fromisoformat(str(self.local_day(0)))
        answer = self.range(start=today, days=1)
        self.assertIn(answer['days'][0]['day'], ('passed', 'open', 'off', 'full'))
        self.assertEqual(answer['days'][0]['day'], self.one_day(today)['day'])
        self.change_hours_to_one_start()
        when = today + timedelta(days=3)
        single = self.one_day(when)
        self.assertEqual(len(single['slots']), 1, single)
        self.paid(start=single['slots'][0]['starts_at'])
        item = self.range(start=when, days=1)['days'][0]
        self.assertEqual((item['day'], item['slots'], len(item['taken'])), ('full', [], 1))

    def change_hours_to_one_start(self):
        profile = booking_profile()
        profile['hours'] = [dict(entry, start='10:00', end='10:45', extra_starts=[]) for entry in profile['hours']]
        self.fill('asha', profile)

    def test_the_window_bounds(self):
        horizon = self.db.scalar("SELECT appointment_system.provider_timing(appointment_system.current_business(),'asha')->>'horizon_days';")
        horizon = int(horizon)
        today = date.fromisoformat(str(self.local_day(0)))
        for days in (0, horizon + 1, None, -1):
            with self.subTest(days=days):
                self.assertEqual(self.range(days=days), {'code': 'service_unavailable'})
        self.assertEqual(self.range(start=False), {'code': 'service_unavailable'})
        self.assertEqual(len(self.range(days=1)['days']), 1)
        whole = self.range(days=horizon)
        self.assertEqual(len(whole['days']), horizon)
        # Across the window's end and wholly past it: off, nothing listed.
        across = self.range(start=today + timedelta(days=horizon - 1), days=3)['days']
        self.assertEqual([item['day'] for item in across[1:]], ['off', 'off'])
        self.assertTrue(all(item['slots'] == [] and item['taken'] == [] for item in across[1:]))
        past = self.range(start=today + timedelta(days=horizon + 30), days=2)['days']
        self.assertEqual([item['day'] for item in past], ['off', 'off'])
        # Her own horizon overrides the site's.
        for entry in self.document['providers']:
            if entry['id'] == 'asha':
                entry['timing'] = dict(entry.get('timing') or {}, horizon_days=5)
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        self.assertEqual(self.range(days=6), {'code': 'service_unavailable'})
        self.assertEqual(len(self.range(days=5)['days']), 5)
        for questions in (0, 11):
            self.assertEqual(self.range(questions=questions), {'code': 'service_unavailable'})
        self.assertEqual(self.range(service='nobody-first'), {'code': 'service_unavailable'})

    def test_the_big_switch_and_a_save_in_flight(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.control_product_state SET enabled=true;')
        statement = ("SELECT appointment_system.available_times_range('asha-first'," + literal(str(self.local_day(1))) +
                     '::date,3,1);')
        self.refused('P0444', 'booking disabled', statement, role=WEB)
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=true;')
        for lock in ('SELECT pg_advisory_xact_lock(83124,5);', 'SELECT pg_advisory_xact_lock(83124,4);',
                     'SELECT 1 FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;'):
            with self.subTest(lock=lock):
                thread = self.held(lock, role='postgres', seconds=2)
                started = time.monotonic()
                answer = self.db.value(statement, role=WEB)
                waited = time.monotonic() - started
                thread.join()
                self.assertEqual(len(answer['days']), 3)
                self.assertGreater(waited, 1.0)


class Catalogue(PanelFixture):
    """C3, C7."""

    def attributes(self, name):
        return self.db.value("SELECT jsonb_agg(jsonb_build_object('owner',pg_get_userbyid(proowner),'definer',prosecdef,'volatility',"
                             "provolatile,'config',proconfig,'acl',proacl::text[])) FROM pg_proc WHERE "
                             "pronamespace='appointment_system'::regnamespace AND proname=" + literal(name) + ';')

    def runs(self, login, name):
        return self.db.scalar("SELECT bool_or(has_function_privilege(" + literal(login) + ",p.oid,'EXECUTE')) FROM pg_proc p WHERE "
                              "pronamespace='appointment_system'::regnamespace AND proname=" + literal(name) + ';')

    def test_grants_jit_definer_and_search_path(self):
        expected = {'available_times_range': {'appointment_system_web_access'}, 'entry_available_times_range_v3': set(),
                    'public_read_message_channels': set()}
        for name, logins in expected.items():
            for login in LOGINS:
                with self.subTest(function=name, login=login):
                    self.assertEqual(self.runs(login, name), 't' if login in logins else 'f')
            with self.subTest(function=name, login='PUBLIC'):
                self.assertEqual(self.runs('public', name), 'f')
        entry, dispatcher = self.attributes('entry_available_times_range_v3')[0], self.attributes('available_times_range')[0]
        self.assertEqual((entry['owner'], entry['definer'], entry['volatility']), ('appointment_system_owner', True, 'v'))
        self.assertEqual(sorted(entry['config']), ['jit=off', 'search_path=pg_catalog, appointment_system, pg_temp'])
        self.assertEqual((dispatcher['owner'], dispatcher['definer'], dispatcher['config']),
                         ('appointment_system_owner', True, ['search_path=pg_catalog, appointment_system, pg_temp']))
        channels = self.attributes('public_read_message_channels')[0]
        self.assertEqual((channels['definer'], channels['volatility'], channels['config']),
                         (False, 'i', ['search_path=pg_catalog, appointment_system, pg_temp']))

    def test_one_range_of_21_days_with_five_astrologers_stays_within_its_bound(self):
        for identifier in ('bina', 'chhaya', 'diya', 'esha'):
            self.add_provider(identifier)
        self.assertEqual(len(self.document['providers']), 5)
        self.range(days=21)
        elapsed = float(self.db.scalar("SELECT extract(epoch FROM clock_timestamp()-started) FROM (SELECT clock_timestamp() AS started,"
                                       "appointment_system.entry_available_times_range_v3('asha-first'," +
                                       literal(str(self.local_day(0))) + "::date,21,1) AS answer) timed;"))
        self.assertLess(elapsed, 1.0)
        plan = self.db.scalar("SELECT count(*) FROM regexp_matches(pg_get_functiondef('appointment_system.entry_available_times_range_v3"
                              "(text,date,integer,integer)'::regprocedure),'provider_day_starts','g');")
        self.assertEqual(plan, '1')

    def test_056_s_catalogue(self):
        text = source('056')
        made = re.findall(r'CREATE (OR REPLACE )?FUNCTION appointment_system\.([a-z0-9_]+)\(', text)
        self.assertEqual(sorted((bool(replace), name) for replace, name in made),
                         [(False, 'available_times_range'), (False, 'entry_available_times_range_v3'),
                          (False, 'public_read_message_channels'), (True, 'booking_details'), (True, 'booking_receipt_facts'),
                          (True, 'public_read_body')])
        self.assertNotRegex(text, r'DROP FUNCTION')
        # Each re-made function keeps its predecessor's header: language, volatility, definer and settings.
        for name, before in (('booking_details', '052'), ('booking_receipt_facts', '052'), ('public_read_body', '053')):
            with self.subTest(function=name):
                self.assertEqual(self.header(source('056'), name), self.header(source(before), name, last=True))
        # The refresh comes after the read's body is re-made, at the end.
        self.assertGreater(text.rindex('SELECT appointment_system.refresh_public_read();'),
                           text.index('FUNCTION appointment_system.public_read_body('))

    @staticmethod
    def header(text, name, last=False):
        """The attributes between a definition's RETURNS and its body."""
        starts = [match.start() for match in re.finditer(r'FUNCTION appointment_system\.' + name + r'\(', text)]
        start = starts[-1] if last else starts[0]
        head = text[start:re.compile(r'AS \$[a-z_]*\$').search(text, start).start()]
        head = re.sub(r'\s+', ' ', head[head.index(' RETURNS '):])
        return sorted(set(re.findall(r'SECURITY DEFINER|STABLE|IMMUTABLE|VOLATILE|LANGUAGE [a-z]+|SET [a-z_]+', head)))

    def test_056_s_receipts_gain_exactly_the_four_keys(self):
        booking = self.paid(start=self.at('10:00', self.local_day(2)))['booking']
        copies = ''
        for number, alias in (('052', 'before_056'), ('056', 'at_056')):
            text = source(number)
            start = text.index('CREATE OR REPLACE FUNCTION appointment_system.booking_receipt_facts(')
            end = text.index('$$;', text.index('AS $$', start)) + 3
            copies += text[start:end].replace('appointment_system.booking_receipt_facts(', 'pg_temp.' + alias + '(', 1) + '\n'
        answer = self.db.value(copies + "SELECT jsonb_build_object('old',pg_temp.before_056(b,clock_timestamp()),'new',"
                               'pg_temp.at_056(b,clock_timestamp())) FROM appointment_system.bookings b WHERE id=' + literal(booking) + ';')
        self.assertEqual(set(answer['new']) - set(answer['old']), FOUR)
        self.assertEqual({key: value for key, value in answer['new'].items() if key not in FOUR}, answer['old'])


class Receipts(PanelFixture):
    """C4's format 3 half and C5."""

    def facts(self, booking):
        return self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                             'WHERE id=' + literal(booking) + ';')

    def test_the_four_keys(self):
        booking = self.paid(order='order_four', payment='pay_four', start=self.at('10:00', self.local_day(2)))['booking']
        facts = self.facts(booking)
        accepted = self.db.value("SELECT jsonb_build_object('observed_at',o.observed_at,'payment_id',a.payment_id) FROM "
                                 'appointment_system.accepted_payments a JOIN appointment_system.payment_observations o ON '
                                 'o.id=a.observation_id WHERE a.booking_id=' + literal(booking) + ';')
        self.assertEqual((facts['service_id'], facts['payment_reference'], facts['cancelled_at']),
                         ('asha-first', accepted['payment_id'], None))
        self.assertEqual(self.db.scalar('SELECT ' + literal(facts['paid_at']) + '::timestamptz=' + literal(accepted['observed_at']) +
                                        '::timestamptz;'), 't')
        self.assertEqual(self.cancel(self.booked_claim(booking))['code'], 'cancelled')
        after = self.facts(booking)
        self.assertEqual(self.db.scalar('SELECT ' + literal(after['cancelled_at']) + '::timestamptz=cancelled_at FROM '
                                        'appointment_system.bookings WHERE id=' + literal(booking) + ';'), 't')
        # While unpaid: a held booking has the service and nothing else.
        held = self.reserve(self.draft(start=self.at('11:00', self.local_day(3))))['booking_id']
        self.assertEqual({key: self.facts(held)[key] for key in FOUR},
                         {'service_id': 'asha-first', 'paid_at': None, 'payment_reference': None, 'cancelled_at': None})
        # A direct booking: no payment facts.
        self.go_direct('asha')
        direct = self.booked(4)['booking']
        self.assertEqual({key: self.facts(direct)[key] for key in FOUR},
                         {'service_id': 'asha-first', 'paid_at': None, 'payment_reference': None, 'cancelled_at': None})
        # Before format 3: none of the four.
        old = self.place_booking('asha')
        self.assertEqual(FOUR & set(self.facts(old)), set())

    def booked_claim(self, booking):
        return {'booking': booking, 'claim': self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id=' +
                                                             literal(booking) + ' AND released_at IS NULL;')}

    def test_the_lookup_s_rows_carry_the_service_on_format_3_only(self):
        booking = self.paid(start=self.at('10:00', self.local_day(2)))['booking']
        old = self.place_booking('asha')
        self.db.sql("UPDATE appointment_system.bookings SET full_name='Synthetic Visitor',phone='+919876543212' WHERE id=" + literal(old) + ';')
        epoch = literal(self.db.scalar('SELECT activation_epoch FROM appointment_system.control_product_state;'))
        listed = self.db.value("SELECT appointment_system.booking_details('Synthetic Visitor','+919876543212'," + epoch +
                               ',NULL,NULL,NULL,NULL,NULL);', role=WEB)['items']
        rows = {item['request_id']: item for item in listed}
        mine = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        self.assertEqual(rows[mine]['service_id'], 'asha-first')
        theirs = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(old) + ';')
        if theirs in rows:
            self.assertNotIn('service_id', rows[theirs])


class Channels(OutboxFixture, PanelFixture, PublicReadFixture):
    """C6 and A4."""

    def test_the_truth_table(self):
        spec = self.db.value('SELECT appointment_system.current_business();')
        kinds = ('booking_confirmation', 'enquiry_received', 'booking_cancelled')
        for kind in kinds:
            for bits in itertools.product((True, False), repeat=6):
                document = dict(spec)
                document['messages'] = dict(spec['messages'], channels={'whatsapp': bits[0], 'sms': bits[1], 'email': bits[2]},
                                            grid=dict(spec['messages']['grid'], **{kind: {'whatsapp': bits[3], 'sms': bits[4],
                                                                                          'email': bits[5]}}))
                expected = [name for name, on in (('whatsapp', bits[0] and bits[3]), ('sms', bits[1] and bits[4]),
                                                  ('email', bits[2] and bits[5])) if on]
                with self.subTest(kind=kind, bits=bits):
                    self.assertEqual(self.db.value('SELECT appointment_system.public_read_message_channels(' + literal(document) +
                                                   '::jsonb,' + literal(kind) + ');'), expected)
        self.assertEqual(self.db.value("SELECT appointment_system.public_read_message_channels('{}'::jsonb,'booking_confirmation');"), [])

    def test_the_read_carries_them_within_and_moves_with_the_switches_only(self):
        self.everything()
        read = self.answer()
        self.assertEqual(set(read['site']['message_channels']), set(read['site']['channels']))
        for kind, listed in read['site']['channels'].items():
            with self.subTest(kind=kind):
                self.assertLessEqual(set(listed), set(read['site']['message_channels'][kind]))
        # A connection moves `channels`, never `message_channels`.
        self.db.sql("DELETE FROM appointment_system.message_connections WHERE channel='sms';SELECT appointment_system.refresh_public_read();")
        disconnected = self.answer()
        self.assertEqual(disconnected['site']['message_channels'], read['site']['message_channels'])
        # A switch save moves both and the revision.
        self.document['messages']['channels']['whatsapp'] = not self.document['messages']['channels']['whatsapp']
        self.use(self.document)
        switched = self.answer()
        self.assertNotEqual(switched['site']['message_channels'], disconnected['site']['message_channels'])
        self.assertNotEqual(switched['revision'], disconnected['revision'])


class InitialProfiles(PanelFixture):
    """E1, E2, E4: her rows at the first installation (owner only, as set-up runs it)."""

    def setUp(self):
        super().setUp()
        self.add_provider('bina', profile=False)
        self.no_accounts()
        self.db.sql("DELETE FROM appointment_system.provider_profile_actions WHERE provider_id IN ('asha','bina');"
                    "DELETE FROM appointment_system.provider_profiles WHERE provider_id IN ('asha','bina');"
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('asha','installation'),"
                    "('bina','installation');")

    def rows(self):
        rows = {identifier: booking_profile() for identifier in ('asha', 'bina')}
        contact = rows['asha']['contact']
        contact['phone'] = dict(contact['phone'], shown=True, second='+919876543215')
        return rows

    def initialize(self, profiles, role='postgres'):
        return self.db.value('SELECT appointment_system.initialize_provider_profiles(' + literal(profiles) + '::jsonb);', role=role)

    def statement(self, profiles):
        return 'SELECT appointment_system.initialize_provider_profiles(' + literal(profiles) + '::jsonb);'

    def saved(self, identifier):
        return self.db.value('SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id=' + literal(identifier) + ';')

    def test_every_refusal_writes_nothing(self):
        before = (self.saved('asha'), self.saved('bina'))
        profiles = self.rows()
        broken = dict(profiles, asha=dict(profiles['asha'], answering_phone='yes'))
        for name, value, code, message in (
                ('a list', [], 'P0422', 'invalid provider profile'), ('a string', '"x"', 'P0422', 'invalid provider profile'),
                ('a missing key', {'asha': profiles['asha']}, 'P0422', 'invalid provider profile'),
                ('an unknown key', dict(profiles, carol=profiles['asha']), 'P0422', 'invalid provider profile'),
                ('an invalid row', broken, 'P0422', 'invalid provider profile')):
            with self.subTest(case=name):
                self.refused(code, message, self.statement(value), role='postgres')
        for login in (WEB, 'abs_company'):
            with self.subTest(login=login):
                result = self.db.sql(self.statement(profiles), role=login, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('permission denied', result.stderr)
        # A registered login given owner membership by mistake is still refused by the function itself.
        self.db.sql('GRANT appointment_system_owner TO ' + WEB + ';')
        self.addCleanup(self.db.sql, 'REVOKE appointment_system_owner FROM ' + WEB + ';')
        self.refused('42501', 'owner setup required', self.statement(profiles), role=WEB)
        self.db.sql('REVOKE appointment_system_owner FROM ' + WEB + ';')
        # A row saved with other content refuses them all.
        self.db.sql("UPDATE appointment_system.provider_profiles SET revision=2,updated_by='company' WHERE provider_id='bina';")
        self.refused('P0409', 'provider profile changed', self.statement(profiles), role='postgres')
        self.assertEqual(self.saved('asha'), before[0])
        # Settings before format 3.
        self.db.sql("UPDATE appointment_system.provider_profiles SET revision=1,updated_by='installation' WHERE provider_id='bina';")
        version = self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')
        older = self.db.scalar("SELECT version FROM appointment_system.booking_policies WHERE specification->'version'<>'3'::jsonb "
                               'ORDER BY version LIMIT 1;')
        if older:
            self.db.sql('UPDATE appointment_system.intake_settings SET policy_version=' + literal(older) + ';')
            self.addCleanup(self.db.sql, 'UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ';')
            self.refused('P0422', 'settings version not supported here', self.statement(profiles), role='postgres')
            self.db.sql('UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ';')

    def test_the_writes_the_record_and_the_refresh(self):
        profiles = self.rows()
        revision = self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')
        self.assertEqual(self.initialize(profiles), {'status': 'initialized', 'providers': 2})
        for identifier in ('asha', 'bina'):
            row = self.saved(identifier)
            self.assertEqual((row['revision'], row['hours'], row['contact_hours'], row['contact'], row['answering_phone']),
                             (2, profiles[identifier]['hours'], profiles[identifier]['contact_hours'], profiles[identifier]['contact'],
                              profiles[identifier]['answering_phone']))
            self.assertRegex(row['updated_by'], r'^setup:[0-9a-f]{64}$')
            action = self.db.value('SELECT to_jsonb(a) FROM appointment_system.provider_profile_actions a WHERE provider_id=' +
                                   literal(identifier) + ';')
            self.assertEqual((action['expected_revision'], action['revision'], action['reason'], action['after'], action['actor']),
                             (1, 2, 'initial set-up', profiles[identifier], row['updated_by']))
        self.assertNotEqual(self.db.scalar('SELECT revision FROM appointment_system.public_read_state;'), revision)
        # Again: existing, nothing written, the read not refreshed.
        revision = self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')
        changed = self.db.scalar('SELECT changed_at FROM appointment_system.public_read_state;')
        self.assertEqual(self.initialize(profiles), {'status': 'existing', 'providers': 2})
        self.assertEqual(self.db.scalar('SELECT changed_at FROM appointment_system.public_read_state;'), changed)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profile_actions;'), '2')
        # A later company save continues from revision 2 (E1: 2 -> 3).
        self.assertEqual(self.saved('asha')['revision'], 2)
        # E4: the read shows her hours in their order and only her shown lines.
        read = self.db.value('SELECT appointment_system.public_read_document();')
        asha = next(item for item in read['providers'] if item['id'] == 'asha')
        self.assertEqual(asha['hours'], [{key: entry[key] for key in ('weekday', 'start', 'end')} for entry in profiles['asha']['hours']])
        contact = profiles['asha']['contact']
        self.assertEqual({key: asha['contact'][key] for key in ('whatsapp', 'phone', 'phone_2', 'email')},
                         {'whatsapp': contact['whatsapp']['value'], 'phone': contact['phone']['value'],
                          'phone_2': contact['phone']['second'], 'email': None})
        self.assertEqual(asha['answering_phone'], profiles['asha']['answering_phone'])

    def test_an_identical_never_saved_row_and_a_partly_saved_set(self):
        profiles = self.rows()
        self.fill('asha', profiles['asha'])
        self.db.sql("UPDATE appointment_system.provider_profiles SET revision=1,updated_by='installation' WHERE provider_id='asha';")
        self.assertEqual(self.initialize(profiles)['status'], 'initialized')
        self.assertEqual((self.saved('asha')['revision'], self.saved('bina')['revision']), (1, 2))
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.provider_profile_actions WHERE provider_id='asha';"), '0')

    def test_the_lock_order(self):
        profiles = self.rows()
        for name, lock in (('settings save', 'SELECT 1 FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;'),
                           ('profile save', "SELECT 1 FROM appointment_system.provider_profiles WHERE provider_id='bina' FOR UPDATE;"),
                           ('maintenance', 'SELECT pg_advisory_xact_lock(83124,4);')):
            with self.subTest(lock=name):
                self.setUp_rows()
                thread = self.held(lock, role='postgres', seconds=2)
                started = time.monotonic()
                answer = self.initialize(profiles)
                waited = time.monotonic() - started
                thread.join()
                self.assertEqual(answer['status'], 'initialized')
                self.assertGreater(waited, 1.0)

    def setUp_rows(self):
        self.no_accounts()
        self.db.sql("DELETE FROM appointment_system.provider_profile_actions WHERE provider_id IN ('asha','bina');"
                    "DELETE FROM appointment_system.provider_profiles WHERE provider_id IN ('asha','bina');"
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES('asha','installation'),"
                    "('bina','installation');")

    def test_no_application_login_runs_it(self):
        for login in LOGINS:
            with self.subTest(login=login):
                self.assertEqual(self.db.scalar("SELECT has_function_privilege(" + literal(login) +
                                                ",'appointment_system.initialize_provider_profiles(jsonb)','EXECUTE');"), 'f')
        self.assertEqual(self.db.scalar("SELECT has_function_privilege('public','appointment_system.initialize_provider_profiles(jsonb)',"
                                        "'EXECUTE');"), 'f')
