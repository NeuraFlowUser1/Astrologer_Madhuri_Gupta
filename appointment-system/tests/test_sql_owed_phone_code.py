"""Tests owed by P4 I1-I5 and O5's database half (chunk 03, lane T2): the visitor's phone code under 054, on a real database.

I1 the three tables (every check by name, PUBLIC revoked, only the backup login reads them, the website reaches them only
through its functions); I2 start, resend and check with every answer and limit, at their latest definitions (review (b):
the visitor's operation id answers a retry with the stored answer, wrong tries counted per context and number); I3 the code
SMS (past every switch and the daily limit, but only with the SMS connection, the pack and the `code` template; nothing kept
when it cannot be sent; one row per send; the claim closes expired, verified and replaced codes; the sealed code erased on
every outcome but a retry); I4 the grant (only its digest kept, bound to context, number and purpose, at most 30 minutes and
never past its context, used once by checkout in the booking's own transaction; a replayed verified check answers the same
sealed grant and revokes nothing; a code request waits on a checkout's context); I5 `api_phone_code_key` and a check after
a key rotation. Python makes every code, digest and grant; here they are stand-ins. All invented.
"""
import hashlib
import time
from threading import Thread
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import OutboxFixture
from .sql_settings_v3 import ABSENT, WEB
from .test_sql_owed_p3_direct_checkout import DirectFixture

PHONE = '+919876543212'
OTHER = '+919876543299'
SEALED = 's' * 120
TABLES = ('phone_code_challenges', 'phone_code_grants', 'phone_code_actions')


def hexed(text):
    return hashlib.sha256(text.encode()).hexdigest()


CODE, CODE2, WRONG = hexed('code-1'), hexed('code-2'), hexed('wrong')


class PhoneCodeFixture(OutboxFixture, DirectFixture):
    """Asha paid at the consultation, the owner's code switch on, SMS connected and the pack loaded."""

    def setUp(self):
        super().setUp()
        self.clear_codes()
        self.addCleanup(self.clear_codes)
        self.everything()
        self.go_direct('asha')
        self.no_accounts()
        self.document.setdefault('booking_verification', {})['sms'] = True
        self.use(self.document)

    def clear_codes(self):
        self.db.sql('TRUNCATE ' + ','.join('appointment_system.' + name for name in TABLES) + ';')

    def change(self, *path, value):
        target = self.document
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = value
        self.use(self.document)

    def start(self, context, phone=PHONE, *, operation=None, language='hi', turnstile='verified', code=CODE, key='key1',
              values='c' * 120):
        operation = operation or str(uuid4())
        self.last = operation
        return self.db.value('SELECT appointment_system.api_phone_code_start(' + literal(operation) + '::uuid,' + literal(context) +
                             '::uuid,' + literal(phone) + '::text,' + literal(language) + '::text,' + literal(turnstile) + '::text,' +
                             literal(code) + '::text,' + literal(key) + '::text,' + literal(values) + '::text);', role=WEB)

    def resend(self, context, challenge, *, operation=None, code=CODE2, key='key1', values='d' * 120):
        operation = operation or str(uuid4())
        return self.db.value('SELECT appointment_system.api_phone_code_resend(' + literal(operation) + '::uuid,' + literal(context) +
                             '::uuid,' + literal(challenge) + '::uuid,' + literal(code) + '::text,' + literal(key) + '::text,' +
                             literal(values) + '::text);', role=WEB)

    def check(self, context, challenge, code=CODE, *, operation=None, grant=None, sealed=SEALED):
        operation = operation or str(uuid4())
        return self.db.value('SELECT appointment_system.api_phone_code_check(' + literal(operation) + '::uuid,' + literal(context) +
                             '::uuid,' + literal(challenge) + '::uuid,' + literal(code) + '::text,' +
                             literal(grant or hexed(str(uuid4()))) + '::text,' + literal(sealed) + '::text);', role=WEB)

    def counts(self):
        return tuple(int(self.db.scalar('SELECT count(*) FROM appointment_system.' + name + ';'))
                     for name in TABLES + ('message_jobs',))

    def challenge(self, identifier):
        return self.db.value('SELECT to_jsonb(c) FROM appointment_system.phone_code_challenges c WHERE id=' + literal(identifier) + ';')

    def grant(self, digest):
        return self.db.value('SELECT to_jsonb(g) FROM appointment_system.phone_code_grants g WHERE digest=' + literal(digest) + ';')

    def sent(self, phone, count, age):
        """`count` earlier sends to `phone`, `age` ago (as postgres), each in a context of its own."""
        self.db.sql('INSERT INTO appointment_system.phone_code_actions(operation_id,context_id,challenge_id,action,input_digest,'
                    "phone_digest,sent,result,created_at) SELECT gen_random_uuid(),gen_random_uuid(),gen_random_uuid(),'start',"
                    + literal('e' * 64) + ',appointment_system.phone_code_digest(' + literal(phone) + "),true,'{}'::jsonb,"
                    'clock_timestamp()-' + literal(age) + '::interval FROM generate_series(1,' + str(count) + ');')

    def back(self, challenge, seconds=31):
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET last_code_at=last_code_at-interval '" + str(seconds) +
                    " seconds' WHERE id=" + literal(challenge) + ';')

    def verified(self, context, phone=PHONE):
        """A started and verified challenge; answers its grant's digest."""
        answer = self.start(context, phone)
        grant = hexed(str(uuid4()))
        self.assertEqual(self.check(context, answer['challenge'], grant=grant)['code'], 'verified')
        return grant


class Tables(PhoneCodeFixture):
    """I1."""

    def test_every_check_by_name(self):
        context = self.context()
        answer = self.start(context)
        challenge = answer['challenge']
        cases = [
            ("UPDATE appointment_system.phone_code_challenges SET verified_at=clock_timestamp() WHERE id=" + literal(challenge),
             'phone_code_challenges_verified'),
            ("UPDATE appointment_system.phone_code_challenges SET grant_digest=" + literal('a' * 64) + ' WHERE id=' + literal(challenge),
             'phone_code_challenges_verified'),
            ("UPDATE appointment_system.phone_code_challenges SET phone='9876543212' WHERE id=" + literal(challenge),
             'phone_code_challenges_phone_check'),
            ("UPDATE appointment_system.phone_code_challenges SET purpose='sign_in' WHERE id=" + literal(challenge),
             'phone_code_challenges_purpose_check'),
            ("UPDATE appointment_system.phone_code_challenges SET language='fr' WHERE id=" + literal(challenge),
             'phone_code_challenges_language_check'),
            ("UPDATE appointment_system.phone_code_challenges SET generation=4 WHERE id=" + literal(challenge),
             'phone_code_challenges_generation_check'),
            ("UPDATE appointment_system.phone_code_challenges SET attempts=6 WHERE id=" + literal(challenge),
             'phone_code_challenges_attempts_check'),
            ("UPDATE appointment_system.phone_code_challenges SET code_digest='ABC' WHERE id=" + literal(challenge),
             'phone_code_challenges_code_digest_check'),
            ("UPDATE appointment_system.phone_code_challenges SET digest_key_id='Key 1' WHERE id=" + literal(challenge),
             'phone_code_challenges_digest_key_id_check'),
            ("UPDATE appointment_system.phone_code_actions SET wrong=true WHERE operation_id=" + literal(self.last),
             'phone_code_actions_kind'),
            ("UPDATE appointment_system.phone_code_actions SET action='verify' WHERE operation_id=" + literal(self.last),
             'phone_code_actions_action_check'),
        ]
        for statement, constraint in cases:
            with self.subTest(constraint=constraint, statement=statement[:80]):
                self.failed(statement + ';', constraint)
        grant = hexed('grant')
        self.assertEqual(self.check(context, challenge, grant=grant)['code'], 'verified')
        cases = [
            ("UPDATE appointment_system.phone_code_grants SET consumed_request=gen_random_uuid() WHERE digest=" + literal(grant),
             'phone_code_grants_consumed'),
            ("UPDATE appointment_system.phone_code_grants SET consumed_at=clock_timestamp() WHERE digest=" + literal(grant),
             'phone_code_grants_consumed'),
            ("UPDATE appointment_system.phone_code_grants SET purpose='other' WHERE digest=" + literal(grant),
             'phone_code_grants_purpose_check'),
            ("UPDATE appointment_system.phone_code_grants SET digest='x' WHERE digest=" + literal(grant),
             'phone_code_grants_digest_check'),
        ]
        for statement, constraint in cases:
            with self.subTest(constraint=constraint, statement=statement[:80]):
                self.failed(statement + ';', constraint)
        # A grant is used by one booking only.
        request = str(uuid4())
        other = self.verified(self.context())
        self.db.sql('UPDATE appointment_system.phone_code_grants SET consumed_request=' + literal(request) +
                    ',consumed_at=clock_timestamp() WHERE digest=' + literal(grant) + ';')
        self.failed('UPDATE appointment_system.phone_code_grants SET consumed_request=' + literal(request) +
                    ',consumed_at=clock_timestamp() WHERE digest=' + literal(other) + ';', 'phone_code_grants_consumed_request_key')

    def test_only_the_backup_login_reads_them_and_nobody_writes(self):
        for table in TABLES:
            with self.subTest(table=table):
                grants = self.db.value("SELECT coalesce(jsonb_agg(DISTINCT grantee||':'||privilege_type),'[]'::jsonb) FROM "
                                       "information_schema.role_table_grants WHERE table_schema='appointment_system' AND table_name="
                                       + literal(table) + " AND grantee NOT IN ('appointment_system_owner','postgres');")
                self.assertEqual(grants, ['appointment_system_backup_access:SELECT'])
                self.failed('SELECT 1 FROM appointment_system.' + table + ';', 'permission denied', role=WEB)
        # The website reaches them through its four functions only; the helpers have no grant.
        for name in ('api_phone_code_start', 'api_phone_code_resend', 'api_phone_code_check', 'api_phone_code_key'):
            with self.subTest(function=name):
                self.assertEqual(self.db.scalar("SELECT bool_and(has_function_privilege('appointment_system_web_access',p.oid,'EXECUTE') "
                                                "AND NOT has_function_privilege('public',p.oid,'EXECUTE')) FROM pg_proc p WHERE "
                                                "pronamespace='appointment_system'::regnamespace AND proname=" + literal(name) + ';'), 't')
        for name in ('phone_code_refusal', 'lock_phone_code_context', 'phone_code_waiting', 'queue_phone_code_sms'):
            with self.subTest(function=name):
                self.assertEqual(self.db.scalar("SELECT bool_or(has_function_privilege('appointment_system_web_access',p.oid,'EXECUTE')) "
                                                "FROM pg_proc p WHERE pronamespace='appointment_system'::regnamespace AND proname=" +
                                                literal(name) + ';'), 'f')


class StartResendCheck(PhoneCodeFixture):
    """I2 and O5 (I1, M2)."""

    def test_a_start_answers_the_waiting_code_and_a_retry_the_same(self):
        context = self.context()
        operation = str(uuid4())
        answer = self.start(context, operation=operation)
        self.assertEqual(set(answer), {'code', 'challenge', 'expires_at', 'resend_at', 'sends_left', 'tries_left', 'job'})
        self.assertEqual((answer['code'], answer['challenge'], answer['sends_left'], answer['tries_left']),
                         ('code_sent', operation, 2, 5))
        row = self.challenge(operation)
        self.assertEqual((row['phone'], row['phone_digest'], row['generation'], row['attempts'], row['language'], row['purpose']),
                         (PHONE, hexed(PHONE), 1, 0, 'hi', 'direct_booking'))
        self.assertEqual(self.db.scalar("SELECT expires_at-last_code_at=interval '10 minutes' FROM appointment_system.phone_code_challenges "
                                        'WHERE id=' + literal(operation) + ';'), 't')
        self.assertNotIn(PHONE, str(answer))
        before = self.counts()
        # The same operation again answers what it answered, even with a stale or missing Turnstile verdict.
        for verdict in ('verified', None, 'refused'):
            self.assertEqual(self.start(context, operation=operation, turnstile=verdict), answer)
        self.assertEqual(self.counts(), before)
        # The same id for another number, another language, another context or another action: a conflict.
        self.assertEqual(self.start(context, OTHER, operation=operation), {'code': 'request_conflict'})
        self.assertEqual(self.start(context, operation=operation, language='en'), {'code': 'request_conflict'})
        self.assertEqual(self.start(self.context(), operation=operation), {'code': 'request_conflict'})
        self.assertEqual(self.resend(context, operation, operation=operation), {'code': 'request_conflict'})
        self.assertEqual(self.check(context, operation, operation=operation), {'code': 'request_conflict'})
        # A new operation for the same live challenge is answered again without a new SMS.
        again = self.start(context)
        self.assertEqual(again, {key: value for key, value in answer.items() if key != 'job'})
        self.assertEqual(self.counts()[0::3], (before[0], before[3]))
        # An operation id that is already another challenge's id (its own action gone): a conflict, and the context's
        # live challenge is not ended by it.
        self.db.sql('DELETE FROM appointment_system.phone_code_actions WHERE operation_id=' + literal(operation) + ';')
        before = self.counts()
        self.assertEqual(self.start(context, OTHER, operation=operation), {'code': 'request_conflict'})
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.challenge(operation)['expires_at'], row['expires_at'])

    def test_refusals_before_a_send_keep_nothing(self):
        context = self.context()
        before = self.counts()
        cases = [({'turnstile': None}, 'turnstile_required'), ({'turnstile': 'unavailable'}, 'turnstile_required'),
                 ({'phone': '9876543212'}, 'invalid_request'), ({'phone': None}, 'invalid_request'),
                 ({'language': 'fr'}, 'invalid_request'), ({'code': 'ABC'}, 'invalid_request'), ({'key': 'Key 1'}, 'invalid_request'),
                 ({'values': 'c' * 99}, 'invalid_request'), ({'values': 'c' * 8193}, 'invalid_request'),
                 ({'operation': '00000000-0000-0000-0000-000000000000'}, 'invalid_request')]
        for changes, code in cases:
            with self.subTest(changes=str(changes)[:60]):
                changes = dict(changes)
                phone = changes.pop('phone', PHONE)
                self.assertEqual(self.start(context, phone, **changes), {'code': code})
        self.assertEqual(self.start(str(uuid4())), {'code': 'context_expired'})
        ended = self.context()
        self.db.sql("UPDATE appointment_system.checkout_contexts SET created_at=clock_timestamp()-interval '1 hour',"
                    "expires_at=clock_timestamp()-interval '1 second' WHERE id=" + literal(ended) + ';')
        self.assertEqual(self.start(ended), {'code': 'context_expired'})
        # A language the document does not offer, and the owner's switch off.
        self.change('languages', value=['hi'])
        self.assertEqual(self.start(context, language='en'), {'code': 'invalid_request'})
        self.change('booking_verification', 'sms', value=False)
        self.assertEqual(self.start(context), {'code': 'code_unavailable'})
        self.assertEqual(self.counts(), before)

    def test_resend_waits_counts_and_stops_at_three(self):
        context = self.context()
        challenge = self.start(context)['challenge']
        wait = self.resend(context, challenge)
        self.assertEqual(wait['code'], 'code_wait')
        self.assertTrue(1 <= wait['retry_after'] <= 30, wait)
        self.back(challenge)
        second = self.resend(context, challenge, code=CODE2, key='key2')
        self.assertEqual((second['code'], second['sends_left'], second['tries_left']), ('code_sent', 1, 5))
        row = self.challenge(challenge)
        self.assertEqual((row['generation'], row['code_digest'], row['digest_key_id']), (2, CODE2, 'key2'))
        # A wrong try is not reset by a resend.
        self.assertEqual(self.check(context, challenge, WRONG), {'code': 'code_wrong', 'tries_left': 4})
        self.back(challenge)
        third = self.resend(context, challenge)
        self.assertEqual((third['code'], third['sends_left'], third['tries_left']), ('code_sent', 0, 4))
        self.back(challenge)
        before = self.counts()
        self.assertEqual(self.resend(context, challenge), {'code': 'code_sends_used'})
        self.assertEqual(self.counts(), before)
        # A challenge of another context, an unknown one, or one a later start replaced: expired.
        self.assertEqual(self.resend(self.context(), challenge), {'code': 'code_expired'})
        self.assertEqual(self.resend(context, str(uuid4())), {'code': 'code_expired'})
        later = self.start(context, OTHER)['challenge']
        self.assertEqual(self.resend(context, challenge), {'code': 'code_expired'})
        self.assertEqual(self.check(context, challenge, CODE2), {'code': 'code_expired'})
        self.assertLessEqual(self.db.value('SELECT extract(epoch FROM expires_at-clock_timestamp()) FROM '
                                           'appointment_system.phone_code_challenges WHERE id=' + literal(challenge) + ';'), 0)
        self.assertEqual(self.challenge(later)['generation'], 1)

    def test_wrong_tries_per_challenge_and_per_context_and_number(self):
        context = self.context()
        challenge = self.start(context)['challenge']
        for left in (4, 3, 2, 1, 0):
            self.assertEqual(self.check(context, challenge, WRONG), {'code': 'code_wrong', 'tries_left': left})
        self.assertEqual(self.check(context, challenge, CODE), {'code': 'code_tries_used'})
        self.back(challenge)
        self.assertEqual(self.resend(context, challenge), {'code': 'code_tries_used'})
        # Five wrong in 10 minutes for this number in this context also refuse a new start here …
        self.assertEqual(self.start(context), {'code': 'code_tries_used'})
        # … but not in another context for the same number (nobody locks another visitor out), nor another number here.
        self.assertEqual(self.start(self.context())['code'], 'code_sent')
        self.assertEqual(self.start(context, OTHER)['code'], 'code_sent')
        # Ten minutes later the tries no longer count.
        self.db.sql("UPDATE appointment_system.phone_code_actions SET created_at=created_at-interval '10 minutes 1 second' WHERE wrong;")
        self.assertEqual(self.start(context)['code'], 'code_sent')

    def test_an_expired_code(self):
        context = self.context()
        challenge = self.start(context)['challenge']
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET expires_at=clock_timestamp()-interval '1 second';")
        self.assertEqual(self.check(context, challenge, CODE), {'code': 'code_expired'})
        self.assertEqual(self.challenge(challenge)['attempts'], 0)
        # Expired, a start makes a new challenge with a new SMS.
        before = self.counts()
        self.assertEqual(self.start(context)['code'], 'code_sent')
        self.assertEqual(self.counts()[0], before[0] + 1)

    def test_the_number_s_and_the_website_s_limits(self):
        self.sent(PHONE, 5, '59 minutes')
        before = self.counts()
        self.assertEqual(self.start(self.context()), {'code': 'code_limit_reached'})
        self.assertEqual(self.counts(), before)
        self.db.sql("UPDATE appointment_system.phone_code_actions SET created_at=created_at-interval '2 minutes';")
        self.assertEqual(self.start(self.context())['code'], 'code_sent')                    # 6 today, none this hour
        self.db.sql('TRUNCATE appointment_system.phone_code_actions;')
        self.sent(PHONE, 10, '23 hours')
        self.assertEqual(self.start(self.context()), {'code': 'code_limit_reached'})
        self.db.sql("UPDATE appointment_system.phone_code_actions SET created_at=created_at-interval '1 hour 1 second';")
        self.assertEqual(self.start(self.context())['code'], 'code_sent')
        # The website's own limit, in a rolling 24 hours, for every number together.
        self.db.sql('TRUNCATE appointment_system.phone_code_actions;')
        self.change('messages', 'code_daily_limit', value=3)
        for index in range(3):
            self.sent('+91987654330' + str(index), 1, '23 hours 59 minutes')
        self.assertEqual(self.start(self.context()), {'code': 'code_limit_reached'})
        self.db.sql("UPDATE appointment_system.phone_code_actions SET created_at=created_at-interval '1 minute 1 second';")
        self.assertEqual(self.start(self.context())['code'], 'code_sent')
        # A resend counts the same limits.
        context = self.context()
        challenge = self.start(context, OTHER)['challenge']
        self.change('messages', 'code_daily_limit', value=2)
        self.back(challenge)
        self.assertEqual(self.resend(context, challenge), {'code': 'code_limit_reached'})

    def test_six_racing_starts_for_one_number_send_exactly_five(self):
        contexts = [self.context() for _ in range(6)]
        answers = [None] * 6

        def run(index):
            answers[index] = self.start(contexts[index])['code']
        threads = [Thread(target=run, args=(index,)) for index in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        self.assertEqual(sorted(answers), ['code_limit_reached'] + ['code_sent'] * 5)
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.phone_code_actions WHERE sent;'), '5')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.message_jobs WHERE subject='code';"), '5')


class CodeSMS(PhoneCodeFixture):
    """I3."""

    def code_rows(self):
        return self.jobs("subject='code'")

    def test_past_every_switch_and_the_daily_limit(self):
        self.change('messages', 'channels', 'sms', value=False)
        self.change('messages', 'channels', 'whatsapp', value=True)
        self.change('messages', 'daily_limit', value=1)
        self.queue()
        self.queue()
        self.assertEqual(sorted((row['state'], row['reason']) for row in self.jobs("subject='booking'")),
                         [('not_sent', 'daily_limit'), ('pending', None)])
        context = self.context()
        answer = self.start(context)
        self.assertEqual(answer['code'], 'code_sent')
        row = self.only('id=' + literal(answer['job']))
        self.assertEqual((row['subject'], row['event'], row['kind'], row['channel'], row['lane'], row['state'], row['values'],
                          row['digest'], row['language']),
                         ('code', 'challenge:' + answer['challenge'] + ':1', 'code', 'sms', 'verification_sms', 'pending',
                          'c' * 120, hexed(PHONE), 'hi'))
        self.back(answer['challenge'])
        second = self.resend(context, answer['challenge'])
        self.assertEqual(self.only('id=' + literal(second['job']))['event'],
                         'challenge:' + answer['challenge'] + ':2')
        self.assertEqual(len(self.code_rows()), 2)

    def test_nothing_is_kept_when_it_cannot_be_sent(self):
        for name, undo in (('sms not connected', lambda: self.connect('sms', state='disconnected')),
                           ('only whatsapp', lambda: self.db.sql("DELETE FROM appointment_system.message_connections WHERE channel='sms';")),
                           ('no pack', lambda: self.db.sql('DELETE FROM appointment_system.message_packs;'))):
            with self.subTest(case=name):
                self.everything()
                undo()
                context = self.context()
                before = self.counts()
                self.assertEqual(self.start(context), {'code': 'code_unavailable'})
                self.assertEqual(self.counts(), before)
        # The code template not registered.
        self.db.sql('DELETE FROM appointment_system.message_packs;')
        self.everything(owed_message_pack.build(unregistered=('code|sms|hi|-',)))
        before = self.counts()
        self.assertEqual(self.start(self.context()), {'code': 'code_unavailable'})
        self.assertEqual(self.counts(), before)

    def claim(self):
        return self.db.value("SELECT appointment_system.entry_claim_message_job('verification_sms');")

    def test_the_claim_closes_expired_verified_and_replaced_codes(self):
        context = self.context()
        first = self.start(context)
        self.back(first['challenge'])
        second = self.resend(context, first['challenge'])
        # The first send is replaced by the second.
        claimed = self.claim()
        self.assertEqual((claimed['id'], claimed['destination'], claimed['values_ciphertext'], claimed['kind']),
                         (second['job'], PHONE, 'd' * 120, 'code'))
        replaced = self.only('id=' + literal(first['job']))
        self.assertEqual((replaced['state'], replaced['error'], replaced['values']), ('suppressed', 'message_code_replaced', None))
        self.assertEqual(self.only('id=' + literal(second['job']))['state'], 'processing')
        # A retry keeps the sealed code; sent erases it.
        lease = claimed['lease_token']
        self.assertEqual(self.db.scalar('SELECT appointment_system.entry_finish_message_job(' + literal(second['job']) + ',' + literal(lease) +
                                        "::uuid,'retry',NULL,'provider_busy',NULL);"), 't')
        self.assertEqual(self.only('id=' + literal(second['job']))['values'], 'd' * 120)
        self.db.sql('UPDATE appointment_system.message_jobs SET next_attempt_at=clock_timestamp() WHERE id=' + literal(second['job']) + ';')
        claimed = self.claim()
        self.assertEqual(self.db.scalar('SELECT appointment_system.entry_finish_message_job(' + literal(claimed['id']) + ',' +
                                        literal(claimed['lease_token']) + "::uuid,'sent','req-synthetic-1',NULL,NULL);"), 't')
        row = self.only('id=' + literal(second['job']))
        self.assertEqual((row['state'], row['values']), ('sent', None))
        # Verified before it is claimed, or expired: suppressed with the code dropped.
        verified_in = self.context()
        verified = self.start(verified_in, OTHER)
        self.assertEqual(self.check(verified_in, verified['challenge'])['code'], 'verified')
        expired = self.start(self.context(), '+919876543288')
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET expires_at=clock_timestamp()-interval '1 second' WHERE id=" +
                    literal(expired['challenge']) + ';')
        self.assertIsNone(self.claim())
        for answer in (verified, expired):
            row = self.only('id=' + literal(answer['job']))
            self.assertEqual((row['state'], row['error'], row['values']), ('suppressed', 'message_code_expired', None))


class Grant(PhoneCodeFixture):
    """I4, I5 and O5 (I1, M3)."""

    def test_a_right_code_issues_a_bound_grant_once(self):
        context = self.context()
        challenge = self.start(context)['challenge']
        operation, grant = str(uuid4()), hexed('grant-1')
        answer = self.check(context, challenge, operation=operation, grant=grant)
        self.assertEqual(set(answer), {'code', 'expires_at', 'grant_sealed'})
        self.assertEqual((answer['code'], answer['grant_sealed']), ('verified', SEALED))
        row = self.grant(grant)
        self.assertEqual((row['context_id'], row['challenge_id'], row['phone'], row['purpose'], row['consumed_request'], row['revoked_at']),
                         (context, challenge, PHONE, 'direct_booking', None, None))
        self.assertEqual(self.db.scalar("SELECT abs(extract(epoch FROM expires_at-(created_at+interval '30 minutes')))<1 "
                                        'FROM appointment_system.phone_code_grants '
                                        'WHERE digest=' + literal(grant) + ';'), 't')
        self.assertEqual(self.challenge(challenge)['grant_digest'], grant)
        # The grant itself is never kept: only its digest, and the sealed copy in the action for a retry.
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.phone_code_actions WHERE result->>'grant_sealed'=" +
                                        literal(SEALED) + ';'), '1')
        # The same operation retried with a new grant (Python makes one per request): the same sealed grant, nothing revoked.
        self.assertEqual(self.check(context, challenge, operation=operation, grant=hexed('grant-2'), sealed='t' * 120), answer)
        self.assertIsNone(self.grant(hexed('grant-2')))
        self.assertIsNone(self.grant(grant)['revoked_at'])
        # Another operation after the challenge is verified: expired.
        self.assertEqual(self.check(context, challenge), {'code': 'code_expired'})
        # A grant digest already used: a conflict.
        other = self.context()
        second = self.start(other)['challenge']
        self.assertEqual(self.check(other, second, grant=grant), {'code': 'request_conflict'})
        self.assertIsNone(self.challenge(second)['verified_at'])

    def test_never_past_its_context_and_a_new_start_revokes_it(self):
        context = self.context()
        self.db.sql("UPDATE appointment_system.checkout_contexts SET expires_at=clock_timestamp()+interval '5 minutes' WHERE id=" +
                    literal(context) + ';')
        grant = self.verified(context)
        self.assertEqual(self.db.scalar('SELECT g.expires_at=c.expires_at FROM appointment_system.phone_code_grants g JOIN '
                                        'appointment_system.checkout_contexts c ON c.id=g.context_id WHERE digest=' + literal(grant) + ';'),
                         't')
        self.assertEqual(self.start(context, OTHER)['code'], 'code_sent')
        self.assertIsNotNone(self.grant(grant)['revoked_at'])

    def booked(self, context, grant, phone=PHONE, days=2, local='10:00'):
        draft = self.direct_draft(days, local, context=context, phone=phone, phone_grant=ABSENT if grant is None else grant)
        return draft, self.reserve(draft, account=False)

    def test_checkout_takes_only_its_own_live_grant_once(self):
        self.assertTrue(self.promised('asha', 'asha-first')['phone_code'])
        mine = self.context()
        cases = {'none': (mine, None), 'malformed': (mine, 'x')}
        other_number = self.verified(mine, OTHER)
        cases['another number'] = (mine, other_number)
        theirs = self.context()
        cases['another context'] = (mine, self.verified(theirs))
        for name, prepare in (('expired', "expires_at=clock_timestamp()-interval '1 second'"), ('revoked', 'revoked_at=clock_timestamp()'),
                              ('consumed', 'consumed_request=gen_random_uuid(),consumed_at=clock_timestamp()')):
            context = self.context()
            grant = self.verified(context)
            self.db.sql('UPDATE appointment_system.phone_code_grants SET ' + prepare + ' WHERE digest=' + literal(grant) + ';')
            cases[name] = (context, grant)
        for name, (context, grant) in cases.items():
            with self.subTest(case=name):
                before = self.bookings()
                _, answer = self.booked(context, grant)
                self.assertEqual(answer, {'code': 'phone_code_required'})
                self.assertEqual(self.bookings(), before)
        context = self.context()
        grant = self.verified(context)
        draft, answer = self.booked(context, grant, days=3)
        self.assertEqual(answer['code'], 'reserved', answer)
        row = self.grant(grant)
        self.assertEqual(row['consumed_request'], draft['request'])
        self.assertIsNotNone(row['consumed_at'])
        self.assertTrue(self.booking(answer['booking_id'])['service_snapshot']['promise']['phone_code'])
        # A second checkout on the same grant is refused.
        _, again = self.booked(context, grant, days=4)
        self.assertEqual(again, {'code': 'phone_code_required'})

    def test_a_code_request_waits_on_a_checkout_s_context(self):
        context = self.context()
        grant = self.verified(context)
        thread = self.held('SELECT 1 FROM appointment_system.checkout_contexts WHERE id=' + literal(context) + ' FOR UPDATE;',
                           role='postgres', seconds=2)
        started = time.monotonic()
        answer = self.start(context, OTHER)
        elapsed = time.monotonic() - started
        thread.join()
        self.assertEqual(answer['code'], 'code_sent')
        self.assertGreater(elapsed, 1.0)
        self.assertIsNotNone(self.grant(grant)['revoked_at'])

    def test_the_key_of_the_latest_code_for_its_own_context_only(self):
        context = self.context()
        challenge = self.start(context, key='key1')['challenge']
        key = 'SELECT appointment_system.api_phone_code_key({},{});'
        self.assertEqual(self.db.scalar(key.format(literal(context) + '::uuid', literal(challenge) + '::uuid'), role=WEB), 'key1')
        self.assertEqual(self.db.scalar(key.format(literal(self.context()) + '::uuid', literal(challenge) + '::uuid'), role=WEB), '')
        self.back(challenge)
        self.resend(context, challenge, code=CODE2, key='key2')
        self.assertEqual(self.db.scalar(key.format(literal(context) + '::uuid', literal(challenge) + '::uuid'), role=WEB), 'key2')
        # The earlier code no longer matches; the latest, digested with the new key, does.
        self.assertEqual(self.check(context, challenge, CODE), {'code': 'code_wrong', 'tries_left': 4})
        self.assertEqual(self.check(context, challenge, CODE2)['code'], 'verified')
