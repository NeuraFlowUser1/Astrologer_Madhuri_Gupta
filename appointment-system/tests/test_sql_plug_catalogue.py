"""063 on a real database (contract `docs/room-plug.md` §15.2, §17), all invented: closures for every role, the
provider filter of the staff functions the plug reuses, connect links and the plug's read helpers.

Each call runs through the login the plug uses: the company login with a lease's company session and the support
marker (owner scope), or the provider login with a lease's provider session and the provider marker (provider scope).
Leases come from `plug_fixtures.lease` (the person, the lease and its session row, written directly)."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
import unittest
from uuid import uuid4
from zoneinfo import ZoneInfo

from appointment_system.google_oauth import RESOURCE_SCOPES
from appointment_system.owner_operations import merge_settings, settings_projection
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import SQLTarget, literal
from .fixtures import installation
from .plug_fixtures import install, lease, provider_login, standard, with_provider
from .test_owner_operations import base, merge_vectors

NOTIFY = {'asha': 'asha@example.test', 'meera': 'meera@example.test'}
CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
COMPANY, PROVIDER = 'abs_company', 'abs_provider'


def two_providers():
    """A format 3 document with two bookable providers, Asha and Meera."""
    document = base()
    meera = deepcopy(document['providers'][0])
    meera.update(id='meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'})
    meera['seller']['receipt_prefix'] = 'ME'
    document['providers'].append(meera)
    service = deepcopy(document['services'][0])
    service.update(id='meera-first', provider_id='meera')
    document['services'].append(service)
    document['offers'][0]['teachers'].append({'enabled': True, 'provider_id': 'meera'})
    return BusinessSettings.parse(document).document


def later(days, hours=0):
    return (datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=days, hours=hours)).isoformat()


def local_day(instant):
    """The website's day (Asia/Kolkata) of an instant: the calendar reads take local days, so a UTC date misses the
    bookings of the last five and a half hours of each UTC day."""
    return datetime.fromisoformat(instant).astimezone(ZoneInfo('Asia/Kolkata')).date().isoformat()


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class CatalogueFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()
        declared = installation() | {'resource_notifications': dict(NOTIFY), 'resource_calendars': dict(NOTIFY)}
        declared['database_targets']['web']['role'] = 'appointment_system_web'
        cls.declared = with_provider(declared)
        # Whatever an earlier module on this target left (build map M5: order dependence); put back after.
        install(cls.db, cls.declared, two_providers())
        cls.addClassCleanup(standard, cls.db)
        cls.db.scalar("SELECT appointment_system.provision_login('abs_company','company');")
        provider_login(cls.db)
        owners = {'client_sheet': 'practice@example.test', 'agency_sheet': 'agency@example.test'}
        metadata = {name: dict(owner_email=owners.get(name) or NOTIFY[name[9:]], active_client=CLIENT,
                               retained_clients=[CLIENT])
                    for name in ('client_sheet', 'agency_sheet', 'calendar_asha', 'calendar_meera')}
        # Session 07 (plan section 4.4, MR-25; pass A1's reversed order): a saved Google connection of another client
        # that an earlier module left (`test_sql_owed_p2_sheets` leaves a workbook volume) makes the configuration
        # refuse ("must be retained", 040) once the sheet's resource row is saved (by an earlier module or class); these
        # resources start from none, as `DaysOffFixture` (`test_sql_days_off`), `test_sql_google_resources` and
        # `test_sql_meet_v3` do.
        cls.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_resources,'
                   'appointment_system.google_resource_grants CASCADE;')
        cls.db.scalar('SELECT appointment_system.configure_google_resources(' + literal(metadata) + '::jsonb);')
        cls.origin = cls.declared['origin']

    def setUp(self):
        self.db.sql('TRUNCATE appointment_system.resource_closure_actions,appointment_system.staff_calendar_actions,'
                    'appointment_system.google_resource_connect_links,appointment_system.google_resource_owner_links,'
                    'appointment_system.google_resource_attempts,appointment_system.sheet_current_records CASCADE;'
                    'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;')
        # Since 063 section 5 a live closure closes the time a booking leaves: none is left for the next module.
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.resource_closure_actions,appointment_system.staff_calendar_actions;'
                        'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;')
        self.master = lease(self.db, role='master')
        self.owner = lease(self.db, role='client_owner')
        self.asha = lease(self.db, role='client_staff', provider='asha')

    # Calls as the plug makes them: the lease's session, its client marker and its place.
    def call(self, holder, name, *values, role=None):
        session, _, client, place = holder
        role = role or (PROVIDER if holder is self.asha else COMPANY)
        return self.db.value('SELECT appointment_system.' + name + '(' + ','.join(
            literal(value) for value in (session, client, place, *values)) + ');', role=role)

    def close(self, holder, resource, *, operation=None, starts=None, ends=None, reason='Closed from the room', role=None):
        return self.call(holder, 'studio_calendar_close_resource', operation or str(uuid4()), reason,
                         starts or later(5), ends or later(5, 4), resource, role=role)

    def reopen(self, holder, claim, *, operation=None, role=None):
        return self.call(holder, 'studio_calendar_reopen', operation or str(uuid4()), claim, 'Reopened from the room',
                         role=role)

    def closures(self):
        return self.db.value("SELECT coalesce(jsonb_agg(resource_id ORDER BY resource_id),'[]'::jsonb) FROM "
                             'appointment_system.slot_claims WHERE booking_id IS NULL AND released_at IS NULL;')

    def failed(self, statement, role):
        result = self.db.sql('\\set VERBOSITY verbose\n' + statement, role=role, check=False)
        self.assertNotEqual(result.returncode, 0, statement[:200])
        return result.stderr


    # A booking of one provider, written directly (its slot claim, number and context), for the provider filter.
    def forget(self, booking):
        """Removes a test booking and every row that names it (the rows its changes wrote included)."""
        self.db.sql("SET session_replication_role=replica;DO $forget$ DECLARE t text; BEGIN FOR t IN SELECT c.table_name "
                    "FROM information_schema.columns c WHERE c.table_schema='appointment_system' AND c.column_name='booking_id' "
                    "AND c.table_name<>'bookings' AND (SELECT relkind FROM pg_class WHERE oid=('appointment_system.'||c.table_name)::regclass)='r' "
                    "LOOP EXECUTE format('DELETE FROM appointment_system.%I WHERE booking_id=$1',t) USING " + literal(booking) +
                    "::uuid; END LOOP; END $forget$;DELETE FROM appointment_system.bookings WHERE id=" + literal(booking) + ';')

    def book(self, provider, days):
        context, request, booking = str(uuid4()), str(uuid4()), str(uuid4())
        epoch = '(SELECT activation_epoch FROM appointment_system.control_product_state)'
        number = str(abs(hash(booking)) % 90000000 + 10000000)
        self.db.sql(
            'INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES(' +
            literal(context) + ',' + literal(uuid4().hex * 2) + ",clock_timestamp()+interval '1 day'," + epoch + ');'
            'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,outcome,'
            'activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" + 'c' * 64 +
            "','committed'," + epoch + ');'
            'INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,'
            'amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,phone,hold_expires_at,receipt_expires_at,'
            'activation_epoch,resource_id,booking_number,language,booking_for) VALUES(' + literal(booking) + ',' + literal(request) + ',' +
            literal(context) + ",'confirmed'," + literal(provider + '-first') +
            ',(SELECT policy_version FROM appointment_system.intake_settings),' +
            literal({'resource_id': provider, 'settings_version': 3, 'name': 'First consultation'}) +
            "::jsonb,60000,'INR'," + literal(later(days)) + '::timestamptz,' + literal(later(days)) +
            "::timestamptz+interval '45 minutes','Asia/Kolkata','Synthetic Visitor','+919876543212',clock_timestamp(),"
            "clock_timestamp()+interval '30 days'," + epoch + ',' + literal(provider) + ',' + literal(number) + ",'hi','self');"
            'INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),id,'
            'starts_at,ends_at,resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        self.addCleanup(self.forget, booking)
        claim = self.db.scalar('SELECT id FROM appointment_system.slot_claims WHERE booking_id=' + literal(booking) + ';')
        return {'booking': booking, 'claim': claim, 'number': number, 'day': local_day(later(days))}


class Closures(CatalogueFixture):
    def test_client_staff_close_and_reopen_their_own_provider_through_the_provider_login(self):
        operation = str(uuid4())
        closed = self.close(self.asha, 'asha', operation=operation)
        self.assertEqual((closed['code'], closed['active'], len(closed['claim_ids'])), ('closed', True, 1))
        self.assertEqual(self.closures(), ['asha'])
        self.assertEqual(self.db.scalar('SELECT actor FROM appointment_system.resource_closure_actions WHERE operation_id='
                                        + literal(operation) + ';'), 'provider:asha')
        self.assertEqual(self.close(self.asha, 'asha', operation=operation, starts=later(7), ends=later(7, 1))['code'],
                         'request_conflict')
        reopened = self.reopen(self.asha, closed['claim_ids'][0])
        self.assertEqual(reopened['code'], 'reopened')
        self.assertEqual(self.closures(), [])

    def test_a_replay_answers_what_was_saved(self):
        operation, starts, ends = str(uuid4()), later(6), later(6, 2)
        first = self.close(self.asha, 'asha', operation=operation, starts=starts, ends=ends)
        again = self.close(self.asha, 'asha', operation=operation, starts=starts, ends=ends)
        self.assertEqual((again['code'], again['claim_ids']), ('existing', first['claim_ids']))
        # The owner replaying her operation is another actor: a conflict, never her closure.
        self.assertEqual(self.close(self.master, 'asha', operation=operation, starts=starts, ends=ends)['code'],
                         'request_conflict')

    def test_client_staff_never_close_every_provider_or_another_one(self):
        for resource in ('*', 'meera', 'nobody'):
            with self.subTest(resource=resource):
                self.assertEqual(self.close(self.asha, resource), {'code': 'invalid_resource'})
        self.assertEqual(self.closures(), [])
        self.assertEqual(self.close(self.asha, 'asha', reason='x'), {'code': 'invalid_closure'})

    def test_the_owner_closes_every_provider_and_each_closure_reopens_on_its_own(self):
        closed = self.close(self.master, '*')
        self.assertEqual((closed['code'], len(closed['claim_ids'])), ('closed', 2))
        self.assertEqual(self.closures(), ['asha', 'meera'])
        self.assertEqual(self.db.scalar('SELECT actor FROM appointment_system.resource_closure_actions;')[:8], 'company:')
        meera = self.db.scalar("SELECT id FROM appointment_system.slot_claims WHERE resource_id='meera' AND booking_id IS NULL;")
        asha = self.db.scalar("SELECT id FROM appointment_system.slot_claims WHERE resource_id='asha' AND booking_id IS NULL;")
        # Another provider's closure answers as a missing one to client staff; the owner reopens it.
        self.assertEqual(self.reopen(self.asha, meera), {'code': 'closure_not_found'})
        self.assertEqual(self.reopen(self.owner, meera)['code'], 'reopened')
        self.assertEqual(self.reopen(self.asha, asha)['code'], 'reopened')
        self.assertEqual(self.reopen(self.asha, str(uuid4())), {'code': 'closure_not_found'})
        self.assertEqual(self.closures(), [])

    def test_a_closure_over_a_live_booking_keeps_it_and_names_it(self):
        # Changed behaviour (RD-50): the free parts close and the booking stays; test_sql_days_off has the detail.
        booked = self.book('asha', 5)
        closed = self.close(self.asha, 'asha', starts=later(5, -1), ends=later(5, 3))
        self.assertEqual((closed['code'], len(closed['claim_ids'])), ('closed', 2))
        self.assertEqual([item['booking_id'] for item in closed['booked']], [booked['booking']])
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id=' + literal(booked['booking'])
                                        + ';'), 'confirmed')

    def test_the_staff_invariant_holds_inside_the_database(self):
        # Client staff's provider session through the company login, or the support marker through the provider
        # login: neither is anybody.
        session = self.asha[0]
        staff_marker = (session, 'provider', self.origin + '/studio')
        support_marker = (session, CLIENT, self.origin + '/company/booking-support')
        for values, role in ((staff_marker, COMPANY), (support_marker, PROVIDER), ((self.master[0],) + staff_marker[1:], PROVIDER)):
            with self.subTest(role=role, place=values[2]):
                answer = self.db.value('SELECT appointment_system.studio_calendar_close_resource(' + ','.join(
                    literal(value) for value in (*values, str(uuid4()), 'Closed from the room', later(5), later(5, 4), 'asha'))
                    + ');', role=role)
                self.assertEqual(answer, {'code': 'access_unavailable'})
                answer = self.db.value('SELECT appointment_system.studio_calendar_reopen(' + ','.join(
                    literal(value) for value in (*values, str(uuid4()), str(uuid4()), 'Reopened from the room')) + ');', role=role)
                self.assertEqual(answer, {'code': 'access_unavailable'})
        self.assertEqual(self.closures(), [])

class ProviderFilter(CatalogueFixture):
    """Contract §6: a client staff key asking for another provider's booking gets exactly a missing booking."""

    def test_another_provider_s_booking_list_month_range_number_move_and_cancel_answer_as_missing(self):
        mine, hers = self.book('asha', 3), self.book('meera', 3)
        self.assertEqual(self.call(self.asha, 'studio_appointment_detail', mine['claim'])['code'], 'ok')
        for name, values in (('studio_appointment_detail', (hers['claim'],)),
                             ('studio_booking_by_number', (hers['number'],)),
                             ('studio_appointment_reschedule', (str(uuid4()), hers['claim'], 1, 'Moved from the room', later(4))),
                             ('studio_appointment_cancel', (str(uuid4()), hers['claim'], 1, 'Cancelled from the room'))):
            with self.subTest(name=name):
                self.assertEqual(self.call(self.asha, name, *values), {'code': 'appointment_unavailable'})
        self.assertEqual(self.call(self.asha, 'studio_booking_by_number', mine['number'])['code'], 'ok')
        listed = self.call(self.asha, 'studio_calendar_list', mine['day'], None)
        self.assertEqual([item['resource_id'] for item in listed['items']], ['asha'])
        ranged = self.call(self.asha, 'studio_calendar_range', mine['day'], mine['day'])
        self.assertEqual([item['resource_id'] for item in ranged['items']], ['asha'])
        month = self.call(self.asha, 'studio_calendar_month', mine['day'])
        self.assertEqual(sum(day['appointments'] for day in month['days']), 1)
        # The owner sees both.
        owner_list = self.call(self.master, 'studio_calendar_list', mine['day'], None)
        self.assertEqual(sorted(item['resource_id'] for item in owner_list['items']), ['asha', 'meera'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE state='confirmed' AND id="
                                        + literal(hers['booking']) + ';'), '1')


class ActionResults(CatalogueFixture):
    """End-to-end finding F2: the owner finds the result of its operation on any booking, paid or not (RD-21);
    client staff find only their own operations on their own provider's bookings."""

    def cancel(self, holder, booking, operation):
        return self.call(holder, 'studio_appointment_cancel', operation, booking['claim'], 1, 'Cancelled from the room')

    def refused_to_the_company_login(self, holder, operation):
        """Rulings P-R1, B-R and B4-R (068, changed behaviour): no action reads an operation's result any more (a retry
        with the same operation replays, contract §16), so 068 drops `studio_action_result` (and its body); the room
        learns an operation's result by sending it again."""
        session, _, client, place = holder
        result = self.db.sql('SELECT appointment_system.studio_action_result(' + ','.join(
            literal(value) for value in (session, client, place, operation)) + ');',
            role=PROVIDER if holder is self.asha else COMPANY, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('function appointment_system.studio_action_result', result.stderr)
        self.assertIn('does not exist', result.stderr)

    def test_the_owner_finds_its_operation_on_an_unpaid_booking(self):
        unpaid, operation = self.book('meera', 4), str(uuid4())
        self.assertEqual(self.cancel(self.master, unpaid, operation)['code'], 'cancelled')
        self.refused_to_the_company_login(self.master, operation)
        self.refused_to_the_company_login(self.owner, operation)
        self.refused_to_the_company_login(self.asha, operation)
        # The same operation again answers the saved result (the engine's replay), for the role that made it.
        self.assertEqual(self.cancel(self.master, unpaid, operation)['code'], 'cancelled')

    def test_client_staff_find_their_own_operation_on_their_own_booking(self):
        # A started booking: client staff cancel only at or after the start (RD-50, changed behaviour).
        mine, operation = self.book('asha', 4), str(uuid4())
        self.db.sql("SET session_replication_role=replica;UPDATE appointment_system.bookings SET created_at=now()-"
                    "interval '2 days',starts_at=now()-interval '1 day',ends_at=now()-interval '1 day'+"
                    "interval '45 minutes',hold_expires_at=now()-interval '1 day' WHERE id=" + literal(mine['booking']) +
                    ";UPDATE appointment_system.slot_claims c SET starts_at=b.starts_at,ends_at=b.ends_at FROM "
                    "appointment_system.bookings b WHERE b.id=c.booking_id AND b.id=" + literal(mine['booking']) + ';')
        self.assertEqual(self.cancel(self.asha, mine, operation)['code'], 'cancelled')
        # Ruling B-R (2): her result is no longer read through either login (a retry with the same operation replays).
        self.refused_to_the_company_login(self.asha, operation)
        self.refused_to_the_company_login(self.master, operation)
        self.assertEqual(self.cancel(self.asha, mine, operation)['code'], 'cancelled')


class ConnectLinks(CatalogueFixture):
    def issue(self, holder, resource='client_sheet', *, operation=None, access=None, body='e' * 64, role=COMPANY):
        session, csrf, _, _ = holder
        return self.db.value('SELECT appointment_system.issue_resource_connect_link(' + ','.join(literal(value) for value in (
            session, csrf, operation or str(uuid4()), resource, 'Connect from the room', access or 'a' * 64, body)) + ');',
            role=role)

    def start(self, link, access='a' * 64, state=None, browser=None):
        attempt = str(uuid4())
        saved = self.db.value('SELECT appointment_system.start_connect_resource_consent(' + ','.join(literal(value) for value in (
            link, access, attempt, state or uuid4().hex * 2, browser or uuid4().hex * 2, 'encrypted-attempt' * 20,
            str(uuid4()), CLIENT)) + ');', role=COMPANY)
        return attempt, saved

    def context(self, link, access='a' * 64):
        return self.db.value('SELECT appointment_system.connect_resource_link_context(' + literal(link) + ',' +
                             literal(access) + ');', role=COMPANY)

    def test_a_connect_link_lives_once_and_its_attempt_is_delegated(self):
        operation = str(uuid4())
        issued = self.issue(self.master, 'calendar_meera', operation=operation)
        self.assertEqual(issued['id'], operation)
        self.assertEqual(self.issue(self.master, 'calendar_meera', operation=operation), issued)
        self.assertEqual(self.context(operation), {'resource': 'calendar_meera', 'client_id': CLIENT,
                                                   'owner_email': NOTIFY['meera']})
        self.assertIsNone(self.context(operation, 'b' * 64))
        state, browser = uuid4().hex * 2, uuid4().hex * 2
        attempt, saved = self.start(operation, state=state, browser=browser)
        self.assertEqual(saved['resource'], 'calendar_meera')
        self.assertIsNone(self.context(operation))
        self.assertIsNone(self.start(operation)[1])
        consumed = self.db.value("SELECT appointment_system.consume_resource_consent('company'," + literal(state) + ',' +
                                 literal(browser) + ');', role=COMPANY)
        self.assertEqual((consumed['id'], consumed['delegated']), (attempt, True))

    def test_a_changed_operation_is_refused_and_an_owner_link_id_is_not_reused(self):
        operation = str(uuid4())
        self.issue(self.master, operation=operation)
        for change in ({'body': 'f' * 64}, {'access': 'b' * 64}):
            with self.subTest(change=change):
                session, csrf, _, _ = self.master
                values = dict(body='e' * 64, access='a' * 64) | change
                stderr = self.failed('SELECT appointment_system.issue_resource_connect_link(' + ','.join(literal(value) for value in (
                    session, csrf, operation, 'client_sheet', 'Connect from the room', values['access'], values['body'])) + ');', COMPANY)
                self.assertIn('P0409', stderr)

    def test_the_agency_copy_is_the_master_s_only_and_inputs_are_checked(self):
        self.assertIsNone(self.issue(self.owner, 'agency_sheet'))
        self.assertIsNotNone(self.issue(self.master, 'agency_sheet'))
        self.assertIsNone(self.issue(self.master, 'calendar_nobody'))
        self.assertIsNone(self.issue(self.master, operation='00000000-0000-0000-0000-000000000000'))
        self.assertIsNone(self.issue(self.master, access='x'))
        self.assertIsNone(self.issue(self.master, body='y'))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.google_resource_connect_links;'), '1')

    def test_a_link_needs_a_fresh_issuing_session_and_dies_with_its_ten_minutes(self):
        stale = lease(self.db, role='master', fresh=False)
        self.assertIn('P0401', self.failed('SELECT appointment_system.issue_resource_connect_link(' + ','.join(literal(value) for value in (
            stale[0], stale[1], str(uuid4()), 'client_sheet', 'Connect from the room', 'a' * 64, 'e' * 64)) + ');', COMPANY))
        operation = str(uuid4())
        self.issue(self.master, operation=operation)
        state, browser = uuid4().hex * 2, uuid4().hex * 2
        self.start(operation, state=state, browser=browser)
        attempt = self.db.scalar('SELECT attempt_id FROM appointment_system.google_resource_connect_links WHERE id=' +
                                 literal(operation) + ';')
        self.db.sql("UPDATE appointment_system.google_resource_connect_links SET expires_at=clock_timestamp()-interval '1 second';")
        consume = "SELECT appointment_system.consume_resource_consent('company',{},{});"
        # Another browser, or an unknown state, consumes nothing and marks nothing.
        self.assertIsNone(self.db.value(consume.format(literal(state), literal(uuid4().hex * 2)), role=COMPANY))
        self.assertIsNone(self.db.value(consume.format(literal(uuid4().hex * 2), literal(browser)), role=COMPANY))
        self.assertEqual(self.attempt_row(attempt), [None, None, None])
        # Google's answer after the ten minutes is recorded as failed (contract §15.2), once.
        self.assertEqual(self.db.value(consume.format(literal(state), literal(browser)), role=COMPANY),
                         {'id': attempt, 'expired': True})
        consumed, finished, result = self.attempt_row(attempt)
        self.assertEqual((consumed is not None, finished is not None, result), (True, True, 'failed'))
        self.assertIsNone(self.db.value(consume.format(literal(state), literal(browser)), role=COMPANY))
        self.assertIsNone(self.context(operation))

    def attempt_row(self, attempt):
        return self.db.value('SELECT jsonb_build_array(consumed_at,finished_at,result) FROM '
                             'appointment_system.google_resource_attempts WHERE id=' + literal(attempt) + ';')

    def test_an_answer_after_the_issuing_lease_ended_is_recorded_as_failed(self):
        operation = str(uuid4())
        self.issue(self.master, operation=operation)
        state, browser = uuid4().hex * 2, uuid4().hex * 2
        attempt, _ = self.start(operation, state=state, browser=browser)
        lease_id = self.db.scalar('SELECT id FROM appointment_system.plug_leases WHERE session_digest=' + literal(self.master[0]) + ';')
        # Ending the lease ends its session row and expires its links and attempts (062 plug_close_lease, 063).
        self.db.scalar('SELECT appointment_system.plug_close_lease(' + literal(lease_id) + ",'signed_out');")
        self.assertEqual(self.db.value("SELECT appointment_system.consume_resource_consent('company'," + literal(state) + ',' +
                                       literal(browser) + ');', role=COMPANY), {'id': attempt, 'expired': True})
        self.assertEqual(self.attempt_row(attempt)[2], 'failed')

    def test_an_answer_whose_issuing_session_lost_its_freshness_is_recorded_as_failed(self):
        operation = str(uuid4())
        self.issue(self.master, operation=operation)
        state, browser = uuid4().hex * 2, uuid4().hex * 2
        attempt, _ = self.start(operation, state=state, browser=browser)
        self.db.sql("UPDATE appointment_system.control_company_sessions SET fresh_until=created_at+interval '1 microsecond' "
                    'WHERE token_hash=' + literal(self.master[0]) + ';')
        self.assertEqual(self.db.value("SELECT appointment_system.consume_resource_consent('company'," + literal(state) + ',' +
                                       literal(browser) + ');', role=COMPANY), {'id': attempt, 'expired': True})
        self.assertEqual(self.attempt_row(attempt)[2], 'failed')

    def test_the_callback_finds_the_issuing_lease_of_an_answered_attempt_only(self):
        operation = str(uuid4())
        self.issue(self.master, 'calendar_asha', operation=operation)
        state, browser = uuid4().hex * 2, uuid4().hex * 2
        attempt, _ = self.start(operation, state=state, browser=browser)
        lookup = 'SELECT appointment_system.plug_attempt_lease(' + literal(attempt) + ');'
        self.assertIsNone(self.db.value(lookup, role=COMPANY))  # not answered yet
        self.db.value("SELECT appointment_system.consume_resource_consent('company'," + literal(state) + ',' + literal(browser) + ');',
                      role=COMPANY)
        self.assertEqual(self.db.scalar("SELECT appointment_system.stage_resource_consent('company'," + literal(attempt) + ',' +
                                        literal(state) + ",'synthetic-asha'," + literal(NOTIFY['asha']) + ',' +
                                        literal('encrypted-grant' * 20) + ',' + literal(sorted(RESOURCE_SCOPES['calendar'])) +
                                        '::jsonb,NULL);', role=COMPANY), 't')
        found = self.db.value(lookup, role=COMPANY)
        self.assertEqual((found['role'], found['scope'], found['session_digest'], found['provider_id']),
                         ('master', 'owner', self.master[0], None))
        self.assertEqual(set(found), {'sid', 'sub', 'role', 'provider_id', 'scope', 'session_digest'})
        self.db.sql("UPDATE appointment_system.plug_leases SET ended_at=clock_timestamp(),ended_reason='signed_out' "
                    'WHERE session_digest=' + literal(self.master[0]) + ';')
        self.assertIsNone(self.db.value(lookup, role=COMPANY))


class Helpers(CatalogueFixture):
    def test_hello_facts(self):
        facts = self.db.value('SELECT appointment_system.plug_hello_facts();', role=COMPANY)
        self.assertEqual(facts['format'], 3)
        self.assertEqual(facts['provider_word'], base()['provider_word'])
        self.assertIs(type(facts['booking_enabled']), bool)

    def test_providers_name_profile_and_calendar_state(self):
        answer = self.db.value('SELECT appointment_system.plug_providers(' + literal(self.owner[0]) + ');', role=COMPANY)
        asha, meera = answer['providers']
        self.assertEqual((asha['id'], meera['id'], meera['names']['en']), ('asha', 'meera', 'Meera ji'))
        self.assertEqual(asha['calendar'], {'resource': 'calendar_asha', 'connected': False, 'reconnect_required': False})
        self.assertIn('status', asha)
        self.assertIn('P0401', self.failed('SELECT appointment_system.plug_providers(' + literal('0' * 64) + ');', COMPANY))

    def test_records_status_gives_a_client_only_the_client_copy(self):
        booking = self.book('asha', 3)['booking']
        for role in ('client', 'agency'):
            # Arranged directly: the record copy's workbook volume is not part of what this checks.
            self.db.sql('SET session_replication_role=replica;'
                        'INSERT INTO appointment_system.sheet_current_records(role,record_kind,record_id,booking_id,volume_number,'
                        'row_number,attention) VALUES(' + literal(role) + ",'booking'," + literal(booking) + ',' +
                        literal(booking) + ',1,2,true);')
        status = 'SELECT appointment_system.plug_sheet_status({},ARRAY[{}]);'
        both = "'client','agency'"
        master = self.db.value(status.format(literal(self.master[0]), both), role=COMPANY)
        self.assertEqual((sorted(row['role'] for row in master['records']), master['total']), (['agency', 'client'], 2))
        client = self.db.value(status.format(literal(self.owner[0]), both), role=COMPANY)
        self.assertEqual(([row['role'] for row in client['records']], client['total'], client['limited']), (['client'], 1, False))
        self.assertIn('P0422', self.failed(status.format(literal(self.master[0]), "'team'"), COMPANY))

    def test_who_may_call_what(self):
        def may(role, signature):
            return self.db.scalar('SELECT has_function_privilege(' + literal(role) + ',' + literal('appointment_system.' + signature) +
                                  ",'EXECUTE');")
        company_only = ('issue_resource_connect_link(text,text,uuid,text,text,text,text)', 'connect_resource_link_context(uuid,text)',
                        'start_connect_resource_consent(uuid,text,uuid,text,text,text,uuid,text)', 'plug_hello_facts()',
                        'plug_providers(text)', 'plug_sheet_status(text,text[])', 'plug_attempt_lease(uuid)')
        for signature in company_only:
            with self.subTest(signature=signature):
                self.assertEqual((may(COMPANY, signature), may(PROVIDER, signature), may('appointment_system_web_access', signature)),
                                 ('t', 'f', 'f'))
        # 070 (contract §15.4): the provider login also reaches a team member's lookup, search and contact correction.
        # Chunk 04 (081, B6): the close takes the public part as its ninth argument (the eight-argument form is gone).
        for signature in ('studio_calendar_close_resource(text,text,text,uuid,text,timestamptz,timestamptz,text,jsonb)',
                          'studio_calendar_reopen(text,text,text,uuid,uuid,text)',
                          'studio_booking_lookup(text,text,text,uuid)',
                          'plug_booking_search(text,text,text,text,text,text)',
                          'studio_support_change(text,text,text,uuid,uuid,integer,text,text,text,text,text)'):
            self.assertEqual((may(COMPANY, signature), may(PROVIDER, signature), may('appointment_system_web_access', signature)),
                             ('t', 't', 'f'))
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                                        "WHERE n.nspname='appointment_system' AND proname IN ('issue_resource_connect_link',"
                                        "'connect_resource_link_context','start_connect_resource_consent','plug_hello_facts',"
                                        "'plug_providers','plug_sheet_status','plug_attempt_lease') AND prosecdef "
                                        "AND proowner='appointment_system_owner'::regrole;"), '7')


def jsonb(value):
    return 'NULL::jsonb' if value is None else literal(json.dumps(value, ensure_ascii=False)) + '::jsonb'


class ClientReads(CatalogueFixture):
    """The security review's fixes in the database layer: what a client identity reads (M2, L5), the document a
    settings save compares (M3), the team's closure reasons (L5) and the reopen's reason (L9)."""

    def test_the_merge_and_the_projection_answer_as_their_python_twins(self):
        for saved, sent, whole in merge_vectors():
            with self.subTest(sent=str(sent)[:60], whole=whole):
                answer = self.db.value('SELECT appointment_system.plug_settings_merge(' + jsonb(saved) + ',' + jsonb(sent) + ','
                                       + literal(whole) + ');')
                self.assertEqual(answer, merge_settings(saved, sent, whole=whole))
        for document in (base(), two_providers()):
            self.assertEqual(self.db.value('SELECT appointment_system.plug_settings_projection(' + jsonb(document) + ');'),
                             settings_projection(document))

    def test_lookup_and_ages_are_a_client_s_with_the_website_screen_in_both_layers(self):
        """Chunk 04 (081; build map 11 section 7): a client key reads `lookup` and `ages` with the Website screen, and a
        client save takes them from what it sent; the master's whole document is taken as sent."""
        saved = two_providers() | {'lookup': 'name_phone', 'ages': {'asked': False, 'adult_from': 18}}
        projected = self.db.value('SELECT appointment_system.plug_settings_projection(' + jsonb(saved) + ');')
        self.assertEqual(projected, settings_projection(saved))
        self.assertEqual((projected['lookup'], projected['ages']), ('name_phone', {'asked': False, 'adult_from': 18}))
        self.assertNotIn('lookup', settings_projection(saved, frozenset({'fees.see'})))
        sent = projected | {'lookup': 'code', 'ages': {'asked': True, 'adult_from': 16}}
        for whole in (False, True):
            with self.subTest(whole=whole):
                merged = self.db.value('SELECT appointment_system.plug_settings_merge(' + jsonb(saved) + ',' + jsonb(sent) +
                                       ',' + literal(whole) + ');')
                self.assertEqual(merged, merge_settings(saved, sent, whole=whole))
                self.assertEqual((merged['lookup'], merged['ages']), ('code', {'asked': True, 'adult_from': 16}))
        # Left out by a client, they stay as saved.
        kept = {name: value for name, value in sent.items() if name not in ('lookup', 'ages')}
        merged = self.db.value('SELECT appointment_system.plug_settings_merge(' + jsonb(saved) + ',' + jsonb(kept) + ',false);')
        self.assertEqual(merged, merge_settings(saved, kept, whole=False))
        self.assertEqual((merged['lookup'], merged['ages']), ('name_phone', {'asked': False, 'adult_from': 18}))

    def test_settings_read_gives_the_client_identity_only_what_a_client_screen_draws(self):
        read = 'SELECT appointment_system.plug_settings({});'
        master = self.db.value(read.format(literal(self.master[0])), role=COMPANY)
        client = self.db.value(read.format(literal(self.owner[0])), role=COMPANY)
        self.assertEqual(master['settings'], two_providers())
        self.assertEqual(client['settings'], settings_projection(two_providers()))
        self.assertEqual((client['revision'], client['quote_version']), (master['revision'], master['quote_version']))
        self.assertNotIn('seller', json.dumps(client))
        self.assertIn('P0401', self.failed(read.format(literal('0' * 64)), COMPANY))

    def test_the_agency_copy_never_reaches_the_client_identity_from_the_database(self):
        status = "SELECT appointment_system.resource_connection_status('company',{},{});"
        master = self.db.value(status.format(literal(self.master[0]), literal(CLIENT)), role=COMPANY)
        client = self.db.value(status.format(literal(self.owner[0]), literal(CLIENT)), role=COMPANY)
        self.assertIn('agency_sheet', [item['resource'] for item in master])
        self.assertEqual([item['resource'] for item in client], [item['resource'] for item in master if item['resource'] != 'agency_sheet'])

    def test_no_closure_reason_reaches_anyone(self):
        # Changed behaviour (RD-49): the room sends a standard reason, so no read carries one, the team's included.
        day = local_day(later(8))
        self.assertEqual(self.close(self.master, 'asha', starts=later(8), ends=later(8, 1), reason='Team note')['code'], 'closed')
        self.assertEqual(self.close(self.owner, 'meera', starts=later(8), ends=later(8, 1), reason='Client note')['code'], 'closed')

        def resources(holder, name, *values):
            items = self.call(holder, name, *values)['items']
            self.assertFalse(any('reason' in item for item in items))
            self.assertNotIn('note', json.dumps(items))
            return sorted(item['resource_id'] for item in items)
        for name, values in (('studio_calendar_list', (day, None)), ('studio_calendar_range', (day, day))):
            with self.subTest(name=name):
                self.assertEqual(resources(self.master, name, *values), ['asha', 'meera'])
                self.assertEqual(resources(self.owner, name, *values), ['asha', 'meera'])
                self.assertEqual(resources(self.asha, name, *values), ['asha'])

    def test_a_reopen_reason_with_a_control_character_is_refused(self):
        claim = self.close(self.asha, 'asha')['claim_ids'][0]
        answer = self.call(self.asha, 'studio_calendar_reopen', str(uuid4()), claim, 'Reopened\nfrom the room')
        self.assertEqual(answer, {'code': 'invalid_closure'})
        self.assertEqual(self.closures(), ['asha'])
