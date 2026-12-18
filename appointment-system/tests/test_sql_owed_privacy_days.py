"""Removal on time by whole UTC days, and the protections the removal passes, on a real database (chunk 03, lane T2).

Owed by P4 K1 and K2 (the change record's and the message traces' day buckets and their hash), K4 (the re-made
`protect_email_snapshot`: its one exception and its unchanged refusal) and review (c) 2, 9, 10 and 14: a contact
correction with no `expires_at` goes at 12 months, the email code's rows and Resend's processed `provider_inbox` rows go
with the traces, a booking's removal takes its context's ended email-code rows, and `staff_reviews`,
`staff_calendar_actions` and `company_sheet_reviews` are part of the change record. All through the real journal; all
invented. The fixture is `owed_privacy`.
"""
from uuid import uuid4

from tools.checks.sql_target import literal
from .owed_privacy import EMAIL, PrivacyFixture

OLD = "date_trunc('day',clock_timestamp()-interval '400 days')+interval '12 hours'"


class Days(PrivacyFixture):
    def setUp(self):
        super().setUp()
        self.approve('change-record-v1', 'message-traces-v1', 'consultation-record-v1')
        tables = ('staff_reviews', 'staff_calendar_actions', 'company_sheet_reviews', 'provider_inbox',
                  'booking_verification_grants', 'booking_verification_challenges')
        self.addCleanup(self.arrange, ';'.join('DELETE FROM appointment_system.' + table for table in tables) +
                        ";DELETE FROM appointment_system.receipt_recoveries WHERE reason LIKE 'Synthetic%'")

    def target(self, kind, when):
        return self.db.scalar('SELECT appointment_system.privacy_day_target(' + literal(kind) + ',((' + when + ") AT TIME ZONE 'UTC')::date);")

    def review(self, when, note='Synthetic review note'):
        identifier = str(uuid4())
        self.arrange('INSERT INTO appointment_system.staff_reviews(operation_id,item_key,revision,actor,note,created_at,action) VALUES(' +
                     literal(identifier) + ",'payment:" + str(uuid4()) + "',1,'team'," + literal(note) + ',' + when + ",'note')")
        return identifier

    def count(self, table, where='true'):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.' + table + ' WHERE ' + where + ';'))

    def test_the_change_record_goes_a_whole_old_day_at_a_time(self):
        first = self.review(OLD)
        self.review(OLD + "+interval '1 hour'")
        self.arrange('INSERT INTO appointment_system.staff_calendar_actions(operation_id,claim_id,action,actor,reason,starts_at,ends_at,created_at) '
                     "VALUES(gen_random_uuid(),gen_random_uuid(),'close','team','Synthetic closure'," + OLD + ',' + OLD + "+interval '1 hour'," + OLD + ')')
        earlier = OLD + "-interval '1 day'"
        self.arrange('INSERT INTO appointment_system.company_sheet_reviews(operation_id,role,record_kind,record_id,sequence,actor,reason,created_at) '
                     "VALUES(gen_random_uuid(),'client','booking',gen_random_uuid(),1,'team','Synthetic sheet review'," + earlier + ')')
        recent = self.review("clock_timestamp()-interval '10 days'")
        # (c) 2: a contact correction with no end goes with its day; one still open that day stays.
        request = str(uuid4())
        for ends in ('NULL', "clock_timestamp()+interval '15 minutes'"):
            self.arrange('INSERT INTO appointment_system.receipt_recoveries(operation_id,request_id,action,actor,reason,verified_payment_id,'
                         'previous_revision,revision,previous_phone,created_at,expires_at) VALUES(gen_random_uuid(),' + literal(request) +
                         ",'contact_correction','team','Synthetic correction','pay_synthetic',1,2,'+919812345670'," + OLD + ',' + ends + ')')

        day, before = self.target('change-record', OLD), self.target('change-record', earlier)
        offered = self.candidates('change-record-v1')
        self.assertIn(day, offered)
        self.assertIn(before, offered)
        self.assertNotIn(self.target('change-record', "clock_timestamp()-interval '10 days'"), offered)
        # The day's hash covers every row of it: any change cancels the removal, which is offered again with a new hash.
        engine = self.retention()
        operation = str(uuid4())
        engine.record_intent(operation, 'change-record-v1', day, offered[day])
        self.arrange("UPDATE appointment_system.staff_reviews SET note='Synthetic review note, changed' WHERE operation_id=" + literal(first))
        self.assertFalse(engine.apply(operation)['erased'])
        self.assertEqual(self.count('staff_reviews', "note LIKE 'Synthetic%'"), 3)
        changed = self.candidates('change-record-v1')[day]
        self.assertNotEqual(changed, offered[day])

        self.assertTrue(self.erase(day, 'change-record-v1')['erased'])
        self.assertEqual(self.count('staff_reviews'), 1)
        self.assertEqual(self.db.scalar('SELECT operation_id FROM appointment_system.staff_reviews;'), recent)
        self.assertEqual(self.count('staff_calendar_actions'), 0)
        self.assertEqual(self.count('company_sheet_reviews'), 1)
        self.assertEqual(self.count('receipt_recoveries', 'request_id=' + literal(request)), 1)
        self.assertEqual(self.count('receipt_recoveries', 'request_id=' + literal(request) + ' AND expires_at IS NULL'), 0)
        self.assertNotIn(day, self.candidates('change-record-v1'))
        self.assertTrue(self.erase(before, 'change-record-v1')['erased'])
        self.assertEqual(self.count('company_sheet_reviews'), 0)

    def inbox(self, provider, account, processed):
        self.arrange('INSERT INTO appointment_system.provider_inbox(provider,account_id,environment,event_id,body_hash,payload,received_at,'
                     'processed_at) VALUES(' + literal(provider) + ',' + literal(account) + ",'test'," + literal('evt_' + uuid4().hex) + ',' +
                     literal('e' * 64) + ",'{}'::jsonb," + OLD + ',' + processed + ')')

    def email_code(self, context, ends, consumed='NULL'):
        challenge = str(uuid4())
        self.arrange('INSERT INTO appointment_system.booking_verification_challenges(id,context_id,email,recipient_hash,policy_digest,'
                     'activation_epoch,code_digest,digest_key_id,expires_at,created_at) VALUES(' + literal(challenge) + ',' + literal(context) +
                     ',' + literal(EMAIL) + ',' + literal('a' * 64) + ',' + literal('b' * 64) + ',gen_random_uuid(),' + literal('c' * 64) +
                     ",'k1'," + ends + ',' + ends + "-interval '10 minutes');"
                     'INSERT INTO appointment_system.booking_verification_grants(digest,context_id,email,purpose,policy_digest,expires_at,'
                     'consumed_request,created_at) VALUES(' + literal(uuid4().hex * 2) + ',' + literal(context) + ',' + literal(EMAIL) +
                     ",'booking'," + literal('b' * 64) + ',' + ends + ',' + consumed + ',' + ends + "-interval '5 minutes')")
        return challenge

    def test_the_traces_take_the_email_code_and_resend_s_processed_inbox_at_12_months(self):
        self.inbox('resend', 'synthetic-account', OLD)
        self.inbox('resend', 'synthetic-account', 'NULL')
        self.inbox('razorpay', 'acc1', OLD)
        self.email_code(str(uuid4()), OLD)
        self.email_code(str(uuid4()), "clock_timestamp()+interval '5 minutes'")
        day = self.target('message-traces', OLD)
        offered = self.candidates('message-traces-v1')
        self.assertIn(day, offered)
        self.assertTrue(self.erase(day, 'message-traces-v1')['erased'])
        self.assertEqual(self.count('provider_inbox', "provider='resend' AND processed_at IS NOT NULL"), 0)
        self.assertEqual(self.count('provider_inbox', "provider='resend' AND processed_at IS NULL"), 1)
        self.assertEqual(self.count('provider_inbox', "provider='razorpay'"), 1)
        self.assertEqual(self.count('booking_verification_challenges'), 1)
        self.assertEqual(self.count('booking_verification_grants'), 1)
        self.assertEqual(self.count('booking_verification_challenges', 'expires_at>clock_timestamp()'), 1)

    def test_a_booking_s_removal_takes_its_context_s_ended_email_code_rows(self):
        booking = self.ended()
        row = self.booking_row(booking)
        ended = self.email_code(row['context_id'], "clock_timestamp()-interval '1 day'", literal(row['request_id']))
        other = self.email_code(str(uuid4()), "clock_timestamp()-interval '1 day'")
        self.assertTrue(self.erase(booking)['erased'])
        self.assertEqual(self.count('booking_verification_challenges', 'id=' + literal(ended)), 0)
        self.assertEqual(self.count('booking_verification_grants', 'context_id=' + literal(row['context_id'])), 0)
        self.assertEqual(self.count('booking_verification_challenges', 'id=' + literal(other)), 1)


class EmailProtection(PrivacyFixture):
    """K4: `protect_email_snapshot` lets exactly the recorded removal drop an attempted email's words and address."""

    def test_the_removal_alone_may_drop_an_attempted_email_s_words_and_address(self):
        self.approve('consultation-record-v1')
        booking = self.ended()
        job = self.db.scalar("SELECT id FROM appointment_system.delivery_jobs WHERE kind='booking_ack' AND recipient_role='customer' "
                             'AND booking_id=' + literal(booking) + ';')
        self.arrange("UPDATE appointment_system.delivery_jobs SET message_snapshot='{\"subject\":\"Synthetic words\"}'::jsonb,destination=" +
                     literal(EMAIL) + ",message_hash=" + literal('d' * 64) + ',first_attempt_at=clock_timestamp() WHERE id=' + literal(job))
        where = ' WHERE id=' + literal(job) + ';'
        for change in ('message_snapshot=NULL', "destination='other@example.test'", 'message_snapshot=NULL,destination=NULL'):
            with self.subTest(change):
                self.failed('UPDATE appointment_system.delivery_jobs SET ' + change + where, 'Attempted email identity is immutable')
        self.assertTrue(self.erase(booking)['erased'])
        self.assertEqual(self.db.value("SELECT jsonb_build_array(message_snapshot,destination,message_hash,state) FROM "
                                       'appointment_system.delivery_jobs' + where), [None, None, 'd' * 64, 'completed'])
