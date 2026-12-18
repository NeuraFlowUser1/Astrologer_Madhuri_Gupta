"""Chunk 03 (lane T3, build map section 10 item 4): the branches of 065-067 chunk 02's checklist left untested or reached
only indirectly (chunk 02's test notes, section 11), each driven on a
real database and asserted by what that branch alone does.

Where a branch has been re-made since (070's `plug_open`, `save_provider_profile_body` and `entry_studio_support_change`),
the running definition is the one tested. Branches that only a version 1 or 2 document reaches (`calendar_provider`'s
older document, `configure_resource_calendars`' older rule) leave with 073 and are not tested here.

A public read refresh is asserted by its stored revision: set to zeros before the step, it is the read's digest after
a refresh and still zeros without one (`refresh_public_read` is the only writer; nothing else on these tables
refreshes it).
"""
import json
from uuid import uuid4

from psycopg.types.json import Jsonb
from appointment_system.google_oauth import RESOURCE_SCOPES
from tools.checks.sql_target import literal
from . import sql_settings_v3 as v3
from . import test_sql_meet_v3 as meet
from . import test_sql_plug_leases as leases
from . import test_sql_staff_own as own
from .settings_v3_cases import base, service
from .sql_store import IsolatedStore
from .sql_public_read import PublicReadFixture

ZEROS = '0' * 64
PLACE = {'name': 'Synthetic room', 'address': '1 Synthetic Road, Synthetic town',
         'maps_url': 'https://maps.google.com/?q=Synthetic+Road'}
WORKER = 'abs_worker'


class ReadRevision:
    """The public read's stored revision, for steps that refresh it or must not."""

    def zero_read(self):
        self.db.sql("UPDATE appointment_system.public_read_state SET revision=repeat('0',64);")

    def stored_read(self):
        return self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')

    def assertRefreshed(self):
        self.assertEqual(self.stored_read(), self.db.scalar(
            'SELECT appointment_system.settings_digest(appointment_system.public_read_document());'))
        self.assertNotEqual(self.stored_read(), ZEROS)

    def assertNotRefreshed(self):
        self.assertEqual(self.stored_read(), ZEROS)


class HelpersSQL(v3.SettingsV3Fixture):
    """065's helpers and 067's catalogue members on the inputs no saved document carries."""

    def value(self, statement):
        return self.db.value('SELECT to_jsonb(' + statement + ');')

    def test_the_direct_per_phone_hook_is_gone(self):
        # Chunk 04 (RD-89, plan A2): 065's `direct_open_limit` is dropped by 078 once neither caller reads it.
        self.assertIsNone(self.db.value("SELECT to_jsonb(to_regprocedure('appointment_system.direct_open_limit(jsonb)'));"))

    def test_the_internal_kind_is_arranged_directly_without_a_place(self):
        # 065:107: any kind but the three named is "Arrange directly", and only `in_person` carries a place, even where the
        # website and the service both give one.
        spec = base() | {'meeting': 'internal', 'location': PLACE}
        offered = service(location=PLACE)
        terms = self.value('appointment_system.service_meeting_terms(' + literal(spec) + '::jsonb,' + literal(offered) +
                           "::jsonb,'internal')")
        self.assertEqual(terms, {'meeting': 'internal', 'meeting_platform': 'Arrange directly', 'location': None})
        visit = self.value('appointment_system.service_meeting_terms(' + literal(spec) + '::jsonb,' + literal(offered) +
                           "::jsonb,'in_person')")
        self.assertEqual(visit, {'meeting': 'in_person', 'meeting_platform': PLACE['name'], 'location': PLACE})

    def test_a_kind_outside_the_three_has_no_words_line(self):
        # 065:115: the line is named only for the three kinds a service can list.
        for kind, line in (('google_meet', 'meetingMeet'), ('phone', 'meetingPhone'), ('in_person', 'meetingVisit'),
                           ('internal', None), ('Phone', None), ('', None), (None, None)):
            with self.subTest(kind=kind):
                self.assertEqual(self.value('appointment_system.meeting_words_line(' + literal(kind) + ')'), line)

    def test_a_pack_or_document_without_its_list_misses_nothing(self):
        # 065:125 and 127: the pack's `languages` and the document's `services` are read as lists only; anything else is
        # an empty list, so nothing is named missing (the pack's own checks refuse such a pack elsewhere).
        spec = base() | {'services': [service(meetings=['phone'])]}
        pack = {'languages': ['hi'], 'formats': {'hi': {'forms': {}}}}
        missing = 'appointment_system.message_pack_meeting_words({}::jsonb,{}::jsonb)'
        self.assertEqual(self.value(missing.format(literal(pack), literal(spec))), 'formats.hi.forms.meetingPhone')
        for languages in ('hi', {'hi': True}, None, 3):
            with self.subTest(languages=languages):
                self.assertIsNone(self.value(missing.format(literal(pack | {'languages': languages}), literal(spec))))
        for services in (spec['services'][0], 'asha-first', None):
            with self.subTest(services=services):
                self.assertIsNone(self.value(missing.format(literal(pack), literal(spec | {'services': services}))))

    def test_an_empty_switch_list_serves_an_empty_catalogue(self):
        # 067:101: an empty `site_catalogue` list is served as an empty object (coalesce), beside the reviews as given.
        members = 'appointment_system.public_catalogue_members({}::jsonb)'
        self.assertEqual(self.value(members.format(literal({'site_catalogue': []}))), {'site_catalogue': {}})
        self.assertEqual(self.value(members.format(literal({'site_catalogue': [], 'reviews': []}))),
                         {'site_catalogue': {}, 'reviews': []})
        self.assertEqual(self.value(members.format(literal({}))), {})


class TermsAndReadSQL(ReadRevision, v3.BookingV3Fixture):
    """The checkout's default terms, a disabled service's kinds and a kind ready while its service is not promised."""

    def saved(self, document):
        self.document = document
        self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
        self.use(document)
        self.fill('asha', v3.booking_profile())
        self.db.sql('SELECT appointment_system.refresh_public_read();')

    def terms(self, offered):
        return self.db.value('SELECT appointment_system.booking_terms_v3(appointment_system.current_business(),' +
                             literal(offered) + "::jsonb,1,'{}'::jsonb);")

    def read(self):
        return self.db.value('SELECT appointment_system.public_read_document();')

    def test_the_terms_before_a_choice_are_the_first_kind_s(self):
        # 065:448: booking_terms_v3 alone gives the service's first kind (the checkout then puts the chosen kind in).
        phone_first = service(meetings=['phone', 'google_meet'])
        visit_first = service(meetings=['in_person', 'phone'], location=PLACE)
        self.saved(base() | {'services': [phone_first]})
        terms = self.terms(phone_first)
        self.assertEqual((terms['meeting'], terms['meeting_platform'], terms['location']), ('phone', 'Phone call', None))
        terms = self.terms(visit_first)
        self.assertEqual((terms['meeting'], terms['meeting_platform'], terms['location']), ('in_person', PLACE['name'], PLACE))
        terms = self.terms(service())
        self.assertEqual((terms['meeting'], terms['meeting_platform'], terms['location']), ('google_meet', 'Google Meet', None))

    def test_a_website_that_arranges_directly_books_as_such(self):
        # 065:107 through the real checkout: the website's meeting `internal`, no service kinds.
        self.saved(base() | {'meeting': 'internal'})
        self.forget_meet_calendars()
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertIsNotNone(self.promise())
        answer = self.reserve(self.draft())
        self.assertEqual(answer['code'], 'reserved', answer)
        snapshot = self.booking(answer['booking_id'])['service_snapshot']
        self.assertEqual((snapshot['meeting'], snapshot['meeting_platform'], snapshot['location']),
                         ('internal', 'Arrange directly', None))

    def test_a_disabled_service_s_ready_kind_does_not_make_her_bookable(self):
        # 065:287: her enabled service is a Meet whose calendar has lapsed; her disabled one is a call, ready now. She is
        # not ready until that call is offered by an enabled service.
        meet_only = service(meetings=['google_meet'])
        call = service('asha-call', meetings=['phone'], enabled=False)
        self.saved(base() | {'services': [meet_only, call]})
        self.forget_meet_calendars()
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        ready = 'SELECT appointment_system.public_read_provider_ready(appointment_system.current_business(),\'asha\');'
        self.assertEqual(self.db.scalar("SELECT appointment_system.meeting_ready('asha','phone');"), 't')
        self.assertEqual(self.db.scalar(ready), 'f')
        self.assertFalse(self.read()['providers'][0]['booking'])
        self.saved(base() | {'services': [meet_only, call | {'enabled': True}]})
        self.forget_meet_calendars()
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.db.scalar(ready), 't')
        self.assertTrue(self.read()['providers'][0]['booking'])

    def test_a_ready_kind_of_a_service_not_promised_is_not_bookable(self):
        # 065:341: `bookable` needs the service promised as well as the kind ready; with booking switched off nothing is
        # promised, so the call (ready now) is listed as not bookable.
        self.saved(base() | {'services': [service(meetings=['phone'])]})
        self.assertEqual(self.db.scalar("SELECT appointment_system.meeting_ready('asha','phone');"), 't')
        provider_read = ('SELECT appointment_system.public_read_provider(s.doc,{},s.doc->\'providers\'->0,'
                         "(SELECT to_jsonb(p) FROM appointment_system.provider_profiles p WHERE provider_id='asha'),"
                         "'[]'::jsonb)->'services'->0->'meetings' FROM (SELECT appointment_system.current_business() AS doc) s;")
        self.assertEqual(self.db.value(provider_read.format('true')), [{'kind': 'phone', 'bookable': True}])
        self.assertEqual(self.db.value(provider_read.format('false')), [{'kind': 'phone', 'bookable': False}])


class GrantsSQL(ReadRevision, v3.BookingV3Fixture):
    """A provider calendar's grant: a failed request keeps it ready, expiry marks it, its due work, and its refresh."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        self.worker = IsolatedStore(self.db, WORKER)

    def grant(self, **changes):
        sets = ','.join(name + '=' + value for name, value in changes.items())
        self.db.sql('UPDATE appointment_system.google_resource_grants SET ' + sets + " WHERE owner_role='doctor-asha';")

    def error(self):
        return self.db.scalar("SELECT coalesce(last_error_code,'') FROM appointment_system.google_resource_grants "
                              "WHERE owner_role='doctor-asha';")

    def bookable(self):
        return self.db.value('SELECT appointment_system.public_read_document();')['providers'][0]['booking']

    def test_a_failed_request_keeps_her_meet_ready(self):
        # 065:89: `google_request_failed` (Google did not answer) is not a lapsed grant; every other error is.
        for code, ready in (('google_request_failed', 't'), ('google_token_invalid', 'f'), ('google_reconnect_required', 'f')):
            with self.subTest(code=code):
                self.grant(last_error_code=literal(code))
                self.db.sql('SELECT appointment_system.refresh_public_read();')
                self.assertEqual(self.db.scalar("SELECT appointment_system.meeting_ready('asha','google_meet');"), ready)
                self.assertEqual(self.bookable(), ready == 't')

    def test_her_expired_calendar_grant_is_marked_and_the_read_refreshed(self):
        # 065:1083: `calendar_<id>` is a provider calendar, so an expired grant is marked for reconnecting and the read
        # refreshed (she is no longer bookable); a second pass marks nothing and leaves the read alone.
        self.grant(grant_expires_at="clock_timestamp()-interval '1 minute'")
        self.zero_read()
        self.assertEqual(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();'), '1')
        self.assertEqual(self.error(), 'google_reconnect_required')
        self.assertRefreshed()
        self.assertFalse(self.bookable())
        self.zero_read()
        self.assertEqual(self.db.scalar('SELECT appointment_system.mark_expired_calendar_connections();'), '0')
        self.assertNotRefreshed()

    def test_her_calendar_grant_is_due_work_until_it_needs_reconnecting(self):
        # 065:1455: the maintenance lane is due when her grant (or its refresh lease, if later) expires.
        due = ("SELECT count(*) FROM appointment_system.recovery_due_work WHERE lane='maintenance' AND resource='temporary' "
               "AND due='2099-01-02 03:04:05+00'::timestamptz;")
        self.grant(grant_expires_at="'2099-01-02 03:04:05+00'")
        self.assertEqual(self.db.scalar(due), '1')
        # A refresh lease ending later than the grant (the three refresh columns go together, 001's check).
        self.grant(refresh_lease='gen_random_uuid()', refresh_revision='revision',
                   refresh_lease_until="'2099-01-02 03:04:05+00'", grant_expires_at="'2099-01-01 00:00:00+00'")
        self.assertEqual(self.db.scalar(due), '1')
        self.grant(last_error_code="'google_reconnect_required'")
        self.assertEqual(self.db.scalar(due), '0')

    def refresh(self, before, **finish):
        """Her grant in the state `before`, claimed by the worker and finished with `finish`; the read zeroed between."""
        self.grant(last_error_code=literal(before))
        claimed = self.worker.claim_google_resource_refresh('calendar_asha')
        self.assertEqual(claimed['resource'], 'calendar_asha')
        self.zero_read()
        self.assertTrue(self.worker.finish_google_resource_refresh(claimed, **finish))
        return claimed

    def test_a_failed_refresh_of_a_lapsed_grant_keeps_its_error_and_the_read(self):
        # 065:1138: not ready before, `google_request_failed` now: the earlier error stays (the grant is still lapsed)
        # and the read is not refreshed.
        self.refresh('google_token_invalid', error='google_request_failed')
        self.assertEqual(self.error(), 'google_token_invalid')
        self.assertNotRefreshed()
        # Another error replaces it, still without a refresh (she was not ready before either).
        self.refresh('google_token_invalid', error='google_permissions_mismatch')
        self.assertEqual(self.error(), 'google_permissions_mismatch')
        self.assertNotRefreshed()

    def test_a_ready_grant_that_lapses_refreshes_the_read_and_a_failed_request_does_not(self):
        # 065:1139: ready before (no error, or a failed request) and now any other error: the read is refreshed.
        for before in (None, 'google_request_failed'):
            with self.subTest(before=before):
                self.refresh(before, error='google_token_invalid')
                self.assertEqual(self.error(), 'google_token_invalid')
                self.assertRefreshed()
        # Ready before and a failed request now: stored, and she stays ready, so no refresh.
        self.refresh(None, error='google_request_failed')
        self.assertEqual(self.error(), 'google_request_failed')
        self.assertNotRefreshed()

    def test_a_lapsed_grant_refreshed_again_refreshes_the_read_and_a_ready_one_does_not(self):
        # 065:1149: success clears the error; the read is refreshed only when she was not ready before.
        for before, refreshed in (('google_token_invalid', True), (None, False), ('google_request_failed', False)):
            with self.subTest(before=before):
                self.grant(last_error_code=literal(before))
                claimed = self.worker.claim_google_resource_refresh('calendar_asha')
                self.zero_read()
                self.assertTrue(self.worker.finish_google_resource_refresh(claimed, 'synthetic-new-encrypted-grant' * 10,
                                                                           None, claimed['scopes'], None))
                self.assertEqual(self.error(), '')
                if refreshed:
                    self.assertRefreshed()
                else:
                    self.assertNotRefreshed()


class ProviderLeaseSQL(leases.PlugFixture):
    """A team member's lease used again keeps the features of the key that last used it; its column keeps the list."""

    def features(self, lease_id):
        kept = self.db.value('SELECT to_jsonb(features) FROM appointment_system.plug_leases WHERE id=' + literal(lease_id) + ';')
        return None if kept is None else sorted(kept)

    def test_a_provider_scope_lease_used_again_rewrites_its_features(self):
        # 070's plug_open (the provider-scope arm of 065:1299): the same lease, the second key's features.
        given = {'role': 'client_staff', 'provider': 'asha', 'action': 'site.state', 'sub': str(uuid4()),
                 'sid': leases.hexdigest(), 'digest': leases.hexdigest()}
        first = self.open(grants=['bookings.see'], **given)
        self.assertEqual((first['code'], first['scope']), ('ok', 'provider'))
        self.assertEqual(self.features(first['lease_id']), ['bookings.see'])
        again = self.open(grants=['bookings.see', 'hours.see'], **given)
        self.assertEqual((again['lease_id'], self.features(again['lease_id'])), (first['lease_id'], ['bookings.see', 'hours.see']))

    def test_a_feature_outside_the_list_is_refused_on_its_own(self):
        # 065:1156-1157: the column's own list, apart from the master rule (plug_leases_features).
        staff = self.open(role='client_staff', provider='asha', action='site.state', grants=['bookings.see'],
                          sub=str(uuid4()), sid=leases.hexdigest(), digest=leases.hexdigest())
        self.assertEqual(staff['code'], 'ok')
        where = ' WHERE id=' + literal(staff['lease_id']) + ';'
        for features in ("ARRAY['see_everything']", "ARRAY['bookings.see','Bookings.see']", "ARRAY['bookings']"):
            with self.subTest(features=features):
                self.refused('UPDATE appointment_system.plug_leases SET features=' + features + where,
                             'plug_leases_features_check', role='postgres')
        self.db.sql("UPDATE appointment_system.plug_leases SET features=ARRAY['website.change','payments.see']" + where)
        self.assertEqual(self.features(staff['lease_id']), ['payments.see', 'website.change'])


class CorrectionNoLimitSQL(own.OwnFixture):
    """078's support change (chunk 04, RD-89): the per-phone limit is gone, so the new number's open direct bookings are
    never counted."""

    def test_a_correction_to_a_number_holding_open_direct_bookings_goes_through(self):
        for days in (5, 6, 7):
            self.direct('meera', days, phone='+919800000777')
        first = self.direct('asha', 3)
        self.assertEqual(self.correct(self.asha, first['reference'], phone='+919800000777')['code'], 'contact_corrected')
        self.assertEqual(self.booking(first['booking'])['phone'], '+919800000777')


class OperatorWallsSQL(v3.SettingsV3Fixture):
    """066's walls no other login and no stored state reaches: each run in a transaction that is rolled back."""

    MAINTENANCE = 'abs_maintenance'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def as_login(self, login, statement, *, before=''):
        """`statement` as `login` (its own session user), after `before` run by the owner; never committed."""
        return 'BEGIN;' + before + 'SET LOCAL SESSION AUTHORIZATION ' + login + ';' + statement + 'ROLLBACK;'

    def stored(self):
        return self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')

    def test_only_the_maintenance_login_runs_the_operator_functions(self):
        # 066:362, 382, 402 and 610: past the grant (given here inside the transaction), require_registered_caller refuses
        # a company login; the maintenance login gets past it to the function's own checks.
        stored = self.stored()
        calls = {
            'operator_save_settings(uuid,jsonb,text)': "operator_save_settings(gen_random_uuid(),'{}'::jsonb,'Synthetic reason')",
            'operator_save_profile(uuid,text,jsonb,text)': "operator_save_profile(gen_random_uuid(),'asha','{}'::jsonb,'Synthetic reason')",
            'operator_save_pack(jsonb,text)': "operator_save_pack('{}'::jsonb,'Synthetic reason')",
            'operator_replace_installation(jsonb,jsonb)': 'operator_replace_installation(' + literal(stored) + '::jsonb,' +
                                                          literal(stored) + '::jsonb)'}
        for signature, call in calls.items():
            with self.subTest(signature=signature):
                grant = 'GRANT EXECUTE ON FUNCTION appointment_system.' + signature + ' TO appointment_system_company_access;'
                self.refused('42501', 'registered caller required',
                             self.as_login('abs_company', 'SELECT appointment_system.' + call + ';', before=grant), role='postgres')
                result = self.db.sql('\\set VERBOSITY verbose\n' + self.as_login(self.MAINTENANCE, 'SELECT appointment_system.' + call + ';'),
                                     check=False)
                self.assertNotIn('registered caller required', result.stderr)

    def test_a_company_session_named_like_the_operator_is_refused(self):
        # 066:205 and 300 (300 as 070 re-made it): the lease's identity rule (062 plug_leases_identity) already keeps
        # `operator` from any session, so the rule is dropped inside the transaction to reach the body's own wall.
        self.refused('23514', 'new row for relation "plug_leases" violates check constraint "plug_leases_identity"', 'UPDATE appointment_system.plug_leases SET identity=\'operator\' '
                     'WHERE session_digest=' + literal(self.token) + ';', role='postgres')
        revision = self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings WHERE singleton;')
        profile_revision = self.db.scalar("SELECT revision FROM appointment_system.provider_profiles WHERE provider_id='asha';")
        settings = ('SELECT appointment_system.company_save_settings(' + literal(self.token) + ',' + literal(self.csrf) +
                    ',gen_random_uuid(),' + revision + ',' +
                    literal(self.db.value('SELECT appointment_system.current_business();')) + "::jsonb,'Synthetic reason');")
        profile = ('SELECT appointment_system.save_provider_profile(' + literal(self.token) + ',' + literal(self.csrf) +
                   ",gen_random_uuid(),'asha'," + profile_revision + ',' + literal(v3.full_profile()) + "::jsonb,'Synthetic reason');")
        renamed = ('ALTER TABLE appointment_system.plug_leases DROP CONSTRAINT plug_leases_identity;'
                   'INSERT INTO appointment_system.control_company_identities(subject,email,audience,capabilities,enabled) '
                   "SELECT 'operator',email,audience,capabilities,true FROM appointment_system.control_company_identities "
                   "WHERE subject='plug-team';"
                   "UPDATE appointment_system.plug_leases SET identity='operator' WHERE session_digest=" + literal(self.token) + ';'
                   "UPDATE appointment_system.control_company_sessions SET subject='operator' WHERE token_hash=" +
                   literal(self.token) + ';')
        for statement in (settings, profile):
            with self.subTest(statement=statement[:60]):
                # The same call by the session as it is passes this wall (and is rolled back).
                passed = self.db.sql(self.as_login('abs_company', statement), check=False)
                self.assertEqual(passed.returncode, 0, passed.stderr)
                self.assertTrue(json.loads(passed.stdout.strip().splitlines()[-1])['saved'])
                self.refused('P0401', 'company session required', self.as_login('abs_company', statement, before=renamed),
                             role='postgres')

    def test_an_operator_profile_operation_answers_only_its_own_replay(self):
        # 066:387-388: an operation id another actor used, or the operator's with another reason, is refused.
        operation = str(uuid4())
        profile = literal(v3.full_profile())
        revision = self.db.scalar("SELECT revision FROM appointment_system.provider_profiles WHERE provider_id='asha';")
        company = ('SELECT appointment_system.save_provider_profile(' + literal(self.token) + ',' + literal(self.csrf) + ',' +
                   literal(operation) + ",'asha'," + revision + ',' + profile + "::jsonb,'Synthetic reason');")
        operator = ('SELECT appointment_system.operator_save_profile(' + literal(operation) + ",'asha'," + profile +
                    '::jsonb,REASON);').replace
        self.refused('P0409', 'provider profile operation changed',
                     self.as_login(self.MAINTENANCE, operator('REASON', "'Synthetic reason'"), before=company), role='postgres')
        replayed = self.refused('P0409', 'provider profile operation changed', self.as_login(
            self.MAINTENANCE, operator('REASON', "'Synthetic reason'") * 2 + operator('REASON', "'Another synthetic reason'")),
            role='postgres')
        answers = [json.loads(line) for line in replayed.stdout.split('\n') if line.startswith('{')]
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], answers[1])
        self.assertTrue(answers[0]['saved'])

    def checks(self, manifest):
        return ('SELECT appointment_system.configure_installation_checks(' + literal(manifest) +
                '::jsonb,appointment_system.current_business(),true);')

    def test_resource_notifications_and_the_installation_id_are_checked(self):
        # 066:536-543 and 549-550, through configure_installation (whose checks they are) and the checks alone.
        stored = self.stored()
        self.assertEqual(self.db.scalar(self.checks(stored | {'resource_notifications': {'asha': 'asha@example.test'}})),
                         stored['installation_id'])
        notifications = (['asha@example.test'], 'asha@example.test', {'Asha': 'asha@example.test'},
                         {'-asha': 'asha@example.test'}, {'asha': 5}, {'asha': None}, {'asha': 'a@b'},
                         {'asha': 'Asha@example.test'}, {'asha': 'as ha@example.test'}, {'asha': 'asha@exa<mple.test'},
                         {'asha': 'asha@@example.test'}, {'asha': 'a' * 250 + '@example.test'},
                         {'p' + str(n): 'p' + str(n) + '@example.test' for n in range(101)})
        for value in notifications:
            with self.subTest(notifications=str(value)[:60]):
                manifest = stored | {'resource_notifications': value}
                self.refused('23514', 'invalid resource notifications', self.checks(manifest), role='postgres')
        self.assertEqual(self.db.scalar(self.checks(stored | {'resource_notifications': {
            'p' + str(n): 'p' + str(n) + '@example.test' for n in range(100)}})), stored['installation_id'])
        for identifier in ('not-a-uuid', stored['installation_id'].upper(), '00000000-0000-0000-0000-000000000000', 7, None):
            with self.subTest(identifier=identifier):
                manifest = stored | {'installation_id': identifier}
                self.refused('23514', 'invalid installation identity', self.checks(manifest), role='postgres')
        self.refused('23514', 'invalid installation identity', 'BEGIN;SELECT appointment_system.configure_installation(' +
                     literal(stored | {'installation_id': 'not-a-uuid'}) + '::jsonb,appointment_system.current_business(),true);'
                     'ROLLBACK;', role='postgres')
        self.refused('23514', 'invalid resource notifications', 'BEGIN;SELECT appointment_system.configure_installation(' +
                     literal(stored | {'resource_notifications': {'asha': 'a@b'}}) + '::jsonb,appointment_system.current_business(),'
                     'true);ROLLBACK;', role='postgres')

    def test_a_replacement_without_the_product_state_row_is_refused(self):
        # 066:616: the product state is a singleton; without its row booking cannot be shown closed, so nothing is replaced.
        stored = self.stored()
        call = ('SELECT appointment_system.operator_replace_installation(' + literal(stored) + '::jsonb,' +
                literal(stored | {'label': 'Synthetic practice, moved'}) + '::jsonb);')
        closed = 'UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;'
        answer = self.db.sql(self.as_login(self.MAINTENANCE, call, before=closed), check=False)
        self.assertEqual(answer.returncode, 0, answer.stderr)
        self.assertTrue(json.loads(answer.stdout.strip().splitlines()[-1])['replaced'])
        self.refused('P0409', 'booking must be closed', self.as_login(
            self.MAINTENANCE, call, before='DELETE FROM appointment_system.control_product_state;'), role='postgres')
        self.assertEqual(self.stored(), stored)


class SavedMapEntrySQL(meet.MeetV3Fixture):
    """configure_resource_calendars keeps a saved entry without judging it again."""

    def test_a_saved_entry_whose_provider_was_archived_is_kept_as_it_is(self):
        # 065:1524: Bina's entry was added while she was a draft; archived since, it is still accepted unchanged,
        # beside a new entry for an active provider. A new entry for the archived Cara is refused.
        self.with_providers()
        self.closed()
        self.install(meet.NOTIFY)
        saved = {'bina': meet.NOTIFY['bina']}
        self.assertEqual(self.db.value(self.map_statement(saved))['resource_calendars'], saved)
        for item in self.document['providers']:
            if item['id'] == 'bina':
                item['status'] = 'archived'
        self.use(self.document)
        both = saved | {'asha': meet.NOTIFY['asha']}
        self.assertEqual(self.db.value(self.map_statement(both))['resource_calendars'], both)
        self.assertEqual(self.installed()['resource_calendars'], both)
        self.refused('P0422', 'calendar mappings must match existing resources and preserve saved owners',
                     self.map_statement(both | {'cara': meet.NOTIFY['cara']}), role='postgres')


class ConsentFinishSQL(meet.MeetV3Fixture, PublicReadFixture):
    """065:1113 (`finish_resource_consent`, G7): an installed consent refreshes the read only for a provider calendar;
    a Sheet's consent and the replay of a saved one do not. Each consent is a whole attempt through the owner's routes
    (start as the plug records it, consume, stage, finish), as test_sql_owed_p2_readiness.ConsentRefreshSQL makes one."""

    OWNERS = {'client_sheet': ('practice@example.test', 'synthetic-practice')}

    def setUp(self):
        super().setUp()
        self.declare('asha')
        self.resources('calendar_asha', 'client_sheet')
        self.db.scalar('SELECT appointment_system.refresh_public_read();')

    def finish_statement(self, resource):
        """The attempt started, consumed and staged; returns its finish, as the company login calls it."""
        attempt, grant, state, browser = str(uuid4()), str(uuid4()), uuid4().hex * 2, uuid4().hex * 2
        self.assertIsNotNone(self.db.value('SELECT appointment_system.start_resource_consent(' + ','.join(literal(value) for value in (
            'company', self.token, self.csrf, meet.CLIENT, attempt, resource, state, browser, 'encrypted.attempt.' * 12, grant,
            meet.CLIENT)) + ');'))
        consumed = self.company._call('SELECT appointment_system.consume_resource_consent(%s,%s,%s)', ('company', state, browser))
        self.assertEqual(consumed['resource'], resource)
        owner, subject = self.OWNERS.get(resource) or (meet.NOTIFY[resource[9:]], 'synthetic-' + resource[9:])
        kind = 'calendar' if resource.startswith('calendar') else resource
        self.assertTrue(self.company._call('SELECT appointment_system.stage_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)', (
            'company', attempt, state, subject, owner, 'encrypted.grant.' * 12, Jsonb(sorted(RESOURCE_SCOPES[kind])), None)))
        return ('SELECT appointment_system.finish_resource_consent(' + ','.join(literal(value) for value in (
            'company', self.token, self.csrf, attempt)) + ');')

    def grant(self, resource):
        return self.db.scalar('SELECT grant_id::text FROM appointment_system.google_resources WHERE resource=' + literal(resource) + ';')

    def test_her_calendar_s_consent_refreshes_the_read(self):
        statement = self.finish_statement('calendar_asha')
        self.stale()
        self.assertEqual((self.signalled(statement), self.stored()), (self.fresh(), self.fresh()))
        self.assertIsNotNone(self.grant('calendar_asha'))
        # The replay answers what was saved and refreshes nothing.
        self.stale()
        self.assertIsNone(self.signalled(statement))
        self.assertEqual((self.db.value(statement), self.stored()), ({'code': 'saved', 'resource': 'calendar_asha'}, ZEROS))

    def test_a_sheet_s_consent_is_saved_and_does_not_refresh_the_read(self):
        statement = self.finish_statement('client_sheet')
        self.stale()
        self.assertIsNone(self.signalled(statement))
        self.assertEqual(self.stored(), ZEROS)
        self.assertIsNotNone(self.grant('client_sheet'))
        self.assertEqual(self.db.scalar("SELECT result FROM appointment_system.google_resource_attempts WHERE resource='client_sheet' "
                                        'ORDER BY created_at DESC LIMIT 1;'), 'saved')
