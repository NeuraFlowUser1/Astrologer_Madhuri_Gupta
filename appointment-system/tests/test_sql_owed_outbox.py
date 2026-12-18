"""Tests owed by P4 D1, D2, D3, D7 and D8 (chunk 03, lane T2): the outbox and its queueing rule on a real database (053,
065's `message_state`).

D1 `message_jobs`: the unique key, every column check, the guard (identity and frozen words fixed, the allowed state moves,
a finished row closed, the personal columns may be erased, deletes allowed) and its grants; D2 `message_state` for every
condition (parity with Python's `state_key`) and `message_template_keys`; D3 every `not_sent` reason in its order, the
switches skipped for codes and the team, `not_sent` and `held` rows never due; D7 the daily limit; D8 destinations and
languages. All invented.
"""
import json
import random
from itertools import product
from types import SimpleNamespace
from uuid import uuid4

from appointment_system import message_pack
from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import HER_WHATSAPP, VISITOR, OutboxFixture, digest

STATES = ('pending', 'held', 'processing', 'sent', 'delivery_unknown', 'failed', 'not_sent', 'suppressed')
ALLOWED = {('held', 'pending'), ('held', 'suppressed'), ('held', 'not_sent'), ('pending', 'processing'),
           ('pending', 'suppressed'), ('pending', 'not_sent'), ('processing', 'pending'), ('processing', 'sent'),
           ('processing', 'delivery_unknown'), ('processing', 'failed'), ('processing', 'not_sent'),
           ('processing', 'suppressed')}
CIPHER = 'c' * 120


def shaped(state):
    """The columns a row in `state` carries (the table's own checks)."""
    words = {'template_keys': ['booking.whatsapp.en.000000000000'], 'pack_revision': 1}
    return {'pending': words | {'next_attempt_at': '2026-12-08T10:00:00+00:00'},
            'held': words,
            'processing': words | {'next_attempt_at': '2026-12-08T10:00:00+00:00', 'lease_token': str(uuid4()),
                                   'lease_expires_at': '2026-12-08T10:01:30+00:00'},
            'sent': words | {'sent_at': '2026-12-08T10:00:05+00:00', 'provider_request_id': 'synthetic-request'},
            'not_sent': {'not_sent_reason': 'channel_off'}}.get(state, words) | {'state': state} | (
        {} if state == 'not_sent' else {'not_sent_reason': None})


def moved(state):
    """The SET list that moves a row to `state` with the columns that state needs."""
    lease = literal(str(uuid4()))
    return ('state=' + literal(state) + ',not_sent_reason=' + ("'channel_off'" if state == 'not_sent' else 'NULL') +
            ',sent_at=' + ('clock_timestamp()' if state == 'sent' else 'NULL') +
            ',next_attempt_at=' + ('clock_timestamp()' if state in ('pending', 'processing') else 'next_attempt_at') +
            (',lease_token=' + lease + ",lease_expires_at=clock_timestamp()+interval '90 seconds'" if state == 'processing'
             else ''))


class Table(OutboxFixture):
    """D1: the table, its checks, its guard and its grants."""

    def test_every_column_check_and_row_rule(self):
        booking = {'subject': 'booking', 'booking_id': str(uuid4()), 'recipient': 'visitor', 'channel': 'whatsapp',
                   'kind': 'booking'}
        code = {'subject': 'code', 'lane': 'verification_sms', 'kind': 'code', 'recipient': 'visitor', 'channel': 'sms',
                'event_key': 'challenge:' + str(uuid4()) + ':1'}
        cases = [({'subject': 'other'}, 'message_jobs_subject_check'),
                 ({'provider_id': 'Asha'}, 'message_jobs_provider_id_check'),
                 ({'provider_id': 'a' * 81}, 'message_jobs_provider_id_check'),
                 ({'revision': 0}, 'message_jobs_revision_check'),
                 ({'event_key': 'two words'}, 'message_jobs_event_key_check'),
                 ({'event_key': 'e' * 201}, 'message_jobs_event_key_check'),
                 ({'kind': 'team1'}, 'message_jobs_kind_check'), ({'kind': 'k' * 41}, 'message_jobs_kind_check'),
                 ({'recipient': 'owner'}, 'message_jobs_recipient_check'),
                 ({'channel': 'fax'}, 'message_jobs_channel_check'),
                 ({'lane': 'email'}, 'message_jobs_lane_check'),
                 ({'language': 'fr'}, 'message_jobs_language_check'),
                 ({'message_state': 'Online'}, 'message_jobs_message_state_check'),
                 ({'message_state': 'online+'}, 'message_jobs_message_state_check'),
                 ({'template_keys': []}, 'message_jobs_template_keys_check'),
                 ({'template_keys': ['k'] * 21}, 'message_jobs_template_keys_check'),
                 ({'snapshot': []}, 'message_jobs_snapshot_check'),
                 ({'values_ciphertext': 'c' * 99}, 'message_jobs_values_ciphertext_check'),
                 ({'values_ciphertext': 'c' * 8193}, 'message_jobs_values_ciphertext_check'),
                 ({'destination_digest': 'A' * 64}, 'message_jobs_destination_digest_check'),
                 ({'state': 'queued', 'not_sent_reason': None}, 'message_jobs_state_check'),
                 ({'not_sent_reason': 'bored'}, 'message_jobs_not_sent_reason_check'),
                 ({'delivery': 'bounced', 'provider_request_id': 'r'}, 'message_jobs_delivery_check'),
                 ({'attempts': -1}, 'message_jobs_attempts_check'),
                 ({'provider_request_id': 'a b'}, 'message_jobs_provider_request_id_check'),
                 ({'provider_request_id': 'r' * 201}, 'message_jobs_provider_request_id_check'),
                 ({'last_error_code': 'Upper'}, 'message_jobs_last_error_code_check'),
                 # The row rules.
                 (booking | {'booking_id': None}, 'message_jobs_subject_ids'),
                 (booking | {'request_id': str(uuid4())}, 'message_jobs_subject_ids'),
                 ({'subject': 'interest'}, 'message_jobs_subject_ids'),
                 ({'booking_id': str(uuid4())}, 'message_jobs_subject_ids'),
                 ({'channel': 'sms'}, 'message_jobs_team_by_email'),
                 (booking | {'channel': 'email'}, 'message_jobs_team_by_email'),
                 (code | {'lane': 'messages'}, 'message_jobs_code_lane'),
                 (booking | {'lane': 'verification_sms'}, 'message_jobs_code_lane'),
                 (code | {'kind': 'booking'}, 'message_jobs_code_lane'),
                 (code | {'channel': 'whatsapp'}, 'message_jobs_code_lane'),
                 (code | {'event_key': 'phone:1'}, 'message_jobs_code_lane'),
                 ({'not_sent_reason': None}, 'message_jobs_not_sent_reason'),
                 (shaped('held') | {'not_sent_reason': 'channel_off'}, 'message_jobs_not_sent_reason'),
                 (shaped('pending') | {'template_keys': None}, 'message_jobs_words'),
                 (shaped('held') | {'pack_revision': None}, 'message_jobs_words'),
                 (shaped('pending') | {'next_attempt_at': None}, 'message_jobs_due_time'),
                 (shaped('processing') | {'next_attempt_at': None}, 'message_jobs_due_time'),
                 (shaped('processing') | {'lease_expires_at': None}, 'message_jobs_lease'),
                 (shaped('processing') | {'lease_token': None, 'lease_expires_at': None}, 'message_jobs_lease'),
                 (shaped('sent') | {'sent_at': None}, 'message_jobs_sent_time'),
                 (shaped('failed') | {'sent_at': '2026-12-08T10:00:05+00:00'}, 'message_jobs_sent_time'),
                 (shaped('failed') | {'delivery': 'failed'}, 'message_jobs_report')]
        for changes, constraint in cases:
            with self.subTest(constraint=constraint, changes=sorted(changes)):
                row = {'id': str(uuid4()), 'subject': 'team', 'revision': 1, 'event_key': 'synthetic:' + uuid4().hex,
                       'kind': 'teamNotice', 'recipient': 'team', 'channel': 'email', 'lane': 'messages', 'language': 'en',
                       'message_state': '-', 'state': 'not_sent', 'not_sent_reason': 'channel_off', 'redirected': False,
                       'attempts': 0} | changes
                self.failed(self.insert_statement(row), 'constraint "' + constraint + '"')
        # Each shape is itself accepted, so every refusal above is the one change's.
        for state in STATES:
            self.insert(**shaped(state))
        self.insert(**booking, **shaped('pending'))
        self.insert(**code, **shaped('pending'), values_ciphertext=CIPHER, destination_digest=digest(VISITOR))
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_jobs;'), '10')

    def test_one_row_per_subject_revision_event_kind_recipient_and_channel(self):
        key = {'subject': 'team', 'event_key': 'daily_limit:2026-12-08', 'provider_id': None}
        self.insert(**key)
        # The key treats NULL ids as equal (NULLS NOT DISTINCT): a second team row with the same event is refused.
        self.failed(self.insert_statement({'id': str(uuid4()), 'revision': 1, 'kind': 'teamNotice', 'recipient': 'team',
                                           'channel': 'email', 'lane': 'messages', 'language': 'en', 'message_state': '-',
                                           'state': 'not_sent', 'not_sent_reason': 'cell_off', 'redirected': False,
                                           'attempts': 0} | key), 'constraint "message_jobs_one"')
        # Any part of the key differing makes another row.
        for change in ({'event_key': 'daily_limit:2026-12-09'}, {'revision': 2}, {'provider_id': 'asha'}):
            self.insert(**key | change)
        # The queueing rule writes the same row once and answers 0 the second time.
        self.everything()
        booking = str(uuid4())
        self.assertEqual(self.queue(booking=booking), 1)
        self.assertEqual(self.queue(booking=booking, destination='+919000000000', facts={'pay': 'direct'}), 0)
        self.assertEqual(self.only('booking_id=' + literal(booking))['digest'], digest(VISITOR))
        self.assertEqual(self.queue(booking=booking, channel='sms'), 1)
        self.assertEqual(self.queue(booking=booking, revision=2), 1)
        self.assertEqual(self.queue(booking=booking, event='payment_review:x'), 1)

    def test_identity_and_frozen_words_never_change(self):
        row = self.insert(**shaped('pending'), snapshot={'format': 3})
        changes = {'id': 'gen_random_uuid()', 'subject': "'code'", 'booking_id': 'gen_random_uuid()',
                   'request_id': 'gen_random_uuid()', 'provider_id': "'asha'", 'revision': '2', 'event_key': "'other'",
                   'kind': "'booking'", 'recipient': "'visitor'", 'channel': "'sms'", 'lane': "'verification_sms'",
                   'language': "'hi'", 'message_state': "'online'", 'template_keys': "ARRAY['other.sms.en.000000000000']",
                   'pack_revision': '2', 'created_at': "created_at-interval '1 second'"}
        for column, value in changes.items():
            with self.subTest(column=column):
                self.failed('UPDATE appointment_system.message_jobs SET ' + column + '=' + value + ' WHERE id=' + literal(row) +
                            ';', '23514: message job identity is immutable')

    def test_only_a_sender_s_state_moves_are_allowed(self):
        for old, new in product(STATES, STATES):
            if old == new:
                continue
            with self.subTest(old=old, new=new):
                row = self.insert(**shaped(old))
                statement = 'UPDATE appointment_system.message_jobs SET ' + moved(new) + ' WHERE id=' + literal(row) + ';'
                if (old, new) in ALLOWED:
                    self.db.sql(statement)
                    self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.message_jobs WHERE id=' +
                                                    literal(row) + ';'), new)
                else:
                    self.failed(statement, '23514: message job state cannot move this way')

    def test_values_snapshot_and_destination_are_frozen_but_may_be_erased(self):
        code = {'subject': 'code', 'lane': 'verification_sms', 'kind': 'code', 'recipient': 'visitor', 'channel': 'sms',
                'event_key': 'challenge:' + str(uuid4()) + ':1'}
        row = self.insert(**code, **shaped('pending'), values_ciphertext=CIPHER, snapshot={'format': 3},
                          destination_digest=digest(VISITOR))
        where = ' WHERE id=' + literal(row) + ';'
        self.failed("UPDATE appointment_system.message_jobs SET values_ciphertext=repeat('d',120)" + where,
                    '23514: message values are written once')
        self.failed("UPDATE appointment_system.message_jobs SET snapshot='{\"format\":3,\"x\":1}'" + where,
                    '23514: message facts are frozen')
        self.failed("UPDATE appointment_system.message_jobs SET destination_digest=repeat('a',64)" + where,
                    '23514: message destination is frozen')
        # The claim may set the destination it resolved (pending -> processing), nothing else may.
        self.db.sql("UPDATE appointment_system.message_jobs SET destination_digest=repeat('a',64),state='processing',"
                    "lease_token=gen_random_uuid(),lease_expires_at=clock_timestamp()+interval '90 seconds'" + where)
        # Erasure (retention, 055): the three personal columns set NULL, here on a row still processing.
        self.db.sql('UPDATE appointment_system.message_jobs SET values_ciphertext=NULL,snapshot=NULL,destination_digest=NULL' + where)
        self.assertEqual(self.only()['values'], None)
        # A held row's release may add the Meet to its facts (held -> pending), and only then.
        held = self.insert(**shaped('held'), booking_id=str(uuid4()), subject='booking', recipient='visitor',
                           channel='whatsapp', kind='booking', snapshot={'format': 3, 'booking': {'meet_url': None}})
        where = ' WHERE id=' + literal(held) + ';'
        self.failed("UPDATE appointment_system.message_jobs SET snapshot='{\"format\":3,\"booking\":{\"meet_url\":\"x\"}}'" + where,
                    '23514: message facts are frozen')
        self.db.sql("UPDATE appointment_system.message_jobs SET state='pending',next_attempt_at=clock_timestamp(),"
                    "snapshot='{\"format\":3,\"booking\":{\"meet_url\":\"https://meet.google.com/abc-defg-hij\"}}'" + where)

    def test_a_finished_row_is_closed_but_takes_a_report_an_erasure_and_a_delete(self):
        for state in ('sent', 'delivery_unknown', 'failed', 'not_sent', 'suppressed'):
            with self.subTest(state=state):
                row = self.insert(**shaped(state) | {'snapshot': {'format': 3}, 'destination_digest': digest(VISITOR),
                                                     'provider_request_id': 'synthetic-' + state})
                where = ' WHERE id=' + literal(row) + ';'
                for change in ('attempts=attempts+1', 'redirected=true', 'next_attempt_at=clock_timestamp()',
                               "last_error_code='message_other'", "provider_request_id='synthetic-other'",
                               'lease_token=gen_random_uuid(),lease_expires_at=clock_timestamp()'):
                    self.failed('UPDATE appointment_system.message_jobs SET ' + change + where,
                                '23514: a finished message job is closed')
                self.db.sql("UPDATE appointment_system.message_jobs SET delivery='delivered'" + where)
                self.db.sql('UPDATE appointment_system.message_jobs SET snapshot=NULL,destination_digest=NULL' + where)
                self.db.sql('DELETE FROM appointment_system.message_jobs' + where)
                self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.message_jobs' + where), '0')

    def test_no_grant_beyond_the_backup_login(self):
        tables = ('message_packs', 'message_connections', 'message_jobs', 'message_delivery_events')
        # Session 07 (plan section 4.4, MR-25): the logins are made here, so the matrix is the same in any order on a
        # shared target. The backup login reads through its one membership, `appointment_system_backup_access`
        # (`provision_login`, 058); every other login reads nothing.
        for login, purpose in (('abs_staff', 'staff'), ('abs_worker', 'worker'), ('abs_backup', 'backup'),
                               ('abs_maintenance', 'maintenance'), ('abs_journal', 'journal')):
            self.db.scalar('SELECT appointment_system.provision_login(' + literal(login) + ',' + literal(purpose) + ');')
        roles = self.db.sql("SELECT rolname FROM pg_roles WHERE rolname ~ '^(appointment_system_|abs_)' AND rolname<>"
                            "'appointment_system_owner' ORDER BY 1;").stdout.split()
        self.assertIn('appointment_system_web', roles)
        self.assertIn('abs_backup', roles)
        for table, role, privilege in product(tables, roles, ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')):
            expected = role in ('appointment_system_backup_access', 'abs_backup') and privilege == 'SELECT'
            with self.subTest(table=table, role=role, privilege=privilege):
                self.assertEqual(self.db.scalar('SELECT has_table_privilege(' + literal(role) + ',' +
                                                literal('appointment_system.' + table) + ',' + literal(privilege) + ');'),
                                 't' if expected else 'f')
        for table in tables:
            # Nothing granted to PUBLIC (grantee 0).
            self.assertEqual(self.db.scalar('SELECT count(*) FROM pg_class,aclexplode(relacl) a WHERE pg_class.oid=' +
                                            literal('appointment_system.' + table) + '::regclass AND a.grantee=0;'), '0')
        self.failed('SET ROLE appointment_system_web;SELECT count(*) FROM appointment_system.message_jobs;', 'permission denied')


class State(OutboxFixture):
    """D2: the index state of every kind and condition, and the template keys."""

    CONDITIONS = [('online', 'pay', {}), ('online', 'pay', {'pay': 'online'}), ('direct', 'pay', {'pay': 'direct'}),
                  ('self', 'other', {}), ('other', 'other', {'other': True}), ('birth', 'birth', {'birth': True}),
                  ('nobirth', 'birth', {'birth': False}), ('wa', 'wa', {'wa': True}), ('pair', 'pair', {'pair': True}),
                  ('ask', 'ask', {'ask': True}), ('email', 'email', {'email': True}), ('q', 'q', {'q': True}),
                  ('topics', 'topics', {'topics': True}), ('note', 'note', {'note': True}),
                  ('course', 'course', {'course': True}), ('nocourse', 'course', {'course': False}),
                  ('account+refused', 'form', {'form': 'refused'}), ('account+nokeys', 'form', {'form': 'nokeys'}),
                  ('account+mismatch', 'form', {'form': 'mismatch'}), ('meetwait', 'form', {'form': 'meetwait'}),
                  ('daylimit', 'form', {'form': 'daylimit'}), ('meet', 'meeting', {'meeting': 'google_meet'}),
                  ('phone', 'meeting', {'meeting': 'phone'}), ('visit', 'meeting', {'meeting': 'in_person'})]

    def state(self, states, facts):
        return self.db.scalar('SELECT appointment_system.message_state(' + literal(json.dumps(states)) + '::jsonb,' +
                              literal(json.dumps(facts)) + '::jsonb);')

    def test_every_condition_and_its_absence(self):
        for name, key, facts in self.CONDITIONS:
            with self.subTest(name=name, facts=facts):
                self.assertEqual(self.state([key], facts), name)
                self.assertEqual(self.state([], facts), '-')
                # Every other key listed: this condition is not among the names.
                others = self.state([k for k in message_pack.STATE_KEYS if k != key], facts)
                self.assertNotIn(name.split('+')[-1], others.split('+'))
        # A false or a missing fact holds none of the one-sided conditions; an unknown meeting or form holds none.
        for key, facts in (('wa', {'wa': False}), ('pair', {}), ('ask', {'ask': 'true'}), ('email', {'email': 1}),
                           ('form', {}), ('form', {'form': 'other'}), ('meeting', {'meeting': 'internal'}),
                           ('meeting', {})):
            with self.subTest(key=key, facts=facts):
                self.assertEqual(self.state([key], facts), '-')
        # Not an array of state keys: nothing holds.
        for states in ({'pay': True}, 'pay', None):
            self.assertEqual(self.state(states, {'pay': 'direct'}), '-')

    def test_joined_by_code_point_and_equal_to_python_on_every_combination(self):
        self.assertEqual(self.state(['pay', 'other', 'birth', 'meeting', 'wa'],
                                    {'pay': 'direct', 'other': True, 'birth': True, 'meeting': 'phone', 'wa': True}),
                         'birth+direct+other+phone+wa')
        generator = random.Random(53)
        cases = []
        for _ in range(400):
            states = [key for key in message_pack.STATE_KEYS if generator.random() < 0.5]
            facts = {'pay': generator.choice(['online', 'direct', None]), 'other': generator.choice([True, False, None]),
                     'form': generator.choice(list(message_pack.FORMS) + [None, 'other']),
                     'meeting': generator.choice(['google_meet', 'phone', 'in_person', 'internal', None])}
            facts |= {key: generator.choice([True, False, None]) for key in
                      ('birth', 'wa', 'pair', 'ask', 'email', 'q', 'topics', 'note', 'course')}
            facts = {key: value for key, value in facts.items() if value is not None}
            cases.append({'states': states, 'facts': facts})
        answers = self.db.value("SELECT jsonb_agg(appointment_system.message_state(c->'states',c->'facts') ORDER BY n) FROM "
                                'jsonb_array_elements(' + literal(cases) + '::jsonb) WITH ORDINALITY x(c,n);')
        expected = [message_pack.state_key(SimpleNamespace(states=tuple(case['states'])), case['facts']) for case in cases]
        self.assertEqual(answers, expected)
        self.assertGreater(len(set(expected)), 100)

    def test_template_keys_in_part_order_or_null(self):
        pack = owed_message_pack.build()
        entry = 'bookingTeacher|whatsapp|en|birth+online'
        keys = pack['index'][entry]
        self.assertGreater(len(keys), 1)

        def template_keys(pack_value, kind='bookingTeacher', channel='whatsapp', language='en', state='birth+online'):
            return self.db.value('SELECT to_jsonb(appointment_system.message_template_keys(' + literal(pack_value) + '::jsonb,' +
                                 ','.join(literal(v) for v in (kind, channel, language, state)) + '));')
        self.assertEqual(template_keys(pack), keys)
        reordered = json.loads(json.dumps(pack))
        reordered['index'][entry] = list(reversed(keys))
        self.assertEqual(template_keys(reordered), list(reversed(keys)))
        self.assertIsNone(template_keys(pack, state='online'))
        self.assertIsNone(template_keys(pack, language='fr'))
        self.assertIsNone(template_keys(pack, kind='nosuch'))
        missing = json.loads(json.dumps(pack))
        del missing['templates'][keys[-1]]
        self.assertIsNone(template_keys(missing))
        empty = json.loads(json.dumps(pack))
        empty['index'][entry] = []
        self.assertIsNone(template_keys(empty))


class Reasons(OutboxFixture):
    """D3: every `not_sent` reason at queue time, in its order; codes and the team follow no switch; never due."""

    def reason(self, **changes):
        written = self.queue(**changes)
        self.assertEqual(written, 1)
        row = self.only('booking_id=' + literal(self.last['booking'])) if self.last['booking'] else None
        return row

    def test_each_reason_in_its_order(self):
        off = self.spec(channels={'whatsapp': False, 'sms': True, 'email': True})
        spec = self.spec()
        cell = self.spec(grid=spec['messages']['grid'] | {'booking_confirmation': {'whatsapp': False, 'sms': True,
                                                                                 'email': True}})
        unregistered = owed_message_pack.build(unregistered=('booking|whatsapp|en|online',))
        steps = []
        steps.append(self.reason(spec=off))
        steps.append(self.reason(spec=cell))
        steps.append(self.reason(spec=spec))
        self.connect(state='disconnected')
        steps.append(self.reason(spec=spec))
        self.connect()
        steps.append(self.reason(spec=spec))
        self.load(unregistered)
        steps.append(self.reason(spec=spec))
        self.load()
        steps.append(self.reason(spec=spec, destination=None))
        steps.append(self.reason(spec=self.spec(daily_limit=None)))
        steps.append(self.reason(spec=spec))
        self.assertEqual([row['reason'] for row in steps],
                         ['channel_off', 'cell_off', 'not_connected', 'not_connected', 'message_pack_missing',
                          'template_unregistered', 'no_destination', 'daily_limit', None])
        for row in steps[:-1]:
            self.assertEqual((row['state'], row['keys'], row['pack'], row['due'], row['values']),
                             ('not_sent', None, None, None, None))
        last = steps[-1]
        self.assertEqual((last['state'], last['pack'], last['state_key'], last['digest']), ('pending', 2, 'online', digest(VISITOR)))
        self.assertEqual(last['keys'], owed_message_pack.build()['index']['booking|whatsapp|en|online'])
        self.assertIsNotNone(last['due'])
        # A limit that cannot be read is `daily_limit` with no team notice (there is no limit to name).
        self.assertEqual(self.jobs("subject='team'"), [])
        # The state key is recorded on every row, the not_sent ones too, once the pack names the kind.
        self.assertEqual([row['state_key'] for row in steps], ['-'] * 5 + ['online'] * 4)

    def test_every_way_the_words_are_missing_is_template_unregistered(self):
        self.connect()
        pack = owed_message_pack.build()
        body = next(key for key in pack['index']['booking|sms|en|online'] if pack['templates'][key]['part'] == 'body')
        no_entry = json.loads(json.dumps(pack))
        del no_entry['index']['booking|whatsapp|en|online']
        changed = json.loads(json.dumps(pack))
        changed['registered'][body]['sms']['digest'] = 'f' * 64
        no_channel = json.loads(json.dumps(pack))
        next(kind for kind in no_channel['kinds'] if kind['id'] == 'booking')['channels'] = ['email']
        cases = [(pack, {'kind': 'nosuch'}), (no_entry, {}), (changed, {'channel': 'sms'}), (no_channel, {})]
        for value, changes in cases:
            with self.subTest(changes=changes):
                self.load(owed_message_pack.redigest(value))
                row = self.reason(**changes)
                self.assertEqual((row['state'], row['reason']), ('not_sent', 'template_unregistered'))
        # The pack's own words for that state make the same row pending again.
        self.load(owed_message_pack.redigest(owed_message_pack.build()))
        self.assertEqual(self.reason(channel='sms')['state'], 'pending')
        # Email needs no registration (the team's notice: email only).
        self.mail()
        self.assertEqual(self.reason(subject='team', booking=None, kind='teamNotice', recipient='team', channel='email',
                                     grid='team', facts={'form': 'refused'}, destination='agency@example.test'), None)
        self.assertEqual(self.only("subject='team'")['state'], 'pending')

    def test_codes_and_the_team_follow_no_switch(self):
        self.everything()
        spec = self.spec(channels={'whatsapp': False, 'sms': False, 'email': False},
                         grid={cell: {'whatsapp': False, 'sms': False, 'email': False} for cell in
                               self.spec()['messages']['grid']})
        self.assertEqual(self.reason(spec=spec)['reason'], 'channel_off')
        self.assertEqual(self.queue(spec=spec, subject='team', booking=None, kind='teamNotice', recipient='team',
                                    channel='email', grid='team', facts={'form': 'nokeys'}, event='account:x',
                                    destination='agency@example.test'), 1)
        self.assertEqual(self.queue(spec=spec, subject='code', booking=None, kind='code', recipient='visitor', channel='sms',
                                    grid='security', facts={}, event='challenge:' + str(uuid4()) + ':1',
                                    values='c' * 120), 1)
        team, code = self.only("subject='team'"), self.only("subject='code'")
        self.assertEqual((team['state'], team['state_key'], team['lane']), ('pending', 'account+nokeys', 'messages'))
        self.assertEqual((code['state'], code['lane'], code['values']), ('pending', 'verification_sms', 'c' * 120))
        # The team's email needs the mail connection: without it (here inside a transaction put back at once), not_connected.
        answer = self.db.sql('BEGIN;DELETE FROM appointment_system.mail_connection;SELECT appointment_system.queue_team_notice('
                             "'refused',NULL,'account:y','{}'::jsonb);SELECT not_sent_reason FROM appointment_system.message_jobs "
                             "WHERE event_key='account:y';ROLLBACK;").stdout.split()
        self.assertEqual(answer, ['1', 'not_connected'])

    def test_not_sent_and_held_rows_are_never_due(self):
        self.everything()
        self.queue(spec=self.spec(channels={'whatsapp': False, 'sms': True, 'email': True}))
        self.queue(hold=True)
        rows = self.jobs()
        self.assertEqual(sorted(row['state'] for row in rows), ['held', 'not_sent'])
        self.assertEqual([row['due'] for row in rows], [None, None])
        self.assertIsNone(self.db.value("SELECT appointment_system.entry_claim_message_job('messages');"))
        self.assertEqual(self.jobs(), rows)
        # A due row beside them is the one claimed.
        self.db.sql("SELECT appointment_system.queue_team_notice('refused',NULL,'account:z','{}'::jsonb);")
        team = self.only("subject='team'")
        claimed = self.db.value("SELECT appointment_system.entry_claim_message_job('messages');")
        self.assertEqual(claimed['id'], self.db.scalar("SELECT id FROM appointment_system.message_jobs WHERE subject='team';"))
        self.assertEqual(team['state'], 'pending')
        self.assertEqual(sorted(row['state'] for row in self.jobs("subject<>'team'")), ['held', 'not_sent'])


class DailyLimit(OutboxFixture):
    """D7: the day's WhatsApp and SMS count and its limit."""

    def count(self):
        return int(self.db.scalar('SELECT appointment_system.message_day_count();'))

    def midnight(self):
        return self.db.scalar("SELECT (date_trunc('day',clock_timestamp() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE "
                              "'Asia/Kolkata')::text;")

    def test_counted_since_midnight_india_time_with_held_rows_and_not_codes(self):
        midnight = self.midnight()
        visitor = {'subject': 'booking', 'recipient': 'visitor', 'kind': 'booking'}
        counted = [('pending', 'whatsapp'), ('held', 'whatsapp'), ('processing', 'sms'), ('sent', 'sms'),
                   ('delivery_unknown', 'whatsapp'), ('failed', 'sms')]
        for state, channel in counted:
            self.insert(**visitor, **shaped(state), booking_id=str(uuid4()), channel=channel, created_at=midnight)
        self.assertEqual(self.count(), 6)
        for state in ('not_sent', 'suppressed'):
            self.insert(**visitor, **shaped(state), booking_id=str(uuid4()), channel='sms')
        self.insert(**shaped('pending'))                                    # the team's email
        self.insert(subject='code', lane='verification_sms', kind='code', recipient='visitor', channel='sms',
                    event_key='challenge:' + str(uuid4()) + ':1', **shaped('pending'))
        self.insert(**visitor, **shaped('sent'), booking_id=str(uuid4()), channel='sms',
                    created_at=self.db.scalar('SELECT (' + literal(midnight) + "::timestamptz-interval '1 microsecond')::text;"))
        self.assertEqual(self.count(), 6)

    def test_the_rest_of_the_day_is_not_sent_with_one_team_notice(self):
        self.everything()
        spec = self.spec(daily_limit=2)
        self.assertEqual([self.queue(spec=spec, channel=channel) for channel in ('whatsapp', 'sms')], [1, 1])
        self.queue(spec=spec, hold=True)
        self.queue(spec=spec, channel='sms')
        rows = self.jobs("subject='booking'")
        self.assertEqual([(row['state'], row['reason']) for row in rows],
                         [('pending', None), ('pending', None), ('not_sent', 'daily_limit'), ('not_sent', 'daily_limit')])
        team = self.only("subject='team'")
        day = self.db.scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYY-MM-DD');")
        self.assertEqual((team['event'], team['state'], team['state_key'], team['channel'], team['language']),
                         ('daily_limit:' + day, 'pending', 'daylimit', 'email', 'en'))
        self.assertEqual((team['snapshot']['notice'], team['snapshot']['limit']), ('daily_limit', 2))
        self.assertEqual(team['digest'], digest('agency@example.test'))
        # Emails and codes are never limited.
        self.mail()
        self.assertEqual(self.queue(spec=spec, subject='code', booking=None, kind='code', recipient='visitor', channel='sms',
                                    grid='security', facts={}, event='challenge:' + str(uuid4()) + ':1',
                                    values='c' * 120), 1)
        self.assertEqual(self.only("subject='code'")['state'], 'pending')
        # A row over the limit never goes later: not_sent is closed.
        over = rows[-1]
        self.failed("UPDATE appointment_system.message_jobs SET state='pending',not_sent_reason=NULL,next_attempt_at=clock_timestamp() "
                    "WHERE subject='booking' AND not_sent_reason='daily_limit' AND channel='sms';",
                    'message job state cannot move this way')
        self.assertEqual(over['state'], 'not_sent')


class Destinations(OutboxFixture):
    """D8: who each row goes to and in which language."""

    def test_her_phone_her_email_and_the_team_address(self):
        phones = [({'whatsapp': {'value': HER_WHATSAPP, 'shown': False}, 'phone': {'value': '+919876543211'}}, HER_WHATSAPP),
                  ({'whatsapp': {'value': '9876543210'}, 'phone': {'value': '+919876543211', 'shown': False}}, '+919876543211'),
                  ({'whatsapp': {'value': None}, 'phone': {'value': None}}, None), ({}, None),
                  ({'phone': {'value': '+0123'}}, None)]
        for contact, expected in phones:
            with self.subTest(contact=contact):
                self.assertEqual(self.db.scalar('SELECT appointment_system.message_her_phone(' + literal(contact) + '::jsonb);')
                                 or None, expected)
        seller = {'email': 'seller@example.test'}
        emails = [({'email': {'shown': True, 'value': 'asha@example.test'}}, seller, 'asha@example.test'),
                  ({'email': {'shown': False, 'value': 'asha@example.test'}}, seller, 'seller@example.test'),
                  ({'email': {'shown': True, 'value': None}}, seller, 'seller@example.test'),
                  ({'email': {'shown': True, 'value': 'asha@example.test'}}, {}, 'asha@example.test'),
                  ({}, {}, None), ({}, {'email': None}, None)]
        for contact, sold, expected in emails:
            with self.subTest(contact=contact, seller=sold):
                self.assertEqual(self.db.scalar('SELECT appointment_system.message_her_email(' + literal(contact) + '::jsonb,' +
                                                literal(sold) + '::jsonb);') or None, expected)
        # The team's address is the installation's agency address, lower-cased; one that is not an address is none.
        self.everything()
        self.db.sql("SELECT appointment_system.queue_team_notice('refused',NULL,'account:one','{}'::jsonb);")
        self.assertEqual(self.only("event_key='account:one'")['digest'], digest('agency@example.test'))
        answer = self.db.sql("BEGIN;UPDATE appointment_system.installation SET specification=jsonb_set(specification,"
                             "'{owners,agency_email}','\"Agency@Example.TEST\"') WHERE singleton;"
                             "SELECT appointment_system.queue_team_notice('refused',NULL,"
                             "'account:two','{}'::jsonb);SELECT destination_digest FROM appointment_system.message_jobs WHERE "
                             "event_key='account:two';UPDATE appointment_system.installation SET specification=jsonb_set(specification,"
                             "'{owners,agency_email}','\"not an address\"') WHERE singleton;SELECT appointment_system.queue_team_notice("
                             "'refused',NULL,'account:three','{}'::jsonb);SELECT not_sent_reason FROM appointment_system.message_jobs "
                             "WHERE event_key='account:three';ROLLBACK;")
        self.assertEqual(answer.stdout.split(), ['1', digest('agency@example.test'), '1', 'no_destination'])

    def test_a_booking_s_rows_go_to_the_visitor_s_mobile_and_her_number(self):
        self.everything()
        booking = self.paid()['booking']
        rows = self.of(booking)
        self.assertEqual([(row['kind'], row['recipient'], row['channel'], row['state']) for row in rows],
                         [('booking', 'visitor', 'sms', 'pending'), ('booking', 'visitor', 'whatsapp', 'held'),
                          ('bookingTeacher', 'her', 'sms', 'pending'), ('bookingTeacher', 'her', 'whatsapp', 'held')])
        digests = {(row['recipient'], row['channel']): row['digest'] for row in rows}
        self.assertEqual(digests, {('visitor', 'whatsapp'): digest(VISITOR), ('visitor', 'sms'): digest(VISITOR),
                                   ('her', 'whatsapp'): digest(HER_WHATSAPP), ('her', 'sms'): digest(HER_WHATSAPP)})
        # Her WhatsApp line gone: her phone line; neither: no destination for her rows, the visitor's unchanged.
        self.db.sql("UPDATE appointment_system.provider_profiles SET contact=jsonb_set(contact,'{whatsapp,value}','null') "
                    "WHERE provider_id='asha';")
        self.db.sql("SELECT appointment_system.queue_format3_booking(" + literal(booking) + "::uuid,'cancelled',NULL,'');")
        cancelled = {(row['recipient'], row['channel']): row for row in self.jobs("kind IN ('cancelled','cancelledTeacher')")}
        self.assertEqual(cancelled[('her', 'sms')]['digest'], digest('+919876543211'))
        self.db.sql("UPDATE appointment_system.provider_profiles SET contact=jsonb_set(contact,'{phone,value}','null') "
                    "WHERE provider_id='asha';")
        self.db.sql("SELECT appointment_system.queue_format3_booking(" + literal(booking) + "::uuid,'moved',NULL,'');")
        movedrows = {(row['recipient'], row['channel']): row for row in self.jobs("kind IN ('moved','movedTeacher')")}
        self.assertEqual([(movedrows[('her', c)]['state'], movedrows[('her', c)]['reason']) for c in ('whatsapp', 'sms')],
                         [('not_sent', 'no_destination')] * 2)
        self.assertEqual(movedrows[('visitor', 'sms')]['digest'], digest(VISITOR))

    def test_languages_the_booking_s_hers_now_else_frozen_else_first_and_the_team_english(self):
        self.everything()
        booking = self.paid()['booking']                                  # the page in Hindi, her language Hindi
        self.assertEqual({(row['recipient'], row['language']) for row in self.of(booking)}, {('visitor', 'hi'), ('her', 'hi')})
        # Hers now: the saved document's.
        self.use(self.document_with(message_language='en'), rows=False)
        self.db.sql('SELECT appointment_system.queue_format3_booking(' + literal(booking) + "::uuid,'cancelled',NULL,'');")
        self.assertEqual({(row['recipient'], row['language']) for row in self.jobs("kind LIKE 'cancelled%'")},
                         {('visitor', 'hi'), ('her', 'en')})
        # None saved now: the frozen one.
        document = self.document_with(message_language=None)
        document['languages'] = ['en', 'hi']
        self.use(document, rows=False)
        self.db.sql('SELECT appointment_system.queue_format3_booking(' + literal(booking) + "::uuid,'moved',NULL,'');")
        self.assertEqual({(row['recipient'], row['language']) for row in self.jobs("kind LIKE 'moved%'")},
                         {('visitor', 'hi'), ('her', 'hi')})
        # Neither: the document's first language (a booking copied without its frozen language, as postgres).
        copy = self.db.scalar(
            'WITH source AS (SELECT * FROM appointment_system.bookings WHERE id=' + literal(booking) + ') '
            "SELECT jsonb_build_object('frozen',service_snapshot->'message_language') FROM source;")
        self.assertEqual(json.loads(copy), {'frozen': 'hi'})
        answer = self.db.sql(
            "BEGIN;ALTER TABLE appointment_system.bookings DISABLE TRIGGER USER;"
            "UPDATE appointment_system.bookings SET service_snapshot=service_snapshot-'message_language' WHERE id=" +
            literal(booking) + ";ALTER TABLE appointment_system.bookings ENABLE TRIGGER USER;"
            "SELECT appointment_system.queue_format3_booking(" + literal(booking) + "::uuid,'payment_review',NULL,'payment_review:x');"
            "SELECT string_agg(language,',' ORDER BY channel) FROM appointment_system.message_jobs WHERE kind='paymentReview';ROLLBACK;")
        self.assertEqual(answer.stdout.split(), ['2', 'en,en'])
        # The team: English whatever the document says.
        self.db.sql("SELECT appointment_system.queue_team_notice('meetwait','asha','meet_waiting:x','{}'::jsonb);")
        self.assertEqual(self.only("subject='team'")['language'], 'en')
