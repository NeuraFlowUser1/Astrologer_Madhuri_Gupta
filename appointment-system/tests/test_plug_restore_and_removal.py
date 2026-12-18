"""A restore and a daily removal pass with the plug in use, end to end (contract `docs/room-plug.md` §9.5, §9.7, §20,
§22, §23; plan chunk 01 §19.4), all invented.

The restore barrier (re-made in 064) runs through the maintenance login while leases of all three roles are open and a
Google link is waiting: every lease ends with its session row, the link stops working, the plug shuts, and a room
session begun before the restore must sign in again.
The removal pass is the real one: the privacy runner (`privacy/runner.py`) over the maintenance login and a privacy
journal in memory, for the policy `message-traces-v1`, whose `privacy_trace_rows` and `privacy_remove_day` 064 re-made.
The fixture is `test_plug_end_to_end.Website`.
"""
import time

import psycopg

from tools.checks.sql_target import literal
from . import plug_room as room
# The privacy journal's test keys and store (imported here: the module configures the test installation on import).
from . import test_privacy_ledger as journal
from .test_plug_end_to_end import Person, Session, Website

MAINTENANCE = 'abs_maintenance'
PLUG_TABLES = ('plug_requests', 'plug_leases', 'plug_sign_outs')


class People(Website):
    def setUp(self):
        super().setUp()
        self.master = Person('master')
        self.team = Session(self.master)
        self.owner = Person('client_owner')
        self.staff = Person('client_staff', 'asha')

    def operator(self, statement):
        return self.db.value('SELECT appointment_system.' + statement + ';', role=MAINTENANCE)


class Restore(People):
    def test_a_restore_ends_every_lease_shuts_the_plug_and_old_room_sessions_stay_out(self):
        client, staff = Session(self.owner), Session(self.staff)
        self.ok(client, 'fees.read')
        self.ok(staff, 'bookings.range', {'month': str(self.day(0))})
        link = self.ok(self.team, 'connections.link', {'operation_id': room.operation(), 'resource': 'calendar_asha',
                                                       'reason': 'Connect from the room'})['connect_link']
        self.assertEqual(self.count('plug_leases', 'ended_at IS NULL'), 3)

        snapshot = self.db.value('SELECT appointment_system.control_snapshot();')
        restore = room.operation()
        result = self.db.value('SELECT appointment_system.control_restore_barrier(' + literal(restore) + ',' +
                               literal(snapshot) + '::jsonb);', role=MAINTENANCE)
        self.assertFalse(result['replayed'])
        self.assertEqual(self.count('plug_leases', 'ended_at IS NULL'), 0)
        self.assertEqual(self.count('plug_leases', "ended_reason='restore'"), 3)
        self.assertEqual(self.count('control_company_sessions', 'revoked_at IS NULL'), 0)
        self.assertEqual(self.count('provider_sessions', 'revoked_at IS NULL'), 0)
        self.assertEqual(self.count('google_resource_connect_links', 'expires_at>clock_timestamp()'), 0)
        state = self.db.value('SELECT to_jsonb(s) FROM appointment_system.plug_state s WHERE singleton;')
        self.assertEqual((state['shut'], state['shut_by']), (True, 'restore'))
        self.assertIsNotNone(state['restored_at'])

        # Until the restore is confirmed the plug is unavailable (contract §22: it stops during a restore).
        for session in (self.team, client, staff):
            self.refused(session, 'plug.hello', code='plug_unavailable', status=503)
        # The restore is completed (its privacy replay and confirmation are the recovery tools' own, tested in
        # `test_sql_recovery_contract`; here the completion row is arranged directly).
        after = self.db.value('SELECT appointment_system.control_snapshot();')
        self.db.sql('SET session_replication_role=replica;INSERT INTO appointment_system.control_restore_completions('
                    'operation_id,restore_generation,projection_snapshot,privacy_sequence,privacy_head_hash) VALUES(' +
                    literal(restore) + ',' + literal(after['restore_generation']) + ',' + literal(after) + "::jsonb,0,"
                    + literal('0' * 64) + ');')

        # Then, shut, every request is refused before anything else, and the link no longer starts Google.
        for session in (self.team, client, staff):
            self.refused(session, 'plug.hello', code='plug_shut', status=403)
        identifier, secret = link.split('#connect=')[1].split('.')
        start = self.browser.post('/api/company/resources/connect-start', json={'operation_id': identifier,
                                                                                'secret': secret},
                                  headers={'Origin': room.WEBSITE_ORIGIN})
        self.assertEqual(start.status_code, 401)
        self.assertEqual(self.google.calls, [])

        self.assertEqual(state['shut_reason'], 'Restore reconciliation; check the room before reopening')
        # A restore asks for no rotation of the room's signing key (only a shut by the operator does).
        self.assertEqual(self.operator("plug_reopen('Reopened after the restore')")['code'], 'reopened')

        # A room session begun before the restore must sign in again, in every role; a new one works.
        self.refused(self.team, 'fees.read', code='sign_in_required', status=403)
        self.refused(client, 'fees.read', code='sign_in_required', status=403)
        self.refused(staff, 'bookings.range', {'month': str(self.day(0))}, code='sign_in_required', status=403)
        time.sleep(1)
        self.assertIn('settings', self.ok(Session(self.master, started=0), 'fees.read'))
        self.assertEqual(self.ok(Session(self.staff, started=0), 'bookings.range', {'month': str(self.day(0))})['code'],
                         'ok')


class Removal(People):
    """The daily pass, with rows of every plug table older than a year beside live and recent ones."""

    def journal(self):
        from appointment_system.privacy.engine import Retention
        from appointment_system.privacy.ledger import Ledger
        from appointment_system.privacy_retention import PrivacyDatabase
        connection = psycopg.connect(host=self.db.native_socket(), dbname='postgres', user=MAINTENANCE, autocommit=True)
        self.addCleanup(connection.close)
        keys = journal.synthetic_keys()
        return Retention(PrivacyDatabase(connection), Ledger(journal.MemoryStore(keys), keys))

    def test_the_daily_pass_removes_the_plug_s_rows_a_year_after_they_end(self):
        old = Session(self.owner)
        self.ok(old, 'fees.read')
        self.assertEqual(self.ok(old, 'plug.sign_out'), {'code': 'signed_out'})
        self.ok(Session(self.staff), 'bookings.range', {'month': str(self.day(0))})
        # Everything so far happened 400 days ago (the database's own times moved back); then a live lease of today.
        self.db.sql(
            "UPDATE appointment_system.plug_requests SET received_at=received_at-interval '400 days',"
            "finished_at=finished_at-interval '400 days';"
            "UPDATE appointment_system.plug_leases SET created_at=created_at-interval '400 days',sst=sst-interval '400 days',"
            "sxp=sxp-interval '400 days',ends_at=ends_at-interval '400 days',last_used_at=last_used_at-interval '400 days',"
            "fresh_until=fresh_until-interval '400 days',ended_at=ended_at-interval '400 days';"
            "UPDATE appointment_system.plug_sign_outs SET signed_out_at=signed_out_at-interval '400 days';"
            "UPDATE appointment_system.control_company_sessions SET created_at=created_at-interval '400 days',"
            "expires_at=expires_at-interval '400 days',fresh_until=fresh_until-interval '400 days',"
            "last_used_at=last_used_at-interval '400 days',revoked_at=revoked_at-interval '400 days';")
        before = {table: self.count(table) for table in PLUG_TABLES}
        today = Session(self.master)
        self.ok(today, 'fees.read')
        live = self.lease(today)

        self.db.sql("INSERT INTO appointment_system.control_privacy_policy_approvals(policy_id,approved_by) "
                    "VALUES('message-traces-v1','Synthetic owner approval') ON CONFLICT DO NOTHING;")
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.control_privacy_policy_approvals CASCADE;'
                                     'TRUNCATE appointment_system.control_privacy_intents CASCADE;')
        from appointment_system.privacy.runner import run_once
        summary = run_once(self.journal(), policies=('message-traces-v1',))
        self.assertGreater(summary['message-traces-v1']['erased'], 0, summary)
        self.assertEqual(summary['message-traces-v1']['skipped'], 0)

        self.assertEqual(self.count('plug_sign_outs'), 0)
        self.assertEqual(self.count('plug_requests', "received_at<clock_timestamp()-interval '366 days'"), 0)
        self.assertGreater(self.count('plug_requests'), 0)
        self.assertEqual(self.count('plug_leases', "ended_at<clock_timestamp()-interval '366 days'"), 0)
        self.assertEqual(self.count('plug_leases', 'id=' + literal(live['id']) + ' AND ended_at IS NULL'), 1)
        self.assertLess(sum(self.count(table) for table in PLUG_TABLES), sum(before.values()))
        # A second pass finds nothing more and fails on nothing.
        again = run_once(self.journal(), policies=('message-traces-v1',))
        self.assertEqual(again['message-traces-v1']['erased'], 0, again)
        self.assertEqual(self.ok(today, 'fees.read')['settings']['version'], 3)
