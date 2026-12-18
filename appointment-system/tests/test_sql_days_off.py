"""Time off over booked appointments and who may cancel, on a real database (decisions RD-49, RD-50, RD-59, RD-60;
build map 09 §3; 063 section 5), all invented.

Each call runs through the login the plug uses: the company login with a lease's company session and the support
marker (owner scope: the master, or the client owner), or the provider login with a lease's provider session and the
provider marker (provider scope: client staff). Leases come from `plug_fixtures.lease`. Bookings are written directly
(their slot claim, context and, when paid online, the accepted payment), at whole minutes in the website's time zone,
so each test places them exactly where its rule needs them.

The vectors at the top are shared with `test_plug_days_off.py`, which runs the same rules through the plug's
handlers: what the engine answers here is what the plug passes on there.
"""
from copy import deepcopy
from datetime import date, datetime, time, timedelta
import os
import unittest
from uuid import uuid4
from zoneinfo import ZoneInfo

from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import SQLTarget, literal
from .fixtures import installation
from .plug_fixtures import install, lease, provider_login, standard, with_provider
from .test_owner_operations import base

ZONE = ZoneInfo('Asia/Kolkata')
CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
COMPANY, PROVIDER = 'abs_company', 'abs_provider'
NOTIFY = {'asha': 'asha@example.test', 'meera': 'meera@example.test'}
ROLES = ('master', 'client_owner', 'client_staff')
MODES = ('staff_discretion', 'legacy_notice')
# Hours on every weekday, so a move can land on any test day (10:00, 10:30, 11:00, 11:15 for a 45-minute service).
WEEK = [{'weekday': day, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 10, 'extra_starts': ['11:15']}
        for day in range(7)]

# Who may cancel (RD-50 D-4, RD-60): (role, when against the start, change mode) -> the engine's code. The plug
# answers 200 for `cancelled` and 409 for the refusals (test_plug_days_off). Chunk 02's security review L1 (the main
# agent's ruling of 3 December 2026): a client marks "Didn't take place" only within 30 days after the start
# (`cancel_too_late` later); the master has no limit.
CANCEL_WHEN = ('before', 'after', 'within_30_days', 'past_30_days')
CLIENT_CANCEL = {'before': 'cancel_not_started', 'after': 'cancelled', 'within_30_days': 'cancelled',
                 'past_30_days': 'cancel_too_late'}
CANCEL_VECTORS = tuple((role, when, mode, 'cancelled' if role == 'master' else CLIENT_CANCEL[when])
                       for role in ROLES for when in CANCEL_WHEN for mode in MODES)
# The re-check's N2 (the team's rule 10.11): a booking's `can_cancel` says exactly what the cancel answers, 29 and 31
# days after the start: (role, days, can_cancel, the cancel's code).
CAN_CANCEL_VECTORS = tuple((role, days, role == 'master' or days == 29,
                            'cancelled' if role == 'master' or days == 29 else 'cancel_too_late')
                           for role in ROLES for days in (29, 31))
# Who may move (RD-50 D-6): every role before the start, nobody after it, in both change modes.
MOVE_VECTORS = tuple((role, when, mode, 'rescheduled' if when == 'before' else 'appointment_unavailable')
                     for role in ROLES for when in ('before', 'after') for mode in MODES)
# The late-change limits under `legacy_notice` (RD-60): the master is free of them, clients keep them.
LATE_VECTORS = tuple((role, 'rescheduled' if role == 'master' else 'late_reschedule_used') for role in ROLES)


def document(mode='staff_discretion'):
    """A format 3 document with two bookable providers, Asha and Meera, in the given change mode."""
    value = base()
    meera = deepcopy(value['providers'][0])
    meera.update(id='meera', names={'hi': 'मीरा जी', 'en': 'Meera ji'})
    meera['seller']['receipt_prefix'] = 'ME'
    value['providers'].append(meera)
    value['services'].append(deepcopy(value['services'][0]) | {'id': 'meera-first', 'provider_id': 'meera'})
    value['offers'][0]['teachers'].append({'enabled': True, 'provider_id': 'meera'})
    if mode == 'legacy_notice':
        value.pop('appointment_changes', None)
    else:
        value['appointment_changes'] = mode
    return BusinessSettings.parse(value).document


def local(days, clock):
    """An instant `days` after today, at the local time `clock` ('HH:MM'), as RFC 3339 text."""
    day = datetime.now(ZONE).date() + timedelta(days=days)
    return datetime.combine(day, time.fromisoformat(clock), ZONE).isoformat()


def minutes_from_now(minutes):
    now = datetime.now(ZONE).replace(second=0, microsecond=0)
    return (now + timedelta(minutes=minutes)).isoformat()


def cancel_start(when):
    """The start of a CANCEL_VECTORS booking: three days ahead, 90 minutes ago, two hours inside the 30 days after its
    start, or two hours past them."""
    return {'before': lambda: local(3, '10:00'), 'after': lambda: minutes_from_now(-90),
            'within_30_days': lambda: minutes_from_now(-(30 * 24 * 60 - 120)),
            'past_30_days': lambda: minutes_from_now(-(30 * 24 * 60 + 120))}[when]()


def plus(text, minutes):
    return (datetime.fromisoformat(text) + timedelta(minutes=minutes)).isoformat()


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class DaysOffFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()
        declared = installation() | {'resource_notifications': dict(NOTIFY), 'resource_calendars': dict(NOTIFY)}
        declared['database_targets']['web']['role'] = 'appointment_system_web'
        cls.declared = with_provider(declared)
        install(cls.db, cls.declared, document())
        cls.addClassCleanup(standard, cls.db)
        cls.db.scalar("SELECT appointment_system.provision_login('abs_company','company');")
        provider_login(cls.db)
        owners = {'client_sheet': 'practice@example.test', 'agency_sheet': 'agency@example.test'}
        metadata = {name: dict(owner_email=owners.get(name) or NOTIFY[name[9:]], active_client=CLIENT,
                               retained_clients=[CLIENT])
                    for name in ('client_sheet', 'agency_sheet', 'calendar_asha', 'calendar_meera')}
        # Session 07 (plan section 4.4, MR-25): a saved Google connection of another client that an earlier module left
        # (a workbook's volume, a resource's grant) makes the configuration refuse ("must be retained", 040); these
        # resources start from none, as `test_sql_google_resources` and `test_sql_meet_v3` do.
        cls.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_resources,'
                   'appointment_system.google_resource_grants CASCADE;')
        cls.db.scalar('SELECT appointment_system.configure_google_resources(' + literal(metadata) + '::jsonb);')

    def setUp(self):
        self.mode('staff_discretion')
        self.clean()
        # A live closure left behind would close the time another module's bookings leave (063's trigger).
        self.addCleanup(self.clean)
        self.holders = {'master': lease(self.db, role='master'), 'client_owner': lease(self.db, role='client_owner'),
                        'client_staff': lease(self.db, role='client_staff', provider='asha')}

    # ---------- arranging ----------

    def clean(self):
        self.db.sql('TRUNCATE appointment_system.resource_closure_actions,appointment_system.staff_calendar_actions,'
                    'appointment_system.booking_refund_items,appointment_system.staff_access_events;'
                    'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;')

    def mode(self, name):
        """The saved document in this change mode, with both providers' hours on every day (arranged directly; the
        settings save has its own tests)."""
        spec = literal(document(name)) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=appointment_system.settings_digest(' + spec +
                    ') WHERE singleton;'
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours) SELECT p,'test',"
                    + literal(WEEK) + "::jsonb FROM unnest(ARRAY['asha','meera']) p ON CONFLICT(provider_id) DO UPDATE SET hours="
                    'excluded.hours;')

    def forget(self, booking):
        """Removes a test booking and every row that names it (the rows its changes wrote included)."""
        self.db.sql("SET session_replication_role=replica;DO $forget$ DECLARE t text; BEGIN FOR t IN SELECT c.table_name "
                    "FROM information_schema.columns c WHERE c.table_schema='appointment_system' AND c.column_name='booking_id' "
                    "AND c.table_name<>'bookings' AND (SELECT relkind FROM pg_class WHERE oid=('appointment_system.'||c.table_name)::regclass)='r' "
                    "LOOP EXECUTE format('DELETE FROM appointment_system.%I WHERE booking_id=$1',t) USING " + literal(booking) +
                    "::uuid; END LOOP; END $forget$;DELETE FROM appointment_system.bookings WHERE id=" + literal(booking) + ';')

    def book(self, provider, starts, *, minutes=45, state='confirmed', payment='direct', meeting='google_meet',
             email='visitor@example.test', paid=False, refunded=False, name='Synthetic Visitor', phone='+919876543212'):
        """One booking with its slot claim (the claim holds the booking's own times); `payment` online with `paid` adds
        the captured payment and its acceptance, `refunded` a full refund observed afterwards."""
        context, request, booking = str(uuid4()), str(uuid4()), str(uuid4())
        epoch = '(SELECT activation_epoch FROM appointment_system.control_product_state)'
        number = str(abs(hash(booking)) % 90000000 + 10000000)
        # Made a day before its start or now, whichever is earlier; a hold ends by its start (bookings_check1).
        made = 'least(clock_timestamp(),' + literal(starts) + "::timestamptz)-interval '1 day'"
        hold = ('least(clock_timestamp()+interval \'20 minutes\',' + literal(starts) + '::timestamptz)'
                if payment == 'online' else 'NULL')
        snapshot = {'resource_id': provider, 'settings_version': 3, 'name': 'First consultation', 'meeting': meeting}
        self.db.sql(
            'INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES(' +
            literal(context) + ',' + literal(uuid4().hex * 2) + ",clock_timestamp()+interval '1 day'," + epoch + ');'
            'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,outcome,'
            'activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" + 'c' * 64 +
            "','committed'," + epoch + ');'
            'INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,'
            'amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,phone,email,hold_expires_at,receipt_expires_at,'
            'activation_epoch,resource_id,booking_number,language,booking_for,payment_method,created_at) VALUES(' + literal(booking) + ',' +
            literal(request) + ',' + literal(context) + ',' + literal(state) + ',' + literal(provider + '-first') +
            ',(SELECT policy_version FROM appointment_system.intake_settings),' + literal(snapshot) +
            "::jsonb,60000,'INR'," + literal(starts) + '::timestamptz,' + literal(starts) + "::timestamptz+make_interval(mins=>" +
            str(minutes) + "),'Asia/Kolkata'," + literal(name) + ',' + literal(phone) + ',' + literal(email) + ',' + hold +
            ",clock_timestamp()+interval '30 days'," + epoch + ',' + literal(provider) + ',' + literal(number) +
            ",'hi','self'," + literal(payment) + ',' + made + ');'
            'INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),id,'
            'starts_at,ends_at,resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        self.addCleanup(self.forget, booking)
        if paid:
            payment_id = 'pay_' + uuid4().hex[:14]
            observation = str(uuid4())
            self.db.sql(
                'INSERT INTO appointment_system.payment_observations(id,booking_id,merchant_id,mode,payment_id,provider_order_id,'
                "evidence_hash,status,amount_paise,currency,captured) VALUES(" + literal(observation) + ',' + literal(booking) +
                ",'SyntheticMerchant','test'," + literal(payment_id) + ",'order_synthetic'," + literal(uuid4().hex * 2) +
                ",'captured',60000,'INR',true);"
                'INSERT INTO appointment_system.accepted_payments(booking_id,observation_id,merchant_id,mode,payment_id) VALUES(' +
                literal(booking) + ',' + literal(observation) + ",'SyntheticMerchant','test'," + literal(payment_id) + ');')
            if refunded:
                self.db.sql(
                    'INSERT INTO appointment_system.payment_observations(id,booking_id,merchant_id,mode,payment_id,'
                    'provider_order_id,evidence_hash,status,amount_paise,currency,refunded_paise,captured) VALUES(gen_random_uuid(),' +
                    literal(booking) + ",'SyntheticMerchant','test'," + literal(payment_id) + ",'order_synthetic'," +
                    literal(uuid4().hex * 2) + ",'refunded',60000,'INR',60000,true);")
        claim = self.db.scalar('SELECT id FROM appointment_system.slot_claims WHERE booking_id=' + literal(booking) + ';')
        return {'booking': booking, 'claim': claim, 'number': number, 'starts': starts, 'request': request}

    def late(self, booking, *, used=True):
        """A legacy booking whose one late move is spent (as the 1.x pages recorded it)."""
        if used:
            self.db.sql("UPDATE appointment_system.bookings SET preparation=coalesce(preparation,'{}'::jsonb)||"
                        "'{\"_legacy_late_reschedule_used\":true}'::jsonb WHERE id=" + literal(booking['booking']) + ';')

    # ---------- calls, as the plug makes them ----------

    def call(self, role, name, *values):
        session, _, client, place = self.holders[role]
        return self.db.value('SELECT appointment_system.' + name + '(' + ','.join(
            literal(value) for value in (session, client, place, *values)) + ');',
            role=PROVIDER if role == 'client_staff' else COMPANY)

    def close(self, role, resource, starts, ends, *, operation=None, reason='Closed from the room'):
        return self.call(role, 'studio_calendar_close_resource', operation or str(uuid4()), reason, starts, ends, resource)

    def reopen(self, role, claim, *, operation=None):
        return self.call(role, 'studio_calendar_reopen', operation or str(uuid4()), claim, 'Reopened from the room')

    def cancel(self, role, booking, *, operation=None, revision=1):
        return self.call(role, 'studio_appointment_cancel', operation or str(uuid4()), booking['claim'], revision,
                         'Cancelled from the room')

    def move(self, role, booking, starts, *, operation=None, revision=1):
        return self.call(role, 'studio_appointment_reschedule', operation or str(uuid4()), booking['claim'], revision,
                         'Moved from the room', starts)

    def detail(self, role, booking):
        return self.call(role, 'studio_appointment_detail', booking['claim'])

    # ---------- reading ----------

    def closed(self, provider):
        """The live closure claims of one provider, as (start, end) local 'HH:MM' pairs in time order."""
        rows = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(to_char(starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI'),"
                             "to_char(ends_at AT TIME ZONE 'Asia/Kolkata','HH24:MI')) ORDER BY starts_at),'[]'::jsonb) FROM "
                             'appointment_system.slot_claims WHERE booking_id IS NULL AND released_at IS NULL AND resource_id='
                             + literal(provider) + ';')
        return [tuple(pair) for pair in rows]

    def action(self, operation):
        return self.db.value('SELECT to_jsonb(a) FROM appointment_system.resource_closure_actions a WHERE operation_id='
                             + literal(operation) + ';')

    def row(self, booking):
        return self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE id=' + literal(booking['booking']) + ';')

    def jobs(self, booking):
        """Every delivery job of a booking: (kind, recipient role, revision)."""
        rows = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role,booking_revision) ORDER BY "
                             "kind,recipient_role,booking_revision),'[]'::jsonb) FROM appointment_system.delivery_jobs WHERE "
                             'booking_id=' + literal(booking['booking']) + ';')
        return [tuple(item) for item in rows]

    def messages(self, booking):
        """Every WhatsApp or SMS row of a booking: (kind, recipient, channel)."""
        rows = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient,channel) ORDER BY kind,recipient,channel),"
                             "'[]'::jsonb) FROM appointment_system.message_jobs WHERE subject='booking' AND booking_id="
                             + literal(booking['booking']) + ';')
        return [tuple(item) for item in rows]

    def refund_item(self, booking):
        return self.db.value('SELECT to_jsonb(r) FROM appointment_system.booking_refund_items r WHERE booking_id='
                             + literal(booking['booking']) + ';')

    def free_starts(self, provider, days):
        """The starts the move function would accept for a 45-minute booking of `provider` on that local day: its
        schedule, less every live claim (as the move's own overlap check)."""
        day = (datetime.now(ZONE).date() + timedelta(days=days)).isoformat()
        rows = self.db.value(
            "SELECT coalesce(jsonb_agg(to_char(s.starts_at AT TIME ZONE 'Asia/Kolkata','HH24:MI') ORDER BY s.starts_at),'[]'::jsonb) "
            'FROM appointment_system.resource_schedule_starts(appointment_system.current_business(),' + literal(provider) +
            ',45,' + literal(day) + "::date,clock_timestamp()) s WHERE NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c "
            'WHERE c.released_at IS NULL AND c.resource_id=' + literal(provider) +
            " AND tstzrange(c.starts_at,c.ends_at,'[)')&&tstzrange(s.occupied_start,s.occupied_end,'[)'));")
        return rows


class Closing(DaysOffFixture):
    """D-1: everything free in the range closes at once; booked appointments stay and come back in the answer."""

    def test_closing_over_a_booking_and_a_hold_closes_only_the_free_parts_and_lists_both(self):
        booked = self.book('asha', local(3, '10:00'), name='Farhan Siddiqui', phone='+919800000011')
        hold = self.book('asha', local(3, '11:00'), state='held', payment='online', name='Ritu Saxena', phone='+919800000012')
        before = (self.row(booked), self.row(hold))
        operation = str(uuid4())
        answer = self.close('client_owner', 'asha', local(3, '09:00'), local(3, '13:00'), operation=operation)
        self.assertEqual((answer['code'], answer['active'], len(answer['claim_ids'])), ('closed', True, 3))
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:45', '11:00'), ('11:45', '13:00')])
        self.assertEqual([(item['name'], item['mobile'], item['state'], item['provider_id'], item['reference'])
                          for item in answer['booked']],
                         [('Farhan Siddiqui', '+919800000011', 'confirmed', 'asha', booked['request']),
                          ('Ritu Saxena', '+919800000012', 'held', 'asha', hold['request'])])
        self.assertEqual(set(answer['booked'][0]), {'booking_id', 'claim_id', 'reference', 'provider_id', 'starts_at',
                                                    'ends_at', 'name', 'mobile', 'state'})
        self.assertEqual(answer['booked'][0]['claim_id'], booked['claim'])
        # The appointments stay exactly as booked.
        self.assertEqual((self.row(booked), self.row(hold)), before)
        saved = self.action(operation)
        self.assertEqual((saved['providers'], saved['reopened_providers'], sorted(saved['claim_ids'])),
                         (['asha'], [], sorted(answer['claim_ids'])))
        # The read of names and phones is recorded like the range read (contracts review S14).
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(what,rows,day_from,day_to)) FROM "
                                       'appointment_system.staff_access_events;'),
                         [['ranged', 2, local(3, '09:00')[:10], local(3, '09:00')[:10]]])

    def test_a_closure_with_nothing_booked_records_no_read(self):
        answer = self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.assertEqual((answer['code'], answer['booked'], len(answer['claim_ids'])), ('closed', [], 1))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.staff_access_events;'), '0')

    def test_every_provider_closes_and_client_staff_see_only_their_own(self):
        asha = self.book('asha', local(3, '10:00'))
        meera = self.book('meera', local(3, '10:30'))
        everyone = self.close('master', '*', local(3, '09:00'), local(3, '13:00'))
        self.assertEqual([item['booking_id'] for item in everyone['booked']], [asha['booking'], meera['booking']])
        self.assertEqual((self.closed('asha'), self.closed('meera')),
                         ([('09:00', '10:00'), ('10:45', '13:00')], [('09:00', '10:30'), ('11:15', '13:00')]))
        own = self.close('client_staff', 'asha', local(4, '09:00'), local(4, '13:00'))
        self.assertEqual(own['booked'], [])
        self.book('meera', local(5, '10:00'))
        mine = self.book('asha', local(5, '11:00'))
        self.assertEqual([item['booking_id'] for item in self.close('client_staff', 'asha', local(5, '09:00'),
                                                                     local(5, '13:00'))['booked']], [mine['booking']])
        for resource in ('*', 'meera'):
            self.assertEqual(self.close('client_staff', resource, local(6, '09:00'), local(6, '13:00')),
                             {'code': 'invalid_resource'})

    def test_a_part_already_closed_stays_closed_and_is_never_refused(self):
        self.assertEqual(self.close('master', 'asha', local(3, '10:00'), local(3, '11:00'))['code'], 'closed')
        wider = self.close('client_owner', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.assertEqual((wider['code'], len(wider['claim_ids'])), ('closed', 2))
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:00', '11:00'), ('11:00', '13:00')])
        again = self.close('client_owner', 'asha', local(3, '10:15'), local(3, '10:45'))
        self.assertEqual((again['code'], again['claim_ids'], again['booked']), ('closed', [], []))

    def test_appointments_that_have_started_are_not_listed(self):
        started = self.book('asha', minutes_from_now(-30))
        coming = self.book('asha', minutes_from_now(60))
        answer = self.close('master', 'asha', minutes_from_now(-60), minutes_from_now(180))
        self.assertEqual([item['booking_id'] for item in answer['booked']], [coming['booking']])
        self.assertEqual(self.row(started)['state'], 'confirmed')

    def test_a_replay_answers_the_list_afresh_and_stays_active_until_reopened(self):
        booking = self.book('asha', local(3, '10:00'))
        operation, starts, ends = str(uuid4()), local(3, '09:00'), local(3, '13:00')
        first = self.close('master', 'asha', starts, ends, operation=operation)
        again = self.close('master', 'asha', starts, ends, operation=operation)
        self.assertEqual((again['code'], again['claim_ids'], again['active'], again['booked']),
                         ('existing', first['claim_ids'], True, first['booked']))
        # Chunk 02's security review L4: a replay that lists anyone is a read of names and mobiles, recorded as the first
        # call's is; one that lists no one records nothing.
        ranged = ("SELECT jsonb_agg(jsonb_build_array(rows,day_from,day_to) ORDER BY happened_at) FROM "
                  "appointment_system.staff_access_events WHERE what='ranged';")
        day = local(3, '09:00')[:10]
        self.assertEqual(self.db.value(ranged), [[1, day, day], [1, day, day]])
        self.assertEqual(self.move('master', booking, local(4, '10:00'))['code'], 'rescheduled')
        moved = self.close('master', 'asha', starts, ends, operation=operation)
        self.assertEqual((moved['booked'], moved['active'], len(moved['claim_ids'])), ([], True, 3))
        self.assertEqual(self.db.value(ranged), [[1, day, day], [1, day, day]])
        self.assertEqual(self.close('client_owner', 'asha', starts, ends, operation=operation), {'code': 'request_conflict'})

    def test_a_closure_made_before_this_release_replays_as_before(self):
        claim, operation = str(uuid4()), str(uuid4())
        starts, ends = local(3, '09:00'), local(3, '13:00')
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(" +
                    literal(claim) + ",'Closed from the room'," + literal(starts) + ',' + literal(ends) + ",'asha');"
                    'INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,'
                    "ends_at,claim_ids) VALUES(" + literal(operation) + ",'company:'||encode(sha256(convert_to('plug-team','UTF8')),'hex'),"
                    "'asha','Closed from the room'," + literal(starts) + ',' + literal(ends) + ',ARRAY[' + literal(claim) + ']::uuid[]);')
        self.assertEqual(self.close('master', 'asha', starts, ends, operation=operation),
                         {'code': 'existing', 'claim_ids': [claim], 'active': True})
        # Its time is not "live" for the vacated-time rule (no providers recorded): a booking leaving it is not closed.
        self.assertEqual(self.reopen('master', claim)['code'], 'reopened')
        self.assertEqual(self.close('master', 'asha', starts, ends, operation=operation)['active'], False)

    def test_a_claim_update_that_changes_nothing_closes_nothing(self):
        booking = self.book('asha', local(3, '10:00'))
        self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.db.sql('UPDATE appointment_system.slot_claims SET starts_at=starts_at,released_at=NULL WHERE id='
                    + literal(booking['claim']) + ';')
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:45', '13:00')])

    def test_a_fully_booked_range_closes_once_its_booking_leaves(self):
        booking = self.book('asha', local(3, '10:00'))
        operation = str(uuid4())
        answer = self.close('client_owner', 'asha', local(3, '10:00'), local(3, '10:45'), operation=operation)
        self.assertEqual((answer['code'], answer['claim_ids'], len(answer['booked'])), ('closed', [], 1))
        self.assertEqual(self.cancel('master', booking)['code'], 'cancelled')
        self.assertEqual(self.closed('asha'), [('10:00', '10:45')])
        self.assertEqual(len(self.action(operation)['claim_ids']), 1)

    def test_closing_over_a_meet_booking_changes_nothing_of_it(self):
        booking = self.book('asha', local(3, '10:00'))
        jobs, messages = self.jobs(booking), self.messages(booking)
        events = self.db.scalar('SELECT count(*) FROM appointment_system.meeting_events WHERE booking_id='
                                + literal(booking['booking']) + ';')
        self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.assertEqual((self.jobs(booking), self.messages(booking)), (jobs, messages))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.meeting_events WHERE booking_id='
                                        + literal(booking['booking']) + ';'), events)
        self.assertEqual(self.detail('master', booking)['can_reschedule'], True)

    def test_free_times_leave_out_closed_time_and_keep_the_booking(self):
        self.book('asha', local(3, '10:00'))
        self.assertEqual(self.free_starts('asha', 3), ['11:00', '11:15'])
        self.close('master', 'asha', local(3, '10:50'), local(3, '13:00'))
        self.assertEqual(self.free_starts('asha', 3), [])
        self.assertEqual(self.free_starts('meera', 3), ['10:00', '10:30', '11:00', '11:15'])


class Moving(DaysOffFixture):
    """D-2 (old time closed once moved), D-6 (moves only before the start) and RD-60 (the master's late moves)."""

    def test_moving_out_of_closed_time_closes_the_old_time_and_says_so(self):
        booking = self.book('asha', local(3, '10:00'))
        closure = str(uuid4())
        self.close('client_owner', 'asha', local(3, '09:00'), local(3, '13:00'), operation=closure)
        operation = str(uuid4())
        answer = self.move('client_owner', booking, local(4, '10:30'), operation=operation)
        self.assertEqual((answer['code'], answer['old_time_closed']), ('rescheduled', True))
        self.assertEqual(self.closed('asha')[:3], [('09:00', '10:00'), ('10:00', '10:45'), ('10:45', '13:00')])
        self.assertEqual(len(self.action(closure)['claim_ids']), 3)
        self.assertEqual(self.free_starts('asha', 3), [])
        # Moving back is refused; the replay answers what was saved.
        self.assertEqual(self.move('client_owner', booking, local(3, '10:00'), revision=2)['code'], 'time_already_reserved')
        replay = self.move('client_owner', booking, local(4, '10:30'), operation=operation)
        self.assertEqual((replay['code'], replay['old_time_closed']), ('rescheduled', True))

    def test_moving_outside_any_closure_leaves_the_old_time_free(self):
        booking = self.book('asha', local(3, '10:00'))
        operation = str(uuid4())
        answer = self.move('master', booking, local(4, '10:30'), operation=operation)
        self.assertEqual((answer['code'], answer['old_time_closed']), ('rescheduled', False))
        self.assertEqual(self.closed('asha'), [])
        self.assertIn('10:00', self.free_starts('asha', 3))
        self.assertIs(self.move('master', booking, local(4, '10:30'), operation=operation)['old_time_closed'], False)

    def test_a_move_inside_the_day_closes_only_the_part_it_left(self):
        booking = self.book('asha', local(3, '10:30'))
        self.close('master', 'asha', local(3, '09:00'), local(3, '11:00'))
        self.assertEqual(self.closed('asha'), [('09:00', '10:30')])
        # The new claim holds 11:00-11:55 (45 minutes and the 10 after); of the old 10:30-11:15 only 10:30-11:00 is left,
        # and it is inside the closure.
        answer = self.move('client_staff', booking, local(3, '11:00'))
        self.assertEqual((answer['code'], answer['old_time_closed']), ('rescheduled', True))
        self.assertEqual(self.closed('asha'), [('09:00', '10:30'), ('10:30', '11:00')])

    def test_who_may_move_before_and_after_the_start(self):
        for role, when, mode, code in MOVE_VECTORS:
            with self.subTest(role=role, when=when, mode=mode):
                self.mode(mode)
                starts = local(3, '10:00') if when == 'before' else minutes_from_now(-30)
                booking = self.book('asha', starts)
                try:
                    self.assertEqual(self.move(role, booking, local(5, '11:00'))['code'], code)
                finally:
                    self.forget(booking['booking'])

    def test_the_master_is_free_of_the_late_change_limits_and_clients_are_not(self):
        self.mode('legacy_notice')
        for place, (role, code) in enumerate(LATE_VECTORS):
            with self.subTest(role=role):
                booking = self.book('asha', minutes_from_now(180 + 60 * place))
                self.late(booking)
                before = self.row(booking)['reschedule_deadline_at']
                answer = self.move(role, booking, local(4, '10:00'))
                self.assertEqual(answer['code'], code)
                if code == 'rescheduled':
                    action = self.db.value('SELECT to_jsonb(a) FROM appointment_system.staff_appointment_actions a WHERE '
                                           'booking_id=' + literal(booking['booking']) + ';')
                    self.assertEqual((action['late_exception'], action['policy_guidance']), (False, 'free_reschedule'))
                    self.assertEqual(self.row(booking)['reschedule_deadline_at'], before)
        # Without a recorded original time a client's late move needs a review; the master's does not.
        for place, (role, code) in enumerate((('client_owner', 'original_time_review_required'), ('master', 'rescheduled'))):
            with self.subTest(role=role, original=None):
                booking = self.book('asha', minutes_from_now(420 + 60 * place))
                self.assertEqual(self.move(role, booking, local(4, '11:15'))['code'], code)

    def test_a_client_s_late_move_keeps_its_deadline_and_the_master_s_does_not(self):
        self.mode('legacy_notice')
        booking = self.book('asha', minutes_from_now(180))
        self.db.sql("UPDATE appointment_system.bookings SET reschedule_deadline_at=clock_timestamp()+interval '2 days' WHERE id="
                    + literal(booking['booking']) + ';')
        self.late(booking, used=False)
        self.assertEqual(self.move('client_owner', booking, local(6, '10:00'))['code'], 'time_unavailable')
        self.assertEqual(self.move('master', booking, local(6, '10:00'))['code'], 'rescheduled')

    def test_a_hold_that_expires_inside_closed_time_leaves_it_closed(self):
        hold = self.book('asha', local(3, '10:00'), state='held', payment='online')
        self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.db.sql("UPDATE appointment_system.bookings SET hold_expires_at=clock_timestamp()-interval '1 minute' WHERE id="
                    + literal(hold['booking']) + ';')
        self.db.scalar('SELECT appointment_system.expire_relevant(' + literal(local(3, '09:00')) + ',' +
                       literal(local(3, '13:00')) + ');')
        self.assertEqual(self.row(hold)['state'], 'expired')
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:00', '10:45'), ('10:45', '13:00')])


class Cancelling(DaysOffFixture):
    """D-4 (who may cancel), D-5 ("Didn't take place" sends nothing), RD-59 (the refund item), RD-60 (every mode)."""

    def test_who_may_cancel_before_and_after_the_start_in_both_modes(self):
        for role, when, mode, code in CANCEL_VECTORS:
            with self.subTest(role=role, when=when, mode=mode):
                self.mode(mode)
                booking = self.book('asha', cancel_start(when))
                try:
                    answer = self.cancel(role, booking)
                    self.assertEqual(answer['code'], code)
                    if code == 'cancelled':
                        self.assertIs(answer['did_not_take_place'], when != 'before')
                        self.assertEqual(self.row(booking)['state'], 'cancelled')
                    else:
                        self.assertEqual(answer, {'code': code})
                        self.assertEqual((self.row(booking)['state'], self.row(booking)['revision']), ('confirmed', 1))
                finally:
                    self.forget(booking['booking'])

    def test_can_cancel_matches_the_cancel_29_and_31_days_after_the_start(self):
        for role, days, offered, code in CAN_CANCEL_VECTORS:
            with self.subTest(role=role, days=days):
                booking = self.book('asha', minutes_from_now(-days * 24 * 60))
                try:
                    self.assertIs(self.detail(role, booking)['can_cancel'], offered)
                    self.assertEqual(self.cancel(role, booking)['code'], code)
                finally:
                    self.forget(booking['booking'])

    def test_the_refusal_comes_after_the_booking_s_own_checks(self):
        booking = self.book('asha', local(3, '10:00'))
        self.assertEqual(self.cancel('client_owner', booking, revision=2), {'code': 'revision_changed'})
        self.assertEqual(self.cancel('master', booking)['code'], 'cancelled')
        self.assertEqual(self.cancel('client_owner', booking, revision=2), {'code': 'appointment_unavailable'})
        hers = self.book('meera', minutes_from_now(-60))
        self.assertEqual(self.cancel('client_staff', hers), {'code': 'appointment_unavailable'})

    def test_the_master_s_cancel_before_the_start_sends_as_today(self):
        booking = self.book('asha', local(3, '10:00'))
        self.assertEqual(self.cancel('master', booking)['code'], 'cancelled')
        self.assertEqual(self.jobs(booking), [('booking_cancelled', 'calendar', 1), ('booking_cancelled', 'client', 2),
                                              ('booking_cancelled', 'customer', 2), ('sheet_booking', 'agency_sheet', 2),
                                              ('sheet_booking', 'client_sheet', 2)])
        self.assertEqual([item for item in self.messages(booking) if item[0].startswith('cancelled')],
                         [('cancelled', 'visitor', 'sms'), ('cancelled', 'visitor', 'whatsapp'),
                          ('cancelledTeacher', 'her', 'sms'), ('cancelledTeacher', 'her', 'whatsapp')])

    def test_didnt_take_place_sends_nothing_on_any_channel(self):
        for mode in MODES:
            for meeting in ('google_meet', 'in_person'):
                for role in ROLES:
                    with self.subTest(mode=mode, meeting=meeting, role=role):
                        self.mode(mode)
                        booking = self.book('asha', minutes_from_now(-90), meeting=meeting)
                        jobs, messages = self.jobs(booking), self.messages(booking)
                        self.assertEqual(self.cancel(role, booking)['code'], 'cancelled')
                        written = [job for job in self.jobs(booking) if job not in jobs]
                        # The record copies follow the state; the in-person copy in her own calendar (no attendee,
                        # sent without updates) follows it too; nothing goes to the visitor or the business.
                        expected = [('sheet_booking', 'agency_sheet', 2), ('sheet_booking', 'client_sheet', 2)]
                        if meeting == 'in_person':
                            expected = [('booking_cancelled', 'calendar', 1)] + expected
                        self.assertEqual(written, expected)
                        self.assertEqual(self.messages(booking), messages)
                        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.message_jobs WHERE "
                                                        "booking_id=" + literal(booking['booking']) +
                                                        " AND kind IN ('cancelled','cancelledTeacher');"), '0')

    def test_a_cancel_at_the_start_minute_is_didnt_take_place(self):
        booking = self.book('asha', minutes_from_now(0))
        answer = self.cancel('client_staff', booking)
        self.assertEqual((answer['code'], answer['did_not_take_place']), ('cancelled', True))
        row = self.row(booking)
        self.assertGreaterEqual(datetime.fromisoformat(row['cancelled_at']), datetime.fromisoformat(row['starts_at']))

    def test_the_replay_answers_did_not_take_place(self):
        for when, starts in (('after', minutes_from_now(-90)), ('before', local(3, '10:00'))):
            with self.subTest(when=when):
                booking, operation = self.book('asha', starts), str(uuid4())
                first = self.cancel('master', booking, operation=operation)
                again = self.cancel('master', booking, operation=operation)
                self.assertEqual(again, first)
                self.assertIs(again['did_not_take_place'], when == 'after')

    def test_an_online_paid_booking_opens_one_refund_item_for_the_master(self):
        cases = (('master', local(3, '10:00'), 'cancelled'), ('client_staff', minutes_from_now(-90), 'did_not_take_place'),
                 ('client_owner', minutes_from_now(-90), 'did_not_take_place'))
        for role, starts, cause in cases:
            with self.subTest(role=role):
                booking, operation = self.book('asha', starts, payment='online', paid=True), str(uuid4())
                self.assertEqual(self.cancel(role, booking, operation=operation)['code'], 'cancelled')
                self.cancel(role, booking, operation=operation)
                item = self.refund_item(booking)
                self.assertEqual((item['operation_id'], item['cause'], item['amount_paise'], item['currency'],
                                  item['outcome'], item['closed_at'], item['closed_by']),
                                 (operation, cause, 60000, 'INR', None, None, None))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.booking_refund_items;'), '3')

    def test_no_refund_item_without_money_to_return(self):
        cases = {'paid outside': dict(payment='direct'), 'at the centre': dict(payment='at_clinic'),
                 'online, not paid': dict(payment='online'), 'online, fully refunded': dict(payment='online', paid=True,
                                                                                            refunded=True)}
        for case, options in cases.items():
            with self.subTest(case=case):
                booking = self.book('asha', minutes_from_now(-90), **options)
                self.assertEqual(self.cancel('master', booking)['code'], 'cancelled')
                self.assertIsNone(self.refund_item(booking))

    def test_the_time_a_cancelled_booking_leaves_closes_only_if_it_is_still_to_come(self):
        future = self.book('asha', local(3, '10:00'))
        self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        self.cancel('master', future)
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:00', '10:45'), ('10:45', '13:00')])
        running = self.book('meera', minutes_from_now(-20))
        self.close('master', 'meera', minutes_from_now(-60), minutes_from_now(120))
        self.cancel('client_owner', running)
        parts = self.db.value("SELECT jsonb_agg(jsonb_build_array(starts_at>=clock_timestamp()-interval '1 minute',ends_at) "
                              "ORDER BY starts_at) FROM appointment_system.slot_claims WHERE booking_id IS NULL AND "
                              "released_at IS NULL AND resource_id='meera' AND starts_at>"
                              + literal(minutes_from_now(-21)) + ';')
        # Only the part still to come (from the cancel's instant to the booking's end) closed again.
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[0][0])

    def test_the_details_follow_the_rules(self):
        coming, started = self.book('asha', local(3, '10:00')), self.book('asha', minutes_from_now(-30))
        for mode in MODES:
            self.mode(mode)
            for role in ROLES:
                with self.subTest(mode=mode, role=role):
                    future, past = self.detail(role, coming), self.detail(role, started)
                    self.assertEqual((future['can_cancel'], future['can_reschedule']), (role == 'master', True))
                    self.assertEqual((past['can_cancel'], past['can_reschedule']), (True, False))
                    self.assertNotIn('history', future)
                    self.assertIs(future['did_not_take_place'], False)
        self.cancel('client_staff', started)
        detail = self.detail('client_owner', started)
        self.assertEqual((detail['state'], detail['did_not_take_place'], detail['can_cancel']), ('cancelled', True, False))


class Reopening(DaysOffFixture):
    """D-3: reopening with any claim of a closure reopens the whole closure for that provider."""

    def test_any_claim_reopens_the_whole_closure_and_its_vacated_time_stays_open(self):
        booking = self.book('asha', local(3, '10:00'))
        operation = str(uuid4())
        closed = self.close('client_staff', 'asha', local(3, '09:00'), local(3, '13:00'), operation=operation)
        answer = self.reopen('client_staff', closed['claim_ids'][1])
        self.assertEqual((answer['code'], answer['claim_id']), ('reopened', closed['claim_ids'][1]))
        self.assertEqual(self.closed('asha'), [])
        self.assertEqual(self.action(operation)['reopened_providers'], ['asha'])
        self.assertEqual(self.reopen('client_staff', closed['claim_ids'][0])['code'], 'already_open')
        self.assertIs(self.move('client_staff', booking, local(4, '10:00'))['old_time_closed'], False)
        self.assertEqual(self.closed('asha'), [])
        replay = self.close('client_staff', 'asha', local(3, '09:00'), local(3, '13:00'), operation=operation)
        self.assertIs(replay['active'], False)

    def test_every_provider_s_closure_reopens_one_provider_at_a_time(self):
        operation = str(uuid4())
        self.book('asha', local(3, '10:00'))
        closed = self.close('master', '*', local(3, '09:00'), local(3, '13:00'), operation=operation)
        asha = self.db.scalar("SELECT id FROM appointment_system.slot_claims WHERE resource_id='asha' AND booking_id IS NULL "
                              'ORDER BY starts_at LIMIT 1;')
        self.assertEqual(self.reopen('client_owner', asha)['code'], 'reopened')
        self.assertEqual((self.closed('asha'), self.closed('meera')), ([], [('09:00', '13:00')]))
        again = self.close('master', '*', local(3, '09:00'), local(3, '13:00'), operation=operation)
        self.assertEqual((again['active'], len(again['claim_ids'])), (True, len(closed['claim_ids'])))
        meera = self.db.scalar("SELECT id FROM appointment_system.slot_claims WHERE resource_id='meera' AND booking_id IS NULL;")
        self.assertEqual(self.reopen('client_staff', meera), {'code': 'closure_not_found'})
        self.assertEqual(self.reopen('master', meera)['code'], 'reopened')
        self.assertIs(self.close('master', '*', local(3, '09:00'), local(3, '13:00'), operation=operation)['active'], False)

    def test_time_another_closure_covers_stays_closed_under_the_oldest(self):
        inner = self.close('master', 'asha', local(3, '10:00'), local(3, '11:00'))
        outer, last = str(uuid4()), str(uuid4())
        self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'), operation=outer)
        # A third closure inside both finds nothing free; it stays live with no claim of its own.
        self.assertEqual(self.close('master', 'asha', local(3, '09:30'), local(3, '12:00'), operation=last)['claim_ids'], [])
        self.assertEqual(self.reopen('master', inner['claim_ids'][0])['code'], 'reopened')
        self.assertEqual(self.closed('asha'), [('09:00', '10:00'), ('10:00', '11:00'), ('11:00', '13:00')])
        self.assertEqual((len(self.action(outer)['claim_ids']), self.action(last)['claim_ids']), (3, []))

    def test_an_unknown_claim_answers_as_before(self):
        for role in ('master', 'client_owner'):
            self.assertEqual(self.reopen(role, str(uuid4())), {'code': 'closure_not_found'})

    def test_a_replayed_reopen_answers_what_was_saved(self):
        closed = self.close('master', 'asha', local(3, '09:00'), local(3, '13:00'))
        operation = str(uuid4())
        first = self.reopen('master', closed['claim_ids'][0], operation=operation)
        self.assertEqual(self.reopen('master', closed['claim_ids'][0], operation=operation),
                         {'code': 'existing', 'claim_id': first['claim_id']})


class Reads(DaysOffFixture):
    """RD-49 and the room's list: no closure reason for anyone, one closure per action, cancelled bookings listed."""

    # Chunk 04 (081; build map 11 section 7): a booking's booker, age and way of paying, and a closure's public part.
    ITEM = {'id', 'kind', 'starts_at', 'ends_at', 'name', 'service', 'state', 'did_not_take_place', 'closure_id',
            'closure_starts_at', 'closure_ends_at', 'resource_id', 'resource_name', 'booker_name', 'age_years',
            'payment_method', 'closure_public'}

    def items(self, role, name, days, until=None):
        day = local(days, '00:00')[:10]
        values = (day, None) if name == 'studio_calendar_list' else (day, local(until if until is not None else days, '00:00')[:10])
        return self.call(role, name, *values)['items']

    def test_a_closure_s_parts_carry_its_id_and_whole_range_and_no_reason(self):
        self.book('asha', local(3, '10:00'))
        operation = str(uuid4())
        self.close('client_owner', 'asha', local(3, '09:00'), local(3, '13:00'), operation=operation, reason='Private note')
        for name in ('studio_calendar_list', 'studio_calendar_range'):
            for role in ROLES:
                with self.subTest(name=name, role=role):
                    items = self.items(role, name, 3)
                    closures = [item for item in items if item['kind'] == 'closure']
                    self.assertEqual(len(closures), 2)
                    self.assertEqual({(item['closure_id'], item['closure_starts_at'], item['closure_ends_at']) for item in closures},
                                     {(operation, self.instant(local(3, '09:00')), self.instant(local(3, '13:00')))})
                    for item in items:
                        self.assertEqual(set(item), self.ITEM)
                    self.assertNotIn('Private note', str(items))

    def instant(self, text):
        return self.db.scalar('SELECT to_jsonb(' + literal(text) + '::timestamptz)#>>\'{}\';')

    def test_cancelled_bookings_are_listed_with_did_not_take_place(self):
        kept = self.book('asha', minutes_from_now(-180))
        gone = self.book('asha', minutes_from_now(-120))
        early = self.book('asha', local(1, '10:00'))
        self.cancel('client_staff', gone)
        self.cancel('master', early)
        today = {item['id']: item for item in self.items('client_staff', 'studio_calendar_range', -1, 0)}
        self.assertEqual((today[kept['claim']]['state'], today[kept['claim']]['did_not_take_place']), ('confirmed', False))
        self.assertEqual((today[gone['claim']]['state'], today[gone['claim']]['did_not_take_place']), ('cancelled', True))
        tomorrow = {item['id']: item for item in self.items('master', 'studio_calendar_list', 1)}
        self.assertEqual((tomorrow[early['claim']]['state'], tomorrow[early['claim']]['did_not_take_place']), ('cancelled', False))

    def test_an_older_single_closure_is_its_own_closure(self):
        claim, operation = str(uuid4()), str(uuid4())
        self.db.sql("INSERT INTO appointment_system.slot_claims(id,closure_reason,starts_at,ends_at,resource_id) VALUES(" +
                    literal(claim) + ",'Older closure'," + literal(local(3, '09:00')) + ',' + literal(local(3, '10:00')) +
                    ",'asha');INSERT INTO appointment_system.staff_calendar_actions(operation_id,claim_id,action,actor,reason,"
                    "starts_at,ends_at) VALUES(" + literal(operation) + ',' + literal(claim) + ",'close','company:older',"
                    "'Older closure'," + literal(local(3, '09:00')) + ',' + literal(local(3, '10:00')) + ');')
        item = self.items('master', 'studio_calendar_list', 3)[0]
        self.assertEqual((item['id'], item['closure_id'], item['closure_starts_at']),
                         (claim, operation, self.instant(local(3, '09:00'))))
        self.assertEqual(self.reopen('master', claim)['code'], 'reopened')
        self.assertEqual(self.closed('asha'), [])

    def test_the_detail_carries_no_history(self):
        booking = self.book('asha', local(3, '10:00'))
        self.move('master', booking, local(4, '10:00'))
        for role in ROLES:
            with self.subTest(role=role):
                detail = self.detail(role, booking)
                self.assertNotIn('history', detail)
                self.assertNotIn('Moved from the room', str(detail))
