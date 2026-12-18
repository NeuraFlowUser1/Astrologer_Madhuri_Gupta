"""BP H2's database half (chunk 03, lane T2): the revision a writer leaves for the page-clearing call, on a real database.

`site_purge.pending` reads, inside the writer's own transaction, the setting 042's `refresh_public_read` leaves; it must be
the revision then stored once committed, nothing when the write changed nothing, gone with a rollback, and nothing for a
malformed value or while the clearing link is off. `test_owed_panel_site_purge` holds the Python order around it (the
call made once after the commit); this runs the same reads over a real connection on PostgreSQL 16 and 18. All invented.
"""
from unittest import mock

import psycopg

from appointment_system import site_purge
from . import test_sql_owed_message_setup as message_setup


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, revision):
        self.sent.append(revision)


class Hook(message_setup.PackFixture):
    def setUp(self):
        super().setUp()
        # Channels, pack and mail in place, so the read lists the SMS channel and taking it off changes the read.
        self.everything()
        self.connection = psycopg.connect(host=self.db.native_socket(), dbname='postgres', user='postgres')
        self.addCleanup(self.connection.close)

    def write(self, statement, *, commit=True, caller=True):
        """One writer's transaction; answers what the hook read before its end."""
        with mock.patch.object(site_purge, '_caller', Recorder() if caller else None):
            self.connection.execute(statement)
            revision = site_purge.pending(self.connection)
        (self.connection.commit if commit else self.connection.rollback)()
        return revision

    def channel(self, channel, state):
        return ('SELECT appointment_system.configure_message_connection(' + "'" + channel + "','" + state + "','practice',NULL)")

    def test_a_committed_change_leaves_the_revision_then_stored(self):
        before = self.revision()
        left = self.write(self.channel('sms', 'disconnected'))
        self.assertRegex(left, '^[a-f0-9]{64}$')
        self.assertNotEqual(left, before)
        self.assertEqual(self.revision(), left)
        # The same write again changes nothing: nothing to clear.
        self.assertIsNone(self.write(self.channel('sms', 'disconnected')))
        self.assertEqual(self.revision(), left)

    def test_a_rollback_leaves_nothing_and_stores_nothing(self):
        before = self.revision()
        left = self.write(self.channel('sms', 'disconnected'), commit=False)
        self.assertRegex(left, '^[a-f0-9]{64}$')
        self.assertEqual(self.revision(), before)
        self.assertIsNone(self.write('SELECT 1'))

    def test_a_malformed_setting_and_the_link_off_give_nothing(self):
        for value in ('not-a-revision', 'A' * 64, 'a' * 63, ''):
            with self.subTest(value=value):
                self.assertIsNone(self.write("SELECT set_config('appointment_system.public_read_revision','" + value + "',true)"))
        before = self.revision()
        self.assertIsNone(self.write(self.channel('sms', 'disconnected'), caller=False))
        self.assertNotEqual(self.revision(), before)

    def test_the_committed_revision_is_sent_once(self):
        recorder = Recorder()
        left = self.write(self.channel('sms', 'disconnected'))
        with mock.patch.object(site_purge, '_caller', recorder):
            site_purge.committed(left)
            site_purge.committed(None)
            site_purge.committed('not-a-revision')
        self.assertEqual(recorder.sent, [left])
