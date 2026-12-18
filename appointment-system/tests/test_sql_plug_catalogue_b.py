"""068 on a real database (contract `docs/room-plug.md` §15.3; room map §9.2, §9.6; build map 09 §15 rows D6, P-R1,
P-R2), all invented: the six catalogue rows, the logins' reach, the access record `searched`, room map §9.6 rule 4 in
`plug_open` with the Python checks bypassed (the vectors are `test_plug_catalogue_b`'s), and each read and write of
part B through the login and the lease the plug uses, for each role: the master and the client owner in owner scope
through the company login, client staff in provider scope through the provider login. The handlers of
`plug_actions_b` then run on the same database (`PlugHandlers`), so what the engine answers here is what the plug
answers. Bookings are written directly (`test_sql_days_off.DaysOffFixture`)."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from appointment_system import plug_actions_b as part_b
from appointment_system.plug_catalogue import CATALOGUE
from appointment_system.plug_token import PlugRefused
from tools.checks.sql_target import literal
from .test_plug_catalogue import ROW, as_rows, rule_one
from .test_plug_catalogue_b import GRANTS, NEW, RETRY_VECTORS, item_of
from .test_plug_days_off import Company, Portal
from .test_sql_days_off import ROLES, DaysOffFixture, local, minutes_from_now
from .test_sql_plug_leases import CALENDAR_SCOPES, CLIENT as GOOGLE_CLIENT, PlugFixture
from .plug_fixtures import lease

MIGRATION = Path(__file__).parents[1] / 'engine/appointment_system/migrations/068_plug_catalogue_b.sql'
COMPANY, PROVIDER = 'abs_company', 'abs_provider'
NOTE = 'Sent again from the room'


def migration_rows():
    text = MIGRATION.read_text(encoding='utf-8')
    section = text[text.index('INSERT INTO appointment_system.plug_actions'):]
    section = section[:section.index(';')]
    rows = {}
    for match in ROW.finditer(section):
        name, kind, scope, roles, features, old = match.groups()
        rows[name] = (kind, scope, frozenset(filter(None, roles.split(','))),
                      frozenset(filter(None, features.split(','))), old == 'true')
    return rows


class CatalogueAndReach(PlugFixture):
    def setUp(self):
        super().setUp()
        # The limits come before the role check: lift them for the many requests of these vectors.
        self.db.sql('UPDATE appointment_system.plug_state SET writes_per_minute=600,reads_per_minute=6000,'
                    'requests_per_hour=100000;')

    def test_the_rows_in_the_table_the_migration_and_python(self):
        self.assertEqual(migration_rows(), {name: row for name, row in as_rows(CATALOGUE).items() if name in NEW})
        rows = self.db.value("SELECT jsonb_object_agg(name,jsonb_build_array(kind,scope,roles,features,old_format)) "
                             'FROM appointment_system.plug_actions;')
        found = {name: (kind, scope, frozenset(roles), frozenset(features), old)
                 for name, (kind, scope, roles, features, old) in rows.items()}
        self.assertEqual(found, as_rows(CATALOGUE))
        self.assertEqual(rule_one({name: (roles, features) for name, (_, _, roles, features, _) in found.items()}), [])

    def test_the_migration_is_plain_ascii_and_names_no_project_folder(self):
        text = MIGRATION.read_bytes()
        self.assertTrue(all(byte < 128 for byte in text))
        self.assertNotIn(b'/mnt/', text)
        self.assertNotIn(b'Coding', text)

    def test_the_logins_reach(self):
        def can(login, function):
            return self.db.scalar("SELECT has_function_privilege('" + login + "','appointment_system." + function +
                                  "','EXECUTE');") == 't'
        company = 'appointment_system_company_access'
        provider = 'appointment_system_provider_access'
        # 070 (build map 7.4; the owner's decision of 8 December 2026): a team member's key searches her own bookings,
        # so the search reaches the provider login too.
        for function in ('studio_site_state(text,text,text)', 'studio_site_retry(text,text,text,uuid,text,integer,text)',
                         'studio_move_times(text,text,text,uuid)', 'plug_booking_search(text,text,text,text,text,text)'):
            with self.subTest(function=function):
                self.assertTrue(can(company, function) and can(provider, function))
        for function in ('plug_payments(text,text,text,text)', 'plug_inquiries(text,text,text,uuid)',
                         'plug_payment_accounts(text,text,text)',
                         'plug_refund_close(text,text,text,uuid,uuid,text)',
                         'studio_inbox_review(text,text,text,uuid,text,integer,text)'):
            with self.subTest(function=function):
                self.assertTrue(can(company, function))
                self.assertFalse(can(provider, function))
        # Rulings P-R1, B-R (2) and B4-R: nothing calls them, so 068 drops them; B-R (3): site.state reads no incidents,
        # so read_operation_incidents leaves the company login (the function stays for the operator and the monitor).
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
                                        "AND proname IN ('studio_resolve_time','studio_action_result',"
                                        "'entry_studio_action_result');"), '0')
        self.assertFalse(can(company, 'read_operation_incidents(text)'))
        self.assertFalse(can(provider, 'read_operation_incidents(text)'))
        # The inbox's other functions stay revoked (064); 068's internal helpers reach no login.
        for function in ('studio_inbox_list(text,text,text,text,text)', 'studio_inbox_detail(text,text,text,text)',
                         'studio_inbox_retry(text,text,text,uuid,text,integer,text)',
                         'plug_message_failed(uuid,timestamp with time zone)', 'plug_payment_lines()',
                         'plug_money_to_do()', 'plug_payment_figures(timestamp with time zone)'):
            with self.subTest(function=function):
                self.assertFalse(can(company, function))
                self.assertFalse(can(provider, function))
                self.assertFalse(can('public', function))

    def test_the_access_record_searched(self):
        good = ("INSERT INTO appointment_system.staff_access_events(actor,scope_kind,what,day_from,day_to,rows) "
                "VALUES('company:" + 'a' * 64 + "','owner','searched',current_date-366,current_date+366,0);")
        self.db.sql('BEGIN;' + good + 'ROLLBACK;')
        for bad in (good.replace("'searched'", "'peeked'"), good.replace(',0);', ',NULL);')):
            with self.subTest(bad=bad):
                result = self.db.sql('BEGIN;' + bad + 'ROLLBACK;', check=False)
                self.assertNotEqual(result.returncode, 0)

    def test_rule_four_in_plug_open_without_python(self):
        for kind, role, grant, allowed in RETRY_VECTORS:
            with self.subTest(kind=kind, role=role, grant=grant):
                answer = self.open(role=role, provider='asha' if role == 'client_staff' else None,
                                   grants=None if grant is None else GRANTS[grant], action='site.retry',
                                   operation=str(uuid4()), resource=item_of(kind), sid=self.hex(), digest=self.hex())
                self.assertEqual(answer['code'], 'ok' if allowed else 'not_allowed')
        for item in (None, 'enquiry:' + str(uuid4()), 'delivery:x', 'record:client:booking:' + str(uuid4()) + ':0',
                     'record:team:booking:' + str(uuid4()) + ':1'):
            with self.subTest(item=item):
                self.assertEqual(self.open(role='master', action='site.retry', operation=str(uuid4()), resource=item,
                                           sid=self.hex(), digest=self.hex())['code'], 'not_allowed')
        # The row's own features first: a client key with neither change value never reaches the item rule.
        self.assertEqual(self.open(action='site.retry', grants=['bookings.see'], operation=str(uuid4()),
                                   resource=item_of('delivery'), sid=self.hex(), digest=self.hex())['code'], 'not_allowed')

    def test_each_new_action_s_roles_and_features_in_plug_open(self):
        bodies = {'site.retry': {'operation': str(uuid4()), 'resource': item_of('message')},
                  'inquiries.answered': {'operation': str(uuid4())}}
        for name in NEW:
            rule = CATALOGUE[name]
            for role in ROLES:
                with self.subTest(action=name, role=role):
                    given = dict(bodies.get(name, {}), action=name, role=role, sid=self.hex(), digest=self.hex(),
                                 provider='asha' if role == 'client_staff' else None,
                                 grants=None if role == 'master' else sorted(GRANTS['both'] + ['payments.see']))
                    if 'operation' in given:
                        given['operation'] = str(uuid4())
                    self.assertEqual(self.open(**given)['code'], 'ok' if role in rule.roles else 'not_allowed')
                    if role != 'master' and role in rule.roles and rule.features:
                        given.update(grants=['hours.see'], sid=self.hex(), digest=self.hex())
                        if 'operation' in given:
                            given['operation'] = str(uuid4())
                        self.assertEqual(self.open(**given)['code'], 'not_allowed')

    def test_plug_open_keeps_the_key_s_features_on_its_lease(self):
        # Chunk 02's security review L3: the lease keeps the effective features of the request that last used it, and
        # the master's lease none (what studio_site_state filters by).
        def features(answer):
            kept = self.db.value('SELECT to_jsonb(features) FROM appointment_system.plug_leases WHERE id=' +
                                 literal(answer['lease_id']) + ';')
            return None if kept is None else sorted(kept)
        sid, digest = self.hex(), self.hex()
        first = self.open(action='site.state', grants=['bookings.see'], sid=sid, digest=digest)
        self.assertEqual(features(first), ['bookings.see'])
        again = self.open(action='site.state', grants=['bookings.see', 'inquiries.see'], sid=sid, digest=digest)
        self.assertEqual((again['lease_id'], features(again)), (first['lease_id'], ['bookings.see', 'inquiries.see']))
        staff = self.open(role='client_staff', provider='asha', action='site.state', grants=GRANTS['bookings'],
                          sid=self.hex(), digest=self.hex())
        self.assertEqual(features(staff), sorted(GRANTS['bookings']))
        self.assertIsNone(features(self.open(role='master', action='site.state', sid=self.hex(), digest=self.hex())))
        bad = self.db.sql("UPDATE appointment_system.plug_leases SET features=ARRAY['bookings.see'] WHERE role='master';"
                          "UPDATE appointment_system.plug_leases SET features=ARRAY['see_everything'];", check=False)
        self.assertNotEqual(bad.returncode, 0)

    def hex(self):
        return uuid4().hex + uuid4().hex


class PartB(DaysOffFixture):
    """The engine side of part B, through the plug's logins and leases."""

    def setUp(self):
        super().setUp()
        self.db.sql(self.CLEAN)
        self.addCleanup(self.db.sql, self.CLEAN)

    # Every row these tests write that the booking's own clean-up (`forget`) does not remove. Payment accounts are
    # kept by a trigger, so they go with triggers off.
    CLEAN = ('SET client_min_messages=warning;TRUNCATE appointment_system.staff_reviews,appointment_system.message_jobs,'
             'appointment_system.message_connections,appointment_system.enquiries CASCADE;'
             'SET session_replication_role=replica;DELETE FROM appointment_system.provider_payment_accounts;')

    # ---------- arranging ----------

    def state(self, role):
        return self.call(role, 'studio_site_state')

    def kinds(self, answer, kind):
        return [item for item in answer['items'] if item['kind'] == kind]

    def failed_message(self, booking, *, kind='booking', channel='whatsapp', state='failed', delivery=None,
                       subject='booking', created='clock_timestamp()'):
        job = str(uuid4())
        # The booking's own rows of this message (its insert queued them, 053) make way for this one.
        self.db.sql(
            'DELETE FROM appointment_system.message_jobs WHERE event_key=\'\' AND channel=' + literal(channel) + ' AND '
            + ('booking_id=' + literal(booking['booking']) + ' AND kind=' + literal(kind) if subject == 'booking'
               else "subject='team'") + ';'
            'INSERT INTO appointment_system.message_jobs(id,subject,booking_id,provider_id,revision,event_key,kind,recipient,'
            'channel,lane,language,message_state,template_keys,pack_revision,snapshot,state,delivery,provider_request_id,'
            'last_error_code,created_at,sent_at) VALUES(' + literal(job) + ',' + literal(subject) + ',' +
            (literal(booking['booking']) if subject == 'booking' else 'NULL') + ',' +
            ('NULL' if subject == 'booking' else "'asha'") + ",1,''," + literal(kind if subject == 'booking' else 'teamNotice') +
            ',' + ("'visitor'" if subject == 'booking' else "'team'") + ',' + literal(channel) + ",'messages','en','-',"
            "ARRAY['booking_v1'],1,'{\"format\":3}'::jsonb," + literal(state) + ',' + literal(delivery) + ',' +
            literal(None if delivery is None else 'synthetic-request-' + job[:8]) + ",'provider_refused'," + created +
            ',' + ('clock_timestamp()' if state == 'sent' else 'NULL') + ');')
        return job

    def ready(self, channel='whatsapp'):
        self.db.sql('INSERT INTO appointment_system.message_connections(channel,state,mode,sender,checked_at) VALUES(' +
                    literal(channel) + ",'ready','live','SyntheticSender',clock_timestamp()) ON CONFLICT(channel) DO UPDATE "
                    "SET state='ready';")

    def enquiry(self, *, minutes_ago=5, subject='Course question'):
        request = str(uuid4())
        self.db.sql(
            'INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,'
            'code_expires_at,resend_after,created_at,verified_at) VALUES(' + literal(request) + ",'" + 'e' * 64 + "','" +
            'b' * 64 + "','" + 'c' * 64 + "'," + literal({'name': 'Neha Srivastava', 'subject': subject,
                                                           'email': 'neha@example.test', 'message': 'Is Sunday open?'}) +
            "::jsonb,clock_timestamp()+interval '1 hour',clock_timestamp(),clock_timestamp()-make_interval(mins=>" +
            str(minutes_ago + 1) + '),clock_timestamp()-make_interval(mins=>' + str(minutes_ago) + '));')
        return request

    def refund_item(self, booking, cause='cancelled'):
        self.db.sql('INSERT INTO appointment_system.booking_refund_items(booking_id,operation_id,cause,amount_paise,currency) '
                    'VALUES(' + literal(booking['booking']) + ',' + literal(str(uuid4())) + ',' + literal(cause) +
                    ",60000,'INR');")

    def grant(self, resource, **state):
        grant_id = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                    'resources,scopes,encrypted_grant,grant_format,grant_expires_at,revoked_at,last_error_code) VALUES(' +
                    literal(grant_id) + ",'doctor-" + resource[9:] + "'," + literal(resource[9:] + '@example.test') +
                    ",'synthetic-subject'," + literal(GOOGLE_CLIENT) + ',ARRAY[' + literal(resource) + '],' +
                    literal(CALENDAR_SCOPES) + '::jsonb,' + literal('x' * 120) + ",'v1'," +
                    literal(state.get('expires', (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())) + ',' +
                    literal(state.get('revoked')) + ',' + literal(state.get('error')) + ');'
                    'UPDATE appointment_system.google_resources SET grant_id=' + literal(grant_id) + ' WHERE resource=' +
                    literal(resource) + ';')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.google_resources SET grant_id=NULL WHERE resource=' +
                        literal(resource) + ';DELETE FROM appointment_system.google_resource_grants WHERE id=' +
                        literal(grant_id) + ';')


class SiteState(PartB):
    def test_head_counts_and_providers_in_each_scope(self):
        self.book('asha', local(0, '23:00') if datetime.now().hour < 22 else local(1, '10:00'))
        self.book('asha', local(2, '10:00'))
        self.book('meera', local(2, '11:00'))
        self.book('meera', local(3, '11:00'), state='cancelled')
        for role in ROLES:
            with self.subTest(role=role):
                answer = self.state(role)
                self.assertEqual(answer['code'], 'ok')
                self.assertEqual(answer['booking'], {'enabled': True})
                self.assertEqual(answer['timezone'], 'Asia/Kolkata')
                self.assertEqual(len(answer['counts']), 8)
                self.assertEqual(answer['counts'][0]['day'], answer['today'])
                self.assertEqual(answer['counts'][2]['bookings'], 1 if role == 'client_staff' else 2)
                self.assertEqual(answer['counts'][3]['bookings'], 0)
                self.assertEqual(sum(day['bookings'] for day in answer['counts']), 2 if role == 'client_staff' else 3)
                self.assertEqual([item['id'] for item in answer['providers']],
                                 ['asha'] if role == 'client_staff' else ['asha', 'meera'])
                self.assertEqual(set(answer['providers'][0]), {'id', 'names', 'status', 'shown'})
                self.assertEqual('figures' in answer, role == 'master')
        self.assertEqual(self.state('master')['figures']['bookings_today'], self.state('master')['counts'][0]['bookings'])

    def test_people_inside_closed_time_in_scope(self):
        inside = self.book('asha', local(3, '10:00'), name='Farhan Siddiqui', phone='+919800000011')
        theirs = self.book('meera', local(3, '10:00'))
        self.book('asha', local(4, '10:00'))
        closed = self.close('master', '*', local(3, '09:00'), local(3, '13:00'))
        for role in ROLES:
            with self.subTest(role=role):
                found = self.kinds(self.state(role), 'inside_closed_time')
                self.assertEqual(sorted(item['claim_id'] for item in found),
                                 [inside['claim']] if role == 'client_staff' else sorted([inside['claim'], theirs['claim']]))
                found = [item for item in found if item['claim_id'] == inside['claim']]
                self.assertEqual({name: found[0][name] for name in ('name', 'mobile', 'provider_id', 'revision', 'state')},
                                 {'name': 'Farhan Siddiqui', 'mobile': '+919800000011', 'provider_id': 'asha',
                                  'revision': 1, 'state': 'confirmed'})
        # Reopened for Asha only (063): her booking is no longer inside closed time, Meera's still is.
        asha_claim = self.db.scalar('SELECT id FROM appointment_system.slot_claims WHERE booking_id IS NULL AND '
                                    "resource_id='asha' AND id=ANY(" + literal('{' + ','.join(closed['claim_ids']) + '}') +
                                    '::uuid[]) LIMIT 1;')
        self.reopen('master', asha_claim)
        self.assertEqual([item['claim_id'] for item in self.kinds(self.state('master'), 'inside_closed_time')],
                         [theirs['claim']])
        self.assertEqual(self.kinds(self.state('client_staff'), 'inside_closed_time'), [])

    def test_money_and_connections_only_for_the_master(self):
        paid = self.book('asha', local(5, '10:00'), payment='online', paid=True, refunded=True)
        self.refund_item(paid)
        self.db.sql("INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,state) "
                    "VALUES('meera','SyntheticMeera','test','waiting');")
        self.grant('calendar_meera', revoked=datetime.now(timezone.utc).isoformat())
        master = self.state('master')
        refund = self.kinds(master, 'refund_to_make')
        self.assertEqual([(item['reference'], item['amount_paise'], item['refund_seen_paise'], item['cause'])
                          for item in refund], [(paid['request'], 60000, 60000, 'cancelled')])
        self.assertEqual([(item['provider_id'], item['state']) for item in self.kinds(master, 'payment_account')],
                         [('meera', 'waiting')])
        self.assertEqual([item['resource'] for item in self.kinds(master, 'google')], ['calendar_meera'])
        self.assertEqual(master['figures']['money'], [{'currency': 'INR', 'paid_paise': 60000, 'refunded_paise': 60000}])
        for role in ('client_owner', 'client_staff'):
            with self.subTest(role=role):
                answer = self.state(role)
                self.assertEqual({item['kind'] for item in answer['items']} &
                                 {'refund_to_make', 'payment_case', 'payment_account', 'approval', 'record',
                                  'record_delivery', 'team_message', 'google'}, set())
                self.assertNotIn('figures', answer)

    def test_a_stopped_calendar_for_the_one_person_s_owner_and_her_own_staff_key(self):
        self.grant('calendar_asha', error='google_reconnect_required')
        self.assertEqual([item['resource'] for item in self.kinds(self.state('client_staff'), 'google')], ['calendar_asha'])
        # Two people: the client owner sees none (room map section 9.6 rule 3).
        self.assertEqual(self.kinds(self.state('client_owner'), 'google'), [])
        one = self.db.value('SELECT p.specification FROM appointment_system.intake_settings s JOIN '
                            'appointment_system.booking_policies p ON p.version=s.policy_version;')
        for provider in one['providers']:
            if provider['id'] == 'meera':
                provider['status'] = 'archived'
        spec = literal(one) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=appointment_system.settings_digest(' +
                    spec + ') WHERE singleton;')
        self.assertEqual([item['resource'] for item in self.kinds(self.state('client_owner'), 'google')], ['calendar_asha'])

    def test_failed_messages_and_inquiries(self):
        booking = self.book('asha', local(3, '10:00'), name='Neha Srivastava')
        other = self.book('meera', local(3, '11:00'))
        job = self.failed_message(booking)
        self.failed_message(other, channel='sms', state='sent', delivery='failed')
        team = self.failed_message(booking, subject='team', channel='email')
        self.enquiry()
        answered = self.enquiry(minutes_ago=10)
        self.db.sql('INSERT INTO appointment_system.staff_reviews(operation_id,item_key,revision,actor,note) VALUES(' +
                    literal(str(uuid4())) + ',' + literal('enquiry:' + answered) + ",1,'company:" + 'a' * 64 +
                    "','Answered from the room');")
        master, staff = self.state('master'), self.state('client_staff')
        self.assertEqual(sorted(item['key'] for item in self.kinds(master, 'booking_message')),
                         sorted(['message:' + job, 'message:' + self.db.scalar(
                             "SELECT id FROM appointment_system.message_jobs WHERE channel='sms' AND delivery='failed';")]))
        self.assertEqual([item['key'] for item in self.kinds(staff, 'booking_message')], ['message:' + job])
        self.assertEqual(self.kinds(staff, 'booking_message')[0]['mobile'], '+919876543212')
        self.assertEqual([item['key'] for item in self.kinds(master, 'team_message')], ['message:' + team])
        self.assertEqual(self.kinds(self.state('client_owner'), 'team_message'), [])
        self.assertEqual(self.kinds(master, 'inquiries'), [{'kind': 'inquiries', 'waiting': 1}])
        self.assertEqual(master['figures']['inquiries_waiting'], 1)
        self.assertEqual(self.kinds(staff, 'inquiries'), [])
        # A message retried is no longer listed; the retry that failed in turn is.
        self.ready()
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'message:' + job, 0, NOTE)['code'],
                         'retry_queued')
        self.assertEqual(self.kinds(self.state('client_staff'), 'booking_message'), [])

    def team_copy(self, booking):
        """The team's email copy of the booking's cancellation (053's copy_management_notification writes it for every
        notice to her while `messages.team_copy` is on), waiting for a look, as the converted clinics have them."""
        job = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.delivery_jobs(id,booking_id,kind,recipient_role,booking_revision,state) '
                    'SELECT ' + literal(job) + ",id,'booking_cancelled','agency',revision,'needs_review' FROM "
                    'appointment_system.bookings WHERE id=' + literal(booking['booking']) + ';')
        return job

    def test_the_team_s_copy_reaches_only_the_master(self):
        # Chunk 02's security review M1 (RD-42): listed for the master only, and only the master sends it again; the
        # client's own copy stays an item for every key in scope.
        booking = self.book('asha', local(3, '10:00'))
        self.cancel('master', booking)
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='needs_review' WHERE booking_id=" +
                    literal(booking['booking']) + " AND recipient_role='client';")
        own = 'delivery:' + self.db.scalar("SELECT id FROM appointment_system.delivery_jobs WHERE recipient_role='client' "
                                           'AND booking_id=' + literal(booking['booking']) + ';')
        team = 'delivery:' + self.team_copy(booking)
        for role in ROLES:
            with self.subTest(role=role):
                listed = {item['key']: item['recipient'] for item in self.kinds(self.state(role), 'booking_message')}
                self.assertEqual(listed, {own: 'client', team: 'agency'} if role == 'master' else {own: 'client'})
                if role != 'master':
                    self.assertEqual(self.call(role, 'studio_site_retry', str(uuid4()), team, 0, NOTE),
                                     {'code': 'item_unavailable'})
                    self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.delivery_jobs WHERE id=' +
                                                    literal(team[9:]) + ';'), 'needs_review')
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), team, 0, NOTE)['code'], 'retry_queued')

    def test_each_item_and_the_counts_only_with_the_key_s_feature_in_the_engine(self):
        # Chunk 02's security review L3: studio_site_state filters by the features plug_open kept on the lease (the
        # vectors of test_plug_catalogue_b's state_for); a client lease with none shows nothing that needs one.
        booking = self.book('asha', local(3, '10:00'), name='Neha Srivastava')
        self.failed_message(booking)
        self.enquiry()
        cases = ((['bookings.see'], {'booking_message'}, True), (['inquiries.see'], {'inquiries'}, False),
                 (['bookings.see', 'inquiries.see'], {'booking_message', 'inquiries'}, True),
                 (['hours.see'], set(), False), (None, {'booking_message', 'inquiries'}, True))
        for role in ('client_owner', 'client_staff'):
            for features, kinds, counts in cases:
                with self.subTest(role=role, features=features):
                    holder = lease(self.db, role=role, provider='asha' if role == 'client_staff' else None,
                                   features=features)
                    self.holders[role] = holder
                    answer = self.state(role)
                    expected = kinds - {'inquiries'} if role == 'client_staff' else kinds
                    self.assertEqual({item['kind'] for item in answer['items']}, expected)
                    self.assertEqual('counts' in answer, counts)
                    self.assertNotIn('figures', answer)
            with self.subTest(role=role, features='none kept'):
                self.db.sql('UPDATE appointment_system.plug_leases SET features=NULL WHERE session_digest=' +
                            literal(self.holders[role][0]) + ';')
                answer = self.state(role)
                self.assertEqual((answer['items'], 'counts' in answer), ([], False))
                self.assertEqual([item['id'] for item in answer['providers']],
                                 ['asha'] if role == 'client_staff' else ['asha', 'meera'])
        master = self.state('master')
        self.assertEqual({'booking_message', 'inquiries'} <= {item['kind'] for item in master['items']}, True)
        self.assertIn('counts', master)

    def test_owner_scope_only_where_it_must_be(self):
        for role, function, values in (('client_staff', 'plug_payments', (None,)),
                                       ('client_staff', 'plug_inquiries', (None,))):
            with self.subTest(function=function), self.assertRaises(Exception):
                self.call(role, function, *values)
        # 070 (build map 7.4; the owner's decision of 8 December 2026): a team member's key searches her own bookings
        # only (in full: test_sql_staff_own.FindOwn).
        self.book('asha', local(2, '10:00'))
        self.book('meera', local(2, '11:00'))
        found = self.call('client_staff', 'plug_booking_search', None, None, 'Synthetic Visitor')
        self.assertEqual([item['provider_id'] for item in found['items']], ['asha'])
        session, csrf, client, place = self.holders['client_owner']
        answer = self.db.value('SELECT appointment_system.studio_site_state(' + literal('f' * 64) + ',' + literal(client) +
                               ',' + literal(place) + ');', role=COMPANY)
        self.assertEqual(answer, {'code': 'access_unavailable'})


class Retry(PartB):
    def test_a_failed_message_is_queued_again_as_a_new_row(self):
        booking = self.book('asha', local(3, '10:00'))
        job = self.failed_message(booking)
        self.assertEqual(self.call('client_staff', 'studio_site_retry', str(uuid4()), 'message:' + job, 0, NOTE),
                         {'code': 'retry_unavailable'})  # WhatsApp is not connected
        self.ready()
        operation = str(uuid4())
        self.assertEqual(self.call('client_staff', 'studio_site_retry', operation, 'message:' + job, 0, NOTE),
                         {'code': 'retry_queued', 'revision': 1})
        made = self.db.value("SELECT to_jsonb(j) FROM appointment_system.message_jobs j WHERE event_key='retry:" + operation + "';")
        self.assertEqual((made['state'], made['kind'], made['channel'], made['booking_id'], made['snapshot']),
                         ('pending', 'booking', 'whatsapp', booking['booking'], {'format': 3}))
        self.assertEqual(self.call('client_staff', 'studio_site_retry', operation, 'message:' + job, 0, NOTE),
                         {'code': 'retry_queued', 'revision': 1})
        self.assertEqual(self.call('client_staff', 'studio_site_retry', operation, 'message:' + job, 0, 'Other words'),
                         {'code': 'request_conflict'})
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'message:' + job, 1, NOTE),
                         {'code': 'item_unavailable'})

    def test_the_item_s_kind_scope_and_state(self):
        booking = self.book('asha', local(3, '10:00'))
        theirs = self.book('meera', local(3, '11:00'))
        mine, other = self.failed_message(booking), self.failed_message(theirs)
        team = self.failed_message(booking, subject='team', channel='email')
        sent = self.failed_message(booking, kind='moved', state='sent')
        self.ready()
        cases = (('client_staff', 'message:' + other, 'item_unavailable'),
                 ('client_owner', 'message:' + team, 'item_unavailable'),
                 ('client_owner', 'message:' + sent, 'item_unavailable'),
                 ('client_owner', 'message:' + str(uuid4()), 'item_unavailable'),
                 ('client_owner', 'payment:' + str(uuid4()), 'item_unavailable'),
                 ('master', 'payment:' + str(uuid4()), 'item_unavailable'),
                 ('client_staff', 'enquiry-delivery:' + str(uuid4()), 'item_unavailable'),
                 ('client_owner', 'delivery:' + str(uuid4()), 'item_unavailable'),
                 ('client_owner', 'message:' + mine, 'revision_changed'))
        for role, item, code in cases:
            with self.subTest(role=role, item=item):
                revision = 3 if code == 'revision_changed' else 0
                self.assertEqual(self.call(role, 'studio_site_retry', str(uuid4()), item, revision, NOTE)['code'], code)
        for bad in (('enquiry:' + str(uuid4()), 0, NOTE), ('message:' + mine, -1, NOTE), ('message:' + mine, 0, 'x'),
                    ('message:' + mine, 0, 'two\nlines')):
            with self.subTest(bad=bad):
                self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), *bad), {'code': 'invalid_request'})
        # The team's notice by the master; then the wait of a minute for the same item.
        self.ready('whatsapp')
        if self.db.scalar('SELECT count(*) FROM appointment_system.mail_connection;') == '0':
            self.db.sql('INSERT INTO appointment_system.mail_connection(account_id,active_key_id,retained_keys,'
                        "legacy_identities,daily_allowance,rolling_allowance) VALUES('synthetic','key1',ARRAY['key1'],"
                        "'[]'::jsonb,100,3000);")
            self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.mail_connection;')
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'message:' + team, 0, NOTE)['code'],
                         'retry_queued')

    def test_a_message_about_a_booking_that_changed_or_started_stays(self):
        self.ready()
        started = self.book('asha', minutes_from_now(-30))
        moved = self.book('asha', local(3, '10:00'))
        late = self.failed_message(started)
        old = self.failed_message(moved)
        self.db.sql('UPDATE appointment_system.bookings SET revision=2 WHERE id=' + literal(moved['booking']) + ';')
        for job in (late, old):
            with self.subTest(job=job):
                self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'message:' + job, 0, NOTE)['code'],
                                 'item_unavailable')
        off = self.book('asha', local(4, '10:00'))
        job = self.failed_message(off, channel='sms')
        self.ready('sms')
        spec = self.db.value('SELECT p.specification FROM appointment_system.intake_settings s JOIN '
                             'appointment_system.booking_policies p ON p.version=s.policy_version;')
        spec['messages']['channels']['sms'] = False
        text = literal(spec) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + text + '),' + text + ') ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=appointment_system.settings_digest(' +
                    text + ') WHERE singleton;')
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'message:' + job, 0, NOTE)['code'],
                         'retry_unavailable')

    def test_a_delivery_job_in_each_scope_and_never_the_agency_copy_for_a_client(self):
        booking = self.book('asha', local(3, '10:00'))
        self.cancel('master', booking)
        jobs = {(row['recipient_role']): row['id'] for row in self.db.value(
            "SELECT jsonb_agg(jsonb_build_object('id',id,'recipient_role',recipient_role)) FROM appointment_system.delivery_jobs "
            'WHERE booking_id=' + literal(booking['booking']) + ';')}
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='needs_review' WHERE booking_id=" +
                    literal(booking['booking']) + ';')
        self.assertEqual(self.call('client_owner', 'studio_site_retry', str(uuid4()), 'delivery:' + jobs['agency_sheet'], 0,
                                   NOTE), {'code': 'item_unavailable'})
        self.assertEqual(self.call('client_staff', 'studio_site_retry', str(uuid4()), 'delivery:' + jobs['agency_sheet'], 0,
                                   NOTE), {'code': 'item_unavailable'})
        self.assertEqual(self.call('master', 'studio_site_retry', str(uuid4()), 'delivery:' + jobs['agency_sheet'], 0,
                                   NOTE)['code'], 'retry_queued')
        operation = str(uuid4())
        self.assertEqual(self.call('client_staff', 'studio_site_retry', operation, 'delivery:' + jobs['client'], 0, NOTE),
                         {'code': 'retry_queued', 'revision': 1})
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.delivery_jobs WHERE id=' +
                                        literal(jobs['client']) + ';'), 'pending')
        self.assertEqual(self.call('client_staff', 'studio_site_retry', operation, 'delivery:' + jobs['client'], 0, NOTE),
                         {'code': 'retry_queued', 'revision': 1})
        # Back to a needs-review state: within the minute the same item waits.
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='needs_review' WHERE id=" + literal(jobs['client']) + ';')
        self.assertEqual(self.call('client_staff', 'studio_site_retry', str(uuid4()), 'delivery:' + jobs['client'], 1, NOTE),
                         {'code': 'retry_wait'})
        self.db.sql("UPDATE appointment_system.staff_reviews SET created_at=created_at-interval '2 minutes';"
                    "UPDATE appointment_system.delivery_jobs SET state='completed' WHERE id=" + literal(jobs['client']) + ';')
        self.assertEqual(self.call('client_staff', 'studio_site_retry', str(uuid4()), 'delivery:' + jobs['client'], 1, NOTE),
                         {'code': 'item_unavailable'})
        theirs = self.book('meera', local(3, '11:00'))
        self.cancel('master', theirs)
        job = self.db.scalar("SELECT id FROM appointment_system.delivery_jobs WHERE recipient_role='client' AND booking_id=" +
                             literal(theirs['booking']) + ';')
        self.assertEqual(self.call('client_staff', 'studio_site_retry', str(uuid4()), 'delivery:' + job, 0, NOTE),
                         {'code': 'item_unavailable'})


class FreeTimes(PartB):
    def times(self, role, booking):
        answer = self.call(role, 'studio_move_times', booking['claim'])
        return answer if answer['code'] != 'ok' else [item['starts_at'] for item in answer['times']]

    def test_exactly_the_starts_a_move_accepts(self):
        booking = self.book('asha', local(3, '10:00'))
        self.book('asha', local(5, '11:00'))
        self.book('asha', local(6, '10:00'), state='held', payment='online')
        self.db.sql("UPDATE appointment_system.bookings SET hold_expires_at=clock_timestamp()-interval '1 minute' "
                    "WHERE state='held';")
        for role in ROLES:
            with self.subTest(role=role):
                times = self.times(role, booking)
                stamps = {datetime.fromisoformat(value) for value in times}
                self.assertNotIn(datetime.fromisoformat(booking['starts']), stamps)
                self.assertNotIn(datetime.fromisoformat(local(5, '11:00')), stamps)
                self.assertIn(datetime.fromisoformat(local(6, '10:00')), stamps)
                self.assertIn(datetime.fromisoformat(local(4, '10:30')), stamps)
                self.assertTrue(all(datetime.fromisoformat(local(0, '00:00')) <= stamp < datetime.fromisoformat(local(14, '00:00'))
                                    for stamp in stamps))
        meera = self.book('meera', local(3, '11:00'))
        self.assertEqual(self.times('client_staff', meera), {'code': 'appointment_unavailable'})
        # Every listed start is accepted; a start not listed is refused.
        moved = self.move('client_owner', booking, self.times('client_owner', booking)[-1])
        self.assertEqual(moved['code'], 'rescheduled')
        refused = self.move('client_owner', booking, local(5, '11:00'), revision=2)
        self.assertIn(refused['code'], ('time_already_reserved', 'time_unavailable'))

    def test_the_late_limits_hold_for_clients_and_not_for_the_master(self):
        self.mode('legacy_notice')
        booking = self.book('asha', minutes_from_now(120))
        self.late(booking)
        self.assertEqual(self.times('master', booking) != [], True)
        for role in ('client_owner', 'client_staff'):
            with self.subTest(role=role):
                self.assertEqual(self.times(role, booking), {'code': 'late_reschedule_used'})
        review = self.book('asha', minutes_from_now(180))
        self.assertEqual(self.times('client_owner', review), {'code': 'original_time_review_required'})

    def test_a_booking_the_move_would_refuse(self):
        started = self.book('asha', minutes_from_now(-30))
        cancelled = self.book('asha', local(3, '11:00'), state='cancelled')
        for booking in (started, cancelled):
            with self.subTest(booking=booking['starts']):
                self.assertEqual(self.times('master', booking), {'code': 'appointment_unavailable'})
        self.assertEqual(self.call('master', 'studio_move_times', str(uuid4())), {'code': 'appointment_unavailable'})
        self.assertEqual(self.call('master', 'studio_move_times', None), {'code': 'invalid_change'})


class Search(PartB):
    def test_by_mobile_email_or_name_with_one_access_record(self):
        first = self.book('asha', local(3, '10:00'), name='Farhán Siddiqui', phone='+919800000011', email='Farhan@Example.test')
        second = self.book('meera', local(-30, '10:00'), name='farhan s', phone='+919800000011')
        self.book('asha', local(4, '10:00'), name='Ritu Saxena')
        for values, expected in (((first['request'] and '+919800000011', None, None), [first, second]),
                                 ((None, 'farhan@example.TEST', None), [first]),
                                 ((None, None, 'FARHAN'), [first, second]), ((None, None, 'ján'), []),
                                 ((None, None, 'Farhan%'), [])):
            for role in ('master', 'client_owner'):
                with self.subTest(values=values, role=role):
                    answer = self.call(role, 'plug_booking_search', *values)
                    self.assertEqual([item['claim_id'] for item in answer['items']], [item['claim'] for item in expected])
        item = self.call('master', 'plug_booking_search', None, None, 'Siddiqui')['items'][0]
        self.assertEqual({name: item[name] for name in ('reference', 'name', 'mobile', 'provider_id', 'state',
                                                        'did_not_take_place')},
                         {'reference': first['request'], 'name': 'Farhán Siddiqui', 'mobile': '+919800000011',
                          'provider_id': 'asha', 'state': 'confirmed', 'did_not_take_place': False})
        records = self.db.value("SELECT jsonb_agg(jsonb_build_array(scope_kind,rows,day_to-day_from) ORDER BY happened_at,id) "
                                "FROM appointment_system.staff_access_events WHERE what='searched';")
        self.assertEqual(len(records), 11)
        self.assertEqual(records[0], ['owner', 2, 732])

    def test_refusals(self):
        for values in ((None, None, None), ('+919800000011', None, 'Asha'), ('98000', None, None),
                       (None, 'nobody', None), (None, None, 'A1'), (None, None, 'x' * 101), (None, None, 'Asha\tx')):
            with self.subTest(values=values):
                self.assertEqual(self.call('master', 'plug_booking_search', *values), {'code': 'invalid_request'})
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.staff_access_events WHERE what='searched';"), '0')


class Inquiries(PartB):
    def test_newest_first_with_the_open_one_and_answered(self):
        old, new = self.enquiry(minutes_ago=30, subject='Old'), self.enquiry(minutes_ago=2, subject='New')
        for role in ('master', 'client_owner'):
            with self.subTest(role=role):
                answer = self.call(role, 'plug_inquiries', None)
                self.assertEqual([item['request_id'] for item in answer['items']], [new, old])
                self.assertEqual(answer['open']['request_id'], new)
                self.assertEqual(answer['open']['enquiry']['message'], 'Is Sunday open?')
                self.assertNotIn('reviews', answer['open'])
                self.assertEqual(self.call(role, 'plug_inquiries', old)['open']['request_id'], old)
        self.assertEqual(self.call('master', 'plug_inquiries', str(uuid4())), {'code': 'item_unavailable'})
        # Chunk 02's security review L4: each inquiry opened with its whole message is one access record naming it.
        opened = ("SELECT jsonb_agg(jsonb_build_array(scope_kind,request_id,booking_id,day_from,rows) ORDER BY happened_at) "
                  "FROM appointment_system.staff_access_events WHERE what='inquiry_opened';")
        self.assertEqual(self.db.value(opened), [['owner', request, None, None, None] for request in (new, old, new, old)])
        saved = self.call('client_owner', 'studio_inbox_review', str(uuid4()), 'enquiry:' + old, 0, 'Answered from the room')
        self.assertEqual(saved, {'code': 'review_saved', 'revision': 1})
        answer = self.call('master', 'plug_inquiries', old)
        self.assertEqual((answer['items'][1]['answered'], answer['open']['answered'], answer['open']['revision']),
                         (True, True, 1))
        self.assertEqual(self.call('master', 'studio_inbox_review', str(uuid4()), 'enquiry:' + old, 0, 'Again'),
                         {'code': 'revision_changed'})
        self.db.sql('TRUNCATE appointment_system.enquiries CASCADE;')
        records = self.db.scalar("SELECT count(*) FROM appointment_system.staff_access_events WHERE what='inquiry_opened';")
        self.assertEqual(self.call('master', 'plug_inquiries', None), {'code': 'ok', 'items': [], 'open': None})
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.staff_access_events "
                                        "WHERE what='inquiry_opened';"), records)
        shape = ("INSERT INTO appointment_system.staff_access_events(actor,scope_kind,what,request_id,booking_id) VALUES("
                 "'company:" + 'a' * 64 + "','owner','inquiry_opened',")
        for bad in (shape + "NULL,NULL);", shape + literal(old) + ",gen_random_uuid());",
                    shape.replace("'inquiry_opened'", "'opened'") + literal(old) + ",gen_random_uuid());"):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.db.sql('BEGIN;' + bad + 'ROLLBACK;', check=False).returncode, 0)


class Payments(PartB):
    def test_lines_figures_and_the_master_s_to_do(self):
        paid = self.book('asha', local(5, '10:00'), payment='online', paid=True, refunded=True, name='Sandeep Yadav')
        self.book('meera', local(6, '10:00'), payment='online', paid=True)
        self.refund_item(paid)
        master = self.call('master', 'plug_payments', None)
        self.assertEqual([(item['kind'], item['amount_paise']) for item in master['items']],
                         [('paid', 60000), ('refund', -60000), ('paid', 60000)])  # Meera's payment was seen last
        self.assertEqual(master['figures'], [{'currency': 'INR', 'paid_paise': 120000, 'refunded_paise': 60000}])
        self.assertEqual([item['name'] for item in master['to_do']['refunds']], ['Sandeep Yadav'])
        self.assertIsNone(master['next_cursor'])
        owner = self.call('client_owner', 'plug_payments', None)
        self.assertIsNone(owner['to_do'])
        self.assertEqual(owner['items'], master['items'])
        cursor = master['items'][0]['at'].replace('+00:00', 'Z')
        self.assertEqual(self.call('master', 'plug_payments', 'x|paid:' + str(uuid4())), {'code': 'invalid_cursor'})
        page = self.call('master', 'plug_payments', '2000-01-01T00:00:00Z|paid:' + str(uuid4()))
        self.assertEqual(page['items'], [])
        self.assertIn('|', cursor + '|')

    def test_a_page_of_a_hundred_lines(self):
        for day in range(101):
            self.book('asha', local(-1 - day, '10:00'), payment='online', paid=True)
        first = self.call('master', 'plug_payments', None)
        self.assertEqual(len(first['items']), 100)
        last = self.call('master', 'plug_payments', first['next_cursor'])
        self.assertEqual(len(last['items']), 1)
        self.assertIsNone(last['next_cursor'])
        self.assertFalse({item['key'] for item in last['items']} & {item['key'] for item in first['items']})

    def test_the_master_closes_a_refund_to_make(self):
        paid = self.book('asha', local(5, '10:00'), payment='online', paid=True)
        self.refund_item(paid, 'did_not_take_place')
        self.assertEqual(self.call('client_owner', 'plug_refund_close', str(uuid4()), paid['request'], 'refund_made'),
                         {'code': 'item_unavailable'})
        closed = self.call('master', 'plug_refund_close', str(uuid4()), paid['request'], 'no_refund')
        self.assertEqual((closed['code'], closed['outcome']), ('refund_closed', 'no_refund'))
        row = self.db.value('SELECT to_jsonb(i) FROM appointment_system.booking_refund_items i;')
        self.assertEqual((row['outcome'], row['closed_by'][:8]), ('no_refund', 'company:'))
        self.assertEqual(self.call('master', 'plug_refund_close', str(uuid4()), paid['request'], 'no_refund')['closed_at'],
                         closed['closed_at'])
        self.assertEqual(self.call('master', 'plug_refund_close', str(uuid4()), paid['request'], 'refund_made'),
                         {'code': 'request_conflict'})
        self.assertEqual(self.call('master', 'plug_refund_close', str(uuid4()), str(uuid4()), 'refund_made'),
                         {'code': 'item_unavailable'})
        self.assertEqual(self.call('master', 'plug_refund_close', str(uuid4()), paid['request'], 'later'),
                         {'code': 'invalid_request'})
        self.assertEqual(self.kinds(self.state('master'), 'refund_to_make'), [])

    def test_payment_accounts_never_name_a_key(self):
        self.db.sql("INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,state) "
                    "VALUES('asha','SyntheticAsha','live','waiting');")
        self.assertEqual(self.call('master', 'plug_payment_accounts'),
                         {'code': 'ok', 'accounts': [{'provider_id': 'asha', 'state': 'waiting', 'mode': 'live',
                                                      'problem': None, 'next_check_at': None}]})
        self.assertEqual(self.call('client_owner', 'plug_payment_accounts'), {'code': 'ok', 'accounts': []})


class Privacy(PartB):
    def test_closed_refund_items_are_traced_and_removed_after_366_days(self):
        paid = self.book('asha', local(5, '10:00'), payment='online', paid=True)
        still = self.book('asha', local(6, '10:00'), payment='online', paid=True)
        self.refund_item(paid)
        self.refund_item(still)
        self.db.sql("UPDATE appointment_system.booking_refund_items SET opened_at=clock_timestamp()-interval '400 days' ;"
                    "UPDATE appointment_system.booking_refund_items SET outcome='refund_made',closed_by='company:test',"
                    "closed_at=clock_timestamp()-interval '370 days' WHERE booking_id=" + literal(paid['booking']) + ';')
        traced = self.db.value("SELECT jsonb_agg(jsonb_build_array(target,key)) FROM appointment_system.privacy_trace_rows("
                               "clock_timestamp()-interval '366 days') WHERE source='booking_refund_items';")
        self.assertEqual([key for _, key in traced], [paid['booking']])
        removed = self.db.scalar("SELECT appointment_system.privacy_remove_day('message_traces'," + literal(traced[0][0]) +
                                 "::uuid,clock_timestamp()-interval '366 days');")
        self.assertGreaterEqual(int(removed), 1)
        self.assertEqual(self.db.scalar('SELECT string_agg(booking_id::text,\',\') FROM appointment_system.booking_refund_items;'),
                         still['booking'])


class PlugHandlers(PartB):
    """`plug_actions_b`'s handlers on this database, as `plug_routes` hands them a checked context."""

    def run_action(self, role, action, body, grants=None):
        session, csrf, client, place = self.holders[role]
        grt = None if role == 'master' else tuple(grants or sorted(GRANTS['both'] + ['payments.see', 'website.see']))
        from appointment_system.plug_catalogue import effective
        ctx = SimpleNamespace(
            body=body, claims=SimpleNamespace(rol=role, grt=grt), scope='provider' if role == 'client_staff' else 'owner',
            session=session, csrf=csrf, client=client, place=place, features=effective(grt),
            wiring=SimpleNamespace(company=CompanyStatus(self.db), portal_store=Portal(self.db), wake=None, publisher=None,
                                   studio=None))
        return part_b.HANDLERS[action](ctx)

    def test_every_new_action_for_each_role_it_has(self):
        booking = self.book('asha', local(3, '10:00'), payment='online', paid=True)
        self.refund_item(booking)
        request = self.enquiry()
        bodies = {'site.state': {}, 'bookings.free_times': {'claim_id': booking['claim']},
                  'inquiries.list': {}, 'payments.list': {},
                  'inquiries.answered': {'operation_id': str(uuid4()), 'request_id': request, 'expected_revision': 0,
                                         'reason': 'Answered from the room'}}
        for action, body in bodies.items():
            for role in ROLES:
                with self.subTest(action=action, role=role):
                    if role not in CATALOGUE[action].roles:
                        with self.assertRaises(PlugRefused):
                            self.run_action(role, action, body)
                        continue
                    if action == 'inquiries.answered':
                        body = body | {'operation_id': str(uuid4()),
                                       'expected_revision': 0 if role == 'master' else 1}
                    status, answer = self.run_action(role, action, body)
                    self.assertEqual(status, 200, answer)
        status, answer = self.run_action('client_owner', 'site.state', {}, grants=['inquiries.see'])
        # The inquiry was answered above; this key sees no booking items or counts.
        self.assertEqual((status, answer['items'], 'counts' in answer), (200, [], False))
        status, answer = self.run_action('master', 'payments.done', {
            'operation_id': str(uuid4()), 'kind': 'refund_owed', 'reference': booking['request'], 'outcome': 'refund_made'})
        self.assertEqual((status, answer['code']), (200, 'refund_closed'))
        status, answer = self.run_action('client_owner', 'bookings.find', {'mobile': '+919876543212'})
        self.assertEqual((status, len(answer['items'])), (200, 1))
        with self.assertRaises(PlugRefused):
            self.run_action('client_staff', 'site.retry', {'operation_id': str(uuid4()), 'item': 'payment:' + str(uuid4()),
                                                           'expected_revision': 0, 'reason': NOTE})


class CompanyStatus(Company):
    """The company login with the control status call `owner_operations.booking_status_for` makes."""

    def status(self, token):
        return self.call('SELECT appointment_system.control_control_status(%s)', (token,))
