"""Owed by P3 (register `2026-11-24-v2-p3-end/tests-owed.md` §F2, §F3's behaviour half): paying her at the consultation
in the database, through the running checkout (`entry_reserve_checkout_v3`, 065:463) and the readers 051 re-made, all
invented.

Chunk 03's ledger rows P3 F2 (checkout's direct branch) and F3 (the three
constraints, the `receipt_recoveries` check and the readers on a direct booking; the diff half is
`test_owed_p3_direct_bodies`). A direct booking here is made as the page makes one with the owner's code switch off:
her online switch off, Python's passing Turnstile verdict, and no payment account anywhere.

Chunk 04 (RD-89, plan A2): the per-number limit on direct bookings is gone (078), so `NoLimitSQL` proves the opposite of
the count it replaced: a third, a tenth and an eleventh open direct booking on one number are booked, and two checkouts
for one number no longer wait on each other.
"""
import time
from uuid import uuid4

from tools.checks.sql_target import literal
from .sql_settings_v3 import ABSENT, WEB, booking_profile
from .test_owed_p3_direct import NOTE
from .test_sql_staff_v3 import StaffV3Fixture

PHONE = '+919876543212'
ORDER_JOBS = 'appointment_system.payment_orders'


def words(value):
    """Every text value of an answer (its keys are its contract; a code is a value)."""
    if isinstance(value, dict):
        return [word for item in value.values() for word in words(item)]
    if isinstance(value, list):
        return [word for item in value for word in words(item)]
    return [value] if isinstance(value, str) else []


class DirectFixture(StaffV3Fixture):
    """Asha paid at the consultation; with `online`, the named astrologers stay online."""

    def go_direct(self, *who):
        for entry in self.document['providers']:
            if entry['id'] in (who or ('asha',)):
                entry['payment'] = dict(entry['payment'], online=False)
        self.use(self.document)
        for entry in self.document['providers']:
            self.fill(entry['id'], self.profile_of(entry['id']))

    def profile_of(self, who):
        return booking_profile()

    def no_accounts(self):
        self.db.sql('TRUNCATE appointment_system.provider_payment_accounts CASCADE;')

    def direct_draft(self, days=2, local='10:00', who='asha', **changes):
        day = self.local_day(days)
        changes.setdefault('promise', self.promise(who, who + '-first'))
        draft = self.draft(start=self.at(local, day), service_id=who + '-first', **changes)
        draft['payload']['turnstile'] = 'verified'
        return draft

    def booked(self, days=2, local='10:00', who='asha', **changes):
        draft = self.direct_draft(days, local, who, **changes)
        answer = self.reserve(draft, account=False)
        self.assertEqual(answer['code'], 'reserved', answer)
        claim = self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id=' + literal(answer['booking_id']) +
                               ' AND released_at IS NULL;')
        return {'booking': answer['booking_id'], 'claim': claim, 'draft': draft}

    def code(self, days=2, local='10:00', who='asha', **changes):
        return self.reserve(self.direct_draft(days, local, who, **changes), account=False)['code']

    def jobs(self, booking):
        return self.db.value("SELECT jsonb_build_object('delivery',(SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient_role) "
                             'ORDER BY kind,recipient_role),\'[]\') FROM appointment_system.delivery_jobs WHERE booking_id=' + literal(booking) +
                             "),'messages',(SELECT coalesce(jsonb_agg(jsonb_build_array(kind,recipient,channel) ORDER BY kind,recipient,channel),'[]') "
                             'FROM appointment_system.message_jobs WHERE booking_id=' + literal(booking) + '));')

    def facts(self, booking):
        return self.db.value('SELECT appointment_system.booking_receipt_facts(b,clock_timestamp()) FROM appointment_system.bookings b '
                             'WHERE id=' + literal(booking) + ';')

    def refused_update(self, assignment, booking, message):
        result = self.db.sql('UPDATE appointment_system.bookings SET ' + assignment + ' WHERE id=' + literal(booking) + ';', check=False)
        self.assertNotEqual(result.returncode, 0, assignment)
        self.assertIn(message, result.stderr)


class DirectCheckoutSQL(DirectFixture):
    """F2: the direct branch confirms at once, with nothing about money but her frozen note."""

    def test_confirmed_at_once_with_no_hold_no_order_and_no_account(self):
        self.go_direct()
        self.no_accounts()
        made = self.booked()
        row = self.booking(made['booking'])
        self.assertEqual((row['state'], row['payment_method'], row['hold_expires_at'], row['phone']), ('confirmed', 'direct', None, PHONE))
        self.assertEqual(row['amount_paise'], self.promised()['amount_paise'])
        self.assertEqual(self.db.scalar('SELECT count(*) FROM ' + ORDER_JOBS + ' WHERE booking_id=' + literal(made['booking']) + ';'), '0')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.accepted_payments WHERE booking_id=' +
                                        literal(made['booking']) + ';'), '0')
        self.assertEqual(self.db.scalar('SELECT active_checkout_id IS NULL FROM appointment_system.checkout_contexts WHERE id=' +
                                        literal(made['draft']['context']) + ';'), 't')
        self.assertEqual(self.outcome(made['draft']), 'committed')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.provider_payment_accounts;'), '0')

    def test_its_jobs_are_a_paid_booking_s_at_acceptance(self):
        paid = self.paid(email='visitor@example.test')
        expected = self.jobs(paid['booking'])
        self.go_direct()
        with_email = self.booked(3, email='visitor@example.test')
        self.assertEqual(self.jobs(with_email['booking']), expected)
        # The visitor's acknowledgement only with an email; nothing else changes.
        without = self.booked(4)
        jobs = self.jobs(without['booking'])
        self.assertEqual(jobs['delivery'], [job for job in expected['delivery'] if job != ['booking_ack', 'customer']])
        self.assertEqual(jobs['messages'], expected['messages'])

    def test_her_note_is_frozen_and_the_online_terms_gain_nothing(self):
        online = self.booking(self.paid()['booking'])['service_snapshot']
        self.assertNotIn('direct_note', online)
        note = self.document['providers'][0]['payment']['direct_note']
        self.go_direct()
        made = self.booked(3)
        direct = self.booking(made['booking'])['service_snapshot']
        self.assertEqual(direct['direct_note'], note)
        # The same terms but her note and the promise that names her route.
        self.assertEqual(set(direct) - set(online), {'direct_note'})
        self.assertEqual(set(online) - set(direct), set())
        for key in set(online) - {'promise', 'promise_digest'}:
            with self.subTest(key=key):
                self.assertEqual(direct[key], online[key])
        self.assertEqual((online['promise']['payment'], direct['promise']['payment']), ('online', 'direct'))
        # Her direct promise also says whether a code confirms the number (054, C12): off here, so Turnstile.
        self.assertEqual((direct['promise']['phone_code'], 'phone_code' in online['promise']), (False, False))
        self.assertEqual({k: v for k, v in direct['promise'].items() if k not in ('payment', 'phone_code')},
                         {k: v for k, v in online['promise'].items() if k != 'payment'})
        # A later change of her note leaves the booking's frozen copy as it was.
        self.document['providers'][0]['payment']['direct_note'] = NOTE | {'en': 'At the start of the conversation'}
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        self.assertEqual(self.booking(made['booking'])['service_snapshot']['direct_note'], note)

    def test_a_direct_booking_needs_the_visitor_s_phone(self):
        self.go_direct()
        before = self.bookings()
        for phone in (ABSENT, ''):
            with self.subTest(phone=phone):
                draft = self.direct_draft(phone=phone)
                self.assertEqual(self.reserve(draft, account=False), {'code': 'invalid_details'})
                self.assertEqual(self.outcome(draft), 'rejected')
        self.assertEqual(self.bookings(), before)

    def test_the_route_comes_only_from_the_promise(self):
        online_promise = self.promised()
        stale = self.direct_draft()
        self.go_direct()
        # A request made against her online promise meets her direct one: refused with the current promise, both ways.
        answer = self.reserve(stale, account=False)
        self.assertEqual((answer['code'], answer['promise']['payment']), ('promise_changed', 'direct'))
        self.assertEqual(answer['promise'], self.promised())
        made_direct = self.direct_draft(3)
        self.document['providers'][0]['payment']['online'] = True
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        answer = self.reserve(made_direct)
        self.assertEqual((answer['code'], answer['promise']), ('promise_changed', online_promise))
        # A request naming its own method never chooses one.
        for extra in ({'payment_method': 'direct'}, {'payment_method': 'online'}):
            with self.subTest(extra=extra):
                draft = self.direct_draft(4, **extra)
                self.assertNotEqual(self.reserve(draft)['code'], 'reserved')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE payment_method='direct';"), '0')


class NoLimitSQL(DirectFixture):
    """Chunk 04 (RD-89, plan A2; replaces F2's per-number count, which RD-80 removed): open direct bookings on one number
    are not counted, with any astrologers, and a checkout takes no lock on the visitor's number."""

    def setUp(self):
        super().setUp()
        self.add_provider('bina')

    def test_a_third_a_tenth_and_an_eleventh_open_direct_booking_on_one_number_are_booked(self):
        self.go_direct('asha', 'bina')
        answers = [self.code(day, who=('asha', 'bina')[day % 2]) for day in range(2, 13)]
        self.assertEqual(answers, ['reserved'] * 11)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE phone=" + literal(PHONE) +
                                        " AND payment_method='direct' AND state='confirmed' AND ends_at>clock_timestamp();"), '11')

    def test_online_bookings_beside_them_change_nothing(self):
        self.go_direct('bina')
        for day, (order, payment) in ((2, ('order_one', 'pay_one')), (3, ('order_two', 'pay_two'))):
            self.paid(order=order, payment=payment, start=self.at('10:00', self.local_day(day)))
        self.assertEqual([self.code(day, who='bina') for day in (4, 5, 6)], ['reserved', 'reserved', 'reserved'])

    def test_two_sessions_for_one_number_do_not_wait_on_each_other(self):
        self.go_direct('asha', 'bina')
        first, second = self.direct_draft(2), self.direct_draft(3, who='bina')
        for draft in (first, second):
            self.assertEqual(self.admit(draft), 'pending')
        thread, outcome = self.holding(self.reserve_statement(first, account=False), role=WEB, seconds=3)
        started = time.monotonic()
        answer = self.db.value(self.reserve_statement(second, account=False), role=WEB)
        waited = time.monotonic() - started
        self.assertIn('"code": "reserved"', self.committed(thread, outcome).replace('":"', '": "'))
        self.assertEqual(answer['code'], 'reserved')
        self.assertLess(waited, 2.0)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.bookings WHERE payment_method='direct';"), '2')

    def test_the_count_and_its_hook_are_gone(self):
        self.assertIsNone(self.db.scalar("SELECT to_regprocedure('appointment_system.direct_open_limit(jsonb)');") or None)
        source = self.db.scalar("SELECT pg_get_functiondef('appointment_system.entry_reserve_checkout_v3(uuid,uuid,text,text,jsonb,jsonb)'"
                                "::regprocedure);")
        self.assertNotIn('direct-phone:', source)
        self.assertNotIn('direct_limit_reached', source)


class DirectRowsSQL(DirectFixture):
    """F3: the three constraints and the support change's check hold a direct booking to its meaning."""

    def test_a_direct_booking_keeps_its_method_its_state_and_format_3(self):
        self.go_direct()
        made = self.booked()['booking']
        self.refused_update("payment_method='online'", made, 'immutable booking capacity and payment method')
        self.refused_update("payment_method='at_clinic'", made, 'immutable booking capacity and payment method')
        self.refused_update("hold_expires_at=clock_timestamp()+interval '10 minutes'", made, 'bookings_payment_hold')
        self.refused_update("state='held'", made, 'bookings_payment_hold')
        self.refused_update("service_snapshot=jsonb_set(service_snapshot,'{settings_version}','2')", made, 'bookings_direct_format_3')
        self.refused_update("service_snapshot=service_snapshot-'settings_version'", made, 'bookings_direct_format_3')
        self.assertEqual(self.booking(made)['state'], 'confirmed')

    def test_the_constraints_read_as_051_wrote_them(self):
        definitions = dict(tuple(line.split('|', 1)) for line in self.db.scalar(
            "SELECT string_agg(conname||'|'||pg_get_constraintdef(oid),E'\\n' ORDER BY conname) FROM pg_constraint WHERE conname IN "
            "('bookings_payment_method_check','bookings_payment_hold','bookings_direct_format_3',"
            "'receipt_recoveries_verification_method_check');").splitlines())
        self.assertEqual(set(definitions), {'bookings_payment_method_check', 'bookings_payment_hold', 'bookings_direct_format_3',
                                            'receipt_recoveries_verification_method_check'})
        self.assertIn("ARRAY['online'::text, 'at_clinic'::text, 'direct'::text]", definitions['bookings_payment_method_check'])
        hold = definitions['bookings_payment_hold']
        self.assertIn("(payment_method = 'direct'::text) AND (hold_expires_at IS NULL)", hold)
        self.assertEqual(hold.count("ARRAY['confirmed'::text, 'cancelled'::text]"), 2)
        self.assertIn("'3'::jsonb", definitions['bookings_direct_format_3'])
        recoveries = definitions['receipt_recoveries_verification_method_check']
        for method in ('existing_phone_callback', 'staff_confirmed_clinic_booking', 'staff_confirmed_direct_booking',
                       'retained_staff_operation'):
            self.assertEqual(recoveries.count("'" + method + "'::text"), 1, method)
        direct_arm = recoveries[recoveries.index("'staff_confirmed_direct_booking'"):recoveries.index("'retained_staff_operation'")]
        for part in ('verified_payment_id IS NULL', 'historical_operation_id IS NULL', "action = 'contact_correction'::text"):
            self.assertIn(part, direct_arm)


class DirectReadersSQL(DirectFixture):
    """F3: each reader 051 re-made reads a direct booking as paid outside, never as a refund."""

    def setUp(self):
        super().setUp()
        self.go_direct()
        self.made = self.booked(email='visitor@example.test')
        self.note = self.document['providers'][0]['payment']['direct_note']

    def test_its_receipt_facts(self):
        facts = self.facts(self.made['booking'])
        self.assertEqual((facts['payment_method'], facts['payment_state'], facts['order_state'], facts['captured_paise']),
                         ('direct', 'due_to_provider', 'not_required', 0))
        self.assertEqual((facts['amount_due_paise'], facts['direct_note'], facts['hold_expires_at']),
                         (self.promised()['amount_paise'], self.note, None))
        self.assertEqual(self.cancel(self.made)['code'], 'cancelled')
        cancelled = self.facts(self.made['booking'])
        self.assertEqual((cancelled['state'], cancelled['amount_due_paise'], cancelled['direct_note']), ('cancelled', 0, self.note))

    def test_an_online_booking_s_facts_carry_no_note(self):
        self.document['providers'][0]['payment']['online'] = True
        self.use(self.document)
        self.fill('asha', self.profile_of('asha'))
        self.connect_account('asha')
        facts = self.facts(self.paid(start=self.at('10:00', self.local_day(3)))['booking'])
        self.assertNotIn('direct_note', facts)
        self.assertEqual((facts['payment_method'], facts['payment_state']), ('online', 'captured'))

    def test_the_email_claim_carries_her_frozen_note(self):
        self.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")
        self.db.scalar("SELECT appointment_system.configure_worker_release('" + 'b' * 64 + "');")
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp() WHERE recipient_role='customer' "
                    'AND booking_id=' + literal(self.made['booking']) + ';')
        job = self.db.value('SELECT appointment_system.claim_email_delivery();', role='abs_worker')
        self.assertEqual((job['kind'], job['recipient_role'], job['destination']), ('booking_ack', 'customer', 'visitor@example.test'))
        payload = job['payload']
        self.assertEqual((payload['format'], payload['pack_kind'], payload['booking']['payment_method']), (3, 'booking', 'direct'))
        self.assertEqual(payload['booking']['service_snapshot']['direct_note'], self.note)
        self.assertEqual(payload['booking']['amount_due_paise'], self.promised()['amount_paise'])

    def test_the_team_reads_no_payment_received(self):
        detail = self.detail(self.made)
        self.assertEqual(detail['code'], 'ok')
        self.assertEqual(detail['payment_method'], 'direct')
        self.assertEqual(detail['policy_guidance'], 'no_payment_received')
        lookup = self.staff('studio_booking_lookup', self.made['draft']['request'])
        self.assertEqual((lookup['code'], lookup['payment_method']), ('ok', 'direct'))
        self.assertEqual(lookup['amount_due_paise'], self.promised()['amount_paise'])
        moved = self.move(self.made, '11:00')
        self.assertEqual(moved['code'], 'rescheduled')
        self.assertIsNone(self.booking(self.made['booking'])['hold_expires_at'])
        cancelled = self.cancel(self.made, revision=2)
        self.assertEqual((cancelled['code'], cancelled['policy_guidance']), ('cancelled', 'no_payment_received'))
        for answer in (detail, lookup, moved, cancelled):
            self.assertEqual([value for value in words(answer) if 'refund' in value], [])

    def test_a_contact_correction_stores_the_direct_code(self):
        answer = self.staff('studio_support_change', str(uuid4()), self.made['draft']['request'], 1, 'contact_correction',
                            'Synthetic correction', None, 'corrected@example.test', '+919876543299')
        self.assertEqual(answer['code'], 'contact_corrected', answer)
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(verification_method,action,verified_payment_id)) "
                                       'FROM appointment_system.receipt_recoveries WHERE request_id=' +
                                       literal(self.made['draft']['request']) + ';'),
                         [['staff_confirmed_direct_booking', 'contact_correction', None]])
        row = self.booking(self.made['booking'])
        self.assertEqual((row['email'], row['phone'], row['payment_method']), ('corrected@example.test', '+919876543299', 'direct'))


if __name__ == '__main__':
    import unittest
    unittest.main()
