"""Chunk 03 (lane T3): P5's filter on the plug's provider scope (ledger rows P5 §3.1, §3.2 and §5.2).

A team member's lease (provider scope) reaches only her own person: another provider's booking, closure or number
answers exactly as one that does not exist and changes nothing (§3.1); her own rows are found before any page limit
(§3.2, `staff_sees` inside the WHERE clause); and archiving her ends her session for good (§5.2). 070's own functions
have these cases in `test_sql_staff_own`; this module covers the provider login's earlier functions.
"""
from uuid import uuid4

from tools.checks.sql_target import literal
from . import test_sql_staff_own as own
from .plug_fixtures import install
from .test_sql_plug_catalogue import COMPANY, later, local_day, two_providers


class FilterFixture(own.OwnFixture):
    def forget_many(self, bookings):
        """`forget` for many bookings in one statement."""
        self.db.sql("SET session_replication_role=replica;DO $forget$ DECLARE t text; BEGIN FOR t IN SELECT c.table_name "
                    "FROM information_schema.columns c WHERE c.table_schema='appointment_system' AND c.column_name='booking_id' "
                    "AND c.table_name<>'bookings' AND (SELECT relkind FROM pg_class WHERE oid=('appointment_system.'||c.table_name)::regclass)='r' "
                    "LOOP EXECUTE format('DELETE FROM appointment_system.%I WHERE booking_id=ANY($1)',t) USING " +
                    literal('{' + ','.join(bookings) + '}') + "::uuid[]; END LOOP; END $forget$;"
                    'DELETE FROM appointment_system.bookings WHERE id=ANY(' + literal('{' + ','.join(bookings) + '}') + '::uuid[]);')

    def stored(self, booking):
        return self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE id=' + literal(booking) + ';')


class MissingSQL(FilterFixture):
    def test_another_provider_s_booking_answers_exactly_as_a_missing_one_and_changes_nothing(self):
        mine, hers = self.book('asha', 3), self.book('meera', 3)
        before = self.stored(hers['booking'])
        unused = next(number for number in map(str, range(10000000, 10000100)) if self.db.scalar(
            'SELECT count(*) FROM appointment_system.bookings WHERE booking_number=' + literal(number) + ';') == '0')
        cases = (('studio_appointment_detail', lambda claim: (claim,)),
                 ('studio_move_times', lambda claim: (claim,)),
                 ('studio_appointment_reschedule', lambda claim: (str(uuid4()), claim, 1, 'Moved from the room', later(4))),
                 ('studio_appointment_cancel', lambda claim: (str(uuid4()), claim, 1, 'Cancelled from the room')))
        for name, values in cases:
            with self.subTest(name=name):
                missing = self.call(self.asha, name, *values(str(uuid4())))
                self.assertEqual(self.call(self.asha, name, *values(hers['claim'])), missing)
                if name in ('studio_appointment_detail', 'studio_move_times'):
                    # Her own booking is answered, so the refusal above is the filter's and not the call's.
                    self.assertNotEqual(self.call(self.asha, name, *values(mine['claim'])), missing)
        self.assertEqual(self.call(self.asha, 'studio_booking_by_number', hers['number']),
                         self.call(self.asha, 'studio_booking_by_number', unused))
        self.assertEqual(self.stored(hers['booking']), before)

    def test_another_provider_s_closure_reopens_as_a_missing_one(self):
        closed = self.close(self.meera, 'meera')
        self.assertEqual(closed['code'], 'closed')
        claim = closed['claim_ids'][0]
        missing = self.reopen(self.asha, str(uuid4()))
        self.assertEqual(self.reopen(self.asha, claim), missing)
        self.assertEqual(self.closures(), ['meera'])
        self.assertEqual(self.reopen(self.meera, claim)['code'], 'reopened')


class LimitSQL(FilterFixture):
    def test_her_range_finds_her_booking_after_three_hundred_of_another_provider_s(self):
        # 063's studio_calendar_range pages 300 items by start: Meera's 301 start first, so a filter after the limit would
        # leave Asha nothing (staff_sees, 060:114, is inside the WHERE clause).
        many = [str(uuid4()) for _ in range(301)]
        self.addCleanup(self.forget_many, many)
        self.db.sql('BEGIN;' + ''.join(own.FindOwn.bulk(self, booking, 'meera', 3 + n * 46 / 1440) for n, booking in enumerate(many)) +
                    'COMMIT;')
        mine = self.book('asha', 13)
        first, last = local_day(later(3)), mine['day']
        ranged = self.call(self.asha, 'studio_calendar_range', first, last)
        self.assertEqual([item['resource_id'] for item in ranged['items']], ['asha'])
        owner = self.call(self.master, 'studio_calendar_range', first, last)
        self.assertEqual(len(owner['items']), 300)
        self.assertEqual({item['resource_id'] for item in owner['items']}, {'meera'})
    def failed(self, booking, event, created):
        """A failed WhatsApp message to the visitor of `booking` (as `test_sql_plug_catalogue_b.failed_message` writes one),
        its own event key so the booking's queued rows stay; answers its id and the statement."""
        job = str(uuid4())
        return job, ('INSERT INTO appointment_system.message_jobs(id,subject,booking_id,revision,event_key,kind,recipient,'
                     "channel,lane,language,message_state,template_keys,pack_revision,snapshot,state,last_error_code,created_at) "
                     'VALUES(' + literal(job) + ",'booking'," + literal(booking['booking']) + ',1,' + literal(event) +
                     ",'booking','visitor','whatsapp','messages','en','-',ARRAY['booking_v1'],1,'{\"format\":3}'::jsonb,"
                     "'failed','provider_refused'," + created + ');')

    def test_her_site_state_lists_her_failed_message_after_two_hundred_of_another_provider_s(self):
        # Editor pass 03 F-1 (ledger P5 section 3.2): studio_site_state lists at most the 200 newest failed booking
        # messages; Meera's 201 are newer than Asha's one, so a filter after the limit would leave Asha nothing (070 puts
        # staff_sees inside it).
        mine, theirs = self.book('asha', 3), self.book('meera', 3)
        job, statement = self.failed(mine, 'synthetic:asha', "clock_timestamp()-interval '1 hour'")
        many = [self.failed(theirs, 'synthetic:' + str(n), "clock_timestamp()-interval '" + str(n) + " seconds'")
                for n in range(201)]
        self.db.sql('BEGIN;' + statement + ''.join(item for _, item in many) + 'COMMIT;')

        def messages(holder):
            return [item['key'] for item in self.call(holder, 'studio_site_state')['items']
                    if item['kind'] == 'booking_message' and item['key'].startswith('message:')]
        self.assertEqual(messages(self.asha), ['message:' + job])
        owner = messages(self.master)
        self.assertEqual(len(owner), 200)
        self.assertNotIn('message:' + job, owner)


class ArchiveSQL(FilterFixture):
    def save(self, document):
        session, csrf, _, _ = self.master
        revision = self.db.scalar('SELECT configuration_revision FROM appointment_system.intake_settings WHERE singleton;')
        return self.db.value('SELECT appointment_system.company_save_settings(' + literal(session) + ',' + literal(csrf) +
                             ',' + literal(str(uuid4())) + ',' + revision + ',' + literal(document) +
                             "::jsonb,'Synthetic archive');", role=COMPANY)

    def sessions(self, holder):
        """The provider session row of one lease (earlier tests' rows stay behind with their leases)."""
        return self.db.value("SELECT jsonb_agg(jsonb_build_array(provider_id,revoked_at IS NOT NULL,revoked_reason)) "
                             'FROM appointment_system.provider_sessions WHERE token_digest=' + literal(holder[0]) + ';')

    def test_archiving_her_ends_her_session_and_bringing_her_back_revives_nothing(self):
        # 066:249-250 (ledger P5 §5.2, as a behaviour): her provider session is revoked as `archived`; the other's stays.
        self.addCleanup(self.with_saved, two_providers())
        mine = self.book('meera', 3)
        self.assertEqual(self.call(self.meera, 'studio_appointment_detail', mine['claim'])['code'], 'ok')
        archived = two_providers()
        for item in archived['providers']:
            if item['id'] == 'meera':
                item.update(status='archived', shown=False)
        for item in archived['services']:
            if item['provider_id'] == 'meera':
                item['enabled'] = False
        self.assertTrue(self.save(archived)['saved'])
        self.assertEqual(self.sessions(self.meera), [['meera', True, 'archived']])
        self.assertEqual(self.sessions(self.asha), [['asha', False, None]])
        self.assertEqual(self.call(self.meera, 'studio_appointment_detail', mine['claim']), {'code': 'access_unavailable'})
        # Brought back (her profile complete, as the save requires of a provider made active again): still ended.
        self.fill('meera', own.full_profile())
        self.assertTrue(self.save(two_providers())['saved'])
        self.assertEqual(self.sessions(self.meera), [['meera', True, 'archived']])
        self.assertEqual(self.call(self.meera, 'studio_appointment_detail', mine['claim']), {'code': 'access_unavailable'})
        self.assertEqual(self.call(self.asha, 'studio_calendar_month', mine['day'])['code'], 'ok')

    def with_saved(self, document):
        install(self.db, self.declared, document)
