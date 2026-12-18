"""Removal on time (055) on a real database, owed by P4 K1-K7 and O7 (review (c) 3 and 12), all invented.

Format 3 bookings are paid through the real path, aged, and removed through the real journal (`privacy/engine.py`
over the maintenance login and a ledger in memory); the restored copy is the same database put back to the rows saved
before the removal, then the real restore barrier and the journal's replay. The fixture is `owed_privacy`.
"""
from uuid import uuid4

from tools.checks.sql_target import literal
from . import test_sql_interests_v3 as interests_v3
from . import test_sql_owed_interests as owed_interests
from .owed_privacy import EMAIL, MAINTENANCE, NAME, PHONE, POLICIES, Journal, PrivacyFixture
from .test_sql_owed_phone_code import TABLES as PHONE_CODE_TABLES

# The address and number a contact correction put on her booking (K3's correction copy).
CORRECTED = ('+919800000077', 'corrected@example.test')
# The visitor's columns the erase empties, and the tax facts that stay (K3).
KEPT = ('booking_number', 'receipt_number', 'resource_id', 'service_id', 'starts_at', 'ends_at', 'amount_paise',
        'payment_method', 'language', 'currency', 'state', 'service_snapshot', 'request_id', 'context_id')


class Candidates(PrivacyFixture):
    """K1: what each policy offers, and what holds a record back."""

    def setUp(self):
        super().setUp()
        self.approve()

    def test_a_consultation_is_offered_366_days_after_it_ended_and_not_before(self):
        old = self.ended()
        recent = self.ended(days=300)
        upcoming = self.booking(days=5)
        offered = self.candidates()
        self.assertIn(old, offered)
        self.assertNotIn(recent, offered)
        self.assertNotIn(upcoming, offered)
        # The same answer for the same row, and the hash is the whole row's.
        self.assertEqual(self.candidates()[old], offered[old])
        self.assertEqual(offered[old], self.db.scalar(
            "SELECT encode(sha256(convert_to(to_jsonb(b)::text,'UTF8')),'hex') FROM appointment_system.bookings b WHERE id=" +
            literal(old) + ';'))

    def test_cancelled_and_expired_are_offered_but_a_held_or_payment_review_booking_never(self):
        states = {}
        for state in ('cancelled', 'expired', 'held', 'payment_review'):
            booking = self.ended()
            self.db.sql('ALTER TABLE appointment_system.bookings DISABLE TRIGGER USER;'
                        'UPDATE appointment_system.bookings SET state=' + literal(state) + ',cancelled_at=CASE WHEN ' +
                        literal(state) + "='cancelled' THEN ends_at END WHERE id=" + literal(booking) + ';'
                        'ALTER TABLE appointment_system.bookings ENABLE TRIGGER USER;')
            states[state] = booking
        offered = self.candidates()
        self.assertIn(states['cancelled'], offered)
        self.assertIn(states['expired'], offered)
        self.assertNotIn(states['held'], offered)
        self.assertNotIn(states['payment_review'], offered)

    def test_work_in_flight_holds_the_record_back_and_finished_or_parked_work_does_not(self):
        booking = self.ended()
        self.assertIn(booking, self.candidates())
        job = self.db.scalar('SELECT id FROM appointment_system.delivery_jobs WHERE booking_id=' + literal(booking) +
                             ' ORDER BY id LIMIT 1;')
        message = self.db.scalar('SELECT id FROM appointment_system.message_jobs WHERE booking_id=' + literal(booking) +
                                 ' ORDER BY id LIMIT 1;')
        self.assertIsNotNone(job)
        self.assertIsNotNone(message)
        waits = {
            'a job still to send': ("UPDATE appointment_system.delivery_jobs SET state='retry_wait',next_attempt_at=clock_timestamp() WHERE id=" + literal(job),
                                    "UPDATE appointment_system.delivery_jobs SET state='completed',next_attempt_at=clock_timestamp() WHERE id=" + literal(job)),
            'a job whose lease runs': ("UPDATE appointment_system.delivery_jobs SET lease_token=gen_random_uuid(),"
                                       "lease_expires_at=clock_timestamp()+interval '90 seconds' WHERE id=" + literal(job),
                                       "UPDATE appointment_system.delivery_jobs SET lease_token=NULL,lease_expires_at=NULL WHERE id=" + literal(job)),
            'a pending message': ("UPDATE appointment_system.message_jobs SET state='pending',next_attempt_at=clock_timestamp() WHERE id=" + literal(message),
                                  "UPDATE appointment_system.message_jobs SET state='suppressed' WHERE id=" + literal(message)),
            'an unresolved payment case': (
                'INSERT INTO appointment_system.payment_cases(id,booking_id,event_key,reason) VALUES(gen_random_uuid(),' +
                literal(booking) + ",'synthetic:case','amount_mismatch')",
                "UPDATE appointment_system.payment_cases SET resolved_at=clock_timestamp(),resolution_actor='team',"
                "resolution_note='Synthetic resolution' WHERE booking_id=" + literal(booking)),
        }
        for reason, (hold, release) in waits.items():
            with self.subTest(reason):
                # Arranged directly (the states' own guards are not what this checks).
                self.arrange(hold)
                self.assertNotIn(booking, self.candidates())
                self.arrange(release)
                self.assertIn(booking, self.candidates())
        # What does not hold it back: a job parked for review or failed, an email waiting at 'infinity' for a Meet link
        # that never came, a held message.
        for parked in ("state='needs_review'", "state='failed'", "state='pending',next_attempt_at='infinity'"):
            with self.subTest(parked):
                self.arrange('UPDATE appointment_system.delivery_jobs SET ' + parked + ' WHERE id=' + literal(job))
                self.assertIn(booking, self.candidates())
        self.arrange("UPDATE appointment_system.message_jobs SET state='held' WHERE id=" + literal(message))
        self.assertIn(booking, self.candidates())

    def test_a_sheets_lease_and_an_open_correction_hold_it_back(self):
        booking = self.ended()
        self.db.sql('SET session_replication_role=replica;'
                    'INSERT INTO appointment_system.sheet_current_records(role,record_kind,record_id,booking_id,volume_number,row_number,'
                    "lease,lease_until) VALUES('client','booking'," + literal(booking) + ',' + literal(booking) +
                    ",1,2,gen_random_uuid(),clock_timestamp()+interval '1 minute');SET session_replication_role=origin;")
        self.assertNotIn(booking, self.candidates())
        self.db.sql('UPDATE appointment_system.sheet_current_records SET lease=NULL,lease_until=NULL WHERE booking_id=' + literal(booking) + ';')
        self.assertIn(booking, self.candidates())
        request = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')
        self.db.sql('SET session_replication_role=replica;'
                    'INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,'
                    'previous_revision,revision,expires_at) VALUES(gen_random_uuid(),' + literal(request) +
                    ",'contact_correction','team','Synthetic correction','pay_synthetic',1,2,clock_timestamp()+interval '15 minutes');"
                    'SET session_replication_role=origin;')
        self.assertNotIn(booking, self.candidates())
        self.db.sql("UPDATE appointment_system.receipt_recoveries SET expires_at=clock_timestamp()-interval '1 second' WHERE request_id=" +
                    literal(request) + ';')
        self.assertIn(booking, self.candidates())

    def test_the_inspection_is_maintenance_only_and_checks_its_arguments(self):
        for role in ('appointment_system_web', 'abs_worker'):
            self.failed("SELECT appointment_system.control_privacy_candidates('consultation-record-v1',1);", 'permission denied', role)
        for arguments in ("NULL,1", "'consultation-record-v1',0", "'consultation-record-v1',101", "'consultation-record-v1',NULL"):
            self.failed('SELECT appointment_system.control_privacy_candidates(' + arguments + ');', 'invalid retention inspection', MAINTENANCE)
        self.failed("SELECT appointment_system.control_privacy_candidates('nothing-v1',1);", 'unknown retention policy', MAINTENANCE)


class Erase(PrivacyFixture):
    """K3, K4, K5 and review (c) 12: what the removal empties, what it keeps, and the guard after it."""

    def setUp(self):
        super().setUp()
        # Her phone codes are seeded below; codes of the same number left by another module are no part of this booking.
        clear = 'TRUNCATE ' + ','.join('appointment_system.' + table for table in PHONE_CODE_TABLES) + ';'
        self.db.sql(clear)
        self.addCleanup(self.db.sql, clear)
        self.approve()

    def history_row(self, booking):
        """A layout-4 history row for the booking's client sheet job: 35 cells and their checksum last (36, a stored width);
        her name, phone and email in three of the cells the erase blanks."""
        job = self.db.scalar("SELECT id FROM appointment_system.delivery_jobs WHERE kind='sheet_booking' AND recipient_role='client_sheet' "
                             'AND booking_id=' + literal(booking) + ';')
        cells = ['cell-' + str(number) for number in range(35)]
        cells[8:11] = [NAME, PHONE, EMAIL]
        values = cells + [self.db.scalar('SELECT appointment_system.privacy_row_checksum(' + literal(cells + ['']) + '::jsonb);')]
        self.arrange("UPDATE appointment_system.delivery_jobs SET state='completed',attempts=1 WHERE id=" + literal(job) + ';'
                     "INSERT INTO appointment_system.sheet_rows(role,job_id,row_number,values_json) VALUES('client'," + literal(job) +
                     ',7,' + literal(values) + '::jsonb)')
        return job, values

    def current_record(self, booking):
        self.arrange('INSERT INTO appointment_system.sheet_current_records(role,record_kind,record_id,booking_id,volume_number,row_number,'
                     "sequence,snapshot,approved_digest,attention,failures,last_error_code) VALUES('agency','booking'," + literal(booking) +
                     ',' + literal(booking) + ",1,9,4,'{\"name\":\"" + NAME + "\"}'," + literal('b' * 64) + ",true,3,'sheet_rejected')")

    def correction(self, booking):
        """A finished contact correction of her booking (its window over): the address and number before and after."""
        self.arrange('INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,'
                     'previous_revision,revision,previous_email,previous_phone,new_email,new_phone,expires_at) VALUES(gen_random_uuid(),'
                     '(SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + "),'contact_correction','team',"
                     "'Synthetic correction','pay_synthetic',1,2," + literal(CORRECTED[1]) + ',' + literal(PHONE) + ',' + literal(EMAIL) +
                     ',' + literal(CORRECTED[0]) + ",clock_timestamp()-interval '1 second')")

    def phone_codes(self, booking):
        """Her ended phone code on the booking's own context: the challenge, its action, and the grant her booking used."""
        challenge = str(uuid4())
        self.arrange('INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,language,code_digest,'
                     'digest_key_id,expires_at,verified_at,grant_digest,turnstile_at) SELECT ' + literal(challenge) + ',context_id,' +
                     literal(PHONE) + ",repeat('a',64),'en',repeat('b',64),'k1',clock_timestamp()-interval '1 hour',"
                     "clock_timestamp()-interval '2 hours',repeat('c',64),clock_timestamp()-interval '2 hours' FROM appointment_system.bookings "
                     'WHERE id=' + literal(booking) + ';'
                     'INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,phone_digest,'
                     "sent,result) SELECT gen_random_uuid(),context_id," + literal(challenge) + ",'start',repeat('d',64),repeat('a',64),true,"
                     "'{\"code\":\"ok\"}'::jsonb FROM appointment_system.bookings WHERE id=" + literal(booking) + ';'
                     'INSERT INTO appointment_system.phone_code_grants(digest,context_id,challenge_id,phone,expires_at,consumed_request,'
                     "consumed_at) SELECT repeat('c',64),context_id," + literal(challenge) + ',' + literal(PHONE) +
                     ",clock_timestamp()-interval '1 hour',request_id,clock_timestamp()-interval '2 hours' FROM appointment_system.bookings "
                     'WHERE id=' + literal(booking))

    def copies(self, booking, job):
        """Every copy of the booking the erase writes, row by row."""
        def rows(table, where):
            return self.db.value('SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),\'[]\') FROM appointment_system.' +
                                 table + ' t WHERE ' + where + ';')
        mine = 'booking_id=' + literal(booking)
        request = '(SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ')'
        context = '(SELECT context_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ')'
        return {'booking': self.booking_row(booking), 'delivery_jobs': rows('delivery_jobs', mine),
                'message_jobs': rows('message_jobs', mine), 'sheet_rows': rows('sheet_rows', 'job_id=' + literal(job)),
                'sheet_current_records': rows('sheet_current_records', mine), 'accepted_payments': rows('accepted_payments', mine),
                'receipt_recoveries': rows('receipt_recoveries', 'request_id=' + request),
                **{table: rows(table, 'context_id=' + context) for table in PHONE_CODE_TABLES}}

    def test_the_erase_empties_every_personal_copy_and_keeps_the_tax_facts(self):
        booking = self.ended()
        job, values = self.history_row(booking)
        self.current_record(booking)
        self.correction(booking)
        self.phone_codes(booking)
        before = self.booking_row(booking)
        self.assertEqual(set(self.hits(NAME, PHONE, EMAIL, *CORRECTED)),
                         {'bookings', 'message_jobs', 'sheet_current_records', 'sheet_rows', 'receipt_recoveries',
                          'phone_code_challenges', 'phone_code_grants'})
        engine = self.retention()
        operation = str(uuid4())
        engine.record_intent(operation, 'consultation-record-v1', booking, self.candidates()[booking])
        self.assertEqual(engine.apply(operation), {'recorded': True, 'erased': True, 'outcome_recorded': True})

        after = self.booking_row(booking)
        self.assertEqual((after['full_name'], after['email'], after['phone'], after['preparation']), ('', None, '', {}))
        self.assertIsNotNone(after['personal_erased_at'])
        self.assertEqual({key: after[key] for key in KEPT}, {key: before[key] for key in KEPT})
        self.assertEqual(self.db.value('SELECT jsonb_agg(to_jsonb(p)) FROM appointment_system.accepted_payments p WHERE booking_id=' +
                                       literal(booking) + ';')[0]['booking_id'], booking)
        self.assertEqual(self.hits(NAME, PHONE, EMAIL, *CORRECTED), {})
        # The correction keeps its record, its addresses and numbers gone; her ended phone code is gone with its grant.
        self.assertEqual([[row[key] for key in ('previous_email', 'previous_phone', 'new_email', 'new_phone', 'reason')]
                          for row in self.copies(booking, job)['receipt_recoveries']], [[None, None, None, None, 'Synthetic correction']])
        self.assertEqual([self.copies(booking, job)[table] for table in PHONE_CODE_TABLES], [[], [], []])
        # Every message row stopped for good, its frozen words, values and address gone.
        messages = self.db.value("SELECT jsonb_agg(jsonb_build_object('state',state,'lease',lease_token,'snapshot',snapshot,"
                                 "'values',values_ciphertext,'digest',destination_digest)) FROM appointment_system.message_jobs "
                                 'WHERE booking_id=' + literal(booking) + ';')
        self.assertTrue(messages)
        for message in messages:
            self.assertEqual((message['snapshot'], message['values'], message['digest'], message['lease']), (None, None, None, None))
            self.assertIn(message['state'], ('suppressed', 'sent', 'delivered', 'failed', 'not_sent', 'delivery_unknown', 'read'))
        # The history row blanked at the visitor's cells, its checksum made again, the old digest kept; its job re-opened.
        row = self.db.value('SELECT to_jsonb(r) FROM appointment_system.sheet_rows r WHERE job_id=' + literal(job) + ';')
        blanked = [('' if position in (8, 9, 10, 14, 15, 16, 17) else cell) for position, cell in enumerate(values[:-1])]
        self.assertEqual(row['values_json'][:-1], blanked)
        self.assertEqual(row['values_json'][-1], self.db.scalar(
            'SELECT appointment_system.privacy_row_checksum(' + literal(row['values_json']) + '::jsonb);'))
        self.assertEqual(row['erased_from'], self.db.scalar('SELECT appointment_system.privacy_values_digest(' + literal(values) + '::jsonb);'))
        self.assertEqual(row['row_number'], 7)
        self.assertEqual(self.db.value('SELECT jsonb_build_array(state,attempts) FROM appointment_system.delivery_jobs WHERE id=' +
                                       literal(job) + ';'), ['pending', 0])
        # The current record: nothing frozen, written again at its place, its attention cleared (review (c) 12).
        record = self.db.value("SELECT to_jsonb(r) FROM appointment_system.sheet_current_records r WHERE role='agency' AND booking_id=" +
                               literal(booking) + ';')
        self.assertEqual((record['snapshot'], record['approved_digest'], record['sequence'], record['row_number']), (None, None, 5, 9))
        self.assertEqual((record['attention'], record['failures'], record['last_error_code']), (False, 0, None))
        # A second apply of the same removal erases again and changes nothing: every copy is as the first left it.
        first = self.copies(booking, job)
        self.assertEqual(first['booking'], after)
        again = engine.apply(operation)
        self.assertEqual(self.copies(booking, job), first)
        self.assertEqual(self.hits(NAME, PHONE, EMAIL, *CORRECTED), {})
        self.assertEqual(again, {'recorded': True, 'erased': True, 'outcome_recorded': True})

    def test_the_guard_refuses_a_refill_and_an_erase_without_its_recorded_removal(self):
        erased, live = self.ended(), self.ended()
        self.erase(erased)
        for change in ("full_name='Back Again'", "phone='+919800000099'", "email='back@example.test'",
                       "preparation='{\"note\":\"x\"}'", 'personal_erased_at=NULL'):
            with self.subTest(change):
                self.failed('UPDATE appointment_system.bookings SET ' + change + ' WHERE id=' + literal(erased) + ';',
                            'erased personal details cannot be restored')
        # A live booking: no erase without the intent, not even through the erase itself; the blank name only once erased.
        self.failed('UPDATE appointment_system.bookings SET personal_erased_at=clock_timestamp() WHERE id=' + literal(live) + ';',
                    'recorded removal required')
        self.failed('SELECT appointment_system.privacy_erase_consultation(' + literal(live) + ');', 'recorded removal required')
        self.failed("UPDATE appointment_system.bookings SET full_name='' WHERE id=" + literal(live) + ';', 'bookings_full_name_check')
        self.assertEqual(self.db.scalar('SELECT appointment_system.privacy_erasing(' + literal(live) + ",'consultation_record');"), 'f')
        self.assertEqual(self.booking_row(live)['full_name'], NAME)
        # The erase functions are the owner's alone.
        for role in ('appointment_system_web', 'abs_worker', MAINTENANCE):
            self.failed('SELECT appointment_system.privacy_erase_consultation(' + literal(live) + ');', 'permission denied', role)

    def test_a_changed_record_is_cancelled_under_its_locks_and_offered_again(self):
        booking = self.ended()
        engine = self.retention()
        operation = str(uuid4())
        engine.record_intent(operation, 'consultation-record-v1', booking, self.candidates()[booking])
        self.arrange("UPDATE appointment_system.bookings SET language='en' WHERE id=" + literal(booking))
        self.assertFalse(engine.apply(operation)['erased'])
        self.assertEqual(self.db.value('SELECT jsonb_build_array(outcome,reason) FROM appointment_system.control_privacy_completions '
                                       'WHERE intent_id=' + literal(operation) + ';'), ['cancelled', 'eligibility_changed'])
        self.assertEqual(self.booking_row(booking)['full_name'], NAME)
        self.assertIn(booking, self.candidates())
        self.assertTrue(self.erase(booking)['erased'])


class Replay(PrivacyFixture):
    """K2 and K5: a restored copy older than the removal is erased again by the journal's replay, and searched."""

    def setUp(self):
        super().setUp()
        self.approve()

    def older_copy(self, booking, rows):
        """The database put back to the rows saved before the removal: what a restore of an older backup holds."""
        self.arrange('UPDATE appointment_system.bookings b SET full_name=o.full_name,email=o.email,phone=o.phone,'
                     'preparation=o.preparation,personal_erased_at=NULL,ends_at=o.ends_at,starts_at=o.starts_at FROM '
                     'jsonb_populate_record(NULL::appointment_system.bookings,' + literal(rows['booking']) + '::jsonb) o WHERE b.id=o.id;'
                     'DELETE FROM appointment_system.message_jobs WHERE booking_id=' + literal(booking) + ';'
                     'INSERT INTO appointment_system.message_jobs SELECT * FROM jsonb_populate_recordset(NULL::appointment_system.message_jobs,' +
                     literal(rows['messages']) + '::jsonb)')
        # The copy predates the intent: only the journal outside the database still holds it.
        self.db.sql('TRUNCATE appointment_system.control_privacy_intents CASCADE;')

    def saved(self, booking):
        return {'booking': self.booking_row(booking),
                'messages': self.db.value('SELECT jsonb_agg(to_jsonb(m)) FROM appointment_system.message_jobs m WHERE booking_id=' +
                                          literal(booking) + ';')}

    def test_the_replay_erases_the_restored_copy_again_and_nothing_is_left_anywhere(self):
        booking = self.ended()
        rows = self.saved(booking)
        self.assertTrue(self.erase(booking)['erased'])
        self.assertEqual(self.hits(NAME, PHONE, EMAIL), {})
        self.older_copy(booking, rows)
        self.assertEqual(set(self.hits(NAME, PHONE, EMAIL)), {'bookings', 'message_jobs'})
        operation, generation = self.restore()
        proof = self.retention().replay(operation, generation)
        self.assertEqual(proof['sequence'], 2)
        self.assertEqual(self.hits(NAME, PHONE, EMAIL), {})
        self.assertEqual(self.booking_row(booking)['full_name'], '')

    def test_a_restored_booking_newer_than_the_intent_asks_for_a_review_instead(self):
        booking = self.ended()
        rows = self.saved(booking)
        self.assertTrue(self.erase(booking)['erased'])
        # In the restored copy the consultation was moved to a later date, after the removal's own cut-off.
        rows['booking']['ends_at'] = self.db.scalar("SELECT to_jsonb(clock_timestamp()-interval '10 days')#>>'{}';")
        rows['booking']['starts_at'] = self.db.scalar("SELECT to_jsonb(clock_timestamp()-interval '10 days 1 hour')#>>'{}';")
        self.older_copy(booking, rows)
        operation, generation = self.restore()
        with self.assertRaisesRegex(Exception, 'newer booking activity requires privacy review'):
            self.retention().replay(operation, generation)
        self.assertEqual(self.booking_row(booking)['full_name'], NAME)


class Requests(PrivacyFixture):
    """Review (c) 3: removal on request, recorded once, erased at the next pass (`erasure-request-v1`, 0 days)."""

    def request(self, subject, identifier, reason='Synthetic visitor request', role='postgres'):
        return self.db.value('SELECT appointment_system.request_personal_erasure(' + literal(subject) + ',' + literal(identifier) + ',' +
                             literal(reason) + ');', role=role)

    def test_the_five_answers_and_the_refusals(self):
        ended = self.ended(days=10)
        upcoming = self.booking()
        self.assertEqual(self.request('booking', upcoming), {'code': 'booking_still_open'})
        self.assertEqual(self.request('booking', str(uuid4())), {'code': 'record_unknown'})
        self.assertEqual(self.request('interest', str(uuid4())), {'code': 'record_unknown'})
        self.assertEqual(self.request('booking', ended), {'code': 'recorded', 'subject': 'booking', 'id': ended})
        self.assertEqual(self.request('booking', ended, 'Asked a second time'), {'code': 'already_recorded'})
        self.assertEqual(self.db.value('SELECT jsonb_agg(jsonb_build_array(subject,target_id,reason,recorded_by)) FROM '
                                       'appointment_system.privacy_erasure_requests;'),
                         [['booking', ended, 'Synthetic visitor request', 'postgres']])
        for arguments in ("'person'," + literal(ended) + ",'Valid reason'", "'booking',NULL,'Valid reason'", "'booking'," + literal(ended) + ",'no'",
                          "'booking'," + literal(ended) + ',' + literal('x' * 181), "'booking'," + literal(ended) + ",E'Two\\nlines'",
                          "'booking'," + literal(ended) + ',NULL'):
            with self.subTest(arguments):
                self.failed('SELECT appointment_system.request_personal_erasure(' + arguments + ');', 'invalid removal request')
        for role in ('appointment_system_web', 'abs_worker', MAINTENANCE):
            self.failed('SELECT appointment_system.request_personal_erasure(' + "'booking'," + literal(upcoming) + ",'Valid reason');",
                        'permission denied', role)
        # Insert-only.
        self.failed("UPDATE appointment_system.privacy_erasure_requests SET reason='Changed reason';", 'ERROR')
        self.failed('DELETE FROM appointment_system.privacy_erasure_requests;', 'ERROR')

    def test_a_request_is_erased_at_once_by_its_own_policy_and_then_answers_already_erased(self):
        booking = self.ended(days=10)
        self.assertNotIn(booking, self.candidates())
        self.request('booking', booking)
        self.approve('erasure-request-v1')
        self.assertIn(booking, self.candidates('erasure-request-v1'))
        self.assertTrue(self.erase(booking, 'erasure-request-v1')['erased'])
        self.assertEqual(self.hits(NAME, PHONE, EMAIL), {})
        self.assertEqual(self.candidates('erasure-request-v1'), {})
        other = self.ended(days=10, name='Second Visitor', phone='+919812345671', email='second.visitor@example.test')
        self.assertEqual(self.request('booking', booking, 'Asked again later'), {'code': 'already_recorded'})
        self.db.sql('ALTER TABLE appointment_system.privacy_erasure_requests DISABLE TRIGGER USER;'
                    'DELETE FROM appointment_system.privacy_erasure_requests;'
                    'ALTER TABLE appointment_system.privacy_erasure_requests ENABLE TRIGGER USER;')
        self.assertEqual(self.request('booking', booking), {'code': 'already_erased'})
        self.assertEqual(self.booking_row(other)['full_name'], 'Second Visitor')

    def test_the_replay_after_a_restore_that_predates_the_request_still_erases(self):
        booking = self.ended(days=10)
        saved = self.booking_row(booking)
        self.request('booking', booking)
        self.approve('erasure-request-v1')
        self.assertTrue(self.erase(booking, 'erasure-request-v1')['erased'])
        # The restored copy has neither the request nor the removal.
        self.arrange('UPDATE appointment_system.bookings b SET full_name=o.full_name,email=o.email,phone=o.phone,preparation=o.preparation,'
                     'personal_erased_at=NULL FROM jsonb_populate_record(NULL::appointment_system.bookings,' + literal(saved) +
                     '::jsonb) o WHERE b.id=o.id;DELETE FROM appointment_system.privacy_erasure_requests')
        self.db.sql('TRUNCATE appointment_system.control_privacy_intents CASCADE;')
        operation, generation = self.restore()
        self.retention().replay(operation, generation)
        self.assertEqual(self.booking_row(booking)['full_name'], '')
        self.assertEqual(self.hits(NAME, PHONE, EMAIL), {})


class Passes(PrivacyFixture):
    """K6, K7 and review (c) 11: what is due, the approvals, the state, and one whole pass."""

    def test_privacy_due_is_maintenance_only_and_names_the_earliest_time_of_each_new_policy(self):
        old = self.ended(days=400)
        self.ended(days=100)
        due = self.db.value('SELECT appointment_system.privacy_due();', role=MAINTENANCE)
        self.assertEqual(set(due), set(POLICIES))
        self.assertTrue(all(entry['approved'] is False for entry in due.values()))
        expected = self.db.scalar("SELECT to_jsonb(ends_at+interval '366 days')#>>'{}' FROM appointment_system.bookings WHERE id=" +
                                  literal(old) + ';')
        self.assertEqual(self.db.scalar("SELECT (" + literal(due['consultation-record-v1']['due_at']) + "::timestamptz=" +
                                        literal(expected) + '::timestamptz);'), 't')
        self.assertIsNone(due['erasure-request-v1']['due_at'])
        self.approve('consultation-record-v1')
        self.assertTrue(self.db.value('SELECT appointment_system.privacy_due();', role=MAINTENANCE)['consultation-record-v1']['approved'])
        for role in ('appointment_system_web', 'abs_worker'):
            self.failed('SELECT appointment_system.privacy_due();', 'permission denied', role)

    def test_the_approval_is_owner_only_insert_only_and_idempotent_and_the_state_lists_every_policy(self):
        first = self.db.value("SELECT appointment_system.configure_privacy_approval('message-traces-v1','D-84 and the privacy notice');")
        again = self.db.value("SELECT appointment_system.configure_privacy_approval('message-traces-v1','Another reference');")
        self.assertEqual(first, again)
        self.assertEqual(first['approved_by'], 'D-84 and the privacy notice')
        for arguments, message in (("'nothing-v1','Valid reference'", 'unknown retention policy'),
                                   ("NULL,'Valid reference'", 'unknown retention policy'),
                                   ("'change-record-v1','no'", 'approval reference required'),
                                   ("'change-record-v1'," + literal('x' * 181), 'approval reference required'),
                                   ("'change-record-v1',E'Two\\nlines'", 'approval reference required'),
                                   ("'change-record-v1',NULL", 'approval reference required')):
            with self.subTest(arguments):
                self.failed('SELECT appointment_system.configure_privacy_approval(' + arguments + ');', message)
        for role in ('appointment_system_web', 'abs_worker', MAINTENANCE):
            self.failed("SELECT appointment_system.configure_privacy_approval('change-record-v1','Valid reference');",
                        'permission denied', role)
            self.failed('SELECT appointment_system.privacy_policy_state();',
                        'permission denied', role)
        state = {entry['policy_id']: entry for entry in self.db.value('SELECT appointment_system.privacy_policy_state();')}
        self.assertTrue(set(POLICIES) <= set(state))
        self.assertEqual({policy: state[policy]['minimum_days'] for policy in POLICIES},
                         {policy: 0 if policy == 'erasure-request-v1' else 366 for policy in POLICIES})
        self.assertEqual(state['message-traces-v1']['approved_by'], 'D-84 and the privacy notice')
        self.assertIsNone(state['change-record-v1']['approved_by'])

    def test_no_removal_is_due_work(self):
        self.ended()
        self.approve()
        definition = self.db.scalar("SELECT pg_get_viewdef('appointment_system.recovery_due_work'::regclass);")
        self.assertNotIn('privacy', definition)
        lanes = set(self.db.value("SELECT coalesce(jsonb_agg(DISTINCT lane),'[]'::jsonb) FROM appointment_system.recovery_due_work;"))
        self.assertFalse({lane for lane in lanes if 'privacy' in lane or 'retention' in lane})
        self.assertIn('consultation-record-v1', self.db.value('SELECT appointment_system.privacy_due();', role=MAINTENANCE))

    def test_one_pass_takes_requests_first_and_erases_what_is_due_once(self):
        from appointment_system.privacy.runner import POLICIES as ORDER, run_once
        self.assertEqual(ORDER, ('erasure-request-v1', 'consultation-record-v1', 'course-interest-v1', 'message-traces-v1',
                                 'change-record-v1'))
        old = self.ended()
        asked = self.ended(days=10, name='Second Visitor', phone='+919812345671', email='second.visitor@example.test')
        kept = self.ended(days=100, name='Third Visitor', phone='+919812345672', email='third.visitor@example.test')
        self.db.value("SELECT appointment_system.request_personal_erasure('booking'," + literal(asked) + ",'Synthetic visitor request');")
        self.approve('erasure-request-v1', 'consultation-record-v1')
        summary = run_once(self.retention())
        self.assertEqual(list(summary), list(ORDER))
        self.assertEqual(summary['erasure-request-v1'], {'erased': 1, 'cancelled': 0, 'skipped': 0})
        self.assertEqual(summary['consultation-record-v1'], {'erased': 1, 'cancelled': 0, 'skipped': 0})
        for policy in ('course-interest-v1', 'message-traces-v1', 'change-record-v1'):
            self.assertEqual(summary[policy], {'erased': 0, 'cancelled': 0, 'skipped': 1})
        self.assertEqual((self.booking_row(old)['full_name'], self.booking_row(asked)['full_name'],
                          self.booking_row(kept)['full_name']), ('', '', 'Third Visitor'))
        # The intents were written to the journal in the pass's order: the request's first.
        intents = self.db.value('SELECT jsonb_agg(policy_id ORDER BY created_at) FROM appointment_system.control_privacy_intents;')
        self.assertEqual(intents, ['erasure-request-v1', 'consultation-record-v1'])
        again = run_once(self.retention())
        self.assertEqual(again['consultation-record-v1']['erased'] + again['erasure-request-v1']['erased'], 0)


class InterestRemoval(Journal, owed_interests.InterestFixture):
    """K1, K3 and review (c) 1 for a format 3 course interest (`course-interest-v1`)."""

    def setUp(self):
        super().setUp()
        # Row VP-8: the search after a removal is over the whole schema, and the phone code tests' visitor has this
        # interest's phone, so their codes left by an earlier module are cleared first (they are no part of an interest).
        clear = 'TRUNCATE ' + ','.join('appointment_system.' + table for table in PHONE_CODE_TABLES) + ';'
        self.db.sql(clear)
        self.addCleanup(self.db.sql, clear)
        self.everything()
        self.approve('course-interest-v1')

    def aged(self, days=400, **values):
        request = self.request(interests_v3.interest(**values))
        self.received(request)
        identifier = request['id']
        self.arrange("UPDATE appointment_system.enquiries SET created_at=created_at-interval '" + str(days) + " days' WHERE request_id=" +
                     literal(identifier) + ';'
                     "UPDATE appointment_system.enquiry_delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE request_id=" +
                     literal(identifier) + " AND state IN ('pending','processing','retry_wait','delivery_unknown');"
                     "UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL WHERE request_id=" +
                     literal(identifier) + " AND state IN ('pending','held','processing')")
        return identifier

    def test_an_interest_is_offered_366_days_after_it_came_and_erased_to_its_bare_keys(self):
        old = self.aged()
        recent = self.aged(days=300, name='Recent Visitor', phone='+919876543213', email='recent@example.test',
                            note='Mornings suit me.')
        offered = self.candidates('course-interest-v1')
        self.assertIn(old, offered)
        self.assertNotIn(recent, offered)
        # A message still to send holds it back.
        message = self.db.scalar('SELECT id FROM appointment_system.message_jobs WHERE request_id=' + literal(old) +
                                 " AND state='suppressed' ORDER BY id LIMIT 1;")
        self.assertTrue(message)
        self.arrange("UPDATE appointment_system.message_jobs SET state='pending',next_attempt_at=clock_timestamp() WHERE id=" + literal(message))
        self.assertNotIn(old, self.candidates('course-interest-v1'))
        self.arrange("UPDATE appointment_system.message_jobs SET state='suppressed' WHERE id=" + literal(message))

        job = self.db.scalar("SELECT id FROM appointment_system.enquiry_delivery_jobs WHERE kind='client_sheet' AND request_id=" + literal(old) + ';')
        # Her Sheet row (K3): her phone, email and words in three of the cells the erase blanks.
        cells = ['cell-' + str(number) for number in range(15)]
        cells[5], cells[6], cells[8] = interests_v3.PHONE, interests_v3.EMAIL, 'Evenings suit me.'
        self.arrange('INSERT INTO appointment_system.enquiry_sheet_rows(role,job_id,row_number,values_json) VALUES(' +
                     "'client'," + literal(job) + ',5,' + literal(cells) + '::jsonb)')
        self.assertIn('enquiry_sheet_rows', self.hits(interests_v3.PHONE, interests_v3.EMAIL, 'Evenings suit me.'))
        before = self.row({'id': old})
        self.assertTrue(self.erase(old, 'course-interest-v1')['erased'])
        after = self.row({'id': old})
        self.assertIsNotNone(after['personal_erased_at'])
        self.assertEqual(set(after['payload']), set(before['payload']))
        for key, value in after['payload'].items():
            expected = '' if key in ('name', 'phone', 'email', 'note', 'message', 'dob', 'location') else before['payload'][key]
            self.assertEqual(value, expected, key)
        self.assertEqual(self.hits(interests_v3.PHONE, interests_v3.EMAIL, 'Evenings suit me.'),
                         {})
        self.assertEqual(self.db.value("SELECT jsonb_agg(DISTINCT jsonb_build_array(destination,message_ciphertext)) FROM "
                                       'appointment_system.enquiry_delivery_jobs WHERE request_id=' + literal(old) + ';'), [[None, None]])
        row = self.db.value('SELECT to_jsonb(r) FROM appointment_system.enquiry_sheet_rows r WHERE job_id=' + literal(job) + ';')
        self.assertEqual(row['values_json'], [('' if position in (4, 5, 6, 8, 13, 14) else cell) for position, cell in enumerate(cells)])
        self.assertEqual(row['erased_from'], self.db.scalar('SELECT appointment_system.privacy_values_digest(' + literal(cells) + '::jsonb);'))
        # Review (c) 1: the re-opened history job reaches the writer (053's deadline and "already has its row" rules skipped).
        self.assertEqual(self.db.value('SELECT jsonb_build_array(state,attempts) FROM appointment_system.enquiry_delivery_jobs WHERE id=' +
                                       literal(job) + ';'), ['pending', 0])
        self.arrange("UPDATE appointment_system.enquiry_delivery_jobs SET deadline_at=clock_timestamp()-interval '1 day' WHERE id=" + literal(job))
        claimed = self.db.value("SELECT appointment_system.entry_claim_enquiry_delivery('google');")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.get('job_id', claimed.get('id')), job)
        # The recent one untouched.
        self.assertEqual(self.row({'id': recent})['payload']['name'], 'Recent Visitor')

    def test_the_interest_protections_let_only_the_recorded_removal_through(self):
        """K4: `protect_enquiry_identity` and `protect_enquiry_delivery`, their exception and their unchanged refusals."""
        old = self.aged()
        where = ' WHERE request_id=' + literal(old) + ';'
        self.failed('UPDATE appointment_system.enquiries SET payload=appointment_system.privacy_blank_interest(payload)' + where,
                    'Enquiry identity is immutable')
        self.failed("UPDATE appointment_system.enquiries SET payload=payload||'{\"name\":\"Someone Else\"}'::jsonb" + where,
                    'Enquiry identity is immutable')
        sealed = self.db.scalar('SELECT id FROM appointment_system.enquiry_delivery_jobs WHERE request_id=' +
                                literal(old) + ' ORDER BY id LIMIT 1;')
        self.assertTrue(sealed)
        # An address and a sealed message as a job waiting to send holds them (arranged: this fixture's jobs were settled).
        self.arrange("UPDATE appointment_system.enquiry_delivery_jobs SET destination='teacher@example.test',message_ciphertext=" +
                     literal('c' * 120) + ' WHERE id=' + literal(sealed))
        self.failed('UPDATE appointment_system.enquiry_delivery_jobs SET destination=NULL,message_ciphertext=NULL WHERE id=' + literal(sealed) + ';',
                    'Enquiry delivery identity is immutable')
        self.assertTrue(self.erase(old, 'course-interest-v1')['erased'])
        self.assertEqual(self.db.value('SELECT jsonb_build_array(destination,message_ciphertext) FROM appointment_system.enquiry_delivery_jobs '
                                       'WHERE id=' + literal(sealed) + ';'), [None, None])
        # A refill after the removal is still refused (the identity protection answers before the erased guard).
        self.failed("UPDATE appointment_system.enquiries SET payload=payload||'{\"name\":\"Someone Else\"}'::jsonb" + where,
                    'Enquiry identity is immutable')
