"""The outbox on a real database, for the tests owed by P4 D (chunk 03, lane T2): a synthetic pack loaded by the team's
step, the channels' connections, the mail connection, and readers of `message_jobs`. All invented.

Every test starts and ends with no pack, no connection, no queued message and no delivery report (a pack has no removal
step; the rows go directly as postgres), so no other module meets them.
"""
import hashlib
from copy import deepcopy
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .sql_settings_v3 import EPOCH, BookingV3Fixture

FORGET = ('DELETE FROM appointment_system.message_jobs;DELETE FROM appointment_system.message_delivery_events;'
          'DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;'
          'SELECT appointment_system.refresh_public_read();')
JOB = ("jsonb_build_object('subject',subject,'booking',booking_id,'request',request_id,'provider',provider_id,'revision',revision,"
       "'event',event_key,'kind',kind,'recipient',recipient,'channel',channel,'lane',lane,'language',language,'state_key',"
       "message_state,'keys',template_keys,'pack',pack_revision,'snapshot',snapshot,'values',values_ciphertext,'digest',"
       "destination_digest,'state',state,'reason',not_sent_reason,'due',next_attempt_at,'error',last_error_code)")
HER_WHATSAPP = '+919876543210'
VISITOR = '+919876543212'


def digest(destination):
    return hashlib.sha256(destination.encode('utf-8')).hexdigest()


class OutboxFixture(BookingV3Fixture):
    def setUp(self):
        super().setUp()
        self.db.sql(FORGET)
        self.addCleanup(self.db.sql, FORGET)

    def failed(self, statement, text, role='postgres'):
        """The statement refused, with `text` in psql's verbose error."""
        result = self.db.sql('\\set VERBOSITY verbose\n' + statement, role=role, check=False)
        self.assertNotEqual(result.returncode, 0, statement[:300])
        self.assertIn(text, result.stderr)
        return result

    # The team's steps (owner only; run as postgres, as the team's tools run them).
    def load(self, pack=None, reason='Synthetic pack'):
        return self.db.value('SELECT appointment_system.configure_message_pack(' + literal(pack or owed_message_pack.build()) +
                             '::jsonb,' + literal(reason) + ');')

    def connect(self, *channels, state='ready', mode='practice', sender=None):
        for channel in channels or ('whatsapp', 'sms'):
            self.db.value('SELECT appointment_system.configure_message_connection(' + literal(channel) + ',' + literal(state) +
                          ',' + literal(mode) + ',' + (literal(sender) if sender else 'NULL') + ');')

    def mail(self):
        """The mail connection (the team's email needs it), added only when the installation has none."""
        if self.db.scalar('SELECT count(*) FROM appointment_system.mail_connection;') == '0':
            self.db.sql('INSERT INTO appointment_system.mail_connection(account_id,active_key_id,retained_keys,legacy_identities,'
                        "daily_allowance,rolling_allowance) VALUES('synthetic','key1',ARRAY['key1'],'[]'::jsonb,100,3000);")
            self.addCleanup(self.db.sql, 'DELETE FROM appointment_system.mail_connection;')

    def everything(self, pack=None):
        self.load(pack)
        self.connect()
        self.mail()

    def spec(self, **messages):
        spec = self.db.value('SELECT appointment_system.current_business();')
        spec['messages'] = spec['messages'] | messages
        return spec

    def queue(self, *, spec=None, **changes):
        """`queue_message_row` with one booking row's arguments, each replaceable; answers the rows written."""
        row = {'subject': 'booking', 'booking': str(uuid4()), 'request': None, 'provider': None, 'revision': 1, 'event': '',
               'kind': 'booking', 'recipient': 'visitor', 'channel': 'whatsapp', 'grid': 'booking_confirmation',
               'language': 'en', 'facts': {'pay': 'online'}, 'snapshot': {'format': 3}, 'destination': VISITOR,
               'hold': False, 'values': None} | changes
        self.last = row
        arguments = [literal(row['subject']), self.uuid(row['booking']), self.uuid(row['request']),
                     literal(row['provider']) if row['provider'] else 'NULL', str(row['revision']), literal(row['event']),
                     literal(row['kind']), literal(row['recipient']), literal(row['channel']), literal(row['grid']),
                     literal(row['language']), literal(row['facts']) + '::jsonb', literal(row['snapshot']) + '::jsonb',
                     literal(row['destination']) if row['destination'] else 'NULL::text',
                     literal(spec if spec is not None else self.spec()) + '::jsonb', 'true' if row['hold'] else 'false',
                     literal(row['values']) if row['values'] else 'NULL::text']
        return int(self.db.scalar('SELECT appointment_system.queue_message_row(' + ','.join(arguments) + ');'))

    @staticmethod
    def uuid(value):
        return literal(value) + '::uuid' if value else 'NULL::uuid'

    def jobs(self, where='true'):
        return self.db.value('SELECT coalesce(jsonb_agg(' + JOB + ' ORDER BY created_at,recipient DESC,kind,channel),'
                             "'[]'::jsonb) FROM appointment_system.message_jobs WHERE " + where + ';')

    def only(self, where='true'):
        rows = self.jobs(where)
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def of(self, booking):
        return self.jobs('booking_id=' + literal(booking))

    def insert(self, **changes):
        """One outbox row written directly (the table's own checks and guard are what is tested), answering its id."""
        row = {'id': str(uuid4()), 'subject': 'team', 'revision': 1, 'event_key': 'synthetic:' + uuid4().hex,
               'kind': 'teamNotice', 'recipient': 'team', 'channel': 'email', 'lane': 'messages', 'language': 'en',
               'message_state': '-', 'state': 'not_sent', 'not_sent_reason': 'channel_off', 'redirected': False,
               'attempts': 0} | changes
        self.db.sql(self.insert_statement(row))
        return row['id']

    @staticmethod
    def insert_statement(row):
        created = row.pop('created_at', None)
        return ('INSERT INTO appointment_system.message_jobs SELECT (jsonb_populate_record(NULL::appointment_system.message_jobs,' +
                literal(row) + "::jsonb||jsonb_build_object('created_at'," + (literal(created) + '::timestamptz' if created else
                'clock_timestamp()') + '))).*;')

    def document_with(self, **provider):
        """The saved document with her entry changed (a key set to None is removed)."""
        document = deepcopy(self.document)
        entry = document['providers'][0]
        for key, value in provider.items():
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = value
        return document

    def copy(self, source, **changes):
        """Another booking with `source`'s columns, as a checkout or the staff's direct booking would insert it: its own
        admission and number (the triggers on `bookings` see an insert)."""
        context, request, booking = self.place_context(), str(uuid4()), str(uuid4())
        changes = {'id': booking, 'request_id': request, 'context_id': context, 'receipt_number': None} | changes
        self.db.sql('INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,'
                    'outcome,activation_epoch) VALUES(' + literal(request) + ',' + literal(context) + ",'" + 'b' * 64 + "','" +
                    'c' * 64 + "','committed'," + EPOCH + ');INSERT INTO appointment_system.bookings SELECT (jsonb_populate_record(b,' +
                    literal(changes) + "::jsonb||jsonb_build_object('booking_number',appointment_system.new_booking_number()))).* "
                    'FROM appointment_system.bookings b WHERE id=' + literal(source) + ';')
        return booking
