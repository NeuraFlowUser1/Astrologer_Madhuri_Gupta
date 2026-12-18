"""Removal on time on a real database, for the tests owed by P4 K and O7 (chunk 03, lane T2): format 3 bookings paid
through the real path, aged by moving their own times back (the database's triggers set aside only for that move),
their in-flight work settled, and the real journal (`privacy/engine.py`'s `Retention` over the maintenance login and a
privacy ledger in memory). All invented.

Needs a target started with `--native-socket` (the maintenance login's own connection, as `test_sql_privacy`).
"""
import psycopg

from tools.checks.sql_target import literal
from . import test_privacy_ledger as journal
from .test_sql_owed_outbox_events import EventsFixture

MAINTENANCE = 'abs_maintenance'
POLICIES = ('consultation-record-v1', 'course-interest-v1', 'change-record-v1', 'message-traces-v1', 'erasure-request-v1')
NAME, PHONE, EMAIL = 'Erasable Visitor', '+919812345670', 'erasable.visitor@example.test'
# Between cases the barrier's own records go and the plug it shut opens again (as `test_sql_restore`).
RESTORE_RESET = ('TRUNCATE appointment_system.control_restore_operations CASCADE;'
                 'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;')
FORGET = ('TRUNCATE appointment_system.control_privacy_policy_approvals CASCADE;'
          'TRUNCATE appointment_system.control_privacy_intents CASCADE;'
          'DELETE FROM appointment_system.privacy_erasure_requests;')


class Journal:
    """The removal journal over the maintenance login, mixed into a booking or an interest fixture."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.native_socket()
        cls.db.scalar('SELECT appointment_system.provision_login(' + literal(MAINTENANCE) + ",'maintenance');")

    def setUp(self):
        super().setUp()
        self.db.sql('ALTER TABLE appointment_system.privacy_erasure_requests DISABLE TRIGGER USER;' + FORGET +
                    'ALTER TABLE appointment_system.privacy_erasure_requests ENABLE TRIGGER USER;')
        self.addCleanup(self.db.sql, 'ALTER TABLE appointment_system.privacy_erasure_requests DISABLE TRIGGER USER;' + FORGET +
                        'ALTER TABLE appointment_system.privacy_erasure_requests ENABLE TRIGGER USER;')
        self.orders = 0

    def approve(self, *policies):
        for policy in policies or POLICIES:
            self.db.value('SELECT appointment_system.configure_privacy_approval(' + literal(policy) + ",'Synthetic approval reference');")

    def retention(self):
        from appointment_system.privacy.engine import Retention
        from appointment_system.privacy.ledger import Ledger
        from appointment_system.privacy_retention import PrivacyDatabase
        connection = psycopg.connect(host=self.db.native_socket(), dbname='postgres', user=MAINTENANCE, autocommit=True)
        self.addCleanup(connection.close)
        if not hasattr(self, 'keys'):
            self.keys = journal.synthetic_keys()
            self.store = journal.MemoryStore(self.keys)
        return Retention(PrivacyDatabase(connection), Ledger(self.store, self.keys))

    def candidates(self, policy='consultation-record-v1'):
        answer = self.db.value('SELECT appointment_system.control_privacy_candidates(' + literal(policy) + ',100);', role=MAINTENANCE)
        return {item['id']: item['target_hash'] for item in answer['targets']}

    def erase(self, target, policy='consultation-record-v1'):
        """Intent, then apply, through the real journal; answers apply's result."""
        from uuid import uuid4
        engine = self.retention()
        operation = str(uuid4())
        engine.record_intent(operation, policy, target, self.candidates(policy)[target])
        return engine.apply(operation)

    def restore(self):
        """The real restore barrier over the maintenance login; answers (operation, generation)."""
        from uuid import uuid4
        self.db.sql(RESTORE_RESET)
        self.addCleanup(self.db.sql, RESTORE_RESET)
        operation = str(uuid4())
        snapshot = self.db.value('SELECT appointment_system.control_snapshot();')
        result = self.db.value('SELECT appointment_system.control_restore_barrier(' + literal(operation) + ',' + literal(snapshot) +
                               '::jsonb);', role=MAINTENANCE)
        return operation, result['snapshot']['restore_generation']

    def arrange(self, statement):
        """One statement with the database's triggers set aside: a state arranged, not reached."""
        self.db.sql('SET session_replication_role=replica;' + statement + ';SET session_replication_role=origin;')

    def hits(self, *needles):
        """Every table of the schema whose rows' text holds any needle, with its count."""
        tables = self.db.value("SELECT jsonb_agg(table_name::text ORDER BY table_name) FROM information_schema.tables WHERE "
                               "table_schema='appointment_system' AND table_type='BASE TABLE';")
        found = {}
        for table in tables:
            count = int(self.db.scalar('SELECT count(*) FROM appointment_system.' + table + ' t WHERE ' + ' OR '.join(
                'strpos(to_jsonb(t)::text,' + literal(needle) + ')>0' for needle in needles) + ';'))
            if count:
                found[table] = count
        return found


class PrivacyFixture(Journal, EventsFixture):
    """Format 3 bookings paid through the real path, each on a day of its own."""

    def booking(self, *, local='10:00', days=None, name=NAME, phone=PHONE, email=EMAIL, **changes):
        self.orders += 1
        # A day of its own for each booking of a test, so no two meet at one time.
        return self.paid(start=self.at(local, self.local_day(days if days is not None else 2 + self.orders)), order='order_p' + str(self.orders),
                         payment='pay_p' + str(self.orders), full_name=name, phone=phone, email=email, **changes)['booking']

    def age(self, booking, days=400):
        """Every time of the booking `days` earlier (created, held, started, ended; cancelled when set)."""
        shift = "interval '" + str(days) + " days'"
        self.db.sql('ALTER TABLE appointment_system.bookings DISABLE TRIGGER USER;'
                    'UPDATE appointment_system.bookings SET created_at=created_at-' + shift + ',hold_expires_at=hold_expires_at-' + shift +
                    ',starts_at=starts_at-' + shift + ',ends_at=ends_at-' + shift + ',cancelled_at=cancelled_at-' + shift +
                    ' WHERE id=' + literal(booking) + ';ALTER TABLE appointment_system.bookings ENABLE TRIGGER USER;')

    def settle(self, booking):
        """Its work done: emails and Sheets jobs completed, messages sent, no lease."""
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='completed',lease_token=NULL,lease_expires_at=NULL WHERE booking_id=" +
                    literal(booking) + " AND state IN ('pending','processing','retry_wait','delivery_unknown');"
                    "UPDATE appointment_system.message_jobs SET state='suppressed',lease_token=NULL,lease_expires_at=NULL WHERE booking_id=" +
                    literal(booking) + " AND state IN ('pending','held','processing');"
                    'UPDATE appointment_system.sheet_current_records SET lease_until=NULL WHERE booking_id=' + literal(booking) + ';')

    def ended(self, booking=None, days=400, **changes):
        booking = booking or self.booking(**changes)
        self.age(booking, days)
        self.settle(booking)
        return booking

    def booking_row(self, booking):
        return self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE id=' + literal(booking) + ';')
