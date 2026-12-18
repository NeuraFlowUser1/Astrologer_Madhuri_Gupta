"""The conversion on a real database (contract docs/settings-conversion.md §2, §8): free starts equal, rows kept.

For each conversion fixture: its saved version 1 or 2 document is the saved document, as the move's step 5 leaves it;
the bookings and the closure the version 1/2 engine made for it are there; the free starts that engine offered for every
service and each of 60 days are known; the conversion is saved in one transaction on the maintenance login through
G10's operator saves and G8's account adoption (066); then `available_times` is read. The format 3 engine must offer
exactly the same free starts per service and day, and the bookings, claims and closures must come through unchanged.
The other tests prove the saves' own rules: the operator saves are the maintenance login's only, a replay answers
again, and a refused save leaves nothing behind.

Chunk 03 (plan §8.2 item 1, 073; map row V-8): 073 dropped the version 1 and 2 checkout, closure and free starts that
made the bookings and read `before`. The bookings, their payments and the closure, and the free starts that engine then
offered, were captured from it before 073 (on 071, through this module's own code; shapes `conversion-<fixture>` in
`tests/fixtures/old-rows/`, one per weekday turn of the saved document) and are written by the old-row fixture
(`tests/old_rows.py` `OldRows.write_aligned`) for today's weekday. The step 6 save, the conversion and the format 3
engine under test are today's. The same rule on real 1.x-made databases is `tests/test_move_from_1x.py`'s.
"""
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from appointment_system.google_oauth import RESOURCE_SCOPES
# Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads format 3 only; a version 1 or 2 document's canonical form
# comes from the move's reader `tools/format3/legacy.py` (moved unchanged).
from tools.format3 import legacy
from tools.checks.sql_target import literal
from tools.format3.convert import convert

from appointment_system.serialization import fingerprint

from .old_rows import OldRows, free_starts, turned
from .sql_settings_v3 import SettingsV3Fixture
from .test_sql_staff import CLIENT, StaffFixture

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
DAYS = 60
REASON = 'Settings moved to format 3'
GOOGLE_CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'


def case(name):
    return json.loads((FIXTURES / (name + '.json')).read_text())


class ConvertedSite(StaffFixture):
    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;TRUNCATE appointment_system.message_packs CASCADE;'
                    'TRUNCATE appointment_system.provider_payment_accounts CASCADE;'
                    'TRUNCATE appointment_system.resource_closure_actions,appointment_system.booking_refund_items;'
                    'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;'
                    'DELETE FROM appointment_system.google_resources;DELETE FROM appointment_system.google_resource_grants;')
        self.installation = self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        # Chunk 03: the fixture's bootstrap is format 3 since lane VR (`BookingFixture`), and its own clean-up puts the
        # format 3 twin back, so the version 1 document this module once restored after each test is no longer needed.
        self.old = OldRows(self.db)
        self.site = 'conversion-one-provider-meet-five'

    def set_policy(self, spec):
        """A version 1 or 2 document is saved directly, as the move's step 5 leaves the website: its saved 1.x document,
        no provider rows, and the installation's one payment account as 1.x left it (`OldRows.site_account`, from the
        captured shape). Chunk 03: 073 dropped `configure_payment_account`, which `BookingFixture`'s older branch called.
        Session 07 (plan chunk 07 §6.3): that branch is gone, so this module tells the formats apart itself. A format 3
        document is `BookingFixture`'s."""
        if spec.get('version') == 3:
            return super().set_policy(spec)
        self.version = fingerprint(spec)
        SettingsV3Fixture.forget_meet_calendars(self)
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;')
        SettingsV3Fixture.use(self, spec, rows=False)
        account = self.old.site_account(self.site)
        self.account = {'merchant_id': account['merchant_id'], 'mode': account['payment_mode'],
                        'credential_version': account['credential_version']}

    def calendar(self, resource):
        """A working calendar grant for one resource (the website's own `calendar` for G7's `default`)."""
        grant = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format) VALUES(' + literal(grant) + ",'client',"
                    "'practice@example.test','synthetic-owner'," + literal(GOOGLE_CLIENT) + ',ARRAY[' + literal(resource) +
                    '],' + literal(sorted(RESOURCE_SCOPES['calendar'])) + '::jsonb,' + literal('synthetic-encrypted' * 20) +
                    ",'v2');INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,"
                    "grant_id) VALUES(" + literal(resource) + ",'practice@example.test'," + literal(CLIENT) +
                    ',ARRAY[]::text[],' + literal(grant) + ') ON CONFLICT (resource) DO UPDATE SET grant_id=EXCLUDED.grant_id;')

    def free_starts(self, services):
        """Every service's answer for each of 60 days, as the web login reads it: the slots' starts, or the refusal."""
        answer = self.db.value(
            "SELECT jsonb_object_agg(s||' '||d::date,CASE WHEN a ? 'slots' THEN (SELECT coalesce(jsonb_agg(x->>'starts_at' "
            "ORDER BY x->>'starts_at'),'[]'::jsonb) FROM jsonb_array_elements(a->'slots') x) ELSE a->'code' END) "
            'FROM jsonb_array_elements_text(' + literal(services) + "::jsonb) s CROSS JOIN generate_series((clock_timestamp() AT TIME ZONE "
            "'Asia/Kolkata')::date+1,(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+" + str(DAYS) +
            ",interval '1 day') d CROSS JOIN LATERAL (SELECT appointment_system.available_times(s,d::date,1) a) x;",
            role='appointment_system_web')
        return {key: [datetime.fromisoformat(t).isoformat() for t in value] if isinstance(value, list) else value
                for key, value in answer.items()}

    def kept_rows(self):
        return self.db.value(
            "SELECT jsonb_build_object('bookings',(SELECT jsonb_agg(jsonb_build_array(id,state,resource_id,starts_at,"
            "amount_paise,payment_method) ORDER BY id) FROM appointment_system.bookings),'claims',(SELECT jsonb_agg("
            'jsonb_build_array(id,booking_id,resource_id,starts_at,ends_at,released_at) ORDER BY id) FROM '
            'appointment_system.slot_claims));')

    def save(self, made, providers, *, adopt):
        """The move's one transaction (tools/install/move.py step 6), on the maintenance login."""
        statements = ['SELECT appointment_system.operator_save_settings(' + literal(str(uuid4())) + ',' +
                      literal(made.document) + '::jsonb,' + literal(REASON) + ');']
        statements += ['SELECT appointment_system.operator_save_profile(' + literal(str(uuid4())) + ',' + literal(p) + ',' +
                       literal(made.profiles[p]) + '::jsonb,' + literal(REASON) + ');' for p in providers]
        statements.append('SELECT appointment_system.operator_save_pack(' + literal(made.pack) + '::jsonb,' +
                          literal(REASON) + ');')
        statements += ['SELECT appointment_system.operator_adopt_site_account(' + literal(p) + ');' for p in adopt]
        self.db.sql('BEGIN;' + ''.join(statements) + 'COMMIT;', role='abs_maintenance')

    def test_account(self):
        """A live account is adopted only on a production installation (049); this target's installation is `test`, so
        its one account is the test mode's. Booking stays open to the web login through the product switch."""
        self.db.sql("UPDATE appointment_system.intake_settings SET public_open=false,payment_mode='test';")

    def prove(self, name, providers, *, adopt):
        """The capture (on 071, `checks/x2/capture_old_rows.py`) ran this method's earlier body: two paid bookings (the
        clinic's at the clinic, unpaid) at the 1st and 8th free starts of the document with its email code off, through
        the version 1/2 checkout, order and payment; a two-hour closure at the 12th (version 1: the claim 1.x's
        `studio_calendar_close` writes, 001:805; version 2: the staff closure of the clinic's first doctor); then
        `before` read with the saved document and this module's own account. Those rows and that read are written here."""
        fixture = case(name)
        saved = legacy.parse(fixture['saved'])
        self.site = 'conversion-' + name
        written = self.old.write_aligned(self.site)
        self.assertEqual(written['saved'], turned(saved, written['turn']))
        self.set_policy(saved)
        self.test_account()
        services = [s['id'] for s in saved['services']]
        before, rows = free_starts(written['reads']), self.kept_rows()
        self.assertTrue(any(isinstance(v, list) and v for v in before.values()))
        self.assertEqual(len(rows['bookings']), 2)
        self.assertEqual(sorted(row[0] for row in rows['bookings']), sorted(written['bookings']))
        self.assertEqual(sum(row[1] is None for row in rows['claims']), 1)
        upcoming = {p: int(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE state='confirmed' AND "
                                          'starts_at>clock_timestamp() AND resource_id=' + literal(p) + ';')) for p in providers}
        conversion = convert(saved, self.installation, fixture['facts'],
                             counts=dict(fixture['counts'], upcoming_bookings={p: n for p, n in upcoming.items() if n}),
                             provider_login='abs_provider')
        self.save(conversion, providers, adopt=adopt)
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), conversion.document)
        after = self.free_starts(services)
        self.assertEqual(sorted(after), sorted(before))
        for key in sorted(before):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.kept_rows(), rows)
        for provider in providers:
            row = self.db.value('SELECT jsonb_build_object(\'hours\',hours,\'contact\',contact,\'revision\',revision) FROM '
                                'appointment_system.provider_profiles WHERE provider_id=' + literal(provider) + ';')
            self.assertEqual((row['hours'], row['contact']),
                             (conversion.profiles[provider]['hours'], conversion.profiles[provider]['contact']))
        self.assertEqual(self.db.scalar('SELECT digest FROM appointment_system.message_packs ORDER BY revision DESC LIMIT 1;'),
                         conversion.pack['digest'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.provider_payment_accounts WHERE state='active';"),
                         str(len(adopt)))
        return conversion, before

    def test_one_provider_meet_six_services_offers_the_same_free_starts(self):
        self.calendar('calendar')
        self.prove('one-provider-meet-six', ['default'], adopt=['default'])

    def test_one_provider_meet_five_services_offers_the_same_free_starts(self):
        self.calendar('calendar')
        self.prove('one-provider-meet-five', ['default'], adopt=['default'])

    def test_the_clinic_offers_the_same_free_starts_per_doctor(self):
        self.db.sql("UPDATE appointment_system.installation SET specification=specification||'{\"resource_notifications\":"
                    "{\"doctor-one\":\"one@clinic.example.test\",\"doctor-two\":\"two@clinic.example.test\"}}'::jsonb WHERE singleton;")
        self.addCleanup(self.db.sql, "UPDATE appointment_system.installation SET specification=specification-'resource_notifications' "
                                     'WHERE singleton;')
        self.installation = self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        # Chunk 04 A1/A3 (RD-78, RD-88): was "the direct route kept, nothing adopted"; both routes are kept for both
        # doctors, who share the website's account, so the move adopts the 1.x account once, as the website's (`*`).
        # A2 (RD-80, RD-89): was `direct_per_phone: 10`; the member is gone.
        from tools.install.move import _adopt
        made = convert(legacy.parse(case('clinic')['saved']), self.installation, case('clinic')['facts'],
                       counts=case('clinic')['counts'], provider_login='abs_provider')
        self.assertEqual(_adopt({'document': made.document}), ['*'])
        conversion, before = self.prove('clinic', ['doctor-one', 'doctor-two'], adopt=['*'])
        self.assertTrue(any(key.startswith('visit-two ') and isinstance(v, list) and v for key, v in before.items()))
        saved = self.db.value('SELECT appointment_system.current_business();')
        self.assertNotIn('direct_per_phone', saved)
        self.assertEqual({(p['payment']['online'], p['payment']['direct'], p['payment']['account'])
                          for p in saved['providers']}, {(True, True, 'website')})
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(provider_id,holder,merchant_id)) FROM "
                                       "appointment_system.provider_payment_accounts WHERE state='active';"),
                         [[None, '*', self.account['merchant_id']]])

    def test_the_operator_saves_are_the_maintenance_login_s_only(self):
        fixture = case('one-provider-meet-five')
        saved = legacy.parse(fixture['saved'])
        self.set_policy(saved)
        made = convert(saved, self.installation, fixture['facts'], counts=fixture['counts'], provider_login='abs_provider')
        for role in ('appointment_system_web', 'abs_company', 'abs_staff'):
            failed = self.db.sql('SELECT appointment_system.operator_save_settings(' + literal(str(uuid4())) + ',' +
                                 literal(made.document) + '::jsonb,' + literal(REASON) + ');', role=role, check=False)
            self.assertNotEqual(failed.returncode, 0, role)
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), saved)

    def test_a_refused_save_in_the_transaction_leaves_nothing_behind(self):
        fixture = case('one-provider-meet-five')
        saved = legacy.parse(fixture['saved'])
        self.set_policy(saved)
        made = convert(saved, self.installation, fixture['facts'], counts=fixture['counts'], provider_login='abs_provider')
        broken = json.loads(json.dumps(made.profiles['default']))
        broken['hours'][0]['end'] = '25:00'
        with self.assertRaises(AssertionError):
            self.save(type(made)(made.document, {'default': broken}, made.pack, made.installation_changes, made.report),
                      ['default'], adopt=['default'])
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();'), saved)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_packs;'), '0')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_profiles;'), '0')

    def test_a_later_save_keeps_default_once_the_saved_document_lists_it(self):
        fixture = case('one-provider-meet-five')
        saved = legacy.parse(fixture['saved'])
        self.set_policy(saved)
        made = convert(saved, self.installation, fixture['facts'], counts=fixture['counts'], provider_login='abs_provider')
        self.test_account()
        self.save(made, ['default'], adopt=['default'])
        # The saved document now lists `default`, so a later save may keep it; one renaming it away cannot bring it back.
        again = json.loads(json.dumps(made.document))
        again['providers'][0]['names']['en'] = 'Advisor Two Renamed'
        self.db.sql('SELECT appointment_system.operator_save_settings(' + literal(str(uuid4())) + ',' + literal(again) +
                    '::jsonb,' + literal(REASON) + ');', role='abs_maintenance')
        self.assertEqual(self.db.value('SELECT appointment_system.current_business();')['providers'][0]['names']['en'],
                         'Advisor Two Renamed')
