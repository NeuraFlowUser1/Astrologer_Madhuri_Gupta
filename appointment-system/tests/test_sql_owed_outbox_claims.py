"""Tests owed by P4 D9 and D12 (chunk 03, lane T2): the frozen facts of each outbox subject and of a format 3 email claim,
and the catalogue and concurrency of 053's functions, on a real database.

D9 (format 3 part): the facts frozen at queue time for a booking (both recipients), the team and a code; `message_review`;
`message_email_payload` per kind and role (`pack_kind`, `state`, `language`, `pack_revision`); the payload built at the
first email claim and kept for its retries. The version 1/2 halves (byte-identical payloads; both claims diffed against
their earlier copies) wait for 073 (lane notes). D12: owner, `SECURITY DEFINER`, `search_path`, volatility and EXECUTE
grants of every function 053 makes or re-makes, as its latest definition declares them; two sessions (a checkout against a
pack load, a staff move against her Meet's release) finish without a deadlock. All invented.
"""
import re
from pathlib import Path
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import HER_WHATSAPP, VISITOR, digest
from .test_sql_owed_outbox_events import UID, EventsFixture

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
CREATE = re.compile(r'CREATE (?:OR REPLACE )?FUNCTION appointment_system\.([a-z0-9_]+)\(')
PATH = 'search_path=pg_catalog, appointment_system, pg_temp'


def definitions():
    """Every function's latest definition text, by (name, argument names), migrations in order (a later one wins)."""
    latest = {}
    for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')):
        text = path.read_text(encoding='utf-8')
        for match in CREATE.finditer(text):
            depth, index = 1, match.end()
            while depth:
                depth += {'(': 1, ')': -1}.get(text[index], 0)
                index += 1
            arguments = text[match.end():index - 1]
            names = tuple(part.split()[0] for part in re.split(r',\s*', arguments.strip()) if part.strip())
            tag = re.compile(r'AS (\$[A-Za-z_]*\$)').search(text, index)
            head = text[index:tag.start()]
            latest[(match.group(1), names)] = (path.name[:3], head)
    return latest


def granted(name):
    """Roles every migration grants EXECUTE on `name` (any form) to."""
    roles = set()
    for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')):
        for statement in re.findall(r'GRANT EXECUTE ON FUNCTION (.*?) TO ([a-z_, ]+);', path.read_text(encoding='utf-8'), re.S):
            if re.search(r'appointment_system\.' + name + r'\(', statement[0]):
                roles |= {role.strip() for role in statement[1].split(',')}
    return roles


class Frozen(EventsFixture):
    """D9: what each subject's row freezes, and the format 3 email payload."""

    def test_a_booking_s_rows_freeze_its_facts_hers_without_a_reply_to(self):
        booking = self.paid()['booking']
        visitor = self.only("booking_id=" + literal(booking) + " AND kind='booking' AND channel='sms'")['snapshot']
        her = self.only("booking_id=" + literal(booking) + " AND kind='bookingTeacher' AND channel='sms'")['snapshot']
        keys = {'format', 'booking', 'contact', 'paid_at', 'previous', 'ical_uid', 'change_kind', 'reply_to'}
        self.assertEqual((set(visitor), set(her)), (keys, keys))
        # Chunk 04 (W-3; RD-92, B3): the frozen booking adds the private link's epoch to booking_snapshot's keys (and the
        # booker's lines when kept, none here).
        self.assertEqual(visitor['booking'], self.db.value("SELECT appointment_system.booking_snapshot(id)||jsonb_build_object("
                                                           "'link_epoch',link_epoch) FROM appointment_system.bookings WHERE id=" +
                                                           literal(booking) + ';'))
        self.assertEqual(visitor['contact'], self.db.value("SELECT contact FROM appointment_system.provider_profiles WHERE provider_id='asha';"))
        self.assertIsNotNone(visitor['paid_at'])
        expected = self.db.scalar("SELECT appointment_system.message_her_email(contact,(SELECT service_snapshot->'seller' FROM "
                                  'appointment_system.bookings WHERE id=' + literal(booking) + ")) FROM "
                                  "appointment_system.provider_profiles WHERE provider_id='asha';") or None
        self.assertEqual((visitor['reply_to'], her['reply_to']), (expected, None))
        self.assertEqual((visitor['format'], visitor['previous'], visitor['change_kind']), (3, None, None))
        # Later changes to her lines and to the booking never reach a queued row.
        before = self.of(booking)
        self.db.sql("UPDATE appointment_system.provider_profiles SET contact=jsonb_set(contact,'{whatsapp,value}','\"+919800000000\"') "
                    "WHERE provider_id='asha';UPDATE appointment_system.bookings SET email='later@example.test' WHERE id=" +
                    literal(booking) + ';')
        self.assertEqual(self.of(booking), before)

    def test_the_team_s_and_a_code_s_facts(self):
        self.db.sql("SELECT appointment_system.queue_team_notice('meetwait','asha','meet_waiting:x',"
                    "'{\"booking_number\":\"12345678\",\"starts_at\":\"2026-12-10T04:30:00+00:00\",\"service_names\":{\"en\":\"First\"},"
                    "\"phone\":\"+919876543212\"}'::jsonb);")
        team = self.only("subject='team'")['snapshot']
        self.assertEqual(set(team), {'format', 'notice', 'provider', 'problem', 'at', 'booking_number', 'starts_at',
                                     'service_names', 'limit'})
        self.assertEqual((team['notice'], team['problem'], team['booking_number'], team['limit'], team['provider']['id']),
                         ('meet_waiting', None, '12345678', None, 'asha'))
        self.assertNotIn(VISITOR, str(team))
        challenge = str(uuid4())
        self.db.sql('INSERT INTO appointment_system.phone_code_challenges(id,context_id,phone,phone_digest,language,code_digest,'
                    'digest_key_id,expires_at,turnstile_at) VALUES(' + literal(challenge) + ',' + literal(self.place_context()) + ',' +
                    literal(VISITOR) + ',' + literal(digest(VISITOR)) + ",'hi'," + literal('d' * 64) +
                    ",'key1',clock_timestamp()+interval '10 minutes',clock_timestamp());")
        job = self.db.scalar('SELECT appointment_system.queue_phone_code_sms(' + literal(challenge) + "::uuid,repeat('c',120));")
        code = self.only("subject='code'")
        self.assertEqual(code['snapshot'], {'format': 3, 'challenge_id': challenge, 'language': 'hi'})
        self.assertEqual((code['event'], code['digest'], code['values'], code['language']),
                         ('challenge:' + challenge + ':1', digest(VISITOR), 'c' * 120, 'hi'))
        # The same send again answers its own row.
        self.assertEqual(self.db.scalar('SELECT appointment_system.queue_phone_code_sms(' + literal(challenge) +
                                        "::uuid,repeat('e',120));"), job)
        self.assertEqual(self.only("subject='code'")['values'], 'c' * 120)

    def test_a_review_is_frozen_only_from_its_own_key(self):
        for key, expected in (('pay_Synthetic01:amount_mismatch', {'payment_id': 'pay_Synthetic01', 'reason': 'amount_mismatch'}),
                              ('order_1:amount_mismatch', None), ('pay_1', None), ('pay_1:Upper', None), ('', None)):
            with self.subTest(key=key):
                self.assertEqual(self.db.value('SELECT appointment_system.message_review(' + literal(key) + ');'), expected)

    def payload(self, booking, kind, role, revision=1, payload=None, event=''):
        return self.db.value('SELECT appointment_system.message_email_payload(' + literal(booking) + '::uuid,' + str(revision) + ',' +
                             literal(kind) + ',' + literal(role) + ',' + literal(payload or {}) + '::jsonb,' + literal(event) + ');')

    def test_the_email_payload_names_the_pack_kind_state_language_and_revision(self):
        booking = self.paid()['booking']
        cases = [('booking_ack', 'customer', {}, 'booking', 'online', 'hi'),
                 ('booking_ack', 'resource', {}, 'bookingTeacher', 'birth+online', 'hi'),
                 ('booking_ack', 'agency', {}, 'bookingTeacher', 'birth+online', 'hi'),
                 ('booking_ack', 'customer', {'change_kind': 'rescheduled'}, 'moved', 'online', 'hi'),
                 ('booking_ack', 'resource', {'change_kind': 'rescheduled'}, 'movedTeacher', 'online', 'hi'),
                 ('booking_ack', 'customer', {'change_kind': 'contact_corrected'}, 'booking', 'online', 'hi'),
                 ('booking_ack', 'customer', {'change_kind': 'other'}, 'booking', 'online', 'hi'),
                 ('booking_cancelled', 'customer', {}, 'cancelled', 'online', 'hi'),
                 ('booking_cancelled', 'resource', {}, 'cancelledTeacher', 'online', 'hi'),
                 ('payment_review', 'resource', {}, 'paymentReview', '-', 'hi')]
        for kind, role, given, pack_kind, state, language in cases:
            with self.subTest(kind=kind, role=role, given=given):
                answer = self.payload(booking, kind, role, payload=given, event='pay_Synthetic01:late_capture')
                self.assertEqual((answer['pack_kind'], answer['state'], answer['language'], answer['pack_revision']),
                                 (pack_kind, state, language, 1))
                self.assertEqual('review' in answer, kind == 'payment_review')
                self.assertEqual(answer['change_kind'], given.get('change_kind') if given.get('change_kind') in
                                 ('rescheduled', 'contact_corrected') else None)
        self.assertEqual(self.payload(booking, 'payment_review', 'resource', event='pay_Synthetic01:late_capture')['review'],
                         {'payment_id': 'pay_Synthetic01', 'reason': 'late_capture'})
        # Her language follows her saved one now; without a pack the state and revision are none.
        self.use(self.document_with(message_language='en'), rows=False)
        self.assertEqual((self.payload(booking, 'booking_ack', 'resource')['language'],
                          self.payload(booking, 'booking_ack', 'customer')['language']), ('en', 'hi'))
        self.db.sql('DELETE FROM appointment_system.message_packs;')
        bare = self.payload(booking, 'booking_ack', 'customer')
        self.assertEqual((bare['pack_kind'], bare['state'], bare['pack_revision']), ('booking', None, None))
        self.assertIsNone(self.payload(str(uuid4()), 'booking_ack', 'customer'))

    def test_the_first_claim_builds_the_payload_and_a_retry_keeps_it(self):
        booking = self.paid()['booking']
        self.meeting(booking, 1, 'ready')
        ack = self.db.scalar("SELECT id FROM appointment_system.delivery_jobs WHERE booking_id=" + literal(booking) +
                             " AND kind='booking_ack' AND recipient_role='resource';")
        self.db.sql("UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp()+interval '1 day' WHERE "
                    "appointment_system.is_email_job(kind,recipient_role) AND state IN ('pending','retry_wait') AND id<>" + literal(ack) +
                    ";UPDATE appointment_system.delivery_jobs SET next_attempt_at=clock_timestamp() WHERE id=" + literal(ack) + ';')
        first = self.db.value('SELECT appointment_system.entry_claim_email_delivery();')
        self.assertEqual(first['id'], ack)
        built = first['payload']
        self.assertEqual((built['pack_kind'], built['state'], built['language'], built['pack_revision'], built['format']),
                         ('bookingTeacher', 'birth+online', 'hi', 1, 3))
        self.assertEqual(built['booking']['meet_url'], self.db.scalar(
            'SELECT meet_url FROM appointment_system.meeting_events WHERE booking_id=' + literal(booking) + ';'))
        self.assertEqual(built['ical_uid'], UID)
        # A retry after a first attempt: a later pack and her new language change nothing.
        self.db.sql("UPDATE appointment_system.delivery_jobs SET state='retry_wait',lease_token=NULL,lease_expires_at=NULL,"
                    'first_attempt_at=clock_timestamp(),next_attempt_at=clock_timestamp() WHERE id=' + literal(ack) + ';')
        self.load(owed_message_pack.redigest(owed_message_pack.build() | {'brand': {'synthetic': 'second'}}))
        self.use(self.document_with(message_language='en'), rows=False)
        again = self.db.value('SELECT appointment_system.entry_claim_email_delivery();')
        self.assertEqual((again['id'], again['attempts']), (ack, 2))
        self.assertEqual(again['payload'], built)


class Catalogue(EventsFixture):
    """D12: every function 053 makes or re-makes, as its latest definition declares it, and two sessions."""

    def test_owner_security_search_path_volatility_and_grants(self):
        latest = definitions()
        made = sorted(key for key, (migration, _) in latest.items() if any(
            key[0] == name for name in CREATE.findall((MIGRATIONS / '053_format_3_messages.sql').read_text(encoding='utf-8'))))
        self.assertGreater(len(made), 60)
        for name, arguments in made:
            migration, head = latest[(name, arguments)]
            with self.subTest(function=name, arguments=arguments, latest=migration):
                rows = self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('owner',pg_get_userbyid(proowner),'definer',prosecdef,"
                                     "'volatility',provolatile,'config',proconfig,'acl',(SELECT coalesce(jsonb_agg(DISTINCT CASE WHEN "
                                     "a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END),'[]'::jsonb) FROM aclexplode(coalesce(proacl,"
                                     "acldefault('f',proowner))) a WHERE a.privilege_type='EXECUTE'))),'[]'::jsonb) FROM pg_proc WHERE "
                                     "pronamespace='appointment_system'::regnamespace AND proname=" + literal(name) +
                                     ' AND coalesce(proargnames[1:pronargs],ARRAY[]::text[])=ARRAY(SELECT jsonb_array_elements_text(' +
                                     literal(list(arguments)) + '::jsonb));')
                self.assertEqual(len(rows), 1, rows)
                row = rows[0]
                self.assertEqual(row['owner'], 'appointment_system_owner')
                self.assertEqual(row['definer'], 'SECURITY DEFINER' in head)
                volatility = 'i' if 'IMMUTABLE' in head else 's' if 'STABLE' in head else 'v'
                self.assertEqual(row['volatility'], volatility)
                self.assertEqual(row['config'], [PATH])
                self.assertNotIn('PUBLIC', row['acl'])
                self.assertEqual(set(row['acl']) - {'appointment_system_owner'}, granted(name))

    def test_a_checkout_against_a_pack_load_and_a_move_against_her_meet(self):
        # The team's pack load holds its locks a while; a payment confirmation meanwhile finishes after it, no deadlock.
        self.db.sql('DELETE FROM appointment_system.message_packs;')
        thread, outcome = self.holding('SELECT appointment_system.configure_message_pack(' +
                                       literal(owed_message_pack.build()) + "::jsonb,'Synthetic pack');")
        booking = self.paid()['booking']
        self.committed(thread, outcome)
        states = {row['state'] for row in self.of(booking)}
        self.assertTrue(states <= {'pending', 'held'} or states == {'not_sent'}, states)
        # Her Meet released in one session while the staff move runs in another: no held row of the old revision remains.
        other = self.paid(order='order_two', payment='pay_two', start=self.at('11:00'))
        thread, outcome = self.holding("INSERT INTO appointment_system.meeting_events(booking_id,booking_revision,event_id,state,"
                                       "meet_url,ical_uid) VALUES(" + literal(other['booking']) + ",1,'synthetic-event-1','ready',"
                                       "'https://meet.google.com/abc-defg-hij'," + literal(UID) + ');')
        self.assertEqual(self.move(other, '10:00', day=self.local_day(3))['code'], 'rescheduled')
        self.committed(thread, outcome)
        self.assertEqual(self.jobs('booking_id=' + literal(other['booking']) + " AND revision=1 AND state='held'"), [])
        self.assertEqual({row['state'] for row in self.jobs('booking_id=' + literal(other['booking']) + ' AND revision=2')},
                         {'pending', 'held'})
