"""The public read kept under 120,000 bytes (chunk 03 plan section 5.1; build map 09 ruling T-R), on a real database with
Python bypassed: the hook `public_read_size_guard` (069) judges the saved document and the provider rows by the largest read
they allow under any readiness, and refuses above the limit with `read too large`; the format 3 booking-policy answer
carries only the read's booking part. All invented.

The saves that call the hook (the company save, the profile save and the operator saves) are re-made by lanes S (070) and
V (072); their own tests prove they call it. Here: the size measure against Python's, the bound against every readiness the
tests can arrange, the largest realistic shapes (`end-to-end.md` section 6: 10 people and 30 services kept, 15 and 45
refused), the exact limit, the initial set-up (re-made here), and the policy answer's keys and size. The interface is the
build map's section 7.1.

Chunk 04 (077, lane R; build map 11 section 4.4): the bound also holds what a second route (A1), the effective phone code
(C1) and the closures' `away` and `closed` lists (B6) can still add, and the realistic largest website with both routes for
everyone and its leave and closed days stays within the limit. Since chunk 04's end the read (and so the policy) also
carries the settings' `lookup` and `ages` while the settings do, and the bound counts them."""
import json
from copy import deepcopy
from pathlib import Path
from tools.checks.sql_target import literal
from . import owed_message_pack
from .settings_v3_cases import base, offer, provider, service
from appointment_system.read_budget import LIMIT as PYTHON_LIMIT, lower_bound, served_size
from .sql_public_read import SOON, PublicReadFixture
from .sql_settings_v3 import WEB

LIMIT = 120000
TRANSPORT = 131072
CATALOGUE = json.loads((Path(__file__).parent / 'fixtures' / 'format-3-gains' / 'catalogue.json').read_text(encoding='utf-8'))
SERVER_DRAWN = {'site_catalogue', 'reviews'}
TOO_LARGE = 'read too large'


def compact(value):
    """What the light read sends (`public_read.py`): compact separators, UTF-8."""
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())


def week(start_hour):
    """28 weekly windows: four a day, every day."""
    return [{'weekday': day, 'start': '%02d:00' % (start_hour + 3 * n), 'end': '%02d:00' % (start_hour + 3 * n + 2)}
            for day in range(7) for n in range(4)]


def long_profile(number):
    """A person with every line shown and the longest realistic week: 28 windows of hours and of contact hours."""
    hours = [window | {'start_grace_minutes': 10, 'extra_starts': []} for window in week(6)]
    phone = '+9198%08d' % number
    return {'hours': hours, 'contact_hours': week(7), 'answering_phone': True,
            'contact': {'whatsapp': {'shown': True, 'value': phone}, 'phone': {'shown': True, 'value': phone, 'second': '+9197%08d' % number},
                        'email': {'shown': True, 'value': 'person-%d@example.test' % number},
                        'map': {'shown': True, 'kind': 'area', 'label': 'Example area %d' % number,
                                'url': 'https://maps.example.test/area-%d' % number}}}


def shape(people, services_each=3, catalogue=True):
    """`people` people with `services_each` services each and, with `catalogue`, the website's switches and reviews at
    their 65,536-byte words budget (G3-R; `test_site_catalogue.VECTORS['largest']`)."""
    document = base()
    document['providers'] = [provider('person-%d' % n, names={'hi': 'व्यक्ति %d जी' % n, 'en': 'Person %d ji' % n},
                                      seller=dict(provider()['seller'], receipt_prefix='P' + chr(65 + n % 26)))
                             for n in range(people)]
    document['services'] = [service('person-%d-s%d' % (n, s), 'person-%d' % n,
                                    names={'hi': 'सलाह %d-%d' % (n, s), 'en': 'Consultation %d-%d' % (n, s)})
                            for n in range(people) for s in range(services_each)]
    document['offers'] = [offer('intro-course', teachers=('person-0',))]
    if catalogue:
        document |= deepcopy(CATALOGUE['largest'])
    return document


class Limit(PublicReadFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The booking-policy answer is the web login's (as BookingV3Fixture provisions it).
        cls.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")

    def guard(self):
        """The bound the hook judges (`public_read_size`), after the hook itself has let it pass."""
        self.db.sql('SELECT appointment_system.public_read_size_guard();')
        value = self.db.scalar('SELECT appointment_system.public_read_size();')
        return int(value) if value else None

    def arrange(self, document, profiles):
        self.use(document)
        for person, profile in profiles.items():
            self.fill(person, profile)

    def people(self, document, profile=long_profile):
        return {item['id']: profile(n) for n, item in enumerate(document['providers'])}

    def served(self):
        return compact(self.answer())

    def refused_too_large(self, statement, role=None):
        result = self.db.sql('\\set VERBOSITY verbose\n' + statement, check=False, **({'role': role} if role else {}))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('P0422: ' + TOO_LARGE, result.stderr)


class Measure(Limit):
    def test_the_database_s_size_is_the_light_read_s(self):
        """`json_compact_bytes` equals Python's compact UTF-8 length: Hindi, escapes, empty members, numbers and nesting."""
        values = [self.answer(), {'a': [], 'b': {}, 'c': [{}], 'd': ['', 0, -1, 1.5, True, None]},
                  {'q': 'a "quoted" \\ back\nline\ttab \u0001 \u001f', 'h': 'आशा जी, नमस्ते: ठीक', 'e': 'é, x: y'},
                  [[[]], [1, [2, [3]]]], 'text', 7, None, CATALOGUE['largest']]
        for value in values:
            with self.subTest(value=json.dumps(value, ensure_ascii=False)[:60]):
                self.assertEqual(int(self.db.scalar('SELECT appointment_system.json_compact_bytes(' + literal(json.dumps(value)) + '::jsonb);')),
                                 compact(value))

    def test_the_shared_vector_python_and_the_database_count_alike(self):
        """Build map 7.1's shared vector: `read_budget.served_size` and the database's count agree byte for byte on every
        shape of `tests/fixtures/format-3-gains/`, and on the read each makes; `lower_bound` never passes the read."""
        self.assertEqual(PYTHON_LIMIT, LIMIT)
        folder = Path(__file__).parent / 'fixtures' / 'format-3-gains'
        shapes = [(path.name + ':' + name, value) for path in sorted(folder.glob('*.json'))
                  for name, value in json.loads(path.read_text(encoding='utf-8')).items()]
        self.assertGreater(len(shapes), 3)
        for name, value in shapes:
            with self.subTest(shape=name):
                self.assertEqual(int(self.db.scalar('SELECT appointment_system.json_compact_bytes(' +
                                                    literal(json.dumps(value)) + '::jsonb);')), served_size(value))
        # Also the people and services the read leaves out (a draft, a hidden person, a switched-off service).
        people = {'providers': self.document['providers'] + [provider('meera', status='draft'), provider('ritu', shown=False)],
                  'services': self.document['services'] + [service('asha-off', 'asha', enabled=False),
                                                           service('meera-first', 'meera'), service('ritu-first', 'ritu')]}
        members = [('largest', CATALOGUE['largest']), ('left out', people)] + [
            (item['name'], item['members']) for item in CATALOGUE['documents'] if item['valid']]
        self.assertGreater(len(members), 3)
        for name, extra in members:
            with self.subTest(read=name):
                document = deepcopy(self.document) | deepcopy(extra)
                self.use(document)
                read = self.answer()
                self.assertEqual(int(self.db.scalar('SELECT appointment_system.json_compact_bytes(' + literal(json.dumps(read)) +
                                                    '::jsonb);')), served_size(read))
                self.assertLessEqual(lower_bound(document), served_size(read))
                self.assertLessEqual(served_size(read), self.guard())

    def test_the_bound_is_never_below_the_read_under_any_readiness(self):
        """The served read (the light read's own answer, revision included) never passes the bound the hook judged, whatever
        the switch, the mail connection, her calendar and her payment account are; turning each on or off never moves the
        read past it. Two people: one paid online, one paid directly with a note, one with two kinds."""
        document = deepcopy(self.document)
        document['providers'].append(provider('meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'},
                                              payment={'online': False, 'direct_note': {'hi': 'बातचीत के बाद', 'en': 'After the conversation'}},
                                              seller=dict(provider()['seller'], receipt_prefix='ME')))
        document['providers'][0]['cancellation'] = {'rule': 'hours', 'hours': 24}
        document['services'].append(service('meera-first', 'meera', meetings=['google_meet', 'phone']))
        self.arrange(document, {'asha': long_profile(1), 'meera': long_profile(2)})
        bounds, served = [], []
        for switch in (True, False):
            for mail in (False, True):
                for ready in (False, True):
                    with self.subTest(switch=switch, mail=mail, ready=ready):
                        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=' + str(switch).lower() + ';'
                                    'DELETE FROM appointment_system.mail_connection;')
                        if mail:
                            self.mail()
                        self.forget_meet_calendars()
                        if ready:
                            self.calendar('asha');self.calendar('meera')
                        bounds.append(self.guard());served.append(self.served())
                        self.assertLessEqual(served[-1], bounds[-1])
        self.assertLessEqual(max(served), min(bounds))
        # The bound is close: the readiness allowance of two people and two services, never a blanket margin.
        self.assertLess(max(bounds) - max(served), 400)

    def test_the_bound_holds_two_routes_the_phone_code_and_the_closures_under_any_readiness(self):
        """Chunk 04 (077): three people, one offering both routes (with her own rule and a note), one paid only at the visit,
        one allowed both but whose account is never ready; her leave, a closed day with names and a closed day one of them
        later reopens. Whatever the switch, the mail, the calendars, her account, the code SMS and the reopen are, the served
        read never passes the bound the hook judged, and the bound stays close (no blanket margin)."""
        document = deepcopy(self.document)
        note = {'hi': 'बातचीत के बाद', 'en': 'After the conversation'}
        document['providers'][0]['payment'] = {'online': True, 'direct': True, 'direct_note': note}
        document['providers'][0]['cancellation'] = {'rule': 'free_until', 'hours': 24}
        document['providers'] += [provider('meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'}, payment={'online': False, 'direct_note': note},
                                           seller=dict(provider()['seller'], receipt_prefix='ME')),
                                  provider('ritu', names={'hi': 'रितु जी', 'en': 'Ritu ji'},
                                           payment={'online': True, 'direct': True, 'direct_note': note},
                                           cancellation={'rule': 'one_change', 'hours': 48},
                                           seller=dict(provider()['seller'], receipt_prefix='RI'))]
        document['booking_verification'] = dict(document['booking_verification'], sms=True)
        document['services'] += [service('meera-first', 'meera'), service('ritu-first', 'ritu'), service('ritu-call', 'ritu', meetings=['phone'])]
        self.arrange(document, {'asha': long_profile(1), 'meera': long_profile(2), 'ritu': long_profile(3)})
        everyone = ['asha', 'meera', 'ritu']
        self.close_public('away', SOON + "'2 days'", SOON + "'3 days'")
        self.close_public('closed', SOON + "'5 days'", SOON + "'6 days'", selector='*', providers=everyone,
                          names={'hi': 'स्थापना दिवस', 'en': 'Founders day'})
        later = self.close_public('closed', SOON + "'9 days'", SOON + "'10 days'", selector='*', providers=everyone,
                                  names={'hi': 'होली', 'en': 'Holi'})
        bounds, served = [], []
        for reopened in (False, True):
            if reopened:
                self.reopen_for(later, 'meera')
            for switch in (True, False):
                for ready in (False, True):
                    for sms in (False, True):
                        with self.subTest(reopened=reopened, switch=switch, ready=ready, sms=sms):
                            self.db.sql('UPDATE appointment_system.control_product_state SET enabled=' + str(switch).lower() + ';'
                                        'DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;')
                            self.forget_meet_calendars()
                            self.db.sql('ALTER TABLE appointment_system.provider_payment_accounts DISABLE TRIGGER USER;'
                                        'DELETE FROM appointment_system.provider_payment_accounts;'
                                        'ALTER TABLE appointment_system.provider_payment_accounts ENABLE TRIGGER USER;')
                            if ready:
                                self.connect_account('asha');self.calendar('asha');self.calendar('meera');self.calendar('ritu')
                            if sms:
                                self.db.value('SELECT appointment_system.configure_message_pack(' + literal(owed_message_pack.build()) +
                                              "::jsonb,'Synthetic pack');")
                                self.db.value("SELECT appointment_system.configure_message_connection('sms','ready','practice',NULL);")
                            self.db.sql('SELECT appointment_system.refresh_public_read();')
                            if not reopened:
                                bounds.append(self.guard())
                            served.append(self.served())
                            self.assertLessEqual(served[-1], max(bounds))
        self.db.sql('DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;')
        read = self.answer()
        self.assertEqual([item['id'] for item in read['providers'] if 'away' in item], ['asha', 'ritu'])
        self.assertLessEqual(max(served), min(bounds))
        self.assertLess(max(bounds) - max(served), 900)

    def test_a_document_not_of_format_3_has_no_read_to_judge(self):
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.assertIsNone(self.guard())


class Shapes(Limit):
    def test_ten_people_and_thirty_services_are_kept(self):
        document = shape(10)
        self.arrange(document, self.people(document))
        bound = self.guard()
        self.assertLessEqual(bound, LIMIT)
        self.assertLessEqual(self.served(), bound)

    def test_fifteen_people_and_forty_five_services_are_refused_and_twenty_and_sixty_too(self):
        for people in (15, 20):
            with self.subTest(people=people):
                document = shape(people)
                self.arrange(document, self.people(document))
                self.refused_too_large('SELECT appointment_system.public_read_size_guard();')

    def test_the_limit_is_120000_bytes_exactly(self):
        """A review's words grown byte by byte (ASCII; the document is arranged directly, so the save's own words budget is
        not asked): the bound at 120,000 is kept, at 120,001 refused."""
        document = shape(10)
        profiles = self.people(document)
        self.arrange(document, profiles)
        missing = LIMIT - self.guard()
        self.assertGreater(missing, 0)
        document['reviews'][0]['text']['en'] += 'e' * missing
        self.arrange(document, profiles)
        self.assertEqual(self.guard(), LIMIT)
        document['reviews'][0]['text']['en'] += 'e'
        self.arrange(document, profiles)
        self.refused_too_large('SELECT appointment_system.public_read_size_guard();')


    def both_routes(self, document):
        for item in document['providers']:
            item['payment'] = {'online': True, 'direct': True,
                               'direct_note': {'hi': 'बातचीत के बाद, बताए तरीके से', 'en': 'After the conversation, as shown'}}
            item['cancellation'] = {'rule': 'free_until', 'hours': 24}

    def days(self, document, away=10, closed=12):
        """A year's leave (`away` days each) and named closed days for everyone (chunk 04 B6), as the close stores them."""
        everyone = [item['id'] for item in document['providers']]
        for item in document['providers']:
            for day in range(away):
                self.close_public('away', SOON + "'" + str(3 + 7 * day) + " days'", SOON + "'" + str(4 + 7 * day) + " days'", selector=item['id'])
        for day in range(closed):
            self.close_public('closed', SOON + "'" + str(80 + 9 * day) + " days'", SOON + "'" + str(81 + 9 * day) + " days'", selector='*',
                              providers=everyone, names={'hi': 'राष्ट्रीय अवकाश ' + str(day), 'en': 'National holiday ' + str(day)})

    def everyone_bookable(self, document):
        for item in document['providers']:
            self.bookable(item['id'], 'SyntheticMerchant' + item['id'].replace('-', '').capitalize())
        self.db.sql('SELECT appointment_system.refresh_public_read();')

    def test_the_largest_realistic_website_with_both_routes_for_everyone_is_kept(self):
        """Chunk 04 (077): chunk 03's largest kept shape (ten people, thirty services, the switches and reviews at their words
        budget) with every person offering both routes, a note and her own rule: the bound stays within the limit (measured
        110,901 bytes on PostgreSQL 16, against 104,431 with one route each)."""
        document = shape(10)
        self.both_routes(document)
        self.arrange(document, self.people(document))
        bound = self.guard()
        self.assertLessEqual(bound, LIMIT)
        self.everyone_bookable(document)
        read = self.answer()
        self.assertTrue(all(item['payments'] == ['online', 'direct'] for item in read['providers']))
        self.assertLessEqual(self.served(), bound)

    def test_a_year_of_leave_and_closed_days_is_kept_and_with_every_budget_full_too_is_refused(self):
        """Chunk 04 (077): ten people with both routes, ten leave days each and twelve named closed days are kept (measured
        bound 63,387 bytes); with the switches and reviews also at their full words budget the bound (128,314) passes the
        limit, because a closed day one person later reopens shows as leave for each of the others, so the save is refused
        (`read too large`) and something must be shortened."""
        document = shape(10, catalogue=False)
        self.both_routes(document)
        self.arrange(document, self.people(document))
        self.days(document)
        bound = self.guard()
        self.assertLessEqual(bound, LIMIT)
        self.everyone_bookable(document)
        read = self.answer()
        self.assertTrue(all(len(item['away']) == 10 for item in read['providers']))
        self.assertEqual(len(read['site']['closed']), 12)
        self.assertLessEqual(self.served(), bound)
        self.arrange(document | deepcopy(CATALOGUE['largest']), self.people(document))
        self.refused_too_large('SELECT appointment_system.public_read_size_guard();')


class Policy(Limit):
    def policy(self):
        return self.db.value('SELECT appointment_system.public_policy();', role=WEB)

    def test_the_policy_carries_the_read_s_booking_part_with_the_read_s_own_revision(self):
        """T-R (RD-63 refined; build map 7.1): the read without exactly `site_catalogue` and `reviews`, with the whole
        read's revision, the one `/api/public-read` answers."""
        document = deepcopy(self.document) | deepcopy(CATALOGUE['largest'])
        self.use(document)
        read = self.answer()
        self.assertTrue(SERVER_DRAWN | {'contract', 'site', 'providers', 'offers', 'revision'} <= set(read))
        carried = self.policy()['read']
        self.assertEqual(carried, {key: value for key, value in read.items() if key not in SERVER_DRAWN})
        text = json.dumps(carried, ensure_ascii=False)
        for member in ('site_catalogue', CATALOGUE['largest']['reviews'][0]['id']):
            self.assertNotIn(member, text)

    def test_the_policy_carries_the_lookup_and_the_ages_only_while_the_settings_do(self):
        """The booking policy's `read` tells a page the room's lookup and age switches (chunk 04's end) as the read does:
        `site.lookup` and `site.ages` while the settings carry them, neither otherwise; the bound grows by exactly their bytes
        and still holds the served read."""
        self.use(self.document)
        bare = self.guard()
        carried = self.policy()['read']['site']
        self.assertEqual(carried.keys() & {'lookup', 'ages'}, set())
        switches = {'lookup': 'code', 'ages': {'asked': True, 'adult_from': 21}}
        self.use(deepcopy(self.document) | switches)
        carried = self.policy()['read']['site']
        self.assertEqual({key: carried[key] for key in switches}, switches)
        self.assertEqual({key: self.answer()['site'][key] for key in switches}, switches)
        self.assertEqual(self.guard() - bare, sum(compact(key) + 1 + compact(value) + 1 for key, value in switches.items()))
        self.assertLessEqual(self.served(), self.guard())

    def test_a_server_drawn_page_s_read_keeps_the_switches_and_the_reviews(self):
        document = deepcopy(self.document) | deepcopy(CATALOGUE['largest'])
        self.use(document)
        read = self.answer()
        self.assertEqual(len(read['site_catalogue']), len(CATALOGUE['largest']['site_catalogue']))
        self.assertEqual(len(read['reviews']), sum(1 for item in CATALOGUE['largest']['reviews'] if item['shown']))

    def test_the_policy_answer_fits_the_transport_at_the_limit(self):
        """Build map 7.1: a website saved just under the limit with booking off and nobody ready (as the move's step 6
        saves it) keeps its read and its policy answer under the transport's 131,072 bytes once booking is on, the email
        ready and every person bookable (her account and calendar)."""
        document = shape(10)
        self.arrange(document, self.people(document))
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;'
                    'DELETE FROM appointment_system.mail_connection;')
        self.forget_meet_calendars()
        document['reviews'][0]['text']['en'] += 'e' * (LIMIT - self.guard())
        self.arrange(document, self.people(document))
        self.assertEqual(self.guard(), LIMIT)
        self.assertLess(self.served(), LIMIT)
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=true;')
        self.mail()
        for item in document['providers']:
            self.bookable(item['id'], 'SyntheticMerchant' + item['id'].replace('-', '').capitalize())
        self.assertTrue(all(item['booking'] for item in self.answer()['providers']))
        self.assertLessEqual(self.served(), self.guard())
        self.assertLessEqual(self.guard(), LIMIT)
        self.assertLess(self.served(), TRANSPORT)
        answer = self.policy()
        self.assertLess(compact(answer), TRANSPORT)
        self.assertLess(compact(answer['read']), self.served() - 60000)


class InitialSetUp(Limit):
    """`initialize_provider_profiles` (re-made by 069): the set-up's first rows are judged before the read is refreshed."""

    def never_saved(self, document):
        self.use(document, rows=False)
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;'
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) SELECT item->>'id','installation' FROM "
                    'jsonb_array_elements(' + literal(document['providers']) + '::jsonb) item;')

    def rows(self):
        return self.db.value('SELECT jsonb_agg(jsonb_build_array(provider_id,revision,hours) ORDER BY provider_id) FROM '
                             'appointment_system.provider_profiles;')

    def test_the_first_rows_that_would_pass_the_limit_are_refused_and_nothing_is_written(self):
        document = shape(15)
        self.never_saved(document)
        before, actions = self.rows(), self.db.scalar('SELECT count(*) FROM appointment_system.provider_profile_actions;')
        self.assertLessEqual(self.guard(), LIMIT)
        self.refused_too_large('SELECT appointment_system.initialize_provider_profiles(' + literal(self.people(document)) + '::jsonb);')
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profile_actions;'), actions)

    def test_first_rows_within_the_limit_are_saved(self):
        document = shape(10)
        self.never_saved(document)
        answer = self.db.value('SELECT appointment_system.initialize_provider_profiles(' + literal(self.people(document)) + '::jsonb);')
        self.assertEqual(answer, {'status': 'initialized', 'providers': 10})
        self.assertLessEqual(self.guard(), LIMIT)
        # Repeated with the same rows: nothing changes, and the read is not judged again.
        answer = self.db.value('SELECT appointment_system.initialize_provider_profiles(' + literal(self.people(document)) + '::jsonb);')
        self.assertEqual(answer['status'], 'existing')

    def test_the_hook_and_its_helpers_reach_no_login(self):
        for signature in ('public_read_size_guard()', 'public_read_size()', 'public_read_largest_bytes(jsonb,jsonb)',
                          'json_compact_bytes(jsonb)'):
            for role in ('appointment_system_web', 'abs_company', 'appointment_system_public_read', 'appointment_system_maintenance_access',
                         'appointment_system_company_access', 'appointment_system_provider_access', 'appointment_system_staff_access'):
                with self.subTest(signature=signature, role=role):
                    self.assertEqual(self.db.scalar("SELECT has_function_privilege(" + literal(role) + ",'appointment_system." +
                                                    signature + "','EXECUTE');"), 'f')
