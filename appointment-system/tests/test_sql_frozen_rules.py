"""P6 on a real database with Python bypassed (chunk 03 plan section 7; build map 10 sections 7.3, 11 and 14 items 7
and 10; migration 071), all invented.

1. Each booking follows the change rule it was booked under: the move, the cancel, the free times and the detail read
   `appointment_change_mode` of the booking's OWN saved policy document (`bookings.policy_version`), never the website's
   current one (J4). The website's current document still gives the hours, the people and the time zone.
2. A booking whose own document is a 1.x one (version 1: `legacy_notice`; version 2: its own `appointment_changes`)
   follows that document on a converted website; its detail carries `resource_id`, and the number the move gave it.
3. The master's cancel may record who asked for it (`asked_by`): stored on that cancel's own record, never answered
   (RD-49, J3).

Every call runs through the login the plug uses, with a lease's session (`test_sql_days_off.DaysOffFixture`): the
company login in owner scope (the master, the client owner), the provider login in provider scope (client staff).
The 1.x documents below stand for the saved documents a 1.x engine left in `booking_policies` (the move proof,
`test_move_from_1x`, makes them with the real 1.x engines); only their `version` and `appointment_changes` are read.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from uuid import uuid4

from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from .test_sql_days_off import (CAN_CANCEL_VECTORS, CANCEL_VECTORS, LATE_VECTORS, MODES, ROLES, WEEK, ZONE, DaysOffFixture,
                                cancel_start, document, local, minutes_from_now)

RELEASE = Path(__file__).resolve().parents[1]
ASKED = ('visitor', 'client', 'provider', 'support')
OTHER = {'legacy_notice': 'staff_discretion', 'staff_discretion': 'legacy_notice'}
MAINTENANCE = 'abs_maintenance'
# 1.x saved documents (their other members do not matter here: only the change rule is read from them).
VERSION_1 = {'version': 1, 'timezone': 'Asia/Kolkata', 'services': [{'id': 'consultation', 'name': 'Consultation'}],
             'appointment_changes': 'staff_discretion'}
VERSION_2 = {'version': 2, 'timezone': 'Asia/Kolkata', 'services': [{'id': 'first', 'resource_id': 'asha'}],
             'resources': [{'id': 'asha', 'name': 'Doctor Asha'}], 'appointment_changes': 'staff_discretion'}
VERSION_2_LEGACY = {key: value for key, value in VERSION_2.items() if key != 'appointment_changes'}
# The readers of the action records (RD-49): each reads only what its job needs; none answers `asked_by`. A new reader
# is a new review.
ACTION_READERS = {'entry_studio_appointment_cancel', 'entry_studio_appointment_reschedule', 'message_previous',
                  'message_meeting_made', 'privacy_change_rows', 'privacy_remove_day', 'staff_appointment_answer',
                  'studio_move_times'}
# What changes from one booking to the next and is not a fact of the rule: ids, instants, numbers.
VOLATILE = (re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'), re.compile(r'pay_[0-9a-f]{14}'),
            re.compile(r'\b[0-9a-f]{64}\b'),
            re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9:.]+(?:Z|[+-][0-9]{2}(?::[0-9]{2})?)?'),
            re.compile(r'\b[1-9][0-9]{7}\b'))


def converted(mode):
    """The fixture's document with the person a converted one-person 1.x website keeps: `default` (G2; `tools.format3.convert`
    `LEGACY_PROVIDER`), whose version 1 bookings name her by that id (043's `protect_booking_resource`)."""
    value = deepcopy(document(mode))
    person = deepcopy(value['providers'][0])
    person.update(id='default', names={'hi': 'सुधा जी', 'en': 'Sudha ji'})
    person['seller']['receipt_prefix'] = 'SU'
    value['providers'].append(person)
    value['services'].append(deepcopy(value['services'][0]) | {'id': 'default-first', 'provider_id': 'default'})
    return BusinessSettings.parse(value, allow_default=True).document


def local_starts(times, days):
    """The local 'HH:MM' starts of a free-times answer on the local day `days` from today."""
    day = local(days, '10:00')[:10]
    found = [datetime.fromisoformat(item['starts_at']).astimezone(ZONE) for item in times]
    return {start.strftime('%H:%M') for start in found if start.date().isoformat() == day}


def steady(value):
    """A JSON value with every id, instant and booking number replaced, so two runs of the same steps compare equal."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    for pattern in VOLATILE:
        text = pattern.sub('<v>', text)
    return text


class FrozenRulesFixture(DaysOffFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    # ---------- arranging ----------

    def policy(self, saved):
        """A saved policy document (as a save or a 1.x engine left it); its version, the digest."""
        spec = literal(saved) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;')
        return self.db.scalar('SELECT appointment_system.settings_digest(' + spec + ');')

    def booked_under(self, mode, provider, starts, **options):
        """A booking made while the website's rule was `mode`, then the website switched to the other rule."""
        self.mode(mode)
        booking = self.book(provider, starts, **options)
        self.mode(OTHER[mode])
        return booking

    def book_1x(self, provider, starts, own, *, state='confirmed', saved=True):
        """A booking a 1.x engine made under its own saved document: no `settings_version` in its terms, no booking
        number, language or `booking_for`; version 1 paid online (its hold ending by the start), version 2 at the clinic
        with facts version 2."""
        version = self.policy(own) if saved else 'f' * 64
        context, request, booking = str(uuid4()), str(uuid4()), str(uuid4())
        epoch = '(SELECT activation_epoch FROM appointment_system.control_product_state)'
        made = 'least(clock_timestamp(),' + literal(starts) + "::timestamptz)-interval '1 day'"
        if own['version'] == 2:
            payment, hold = 'at_clinic', 'NULL'
            snapshot = {'id': 'first', 'name': 'Consultation', 'facts_version': 2, 'resource_id': provider,
                        'resource_name': 'Doctor Asha', 'meeting': 'in_person'}
        else:
            payment, hold = 'online', 'least(clock_timestamp()+interval \'20 minutes\',' + literal(starts) + '::timestamptz)'
            snapshot = {'id': 'consultation', 'name': 'Consultation', 'meeting': 'google_meet'}
        self.db.sql(
            'INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES(' +
            literal(context) + ',' + literal(uuid4().hex * 2) + ",clock_timestamp()+interval '1 day'," + epoch + ');'
            'INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,outcome,'
            'activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" + 'c' * 64 +
            "','committed'," + epoch + ');'
            'INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,'
            'amount_paise,currency,starts_at,ends_at,practice_timezone,full_name,phone,email,hold_expires_at,receipt_expires_at,'
            'activation_epoch,resource_id,payment_method,created_at) VALUES(' + literal(booking) + ',' + literal(request) + ',' +
            literal(context) + ',' + literal(state) + ',' + literal(snapshot['id']) + ',' + literal(version) + ',' +
            literal(snapshot) + "::jsonb,60000,'INR'," + literal(starts) + '::timestamptz,' + literal(starts) +
            "::timestamptz+interval '45 minutes','Asia/Kolkata','Synthetic Visitor','+919876543212','visitor@example.test',"
            + hold + ",clock_timestamp()+interval '30 days'," + epoch + ',' + literal(provider) + ',' + literal(payment) + ',' +
            made + ');'
            'INSERT INTO appointment_system.slot_claims(id,booking_id,starts_at,ends_at,resource_id) SELECT gen_random_uuid(),id,'
            'starts_at,ends_at,resource_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        self.addCleanup(self.forget, booking)
        claim = self.db.scalar('SELECT id FROM appointment_system.slot_claims WHERE booking_id=' + literal(booking) + ';')
        return {'booking': booking, 'claim': claim, 'number': None, 'starts': starts, 'request': request,
                'policy': version}

    def archive_in_the_website(self, provider):
        """The website's current document with `provider` archived (her own bookings' documents are unchanged)."""
        spec = self.db.value('SELECT appointment_system.current_business();')
        for item in spec['providers']:
            if item['id'] == provider:
                item.update(status='archived', shown=False)
        version = self.policy(spec)
        self.db.sql('UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ' WHERE singleton;')

    # ---------- calls and reads ----------

    def cancel_asked(self, role, booking, asked_by, *, operation=None, revision=1, reason='Cancelled from the room'):
        """The cancel with its eighth argument, as the plug sends the master's `asked_by`."""
        return self.call(role, 'studio_appointment_cancel', operation or str(uuid4()), booking['claim'], revision, reason,
                         asked_by)

    def free(self, role, booking):
        return self.call(role, 'studio_move_times', booking['claim'])

    def by_number(self, role, number):
        return self.call(role, 'studio_booking_by_number', number)

    def lookup(self, role, booking):
        return self.call(role, 'studio_booking_lookup', booking['request'])

    def actions(self, booking):
        return self.db.value("SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY a.revision),'[]'::jsonb) FROM "
                             'appointment_system.staff_appointment_actions a WHERE booking_id=' + literal(booking['booking']) + ';')

    def last_action(self, booking):
        found = self.actions(booking)
        return found[-1] if found else None

    def policy_of(self, booking):
        return self.row(booking)['policy_version']

    def website_policy(self):
        return self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')


class TheBookingsOwnRule(FrozenRulesFixture):
    """J4: the change rule is the booking's own saved document's, in the move, the cancel, the free times and the
    detail; the website's current document still gives the hours and the people."""

    def test_a_legacy_booking_keeps_its_late_limits_after_the_website_turns_to_staff_discretion(self):
        for place, (role, code) in enumerate(LATE_VECTORS):
            with self.subTest(role=role):
                booking = self.booked_under('legacy_notice', 'asha', minutes_from_now(180 + 60 * place), payment='online')
                self.late(booking)
                detail = self.detail(role, booking)
                self.assertEqual((detail['appointment_changes'], detail['policy_guidance']),
                                 ('legacy_notice', 'late_reschedule_review'))
                free = self.free(role, booking)
                self.assertEqual(free['code'], 'ok' if code == 'rescheduled' else code)
                answer = self.move(role, booking, local(4, '10:00'))
                self.assertEqual(answer['code'], code)
                if code == 'rescheduled':
                    # RD-60: the master is free of the limits; the action records the booking's own rule and document.
                    action = self.last_action(booking)
                    self.assertEqual((action['change_policy_mode'], action['change_policy_version'], action['late_exception'],
                                      action['policy_guidance']),
                                     ('legacy_notice', self.policy_of(booking), False, 'free_reschedule'))
                    self.assertNotEqual(action['change_policy_version'], self.website_policy())
                else:
                    self.assertEqual((self.row(booking)['revision'], self.actions(booking)), (1, []))

    def test_a_staff_discretion_booking_keeps_its_freedom_after_the_website_turns_to_legacy_notice(self):
        for place, role in enumerate(ROLES):
            with self.subTest(role=role):
                booking = self.booked_under('staff_discretion', 'asha', minutes_from_now(180 + 60 * place), payment='online')
                self.late(booking)
                detail = self.detail(role, booking)
                self.assertEqual((detail['appointment_changes'], detail['policy_guidance']),
                                 ('staff_discretion', 'staff_decision'))
                self.assertEqual(self.free(role, booking)['code'], 'ok')
                self.assertEqual(self.move(role, booking, local(4 + place, '10:00'))['code'], 'rescheduled')
                action = self.last_action(booking)
                self.assertEqual((action['change_policy_mode'], action['change_policy_version'], action['policy_guidance'],
                                  action['late_exception']),
                                 ('staff_discretion', self.policy_of(booking), 'staff_decision', False))

    def test_a_legacy_booking_s_deadline_limits_a_client_s_move_and_its_free_times_but_not_the_master_s(self):
        booking = self.booked_under('legacy_notice', 'asha', minutes_from_now(180), payment='online')
        self.db.sql("UPDATE appointment_system.bookings SET reschedule_deadline_at=clock_timestamp()+interval '2 days' WHERE id="
                    + literal(booking['booking']) + ';')
        deadline = datetime.now(ZONE) + timedelta(days=2)
        mine = [datetime.fromisoformat(item['starts_at']) for item in self.free('client_owner', booking)['times']]
        theirs = [datetime.fromisoformat(item['starts_at']) for item in self.free('master', booking)['times']]
        self.assertTrue(mine and all(start <= deadline for start in mine), mine)
        self.assertTrue(any(start > deadline for start in theirs), theirs)
        self.assertEqual(self.move('client_owner', booking, local(6, '10:00'))['code'], 'time_unavailable')
        self.assertEqual(self.move('master', booking, local(6, '10:00'))['code'], 'rescheduled')

    def test_a_client_s_one_late_move_and_the_original_time_review_follow_the_booking_s_own_rule(self):
        # Under legacy_notice a client's first move inside the last 12 hours is allowed once, recorded as the late
        # exception with a deadline 14 days after the original time; without an original time it needs review first.
        booking = self.booked_under('legacy_notice', 'asha', minutes_from_now(180), payment='online')
        self.assertEqual(self.free('client_owner', booking)['code'], 'original_time_review_required')
        self.assertEqual(self.move('client_owner', booking, local(4, '10:00')), {'code': 'original_time_review_required'})
        self.assertEqual(self.free('master', booking)['code'], 'ok')
        self.db.sql('UPDATE appointment_system.bookings SET original_starts_at=starts_at WHERE id=' + literal(booking['booking']) + ';')
        self.assertEqual(self.move('client_owner', booking, local(4, '10:00'))['code'], 'rescheduled')
        action, row = self.last_action(booking), self.row(booking)
        self.assertEqual((action['late_exception'], action['policy_guidance'], action['change_policy_mode']),
                         (True, 'late_reschedule_review', 'legacy_notice'))
        self.assertEqual(datetime.fromisoformat(row['reschedule_deadline_at']),
                         datetime.fromisoformat(row['original_starts_at']) + timedelta(days=14))
        # The same booking under the website's staff_discretion would have kept no deadline: it is the booking's own.
        fresh = self.booked_under('staff_discretion', 'asha', minutes_from_now(240), payment='online')
        self.assertEqual(self.move('client_owner', fresh, local(5, '10:00'))['code'], 'rescheduled')
        self.assertEqual((self.last_action(fresh)['late_exception'], self.row(fresh)['reschedule_deadline_at']), (False, None))

    def test_the_detail_s_guidance_counts_the_booking_s_own_notice(self):
        booking = self.booked_under('legacy_notice', 'asha', minutes_from_now(30 * 60), payment='online')
        for hours, guidance in ((30, 'full_refund_review'), (18, 'staff_review'), (6, 'late_reschedule_review')):
            with self.subTest(hours=hours):
                self.db.sql("UPDATE appointment_system.bookings SET starts_at=clock_timestamp()+interval '" + str(hours) +
                            " hours',ends_at=clock_timestamp()+interval '" + str(hours) + " hours 45 minutes' WHERE id=" +
                            literal(booking['booking']) + ';')
                self.assertEqual(self.detail('master', booking)['policy_guidance'], guidance)
        self.db.sql("UPDATE appointment_system.bookings SET starts_at=clock_timestamp()+interval '30 hours',ends_at="
                    "clock_timestamp()+interval '30 hours 45 minutes' WHERE id=" + literal(booking['booking']) + ';')
        self.db.sql('UPDATE appointment_system.slot_claims s SET starts_at=b.starts_at,ends_at=b.ends_at FROM '
                    'appointment_system.bookings b WHERE s.booking_id=b.id AND b.id=' + literal(booking['booking']) + ';')
        self.assertEqual(self.move('master', booking, local(4, '11:00'))['code'], 'rescheduled')
        self.assertEqual(self.detail('master', booking)['policy_guidance'], 'staff_review')

    def test_the_cancel_s_guidance_and_record_follow_the_booking_s_own_rule(self):
        for mode, guidance in (('legacy_notice', 'late_reschedule_review'), ('staff_discretion', 'staff_decision')):
            for role in ROLES:
                with self.subTest(mode=mode, role=role):
                    booking = self.booked_under(mode, 'asha', minutes_from_now(-90), payment='online')
                    answer = self.cancel(role, booking)
                    self.assertEqual((answer['code'], answer['policy_guidance'], answer['did_not_take_place']),
                                     ('cancelled', guidance, True))
                    action = self.last_action(booking)
                    self.assertEqual((action['change_policy_mode'], action['change_policy_version'], action['asked_by']),
                                     (mode, self.policy_of(booking), None))
                    self.forget(booking['booking'])

    def test_rd_66_s_thirty_days_hold_whichever_rule_the_website_has_now(self):
        for role, when, mode, code in CANCEL_VECTORS:
            with self.subTest(role=role, when=when, mode=mode):
                booking = self.booked_under(mode, 'asha', cancel_start(when))
                try:
                    answer = self.cancel(role, booking)
                    self.assertEqual(answer['code'], code)
                    if code == 'cancelled':
                        self.assertIs(answer['did_not_take_place'], when != 'before')
                    else:
                        self.assertEqual((answer, self.row(booking)['state']), ({'code': code}, 'confirmed'))
                finally:
                    self.forget(booking['booking'])
        for mode in MODES:
            for role, days, offered, code in CAN_CANCEL_VECTORS:
                with self.subTest(role=role, days=days, mode=mode):
                    booking = self.booked_under(mode, 'asha', minutes_from_now(-days * 24 * 60))
                    try:
                        self.assertIs(self.detail(role, booking)['can_cancel'], offered)
                        self.assertEqual(self.cancel(role, booking)['code'], code)
                    finally:
                        self.forget(booking['booking'])

    def test_nobody_moves_a_booking_that_has_started_under_either_rule(self):
        for mode in MODES:
            for role in ROLES:
                with self.subTest(mode=mode, role=role):
                    booking = self.booked_under(mode, 'asha', minutes_from_now(-30))
                    self.assertEqual(self.move(role, booking, local(5, '11:00')), {'code': 'appointment_unavailable'})
                    self.assertEqual(self.free(role, booking), {'code': 'appointment_unavailable'})
                    self.assertIs(self.detail(role, booking)['can_reschedule'], False)
                    self.forget(booking['booking'])

    def test_the_people_and_the_hours_are_the_website_s_current_ones(self):
        booking = self.booked_under('staff_discretion', 'asha', local(3, '10:00'))
        # Her hours today (both modes write the same week): the free times are the current schedule's.
        self.assertEqual(local_starts(self.free('master', booking)['times'], 5), set(self.free_starts('asha', 5)))
        # Archived in the website's current document (her booking's own document still lists her): no move.
        self.archive_in_the_website('asha')
        self.assertEqual(self.free('master', booking), {'code': 'resource_unavailable'})
        self.assertEqual(self.move('master', booking, local(5, '11:00')), {'code': 'resource_unavailable'})
        detail = self.detail('master', booking)
        self.assertEqual((detail['can_reschedule'], detail['can_cancel']), (False, True))


class OldBookings(FrozenRulesFixture):
    """A 1.x booking keeps the rule of its own 1.x document on a converted website (plan section 7.1), and its detail
    names its person and the number the move gave it (plan section 7.3; build map 10 request M-5). The website is a
    converted one: Asha and Meera, and `default`, the one person of a version 1 website. Her bookings are seen by the
    master and the client owner (this fixture's staff key is Asha's)."""

    TEAM = ('master', 'client_owner')

    def mode(self, name):
        spec = literal(converted(name)) + '::jsonb'
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('
                    'appointment_system.settings_digest(' + spec + '),' + spec + ') ON CONFLICT DO NOTHING;'
                    'UPDATE appointment_system.intake_settings SET policy_version=appointment_system.settings_digest(' + spec +
                    ') WHERE singleton;'
                    "INSERT INTO appointment_system.provider_profiles(provider_id,updated_by,hours) SELECT p,'test',"
                    + literal(WEEK) + "::jsonb FROM unnest(ARRAY['asha','meera','default']) p ON CONFLICT(provider_id) DO "
                    'UPDATE SET hours=excluded.hours;')

    def test_a_version_1_booking_follows_legacy_notice_whatever_its_document_or_the_website_says(self):
        self.mode('staff_discretion')
        for place, (role, code) in enumerate(LATE_VECTORS[:2]):
            with self.subTest(role=role):
                booking = self.book_1x('default', minutes_from_now(180 + 60 * place), VERSION_1)
                self.late(booking)
                detail = self.detail(role, booking)
                self.assertEqual((detail['appointment_changes'], detail['policy_guidance'], detail['resource_id']),
                                 ('legacy_notice', 'late_reschedule_review', 'default'))
                self.assertEqual(self.move(role, booking, local(4, '10:00'))['code'], code)
                if code == 'rescheduled':
                    action = self.last_action(booking)
                    self.assertEqual((action['change_policy_mode'], action['change_policy_version']),
                                     ('legacy_notice', booking['policy']))

    def test_a_version_2_booking_follows_its_own_appointment_changes(self):
        self.mode('legacy_notice')
        for saved, mode, guidance in ((VERSION_2, 'staff_discretion', 'no_payment_received'),
                                         (VERSION_2_LEGACY, 'legacy_notice', 'no_payment_received')):
            with self.subTest(mode=mode):
                booking = self.book_1x('asha', minutes_from_now(180), saved)
                self.late(booking)
                detail = self.detail('client_owner', booking)
                self.assertEqual((detail['appointment_changes'], detail['policy_guidance'], detail['resource_id'],
                                  detail['payment_method']), (mode, guidance, 'asha', 'at_clinic'))
                answer = self.move('client_owner', booking, local(4, '10:00'))
                self.assertEqual(answer['code'], 'rescheduled' if mode == 'staff_discretion' else 'late_reschedule_used')
                self.forget(booking['booking'])

    def test_an_old_booking_moves_into_the_converted_website_s_hours(self):
        # The survey review's S3: the move reads the website's current (format 3) document for the hours.
        self.mode('legacy_notice')
        for saved, person in ((VERSION_1, 'default'), (VERSION_2, 'asha')):
            with self.subTest(version=saved['version']):
                booking = self.book_1x(person, local(3, '10:00'), saved)
                self.assertEqual(local_starts(self.free('client_owner', booking)['times'], 5), set(self.free_starts(person, 5)))
                answer = self.move('client_owner', booking, local(5, '11:00'))
                self.assertEqual((answer['code'], answer['old_time_closed']), ('rescheduled', False))
                self.forget(booking['booking'])

    def test_a_booking_whose_own_document_is_missing_fails_closed(self):
        # No fallback to the website's document (plan section 7.1): every staff function answers as for a missing one.
        booking = self.book_1x('default', local(3, '10:00'), VERSION_1, saved=False)
        for role in self.TEAM:
            with self.subTest(role=role):
                for answer in (self.detail(role, booking), self.free(role, booking), self.move(role, booking, local(5, '11:00')),
                               self.cancel(role, booking)):
                    self.assertEqual(answer, {'code': 'appointment_unavailable'})
        self.assertEqual((self.row(booking)['state'], self.actions(booking)), ('confirmed', []))

    def test_an_old_booking_s_cancel_and_move_keep_its_frozen_facts(self):
        # The arms that read rows frozen under versions 1 and 2 stay (the survey): a facts version 2 booking's emails and
        # records say nothing is due once cancelled; a version 1 booking's carry no such member.
        self.mode('legacy_notice')
        version_2 = self.book_1x('asha', local(3, '10:00'), VERSION_2)
        self.assertEqual(self.move('master', version_2, local(4, '10:00'))['code'], 'rescheduled')
        self.assertEqual(self.last_action(version_2)['policy_guidance'], 'no_payment_received')
        version_1 = self.book_1x('default', local(3, '11:00'), VERSION_1)
        for booking, revision in ((version_2, 2), (version_1, 1)):
            answer = self.cancel('master', booking, revision=revision)
            self.assertEqual(answer['code'], 'cancelled')
        due = self.db.value("SELECT jsonb_object_agg(b.id::text,(SELECT jsonb_agg(DISTINCT j.payload->'amount_due_paise') FROM "
                            "appointment_system.delivery_jobs j WHERE j.booking_id=b.id AND j.booking_revision=b.revision AND j.kind='sheet_booking')) "
                            "FROM "
                            'appointment_system.bookings b WHERE b.id IN (' + literal(version_2['booking']) + ',' +
                            literal(version_1['booking']) + ');')
        self.assertEqual((due[version_2['booking']], due[version_1['booking']]), ([0], [None]))

    def test_a_version_1_booking_s_detail_names_its_person(self):
        booking = self.book_1x('default', local(3, '10:00'), VERSION_1)
        detail = self.detail('master', booking)
        self.assertEqual(detail['resource_id'], 'default')
        # Only the facts version 2 bookings carry her name and the payment way; no format 3 facts.
        self.assertFalse({'resource_name', 'payment_method', 'booking_for', 'receipt', 'booking_number'} & set(detail))
        version_2 = self.book_1x('asha', local(4, '10:00'), VERSION_2)
        self.assertEqual({key: self.detail('master', version_2)[key] for key in ('resource_id', 'resource_name', 'payment_method')},
                         {'resource_id': 'asha', 'resource_name': 'Doctor Asha', 'payment_method': 'at_clinic'})

    def test_a_moved_booking_s_number_is_shown_to_the_team_and_never_to_the_visitor(self):
        old = self.book_1x('default', local(3, '10:00'), VERSION_1)
        self.assertNotIn('booking_number', self.detail('master', old))
        numbered = self.db.value('SELECT appointment_system.operator_number_open_bookings();', role=MAINTENANCE)
        self.assertGreaterEqual(numbered['numbered'], 1)
        number = self.row(old)['booking_number']
        self.assertRegex(number, r'^[1-9][0-9]{7}$')
        for role in self.TEAM:
            with self.subTest(role=role):
                self.assertEqual(self.detail(role, old)['booking_number'], number)
                found = self.by_number(role, number)
                self.assertEqual((found['code'], found['booking_number'], found['claim_id']), ('ok', number, old['claim']))
        # The visitor's own facts (receipt, lookup, emails) never carry it: their readers add it for format 3 only.
        for reader in ('appointment_system.booking_snapshot(' + literal(old['booking']) + ')',
                       'appointment_system.api_receipt_snapshot(' + literal(old['booking']) + ')',
                       '(SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                       'WHERE id=' + literal(old['booking']) + ')'):
            with self.subTest(reader=reader[:60]):
                self.assertNotIn(number, json.dumps(self.db.value('SELECT ' + reader + ';')))
        # A format 3 booking's number stays where it was (its receipt facts), with no second copy.
        current = self.book('asha', local(4, '10:00'))
        self.assertNotIn('booking_number', self.detail('master', current))
        self.assertEqual(self.by_number('master', current['number'])['claim_id'], current['claim'])


class AskedBy(FrozenRulesFixture):
    """J3 and RD-49: the master's cancel may say who asked; it is stored on that cancel's own record and never
    answered. The database refuses it from anyone else, with Python bypassed."""

    def test_the_master_s_word_is_stored_on_the_cancel_s_record_and_nothing_otherwise(self):
        for asked_by in ASKED + (None,):
            with self.subTest(asked_by=asked_by):
                booking = self.book('asha', local(3, '10:00'))
                answer = self.cancel_asked('master', booking, asked_by)
                self.assertEqual(answer, {'code': 'cancelled', 'revision': 2, 'policy_guidance': 'no_payment_received',
                                          'did_not_take_place': False})
                self.assertEqual(self.last_action(booking)['asked_by'], asked_by)
                self.forget(booking['booking'])
        # Without the eighth argument (every caller before 071, and client staff's provider store).
        booking = self.book('asha', local(3, '10:00'))
        self.assertEqual(self.cancel('master', booking)['code'], 'cancelled')
        self.assertIsNone(self.last_action(booking)['asked_by'])

    def test_didnt_take_place_carries_one_only_when_the_master_gives_it(self):
        for role, asked_by in (('master', 'provider'), ('master', None), ('client_owner', None), ('client_staff', None)):
            with self.subTest(role=role, asked_by=asked_by):
                booking = self.book('asha', minutes_from_now(-90))
                answer = self.cancel_asked(role, booking, asked_by)
                self.assertEqual((answer['code'], answer['did_not_take_place']), ('cancelled', True))
                self.assertEqual(self.last_action(booking)['asked_by'], asked_by)
                self.forget(booking['booking'])

    def test_a_client_role_that_sends_it_is_refused_and_nothing_is_written(self):
        for role in ('client_owner', 'client_staff'):
            for when in ('before', 'after'):
                with self.subTest(role=role, when=when):
                    booking = self.book('asha', cancel_start(when))
                    jobs, messages = self.jobs(booking), self.messages(booking)
                    self.assertEqual(self.cancel_asked(role, booking, 'visitor'), {'code': 'not_allowed'})
                    self.assertEqual((self.row(booking)['state'], self.row(booking)['revision'], self.actions(booking)),
                                     ('confirmed', 1, []))
                    self.assertEqual((self.jobs(booking), self.messages(booking)), (jobs, messages))
                    self.forget(booking['booking'])

    def test_an_unknown_word_is_refused_and_nothing_is_written(self):
        booking = self.book('asha', local(3, '10:00'))
        for value in ('', 'Visitor', 'visitor ', 'agent', 'company', 'client_staff', 'support\n'):
            with self.subTest(value=value):
                self.assertEqual(self.cancel_asked('master', booking, value), {'code': 'invalid_change'})
        self.assertEqual((self.row(booking)['state'], self.actions(booking)), ('confirmed', []))

    def test_a_replay_compares_it(self):
        booking, operation = self.book('asha', local(3, '10:00')), str(uuid4())
        first = self.cancel_asked('master', booking, 'client', operation=operation)
        self.assertEqual(self.cancel_asked('master', booking, 'client', operation=operation), first)
        for other in ('visitor', None):
            with self.subTest(other=other):
                self.assertEqual(self.cancel_asked('master', booking, other, operation=operation), {'code': 'request_conflict'})
        plain, operation = self.book('asha', local(4, '10:00')), str(uuid4())
        first = self.cancel('master', plain, operation=operation)
        self.assertEqual(self.cancel('master', plain, operation=operation), first)
        self.assertEqual(self.cancel_asked('master', plain, 'support', operation=operation), {'code': 'request_conflict'})
        self.assertIsNone(self.last_action(plain)['asked_by'])

    def test_a_cancel_recorded_before_071_keeps_no_word_and_replays_as_before(self):
        # As 068 wrote it: the insert does not name the column. The master's actor is read from one of its own cancels.
        other = self.book('meera', local(3, '10:00'))
        self.assertEqual(self.cancel('master', other)['code'], 'cancelled')
        actor = self.last_action(other)['actor']
        booking, operation = self.book('asha', local(3, '10:00')), str(uuid4())
        self.db.sql('INSERT INTO appointment_system.staff_appointment_actions(operation_id,claim_id,booking_id,action,actor,reason,'
                    'previous_revision,revision,starts_at,notice_seconds,policy_guidance) SELECT ' + literal(operation) +
                    ",s.id,b.id,'cancel'," + literal(actor) + ",'Cancelled from the room',1,2,b.starts_at,0,"
                    "'staff_decision' FROM appointment_system.bookings b JOIN appointment_system.slot_claims s ON "
                    's.booking_id=b.id WHERE b.id=' + literal(booking['booking']) + ';'
                    "UPDATE appointment_system.bookings SET state='cancelled',cancelled_at=clock_timestamp(),revision=2 WHERE id="
                    + literal(booking['booking']) + ';')
        self.assertIsNone(self.last_action(booking)['asked_by'])
        self.assertEqual(self.cancel('master', booking, operation=operation),
                         {'code': 'cancelled', 'revision': 2, 'policy_guidance': 'staff_decision', 'did_not_take_place': False})
        self.assertEqual(self.cancel_asked('master', booking, 'visitor', operation=operation), {'code': 'request_conflict'})
        column = self.db.value("SELECT jsonb_build_object('nullable',a.attnotnull IS FALSE,'default',pg_get_expr(d.adbin,d.adrelid),"
                               "'check',(SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c WHERE c.conrelid=a.attrelid "
                               "AND c.conname='staff_appointment_actions_asked_by_check')) FROM pg_attribute a LEFT JOIN "
                               'pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE '
                               "a.attrelid='appointment_system.staff_appointment_actions'::regclass AND a.attname='asked_by';")
        self.assertEqual((column['nullable'], column['default']), (True, None))
        for word in ASKED:
            self.assertIn("'" + word + "'", column['check'])

    def test_who_reaches_the_cancel(self):
        reach = self.db.value("SELECT jsonb_object_agg(p.oid::regprocedure::text,(SELECT coalesce(jsonb_agg(r.rolname ORDER BY "
                              "r.rolname),'[]'::jsonb) FROM pg_roles r WHERE r.rolname LIKE 'appointment_system_%' AND "
                              "r.rolname<>'appointment_system_owner' AND has_function_privilege(r.oid,p.oid,'EXECUTE'))) FROM pg_proc p "
                              "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "
                              "('studio_appointment_cancel','entry_studio_appointment_cancel');")
        self.assertEqual(reach, {
            'appointment_system.studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text)':
                ['appointment_system_company_access', 'appointment_system_provider_access'],
            'appointment_system.entry_studio_appointment_cancel(text,text,text,uuid,uuid,integer,text,text)': []})

    # ---------- RD-49: never answered ----------

    def everything_shown(self, booking):
        """Every answer, record copy, email and message job a cancelled booking gives anyone: the staff reads of every
        role, the visitor's receipt facts, the delivery jobs (the emails, the calendar and both Sheets' rows) and the
        message jobs."""
        shown = {}
        for role in ROLES:
            shown['detail ' + role] = self.detail(role, booking)
            shown['number ' + role] = self.by_number(role, booking['number'])
            shown['day ' + role] = self.call(role, 'studio_calendar_list', booking['starts'][:10], None)
            shown['range ' + role] = self.call(role, 'studio_calendar_range', booking['starts'][:10], booking['starts'][:10])
            shown['site ' + role] = self.call(role, 'studio_site_state')
        shown['reference'] = self.lookup('master', booking)
        shown['snapshot'] = self.db.value('SELECT appointment_system.booking_snapshot(' + literal(booking['booking']) + ');')
        shown['receipt'] = self.db.value('SELECT appointment_system.api_receipt_snapshot(' + literal(booking['booking']) + ');')
        shown['jobs'] = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role,booking_revision,state,payload) "
                                      "ORDER BY kind,recipient_role,booking_revision),'[]'::jsonb) FROM appointment_system.delivery_jobs "
                                      'WHERE booking_id=' + literal(booking['booking']) + ';')
        events = self.db.value("SELECT coalesce(jsonb_agg(to_jsonb(e)-'id'-'happened_at'-'request_id'),'[]'::jsonb) FROM "
                               'appointment_system.staff_access_events e WHERE booking_id=' + literal(booking['booking']) + ';')
        shown['access'] = sorted(steady(event) for event in events)
        shown['messages'] = self.db.value("SELECT coalesce(jsonb_agg(to_jsonb(m)-'id'-'created_at'-'updated_at'-'due_at' ORDER BY "
                                          "m.kind,m.recipient,m.channel),'[]'::jsonb) FROM appointment_system.message_jobs m WHERE "
                                          "m.subject='booking' AND m.booking_id=" + literal(booking['booking']) + ';')
        return shown

    def test_nothing_anyone_is_shown_depends_on_it(self):
        for when, starts in (('before', lambda: local(3, '10:00')), ('after', lambda: minutes_from_now(-90))):
            seen = {}
            for asked_by in (None,) + ASKED:
                booking = self.book('asha', starts(), payment='online', paid=True)
                operation = str(uuid4())
                answers = [self.cancel_asked('master', booking, asked_by, operation=operation),
                           self.cancel_asked('master', booking, asked_by, operation=operation)]
                shown = self.everything_shown(booking) | {'cancel': answers}
                self.assertNotIn('asked_by', json.dumps(shown))
                seen[asked_by] = {name: steady(value) for name, value in shown.items()}
                self.forget(booking['booking'])
            for asked_by in ASKED:
                with self.subTest(asked_by=asked_by, when=when):
                    self.assertEqual(seen[asked_by], seen[None])

    def test_only_the_cancel_names_it_and_the_action_records_have_known_readers(self):
        named = self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p WHERE "
                              "p.pronamespace='appointment_system'::regnamespace AND p.prosrc ~ 'asked_by';")
        self.assertEqual(named, ['entry_studio_appointment_cancel', 'studio_appointment_cancel'])
        readers = set(self.db.value("SELECT jsonb_agg(DISTINCT p.proname) FROM pg_proc p WHERE "
                                    "p.pronamespace='appointment_system'::regnamespace AND p.prosrc ~ 'staff_appointment_actions';"))
        self.assertLessEqual(readers, ACTION_READERS)
        # The views the logins read do not carry it either.
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_views WHERE schemaname='appointment_system' AND "
                                        "definition ~ 'asked_by';"), '0')

    def test_no_program_outside_the_plug_s_request_names_it(self):
        found = sorted(str(path.relative_to(RELEASE)) for folder in ('engine', 'browser', 'hosting', 'worker', 'tools')
                       for path in (RELEASE / folder).rglob('*') if path.is_file() and path.suffix in ('.py', '.mjs', '.js', '.ts')
                       and 'node_modules' not in path.parts and 'asked_by' in path.read_text(encoding='utf-8', errors='replace'))
        self.assertEqual(found, ['engine/appointment_system/plug_actions.py'])
