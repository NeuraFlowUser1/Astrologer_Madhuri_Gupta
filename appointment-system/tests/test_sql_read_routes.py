"""Chunk 04 A1 in the public read (migration 077; build map 11 sections 4.1-4.3 and 4.5; decision RD-88): a person's
payment routes, the J3 rule (one route offered: today's read, byte for byte), both routes with `payments` and
per-route `promises`, the online route offered only while the account holding her payments is ready, and the route
helpers P and G call. On a real database; all invented."""
import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from appointment_system.google_oauth import RESOURCE_SCOPES

from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from tools.format3 import legacy
from tools.format3.convert import convert

from . import owed_message_pack
from .migration_checks import functions
from .settings_v3_cases import FOLDER, provider, service
from .sql_public_read import PublicReadFixture, texts
from .sql_settings_v3 import GOOGLE_CLIENT, full_profile

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
CONVERSIONS = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
TALK = {'rule': 'talk', 'hours': None}
NOTE = provider()['payment']['direct_note']
PROMISE = {'provider_id': 'asha', 'service_id': 'asha-first', 'payment': 'online', 'amount_paise': 60000, 'maximum_questions': 1,
           'pricing_kind': 'fixed', 'duration_minutes': 45, 'cancellation': TALK}
# The read's functions as they ran before 077 (each one's last definition in 001-076), copied into a schema of their own
# so the J3 rule compares today's read with 077's on the same rows.
BEFORE = ('public_read_body', 'public_read_provider', 'public_read_promise', 'public_read_bookable', 'public_read_provider_ready',
          'public_read_cancellation')
SCHEMA = 'read_before_077'
PROFILES = ("(SELECT coalesce(jsonb_object_agg(r.provider_id,jsonb_build_object('hours',r.hours,'contact_hours',r.contact_hours,"
            "'contact',r.contact,'answering_phone',r.answering_phone)),'{}'::jsonb) FROM appointment_system.provider_profiles r)")
NEW_MEMBERS = ('"payments"', '"promises"', '"away"', '"closed"', '"lookup"', '"ages"')
# The settings members the read copies into `site` since chunk 04's end (the lookup form and the age fields): J3 is about a
# website that uses none of them, so the vectors are compared without them; `LookupAndAges` checks them.
SWITCHES = ('lookup', 'ages')


def without_switches(document):
    return {key: value for key, value in document.items() if key not in SWITCHES}


def before_077():
    """CREATE statements of BEFORE in SCHEMA, from the last of 001-076 that made each, calling each other there."""
    statements = []
    for name in BEFORE:
        made = [functions(path.read_text())[name][-1] for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
                if path.name < '077' and name in functions(path.read_text())]
        text = made[-1]
        for other in BEFORE:
            text = text.replace('appointment_system.' + other + '(', SCHEMA + '.' + other + '(')
        statements.append(text + ';')
    return statements


def two_routes_possible(document):
    """A person whose settings allow both routes (A1): the read differs from today's for her on purpose."""
    return any(document.get('site', {}).get('online_payment') is True and item.get('payment', {}).get('online') is True
               and item.get('payment', {}).get('direct') is True for item in document.get('providers', []))


class Routes(PublicReadFixture):
    def both(self, **payment):
        """Asha offering both routes, her own rule a free cancellation up to a day before."""
        self.document['providers'][0]['payment'] = {'online': True, 'direct': True, 'direct_note': NOTE} | payment
        self.document['providers'][0]['cancellation'] = {'rule': 'free_until', 'hours': 24}
        self.use(self.document)

    def no_account(self, provider_id='asha'):
        self.db.sql('ALTER TABLE appointment_system.provider_payment_accounts DISABLE TRIGGER protect_provider_payment_account;'
                    'DELETE FROM appointment_system.provider_payment_accounts WHERE provider_id=' + literal(provider_id) + ';'
                    'ALTER TABLE appointment_system.provider_payment_accounts ENABLE TRIGGER protect_provider_payment_account;')

    def promise(self, route=None, provider_id='asha', service_id='asha-first'):
        if route is None:
            return self.db.value('SELECT appointment_system.booking_promise(' + literal(provider_id) + ',' + literal(service_id) + ');')
        return self.db.value('SELECT appointment_system.booking_promise_route(' + literal(provider_id) + ',' + literal(service_id) + ',' +
                             (literal(route) if route is not False else 'NULL') + ');')

    def routes(self, entry, spec=None):
        return self.db.value('SELECT to_jsonb(appointment_system.public_read_routes(' + literal(spec or self.document) + '::jsonb,' +
                             literal(entry) + '::jsonb));')


class OneRouteByteIdentical(Routes):
    """J3: a person offering one route reads exactly as before 077, byte for byte (same text, same revision)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Their bodies call each other, so they are checked when run, not when made.
        cls.db.sql('DROP SCHEMA IF EXISTS ' + SCHEMA + ' CASCADE;CREATE SCHEMA ' + SCHEMA + ';SET check_function_bodies=off;' +
                   ''.join(before_077()))

    @classmethod
    def tearDownClass(cls):
        cls.db.sql('DROP SCHEMA IF EXISTS ' + SCHEMA + ' CASCADE;')
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        # The code SMS fully configured (the pack's two languages), so the effective phone code equals the owner's switch
        # wherever the document's languages are the pack's (C1 apart; C1 itself is test_sql_read_phone_code's).
        self.db.sql('DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;')
        self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;'
                        'SELECT appointment_system.refresh_public_read();')
        self.db.value('SELECT appointment_system.configure_message_pack(' + literal(owed_message_pack.build()) + "::jsonb,'Synthetic pack');")
        self.db.value("SELECT appointment_system.configure_message_connection('sms','ready','practice',NULL);")

    def compare(self, document, label):
        """Today's read and 077's for `document` on the rows as they stand, with the booking switch off and on; answers the
        read with the switch on."""
        for switch in ('false', 'true'):
            with self.subTest(case=label, switch=switch):
                pair = self.db.value("SELECT jsonb_build_array(n::text,o::text,appointment_system.settings_digest(n),"
                                     "appointment_system.settings_digest(o)) FROM (SELECT appointment_system.public_read_body(d,"
                                     + switch + ",p,true) n," + SCHEMA + ".public_read_body(d," + switch + ",p,true) o FROM (SELECT " +
                                     literal(document) + "::jsonb d," + PROFILES + " p) i) x;")
                self.assertEqual(pair[0], pair[1])
                self.assertEqual(pair[2], pair[3])
                for member in NEW_MEMBERS:
                    self.assertNotIn(member, pair[0])
        return json.loads(pair[0])

    def nobody_ready(self):
        self.forget_format_3();self.forget_meet_calendars()
        self.db.sql("DELETE FROM appointment_system.google_resources WHERE resource='calendar';")

    def everybody_ready(self, people):
        """Every person's own account and calendar, and the website's account (A3: a person on `payment.account: "website"` is
        ready through it as she was through her own before 077). Written directly, as the team's connect leaves them."""
        self.db.sql('INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) SELECT unnest(' + texts(people) +
                    "),'test' ON CONFLICT DO NOTHING;"
                    "INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,credential_version,state,connected_at) "
                    "SELECT p,'SyntheticMerchant'||n,'test','fixture','active',clock_timestamp() FROM unnest(" + texts(people + [None]) +
                    ") WITH ORDINALITY a(p,n);")
        for person in people:
            if person == 'default':
                # A converted website's one person reads the website's own calendar (provider_calendar_resource, 065).
                self.website_calendar()
            else:
                self.calendar(person)

    def website_calendar(self):
        grant = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,'
                    "encrypted_grant,grant_format) VALUES(" + literal(grant) + ",'client','practice@example.test','synthetic-owner'," +
                    literal(GOOGLE_CLIENT) + ",ARRAY['calendar']," + literal(sorted(RESOURCE_SCOPES['calendar'])) + '::jsonb,' +
                    literal('synthetic-encrypted' * 20) + ",'v2');INSERT INTO appointment_system.google_resources(resource,owner_email,"
                    "active_client,retained_clients,grant_id) VALUES('calendar','practice@example.test'," + literal(GOOGLE_CLIENT) +
                    ",ARRAY[]::text[]," + literal(grant) + ");SELECT appointment_system.refresh_public_read();")
        self.addCleanup(self.db.sql, "DELETE FROM appointment_system.google_resources WHERE resource='calendar';"
                        'DELETE FROM appointment_system.google_resource_grants WHERE id=' + literal(grant) + ';')

    def arrange(self, document, profiles):
        """Her rows for `document` (the readiness stays as the phase set it)."""
        self.use(document)
        for person, profile in profiles.items():
            self.fill(person, profile)

    def test_every_valid_shared_fixture_with_one_route_reads_as_before(self):
        """Every valid settings vector whose people each allow one route, with nobody ready and everybody ready, the
        owner's code switch off and (where the pack's words cover the languages) on with the code SMS ready."""
        cases = []
        for path in sorted(FOLDER.glob('valid-*.json')):
            document = without_switches(json.loads(path.read_text()))
            if not two_routes_possible(document):
                cases.append((path.name, document, {item['id']: full_profile() for item in document['providers']}))
        compared, coded = 0, 0
        for ready in (False, True):
            self.nobody_ready()
            if ready:
                self.everybody_ready(sorted({person for _, _, profiles in cases for person in profiles}))
            for name, document, profiles in cases:
                off = deepcopy(document);off['booking_verification'] = dict(off['booking_verification'], sms=False)
                on = deepcopy(document);on['booking_verification'] = dict(on['booking_verification'], sms=True)
                self.arrange(off, profiles)
                read = self.compare(off, name + (' ready' if ready else ''))
                compared += ready and any(item['booking'] for item in read['providers'])
                if set(document['languages']) <= set(owed_message_pack.LANGUAGES):
                    self.assertTrue(self.compare(on, name + ' code on' + (' ready' if ready else ''))['site']['phone_code'])
                    coded += 1
        # Enough of them read a bookable person, so the comparison covers routes, notes, rules and promises.
        self.assertGreater(len(cases), 40)
        self.assertGreater(compared, 15)
        self.assertGreater(coded, 30)

    def test_a_converted_single_route_website_reads_as_before(self):
        """The two single-route conversion fixtures through the converter (`tools/format3/convert.py`), ready and not."""
        installation = self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        for name in ('one-provider-meet-five', 'one-provider-meet-six'):
            fixture = json.loads((CONVERSIONS / (name + '.json')).read_text())
            made = convert(legacy.parse(fixture['saved']), installation, fixture['facts'], counts=fixture['counts'],
                           provider_login='abs_provider')
            self.assertFalse(two_routes_possible(made.document))
            for ready in (False, True):
                self.nobody_ready()
                if ready:
                    self.everybody_ready(sorted(made.profiles))
                self.arrange(made.document, made.profiles)
                read = self.compare(made.document, name)
                self.assertEqual([item['booking'] for item in read['providers']], [ready] * len(read['providers']))

    def test_the_direct_route_alone_reads_as_before(self):
        """Direct by her switch (`online: false`) and by the site's switch, with `direct` absent and `direct: true` (today's
        meaning either way), her note shown and the rule "talk"."""
        for change in ({'online': False}, {'online': False, 'direct': True}, {'site': False}):
            with self.subTest(change):
                document = deepcopy(self.document)
                document['providers'][0]['cancellation'] = {'rule': 'free_until', 'hours': 24}
                if 'site' in change:
                    document['site']['online_payment'] = False
                else:
                    document['providers'][0]['payment'] |= change
                self.use(document)
                her = self.compare(document, json.dumps(change))['providers'][0]
                self.assertEqual((her['payment'], her['direct_note'], her['cancellation']), ('direct', NOTE, TALK))


    # The read tells a page the room's lookup and age switches: `site.lookup` and `site.ages` are the settings' own values,
    # present only while the settings carry them; with them, the read is today's plus exactly those two members.
    def test_every_valid_shared_fixture_carrying_them_reads_as_before_plus_exactly_them(self):
        cases = [(path.name, json.loads(path.read_text())) for path in sorted(FOLDER.glob('valid-*.json'))]
        cases = [(name, document) for name, document in cases
                 if not two_routes_possible(document) and any(member in document for member in SWITCHES)]
        self.assertGreaterEqual(len(cases), 4)
        for name, document in cases:
            self.arrange(document, {item['id']: full_profile() for item in document['providers']})
            added = {member: document[member] for member in SWITCHES if member in document}
            with self.subTest(case=name):
                pair = self.db.value('SELECT jsonb_build_array(n::text,(o||jsonb_build_object(\'site\',(o->\'site\')||' +
                                     literal(added) + '::jsonb))::text) FROM (SELECT appointment_system.public_read_body(d,true,p,true) n,' +
                                     SCHEMA + '.public_read_body(d,true,p,true) o FROM (SELECT ' + literal(document) + '::jsonb d,' +
                                     PROFILES + ' p) i) x;')
                self.assertEqual(pair[0], pair[1])
                self.assertEqual({member: json.loads(pair[0])['site'].get(member) for member in SWITCHES},
                                 {member: document.get(member) for member in SWITCHES})

    def test_the_code_lookup_and_the_ages_show_and_without_them_neither(self):
        document = deepcopy(self.document) | {'lookup': 'code', 'ages': {'asked': True, 'adult_from': 16}}
        self.use(document)
        site = self.answer()['site']
        self.assertEqual((site['lookup'], site['ages']), ('code', {'asked': True, 'adult_from': 16}))
        for member in SWITCHES:
            with self.subTest(member):
                document = deepcopy(self.document) | {'lookup': 'name_phone', 'ages': {'asked': False, 'adult_from': 18}}
                del document[member]
                self.use(document)
                answer = self.answer()
                self.assertNotIn(member, answer['site'])
                self.assertNotIn('"' + member + '"', json.dumps(answer))
        self.use(self.document)
        self.assertEqual(self.compare(self.document, 'neither')['site'].keys() & set(SWITCHES), set())


class BothRoutes(Routes):
    def test_both_routes_list_payments_and_each_promised_service_promises_both(self):
        self.both()
        her = self.provider()
        online = PROMISE | {'cancellation': {'rule': 'free_until', 'hours': 24}}
        direct = PROMISE | {'payment': 'direct', 'phone_code': False}
        self.assertEqual((her['booking'], her['payment'], her['payments']), (True, 'online', ['online', 'direct']))
        self.assertEqual((her['direct_note'], her['cancellation']), (NOTE, {'rule': 'free_until', 'hours': 24}))
        self.assertEqual(her['services'][0]['promise'], fingerprint(online))
        self.assertEqual(her['services'][0]['promises'], {'online': fingerprint(online), 'direct': fingerprint(direct)})
        self.assertEqual((self.promise(), self.promise('online'), self.promise('direct')), (online, online, direct))
        # The booking-policy answer carries the same booking part (RD-63; it follows the read).
        policy = self.db.value('SELECT appointment_system.entry_public_policy_v3();')['read']
        self.assertEqual(policy['providers'], self.answer()['providers'])

    def test_a_service_without_its_promise_carries_no_promises(self):
        self.both()
        self.document['services'].append(service('asha-call', 'asha', meetings=['phone']))
        self.use(self.document)
        # Without her calendar the Meet service cannot be promised; the phone one still can (065's meeting readiness).
        self.forget_meet_calendars()
        listed = {item['id']: item for item in self.provider()['services']}
        self.assertIsNone(listed['asha-first']['promise'])
        self.assertNotIn('promises', listed['asha-first'])
        self.assertEqual(set(listed['asha-call']['promises']), {'online', 'direct'})
        self.assertEqual(listed['asha-call']['promises']['online'], listed['asha-call']['promise'])

    def test_while_her_account_is_not_ready_only_the_direct_route_is_offered(self):
        """RD-88: online is simply not offered (never "temporarily unavailable"); she stays bookable, paid at the visit."""
        self.both();self.no_account()
        her = self.provider()
        direct = PROMISE | {'payment': 'direct', 'phone_code': False}
        self.assertEqual((her['booking'], her['payment'], her['direct_note'], her['cancellation']), (True, 'direct', NOTE, TALK))
        self.assertNotIn('payments', her)
        self.assertEqual(her['services'][0], {key: value for key, value in her['services'][0].items() if key != 'promises'})
        self.assertEqual(her['services'][0]['promise'], fingerprint(direct))
        self.assertEqual((self.promise(), self.promise('direct'), self.promise('online')), (direct, direct, None))
        # The re-check's own route (051) keeps its meaning: her switches, never her readiness (build map 11 section 4.1).
        self.assertEqual(self.db.scalar('SELECT appointment_system.public_read_payment(' + literal(self.document) + '::jsonb,' +
                                        literal(self.document['providers'][0]) + '::jsonb);'), 'online')
        # Her account back: both routes again, and the revision moves.
        before = self.answer()['revision']
        self.connect_account('asha')
        self.assertEqual(self.provider()['payments'], ['online', 'direct'])
        self.assertNotEqual(self.answer()['revision'], before)

    def test_every_account_state_that_is_not_ready_leaves_online_out(self):
        self.both()
        for name, change in (('a problem', "problem='credentials_refused',problem_at=clock_timestamp(),next_check_at=clock_timestamp()"),
                             ('a live account on a test installation', "mode='live'")):
            with self.subTest(name):
                self.db.sql('ALTER TABLE appointment_system.provider_payment_accounts DISABLE TRIGGER USER;'
                            'UPDATE appointment_system.provider_payment_accounts SET ' + change + " WHERE provider_id='asha';"
                            'ALTER TABLE appointment_system.provider_payment_accounts ENABLE TRIGGER USER;')
                self.assertEqual(self.routes(self.document['providers'][0]), ['direct'])
                self.no_account();self.connect_account('asha')
                self.assertEqual(self.routes(self.document['providers'][0]), ['online', 'direct'])

    def test_with_online_only_and_her_account_not_ready_she_is_not_bookable_as_today(self):
        for payment in ({'online': True}, {'online': True, 'direct': False}):
            with self.subTest(payment):
                self.document['providers'][0]['payment'] = payment | {'direct_note': NOTE}
                self.use(self.document);self.no_account()
                her = self.provider()
                self.assertEqual((her['booking'], her['payment'], her['direct_note'], her['cancellation']), (False, None, None, TALK))
                self.assertEqual(self.routes(self.document['providers'][0]), [])
                self.assertIsNone(self.promise())
                self.connect_account('asha')

    def test_the_site_switch_off_leaves_direct_alone_and_moves_the_promise(self):
        self.both()
        first = self.provider()['services'][0]['promises']['direct']
        self.document['site']['online_payment'] = False;self.use(self.document)
        her = self.provider()
        self.assertEqual((her['payment'], her['cancellation']), ('direct', TALK))
        self.assertNotIn('payments', her)
        self.assertEqual(her['services'][0]['promise'], first)

    def test_the_route_helpers_vectors(self):
        """public_read_routes over every switch, `direct` value and readiness."""
        cases = []
        for site in (True, False):
            for online in (True, False):
                for direct in (None, True, False):
                    if not online and direct is False:
                        continue  # refused by both validators (076): direct is the fallback
                    payment = {'online': online} | ({} if direct is None else {'direct': direct})
                    switch = site and online
                    allowed = (direct if direct is not None else not online) or not switch
                    cases.append((site, payment, [route for route, on in (('online', switch), ('direct', allowed)) if on]))
        for ready in (True, False):
            if not ready:
                self.no_account()
            for site, payment, expected in cases:
                spec = deepcopy(self.document);spec['site']['online_payment'] = site
                entry = dict(spec['providers'][0], payment=payment)
                with self.subTest(site=site, payment=payment, ready=ready):
                    self.assertEqual(self.routes(entry, spec), [route for route in expected if ready or route != 'online'])
                    self.assertEqual(self.db.value('SELECT to_jsonb(appointment_system.public_read_route_choices(' + literal(spec) +
                                                   '::jsonb,' + literal(entry) + '::jsonb));'), expected)

    def test_booking_promise_route_is_null_for_anything_not_on_offer(self):
        self.both()
        self.document['services'].append(service('asha-off', 'asha', enabled=False))
        self.use(self.document)
        for provider_id, service_id, route in (('asha', 'asha-first', 'card'), ('asha', 'asha-first', False), ('asha', 'asha-off', 'online'),
                                               ('asha', 'unknown', 'direct'), ('nobody', 'asha-first', 'online')):
            with self.subTest(provider=provider_id, service=service_id, route=route):
                self.assertIsNone(self.promise(route, provider_id, service_id))
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        self.assertEqual((self.promise('online'), self.promise('direct')), (None, None))


class WebsiteAccount(Routes):
    """A3's holder (076): a person on `payment.account: "website"` is offered online while the website's account is ready."""

    def site_account(self):
        self.db.sql("INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,credential_version,state,connected_at) "
                    "VALUES(NULL,'SyntheticSiteMerchant','test','fixture','active',clock_timestamp());")
        self.addCleanup(self.db.sql, 'ALTER TABLE appointment_system.provider_payment_accounts DISABLE TRIGGER USER;'
                        'DELETE FROM appointment_system.provider_payment_accounts WHERE provider_id IS NULL;'
                        'ALTER TABLE appointment_system.provider_payment_accounts ENABLE TRIGGER USER;')

    def test_the_website_s_account_decides_for_her(self):
        self.document['providers'][0]['payment'] = {'online': True, 'account': 'website', 'direct_note': NOTE}
        self.use(self.document)
        # Her own account is ready, the website's is not: online is not offered, so she is not bookable.
        self.assertEqual(self.routes(self.document['providers'][0]), [])
        self.assertIs(self.provider()['booking'], False)
        self.site_account()
        self.assertEqual(self.routes(self.document['providers'][0]), ['online'])
        her = self.provider()
        self.assertEqual((her['booking'], her['payment']), (True, 'online'))
        self.no_account()
        self.assertEqual(self.routes(self.document['providers'][0]), ['online'])


class HelperFacts(Routes):
    NEW = ('public_read_instant()', 'public_read_closure_entry(timestamp with time zone,timestamp with time zone,jsonb)',
           'public_read_closure_entries(timestamp with time zone)', 'public_read_away(text)', 'public_read_closed()',
           'public_read_route_choices(jsonb,jsonb)', 'public_read_routes(jsonb,jsonb)', 'public_read_route_cancellation(jsonb,text)',
           'public_read_promise_route(jsonb,boolean,jsonb,jsonb,jsonb,text)', 'booking_promise_route(text,text,text)')
    VOLATILITY = {'public_read_route_choices(jsonb,jsonb)': 'i', 'public_read_route_cancellation(jsonb,text)': 'i'}

    def test_each_new_helper_is_the_owner_s_closed_to_public_and_granted_to_no_login(self):
        for signature in self.NEW:
            with self.subTest(signature):
                facts = self.db.value("SELECT jsonb_build_object('owner',pg_get_userbyid(p.proowner),'volatility',p.provolatile,"
                                      "'definer',p.prosecdef,'grants',(SELECT count(*) FROM aclexplode(coalesce(p.proacl,"
                                      "acldefault('f',p.proowner))) a WHERE a.grantee<>p.proowner),'path',p.proconfig) FROM pg_proc p "
                                      "WHERE p.oid=" + literal('appointment_system.' + signature) + '::regprocedure;')
                self.assertEqual(facts, {'owner': 'appointment_system_owner', 'volatility': self.VOLATILITY.get(signature, 's'),
                                         'definer': False, 'grants': 0,
                                         'path': ['search_path=pg_catalog, appointment_system, pg_temp']})

    def test_the_switch_route_s_rule_is_gone_and_the_route_s_rule_is_there(self):
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE proname='public_read_cancellation';"), '0')
        entry = provider(cancellation={'rule': 'free_until', 'hours': 24})
        for route, expected in (('online', {'rule': 'free_until', 'hours': 24}), ('direct', TALK), (None, TALK)):
            with self.subTest(route=route):
                self.assertEqual(self.db.value('SELECT appointment_system.public_read_route_cancellation(' + literal(entry) + '::jsonb,' +
                                               (literal(route) if route else 'NULL') + ');'), expected)
