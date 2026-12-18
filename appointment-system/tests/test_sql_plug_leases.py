"""062 on a real database (contract `docs/room-plug.md` §5, §6, §9, §19, §22; room map §9.6), all invented: the request
record, the limits, features and each save's own members in SQL, the client owner's connection link, leases with
their session rows' times and one start per room session, the sign-out mark, the operator's shut, the two company
identities and the engine's two re-made session checks. The room's signed request alone opens a lease (RD-48): there
is no person, key or proof here, and Python's checks are bypassed (every test calls `plug_open` itself)."""
import hashlib
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

from appointment_system.plug_catalogue import CATALOGUE, FEATURES
from appointment_system.settings import MESSAGE_KINDS, SELF_SERVICE_SWITCHES, BusinessSettings
from tools.checks.sql_target import SQLTarget, literal

from .fixtures import installation
from .plug_fixtures import install, lease as fixture_lease, provider_login, standard, with_provider
from .settings_v3_cases import base as older_base

COMPANY, PROVIDER, MAINTENANCE = 'abs_company', 'abs_provider', 'abs_maintenance'
ALL = sorted(FEATURES)
ARGS = (('jti', 'text'), ('sub', 'uuid'), ('role', 'text'), ('provider', 'text'), ('grants', 'text[]'), ('sid', 'text'),
        ('sst', 'timestamptz'), ('sxp', 'timestamptz'), ('auth_time', 'timestamptz'), ('amr', 'text[]'),
        ('action', 'text'), ('operation', 'uuid'), ('claim', 'uuid'), ('reference', 'uuid'), ('case', 'uuid'),
        ('resource', 'text'), ('digest', 'text'), ('csrf', 'text'), ('document', 'jsonb'), ('profile_provider', 'text'),
        ('kids', 'text[]'), ('revision', 'bigint'))
# Two signing keys' thumbprints (public values, invented): the room's key and the one it rotates to.
KID, NEXT_KID = 'k' * 43, 'n' * 43
CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
CALENDAR_SCOPES = ['https://www.googleapis.com/auth/calendar.events.owned',
                   'https://www.googleapis.com/auth/userinfo.email', 'openid']


def format_3():
    document = older_base()
    on = {'whatsapp': True, 'sms': True, 'email': True}
    document['messages'] = {'channels': dict(on), 'grid': {kind: dict(on) for kind in MESSAGE_KINDS},
                            'team_copy': False, 'daily_limit': 200, 'code_daily_limit': 50}
    for provider in document['providers']:
        provider['message_language'] = document['languages'][0]
        provider['self_service'] = {name: True for name in SELF_SERVICE_SWITCHES}
        provider['seller'] = {'legal_name': {language: 'Asha Sharma' for language in document['languages']},
                              'address': None, 'phone': '+919800000001', 'email': 'asha@example.test', 'gstin': None,
                              'receipt_prefix': 'AS'}
    return BusinessSettings.parse(document).document


def at(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def hexdigest():
    return uuid4().hex + uuid4().hex


def sql_value(value, kind):
    if kind == 'text[]' and value is not None:
        return literal('{' + ','.join('"' + item + '"' for item in value) + '}')
    return literal(value)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class PlugFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()
        cls.declared = with_provider(installation())
        cls.declared['database_targets']['web']['role'] = 'appointment_system_web'
        cls.document = format_3()
        # Whatever an earlier module on this target left (build map M5: order dependence); put back after.
        install(cls.db, cls.declared, cls.document)
        cls.addClassCleanup(standard, cls.db)
        for login, purpose in ((COMPANY, 'company'), (MAINTENANCE, 'maintenance')):
            cls.db.scalar('SELECT appointment_system.provision_login(' + literal(login) + ',' + literal(purpose) + ');')
        provider_login(cls.db)
        cls.db.scalar('SELECT appointment_system.plug_provision_identities();')
        cls.origin = cls.declared['origin']

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.plug_requests,appointment_system.plug_leases,appointment_system.plug_sign_outs;'
                    "DELETE FROM appointment_system.control_company_sessions WHERE device_label='plug';"
                    "DELETE FROM appointment_system.provider_sessions WHERE device_label='plug';"
                    'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,'
                    'restored_at=NULL,sessions_after=NULL,rotation_due_since=NULL,shut_kids=NULL,seen_kids=NULL,'
                    'seen_kids_at=NULL,reads_per_minute=120,writes_per_minute=12,requests_per_hour=600;')
        self.sid, self.sst, self.sxp = hexdigest(), at(-60), at(7200)
        self.digest, self.csrf = hexdigest(), hexdigest()
        self.owner = str(uuid4())

    # ---------- arranging ----------
    def saved_revision(self, provider=None):
        if provider is None:
            return int(self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings;'))
        return int(self.db.scalar('SELECT revision FROM appointment_system.provider_profiles WHERE provider_id=' +
                                  literal(provider) + ';'))

    def saved_profile(self, provider='asha'):
        return self.db.value("SELECT jsonb_build_object('hours',hours,'contact_hours',contact_hours,'contact',contact,"
                             "'answering_phone',answering_phone) FROM appointment_system.provider_profiles "
                             'WHERE provider_id=' + literal(provider) + ';')

    def open(self, *, role='client_owner', **given):
        values = {'jti': hexdigest(), 'sub': self.owner, 'role': role, 'provider': None,
                  'grants': None if role == 'master' else ALL, 'sid': self.sid, 'sst': self.sst, 'sxp': self.sxp,
                  'auth_time': at(-60), 'amr': ['pwd'], 'action': 'bookings.range', 'operation': None, 'claim': None,
                  'reference': None, 'case': None, 'resource': None, 'digest': self.digest, 'csrf': self.csrf,
                  'document': None, 'profile_provider': None, 'kids': [KID], 'revision': None}
        if given.get('action') in ('fees.save', 'website.save', 'hours.save') and 'revision' not in given:
            values['revision'] = self.saved_revision(given.get('profile_provider'))
        values.update(given)
        self.last_jti = values['jti']
        return self.db.value('SELECT appointment_system.plug_open(' + ','.join(
            sql_value(values[name], kind) + '::' + kind for name, kind in ARGS) + ');', role=COMPANY)

    def master(self, **given):
        """A master request of its own room session."""
        return self.open(role='master', sub=given.pop('sub', str(uuid4())), sid=given.pop('sid', hexdigest()),
                         digest=given.pop('digest', hexdigest()), **given)

    def row(self, statement):
        return self.db.value('SELECT to_jsonb(x) FROM (' + statement + ') x;')

    def request(self, jti=None):
        return self.row('SELECT * FROM appointment_system.plug_requests WHERE jti_digest=' + literal(jti or self.last_jti))

    def lease_row(self, lease_id):
        return self.row('SELECT *,extract(epoch FROM fresh_until-clock_timestamp()) AS fresh_in FROM '
                        'appointment_system.plug_leases WHERE id=' + literal(lease_id))

    def company_session(self, digest=None):
        return self.row('SELECT * FROM appointment_system.control_company_sessions WHERE token_hash=' +
                        literal(digest or self.digest))

    def refused(self, statement, message, *, role=COMPANY):
        result = self.db.sql(statement, role=role, check=False)
        self.assertNotEqual(result.returncode, 0, statement[:120])
        self.assertIn(message, result.stderr)

    def with_document(self, document):
        """This module's saved document becomes `document` until the test ends."""
        install(self.db, self.declared, BusinessSettings.parse(document).document)
        self.addCleanup(install, self.db, self.declared, self.document)


class Identities(PlugFixture):
    @classmethod
    def setUpClass(cls):
        # Session 07 (plan section 4.4, MR-25; pass A2): a credential row of a plug identity that an earlier module left
        # (`test_sql_backup` writes an emptied one, as 064 leaves an old one on a moved website) is not the provisioning's;
        # this class starts from none, with the attempts and the recovery evidence that refer to it (001, 029), so the
        # fixture's provisioning and the test's two calls are what the count measures.
        target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        target.check_owned()
        target.sql('TRUNCATE appointment_system.company_password_recoveries;'
                   "DELETE FROM appointment_system.company_login_attempts WHERE subject LIKE 'plug-%';"
                   "DELETE FROM appointment_system.company_credentials WHERE subject LIKE 'plug-%';")
        super().setUpClass()

    def test_two_identities_without_credentials(self):
        identities = self.db.value("SELECT jsonb_object_agg(subject,jsonb_build_array(audience,email,capabilities,enabled)) "
                                   "FROM appointment_system.control_company_identities WHERE subject LIKE 'plug-%';")
        expected = ['installation:' + self.declared['installation_id'], self.declared['owners']['agency_email'],
                    ['service_controller', 'obligation_handler'], True]
        self.assertEqual(identities, {'plug-team': expected, 'plug-client': expected})
        self.assertEqual(self.db.value('SELECT appointment_system.plug_provision_identities();'), {'code': 'ok', 'made': 0})
        self.assertEqual(self.db.value('SELECT appointment_system.plug_provision_identities();', role=MAINTENANCE)['made'], 0)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.company_credentials WHERE subject LIKE 'plug-%';"), '0')

    def test_the_two_identities_act_apart(self):
        team, client = fixture_lease(self.db, role='master'), fixture_lease(self.db, role='client_owner')
        actors = [self.db.scalar('SELECT appointment_system.control_authorize(' + literal(holder[0]) +
                                 ",'service_controller');") for holder in (team, client)]
        self.assertEqual(actors, ['plug-team', 'plug-client'])


class Opening(PlugFixture):
    def test_a_signed_request_opens_a_lease_and_its_session_row(self):
        answer = self.open()
        self.assertEqual(set(answer), {'code', 'lease_id', 'scope', 'format'})
        self.assertEqual((answer['code'], answer['scope'], answer['format']), ('ok', 'owner', 3))
        lease = self.lease_row(answer['lease_id'])
        self.assertEqual((lease['scope'], lease['identity'], lease['session_digest']),
                         ('owner', 'plug-client', self.digest))
        self.assertNotIn('proof_key', lease)
        self.assertEqual(datetime.fromisoformat(lease['sst']), datetime.fromisoformat(self.sst))
        self.assertAlmostEqual(lease['fresh_in'], 600, delta=5)
        session = self.company_session()
        self.assertEqual((session['subject'], session['csrf_hash'], session['credential_revision'], session['device_label'],
                          session['revoked_at']), ('plug-client', self.csrf, 1, 'plug', None))
        self.assertEqual((session['created_at'], session['expires_at'], session['fresh_until'], session['last_used_at']),
                         (lease['sst'], lease['ends_at'], lease['fresh_until'], lease['last_used_at']))
        self.assertEqual(datetime.fromisoformat(lease['ends_at']), datetime.fromisoformat(self.sxp))
        self.assertEqual(session['source_digest'], hashlib.sha256(('plug-lease:' + answer['lease_id']).encode()).hexdigest())
        record = self.request()
        self.assertEqual((record['lease_id'], record['kind'], record['outcome'], record['amr']),
                         (answer['lease_id'], 'read', None, ['pwd']))
        self.assertFalse({'proof', 'proof_key', 'touch_key'} & set(record))
        self.assertEqual(self.db.scalar('SELECT appointment_system.control_authorize(' + literal(self.digest) +
                                        ",'service_controller'," + literal(self.csrf) + ',true);'), 'plug-client')

    def test_a_lease_ends_with_its_room_session_at_most_eight_hours_after_its_start(self):
        start = datetime.now(timezone.utc) - timedelta(hours=1)
        answer = self.open(sst=start.isoformat(), sxp=(start + timedelta(hours=8)).isoformat())
        ends = datetime.fromisoformat(self.lease_row(answer['lease_id'])['ends_at'])
        self.assertEqual(ends, start + timedelta(hours=8))

    def test_every_accepted_request_makes_the_session_fresh(self):
        """P-2 (RD-48): the room's signed request is the website's only evidence that a signed-in person is acting, so
        every request accepted on a lease keeps the engine's own freshness satisfied, ten minutes at a time."""
        self.sst = at(-1200)
        first = self.open()
        self.db.sql("UPDATE appointment_system.plug_leases SET fresh_until=sst+interval '1 second';"
                    "UPDATE appointment_system.control_company_sessions SET fresh_until=created_at+interval '1 second' "
                    'WHERE token_hash=' + literal(self.digest) + ';')
        settings = self.db.value('SELECT appointment_system.company_business_settings(' + literal(self.digest) + ');',
                                 role=COMPANY)
        save = ('SELECT appointment_system.company_save_settings(' + literal(self.digest) + ',' + literal(self.csrf) + ',' +
                literal(str(uuid4())) + ',' + settings['revision'] + ',' + literal(settings['settings']) +
                "::jsonb,'Saved from the room');")
        parent = ("SELECT appointment_system.resource_parent('company'," + literal(self.digest) +
                  ",NULL,'','client_sheet',true);")
        self.refused(save, 'company session rejected')
        self.refused(parent, 'company session rejected', role='postgres')
        used = self.open(action='bookings.detail')
        self.assertEqual(used['lease_id'], first['lease_id'])
        lease = self.lease_row(first['lease_id'])
        self.assertAlmostEqual(lease['fresh_in'], 600, delta=5)
        self.assertEqual(self.company_session()['fresh_until'], lease['fresh_until'])
        self.assertIsInstance(self.db.value(save, role=COMPANY), dict)
        self.assertEqual(self.db.scalar(parent), '1')
        # Never past the lease's end.
        self.db.sql("UPDATE appointment_system.plug_leases SET ends_at=clock_timestamp()+interval '5 minutes',"
                    "fresh_until=clock_timestamp()+interval '1 minute';")
        self.open()
        lease = self.lease_row(first['lease_id'])
        self.assertEqual(lease['fresh_until'], lease['ends_at'])

    def test_one_start_per_room_session(self):
        """CR-S1: a live lease keeps its room session's start, and so does every later lease of that session."""
        first = self.open()
        self.assertEqual(self.open(sst=at(-30)), {'code': 'plug_refused'})
        self.assertEqual(self.request()['outcome'], 'plug_refused')
        self.db.sql("UPDATE appointment_system.plug_leases SET last_used_at=clock_timestamp()-interval '31 minutes';")
        self.assertEqual(self.open(sst=at(-30)), {'code': 'plug_refused'})
        self.assertEqual(self.lease_row(first['lease_id'])['ended_reason'], 'idle')
        again = self.open()
        self.assertEqual(again['code'], 'ok')
        self.assertNotEqual(again['lease_id'], first['lease_id'])
        # Another room session of the same person keeps its own start.
        self.assertEqual(self.open(sid=hexdigest(), digest=hexdigest(), sst=at(-30))['code'], 'ok')

    def test_a_room_session_begun_before_the_last_restore_or_shut_must_sign_in_again(self):
        for column in ('restored_at', 'sessions_after'):
            with self.subTest(column=column):
                cut = "clock_timestamp()-interval '30 seconds'"
                self.db.sql('UPDATE appointment_system.plug_state SET restored_at=' +
                            (cut if column == 'restored_at' else 'NULL') + ',sessions_after=' +
                            (cut if column == 'sessions_after' else 'NULL') + ';')
                self.assertEqual(self.open(sid=hexdigest(), digest=hexdigest()), {'code': 'sign_in_required'})
                self.assertEqual(self.request()['outcome'], 'sign_in_required')
                self.assertEqual(self.open(action='plug.hello', sid=hexdigest()), {'code': 'sign_in_required'})
                later = self.open(sst=at(-10), sid=hexdigest(), digest=hexdigest())
                self.assertEqual(later['code'], 'ok')

    def test_session_times_out_of_bounds(self):
        self.assertEqual(self.open(sst=at(30), sxp=at(3600)), {'code': 'plug_refused'})
        self.assertEqual(self.request()['outcome'], 'plug_refused')
        start = datetime.now(timezone.utc) - timedelta(seconds=29000)
        ended = self.open(sst=start.isoformat(), sxp=(start + timedelta(seconds=28700)).isoformat(), sid=hexdigest(),
                          digest=hexdigest())
        self.assertEqual(ended, {'code': 'sign_in_required'})
        # `sxp` one second before the session's own start (not `at(-61)`, which passes `sst` when the steps above take
        # more than a second: the test was wrong, not the rule).
        before_start = (datetime.fromisoformat(self.sst) - timedelta(seconds=1)).isoformat()
        for change in ({'sxp': before_start}, {'sst': at(-60), 'sxp': at(28800)}, {'sst': None}):
            with self.subTest(change=change):
                values = {'jti': hexdigest(), 'sub': self.owner, 'role': 'client_owner', 'provider': None, 'grants': ALL,
                          'sid': self.sid, 'sst': self.sst, 'sxp': self.sxp, 'auth_time': None, 'amr': None,
                          'action': 'bookings.range', 'operation': None, 'claim': None, 'reference': None, 'case': None,
                          'resource': None, 'digest': self.digest, 'csrf': self.csrf, 'document': None,
                          'profile_provider': None, 'kids': [KID], 'revision': None} | change
                self.refused('SELECT appointment_system.plug_open(' + ','.join(
                    sql_value(values[name], kind) + '::' + kind for name, kind in ARGS) + ');', 'invalid plug request')

    def test_no_registration_the_token_s_role_and_provider_are_trusted(self):
        """P-3: any person the room signs for opens a lease in the role and provider the token carries; the website
        still enforces the role, the provider filter and the features itself."""
        for role, provider in (('master', None), ('client_owner', None), ('client_staff', 'asha')):
            with self.subTest(role=role):
                answer = self.open(role=role, provider=provider, sub=str(uuid4()), sid=hexdigest(), digest=hexdigest(),
                                   grants=None if role == 'master' else ['bookings.see'])
                self.assertEqual(answer['code'], 'ok')
                self.assertEqual(answer['scope'], 'provider' if provider else 'owner')

    def test_a_staff_member_of_an_archived_or_unknown_provider(self):
        self.assertEqual(self.open(role='client_staff', provider='ghost', grants=['bookings.see'])['code'], 'not_allowed')
        self.assertEqual(self.request()['outcome'], 'not_allowed')

    def test_features_grants_and_roles_in_sql(self):
        self.assertEqual(self.open(grants=['fees.see'])['code'], 'not_allowed')
        self.assertEqual(self.open(grants=['bookings.change'])['code'], 'plug_refused')
        self.assertEqual(self.open(grants=['nonsense'])['code'], 'plug_refused')
        self.assertEqual(self.master(grants=[])['code'], 'plug_refused')
        for action in ('payments.done', 'connections.finish'):
            for role, provider in (('client_owner', None), ('client_staff', 'asha')):
                with self.subTest(action=action, role=role):
                    self.assertEqual(self.open(role=role, provider=provider, action=action, grants=ALL,
                                               operation=str(uuid4()), sid=hexdigest())['code'], 'not_allowed')
            self.assertEqual(self.master(action=action)['code'], 'ok')
        # 070 (contract §15.4, the owner's decision of 8 December 2026): `hours.read` is open to a team member's key for
        # its own person, and `bookings.correct_contact` for its own bookings only, so a correction naming no booking is
        # still refused (test_sql_staff_own.Opening has the rest).
        for action in ('fees.read', 'website.read', 'site.booking', 'bookings.correct_contact'):
            with self.subTest(action=action):
                self.assertEqual(self.open(role='client_staff', provider='asha', action=action, grants=ALL,
                                           sid=hexdigest())['code'], 'not_allowed')
        self.assertEqual(self.open(role='client_staff', provider='asha', action='hours.read', grants=ALL,
                                   sid=hexdigest())['code'], 'ok')
        self.assertEqual(self.open(action='plug.hello', grants=[])['code'], 'ok')

    def test_the_agency_copy_and_staff_closures_in_sql(self):
        for resource in ('agency_sheet', 'agency'):
            self.assertEqual(self.open(action='bookings.range', resource=resource)['code'], 'not_allowed')
        answer = self.master(action='connections.link', resource='agency_sheet', operation=str(uuid4()))
        self.assertEqual(answer['code'], 'ok')
        staff = {'role': 'client_staff', 'provider': 'asha', 'grants': ['bookings.change', 'bookings.see'],
                 'action': 'bookings.close_time', 'sub': str(uuid4())}
        for resource in ('*', 'meera', None):
            self.assertEqual(self.open(resource=resource, **staff)['code'], 'not_allowed')
        answer = self.open(resource='asha', digest=hexdigest(), **staff)
        self.assertEqual((answer['code'], answer['scope']), ('ok', 'provider'))

    def test_a_save_is_compared_only_at_the_revision_it_names(self):
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600;')
        self.open()
        saved = self.saved_revision()
        changed = dict(self.document, notice_minutes=self.document['notice_minutes'] + 30)
        for action in ('website.save', 'fees.save'):
            for revision in (saved + 1, saved - 1, None):
                with self.subTest(action=action, revision=revision):
                    self.assertEqual(self.open(action=action, document=changed, revision=revision),
                                     {'code': 'company_state_changed'})
                    self.assertEqual(self.request()['outcome'], 'company_state_changed')
        self.assertEqual(self.open(action='website.save', document=changed)['code'], 'ok')
        profile = {'hours': [], 'contact_hours': [], 'contact': {}, 'answering_phone': True}
        for action in ('hours.save', 'website.save'):
            self.assertEqual(self.open(action=action, profile_provider='asha', document=profile,
                                       revision=self.saved_revision('asha') + 1), {'code': 'company_state_changed'})

    def test_a_client_save_is_compared_as_the_document_the_engine_would_write(self):
        # A client sends what its screen shows; the saved document fills in the rest (063's plug_settings_merge), so
        # members it was never shown do not count as changed, and members only the master may change still do.
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600;')
        self.open()
        shown = {name: self.document[name] for name in ('version', 'slot_step_minutes', 'notice_minutes', 'horizon_days',
                                                       'buffer_before_minutes', 'buffer_after_minutes')}
        website = ['website.change', 'website.see']
        self.assertEqual(self.open(action='website.save', grants=website,
                                   document=dict(shown, notice_minutes=shown['notice_minutes'] + 30))['code'], 'ok')
        self.assertEqual(self.open(action='website.save', grants=website,
                                   document=dict(shown, timezone='UTC'))['code'], 'not_allowed')
        self.assertEqual(self.open(action='website.save', grants=website, document=dict(self.document))['code'], 'ok')
        self.assertEqual(self.open(action='fees.save', grants=['fees.change', 'fees.see'], document=dict(shown))['code'],
                         'ok')

    def test_the_settings_format(self):
        # Chunk 03 (plan section 8.1, J10; row VP-2): a version 1 document's canonical form comes from the move's reader.
        from tools.format3 import legacy
        older = legacy.parse(installation_business())
        from appointment_system.serialization import fingerprint
        current = self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings WHERE singleton;')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.intake_settings SET policy_version=' + literal(current) + ';')
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' +
                    literal(fingerprint(older)) + ',' + literal(older) + '::jsonb) ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=' + literal(fingerprint(older)) + ';')
        self.assertEqual(self.open()['code'], 'settings_format_old')
        answer = self.open(action='plug.hello')
        self.assertEqual((answer['code'], answer['format'], answer['lease_id']), ('ok', 1, None))
        # A client owner's link on an older website is refused by the format, not by the one-person rule.
        self.assertEqual(self.open(action='connections.link', resource='calendar_asha', operation=str(uuid4()))['code'],
                         'settings_format_old')

    def test_hello_opens_no_lease(self):
        answer = self.open(action='plug.hello')
        self.assertEqual(answer, {'code': 'ok', 'lease_id': None, 'scope': None, 'format': 3})
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.plug_leases;'), '0')
        self.assertEqual(self.request()['outcome'], None)

    def test_shut_signed_out_and_replayed(self):
        self.db.sql("UPDATE appointment_system.plug_state SET shut=true,shut_at=clock_timestamp(),shut_by='operator';")
        self.assertEqual(self.open(), {'code': 'plug_shut'})
        self.assertEqual(self.request()['outcome'], 'plug_shut')
        self.db.sql('UPDATE appointment_system.plug_state SET shut=false;')
        first = self.open()
        self.assertEqual(self.open(jti=self.last_jti), {'code': 'plug_refused'})
        self.assertEqual(self.request()['outcome'], None)
        self.assertEqual(self.request()['lease_id'], first['lease_id'])
        self.db.sql('INSERT INTO appointment_system.plug_sign_outs(sid) VALUES(' + literal(self.sid) + ');')
        self.assertEqual(self.open(), {'code': 'sign_in_required'})

    def test_limits(self):
        # One client person may use half of each limit: writes 4 → 2 a minute, reads 6 → 3, hourly 12 → 6.
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=4,reads_per_minute=6,requests_per_hour=12;')
        self.assertEqual(self.open()['code'], 'ok')
        self.assertEqual(self.open(action='bookings.move')['code'], 'ok')
        self.assertEqual(self.open(action='bookings.move')['code'], 'ok')
        waited = self.open(action='bookings.move')
        self.assertEqual(waited['code'], 'please_wait')
        self.assertTrue(1 <= waited['retry_after'] <= 60)
        self.assertEqual(self.request()['outcome'], 'please_wait')
        self.assertEqual(self.open()['code'], 'ok')
        self.assertEqual(self.open()['code'], 'ok')
        self.assertEqual(self.open()['code'], 'please_wait')
        self.db.sql("UPDATE appointment_system.plug_requests SET received_at=received_at-interval '2 minutes';")
        self.assertEqual(self.open()['code'], 'ok')
        hourly = self.open()
        self.assertEqual(hourly['code'], 'please_wait')
        self.assertTrue(3000 <= hourly['retry_after'] <= 3600)

    def test_capacity_reserved_for_the_master(self):
        # Reads 4 a minute: one client person 2, client roles together 3, the master the rest of the 4.
        self.db.sql('UPDATE appointment_system.plug_state SET reads_per_minute=4,writes_per_minute=600,requests_per_hour=600;')
        other = str(uuid4())
        self.assertEqual(self.open()['code'], 'ok')
        self.assertEqual(self.open()['code'], 'ok')
        self.assertEqual(self.open()['code'], 'please_wait')
        self.assertEqual(self.open(sub=other, sid=hexdigest(), digest=hexdigest())['code'], 'ok')
        self.assertEqual(self.open(sub=other, sid=hexdigest(), digest=hexdigest())['code'], 'please_wait')
        master = str(uuid4())
        self.assertEqual(self.master(sub=master)['code'], 'ok')
        self.assertEqual(self.master(sub=master)['code'], 'please_wait')

    def test_a_flood_of_waits_writes_no_more_rows(self):
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=1;'
                    'INSERT INTO appointment_system.plug_requests(jti_digest,sub,role,action,kind,sid,outcome) '
                    "SELECT md5(g::text)||md5(g::text)," + literal(self.owner) + ",'client_owner','bookings.move','write',"
                    + literal(self.sid) + ",'please_wait' FROM generate_series(1,60) g;")
        rows = 'SELECT count(*) FROM appointment_system.plug_requests;'
        self.open()
        self.assertEqual(self.open(action='bookings.move')['code'], 'ok')
        before = self.db.scalar(rows)
        waited = self.open(action='bookings.move')
        self.assertEqual(waited['code'], 'please_wait')
        self.assertIsInstance(waited['retry_after'], int)
        self.assertEqual(self.db.scalar(rows), before)
        self.assertIsNone(self.request())


class EachSaveOwnsItsMembers(PlugFixture):
    """Room map §9.6 rules 2 and 5 (CR-M2, CR-M3) in the database alone: for every write action that saves members,
    `plug_open` refuses a member the key may not change, a member owned by another action and (for closures)
    another provider's time, with no Python check in front of it."""

    def setUp(self):
        super().setUp()
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600,requests_per_hour=6000;')

    def document_with(self, change):
        document = deepcopy(self.document)
        change(document)
        return document

    def save(self, action, document, *, grants=None, role='client_owner'):
        return self.open(action=action, document=document, role=role, sub=str(uuid4()), sid=hexdigest(),
                         digest=hexdigest(), grants=None if role == 'master' else (ALL if grants is None else grants))

    def profile_save(self, action, profile, *, grants=None, role='client_owner'):
        return self.open(action=action, document=profile, profile_provider='asha', role=role, sub=str(uuid4()),
                         sid=hexdigest(), digest=hexdigest(), grants=None if role == 'master' else (ALL if grants is None
                                                                                                   else grants))

    def test_fees_save(self):
        fee = self.document_with(lambda d: d['services'][0]['pricing'].update(amount_paise=90000))
        shown = self.document_with(lambda d: d['providers'][0].update(shown=False))
        renamed = self.document_with(lambda d: d['services'][0]['names'].update(en='Renamed'))
        rules = self.document_with(lambda d: d.update(notice_minutes=d['notice_minutes'] + 30))
        timing = self.document_with(lambda d: d['providers'][0].update(timing={'notice_minutes': 60}))
        self.assertEqual(self.save('fees.save', fee, grants=['fees.change', 'fees.see'])['code'], 'ok')
        self.assertEqual(self.save('fees.save', shown, grants=['fees.change', 'fees.see'])['code'], 'ok')
        self.assertEqual(self.save('fees.save', fee, grants=['fees.see', 'website.change', 'website.see'])['code'],
                         'not_allowed')
        self.assertEqual(self.save('fees.save', renamed)['code'], 'not_allowed')
        self.assertEqual(self.save('fees.save', renamed, role='master')['code'], 'ok')
        for document in (rules, timing):
            for role in ('client_owner', 'master'):
                with self.subTest(role=role):
                    self.assertEqual(self.save('fees.save', document, role=role)['code'], 'not_allowed')

    def test_website_save_settings_part(self):
        rules = self.document_with(lambda d: d.update(notice_minutes=d['notice_minutes'] + 30))
        channels = self.document_with(lambda d: d['messages']['channels'].update(sms=False))
        zone = self.document_with(lambda d: d.update(timezone='UTC'))
        fee = self.document_with(lambda d: d['services'][0]['pricing'].update(amount_paise=90000))
        version = self.document_with(lambda d: d.update(version=4))
        for document in (rules, channels):
            self.assertEqual(self.save('website.save', document, grants=['website.change', 'website.see'])['code'], 'ok')
            self.assertEqual(self.save('website.save', document, grants=['website.see', 'fees.change',
                                                                         'fees.see'])['code'], 'not_allowed')
        self.assertEqual(self.save('website.save', zone)['code'], 'not_allowed')
        self.assertEqual(self.save('website.save', zone, role='master')['code'], 'ok')
        for document in (fee, version):
            for role in ('client_owner', 'master'):
                with self.subTest(role=role):
                    self.assertEqual(self.save('website.save', document, role=role)['code'], 'not_allowed')

    def test_hours_save_and_website_save_profile_part(self):
        saved = self.saved_profile()
        hours = dict(saved, hours=[{'weekday': 1, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 10,
                                    'extra_starts': []}])
        contact = dict(saved, contact=dict(saved['contact'], phone={'shown': True, 'value': '+919800000002'}))
        other = dict(saved, extra=1)
        self.assertEqual(self.profile_save('hours.save', hours, grants=['hours.change', 'hours.see'])['code'], 'ok')
        self.assertEqual(self.profile_save('hours.save', hours, grants=['hours.see', 'website.change',
                                                                        'website.see'])['code'], 'not_allowed')
        self.assertEqual(self.profile_save('website.save', contact, grants=['website.change', 'website.see'])['code'],
                         'ok')
        self.assertEqual(self.profile_save('website.save', contact, grants=['hours.change', 'hours.see'])['code'],
                         'not_allowed')
        for role in ('client_owner', 'master'):
            with self.subTest(role=role):
                self.assertEqual(self.profile_save('hours.save', contact, role=role)['code'], 'not_allowed')
                self.assertEqual(self.profile_save('website.save', hours, role=role)['code'], 'not_allowed')
        self.assertEqual(self.profile_save('website.save', other)['code'], 'not_allowed')
        self.assertEqual(self.profile_save('website.save', other, role='master')['code'], 'ok')
        # An unknown person's profile is compared with nothing: the master's only.
        self.assertEqual(self.open(action='hours.save', document=hours, profile_provider='nobody', revision=1,
                                   sid=hexdigest(), digest=hexdigest())['code'], 'not_allowed')
        # 083 (RD-121): the hours a profile leaves out are kept as saved, so the Website screen's key sends the contact
        # lines alone; hours sent and changed are still the Hours screen's.
        lines = {name: contact[name] for name in ('contact', 'answering_phone')}
        website = ['website.change', 'website.see']
        self.assertEqual(self.profile_save('website.save', lines, grants=website)['code'], 'ok')
        self.assertEqual(self.profile_save('website.save', {'answering_phone': not saved['answering_phone']},
                                           grants=website)['code'], 'ok')
        self.assertEqual(self.profile_save('website.save', lines | {'hours': hours['hours']}, grants=website)['code'],
                         'not_allowed')
        self.assertEqual(self.profile_save('hours.save', {'hours': hours['hours']},
                                           grants=['hours.change', 'hours.see'])['code'], 'ok')
        self.assertEqual(self.profile_save('hours.save', {'contact': contact['contact']},
                                           grants=['hours.change', 'hours.see'])['code'], 'not_allowed')

    def test_another_provider_s_closure(self):
        staff = {'role': 'client_staff', 'provider': 'asha', 'grants': ['bookings.change', 'bookings.see'],
                 'action': 'bookings.close_time', 'sub': str(uuid4())}
        for resource in ('meera', '*'):
            self.assertEqual(self.open(resource=resource, **staff)['code'], 'not_allowed')

    def test_shapes_a_save_must_have(self):
        base = {'jti': hexdigest(), 'sub': self.owner, 'role': 'client_owner', 'provider': None, 'grants': ALL,
                'sid': self.sid, 'sst': self.sst, 'sxp': self.sxp, 'auth_time': None, 'amr': None, 'operation': None,
                'claim': None, 'reference': None, 'case': None, 'resource': None, 'digest': self.digest, 'csrf': self.csrf,
                'kids': [KID], 'revision': 1}
        for change in ({'action': 'fees.save', 'document': None, 'profile_provider': None},
                       {'action': 'bookings.range', 'document': {}, 'profile_provider': None},
                       {'action': 'fees.save', 'document': {}, 'profile_provider': 'asha'},
                       {'action': 'hours.save', 'document': {}, 'profile_provider': None},
                       {'action': 'bookings.range', 'document': None, 'profile_provider': 'asha'}):
            with self.subTest(change=change):
                values = base | change
                self.refused('SELECT appointment_system.plug_open(' + ','.join(
                    sql_value(values[name], kind) + '::' + kind for name, kind in ARGS) + ');', 'invalid plug request')


class ConnectionLinks(PlugFixture):
    """Room map §9.6 rule 3 (CR-M11, RD-61) in `plug_open`: a client owner asks a link only while the website has
    exactly one person who is not archived, only for that person's calendar, and only while it needs approving again."""

    def setUp(self):
        super().setUp()
        self.db.sql('TRUNCATE appointment_system.google_resource_grants CASCADE;'
                    "DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';"
                    'UPDATE appointment_system.plug_state SET writes_per_minute=600,requests_per_hour=6000;')
        self.addCleanup(self.db.sql, "DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';"
                                     'TRUNCATE appointment_system.google_resource_grants CASCADE;')

    def calendar(self, *, grant=True, **state):
        grant_id = str(uuid4())
        if grant:
            self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                        'resources,scopes,encrypted_grant,grant_format,grant_expires_at,revoked_at,last_error_code) VALUES(' +
                        literal(grant_id) + ",'doctor-asha','asha@example.test','synthetic-subject'," + literal(CLIENT) +
                        ",ARRAY['calendar_asha']," + literal(CALENDAR_SCOPES) + '::jsonb,' + literal('x' * 120) + ",'v1'," +
                        literal(state.get('expires', at(3600))) + ',' + literal(state.get('revoked')) + ',' +
                        literal(state.get('error')) + ');')
        self.db.sql("DELETE FROM appointment_system.google_resources WHERE resource='calendar_asha';"
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,'
                    "grant_id) VALUES('calendar_asha','asha@example.test'," + literal(CLIENT) + ',' +
                    literal('{' + CLIENT + '}') + '::text[],' + (literal(grant_id) if grant else 'NULL') + ');')

    def link(self, resource='calendar_asha', role='client_owner'):
        return self.open(action='connections.link', resource=resource, role=role, operation=str(uuid4()),
                         grants=None if role == 'master' else ['bookings.change', 'bookings.see'],
                         sid=hexdigest(), digest=hexdigest())['code']

    def test_only_while_the_one_person_s_calendar_needs_approving_again(self):
        for state in ({'error': 'google_reconnect_required'}, {'revoked': at(-60)}, {'expires': at(-60)}):
            with self.subTest(state=state):
                self.calendar(**state)
                self.assertEqual(self.link(), 'ok')
                for resource in ('calendar', 'calendar_meera', 'client_sheet', 'agency_sheet'):
                    self.assertEqual(self.link(resource), 'not_allowed')
        self.calendar()
        self.assertEqual(self.link(), 'not_allowed')
        self.calendar(grant=False)
        self.assertEqual(self.link(), 'not_allowed')
        self.assertEqual(self.link(role='master'), 'ok')
        self.assertEqual(self.link('client_sheet', role='master'), 'ok')

    def test_only_on_a_website_with_exactly_one_person(self):
        self.calendar(error='google_reconnect_required')
        two = deepcopy(self.document)
        second = deepcopy(two['providers'][0]) | {'id': 'meera'}
        two['providers'].append(second)
        self.with_document(two)
        self.assertEqual(self.link(), 'not_allowed')
        self.assertEqual(self.link(role='master'), 'ok')
        archived = deepcopy(two)
        archived['providers'][1].update(status='archived', shown=False)
        self.with_document(archived)
        self.assertEqual(self.link(), 'ok')


class LeaseLife(PlugFixture):
    def test_a_changed_ring_ends_the_lease(self):
        first = self.open()
        second = self.open(digest=hexdigest())
        self.assertEqual(second['code'], 'ok')
        self.assertNotEqual(second['lease_id'], first['lease_id'])
        self.assertEqual(self.lease_row(first['lease_id'])['ended_reason'], 'ring_changed')
        self.assertIsNotNone(self.company_session()['revoked_at'])

    def test_idle_expired_and_session_end(self):
        for reason, change in (('idle', "last_used_at=clock_timestamp()-interval '31 minutes'"),
                               # One instant (the statement's now()) for every time, so the lease's checks hold.
                               ('expired', 'ends_at=now(),fresh_until=least(fresh_until,now())'),
                               ('session_end', 'ends_at=now(),sxp=now(),fresh_until=least(fresh_until,now())')):
            with self.subTest(reason=reason):
                sid, digest = hexdigest(), hexdigest()
                answer = self.open(sid=sid, digest=digest)
                alive = ('SELECT appointment_system.plug_lease_alive(' + literal(answer['lease_id']) + ',' +
                         literal(self.owner) + ",'client_owner',NULL);")
                self.assertEqual(self.db.scalar(alive), 't')
                self.assertEqual(self.db.scalar(alive.replace("'client_owner'", "'master'")), 'f')
                self.db.sql('UPDATE appointment_system.plug_leases SET ' + change + ' WHERE id=' + literal(answer['lease_id']) + ';')
                self.assertEqual(self.db.scalar(alive), 'f')
                self.refused('SELECT appointment_system.control_authorize(' + literal(digest) + ",'service_controller');",
                             'company session rejected', role='postgres')
                again = self.open(sid=sid, digest=digest)
                self.assertEqual(self.lease_row(answer['lease_id'])['ended_reason'], reason)
                if reason == 'idle':
                    self.assertEqual(again['code'], 'ok')
                    self.assertNotEqual(again['lease_id'], answer['lease_id'])

    def test_a_lease_made_again_reuses_its_session_row_and_its_old_links_stay_dead(self):
        self.db.scalar('SELECT appointment_system.configure_google_resources(' + literal({
            'client_sheet': {'owner_email': 'practice@example.test', 'active_client': CLIENT, 'retained_clients': [CLIENT]}}) +
            '::jsonb);')
        first = self.open()
        link = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_owner_links(id,parent_digest,resource,resource_revision,'
                    "reference,reason,access_digest,body_hash) SELECT " + literal(link) + ',' + literal(self.digest) +
                    ",resource,revision,gen_random_uuid(),'Repair from the room'," + literal(hexdigest()) + ',' +
                    literal(hexdigest()) + " FROM appointment_system.google_resources WHERE resource='client_sheet';")
        self.db.sql("UPDATE appointment_system.plug_leases SET last_used_at=clock_timestamp()-interval '31 minutes';")
        second = self.open()
        self.assertNotEqual(second['lease_id'], first['lease_id'])
        self.assertEqual(self.lease_row(first['lease_id'])['ended_reason'], 'idle')
        session = self.company_session()
        self.assertEqual((session['revoked_at'], session['ended_reason']), (None, None))
        self.assertEqual(session['source_digest'], hashlib.sha256(('plug-lease:' + second['lease_id']).encode()).hexdigest())
        self.assertEqual(self.db.scalar('SELECT expires_at<=clock_timestamp() FROM appointment_system.google_resource_owner_links '
                                        'WHERE id=' + literal(link) + ';'), 't')

    def test_a_session_row_ended_elsewhere_ends_its_lease(self):
        first = self.open()
        self.db.sql("UPDATE appointment_system.control_company_sessions SET revoked_at=clock_timestamp(),ended_reason='restore' "
                    'WHERE token_hash=' + literal(self.digest) + ';')
        second = self.open()
        self.assertEqual(second['code'], 'ok')
        self.assertEqual(self.lease_row(first['lease_id'])['ended_reason'], 'engine_refused')
        self.assertIsNone(self.company_session()['revoked_at'])

    def test_a_request_on_a_lease_carries_its_session_end(self):
        self.open()
        self.assertEqual(self.open(sxp=at(7100)), {'code': 'plug_refused'})

    def test_six_parallel_first_reads_open_one_lease(self):
        barrier = Barrier(6)

        def first(_):
            barrier.wait()
            return self.open()
        with ThreadPoolExecutor(6) as pool:
            answers = list(pool.map(first, range(6)))
        self.assertEqual({answer['code'] for answer in answers}, {'ok'})
        self.assertEqual(len({answer['lease_id'] for answer in answers}), 1)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.plug_leases;'), '1')

    def test_ending_leases_by_session_or_all(self):
        made = [self.open(sid=hexdigest(), digest=hexdigest())['lease_id'] for _ in range(3)]
        end = 'SELECT appointment_system.plug_end_leases('
        sid = self.lease_row(made[0])['sid']
        self.assertEqual(self.db.scalar(end + "'signed_out'," + literal(sid) + ');'), '1')
        self.assertEqual(self.db.scalar(end + "'shut',NULL);"), '2')
        self.assertEqual(self.db.scalar(end + "'shut',NULL);"), '0')
        for reason in ("'bogus'", "'key_removed'", "'person_removed'", 'NULL'):
            self.refused(end + reason + ',NULL);', 'invalid lease end', role='postgres')
        self.assertEqual(self.db.scalar("SELECT string_agg(DISTINCT ended_reason,',' ORDER BY ended_reason) "
                                        'FROM appointment_system.plug_leases;'), 'shut,signed_out')

    def test_ending_one_lease_after_an_engine_refusal(self):
        answer = self.open()
        self.db.scalar('SELECT appointment_system.plug_end_lease(' + literal(answer['lease_id']) + ",'engine_refused');",
                       role=COMPANY)
        self.assertEqual(self.lease_row(answer['lease_id'])['ended_reason'], 'engine_refused')
        self.assertEqual(self.company_session()['ended_reason'], 'lease_ended')
        self.db.scalar('SELECT appointment_system.plug_end_lease(' + literal(answer['lease_id']) + ",'engine_refused');",
                       role=COMPANY)
        for reason in ("'shut'", 'NULL'):
            self.refused('SELECT appointment_system.plug_end_lease(' + literal(answer['lease_id']) + ',' + reason + ');',
                         'invalid lease end')

    def test_recording_an_outcome(self):
        self.open()
        self.db.sql('SELECT appointment_system.plug_record(' + literal(self.last_jti) + ",'cancelled');", role=COMPANY)
        self.db.sql('SELECT appointment_system.plug_record(' + literal(self.last_jti) + ",'later');", role=COMPANY)
        record = self.request()
        self.assertEqual(record['outcome'], 'cancelled')
        self.assertIsNotNone(record['finished_at'])
        for outcome in ("'Bad Code'", 'NULL'):
            self.refused('SELECT appointment_system.plug_record(' + literal(self.last_jti) + ',' + outcome + ');',
                         'invalid plug request')

    def test_shapes_python_never_sends_are_errors(self):
        for change in ({'jti': 'x'}, {'role': 'owner'}, {'provider': 'asha'}, {'sid': 'x'}, {'action': 'unknown'},
                       {'action': 'plug.sign_out'}, {'digest': None}, {'operation': '00000000-0000-0000-0000-000000000000'},
                       {'amr': ['a'] * 6}, {'kids': ['short']}, {'kids': None}, {'kids': [NEXT_KID, KID]}, {'sub': None},
                       {'sst': None}, {'sxp': None}, {'role': None}, {'role': 'client_staff'},
                       {'role': 'client_staff', 'provider': 'Asha'}, {'sid': None}, {'csrf': None}, {'jti': None}):
            with self.subTest(change=change):
                values = {'jti': hexdigest(), 'sub': self.owner, 'role': 'client_owner', 'provider': None, 'grants': ALL,
                          'sid': self.sid, 'sst': self.sst, 'sxp': self.sxp, 'auth_time': None, 'amr': None,
                          'action': 'bookings.range', 'operation': None, 'claim': None, 'reference': None, 'case': None,
                          'resource': None, 'digest': self.digest, 'csrf': self.csrf, 'document': None,
                          'profile_provider': None, 'kids': [KID], 'revision': None} | change
                self.refused('SELECT appointment_system.plug_open(' + ','.join(
                    sql_value(values[name], kind) + '::' + kind for name, kind in ARGS) + ');', 'invalid plug request')


class Engine(PlugFixture):
    def test_control_authorize_follows_the_lease_and_the_shut(self):
        answer = self.open()
        authorize = 'SELECT appointment_system.control_authorize(' + literal(self.digest) + ",'obligation_handler');"
        self.assertEqual(self.db.scalar(authorize), 'plug-client')
        self.db.sql("UPDATE appointment_system.plug_state SET shut=true,shut_at=clock_timestamp(),shut_by='operator';")
        self.refused(authorize, 'company session rejected', role='postgres')
        self.db.sql('UPDATE appointment_system.plug_state SET shut=false;')
        self.db.sql('UPDATE appointment_system.plug_leases SET ended_at=clock_timestamp(),ended_reason=\'shut\' WHERE id=' +
                    literal(answer['lease_id']) + ';')
        self.refused(authorize, 'company session rejected', role='postgres')

    def test_a_session_without_a_lease_is_refused(self):
        self.db.sql('INSERT INTO appointment_system.control_company_sessions(token_hash,subject,csrf_hash,restore_generation,'
                    "created_at,expires_at,fresh_until,credential_revision,last_used_at) SELECT " + literal(self.digest) +
                    ",'plug-client'," + literal(self.csrf) + ",restore_generation,clock_timestamp()-interval '1 minute',"
                    "clock_timestamp()+interval '1 hour',clock_timestamp()+interval '5 minutes',1,clock_timestamp() "
                    'FROM appointment_system.control_product_state;')
        self.refused('SELECT appointment_system.control_authorize(' + literal(self.digest) + ",'service_controller');",
                     'company session rejected', role='postgres')

    def test_provider_sessions_follow_the_lease(self):
        answer = self.open(sub=str(uuid4()), role='client_staff', provider='asha', grants=['bookings.see'])
        session = self.row('SELECT * FROM appointment_system.provider_sessions WHERE token_digest=' + literal(self.digest))
        self.assertEqual((session['method'], session['code_only'], session['credential_revision'], session['provider_id'],
                          session['device_label']), ('plug', True, 1, 'asha', 'plug'))
        # Chunk 02's security review L2: the provider login's read is site.state (the time context left the logins).
        context = ('SELECT appointment_system.studio_site_state(' + literal(self.digest) + ",'provider'," +
                   literal(self.origin + '/studio') + ');')
        self.assertEqual(self.db.value(context, role=PROVIDER)['code'], 'ok')
        check = 'SELECT appointment_system.provider_session_check(' + literal(self.digest) + ',false);'
        self.assertEqual(self.db.value(check)['provider_id'], 'asha')
        self.db.sql("UPDATE appointment_system.plug_state SET shut=true,shut_at=clock_timestamp(),shut_by='operator';")
        self.assertEqual(self.db.value(context, role=PROVIDER)['code'], 'access_unavailable')
        self.assertIsNone(self.db.value(check))
        self.db.sql('UPDATE appointment_system.plug_state SET shut=false;')
        self.db.scalar('SELECT appointment_system.plug_end_lease(' + literal(answer['lease_id']) + ",'engine_refused');",
                       role=COMPANY)
        self.assertEqual(self.db.value(context, role=PROVIDER)['code'], 'access_unavailable')
        ended = self.row('SELECT * FROM appointment_system.provider_sessions WHERE token_digest=' + literal(self.digest))
        self.assertEqual(ended['revoked_reason'], 'lease_ended')


class SignOutAndShut(PlugFixture):
    def sign_out(self, *, sid=None, jti=None, sub=None, role='client_owner'):
        self.last_jti = jti or hexdigest()
        return self.db.value('SELECT appointment_system.plug_sign_out(' + ','.join((
            literal(self.last_jti), literal(sub or self.owner) + '::uuid', literal(role), 'NULL', literal(sid or self.sid),
            literal(at(-60)) + '::timestamptz', "'{pwd}'::text[]", literal('{' + KID + '}') + '::text[]')) + ');',
            role=COMPANY)

    def test_sign_out_with_the_lease_is_final(self):
        first = self.open()
        self.assertEqual(self.sign_out(), {'code': 'signed_out'})
        self.assertEqual(self.lease_row(first['lease_id'])['ended_reason'], 'signed_out')
        self.assertEqual(self.company_session()['ended_reason'], 'lease_ended')
        record = self.request()
        self.assertEqual((record['action'], record['outcome'], record['kind'], record['amr']),
                         ('plug.sign_out', 'signed_out', 'write', ['pwd']))
        self.assertEqual(self.open(), {'code': 'sign_in_required'})
        self.assertEqual(self.sign_out(), {'code': 'signed_out'})
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.plug_sign_outs;'), '1')

    def test_any_valid_token_of_the_room_session_signs_it_out(self):
        """RD-48: with nothing open, by anyone the room signs for; the room also signs a key's sessions out when the
        master turns the key off (contract §9.5)."""
        self.assertEqual(self.sign_out(sub=str(uuid4())), {'code': 'signed_out'})
        self.assertEqual(self.sign_out(jti=self.last_jti), {'code': 'plug_refused'})
        self.assertEqual(self.open(), {'code': 'sign_in_required'})
        self.db.sql("UPDATE appointment_system.plug_state SET shut=true,shut_at=clock_timestamp(),shut_by='operator';")
        self.assertEqual(self.sign_out(sid=hexdigest()), {'code': 'plug_shut'})
        self.assertEqual(self.request()['outcome'], 'plug_shut')
        self.refused("SELECT appointment_system.plug_sign_out('x',gen_random_uuid(),'master',NULL," + literal(self.sid) +
                     ",NULL,NULL," + literal('{' + KID + '}') + ');', 'invalid plug request')
        self.refused('SELECT appointment_system.plug_sign_out(' + literal(hexdigest()) + ",gen_random_uuid(),'client_staff',"
                     'NULL,' + literal(self.sid) + ",NULL,NULL," + literal('{' + KID + '}') + ');', 'invalid plug request')

    def test_a_shut_cuts_off_older_sessions_and_needs_new_room_keys(self):
        self.open(kids=[KID, NEXT_KID])
        self.assertEqual(self.db.value("SELECT appointment_system.plug_operator_shut('A broken-into room');",
                                       role=MAINTENANCE), {'code': 'shut', 'leases_ended': 1})
        state = self.row('SELECT shut,shut_by,sessions_after IS NOT NULL AS cut,shut_kids,'
                         'appointment_system.plug_rotation_state() AS rotation FROM appointment_system.plug_state')
        self.assertEqual(state, {'shut': True, 'shut_by': 'operator', 'cut': True, 'shut_kids': [KID, NEXT_KID],
                                 'rotation': 'required'})
        reopen = "SELECT appointment_system.plug_reopen('Investigated; keys rotated');"
        self.assertEqual(self.db.value(reopen, role=MAINTENANCE), {'code': 'rotation_required'})
        self.assertEqual(self.open(kids=[NEXT_KID]), {'code': 'plug_shut'})
        self.assertEqual(self.db.value(reopen, role=MAINTENANCE), {'code': 'rotation_required'})
        # The redeployed website reports a key list sharing none of the old thumbprints, even while shut.
        rotated = 'r' * 43
        self.assertEqual(self.open(kids=[rotated]), {'code': 'plug_shut'})
        self.assertEqual(self.db.value(reopen, role=MAINTENANCE), {'code': 'reopened', 'was_shut': True})
        fresh = {'kids': [rotated], 'sid': hexdigest(), 'digest': hexdigest()}
        self.assertEqual(self.open(**fresh), {'code': 'sign_in_required'})
        self.assertEqual(self.open(sst=at(0), **fresh)['code'], 'ok')

    def test_the_operator_shuts_and_reopens(self):
        self.open()
        self.assertEqual(self.db.value("SELECT appointment_system.plug_operator_shut('A broken-into room');",
                                       role=MAINTENANCE), {'code': 'shut', 'leases_ended': 1})
        self.assertEqual(self.row('SELECT shut,shut_by,shut_kids,sessions_after IS NOT NULL AS cut '
                                  'FROM appointment_system.plug_state'),
                         {'shut': True, 'shut_by': 'operator', 'shut_kids': [KID], 'cut': True})
        self.open(kids=[NEXT_KID])
        self.assertEqual(self.db.value("SELECT appointment_system.plug_reopen('Checked the room');", role=MAINTENANCE),
                         {'code': 'reopened', 'was_shut': True})
        self.assertEqual(self.db.value("SELECT appointment_system.plug_reopen('Again');", role=MAINTENANCE)['was_shut'],
                         False)
        for statement in ("SELECT appointment_system.plug_reopen('x');", "SELECT appointment_system.plug_operator_shut('x');"):
            self.refused(statement, 'permission denied', role=COMPANY)
        for reason in ("' '", 'NULL', "'" + 'x' * 501 + "'"):
            self.refused('SELECT appointment_system.plug_reopen(' + reason + ');', 'invalid plug request', role=MAINTENANCE)
            self.refused('SELECT appointment_system.plug_operator_shut(' + reason + ');', 'invalid plug request',
                         role=MAINTENANCE)
        self.refused("UPDATE appointment_system.plug_state SET shut_by='room';", 'violates check constraint',
                     role='postgres')


class Grants(PlugFixture):
    def test_who_may_call_the_plug_functions(self):
        names = ['plug_lease_links_end', 'plug_close_lease', 'plug_lease_alive', 'plug_end_leases',
                 'plug_provision_identities', 'plug_end_lease', 'plug_effective', 'plug_section_ids',
                 'plug_settings_sections', 'plug_profile_sections', 'plug_section_members', 'plug_changes_allowed',
                 'plug_open_refusal', 'plug_limit_wait', 'plug_limits', 'plug_wait', 'plug_open', 'plug_record',
                 'plug_sign_out', 'plug_shut_now', 'plug_operator_shut', 'plug_reopen', 'plug_note_kids',
                 'plug_shut_marks', 'plug_rotation_state', 'plug_rotation_done', 'plug_operator_status',
                 'plug_operator_limits', 'operator_booking_switch', 'control_command_body', 'control_operator_answer']
        reach = self.db.value(
            "SELECT jsonb_object_agg(proname,jsonb_build_array(has_function_privilege('appointment_system_company_access',oid,'EXECUTE'),"
            "has_function_privilege('appointment_system_maintenance_access',oid,'EXECUTE'),"
            "has_function_privilege('appointment_system_provider_access',oid,'EXECUTE'),"
            "has_function_privilege('public',oid,'EXECUTE'))) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
            'AND proname=ANY(' + literal('{' + ','.join(names) + '}') + '::text[]);')
        self.assertEqual(set(reach), set(names))
        company = {'plug_open', 'plug_record', 'plug_sign_out', 'plug_end_lease'}
        maintenance = {'plug_reopen', 'plug_operator_shut', 'plug_provision_identities', 'plug_operator_status',
                       'plug_operator_limits', 'operator_booking_switch'}
        for name, (by_company, by_maintenance, by_provider, by_public) in reach.items():
            with self.subTest(name=name):
                self.assertEqual((by_company, by_maintenance, by_provider, by_public),
                                 (name in company, name in maintenance, False, False))

    def test_the_removed_objects_are_gone(self):
        """RD-48: no people, keys, policy, alerts or proof helpers; the room's shut (and its operation table) left with
        `plug.shut`. Their names are built here so this file names none of them outright."""
        tables = ['plug_' + name for name in ('people', 'passkeys', 'policy', 'operations')]
        functions = ['plug_' + name for name in ('person_keys', 'queue_alert', 'key_put', 'key_drop', 'person_drop',
                                                 'operation_seen', 'approver', 'keys_list', 'keys_add', 'keys_remove',
                                                 'people_add', 'people_remove', 'operator_key_add', 'operator_key_remove',
                                                 'operator_reconcile', 'operator_policy', 'operator_cool_off',
                                                 'note_count', 'key_usable', 'note_refusal', 'shut', 'request_hash')]
        found = self.db.value("SELECT jsonb_build_array((SELECT coalesce(jsonb_agg(relname),'[]') FROM pg_class WHERE "
                              "relnamespace='appointment_system'::regnamespace AND relname=ANY(" +
                              literal('{' + ','.join(tables) + '}') + "::text[])),(SELECT coalesce(jsonb_agg(proname),'[]') "
                              "FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname=ANY(" +
                              literal('{' + ','.join(functions) + '}') + '::text[])));')
        self.assertEqual(found, [[], []])
        columns = self.db.value("SELECT jsonb_object_agg(table_name,columns) FROM (SELECT table_name,jsonb_agg(column_name "
                                "ORDER BY column_name) columns FROM information_schema.columns WHERE table_schema="
                                "'appointment_system' AND table_name IN ('plug_state','plug_requests','plug_leases') "
                                'GROUP BY table_name) c;')
        self.assertNotIn('cool_off_minutes', columns['plug_state'])
        self.assertIn('sessions_after', columns['plug_state'])
        self.assertFalse({'proof', 'proof_key', 'touch_key'} & set(columns['plug_requests']))
        self.assertNotIn('proof_key', columns['plug_leases'])
        self.assertEqual(self.db.scalar("SELECT is_nullable FROM information_schema.columns WHERE table_schema="
                                        "'appointment_system' AND table_name='plug_leases' AND column_name='sst';"), 'NO')

    def test_the_catalogue_rows(self):
        self.assertEqual(int(self.db.scalar('SELECT count(*) FROM appointment_system.plug_actions;')), len(CATALOGUE))


class PsqlCompany:
    """The company login, through the owned target's psql: each call one statement, its parameters written in."""

    def __init__(self, db):
        self.db, self.calls = db, []

    @staticmethod
    def render(value):
        import json
        from psycopg.types.json import Jsonb
        if isinstance(value, Jsonb):
            return literal(json.dumps(value.obj, ensure_ascii=False))
        if isinstance(value, datetime):
            return literal(value.isoformat())
        if isinstance(value, list):
            return literal('{' + ','.join('"' + item + '"' for item in value) + '}')
        return literal(value)

    def call(self, statement, parameters=(), **options):
        import re
        values = iter(parameters)
        self.calls.append(statement)
        return self.db.value(re.sub(r'%s', lambda _: self.render(next(values)), statement) + ';', role=COMPANY)


class ThroughTheRoute(PlugFixture):
    """The whole route on this database: the room's signed requests, `plug_open`, a handler, `plug_record`, then
    `plug.sign_out`, with the website's own key rings making the lease's digests."""

    def setUp(self):
        super().setUp()
        from appointment_system.keys import KeyRing
        from . import plug_room as room
        from .test_plug_routes import FakeSettings, Recorder, client, wiring
        import time
        self.room = room
        self.start = int(time.time()) - 120
        self.master = str(uuid4())
        ring = KeyRing(self.declared['installation_id'], 'test', 'company-session', 'one', (('one', b'\x09' * 32),))
        self.company = PsqlCompany(self.db)
        self.recorder = Recorder(lambda context: (200, {'code': 'ok', 'scope': context.scope}))
        handlers = {name: self.recorder for name in CATALOGUE if name != 'plug.sign_out'}
        self.http = client(wiring(self.company, settings=FakeSettings(ring), handlers=handlers))

    def send(self, action, body, **options):
        # The room session's start and end are fixed at sign-in; every request of the session carries the same pair.
        options = {'sub': self.master, 'sid': self.sid, 'start': self.start} | options
        headers, raw = self.room.request(action, body, **options)
        return self.http.post(self.room.PREFIX + action, content=raw, headers=headers)

    def test_a_session_of_requests(self):
        answer = self.send('bookings.range', {'day': '2026-12-10'})
        self.assertEqual(answer.json(), {'code': 'ok', 'scope': 'owner'})
        lease = self.row("SELECT * FROM appointment_system.plug_leases WHERE role='master'")
        self.assertEqual(lease['identity'], 'plug-team')
        context = self.recorder.contexts[-1]
        self.assertEqual((lease['session_digest'], lease['id']), (context.session, str(context.lease_id)))
        self.assertEqual(self.db.scalar('SELECT appointment_system.control_authorize(' + literal(context.session) +
                                        ",'service_controller'," + literal(context.csrf) + ',true);'), 'plug-team')
        cancel = {'operation_id': str(uuid4()), 'claim_id': str(uuid4()), 'expected_revision': 1,
                  'reason': 'Cancelled from the room'}
        self.assertEqual(self.send('bookings.cancel', cancel).status_code, 200)
        self.assertEqual(self.send('bookings.cancel', cancel, start=self.start + 5).json(), {'code': 'plug_refused'})
        self.assertEqual(self.db.scalar("SELECT string_agg(coalesce(outcome,'-'),',' ORDER BY received_at) "
                                        'FROM appointment_system.plug_requests;'), 'ok,ok,plug_refused')
        self.assertEqual(self.send('plug.sign_out', {}).json(), {'code': 'signed_out'})
        self.assertEqual(self.send('bookings.range', {'day': '2026-12-10'}).json(), {'code': 'sign_in_required'})
        # The room session is kept only as its digest (security review M1).
        from appointment_system.plug_token import sid_digest
        kept = self.db.value('SELECT jsonb_build_array((SELECT array_agg(DISTINCT sid) FROM appointment_system.plug_requests),'
                             '(SELECT array_agg(DISTINCT sid) FROM appointment_system.plug_leases),'
                             '(SELECT array_agg(sid) FROM appointment_system.plug_sign_outs));')
        self.assertEqual(kept, [[sid_digest(self.sid)]] * 3)
        anywhere = ("SELECT count(*) FROM (SELECT to_jsonb(r)::text AS row FROM appointment_system.plug_requests r UNION ALL "
                    "SELECT to_jsonb(l)::text FROM appointment_system.plug_leases l UNION ALL SELECT to_jsonb(o)::text "
                    "FROM appointment_system.plug_sign_outs o) x WHERE row LIKE " + literal('%' + self.sid + '%') + ';')
        self.assertEqual(self.db.scalar(anywhere), '0')


def installation_business():
    from .fixtures import business
    return business()


if __name__ == '__main__':
    unittest.main()
