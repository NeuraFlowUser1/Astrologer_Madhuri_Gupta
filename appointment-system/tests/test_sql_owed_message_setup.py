"""Tests owed by part 4 (P4 C2, G6's SQL half, O4's format 3 part; chunk 03, lane T2): the team's two message steps and
the email lane's reply-to rule, at their running definitions (053), on a real database.

C2 `configure_message_pack`: each refusal (the settings version, the reason, the exact top-level keys, format 1, the
digest, the 1 MiB canonical size, `site` = the installation's origin, every document language present, the kinds,
every index entry naming templates the pack holds, `registered` keyed by template keys); the same digest again answers
its revision; a new digest the next revision; owner only; a settings save in flight waited for; the read refreshed last;
`message_pack_current` and `message_pack_at` (the worker only; null for an unknown revision or with no pack).
G6 `configure_message_connection`: its refusals, `live` refused outside production and taken in production, one row
per channel, owner only, the read refreshed (a disconnected channel leaves `channels`). O4 `entry_begin_email_send`: a
format 3 visitor's email begins only with its frozen reply-to, hers and the agency copy only with none (the version 2
arm waits for 073). All invented.
"""
import time
from copy import deepcopy

from tools.checks.sql_target import literal
from . import owed_message_pack
from .sql_public_read import PublicReadFixture
from .sql_settings_v3 import WEB
from .test_sql_owed_outbox_events import EventsFixture
from .owed_outbox import OutboxFixture

WORKER = 'abs_worker'
LOGINS = ('appointment_system_web_access', 'appointment_system_staff_access', 'appointment_system_worker_access',
          'appointment_system_backup_access', 'appointment_system_maintenance_access', 'appointment_system_public_read_access')


class PackFixture(OutboxFixture, PublicReadFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login(" + literal(WORKER) + ",'worker');")

    def statement(self, pack, reason='Synthetic pack'):
        return ('SELECT appointment_system.configure_message_pack(' + literal(pack) + '::jsonb,' +
                ('NULL' if reason is None else literal(reason)) + ');')

    def revision(self):
        return self.db.scalar('SELECT revision FROM appointment_system.public_read_state;')


class Pack(PackFixture):
    def test_every_refusal_writes_nothing(self):
        good = owed_message_pack.build()

        def changed(change, digest=True):
            pack = deepcopy(good)
            change(pack)
            return owed_message_pack.redigest(pack) if digest else pack

        cases = {
            'a missing key': changed(lambda p: p.pop('foot')),
            'an extra key': changed(lambda p: p.update(extra=1)),
            'not an object': [],
            'format 2': changed(lambda p: p.update(format=2)),
            'a digest not 64 hex': changed(lambda p: p.update(digest='A' * 64), digest=False),
            'a digest of other content': changed(lambda p: p.update(brand={'en': 'Changed'}), digest=False),
            'another site': changed(lambda p: p.update(site='https://other.example.test')),
            'a language missing': changed(lambda p: p.update(languages=['en'])),
            'an unknown language': changed(lambda p: p.update(languages=['en', 'hi', 'ta'])),
            'languages not a list': changed(lambda p: p.update(languages='en')),
            'a kind without a grid': changed(lambda p: p['kinds'][0].pop('grid')),
            'a kind to nobody': changed(lambda p: p['kinds'][0].update(to='everyone')),
            'a kind id with a digit': changed(lambda p: p['kinds'][0].update(id='booking2')),
            'kinds not a list': changed(lambda p: p.update(kinds={})),
            'an index entry naming a missing template': changed(lambda p: p['index'].update(
                {next(iter(p['index'])): ['missing.template']})),
            'an index key of another form': changed(lambda p: p['index'].update({'booking|fax|en|-': [next(iter(p['templates']))]})),
            'an empty index entry': changed(lambda p: p['index'].update({next(iter(p['index'])): []})),
            'registered for a missing template': changed(lambda p: p['registered'].update({'missing.template': {}})),
            'a registration not an object': changed(lambda p: p['registered'].update({next(iter(p['templates'])): []})),
            'over 1 MiB': changed(lambda p: p['brand'].update(en='x' * 1048600)),
        }
        before = self.revision()
        for name, pack in cases.items():
            with self.subTest(case=name):
                self.failed(self.statement(pack), 'P0422: invalid message pack')
        for reason in (None, 'ab', '  ab  ', 'x' * 501, 'line\nbreak'):
            with self.subTest(reason=reason):
                self.failed(self.statement(good, reason), 'P0422: invalid message pack reason')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_packs;'), '0')
        self.assertEqual(self.revision(), before)
        # A saved document before format 3 refuses any pack.
        version = self.db.scalar('SELECT policy_version FROM appointment_system.intake_settings;')
        older = self.db.scalar("SELECT version FROM appointment_system.booking_policies WHERE specification->'version'<>'3'::jsonb "
                               'ORDER BY version LIMIT 1;')
        if older:
            self.db.sql('UPDATE appointment_system.intake_settings SET policy_version=' + literal(older) + ';')
            self.addCleanup(self.db.sql, 'UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ';')
            self.failed(self.statement(good), 'P0422: settings version not supported here')
            self.db.sql('UPDATE appointment_system.intake_settings SET policy_version=' + literal(version) + ';')

    def test_revisions_the_same_digest_again_and_the_read_refreshed(self):
        first = owed_message_pack.build()
        # Connected channels: the read lists them once a pack exists, so the load's refresh shows.
        self.connect()
        self.mail()
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        before = self.revision()
        self.assertEqual(self.load(first, '  Synthetic pack  '), {'revision': 1, 'digest': first['digest']})
        self.assertNotEqual(self.revision(), before)
        saved = self.db.value("SELECT jsonb_build_object('pack',pack,'reason',reason,'digest',digest) FROM "
                              'appointment_system.message_packs WHERE revision=1;')
        self.assertEqual(saved, {'pack': first, 'reason': 'Synthetic pack', 'digest': first['digest']})
        refreshed = self.revision()
        self.assertEqual(self.load(first, 'Loaded again'), {'revision': 1, 'digest': first['digest']})
        self.assertEqual(self.revision(), refreshed)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_packs;'), '1')
        second = owed_message_pack.redigest(deepcopy(first) | {'brand': {'en': 'Second', 'hi': 'दूसरा'}})
        self.assertEqual(self.load(second), {'revision': 2, 'digest': second['digest']})
        # Back to the first content: a new revision (only the current digest is idempotent).
        self.assertEqual(self.load(first)['revision'], 3)
        # The readers: the worker only; the current pack and any recorded revision; null for an unknown one.
        current = self.db.value('SELECT appointment_system.message_pack_current();', role=WORKER)
        self.assertEqual((current['revision'], current['digest'], current['pack']), (3, first['digest'], first))
        self.assertEqual(self.db.value('SELECT appointment_system.message_pack_at(2);', role=WORKER)['pack'], second)
        self.assertIsNone(self.db.value('SELECT appointment_system.message_pack_at(9);', role=WORKER))
        for name in ('message_pack_current()', 'message_pack_at(integer)'):
            for login in LOGINS + ('public',):
                with self.subTest(function=name, login=login):
                    self.assertEqual(self.db.scalar('SELECT has_function_privilege(' + literal(login) + ",'appointment_system." + name +
                                                    "','EXECUTE');"), 't' if login == 'appointment_system_worker_access' else 'f')
        self.failed('SELECT appointment_system.message_pack_current();', 'permission denied', role=WEB)
        self.db.sql('DELETE FROM appointment_system.message_packs;')
        self.assertIsNone(self.db.value('SELECT appointment_system.message_pack_current();', role=WORKER))

    def test_owner_only_and_a_settings_save_waited_for(self):
        for login in LOGINS + ('public',):
            with self.subTest(login=login):
                self.assertEqual(self.db.scalar('SELECT has_function_privilege(' + literal(login) +
                                                ",'appointment_system.configure_message_pack(jsonb,text)','EXECUTE');"), 'f')
        thread = self.held('SELECT 1 FROM appointment_system.intake_settings WHERE singleton FOR UPDATE;', role='postgres', seconds=2)
        started = time.monotonic()
        self.assertEqual(self.load()['revision'], 1)
        waited = time.monotonic() - started
        thread.join()
        self.assertGreater(waited, 1.0)


class Connection(PackFixture):
    def connection(self, channel, state='ready', mode='practice', sender=None):
        return ('SELECT appointment_system.configure_message_connection(' + literal(channel) + ',' + literal(state) + ',' +
                literal(mode) + ',' + (literal(sender) if sender else 'NULL') + ');')

    def environment(self, value):
        before = self.db.scalar('SELECT environment FROM appointment_system.installation;')
        self.db.sql('UPDATE appointment_system.installation SET environment=' + literal(value) + ';')
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.installation SET environment=' + literal(before) + ';')

    def test_its_refusals_and_live_only_in_production(self):
        for arguments in (('email',), ('fax',), ('sms', 'pending'), ('sms', 'ready', 'test'), ('sms', 'ready', 'practice', 'two words'),
                          ('sms', 'ready', 'practice', 'X' * 21), ('sms', 'ready', 'live')):
            with self.subTest(arguments=arguments):
                self.failed(self.connection(*arguments), 'P0422: invalid message connection')
        self.assertNotEqual(self.db.scalar('SELECT environment FROM appointment_system.installation;'), 'production')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_connections;'), '0')
        self.environment('production')
        saved = self.db.value(self.connection('whatsapp', 'ready', 'live', '+919876543200'))
        self.assertEqual({key: saved[key] for key in ('channel', 'state', 'mode', 'sender')},
                         {'channel': 'whatsapp', 'state': 'ready', 'mode': 'live', 'sender': '+919876543200'})
        for login in LOGINS + ('public',):
            with self.subTest(login=login):
                self.assertEqual(self.db.scalar('SELECT has_function_privilege(' + literal(login) +
                                                ",'appointment_system.configure_message_connection(text,text,text,text)','EXECUTE');"), 'f')

    def test_one_row_per_channel_and_the_read_follows(self):
        self.load()
        self.mail()
        self.db.value(self.connection('sms', sender='EXMPLE'))
        self.db.value(self.connection('whatsapp'))
        read = self.answer()
        self.assertIn('sms', read['site']['channels'].get('booking_confirmation', []))
        revision = self.revision()
        changed = self.db.value(self.connection('sms', 'disconnected'))
        self.assertEqual((changed['state'], changed['sender']), ('disconnected', None))
        self.assertEqual(self.db.value("SELECT jsonb_agg(jsonb_build_array(channel,state) ORDER BY channel) FROM "
                                       'appointment_system.message_connections;'), [['sms', 'disconnected'], ['whatsapp', 'ready']])
        self.assertNotEqual(self.revision(), revision)
        after = self.answer()
        for kind, listed in after['site']['channels'].items():
            with self.subTest(kind=kind):
                self.assertNotIn('sms', listed)


class ReplyTo(EventsFixture):
    """O4: the format 3 arm of `entry_begin_email_send`."""

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.configure_worker_release('" + 'a' * 64 + "');")
        self.booking = self.paid(start=self.at('10:00', self.local_day(3)), email='visitor@example.test')['booking']
        self.meeting(self.booking, 1, 'ready')

    def claim(self, role):
        job = self.db.scalar('SELECT id FROM appointment_system.delivery_jobs WHERE booking_id=' + literal(self.booking) +
                             " AND kind='booking_ack' AND recipient_role=" + literal(role) + ';')
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()+interval '1 day' WHERE "
                    "appointment_system.is_email_job(kind,recipient_role) AND state IN ('pending','retry_wait');"
                    'UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp() WHERE id=' + literal(job) + ';')
        claimed = self.db.value('SELECT appointment_system.entry_claim_email_delivery();')
        self.assertEqual(claimed['id'], job)
        return claimed

    def begin(self, claimed, **reply):
        message = {'to': [claimed['destination']], 'subject': 'Synthetic', 'text': 'Synthetic',
                   'from': self.db.scalar("SELECT appointment_system.installation_value('sender.formatted');"),
                   'tags': self.db.value('SELECT appointment_system.mail_tags(' + literal(claimed['id']) + ',' +
                                         str(claimed['template_version']) + ');')} | reply
        return self.db.value('SELECT appointment_system.entry_begin_email_send(' + literal(claimed['id']) + ',' +
                             literal(claimed['lease_token']) + ',' + literal(message) + "::jsonb,'" + 'e' * 64 + "');")

    def test_the_visitor_s_email_only_with_its_frozen_reply_to(self):
        claimed = self.claim('customer')
        frozen = claimed['payload']['reply_to']
        installation = self.db.scalar("SELECT appointment_system.installation_value('sender.reply_to');")
        self.assertEqual(claimed['payload']['format'], 3)
        self.assertRegex(frozen, r'@')
        self.assertNotEqual(frozen, installation)
        self.assertIsNone(self.begin(claimed, reply_to=installation))
        self.assertIsNone(self.begin(claimed))
        self.assertIsNone(self.begin(claimed, reply_to=frozen.upper()))
        begun = self.begin(claimed, reply_to=frozen)
        self.assertEqual(begun['message_snapshot']['reply_to'], frozen)

    def test_hers_and_the_agency_copy_only_with_none(self):
        self.document['messages']['team_copy'] = True
        self.use(self.document)
        self.booking = self.paid(start=self.at('11:15', self.local_day(4)), order='order_two', payment='pay_two')['booking']
        self.db.sql("UPDATE appointment_system.meeting_events SET event_id='synthetic-event-first' WHERE event_id='synthetic-event-1';")
        self.meeting(self.booking, 1, 'ready', uid='synthetic-uid-0002@google.com')
        installation = self.db.scalar("SELECT appointment_system.installation_value('sender.reply_to');")
        for role in ('resource', 'agency'):
            with self.subTest(role=role):
                claimed = self.claim(role)
                self.assertEqual(claimed['payload']['format'], 3)
                self.assertIsNone(claimed['payload'].get('reply_to'))
                self.assertIsNone(self.begin(claimed, reply_to=installation))
                self.assertIsNone(self.begin(claimed, reply_to=None))
                begun = self.begin(claimed)
                self.assertNotIn('reply_to', begun['message_snapshot'])
