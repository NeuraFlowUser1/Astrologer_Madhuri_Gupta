"""Chunk 04 lane K (plan chunk-04 §7 B3; build map 11 §6, §8 row 079; RD-92): "My booking" by one-time code, on a real
database.

The four lookup functions with the phone code's rows (purpose `booking_lookup`): the start answer is the same whether
or not the number has bookings, every start queues its message (the claim sends nothing for a number with no bookings)
and counts as a send either way, so no answer, limit or work tells them apart; the channel is SMS when SMS can send
`lookupCode`, else email to the address on the number's most recent confirmed booking (never a hold, a lapsed hold or
one awaiting review), pinned on the challenge and sent only while it is still the number's address, else
`lookup_unavailable` with nothing stored; an email grant reaches only the bookings carrying both the number and that
address, so a booking made with another person's number (or a mistyped one) shows its maker only his own; the phone
code's limits (30 seconds, three sends, five tries, ten minutes, five codes an hour per number), counted apart from the
booking code's, the website's daily budget too; Turnstile; the context binds the challenge, the key and the grant; an
SMS grant lists all its number's bookings (upcoming first, then earlier and cancelled), never the note, the
preparation, the age, the booker or the phone; a lookup and a booking code in one context never end each other, and
checkout never takes a lookup grant; the name-and-phone lookup answers `lookup_by_code` under `lookup: code`; the
lookup's rows are message traces (366 days); the two columns; the grants (security review 04: H1, M1, L1). Python's
digests and grants are stand-ins here. All invented.
"""
import hashlib
import json
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import digest as destination_digest
from .sql_settings_v3 import WEB
from .test_sql_owed_phone_code import CODE, CODE2, OTHER, PHONE, PhoneCodeFixture, WRONG, hexed

WORDS = {'en': '{code} opens your bookings. Never share {code}.', 'hi': '{code} से आपकी बुकिंग खुलेगी। {code} किसी को न बताएँ।'}
NOTE_WORDS = 'Private note about the visit'
KEPT = '2032-12-31T00:00:00Z'  # a receipt kept past the copies' consultations (bookings_check2)
LATER = '2030-01-01T00:00:00Z'  # a booking made after the fixture's (booking_lookup_email takes the most recent)


def pin(address):
    """booking_lookup_pin: sha-256 of the address in lower case (the stand-ins have no surrounding spaces)."""
    return hashlib.sha256(address.lower().encode()).hexdigest()


def lookup_pack(channels=('sms', 'email'), *, registered=True):
    """The test pack with the `lookupCode` kind on `channels` (W's builder makes the real one)."""
    pack = owed_message_pack.build()
    pack['kinds'].append({'id': 'lookupCode', 'to': 'visitor', 'channels': list(channels), 'grid': 'security', 'states': []})
    for language in pack['languages']:
        if 'sms' in channels:
            key, item = owed_message_pack.template('lookupCode', 'sms', 'body', language, WORDS[language])
            pack['templates'][key] = item
            pack['index']['lookupCode|sms|' + language + '|-'] = [key]
            if registered:
                pack['registered'][key] = {'whatsapp': None, 'sms': {'flow_id': 'flow' + key[-10:], 'digest': item['submit_digest']}}
        if 'email' in channels:
            keys, found = owed_message_pack._email('lookupCode', language, WORDS[language], reply='none')
            pack['templates'].update(found)
            pack['index']['lookupCode|email|' + language + '|-'] = keys
    return owed_message_pack.redigest(pack)


class LookupFixture(PhoneCodeFixture):
    """Asha's booking for PHONE (made through checkout), SMS connected, the mail connection, the lookup kind loaded."""

    def setUp(self):
        super().setUp()
        self.load(lookup_pack())
        self.epoch = self.db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')
        # Booked with the "are you a person" check (the phone code's switch off for this one booking), then switched on.
        self.change('booking_verification', 'sms', value=False)
        self.first = self.booked()['booking']
        self.change('booking_verification', 'sms', value=True)
        self.db.sql("UPDATE appointment_system.bookings SET email='meera@example.test',preparation=" +
                    literal({'notes': NOTE_WORDS}) + '::jsonb WHERE id=' + literal(self.first) + ';')

    def lookup_start(self, context, phone=PHONE, *, operation=None, language='en', turnstile='verified', code=CODE, key='key1',
                     values='c' * 120):
        operation = operation or str(uuid4())
        self.last = operation
        return self.db.value('SELECT appointment_system.api_booking_lookup_start(' + literal(operation) + '::uuid,' +
                             literal(context) + '::uuid,' + literal(phone) + '::text,' + literal(language) + '::text,' +
                             literal(turnstile) + '::text,' + literal(code) + '::text,' + literal(key) + '::text,' +
                             literal(values) + '::text);', role=WEB)

    def lookup_resend(self, context, challenge, *, operation=None, code=CODE2, key='key1', values='d' * 120):
        return self.db.value('SELECT appointment_system.api_booking_lookup_resend(' + literal(operation or str(uuid4())) +
                             '::uuid,' + literal(context) + '::uuid,' + literal(challenge) + '::uuid,' + literal(code) +
                             '::text,' + literal(key) + '::text,' + literal(values) + '::text);', role=WEB)

    def lookup_key(self, context, challenge):
        return self.db.value('SELECT to_jsonb(appointment_system.api_booking_lookup_key(' + literal(context) + '::uuid,' +
                             literal(challenge) + '::uuid));', role=WEB)

    def lookup_check(self, context, challenge, code=CODE, *, operation=None, grant=None):
        return self.db.value('SELECT appointment_system.api_booking_lookup_check(' + literal(operation or str(uuid4())) +
                             '::uuid,' + literal(context) + '::uuid,' + literal(challenge) + '::uuid,' + literal(code) +
                             '::text,' + literal(grant or hexed(str(uuid4()))) + '::text,' + literal('s' * 120) + '::text);', role=WEB)

    def lookup_list(self, context, grant, request=None, cursor=(None, None, None, None)):
        values = [literal(context) + '::uuid', literal(grant) + '::text', literal(self.epoch) + '::uuid',
                  (literal(request) if request else 'NULL') + '::uuid', (literal(cursor[0]) if cursor[0] else 'NULL') + '::timestamptz',
                  (str(cursor[1]) if cursor[1] is not None else 'NULL') + '::integer',
                  (literal(cursor[2]) if cursor[2] else 'NULL') + '::timestamptz', (literal(cursor[3]) if cursor[3] else 'NULL') + '::uuid']
        return self.db.value('SELECT appointment_system.api_booking_lookup_list(' + ','.join(values) + ');', role=WEB)

    def granted(self, context, phone=PHONE):
        answer = self.lookup_start(context, phone)
        grant = hexed(str(uuid4()))
        self.assertEqual(self.lookup_check(context, answer['challenge'], grant=grant)['code'], 'verified')
        return grant

    def lookup_jobs(self):
        return self.jobs("kind='lookupCode'")

    def claim(self):
        return self.db.value("SELECT appointment_system.entry_claim_message_job('verification_sms');")

    def request_of(self, booking):
        return self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')

    def lookup_sent(self, phone, count, age):
        """`count` earlier lookup sends to `phone`, `age` ago, each in a context of its own (PhoneCodeFixture.sent's
        rows are the booking code's)."""
        self.db.sql('INSERT INTO appointment_system.phone_code_actions(purpose,operation_id,context_id,challenge_id,action,'
                    "input_digest,phone_digest,sent,result,created_at) SELECT 'booking_lookup',gen_random_uuid(),gen_random_uuid(),"
                    "gen_random_uuid(),'start'," + literal('e' * 64) + ',appointment_system.phone_code_digest(' + literal(phone) +
                    "),true,'{}'::jsonb,clock_timestamp()-" + literal(age) + '::interval FROM generate_series(1,' + str(count) + ');')

    def disconnect_sms(self):
        self.db.sql("DELETE FROM appointment_system.message_connections WHERE channel='sms';")


def public(answer):
    """The start answer without what differs between any two starts (the challenge and its instants)."""
    return {key: value for key, value in answer.items() if key not in ('challenge', 'expires_at', 'resend_at', 'job')}


class Enumeration(LookupFixture):
    def test_the_answer_and_the_counted_send_are_the_same_with_or_without_bookings(self):
        with_bookings = self.lookup_start(self.context(), PHONE)
        without = self.lookup_start(self.context(), OTHER)
        self.assertEqual(public(with_bookings), public(without))
        self.assertEqual(public(with_bookings), {'code': 'code_sent', 'channel': 'sms', 'sends_left': 2, 'tries_left': 5})
        # Both starts queue their message (the same work in the request either way, security review 04 L1); the claim
        # sends only the one for the number with bookings, and closes the other unsent.
        self.assertIn('job', with_bookings)
        self.assertIn('job', without)
        self.assertEqual([(job['channel'], job['lane'], job['recipient'], job['digest'], job['state']) for job in self.lookup_jobs()],
                         [('sms', 'verification_sms', 'visitor', destination_digest(phone), 'pending') for phone in (PHONE, OTHER)])
        claimed = self.claim()
        self.assertEqual((claimed['kind'], claimed['destination']), ('lookupCode', PHONE))
        self.assertIsNone(self.claim())
        dropped = self.only("kind='lookupCode' AND destination_digest=" + literal(destination_digest(OTHER)))
        self.assertEqual((dropped['state'], dropped['reason'], dropped['values']), ('not_sent', 'no_destination', None))
        self.assertEqual(self.db.scalar('SELECT string_agg(sent::text,\',\' ORDER BY created_at) FROM appointment_system.phone_code_actions;'),
                         'true,true')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.phone_code_challenges WHERE purpose='booking_lookup' "
                                        "AND channel='sms';"), '2')
        # The per-number limit is reached at the same count for both numbers.
        for phone in (PHONE, OTHER):
            self.lookup_sent(phone, 4, '1 minute')
            with self.subTest(phone=phone):
                self.assertEqual(self.lookup_start(self.context(), phone), {'code': 'code_limit_reached'})

    def test_a_check_and_a_resend_answer_alike_too(self):
        answers = []
        for phone in (PHONE, OTHER):
            context = self.context()
            challenge = self.lookup_start(context, phone)['challenge']
            wrong = self.lookup_check(context, challenge, WRONG)
            self.back(challenge)
            resent = public(self.lookup_resend(context, challenge))
            answers.append((wrong, resent))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(answers[0][0], {'code': 'code_wrong', 'tries_left': 4})


class Channels(LookupFixture):
    def test_by_email_when_sms_cannot_send_to_the_latest_booking_s_address(self):
        later = self.copy(self.first, email='meera.new@example.test', created_at='2030-01-01T00:00:00Z')
        self.copy(self.first, email=None, created_at='2031-01-01T00:00:00Z')
        self.disconnect_sms()
        answer = self.lookup_start(self.context(), PHONE)
        self.assertEqual(public(answer)['channel'], 'email')
        job = self.only("kind='lookupCode'")
        self.assertEqual((job['channel'], job['lane'], job['digest']),
                         ('email', 'verification_sms', destination_digest('meera.new@example.test')))
        self.assertEqual(self.challenge(answer['challenge'])['destination_digest'], pin('meera.new@example.test'))
        claimed = self.claim()
        self.assertEqual((claimed['channel'], claimed['kind'], claimed['destination']), ('email', 'lookupCode', 'meera.new@example.test'))
        self.assertTrue(later)

    def test_an_unregistered_sms_words_or_a_pack_without_sms_choose_email(self):
        for pack in (lookup_pack(registered=False), lookup_pack(('email',))):
            self.load(pack)
            self.assertEqual(self.lookup_start(self.context(), OTHER)['channel'], 'email')

    def test_by_email_a_number_whose_bookings_hold_no_address_gets_the_same_answer_and_nothing(self):
        self.db.sql('UPDATE appointment_system.bookings SET email=NULL;')
        self.disconnect_sms()
        answer = self.lookup_start(self.context(), PHONE)
        self.assertEqual(public(answer), {'code': 'code_sent', 'channel': 'email', 'sends_left': 2, 'tries_left': 5})
        # Queued like every start, with no address: nothing is pinned and the claim sends it nowhere.
        self.assertEqual((self.only("kind='lookupCode'")['digest'], self.challenge(answer['challenge'])['destination_digest']),
                         (None, None))
        self.assertIsNone(self.claim())
        job = self.only("kind='lookupCode'")
        self.assertEqual((job['state'], job['reason']), ('not_sent', 'no_destination'))

    def test_neither_channel_is_lookup_unavailable_and_nothing_is_kept(self):
        self.disconnect_sms()
        self.db.sql('DELETE FROM appointment_system.mail_connection;')
        before = self.counts()
        self.assertEqual(self.lookup_start(self.context(), PHONE), {'code': 'lookup_unavailable'})
        self.assertEqual(self.counts(), before)
        self.mail()
        self.load(lookup_pack(('sms',)))
        self.assertEqual(self.lookup_start(self.context(), PHONE), {'code': 'lookup_unavailable'})
        self.db.sql('DELETE FROM appointment_system.message_packs;')
        self.assertEqual(self.lookup_start(self.context(), PHONE), {'code': 'lookup_unavailable'})

    def test_a_resend_after_the_channel_stopped_is_lookup_unavailable(self):
        context = self.context()
        challenge = self.lookup_start(context, PHONE)['challenge']
        self.back(challenge)
        self.disconnect_sms()
        self.assertEqual(self.lookup_resend(context, challenge), {'code': 'lookup_unavailable'})

    def test_queueing_reads_the_challenge_s_own_channel(self):
        context = self.context()
        self.lookup_start(context, PHONE)
        challenge = self.db.scalar("SELECT id FROM appointment_system.phone_code_challenges WHERE purpose='booking_lookup';")
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET channel='email' WHERE id=" + literal(challenge) + ';')
        self.db.sql('DELETE FROM appointment_system.mail_connection;')
        self.assertIsNone(self.db.value('SELECT to_jsonb(appointment_system.queue_phone_code_sms(' + literal(challenge) +
                                        "::uuid,'" + 'e' * 120 + "'));"))


class Limits(LookupFixture):
    def test_the_phone_code_s_waits_sends_tries_and_expiry(self):
        context = self.context()
        challenge = self.lookup_start(context, PHONE)['challenge']
        wait = self.lookup_resend(context, challenge)
        self.assertEqual(wait['code'], 'code_wait')
        self.assertTrue(1 <= wait['retry_after'] <= 30)
        for sends_left in (1, 0):
            self.back(challenge)
            self.assertEqual(self.lookup_resend(context, challenge)['sends_left'], sends_left)
        self.back(challenge)
        self.assertEqual(self.lookup_resend(context, challenge), {'code': 'code_sends_used'})
        self.assertEqual(len(self.lookup_jobs()), 3)
        for tries_left in (4, 3, 2, 1, 0):
            self.assertEqual(self.lookup_check(context, challenge, WRONG), {'code': 'code_wrong', 'tries_left': tries_left})
        self.assertEqual(self.lookup_check(context, challenge, CODE2), {'code': 'code_tries_used'})
        self.assertEqual(self.lookup_resend(context, challenge), {'code': 'code_tries_used'})
        context = self.context()
        challenge = self.lookup_start(context, PHONE)['challenge']
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET expires_at=clock_timestamp()-interval '1 second' WHERE id=" +
                    literal(challenge) + ';')
        self.assertEqual(self.lookup_check(context, challenge), {'code': 'code_expired'})

    def test_turnstile_retries_and_conflicts(self):
        context = self.context()
        before = self.counts()
        self.assertEqual(self.lookup_start(context, PHONE, turnstile=None), {'code': 'turnstile_required'})
        self.assertEqual(self.counts(), before)
        operation = str(uuid4())
        first = self.lookup_start(context, PHONE, operation=operation)
        self.assertEqual(self.lookup_start(context, PHONE, operation=operation, turnstile=None), first)
        self.assertEqual(self.lookup_start(context, OTHER, operation=operation), {'code': 'request_conflict'})
        # A booking code's operation id is not a lookup's.
        self.assertEqual(self.start(context, PHONE, operation=operation), {'code': 'request_conflict'})
        # The live challenge is answered again, with no new message.
        again = self.lookup_start(context, PHONE)
        self.assertEqual((again['challenge'], len(self.lookup_jobs())), (first['challenge'], 1))
        for bad in ({'language': 'fr'}, {'phone': '98765'}, {'code': 'x'}, {'values': 'short'}, {'key': 'Key 1'}):
            with self.subTest(bad=bad):
                self.assertEqual(self.lookup_start(self.context(), **bad), {'code': 'invalid_request'})
        self.assertEqual(self.lookup_start(self.context(), PHONE, language='hi-Latn'), {'code': 'invalid_request'})
        self.assertEqual(self.lookup_start(str(uuid4()), PHONE), {'code': 'context_expired'})


class Binding(LookupFixture):
    def test_the_context_binds_the_challenge_the_key_and_the_grant(self):
        context, stranger = self.context(), self.context()
        challenge = self.lookup_start(context, PHONE)['challenge']
        self.assertEqual(self.lookup_key(context, challenge), 'key1')
        self.assertIsNone(self.lookup_key(stranger, challenge))
        self.assertEqual(self.lookup_check(stranger, challenge), {'code': 'code_expired'})
        self.assertEqual(self.lookup_resend(stranger, challenge), {'code': 'code_expired'})
        grant = hexed(str(uuid4()))
        verified = self.lookup_check(context, challenge, grant=grant)
        self.assertEqual(verified['code'], 'verified')
        row = self.grant(grant)
        self.assertEqual((row['purpose'], row['phone'], row['context_id']), ('booking_lookup', PHONE, context))
        self.assertEqual(self.lookup_list(stranger, grant), {'code': 'lookup_expired'})
        self.assertEqual(self.lookup_list(context, hexed('unknown')), {'code': 'lookup_expired'})
        self.assertEqual(len(self.lookup_list(context, grant)['items']), 1)
        # Not used up by a list; ended by its time.
        self.assertEqual(len(self.lookup_list(context, grant)['items']), 1)
        self.db.sql("UPDATE appointment_system.phone_code_grants SET expires_at=clock_timestamp()-interval '1 second' WHERE digest=" +
                    literal(grant) + ';')
        self.assertEqual(self.lookup_list(context, grant), {'code': 'lookup_expired'})

    def test_a_lookup_and_a_booking_code_in_one_context_never_end_each_other(self):
        context = self.context()
        booking_challenge = self.start(context, PHONE)['challenge']
        lookup_challenge = self.lookup_start(context, PHONE)['challenge']
        # The booking code still checks (a newer lookup challenge is not "newer" for it), and a lookup challenge is not
        # a booking code's.
        self.assertEqual(self.check(context, lookup_challenge), {'code': 'code_expired'})
        booking_grant = hexed(str(uuid4()))
        self.assertEqual(self.check(context, booking_challenge, grant=booking_grant)['code'], 'verified')
        self.assertEqual(self.grant(booking_grant)['purpose'], 'direct_booking')
        self.assertEqual(self.lookup_key(context, booking_challenge), None)
        self.assertEqual(self.lookup_check(context, booking_challenge), {'code': 'code_expired'})
        self.assertEqual(self.lookup_check(context, lookup_challenge)['code'], 'verified')
        # A new booking code does not revoke the lookup's grant, nor the reverse.
        lookup_grant = self.granted(self.context())
        self.assertIsNone(self.grant(lookup_grant)['revoked_at'])
        second = self.context()
        grant = self.granted(second)
        self.start(second, PHONE)
        self.assertIsNone(self.grant(grant)['revoked_at'])
        direct_grant = self.verified(second)
        self.lookup_start(second, OTHER)
        self.assertIsNone(self.grant(direct_grant)['revoked_at'])

    def test_checkout_never_takes_a_lookup_grant(self):
        context = self.context()
        grant = self.granted(context)
        draft = self.direct_draft(context=context, phone=PHONE)
        draft['payload'].pop('turnstile', None)
        draft['payload']['phone_grant'] = grant
        answer = self.reserve(draft, account=False)
        self.assertNotEqual(answer.get('code'), 'reserved', answer)
        self.assertIsNone(self.grant(grant)['consumed_at'])


class Listing(LookupFixture):
    def test_upcoming_first_then_earlier_and_cancelled_receipt_facts_only(self):
        future = self.copy(self.first, starts_at='2031-03-01T04:30:00Z', ends_at='2031-03-01T05:00:00Z', booking_for='other',
                           booker_name='Ravi Menon', relation='spouse', age_years=34, receipt_expires_at=KEPT)
        cancelled = self.copy(self.first, starts_at='2031-02-01T04:30:00Z', ends_at='2031-02-01T05:00:00Z', state='cancelled',
                              cancelled_at='2026-12-01T00:00:00Z', receipt_expires_at=KEPT)
        past = self.copy(self.first, starts_at='2026-01-01T04:30:00Z', ends_at='2026-01-01T05:00:00Z')
        self.copy(self.first, phone=OTHER)
        context = self.context()
        grant = self.granted(context)
        listed = self.lookup_list(context, grant)
        order = [self.request_of(booking) for booking in (self.first, future, cancelled, past)]
        self.assertEqual([item['request_id'] for item in listed['items']], order)
        self.assertEqual([item['bucket'] for item in listed['items']], [0, 0, 1, 1])
        text = json.dumps(listed)
        for private in (NOTE_WORDS, 'Ravi Menon', 'spouse', PHONE, 'meera@example.test', '"age_years"', '"preparation"'):
            self.assertNotIn(private, text)
        opened = self.lookup_list(context, grant, request=order[1])
        self.assertEqual(opened['booking']['request_id'], order[1])
        text = json.dumps(opened)
        for private in (NOTE_WORDS, 'Ravi Menon', '"age_years"', '"booker_name"', '"preparation"', 'meera@example.test'):
            self.assertNotIn(private, text)
        other = self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE phone=' + literal(OTHER) + ';')
        self.assertIsNone(self.lookup_list(context, grant, request=other)['booking'])

    def test_an_sms_grant_reaches_every_booking_of_the_number_whatever_its_address(self):
        others = [self.copy(self.first, email=email, created_at=LATER) for email in ('ravi@example.test', None)]
        context = self.context()
        grant = self.granted(context)
        self.assertEqual({item['request_id'] for item in self.lookup_list(context, grant)['items']},
                         {self.request_of(booking) for booking in [self.first] + others})
        self.assertIsNone(self.challenge(self.db.scalar("SELECT challenge_id FROM appointment_system.phone_code_grants WHERE digest=" +
                                                        literal(grant) + ';'))['destination_digest'])

    def test_pages_and_cursors(self):
        for day in range(1, 23):
            self.copy(self.first, starts_at='2031-%02d-%02dT04:30:00Z' % (1 + day // 28, 1 + day % 28),
                      ends_at='2031-%02d-%02dT05:00:00Z' % (1 + day // 28, 1 + day % 28), receipt_expires_at=KEPT)
        for day in range(1, 3):
            self.copy(self.first, starts_at='2025-01-%02dT04:30:00Z' % day, ends_at='2025-01-%02dT05:00:00Z' % day)
        context = self.context()
        grant = self.granted(context)
        first = self.lookup_list(context, grant)
        self.assertEqual(len(first['items']), 21)
        last = first['items'][19]
        page = self.lookup_list(context, grant, cursor=(first['as_of'], last['bucket'], last['starts_at'], last['request_id']))
        seen = [item['request_id'] for item in first['items'][:20] + page['items']]
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), 25)
        self.assertEqual([item['bucket'] for item in page['items']], [0, 0, 0, 1, 1])
        older = page['items'][3]
        tail = self.lookup_list(context, grant, cursor=(first['as_of'], 1, older['starts_at'], older['request_id']))
        self.assertEqual([item['request_id'] for item in tail['items']], [page['items'][4]['request_id']])
        for cursor in ((first['as_of'], None, last['starts_at'], last['request_id']),
                       (None, 0, last['starts_at'], last['request_id']),
                       (first['as_of'], 2, last['starts_at'], last['request_id']),
                       (first['as_of'], 0, '2020-01-01T00:00:00Z', last['request_id']),
                       ('2020-01-01T00:00:00Z', 0, last['starts_at'], last['request_id']),
                       (first['as_of'], 0, last['starts_at'], '00000000-0000-0000-0000-000000000000')):
            with self.subTest(cursor=cursor):
                self.assertEqual(self.lookup_list(context, grant, cursor=cursor), {'code': 'invalid_cursor'})
        self.assertEqual(self.lookup_list(context, grant, request=last['request_id'],
                                          cursor=(first['as_of'], 0, last['starts_at'], last['request_id'])), {'code': 'invalid_cursor'})

    def test_no_epoch_is_refused(self):
        context = self.context()
        grant = self.granted(context)
        self.epoch = None
        result = self.db.sql('SELECT appointment_system.api_booking_lookup_list(' + literal(context) + '::uuid,' + literal(grant) +
                             ',NULL,NULL,NULL,NULL,NULL,NULL);', role=WEB, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('lookup admission unavailable', result.stderr)


class EmailRoute(LookupFixture):
    """Security review 04 H1: by email a code proves an address, not the number. SMS cannot send here."""

    def setUp(self):
        super().setUp()
        self.disconnect_sms()

    def started(self, phone=PHONE):
        context = self.context()
        answer = self.lookup_start(context, phone)
        self.assertEqual(answer['channel'], 'email')
        return context, answer['challenge']

    def verified(self, context, challenge):
        grant = hexed(str(uuid4()))
        self.assertEqual(self.lookup_check(context, challenge, grant=grant)['code'], 'verified')
        return grant

    def reached(self, context, grant):
        return {item['request_id'] for item in self.lookup_list(context, grant)['items']}

    def test_a_booking_made_with_her_number_and_his_address_shows_him_only_his_own(self):
        # He books (the direct checkout confirms at once) with Meera's number and his own address, then asks for a code.
        planted = self.copy(self.first, email='intruder@example.test', created_at=LATER)
        context, challenge = self.started()
        claimed = self.claim()
        self.assertEqual((claimed['channel'], claimed['destination']), ('email', 'intruder@example.test'))
        grant = self.verified(context, challenge)
        listed = self.lookup_list(context, grant)
        self.assertEqual([item['request_id'] for item in listed['items']], [self.request_of(planted)])
        self.assertNotIn('meera@example.test', json.dumps(listed))
        self.assertIsNone(self.lookup_list(context, grant, request=self.request_of(self.first))['booking'])
        self.assertEqual(self.lookup_list(context, grant, request=self.request_of(planted))['booking']['request_id'],
                         self.request_of(planted))

    def test_a_hold_a_lapsed_hold_or_one_awaiting_review_never_takes_the_code(self):
        for state in ('held', 'expired', 'payment_review'):
            self.copy(self.first, email='intruder-' + state + '@example.test', state=state, payment_method='online',
                      created_at=LATER, hold_expires_at='2030-01-01T00:10:00Z', starts_at='2031-03-01T04:30:00Z',
                      ends_at='2031-03-01T05:00:00Z', receipt_expires_at=KEPT)
        context, challenge = self.started()
        self.assertEqual(self.claim()['destination'], 'meera@example.test')
        self.assertEqual(self.reached(context, self.verified(context, challenge)), {self.request_of(self.first)})

    def test_the_code_is_sent_only_while_the_address_is_still_the_pinned_one(self):
        context, challenge = self.started()
        self.assertEqual(self.challenge(challenge)['destination_digest'], pin('meera@example.test'))
        # A newer confirmed booking with another address lands between the start and the claim: nothing is sent.
        self.copy(self.first, email='later@example.test', created_at=LATER)
        self.assertIsNone(self.claim())
        job = self.only("kind='lookupCode'")
        self.assertEqual((job['state'], job['reason'], job['digest']), ('not_sent', 'no_destination', destination_digest('meera@example.test')))
        # A resend pins the address of its own moment and is sent there.
        self.back(challenge)
        self.assertEqual(self.lookup_resend(context, challenge)['code'], 'code_sent')
        self.assertEqual(self.challenge(challenge)['destination_digest'], pin('later@example.test'))
        self.assertEqual(self.claim()['destination'], 'later@example.test')

    def test_a_mistyped_number_shows_each_address_only_its_own_bookings(self):
        # Vikram once typed Meera's number with his own address, before her latest booking; she also once typed her
        # address in capitals (the same address).
        mistyped = self.copy(self.first, email='vikram@example.test', created_at='2020-01-01T00:00:00Z')
        capitals = self.copy(self.first, email='MEERA@example.test', created_at='2021-01-01T00:00:00Z')
        context, challenge = self.started()
        self.assertEqual(self.claim()['destination'], 'meera@example.test')
        self.assertEqual(self.reached(context, self.verified(context, challenge)),
                         {self.request_of(self.first), self.request_of(capitals)})
        # Later he books again with the same mistyped number: the code now reaches him, and he sees only his own.
        again = self.copy(self.first, email='vikram@example.test', created_at=LATER)
        context, challenge = self.started()
        self.assertEqual(self.claim()['destination'], 'vikram@example.test')
        self.assertEqual(self.reached(context, self.verified(context, challenge)),
                         {self.request_of(mistyped), self.request_of(again)})


class SeparateLimits(LookupFixture):
    """Security review 04 M1: the lookup and the booking code count their sends, wrong tries and daily budgets apart."""

    def test_lookups_never_refuse_a_booking_code_nor_the_reverse(self):
        for _ in range(5):
            self.assertEqual(self.lookup_start(self.context(), OTHER)['code'], 'code_sent')
        self.assertEqual(self.lookup_start(self.context(), OTHER), {'code': 'code_limit_reached'})
        self.assertEqual(self.start(self.context(), OTHER)['code'], 'code_sent')
        third = '+919876543288'
        for _ in range(5):
            self.assertEqual(self.start(self.context(), third)['code'], 'code_sent')
        self.assertEqual(self.start(self.context(), third), {'code': 'code_limit_reached'})
        self.assertEqual(self.lookup_start(self.context(), third)['code'], 'code_sent')
        self.assertEqual(self.db.value('SELECT jsonb_object_agg(purpose,n) FROM (SELECT purpose,count(*) n FROM '
                                       'appointment_system.phone_code_actions WHERE sent GROUP BY purpose) s;'),
                         {'booking_lookup': 6, 'direct_booking': 6})
        # The day's counts too.
        self.lookup_sent(PHONE, 10, '2 hours')
        self.assertEqual(self.lookup_start(self.context(), PHONE), {'code': 'code_limit_reached'})
        self.assertEqual(self.start(self.context(), PHONE)['code'], 'code_sent')

    def test_each_has_a_daily_budget_of_its_own(self):
        self.change('messages', 'code_daily_limit', value=2)
        numbers = ['+91987654330' + str(n) for n in range(6)]
        for number in numbers[:2]:
            self.assertEqual(self.lookup_start(self.context(), number)['code'], 'code_sent')
        self.assertEqual(self.lookup_start(self.context(), numbers[2]), {'code': 'code_limit_reached'})
        # The lookups' day used up, the booking code still has its own.
        for number in numbers[2:4]:
            self.assertEqual(self.start(self.context(), number)['code'], 'code_sent')
        self.assertEqual(self.start(self.context(), numbers[4]), {'code': 'code_limit_reached'})
        self.assertEqual(self.lookup_start(self.context(), numbers[5]), {'code': 'code_limit_reached'})

    def test_wrong_tries_of_one_never_lock_the_other_in_the_same_context(self):
        context = self.context()
        lookup = self.lookup_start(context, PHONE)['challenge']
        for _ in range(5):
            self.assertEqual(self.lookup_check(context, lookup, WRONG)['code'], 'code_wrong')
        started = self.start(context, PHONE)
        self.assertEqual(started['code'], 'code_sent')
        self.assertEqual(self.check(context, started['challenge'])['code'], 'verified')
        other = self.context()
        booking = self.start(other, PHONE)['challenge']
        for _ in range(5):
            self.assertEqual(self.check(other, booking, WRONG)['code'], 'code_wrong')
        started = self.lookup_start(other, PHONE)
        self.assertEqual(started['code'], 'code_sent')
        self.assertEqual(self.lookup_check(other, started['challenge'])['code'], 'verified')


class Columns(LookupFixture):
    def test_the_pinned_address_belongs_to_email_challenges_and_each_request_names_its_purpose(self):
        self.lookup_start(self.context(), PHONE)
        challenge = self.db.scalar("SELECT id FROM appointment_system.phone_code_challenges WHERE purpose='booking_lookup';")
        for change, constraint in (("destination_digest='" + 'a' * 64 + "'", 'phone_code_challenges_destination'),
                                   ("channel='email',destination_digest='A'", 'phone_code_challenges_destination_digest_check')):
            result = self.db.sql('UPDATE appointment_system.phone_code_challenges SET ' + change + ' WHERE id=' + literal(challenge) + ';',
                                 check=False)
            with self.subTest(constraint=constraint):
                self.assertIn(constraint, result.stderr)
        self.assertEqual(self.db.scalar("SELECT string_agg(DISTINCT purpose,',') FROM appointment_system.phone_code_actions;"),
                         'booking_lookup')
        result = self.db.sql("UPDATE appointment_system.phone_code_actions SET purpose='sign_in';", check=False)
        self.assertIn('phone_code_actions_purpose_check', result.stderr)
        self.sent(OTHER, 1, '1 minute')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.phone_code_actions WHERE purpose='direct_booking';"), '1')


class Details(LookupFixture):
    def details(self, name='Synthetic Visitor'):
        args = [name, PHONE, self.epoch, None, None, None, None, None]
        return self.db.value('SELECT appointment_system.booking_details(' + ','.join(literal(x) for x in args) + ');', role=WEB)

    def test_the_name_and_phone_lookup_answers_lookup_by_code_under_lookup_code(self):
        self.assertEqual(len(self.details()['items']), 1)
        self.change('lookup', value='code')
        self.assertEqual(self.details(), {'code': 'lookup_by_code'})
        self.assertEqual(self.details('x'), {'code': 'lookup_by_code'})
        self.change('lookup', value='name_phone')
        self.assertEqual(len(self.details()['items']), 1)
        # Under `code` the code lookup works as always.
        self.change('lookup', value='code')
        context = self.context()
        self.assertEqual(len(self.lookup_list(context, self.granted(context))['items']), 1)


class Traces(LookupFixture):
    def test_the_lookup_s_rows_are_message_traces_removed_after_366_days(self):
        context = self.context()
        grant = self.granted(context)
        self.db.sql("UPDATE appointment_system.phone_code_challenges SET expires_at=clock_timestamp()-interval '367 days';"
                    "UPDATE appointment_system.phone_code_grants SET expires_at=clock_timestamp()-interval '367 days';"
                    "UPDATE appointment_system.phone_code_actions SET created_at=clock_timestamp()-interval '367 days';"
                    # The row's identity is fixed once written: its day is arranged with the triggers set aside.
                    "SET session_replication_role=replica;UPDATE appointment_system.message_jobs SET state='sent',values_ciphertext=NULL,"
                    "lease_token=NULL,lease_expires_at=NULL,next_attempt_at=NULL,sent_at=clock_timestamp()-interval '367 days',"
                    "created_at=clock_timestamp()-interval '367 days' WHERE kind='lookupCode';SET session_replication_role=origin;")
        sources = self.db.value("SELECT jsonb_object_agg(source,n) FROM (SELECT source,count(*) n FROM "
                                "appointment_system.privacy_trace_rows(clock_timestamp()-interval '366 days') GROUP BY source) s;")
        self.assertEqual({key: sources.get(key) for key in ('phone_code_challenges', 'phone_code_grants', 'phone_code_actions',
                                                            'message_jobs')},
                         {'phone_code_challenges': 1, 'phone_code_grants': 1, 'phone_code_actions': 2, 'message_jobs': 1})
        self.assertTrue(grant)
        policy = {row['policy_id']: row['minimum_days'] for row in self.db.value('SELECT appointment_system.privacy_policy_state();')}
        self.assertEqual((policy['message-traces-v1'], policy['consultation-record-v1']), (366, 366))


class Grants(LookupFixture):
    def test_only_the_web_login_runs_the_six_and_nobody_runs_the_helpers(self):
        functions = ['api_booking_lookup_start(uuid,uuid,text,text,text,text,text,text)',
                     'api_booking_lookup_resend(uuid,uuid,uuid,text,text,text)', 'api_booking_lookup_key(uuid,uuid)',
                     'api_booking_lookup_check(uuid,uuid,uuid,text,text,text)',
                     'api_booking_lookup_list(uuid,text,uuid,uuid,timestamp with time zone,integer,timestamp with time zone,uuid)',
                     'api_booking_link(uuid,uuid)']
        for function in functions:
            granted = self.db.value("SELECT jsonb_agg(r.rolname ORDER BY r.rolname) FROM pg_roles r WHERE "
                                    "has_function_privilege(r.oid,'appointment_system." + function + "','EXECUTE') AND r.rolname "
                                    "LIKE 'appointment_system_%' AND r.rolname NOT IN ('appointment_system_owner') AND NOT r.rolcanlogin;")
            with self.subTest(function=function):
                self.assertEqual(granted, ['appointment_system_web_access'])
        helpers = ['booking_lookup_email(text)', 'booking_lookup_channel(jsonb,text)', 'booking_lookup_pin(text)',
                   'booking_lookup_refusal(uuid,text,jsonb,timestamp with time zone,boolean)',
                   'phone_code_refusal(uuid,text,jsonb,timestamp with time zone,boolean)']
        for function in functions + helpers:
            self.assertEqual(self.db.scalar("SELECT has_function_privilege('public','appointment_system." + function + "','EXECUTE');"), 'f')
        for helper in helpers:
            self.assertEqual(self.db.value("SELECT coalesce(jsonb_agg(grantee::regrole::text),'[]') FROM pg_proc p,aclexplode(p.proacl) "
                                           "WHERE p.oid='appointment_system." + helper + "'::regprocedure AND grantee<>p.proowner;"), [])


__all__ = ['LookupFixture', 'lookup_pack']
