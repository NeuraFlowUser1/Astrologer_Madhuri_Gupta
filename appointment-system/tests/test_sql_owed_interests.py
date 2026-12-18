"""Tests owed by P4 H1-H4 (chunk 03, lane T2): a course interest's admission under 053, on a real database.

H1 the 8-argument `api_start_interest` (every verdict but 'verified' refused before any count; the 7-argument forms closed;
the 15-key payload whose `language` is one of the document's); H2 the interest limits (the fourth from one number in 24
hours and the 61st in an hour for the website, counted on admitted interests only, the 24 hours exact); H3 the jobs (her
WhatsApp, SMS and `teacher_notice` email under her `enquiry_new` cells and to her notification address, the visitor's
thank-you by WhatsApp, SMS and email, both Sheets rows, no `practice_notice`; reply-to only on the thank-you;
`teacher_notice` in every list of enquiry email kinds, SQL and Python); H4 an interest naming no course, in both languages.
`test_sql_interests_v3` already covers the admission's shape, switches, quotas and replays; nothing here repeats it. All
invented.
"""
import json
import re
from pathlib import Path
from uuid import uuid4

from tools.checks.sql_target import literal
from . import owed_message_pack
from .owed_outbox import HER_WHATSAPP, OutboxFixture, digest
from .sql_settings_v3 import WEB
from .test_sql_interests_v3 import ALWAYS, EMAIL, PHONE, InterestV3Fixture, interest

ENGINE = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system'
NOTICE = 'sharda@example.test'


class InterestFixture(OutboxFixture, InterestV3Fixture):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.db.sql, 'UPDATE appointment_system.installation SET specification=' +
                        literal(self.db.value('SELECT specification FROM appointment_system.installation WHERE singleton;')) +
                        '::jsonb WHERE singleton;')
        self.fill('sharda', self.db.value("SELECT to_jsonb(p) FROM (SELECT hours,contact_hours,contact,answering_phone FROM "
                                          "appointment_system.provider_profiles WHERE provider_id='asha') p;"))

    def notify(self, address=NOTICE):
        self.db.sql("UPDATE appointment_system.installation SET specification=jsonb_set(specification,'{resource_notifications}',"
                    "coalesce(specification->'resource_notifications','{}'::jsonb)||" + literal({'sharda': address}) +
                    '::jsonb) WHERE singleton;')

    def kinds(self, request):
        """The interest's enquiry jobs (`jobs` here reads the message rows)."""
        return set(self.db.value("SELECT coalesce(jsonb_agg(kind),'[]'::jsonb) FROM appointment_system.enquiry_delivery_jobs "
                                 'WHERE request_id=' + literal(request['id']) + ';'))

    def outbox(self, request):
        return [(row['kind'], row['recipient'], row['channel'], row['language'], row['state_key'], row['state'])
                for row in self.jobs('request_id=' + literal(request['id']))]


class Admission(InterestFixture):
    """H1."""

    def test_every_verdict_but_verified_is_refused_before_anything_is_counted(self):
        for verdict in (None, 'unavailable', 'refused', '', 'Verified', 'verified '):
            with self.subTest(verdict=verdict):
                request = self.request(interest(phone='+9198765432' + str(10 + len(str(verdict)))))
                before = self.counts()
                statement = self.statement(request, turnstile=verdict).replace(',NULL);', ',NULL::text);')
                self.assertEqual(self.db.value(statement, role=WEB), {'code': 'turnstile_required'})
                self.assertEqual(self.counts(), before)
                self.assertIsNone(self.row(request))

    def test_the_seven_argument_forms_are_closed_under_format_3(self):
        request = self.request()
        arguments = (','.join(literal(request[name]) for name in ('id', 'receipt', 'fingerprint')) + ',' +
                     literal(request['payload']) + '::jsonb,' + ','.join(literal(request[name]) for name in
                                                                          ('phone_key', 'email_key', 'receipt_key')))
        before = self.counts()
        self.assertEqual(self.db.value('SELECT appointment_system.api_start_interest(' + arguments + ');', role=WEB),
                         {'code': 'turnstile_required'})
        self.assertEqual(self.db.value('SELECT appointment_system.entry_start_interest_v3(' + arguments + ');'),
                         {'code': 'turnstile_required'})
        self.assertEqual(self.counts(), before)
        # Nobody but the website runs the entry; the inner function has no grant at all.
        self.failed('SELECT appointment_system.entry_start_interest_v3(' + arguments + ",'verified');", 'permission denied',
                    role=WEB)

    def test_the_language_is_one_of_the_document_s(self):
        self.assertEqual(sorted(self.document['languages']), ['en', 'hi'])
        for language in ('en', 'hi'):
            self.received(self.request(interest(language=language, phone='+91987654330' + str(len(language)))))
        for payload in (interest(language='fr'), interest(language=None), interest(language='HI'),
                        {key: value for key, value in interest().items() if key != 'language'}):
            with self.subTest(language=payload.get('language', 'absent')):
                self.refused('invalid_request', self.request(payload))
        document = self.document | {'languages': ['hi']}
        self.use(document)
        self.refused('invalid_request', self.request(interest(language='en', phone='+919876543340')))


class Limits(InterestFixture):
    """H2: the interest limits, on admitted interests, under their own lock."""

    def copies(self, source, count, age, *, same_number):
        """`count` admitted interests like `source` (its number, or each its own), written `age` ago (as postgres)."""
        self.db.sql("INSERT INTO appointment_system.enquiries SELECT (jsonb_populate_record(e,jsonb_build_object('request_id',"
                    "gen_random_uuid(),'receipt_digest',encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex'),"
                    "'email_key'," + ('to_jsonb(e.email_key)' if same_number else
                                      "encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex')") +
                    ",'created_at',clock_timestamp()-" + literal(age) + '::interval))).* FROM appointment_system.enquiries e '
                    'CROSS JOIN generate_series(1,' + str(count) + ') n WHERE e.request_id=' + literal(source['id']) + ';')

    def test_the_fourth_from_one_number_within_24_hours(self):
        first = self.request()
        self.received(first)
        # Two more from the same number 23 hours ago: the third admitted; the next is the fourth.
        self.copies(first, 2, '23 hours 59 minutes', same_number=True)
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        refused = self.request(interest(email='other@example.test'))
        self.refused('interest_limit_reached', refused, counted=True)
        # Just past 24 hours they no longer count.
        self.db.sql('DELETE FROM appointment_system.enquiries WHERE request_id<>' + literal(first['id']) + ';')
        self.copies(first, 2, '24 hours 1 second', same_number=True)
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        self.received(self.request(interest(email='other@example.test')))

    def test_the_61st_in_an_hour_for_the_website(self):
        first = self.request()
        self.received(first)
        self.copies(first, 58, '59 minutes', same_number=False)
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        self.received(self.request(interest(phone='+919876543360', email='')))                   # the 60th
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        self.refused('interest_limit_reached', self.request(interest(phone='+919876543361', email='')), counted=True)
        # An hour and a second ago no longer counts.
        self.db.sql("DELETE FROM appointment_system.enquiries WHERE created_at<clock_timestamp()-interval '58 minutes';")
        self.copies(first, 58, '1 hour 1 second', same_number=False)
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        self.received(self.request(interest(phone='+919876543362', email='')))

    def test_refused_attempts_are_not_counted(self):
        first = self.request()
        self.received(first)
        self.copies(first, 1, '1 hour', same_number=True)
        for verdict in ('refused', 'unavailable'):
            request = self.request(interest(email='x' + verdict + '@example.test'))
            statement = self.statement(request)
            self.assertEqual(self.db.value(statement.replace(",'verified');", ',' + literal(verdict) + ');'), role=WEB),
                             {'code': 'turnstile_required'})
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        self.received(self.request(interest(email='third@example.test')))                         # the third admitted

    def test_the_limit_waits_for_an_admission_in_flight(self):
        first = self.request()
        self.received(first)
        self.copies(first, 1, '1 hour', same_number=True)
        self.db.sql('TRUNCATE appointment_system.request_limits;')
        # Another session holds the interest lock (as an admission does) for a while: this one waits, then decides.
        thread = self.held("SELECT pg_advisory_xact_lock(hashtextextended('appointment-interest-limits',0));", role='postgres',
                           seconds=2)
        answer, elapsed = self.timed(self.request(interest(email='third@example.test')))
        thread.join()
        self.assertEqual(answer['code'], 'ok')
        self.assertGreater(elapsed, 1.0)


class Jobs(InterestFixture):
    """H3 and H4: what an interest queues."""

    def test_every_job_of_an_interest_with_everything_on(self):
        self.everything()
        self.notify()
        request = self.request()
        self.received(request)
        self.assertEqual(self.kinds(request), ALWAYS | {'acknowledgement', 'teacher_notice'})
        self.assertNotIn('practice_notice', self.kinds(request))
        destination = self.db.scalar("SELECT destination FROM appointment_system.enquiry_delivery_jobs WHERE kind='teacher_notice' "
                                     'AND request_id=' + literal(request['id']) + ';')
        self.assertEqual(destination, NOTICE)
        self.assertEqual(sorted(self.outbox(request)), [
            ('enqAck', 'visitor', 'sms', 'hi', 'course', 'pending'), ('enqAck', 'visitor', 'whatsapp', 'hi', 'course', 'pending'),
            ('enqTeacher', 'her', 'sms', 'hi', 'course', 'pending'), ('enqTeacher', 'her', 'whatsapp', 'hi', 'course', 'pending')])
        rows = {(row['recipient'], row['channel']): row for row in self.jobs('request_id=' + literal(request['id']))}
        self.assertEqual(set(rows), {('her', 'whatsapp'), ('her', 'sms'), ('visitor', 'whatsapp'), ('visitor', 'sms')})
        self.assertTrue(all(row['state'] == 'pending' and row['state_key'] == 'course' for row in rows.values()))
        self.assertEqual((rows[('visitor', 'sms')]['digest'], rows[('her', 'sms')]['digest']), (digest(PHONE), digest(HER_WHATSAPP)))
        # Reply-to: the thank-you to her published email; her notice none.
        visitor, her = rows[('visitor', 'sms')]['snapshot'], rows[('her', 'sms')]['snapshot']
        self.assertEqual(set(visitor), {'format', 'interest', 'request_id', 'received_at', 'teacher', 'course',
                                        'message_language', 'reply_to'})
        self.assertIsNone(her['reply_to'])
        self.assertEqual(visitor['reply_to'], self.db.scalar(
            "SELECT appointment_system.message_her_email(contact," + literal(self.document_entry('sharda').get('seller')) +
            "::jsonb) FROM appointment_system.provider_profiles WHERE provider_id='sharda';") or None)
        self.assertEqual(visitor['course']['id'], interest()['offer_id'])

    def document_entry(self, identifier):
        return next(item for item in self.document['providers'] if item['id'] == identifier)

    def test_her_notice_follows_her_cells_and_her_address(self):
        self.everything()
        cases = [(None, NOTICE, True), (None, None, False), (None, 'not an address', False),
                 (('grid', 'enquiry_new', 'email'), NOTICE, False), (('channels', 'email'), NOTICE, False)]
        for index, (switch, address, noticed) in enumerate(cases):
            with self.subTest(switch=switch, address=address):
                document = json.loads(json.dumps(self.document))
                if switch:
                    target = document['messages']
                    for step in switch[:-1]:
                        target = target[step]
                    target[switch[-1]] = False
                self.use(document)
                if address:
                    self.notify(address)
                else:
                    self.db.sql("UPDATE appointment_system.installation SET specification=specification#-"
                                "'{resource_notifications,sharda}' WHERE singleton;")
                request = self.request(interest(phone='+91987654340' + str(index), email=''))
                self.received(request)
                self.assertEqual('teacher_notice' in self.kinds(request), noticed)
                self.assertNotIn('acknowledgement', self.kinds(request))
        self.use(self.document)

    def test_no_course_in_both_languages(self):
        self.everything()
        document = json.loads(json.dumps(self.document))
        for entry in document['providers']:
            if entry['id'] == 'meera':
                entry['message_language'] = 'en'
        self.use(document)
        for language in ('hi', 'en'):
            with self.subTest(language=language):
                request = self.request(interest(teacher_id='meera', offer_id=None, topics=[], note='', language=language,
                                                phone='+91987654350' + str(len(language)), email=''))
                self.received(request)
                rows = self.jobs('request_id=' + literal(request['id']))
                self.assertEqual({(row['kind'], row['language'], row['state_key']) for row in rows},
                                 {('enqTeacher', 'en', 'nocourse'), ('enqAck', language, 'nocourse')})
                self.assertTrue(all(row['snapshot']['course'] is None for row in rows))

    def test_teacher_notice_is_in_every_list_of_enquiry_email_kinds(self):
        lists = 0
        for path in sorted((ENGINE / 'migrations').glob('0[5-9][0-9]_*.sql')):
            for match in re.finditer(r"\('verification','acknowledgement','practice_notice'(?:,'[a-z_]+')*\)|"
                                     r"\('acknowledgement','practice_notice'(?:,'[a-z_]+')*\)", path.read_text(encoding='utf-8')):
                lists += 1
                with self.subTest(migration=path.name, at=match.start()):
                    self.assertIn("'teacher_notice'", match.group(0))
        self.assertGreater(lists, 0)
        # The running definitions too: every IN list naming practice_notice names teacher_notice. (An ARRAY[...] of the
        # kinds to create is not such a list: the version 1/2 enquiry creates its own.)
        bodies = self.db.value("SELECT jsonb_object_agg(proname||'/'||oid,prosrc) FROM pg_proc WHERE "
                               "pronamespace='appointment_system'::regnamespace AND prosrc LIKE '%practice_notice%';")
        running = 0
        for name, source in bodies.items():
            for match in re.finditer(r"IN ?\(('[a-z_]+',)*'practice_notice'[^)]*\)", source):
                running += 1
                with self.subTest(function=name, list=match.group(0)):
                    self.assertIn("'teacher_notice'", match.group(0))
        self.assertGreater(running, 10)
        self.assertEqual(self.db.scalar("SELECT pg_get_constraintdef(oid) ~ 'teacher_notice' FROM pg_constraint WHERE conname="
                                        "'enquiry_delivery_jobs_kind_check';"), 't')
        found = 0
        for name in ('storage.py', 'contact_delivery.py'):
            for line in (ENGINE / name).read_text(encoding='utf-8').splitlines():
                if re.search(r"in \(('[a-z_]+',)*'practice_notice'", line):
                    found += 1
                    with self.subTest(file=name, line=line.strip()):
                        self.assertIn("'teacher_notice'", line)
        self.assertEqual(found, 2)
