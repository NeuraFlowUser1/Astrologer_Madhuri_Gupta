"""070 on a real database, with Python and `plug_open` bypassed (build map §7.4; contract `docs/room-plug.md` §8,
§15.4; the step-R review's M1, M2, S1, S2, S3 and S7), all invented: a team member's key (`client_staff`, a lease in
provider scope) reaches its own hours, finds and corrects its own bookings and asks a link for its own stopped calendar,
each through the provider login only; another provider's anything answers exactly as a missing one and changes nothing.
The `plug_open` rules for the same four actions are proven in the `Opening` cases below, the database alone again.

Calls run as the plug makes them: the lease's session, its client marker and its place, through the provider login for
a team member's lease and the company login for an owner's (`plug_fixtures.lease`)."""
from copy import deepcopy
import json
import unittest
from uuid import uuid4

from appointment_system.google_oauth import RESOURCE_SCOPES
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from . import test_sql_plug_leases as leases
from .plug_fixtures import install, lease
from .sql_settings_v3 import CONTACT_HOURS, HOURS, WEEK, full_profile
from .test_sql_plug_catalogue import CLIENT, COMPANY, NOTIFY, PROVIDER, CatalogueFixture, later, two_providers

WEB = 'appointment_system_web_access'
REASON = 'Hours from the room'
FIX = 'Visitor confirmed by phone'
ACCESS = 'a' * 64
BODY = 'e' * 64


def hours_only(hours=None, contact_hours=None):
    """`hours.save`'s profile as the room sends it to a team member's key: the contact lines left out (review M1)."""
    return {'hours': deepcopy(HOURS if hours is None else hours),
            'contact_hours': deepcopy(CONTACT_HOURS if contact_hours is None else contact_hours)}


class OwnFixture(CatalogueFixture):
    """CatalogueFixture's two providers (Asha and Meera), a lease for each, and helpers for this module."""

    def setUp(self):
        super().setUp()
        self.meera = lease(self.db, role='client_staff', provider='meera')
        # No calendar connection, link or attempt is left from an earlier test or module, nor for a later one.
        clear = ('TRUNCATE appointment_system.google_resource_connect_links,appointment_system.google_resource_owner_links,'
                 'appointment_system.google_resource_attempts CASCADE;'
                 'UPDATE appointment_system.google_resources SET grant_id=NULL;'
                 'DELETE FROM appointment_system.google_resource_grants;')
        self.db.sql(clear)
        self.addCleanup(self.db.sql, clear)

    # The plug's call: the provider login for a provider-scope lease, the company login for an owner-scope one.
    def call(self, holder, name, *values, role=None):
        session, _, client, place = holder
        role = role or (PROVIDER if client == 'provider' else COMPANY)
        return self.db.value('SELECT appointment_system.' + name + '(' + ','.join(
            literal(value) for value in (session, client, place, *values)) + ');', role=role)

    def statement(self, holder, name, *values):
        session, _, client, place = holder
        return ('SELECT appointment_system.' + name + '(' + ','.join(
            literal(value) for value in (session, client, place, *values)) + ');')

    def row(self, provider):
        return self.db.value("SELECT jsonb_build_object('revision',revision,'hours',hours,'contact_hours',contact_hours,"
                             "'contact',contact,'answering_phone',answering_phone,'updated_by',updated_by) FROM "
                             'appointment_system.provider_profiles WHERE provider_id=' + literal(provider) + ';')

    def revision(self, provider):
        return self.row(provider)['revision']

    def fill(self, provider, profile):
        """Her saved row, written directly (as `sql_settings_v3.SettingsV3Fixture.fill` does)."""
        self.db.sql('UPDATE appointment_system.provider_profiles SET hours=' + literal(profile['hours']) + '::jsonb,'
                    'contact_hours=' + literal(profile['contact_hours']) + '::jsonb,contact=' + literal(profile['contact']) +
                    '::jsonb,answering_phone=' + literal(profile['answering_phone']) + ' WHERE provider_id=' +
                    literal(provider) + ';')

    def actions(self):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profile_actions;'))

    def save(self, holder, provider, profile, *, operation=None, revision=None, reason=REASON, role=None):
        return self.call(holder, 'staff_own_profile_save', str(operation or uuid4()), provider,
                         self.revision(provider) if revision is None else revision, profile, reason, role=role)

    def direct(self, provider, days, *, phone='+919876543212', email='visitor@example.test', method='direct'):
        """A booking of one provider (CatalogueFixture.book), paid as `method`, with its visitor's contact lines."""
        booked = self.book(provider, days)
        self.db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET payment_method=' +
                    literal(method) + ',hold_expires_at=' + ("hold_expires_at" if method == 'online' else 'NULL') +
                    ',phone=' + literal(phone) + ',email=' + literal(email) + ' WHERE id=' +
                    literal(booked['booking']) + ';')
        booked['reference'] = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' +
                                             literal(booked['booking']) + ';')
        return booked

    def correct(self, holder, reference, *, revision=1, phone='+919800000101', email='visitor@example.test',
                payment=None, operation=None, role=None):
        return self.call(holder, 'studio_support_change', str(operation or uuid4()), reference, revision,
                         'contact_correction', FIX, payment, email, phone, role=role)

    def booking(self, booking):
        return self.db.value("SELECT jsonb_build_object('phone',phone,'email',email,'revision',revision) FROM "
                             'appointment_system.bookings WHERE id=' + literal(booking) + ';')

    def recoveries(self):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.receipt_recoveries;'))

    def grant(self, resource, **state):
        """`resource`'s connection: a grant in the state given (`error`, `revoked`, `expires` as SQL), written directly."""
        grant_id = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format,grant_expires_at,revoked_at,last_error_code) VALUES(' +
                    literal(grant_id) + ",'doctor-" + resource[9:] + "','" + NOTIFY[resource[9:]] + "','synthetic-subject'," +
                    literal(CLIENT) + ',ARRAY[' + literal(resource) + '],' + literal(sorted(RESOURCE_SCOPES['calendar'])) +
                    '::jsonb,' + literal('x' * 120) + ",'v1'," + state.get('expires', "clock_timestamp()+interval '1 day'") +
                    ',' + state.get('revoked', 'NULL') + ',' + literal(state.get('error')) + ');'
                    'UPDATE appointment_system.google_resources SET grant_id=' + literal(grant_id) + ' WHERE resource=' +
                    literal(resource) + ';')
        return grant_id

    def link(self, holder, resource='calendar_asha', *, operation=None, access=ACCESS, body=BODY,
             reason='Reconnect from the room', role=None):
        return self.call(holder, 'staff_resource_connect_link', str(operation or uuid4()), resource, reason, access, body,
                         role=role)

    def links(self):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.google_resource_connect_links;'))


class OwnHours(OwnFixture):
    def test_her_own_person_profile_and_calendar_and_nobody_else_s(self):
        answer = self.call(self.asha, 'staff_own_profile')
        self.assertEqual(answer['code'], 'ok')
        self.assertEqual((answer['provider']['id'], answer['provider']['status']), ('asha', 'active'))
        self.assertEqual(answer['provider']['names'], two_providers()['providers'][0]['names'])
        self.assertEqual(answer['profile']['revision'], str(self.revision('asha')))
        self.assertEqual(set(answer['profile']), {'revision', 'hours', 'contact_hours', 'contact', 'answering_phone'})
        self.assertEqual(answer['calendar'], {'resource': 'calendar_asha', 'connected': False, 'reconnect_required': False})
        self.grant('calendar_asha', error='google_reconnect_required')
        self.assertEqual(self.call(self.asha, 'staff_own_profile')['calendar'],
                         {'resource': 'calendar_asha', 'connected': True, 'reconnect_required': True})
        self.assertEqual(self.call(self.meera, 'staff_own_profile')['provider']['id'], 'meera')
        # An owner's session through the provider login, an unknown session, or the provider session through the company
        # login: nobody.
        self.assertEqual(self.call(self.owner, 'staff_own_profile', role=PROVIDER), {'code': 'access_unavailable'})
        self.assertEqual(self.call(('0' * 64,) + self.asha[1:], 'staff_own_profile'), {'code': 'access_unavailable'})
        self.assertIn('42501', self.failed(self.statement(self.asha, 'staff_own_profile'), COMPANY))

    def test_she_saves_her_own_hours_and_the_contact_lines_stay_as_saved(self):
        self.fill('asha', full_profile())
        before = self.row('asha')
        operation = str(uuid4())
        answer = self.save(self.asha, 'asha', hours_only(WEEK), operation=operation)
        self.assertEqual(answer, {'code': 'saved', 'saved': True, 'provider_id': 'asha', 'revision': str(before['revision'] + 1)})
        after = self.row('asha')
        self.assertEqual((after['hours'], after['contact_hours']), (WEEK, CONTACT_HOURS))
        self.assertEqual((after['contact'], after['answering_phone']), (before['contact'], before['answering_phone']))
        # The record names her own session's actor, never the operator.
        self.assertEqual(after['updated_by'], 'provider:asha')
        record = self.db.value("SELECT jsonb_build_object('actor',actor,'after',after) FROM "
                               'appointment_system.provider_profile_actions WHERE operation_id=' + literal(operation) + ';')
        self.assertEqual(record['actor'], 'provider:asha')
        self.assertEqual(record['after'], {name: after[name] for name in ('hours', 'contact_hours', 'contact', 'answering_phone')})
        # A replay answers what was saved, with the contact lines left out or sent as saved.
        whole = hours_only(WEEK) | {'contact': before['contact'], 'answering_phone': before['answering_phone']}
        for profile in (hours_only(WEEK), whole):
            with self.subTest(profile=sorted(profile)):
                self.assertEqual(self.save(self.asha, 'asha', profile, operation=operation, revision=before['revision']),
                                 answer)
        self.assertEqual(self.revision('asha'), before['revision'] + 1)
        # Sending the saved contact lines is no change of them.
        self.assertEqual(self.save(self.asha, 'asha', whole | {'hours': HOURS})['code'], 'saved')

    def test_a_contact_line_she_sends_must_be_the_saved_one(self):
        self.fill('asha', full_profile())
        before, records = self.row('asha'), self.actions()
        changed_phone = deepcopy(before['contact'])
        changed_phone['phone']['value'] = '+919800000999'
        for change in ({'contact': changed_phone}, {'answering_phone': not before['answering_phone']},
                       {'contact': changed_phone, 'answering_phone': before['answering_phone']}):
            with self.subTest(change=sorted(change)):
                self.assertEqual(self.save(self.asha, 'asha', hours_only(WEEK) | change), {'code': 'not_allowed'})
        self.assertEqual((self.row('asha'), self.actions()), (before, records))

    def test_another_provider_s_profile_answers_as_a_missing_one(self):
        meera, records = self.row('meera'), self.actions()
        for provider in ('meera', 'nobody'):
            with self.subTest(provider=provider):
                self.assertEqual(self.save(self.asha, provider, hours_only(), revision=1), {'code': 'unknown_provider'})
        self.assertEqual(self.save(self.meera, 'asha', hours_only(), revision=self.revision('asha')),
                         {'code': 'unknown_provider'})
        self.assertEqual((self.row('meera'), self.actions()), (meera, records))

    def test_every_refusal_is_the_owner_s_code_and_writes_nothing(self):
        self.fill('asha', full_profile() | {'hours': WEEK})
        before, records = self.row('asha'), self.actions()
        bad_hours = [{'weekday': 9, 'start': '25:00', 'end': '10:00'}]
        cases = (
            ('stale revision', dict(profile=hours_only(), revision=before['revision'] - 1 or 99), 'company_state_changed'),
            ('invalid hours', dict(profile=hours_only(bad_hours)), 'invalid_provider_profile'),
            ('member nobody saves', dict(profile=hours_only() | {'extra': 1}), 'invalid_provider_profile'),
            ('hours missing', dict(profile={'contact_hours': CONTACT_HOURS}), 'invalid_provider_profile'),
            ('not an object', dict(profile=[1]), 'invalid_provider_profile'),
            ('reason with a control character', dict(profile=hours_only(), reason='Hours\nfrom the room'),
             'invalid_provider_profile'),
            # An active, shown person whose complete profile would become incomplete.
            ('incomplete', dict(profile=hours_only([], [])), 'provider_incomplete'),
        )
        for name, change, code in cases:
            with self.subTest(case=name):
                self.assertEqual(self.save(self.asha, 'asha', **change), {'code': code})
        # The same operation again with another body is a changed operation.
        operation = str(uuid4())
        self.assertEqual(self.save(self.asha, 'asha', hours_only(), operation=operation)['code'], 'saved')
        self.assertEqual(self.save(self.asha, 'asha', hours_only(WEEK), operation=operation, revision=before['revision']),
                         {'code': 'company_state_changed'})
        self.assertEqual((self.revision('asha'), self.actions()), (before['revision'] + 1, records + 1))

    def test_a_session_that_is_not_fresh_or_not_hers_saves_nothing(self):
        stale = lease(self.db, role='client_staff', provider='asha', fresh=False)
        before = self.row('asha')
        self.assertEqual(self.save(stale, 'asha', hours_only()), {'code': 'access_unavailable'})
        self.assertEqual(self.save(self.owner, 'asha', hours_only(), role=PROVIDER), {'code': 'access_unavailable'})
        self.assertIn('42501', self.failed(self.statement(self.asha, 'staff_own_profile_save', str(uuid4()), 'asha',
                                                          before['revision'], hours_only(), REASON), COMPANY))
        self.assertEqual(self.row('asha'), before)

    def test_the_owner_s_save_may_leave_out_the_contact_lines_too(self):
        """Review M1 for every role: the company session's save takes a profile without its contact lines and keeps
        them as saved (save_provider_profile, the owner's own path, unchanged otherwise)."""
        self.fill('asha', full_profile())
        before = self.row('asha')
        session, csrf, _, _ = self.owner
        answer = self.db.value('SELECT appointment_system.save_provider_profile(' + ','.join(literal(value) for value in (
            session, csrf, str(uuid4()), 'asha', before['revision'], hours_only(WEEK), REASON)) + ');', role=COMPANY)
        self.assertEqual(answer.get('saved'), True, answer)
        after = self.row('asha')
        self.assertEqual((after['hours'], after['contact'], after['answering_phone']),
                         (WEEK, before['contact'], before['answering_phone']))
        # The company session's own identity: never the operator, never a provider session.
        self.assertNotEqual(after['updated_by'], 'operator')
        self.assertFalse(after['updated_by'].startswith('provider:'))


class ReadLimit(OwnFixture):
    """Build map request M-2: the staff save calls the read's size guard (069) inside its transaction and answers
    `read_too_large` with nothing written."""

    def big(self):
        """CatalogueFixture's document with the website's switches and reviews at their largest and a long week for
        each of twenty more people (three services each): a read the guard refuses."""
        catalogue = json.loads((__import__('pathlib').Path(__file__).parent / 'fixtures' / 'format-3-gains' /
                                'catalogue.json').read_text(encoding='utf-8'))
        document = deepcopy(two_providers()) | deepcopy(catalogue['largest'])
        for n in range(20):
            person = deepcopy(document['providers'][1])
            person.update(id='person-%d' % n, names={'hi': 'व्यक्ति %d जी' % n, 'en': 'Person %d ji' % n})
            person['seller'] = dict(person['seller'], receipt_prefix='P' + chr(65 + n))
            document['providers'].append(person)
            for s in range(3):
                service = deepcopy(document['services'][0])
                service.update(id='person-%d-s%d' % (n, s), provider_id='person-%d' % n,
                               names={'hi': 'सलाह %d-%d' % (n, s), 'en': 'Consultation %d-%d' % (n, s)})
                document['services'].append(service)
        return BusinessSettings.parse(document).document

    def test_a_save_past_the_read_s_limit_answers_read_too_large_and_writes_nothing(self):
        install(self.db, self.declared, self.big())
        self.addCleanup(install, self.db, self.declared, two_providers())
        long_week = [{'weekday': day, 'start': '%02d:00' % (6 + 3 * n), 'end': '%02d:00' % (8 + 3 * n),
                      'start_grace_minutes': 10, 'extra_starts': []} for day in range(7) for n in range(4)]
        long_contact = [{'weekday': day, 'start': '%02d:00' % (7 + 3 * n), 'end': '%02d:00' % (9 + 3 * n)}
                        for day in range(7) for n in range(4)]
        for person in ['meera'] + ['person-%d' % n for n in range(20)]:
            self.fill(person, full_profile() | {'hours': long_week, 'contact_hours': long_contact})
        staff = lease(self.db, role='client_staff', provider='asha')
        self.assertGreater(int(self.db.scalar('SELECT appointment_system.public_read_size();')), 120000)
        before, records = self.row('asha'), self.actions()
        state = 'SELECT revision::text FROM appointment_system.public_read_state;'
        read_before = self.db.scalar(state)
        self.assertEqual(self.save(staff, 'asha', hours_only(long_week)), {'code': 'read_too_large'})
        self.assertEqual((self.row('asha'), self.actions(), self.db.scalar(state)), (before, records, read_before))


class FindOwn(OwnFixture):
    def test_by_reference_her_own_bookings_only_and_never_their_payments(self):
        asha, meera = self.direct('asha', 3), self.direct('meera', 3)
        self.db.sql('SET session_replication_role=replica;INSERT INTO appointment_system.payment_observations(id,booking_id,'
                    'merchant_id,mode,payment_id,provider_order_id,evidence_hash,status,amount_paise,currency,captured) VALUES('
                    'gen_random_uuid(),' + literal(asha['booking']) + ",'accSynthetic','live','pay_Synthetic1',"
                    "'order_Synthetic1','" + 'f' * 64 + "','captured',60000,'INR',true);")
        # And an open payment case: the owner sees its count, she never does (security review 03 S-2).
        self.db.sql('INSERT INTO appointment_system.payment_cases(id,booking_id,event_key,reason) VALUES(gen_random_uuid(),'
                    + literal(asha['booking']) + ',' + literal('synthetic:' + str(uuid4())) + ",'payment_mismatch');")
        owner = self.call(self.owner, 'studio_booking_lookup', asha['reference'])
        self.assertEqual((owner['code'], len(owner['payments']), owner['unresolved_payments']), ('ok', 1, 1))
        own = self.call(self.asha, 'studio_booking_lookup', asha['reference'])
        self.assertEqual((own['code'], own['payments']), ('ok', []))
        self.assertNotIn('unresolved_payments', own)
        # Everything else answers as the owner's (both payment facts set aside: security review 03 S-2).
        payment = ('payments', 'unresolved_payments')
        self.assertEqual({name: value for name, value in own.items() if name not in payment},
                         {name: value for name, value in owner.items() if name not in payment})
        missing = self.call(self.asha, 'studio_booking_lookup', str(uuid4()))
        self.assertEqual(self.call(self.asha, 'studio_booking_lookup', meera['reference']), missing)
        self.assertNotEqual(missing.get('code'), 'ok')
        # Her session through the company login is nobody (the web login has no reach at all: `Grants`).
        self.assertEqual(self.call(self.asha, 'studio_booking_lookup', asha['reference'], role=COMPANY),
                         {'code': 'access_unavailable'})

    def test_a_search_finds_her_own_bookings_before_the_limit_of_fifty(self):
        # Fifty of Meera's bookings start later than Asha's one, so a limit before the provider filter would leave
        # Asha nothing (the search orders by start, latest first).
        mine = self.direct('asha', 2)
        many = [str(uuid4()) for _ in range(50)]
        self.addCleanup(self.forget_all, many)
        self.db.sql('BEGIN;' + ''.join(self.bulk(booking, 'meera', 4 + n) for n, booking in enumerate(many)) + 'COMMIT;')
        accesses = 'SELECT count(*) FROM appointment_system.staff_access_events WHERE what=\'searched\' AND actor=\'provider:asha\';'
        counted = int(self.db.scalar(accesses))
        answer = self.call(self.asha, 'plug_booking_search', None, None, 'Synthetic Visitor')
        self.assertEqual(answer['code'], 'ok')
        self.assertEqual([item['reference'] for item in answer['items']], [mine['reference']])
        self.assertEqual({item['provider_id'] for item in answer['items']}, {'asha'})
        self.assertEqual(int(self.db.scalar(accesses)), counted + 1)
        for mobile, email in (('+919876543212', None), (None, 'visitor@example.test')):
            with self.subTest(mobile=mobile, email=email):
                found = self.call(self.asha, 'plug_booking_search', mobile, email, None)
                self.assertEqual([item['reference'] for item in found['items']], [mine['reference']])
        owner = self.call(self.owner, 'plug_booking_search', None, None, 'Synthetic Visitor')
        self.assertEqual(len(owner['items']), 50)
        self.assertEqual(self.call(self.asha, 'plug_booking_search', None, None, 'xy'), {'code': 'invalid_request'})
        self.assertEqual(self.call(self.owner, 'plug_booking_search', None, None, 'Synthetic', role=PROVIDER),
                         {'code': 'access_unavailable'})

    def test_a_moved_1x_booking_of_hers_is_found_by_reference_and_by_its_new_number(self):
        """Plan §6: a booking moved from 1.x (frozen terms without `settings_version`) and numbered at the move by 069's
        `operator_number_open_bookings` is hers to find like any other; another provider's answers as a missing one."""
        self.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")
        moved = {provider: self.old(provider, days) for provider, days in (('asha', 3), ('meera', 4))}
        self.assertGreaterEqual(self.db.value('SELECT appointment_system.operator_number_open_bookings();',
                                              role='abs_maintenance')['numbered'], 2)
        for item in moved.values():
            item['number'] = self.db.scalar('SELECT booking_number FROM appointment_system.bookings WHERE id=' +
                                            literal(item['booking']) + ';')
            self.assertRegex(item['number'], '^[1-9][0-9]{7}$')
        mine, theirs = moved['asha'], moved['meera']
        by_reference = self.call(self.asha, 'studio_booking_lookup', mine['reference'])
        self.assertEqual((by_reference['code'], by_reference['payments']), ('ok', []))
        by_number = self.call(self.asha, 'studio_booking_by_number', mine['number'])
        self.assertEqual(by_number['code'], 'ok')
        self.assertEqual(self.call(self.asha, 'studio_booking_lookup', theirs['reference']),
                         self.call(self.asha, 'studio_booking_lookup', str(uuid4())))
        self.assertEqual(self.call(self.asha, 'studio_booking_by_number', theirs['number']),
                         self.call(self.asha, 'studio_booking_by_number', '99999999'))
        found = self.call(self.asha, 'plug_booking_search', None, None, 'Synthetic Visitor')
        self.assertEqual([item['reference'] for item in found['items']], [mine['reference']])

    def old(self, provider, days):
        """A booking as a 1.x engine left it (paid online, no `settings_version`, number or language), written
        directly."""
        booked = self.direct(provider, days, method='online')
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.bookings SET service_snapshot="
                    "service_snapshot-'settings_version',booking_number=NULL,language=NULL WHERE id=" +
                    literal(booked['booking']) + ';')
        return booked

    def bulk(self, booking, provider, days):
        """One more booking like CatalogueFixture.book's, as SQL, for a single statement of many."""
        context, request = str(uuid4()), str(uuid4())
        epoch = '(SELECT activation_epoch FROM appointment_system.control_product_state)'
        return (
            'INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES(' +
            literal(context) + ',' + literal(uuid4().hex * 2) + ",clock_timestamp()+interval '1 day'," + epoch + ');'
            'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,'
            'outcome,activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" +
            'c' * 64 + "','committed'," + epoch + ');'
            'INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,'
            'amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,phone,hold_expires_at,receipt_expires_at,'
            'activation_epoch,resource_id,booking_number,language,booking_for) VALUES(' + literal(booking) + ',' +
            literal(request) + ',' + literal(context) + ",'confirmed'," + literal(provider + '-first') +
            ',(SELECT policy_version FROM appointment_system.intake_settings),' +
            literal({'resource_id': provider, 'settings_version': 3, 'name': 'First consultation'}) +
            "::jsonb,60000,'INR'," + literal(later(days)) + '::timestamptz,' + literal(later(days)) +
            "::timestamptz+interval '45 minutes','Asia/Kolkata','Synthetic Visitor','+919800000300',clock_timestamp()," +
            literal(later(days)) + "::timestamptz+interval '30 days'," + epoch + ',' + literal(provider) + ',' +
            literal(str(abs(hash(booking)) % 90000000 + 10000000)) + ",'hi','self');"
            'INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),'
            'id,starts_at,ends_at,resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')

    def forget_all(self, bookings):
        for booking in bookings:
            self.forget(booking)


class DetailOwn(OwnFixture):
    """Security review 03 S-7 (the main agent's decision): in provider scope a booking's receipt leaves out its payment
    facts, in `bookings.detail` (`studio_appointment_detail`) and in `bookings.find` by number (`studio_booking_by_number`),
    as her lookup leaves out its payments (S-2); an owner's keeps them, and the way of paying stays for both."""

    # Every payment fact of the receipt, the payment order's included (`order_state`, `attempted_at`, `resolution`,
    # `resolved_at`: the main agent's MR-39, no exceptions).
    PAYMENT = frozenset({'payment_state', 'captured_paise', 'refunded_paise', 'payment_checked_at', 'order_state',
                         'attempted_at', 'provider_order_id', 'resolution', 'resolved_at', 'paid_at', 'payment_reference'})

    def test_her_receipt_never_shows_its_payment_facts(self):
        asha = self.direct('asha', 3, method='online')
        # As checkout freezes a format 3 booking (facts version 2, 043:120), paid online, with its payment order, a payment
        # seen and an open payment case (its receipt then says `needs_attention`).
        self.db.sql('SET session_replication_role=replica;UPDATE appointment_system.bookings SET service_snapshot='
                    "service_snapshot||'{\"facts_version\":2}'::jsonb WHERE id=" + literal(asha['booking']) + ';'
                    'INSERT INTO appointment_system.payment_observations(id,booking_id,merchant_id,mode,payment_id,'
                    'provider_order_id,evidence_hash,status,amount_paise,currency,captured) VALUES(gen_random_uuid(),' +
                    literal(asha['booking']) + ",'accSynthetic','live','pay_Synthetic2','order_Synthetic2','" + 'f' * 64 +
                    "','captured',60000,'INR',true);"
                    'INSERT INTO appointment_system.payment_orders(booking_id,merchant_id,mode,credential_version,'
                    'provider_order_id,state,attempted_at,resolution,resolved_at) VALUES(' + literal(asha['booking']) +
                    ",'accSynthetic','live','v1','order_Synthetic2','ready',now(),'confirmed',now());"
                    'INSERT INTO appointment_system.payment_cases(id,booking_id,event_key,reason) VALUES(gen_random_uuid(),' +
                    literal(asha['booking']) + ',' + literal('synthetic:' + str(uuid4())) + ",'payment_mismatch');")
        for name, value in (('studio_appointment_detail', asha['claim']), ('studio_booking_by_number', asha['number'])):
            with self.subTest(function=name):
                owner, own = self.call(self.owner, name, value), self.call(self.asha, name, value)
                self.assertEqual((owner['code'], own['code']), ('ok', 'ok'))
                self.assertLessEqual(self.PAYMENT, set(owner['receipt']))
                self.assertEqual(owner['receipt']['payment_state'], 'needs_attention')
                self.assertIsNotNone(owner['receipt']['payment_checked_at'])
                self.assertEqual((owner['receipt']['order_state'], owner['receipt']['provider_order_id'],
                                  owner['receipt']['resolution']), ('ready', 'order_Synthetic2', 'confirmed'))
                self.assertIsNotNone(owner['receipt']['attempted_at'])
                self.assertIsNotNone(owner['receipt']['resolved_at'])
                self.assertEqual(self.PAYMENT & set(own['receipt']), set())
                # The way of paying stays: she knows whether to collect.
                self.assertEqual((own['payment_method'], own['receipt']['payment_method'],
                                  own['receipt']['amount_due_paise']), ('online', 'online', 0))
                # Everything else answers as the owner's.
                self.assertEqual(own['receipt'], {key: item for key, item in owner['receipt'].items()
                                                  if key not in self.PAYMENT})
                self.assertEqual({key: item for key, item in own.items() if key != 'receipt'},
                                 {key: item for key, item in owner.items() if key != 'receipt'})


class CorrectOwn(OwnFixture):
    def test_she_corrects_a_contact_on_her_own_booking(self):
        booked = self.direct('asha', 3)
        operation = str(uuid4())
        answer = self.correct(self.asha, booked['reference'], operation=operation)
        self.assertEqual(answer, {'code': 'contact_corrected', 'revision': 2, 'operation_id': operation,
                                  'reference': booked['reference']})
        self.assertEqual(self.booking(booked['booking']), {'phone': '+919800000101', 'email': 'visitor@example.test',
                                                           'revision': 2})
        self.assertEqual(self.db.scalar('SELECT actor FROM appointment_system.receipt_recoveries WHERE operation_id=' +
                                        literal(operation) + ';'), 'provider:asha')
        self.assertEqual(self.correct(self.asha, booked['reference'], operation=operation), answer)

    def test_another_provider_s_booking_answers_as_missing_before_any_count(self):
        meera = self.direct('meera', 3)
        before, recoveries = self.booking(meera['booking']), self.recoveries()
        missing = self.correct(self.asha, str(uuid4()))
        self.assertEqual(missing, {'code': 'booking_unavailable'})
        # Four tries: more than the three an hour a booking allows, so a count before the filter would show.
        for _ in range(4):
            self.assertEqual(self.correct(self.asha, meera['reference']), missing)
        self.assertEqual((self.booking(meera['booking']), self.recoveries()), (before, recoveries))
        self.assertEqual(self.correct(self.meera, meera['reference'])['code'], 'contact_corrected')
        self.assertEqual(self.correct(self.owner, meera['reference'], revision=2, phone='+919800000102')['code'],
                         'contact_corrected')

    def test_the_owner_s_rules_and_limits_hold_for_her(self):
        booked = self.direct('asha', 3)
        # The proof rule: a booking paid online needs its verified payment.
        online = self.direct('asha', 4, method='online')
        self.assertEqual(self.correct(self.asha, online['reference']), {'code': 'support_verification_unavailable'})
        self.assertEqual(self.correct(self.asha, booked['reference'], payment='pay_Synthetic1'),
                         {'code': 'support_verification_unavailable'})
        # A stale revision, no change, a bad phone.
        self.assertEqual(self.correct(self.asha, booked['reference'], revision=5), {'code': 'revision_changed'})
        self.assertEqual(self.correct(self.asha, booked['reference'], phone='+919876543212'), {'code': 'invalid_change'})
        self.assertEqual(self.correct(self.asha, booked['reference'], phone='98000'), {'code': 'invalid_change'})
        # Chunk 04 (RD-89): the per-phone limit is gone (`test_no_number_counts_any_provider_s_bookings`).
        # Three corrections of one booking an hour, then a wait.
        for revision, phone in ((1, '+919800000201'), (2, '+919800000202'), (3, '+919800000203')):
            self.assertEqual(self.correct(self.asha, booked['reference'], revision=revision, phone=phone)['code'],
                             'contact_corrected')
        self.assertEqual(self.correct(self.asha, booked['reference'], revision=4, phone='+919800000204'),
                         {'code': 'support_wait'})
        # Through the company login her session is nobody.
        self.assertEqual(self.correct(self.asha, booked['reference'], revision=4, role=COMPANY),
                         {'code': 'access_unavailable'})

    def test_no_number_counts_any_provider_s_bookings(self):
        """Chunk 04 (RD-89, plan A2; replaces security review 03 S-1's per-provider count, which RD-80 made void): no
        correction counts a number's open direct bookings, the owner's or hers, so whether a number holds another
        provider's bookings never shows (another provider's booking still answers exactly as a missing one, RD-70)."""
        theirs, hers = '+919800000781', '+919800000782'
        for days in (4, 5):
            self.direct('asha', days, phone=theirs)
        for days in (6, 7):
            self.direct('meera', days, phone=hers)
        mine, target = self.direct('meera', 3), self.direct('asha', 8)
        # The owner: both numbers hold two open direct bookings; both corrections go through.
        for revision, phone in ((1, theirs), (2, hers)):
            answer = self.correct(self.owner, target['reference'], revision=revision, phone=phone)
            self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', revision + 1))
        # Meera: a number holding her own two, then one holding Asha's two.
        for revision, phone in ((1, hers), (2, theirs)):
            answer = self.correct(self.meera, mine['reference'], revision=revision, phone=phone)
            self.assertEqual((answer['code'], answer['revision']), ('contact_corrected', revision + 1))
        self.assertEqual(self.booking(mine['booking'])['phone'], theirs)

    def test_her_correction_queues_exactly_what_an_owner_s_queues(self):
        """The website's message limits (the daily limit, 053's queue_message_row) and the record copies apply to her
        corrections as to the owner's: the same rows are queued, whoever corrects."""
        mine, theirs = self.direct('asha', 3), self.direct('asha', 4)
        self.assertEqual(self.correct(self.asha, mine['reference'])['code'], 'contact_corrected')
        self.assertEqual(self.correct(self.owner, theirs['reference'])['code'], 'contact_corrected')

        def queued(booking):
            return self.db.value(
                "SELECT jsonb_build_object('delivery',(SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role,"
                "booking_revision) ORDER BY kind,recipient_role,booking_revision),'[]') FROM appointment_system.delivery_jobs "
                'WHERE booking_id=' + literal(booking) + "),'messages',(SELECT coalesce(jsonb_agg(jsonb_build_array(kind,"
                "channel,state,not_sent_reason) ORDER BY kind,channel,state),'[]') FROM appointment_system.message_jobs "
                'WHERE booking_id=' + literal(booking) + '));')
        self.assertEqual(queued(mine['booking']), queued(theirs['booking']))
        self.assertIn(['booking_ack', 'client', 2], queued(mine['booking'])['delivery'])


class LinkOwn(OwnFixture):
    def test_only_her_calendar_and_only_while_it_needs_approving_again(self):
        self.assertEqual(self.link(self.asha), {'code': 'not_allowed'})  # never connected: not hers to start
        grant = self.grant('calendar_asha')
        self.assertEqual(self.link(self.asha), {'code': 'not_allowed'})  # connected and well
        for state in ({'error': 'google_reconnect_required'}, {'revoked': "clock_timestamp()-interval '1 minute'"},
                      {'expires': "clock_timestamp()-interval '1 minute'"}):
            with self.subTest(state=state):
                self.db.sql('DELETE FROM appointment_system.google_resource_connect_links;')
                self.db.sql('UPDATE appointment_system.google_resources SET grant_id=NULL;'
                            'DELETE FROM appointment_system.google_resource_grants WHERE id=' + literal(grant) + ';')
                grant = self.grant('calendar_asha', **state)
                operation = str(uuid4())
                answer = self.link(self.asha, operation=operation)
                self.assertEqual((answer['code'], answer['id']), ('ok', operation))
                self.assertEqual(self.db.scalar('SELECT parent_digest FROM appointment_system.google_resource_connect_links '
                                                'WHERE id=' + literal(operation) + ';'), self.asha[0])
        self.grant('calendar_meera', error='google_reconnect_required')
        made = self.links()
        for resource in ('calendar_meera', 'client_sheet', 'agency_sheet', 'calendar', 'nothing'):
            with self.subTest(resource=resource):
                self.assertEqual(self.link(self.asha, resource), {'code': 'google_consent_unavailable'})
        self.assertEqual(self.links(), made)

    def test_a_replay_answers_the_saved_link_and_a_changed_one_is_refused(self):
        self.grant('calendar_asha', error='google_reconnect_required')
        operation = str(uuid4())
        first = self.link(self.asha, operation=operation)
        self.assertEqual(self.link(self.asha, operation=operation), first)
        for change in ({'body': 'f' * 64}, {'access': 'b' * 64}):
            with self.subTest(change=sorted(change)):
                self.assertEqual(self.link(self.asha, operation=operation, **change), {'code': 'company_state_changed'})
        # Her operation through Meera's session (another parent) is a changed operation, never her link.
        self.grant('calendar_meera', error='google_reconnect_required')
        self.assertEqual(self.link(self.meera, 'calendar_meera', operation=operation), {'code': 'company_state_changed'})
        self.assertEqual(self.links(), 1)

    def test_inputs_freshness_and_logins(self):
        self.grant('calendar_asha', error='google_reconnect_required')
        for change in ({'operation': '00000000-0000-0000-0000-000000000000'}, {'access': 'x'}, {'body': 'y'},
                       {'reason': 'Hi'}, {'reason': 'Reconnect\nnow'}):
            with self.subTest(change=sorted(change)):
                self.assertEqual(self.link(self.asha, **change), {'code': 'google_consent_unavailable'})
        stale = lease(self.db, role='client_staff', provider='asha', fresh=False)
        self.assertEqual(self.link(stale), {'code': 'access_unavailable'})
        self.assertEqual(self.link(self.owner, role=PROVIDER), {'code': 'access_unavailable'})
        self.assertIn('42501', self.failed(self.statement(self.asha, 'staff_resource_connect_link', str(uuid4()),
                                                          'calendar_asha', 'Reconnect from the room', ACCESS, BODY), COMPANY))
        self.assertEqual(self.links(), 0)

    def consent(self, operation, access=ACCESS):
        """The approval page's start (`start_connect_resource_consent`) and Google's answer (the same Google account as
        her stopped connection's), consumed and staged."""
        attempt, state, browser = str(uuid4()), uuid4().hex * 2, uuid4().hex * 2
        saved = self.db.value('SELECT appointment_system.start_connect_resource_consent(' + ','.join(literal(value) for value in (
            operation, access, attempt, state, browser, 'encrypted-attempt' * 20, str(uuid4()), CLIENT)) + ');', role=COMPANY)
        self.assertEqual(saved['resource'], 'calendar_asha')
        consumed = self.db.value("SELECT appointment_system.consume_resource_consent('company'," + literal(state) + ',' +
                                 literal(browser) + ');', role=COMPANY)
        self.assertEqual(consumed['id'], attempt)
        self.assertEqual(self.db.scalar("SELECT appointment_system.stage_resource_consent('company'," + literal(attempt) + ',' +
                                        literal(state) + ",'synthetic-subject'," + literal(NOTIFY['asha']) + ',' +
                                        literal('encrypted-grant' * 20) + ',' + literal(sorted(RESOURCE_SCOPES['calendar'])) +
                                        '::jsonb,NULL);', role=COMPANY), 't')
        return attempt

    def test_her_link_runs_the_approval_page_and_is_installed_with_her_own_session(self):
        self.grant('calendar_asha', error='google_reconnect_required')
        operation = str(uuid4())
        self.assertEqual(self.link(self.asha, operation=operation)['code'], 'ok')
        context = self.db.value('SELECT appointment_system.connect_resource_link_context(' + literal(operation) + ',' +
                                literal(ACCESS) + ');', role=COMPANY)
        self.assertEqual(context, {'resource': 'calendar_asha', 'client_id': CLIENT, 'owner_email': NOTIFY['asha']})
        attempt = self.consent(operation)
        found = self.db.value('SELECT appointment_system.plug_attempt_lease(' + literal(attempt) + ');', role=COMPANY)
        self.assertEqual((found['role'], found['scope'], found['provider_id'], found['session_digest']),
                         ('client_staff', 'provider', 'asha', self.asha[0]))
        finish = 'SELECT appointment_system.finish_resource_consent(\'company\',{},{},' + literal(attempt) + ');'
        # Meera's session, or Asha's with another CSRF value, installs nothing.
        self.assertEqual(self.db.value(finish.format(literal(self.meera[0]), literal(self.meera[1])), role=COMPANY),
                         {'code': 'consent_unavailable'})
        self.assertIn('P0401', self.failed(finish.format(literal(self.asha[0]), literal('9' * 64)), COMPANY))
        installed = self.db.value(finish.format(literal(self.asha[0]), literal(self.asha[1])), role=COMPANY)
        self.assertEqual(installed, {'code': 'saved', 'resource': 'calendar_asha'})
        self.assertEqual(self.call(self.asha, 'staff_own_profile')['calendar'],
                         {'resource': 'calendar_asha', 'connected': True, 'reconnect_required': False})

    def test_her_session_parents_nothing_but_her_own_calendar(self):
        """resource_parent's provider branch (070): the company login's other consumers given her session as a parent
        reach only her calendar, and only while she is live; a company session answers as before."""
        session, csrf, _, _ = self.asha
        issue = ('SELECT appointment_system.issue_resource_connect_link(' + literal(session) + ',' + literal(csrf) +
                 ',gen_random_uuid(),{},' + "'Connect from the room'," + literal(ACCESS) + ',' + literal(BODY) + ');')
        for resource in ('calendar_meera', 'client_sheet', 'agency_sheet'):
            with self.subTest(resource=resource):
                self.assertIn('P0401', self.failed(issue.format(literal(resource)), COMPANY))
        self.assertIn('P0401', self.failed(issue.replace(literal(csrf), literal('9' * 64)).format(literal('calendar_asha')),
                                           COMPANY))
        stale = lease(self.db, role='client_staff', provider='asha', fresh=False)
        self.assertIn('P0401', self.failed(issue.replace(literal(session), literal(stale[0])).replace(
            literal(csrf), literal(stale[1])).format(literal('calendar_asha')), COMPANY))

    def test_her_links_end_with_her_lease(self):
        self.grant('calendar_asha', error='google_reconnect_required')
        operation = str(uuid4())
        self.link(self.asha, operation=operation)
        lease_id = self.db.scalar('SELECT id FROM appointment_system.plug_leases WHERE session_digest=' +
                                  literal(self.asha[0]) + ';')
        self.db.scalar('SELECT appointment_system.plug_close_lease(' + literal(lease_id) + ",'signed_out');")
        self.assertIsNone(self.db.value('SELECT appointment_system.connect_resource_link_context(' + literal(operation) +
                                        ',' + literal(ACCESS) + ');', role=COMPANY))


class NotLive(OwnFixture):
    """Review S3: a person the master has not made live (`draft`) reads, and writes nothing."""
    status = 'draft'

    def setUp(self):
        super().setUp()
        document = deepcopy(two_providers())
        document['providers'][1].update(status=self.status, shown=False)
        install(self.db, self.declared, BusinessSettings.parse(document).document)
        self.addCleanup(install, self.db, self.declared, two_providers())
        self.meera = lease(self.db, role='client_staff', provider='meera')

    def test_a_person_not_live_reads_her_own_and_writes_nothing(self):
        self.assertEqual(self.call(self.meera, 'staff_own_profile')['provider']['status'], self.status)
        before, records = self.row('meera'), self.actions()
        self.assertEqual(self.save(self.meera, 'meera', hours_only()), {'code': 'not_allowed'})
        self.assertEqual((self.row('meera'), self.actions()), (before, records))
        booked = self.direct('meera', 3)
        self.assertEqual(self.correct(self.meera, booked['reference']), {'code': 'not_allowed'})
        self.assertEqual(self.booking(booked['booking'])['revision'], 1)
        self.grant('calendar_meera', error='google_reconnect_required')
        self.assertEqual(self.link(self.meera, 'calendar_meera'), {'code': 'not_allowed'})
        self.assertEqual(self.call(self.meera, 'studio_booking_lookup', booked['reference'])['code'], 'ok')


class Archived(NotLive):
    """Plan §6: a person the master has archived has left the website; her session is nobody (`staff_scope`, 060), so
    her key reads nothing and writes nothing."""
    status = 'archived'

    def test_a_person_not_live_reads_her_own_and_writes_nothing(self):
        before, records = self.row('meera'), self.actions()
        booked = self.direct('meera', 3)
        self.grant('calendar_meera', error='google_reconnect_required')
        nobody = {'code': 'access_unavailable'}
        for name, value in (('her profile', self.call(self.meera, 'staff_own_profile')),
                            ('her hours', self.save(self.meera, 'meera', hours_only())),
                            ('by reference', self.call(self.meera, 'studio_booking_lookup', booked['reference'])),
                            ('a search', self.call(self.meera, 'plug_booking_search', None, None, 'Synthetic Visitor')),
                            ('a correction', self.correct(self.meera, booked['reference'])),
                            ('her link', self.link(self.meera, 'calendar_meera'))):
            with self.subTest(name=name):
                self.assertEqual(value, nobody)
        self.assertEqual((self.row('meera'), self.actions(), self.booking(booked['booking'])['revision'], self.links()),
                         (before, records, 1, 0))


class ThroughTheStore(OwnFixture):
    """Build map §7.4 (review M2): the provider store's 070 methods (`storage.py`) carry every refusal back as a code,
    never as a database error (the store turns any other error into `503`)."""

    def store(self):
        from .sql_store import IsolatedStore
        return IsolatedStore(self.db, PROVIDER)

    def test_every_refusal_of_the_save_is_a_code(self):
        store = self.store()
        session, _, client, place = self.asha
        self.fill('asha', full_profile())
        revision = self.revision('asha')

        def save(provider='asha', expected=None, profile=None):
            return store.staff_own_profile_save(session, client, place, str(uuid4()), provider,
                                                revision if expected is None else expected,
                                                hours_only() if profile is None else profile, REASON)
        changed = deepcopy(self.row('asha')['contact'])
        changed['phone']['value'] = '+919800000999'
        bad_hours = [{'weekday': 9, 'start': '25:00', 'end': '10:00'}]
        for case, value, code in (('stale', save(expected=revision - 1 or 99), 'company_state_changed'),
                                  ('invalid', save(profile=hours_only(bad_hours)), 'invalid_provider_profile'),
                                  ('incomplete', save(profile=hours_only([], [])), 'provider_incomplete'),
                                  ('another provider', save(provider='meera'), 'unknown_provider'),
                                  ('a contact line', save(profile=hours_only() | {'contact': changed}), 'not_allowed')):
            with self.subTest(case=case):
                self.assertEqual(value, {'code': code})
        self.assertEqual(store.staff_own_profile_save('0' * 64, client, place, str(uuid4()), 'asha', revision,
                                                      hours_only(), REASON), {'code': 'access_unavailable'})
        self.assertEqual(self.revision('asha'), revision)
        self.assertEqual(save(profile=hours_only(WEEK))['code'], 'saved')
        self.assertEqual(store.staff_own_profile(session, client, place)['profile']['hours'], WEEK)

    def test_the_read_s_limit_through_the_store(self):
        install(self.db, self.declared, ReadLimit.big(self))
        self.addCleanup(install, self.db, self.declared, two_providers())
        long_week = [{'weekday': day, 'start': '%02d:00' % (6 + 3 * n), 'end': '%02d:00' % (8 + 3 * n),
                      'start_grace_minutes': 10, 'extra_starts': []} for day in range(7) for n in range(4)]
        long_contact = [{'weekday': day, 'start': '%02d:00' % (7 + 3 * n), 'end': '%02d:00' % (9 + 3 * n)}
                        for day in range(7) for n in range(4)]
        for person in ['meera'] + ['person-%d' % n for n in range(20)]:
            self.fill(person, full_profile() | {'hours': long_week, 'contact_hours': long_contact})
        session, _, client, place = staff = lease(self.db, role='client_staff', provider='asha')
        self.assertEqual(self.store().staff_own_profile_save(session, client, place, str(uuid4()), 'asha',
                                                             self.revision('asha'), hours_only(long_week), REASON),
                         {'code': 'read_too_large'})
        self.assertEqual(self.call(staff, 'staff_own_profile')['code'], 'ok')

    def test_the_search_and_the_link_through_the_store(self):
        store = self.store()
        session, _, client, place = self.asha
        mine = self.direct('asha', 3)
        self.direct('meera', 3)
        found = store.plug_booking_search(session, client, place, None, None, 'Synthetic Visitor')
        self.assertEqual([item['reference'] for item in found['items']], [mine['reference']])
        self.assertEqual(store.plug_booking_search(session, client, place, None, None, 'xy'), {'code': 'invalid_request'})
        self.assertEqual(store.staff_resource_connect_link(session, client, place, str(uuid4()), 'calendar_asha',
                                                           'Reconnect from the room', ACCESS, BODY), {'code': 'not_allowed'})
        self.grant('calendar_asha', error='google_reconnect_required')
        operation = str(uuid4())
        self.assertEqual(store.staff_resource_connect_link(session, client, place, operation, 'calendar_meera',
                                                           'Reconnect from the room', ACCESS, BODY),
                         {'code': 'google_consent_unavailable'})
        linked = store.staff_resource_connect_link(session, client, place, operation, 'calendar_asha',
                                                   'Reconnect from the room', ACCESS, BODY)
        self.assertEqual((linked['code'], linked['id']), ('ok', operation))


class Grants(OwnFixture):
    def test_who_may_call_what(self):
        def may(role, signature):
            return self.db.scalar('SELECT has_function_privilege(' + literal(role) + ',' + literal('appointment_system.' +
                                                                                                    signature) + ",'EXECUTE');")
        provider_only = ('staff_own_profile(text,text,text)',
                         'staff_own_profile_save(text,text,text,uuid,text,bigint,jsonb,text)',
                         'staff_resource_connect_link(text,text,text,uuid,text,text,text,text)')
        both = ('studio_booking_lookup(text,text,text,uuid)', 'plug_booking_search(text,text,text,text,text,text)',
                'studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)')
        internal = ('save_provider_profile_body(text,text,text,uuid,text,bigint,jsonb,text)',
                    'resource_parent(text,text,text,text,text,boolean)',
                    'entry_studio_booking_lookup(text,text,text,uuid)',
                    'entry_studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)')
        for signatures, expected in ((provider_only, ('f', 't', 'f')), (both, ('t', 't', 'f')), (internal, ('f', 'f', 'f'))):
            for signature in signatures:
                with self.subTest(signature=signature):
                    self.assertEqual((may(COMPANY, signature), may(PROVIDER, signature), may(WEB, signature)), expected)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
                                        "AND proname IN ('staff_own_profile','staff_own_profile_save',"
                                        "'staff_resource_connect_link') AND prosecdef "
                                        "AND proowner='appointment_system_owner'::regrole;"), '3')
        # The catalogue rows (070's data) are the Python catalogue's.
        rows = self.db.value("SELECT jsonb_object_agg(name,jsonb_build_array(scope,roles)) FROM appointment_system.plug_actions "
                             "WHERE name IN ('bookings.correct_contact','hours.read','hours.save','connections.link');")
        self.assertEqual(rows, {name: ['any', ['master', 'client_owner', 'client_staff']]
                                for name in ('bookings.correct_contact', 'hours.read', 'hours.save', 'connections.link')})


class Opening(leases.PlugFixture):
    """`plug_open`'s staff rules of 070 in the database alone (build map §7.4; review M1, S2, S3)."""

    def setUp(self):
        super().setUp()
        clear = ('UPDATE appointment_system.google_resources SET grant_id=NULL;'
                 'DELETE FROM appointment_system.google_resource_grants;'
                 "DELETE FROM appointment_system.google_resources WHERE resource IN ('calendar_asha','calendar_meera');")
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600,requests_per_hour=6000;' + clear)
        self.addCleanup(self.db.sql, clear)

    def two(self, **meera):
        document = deepcopy(self.document)
        document['providers'].append(deepcopy(document['providers'][0]) | {'id': 'meera'} | meera)
        return document

    def staff(self, action, *, provider='asha', **given):
        return self.open(role='client_staff', provider=provider, action=action, grants=leases.ALL, sub=str(uuid4()),
                         sid=leases.hexdigest(), digest=leases.hexdigest(), **given)['code']

    def calendar(self, resource, **state):
        grant_id = str(uuid4())
        # A link or attempt left on this resource by an earlier module would hold its row (the foreign keys).
        self.db.sql(''.join('DELETE FROM appointment_system.' + table + ' WHERE resource=' + literal(resource) + ';' for table in
                            ('google_resource_connect_links', 'google_resource_owner_links', 'google_resource_attempts')))
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format,grant_expires_at,revoked_at,last_error_code) VALUES(' +
                    literal(grant_id) + ",'doctor-" + resource[9:] + "','x@example.test','synthetic-subject'," + literal(leases.CLIENT) +
                    ',ARRAY[' + literal(resource) + '],' + literal(leases.CALENDAR_SCOPES) + '::jsonb,' + literal('x' * 120) +
                    ",'v1',clock_timestamp()+interval '1 day',NULL," + literal(state.get('error')) + ');'
                    'DELETE FROM appointment_system.google_resources WHERE resource=' + literal(resource) + ';'
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,'
                    'grant_id) VALUES(' + literal(resource) + ",'x@example.test'," + literal(leases.CLIENT) + ',' +
                    literal('{' + leases.CLIENT + '}') + '::text[],' + literal(grant_id) + ');')

    def book(self, provider):
        booked = CatalogueFixture.book(self, provider, 3)
        return self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booked['booking']) + ';')

    forget = CatalogueFixture.forget

    def test_hours_save_her_own_person_and_only_her_hours(self):
        self.with_document(self.two())
        saved = self.saved_profile()
        partial = {'hours': [{'weekday': 1, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 10,
                              'extra_starts': []}], 'contact_hours': saved['contact_hours']}
        revision = self.saved_revision('asha')
        self.assertEqual(self.staff('hours.save', document=partial, profile_provider='asha', revision=revision), 'ok')
        self.assertEqual(self.staff('hours.save', document=dict(saved, **partial), profile_provider='asha',
                                    revision=revision), 'ok')
        for provider in ('meera', 'nobody'):
            with self.subTest(provider=provider):
                self.assertEqual(self.staff('hours.save', document=partial, profile_provider=provider,
                                            revision=self.saved_revision('meera')), 'not_allowed')
        phone = dict(saved['contact'], phone={'shown': True, 'value': '+919800000002'})
        self.assertEqual(self.staff('hours.save', document=dict(partial, contact=phone), profile_provider='asha',
                                    revision=revision), 'not_allowed')
        self.assertEqual(self.staff('hours.save', document=dict(partial, answering_phone=not saved['answering_phone']),
                                    profile_provider='asha', revision=revision), 'not_allowed')
        # Review M1 for every role: a client owner's hours.save may leave out the contact lines too.
        self.assertEqual(self.open(action='hours.save', document=partial, profile_provider='asha', revision=revision,
                                   sub=str(uuid4()), sid=leases.hexdigest(), digest=leases.hexdigest())['code'], 'ok')
        self.assertEqual(self.staff('hours.read'), 'ok')

    def test_a_correction_only_on_a_booking_of_her_own(self):
        self.with_document(self.two())
        hers, theirs = self.book('asha'), self.book('meera')
        operation = {'operation': str(uuid4())}
        self.assertEqual(self.staff('bookings.correct_contact', reference=hers, **operation), 'ok')
        for reference in (theirs, str(uuid4()), None):
            with self.subTest(reference=reference):
                self.assertEqual(self.staff('bookings.correct_contact', reference=reference, **operation), 'not_allowed')
        self.assertEqual(self.staff('bookings.correct_contact', provider='meera', reference=theirs, **operation), 'ok')

    def test_a_link_only_for_her_calendar_while_it_needs_approving_again(self):
        self.with_document(self.two())
        given = {'operation': str(uuid4())}
        self.assertEqual(self.staff('connections.link', resource='calendar_asha', **given), 'not_allowed')
        self.calendar('calendar_asha')
        self.assertEqual(self.staff('connections.link', resource='calendar_asha', **given), 'not_allowed')
        self.calendar('calendar_asha', error='google_reconnect_required')
        self.calendar('calendar_meera', error='google_reconnect_required')
        # Unlike a client owner's, her link does not need a website of one person.
        self.assertEqual(self.staff('connections.link', resource='calendar_asha', **given), 'ok')
        for resource in ('calendar_meera', 'client_sheet', 'agency_sheet', 'calendar', None):
            with self.subTest(resource=resource):
                self.assertEqual(self.staff('connections.link', resource=resource, **given), 'not_allowed')
        self.assertEqual(self.staff('connections.link', resource='calendar_asha', reference=str(uuid4()), **given),
                         'not_allowed')

    def test_a_one_person_website_s_staff_key_and_its_owner_key(self):
        """Plan §6 (RD-61): on a website of one person (this fixture's document) a team member's key reaches her four
        things and nothing more, and the client owner's key is unchanged (its link for that person's stopped calendar)."""
        self.assertEqual([item['id'] for item in self.document['providers']], ['asha'])
        saved, revision = self.saved_profile(), self.saved_revision('asha')
        given = {'operation': str(uuid4())}
        self.assertEqual(self.staff('hours.read'), 'ok')
        self.assertEqual(self.staff('hours.save', document={'hours': saved['hours'], 'contact_hours': saved['contact_hours']},
                                    profile_provider='asha', revision=revision), 'ok')
        self.assertEqual(self.staff('bookings.correct_contact', reference=self.book('asha'), **given), 'ok')
        self.assertEqual(self.staff('bookings.find'), 'ok')
        self.calendar('calendar_asha', error='google_reconnect_required')
        self.assertEqual(self.staff('connections.link', resource='calendar_asha', **given), 'ok')
        for action in ('fees.read', 'website.read', 'inquiries.list', 'payments.list', 'connections.finish'):
            with self.subTest(action=action):
                self.assertEqual(self.staff(action), 'not_allowed')
        owner = {'sub': str(uuid4()), 'sid': leases.hexdigest(), 'digest': leases.hexdigest()}
        self.assertEqual(self.open(action='connections.link', resource='calendar_asha', **given, **owner)['code'], 'ok')
        self.assertEqual(self.open(action='hours.save', document=saved, profile_provider='asha',
                                   revision=self.saved_revision('asha'), **owner)['code'], 'ok')

    def test_a_person_not_live_reads_and_writes_nothing(self):
        self.with_document(self.two(status='draft', shown=False))
        self.assertEqual(self.staff('bookings.range', provider='meera'), 'ok')
        self.assertEqual(self.staff('hours.read', provider='meera'), 'ok')
        writes = (('bookings.move', {'claim': str(uuid4()), 'operation': str(uuid4())}),
                  ('bookings.close_time', {'resource': 'meera', 'operation': str(uuid4())}),
                  ('hours.save', {'document': {'hours': [], 'contact_hours': []}, 'profile_provider': 'meera',
                                  'revision': self.saved_revision('meera')}),
                  ('connections.link', {'resource': 'calendar_meera', 'operation': str(uuid4())}))
        for action, given in writes:
            with self.subTest(action=action):
                self.assertEqual(self.staff(action, provider='meera', **given), 'not_allowed')
        self.assertEqual(self.staff('bookings.close_time', resource='asha', operation=str(uuid4())), 'ok')


if __name__ == '__main__':
    unittest.main()
