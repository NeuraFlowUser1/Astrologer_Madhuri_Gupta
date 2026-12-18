"""Tests owed by the booking panel register (BP H1, H2's Python side, K6's `AfterResponse` part and N3 for the
page-clearing call; chunk 03, lane T2). No database: the driver is a recorded double at `psycopg.connect`, as
`test_storage_transactions` does, and the website is an `httpx.MockTransport`.

H1: `site_purge.py` — `configure`'s validation (both values, `https://`, the installation's own origin), `pending`
runs no statement while off, `committed` collects inside a request and sends at once outside one, `AfterResponse`'s
order and cancellation shield, `send`'s 2-second budget and its one retry only after a connection failure, 408, 429
or 5xx, and the log line without address, key or revision. H2: `Store._call`, `ControlDatabase.call`, set-up's
`owner()` and `install-schema` call the clear once per committed writer with the stored revision, never on a
rollback, a failed commit or a malformed setting. K6 (review (b)): `AfterResponse` passes no attribute through.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import anyio
import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from appointment_system import site_purge as sp
from appointment_system.configuration import installation
from appointment_system.settings import Installation
from appointment_system.storage import Store

ORIGIN = installation()['origin']
URL = ORIGIN + '/api/clear-pages'
KEY = 'Kq7-' + 'x' * 39  # 43 characters, the shortest the call accepts
REVISION = 'a1' * 32
OTHER = 'b2' * 32


class Clock:
    """`time.monotonic` as a list of readings; the last one repeats."""

    def __init__(self, *readings):
        self.readings = list(readings)

    def __call__(self):
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]


class Website:
    """The website's clear endpoint: answers in order, records every request it receives."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)


def caller(website, *, clock=None, wall=None, sleep=None):
    return sp.SitePurge(URL, KEY, ORIGIN, transport=httpx.MockTransport(website), clock=clock or Clock(0.0),
                        wall=wall or (lambda: 1_800_000_000.7), sleep=sleep or mock.Mock())


class Off(unittest.TestCase):
    def setUp(self):
        sp.configure({})
        self.addCleanup(sp.configure, {})


class Construction(Off):
    def test_only_an_https_address_on_the_installation_s_own_origin_and_a_well_formed_key_are_accepted(self):
        made = sp.SitePurge(URL, KEY, ORIGIN)
        self.assertEqual((made.url, made.origin), (URL, ORIGIN))
        sp.SitePurge(ORIGIN + '/', 'A' * 128, ORIGIN)
        for key in (None, 7, b'x' * 43, 'x' * 42, 'x' * 129, 'x' * 42 + '!', 'x' * 42 + ' ', 'x' * 42 + 'é'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'Invalid site purge key'):
                sp.SitePurge(URL, key, ORIGIN)
        for url in (None, 5, 'https://', URL + ' x', URL + '\n', 'https://' + 'a' * 600, URL.encode()):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'Invalid site purge address'):
                sp.SitePurge(url, KEY, ORIGIN)
        with self.assertRaisesRegex(ValueError, 'Invalid site purge address'):
            sp.SitePurge(URL, KEY, None)
        for url in ('http://practice.example.test/api/clear-pages', 'https://user@practice.example.test/x',
                    'https://user:pw@practice.example.test/x', URL + '?a=1', URL + '#top',
                    'https://other.example.test/api/clear-pages', 'https://practice.example.test:8443/x',
                    'https://www.practice.example.test/x', 'ftp://practice.example.test/x', 'https:///api/clear-pages', 'https://a'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'installation origin'):
                sp.SitePurge(url, KEY, ORIGIN)

    def test_the_signature_is_hmac_sha256_over_the_agreed_message(self):
        made = sp.SitePurge(URL, KEY, ORIGIN)
        expected = hmac.new(KEY.encode(), ('site-purge|' + ORIGIN + '|1800000000|' + REVISION).encode(), hashlib.sha256).hexdigest()
        self.assertEqual(made.signature(REVISION, 1800000000), expected)
        self.assertNotEqual(made.signature(OTHER, 1800000000), expected)
        self.assertNotEqual(made.signature(REVISION, 1800000001), expected)
        self.assertNotEqual(sp.SitePurge(URL, 'L' + KEY[1:], ORIGIN).signature(REVISION, 1800000000), expected)

    def test_the_key_never_appears_in_the_object_s_representation(self):
        made = sp.SitePurge(URL, KEY, ORIGIN)
        self.assertNotIn(KEY, repr(made))
        self.assertNotIn(KEY, str(made))


class Send(Off):
    def test_one_signed_post_with_exactly_the_revision_and_the_timestamp(self):
        website = Website(204)
        self.assertIs(caller(website).send(REVISION), True)
        self.assertEqual(len(website.requests), 1)
        request = website.requests[0]
        self.assertEqual((request.method, str(request.url)), ('POST', URL))
        self.assertEqual(request.content, b'{"revision":"' + REVISION.encode() + b'","timestamp":1800000000}')
        self.assertEqual(request.headers['content-type'], 'application/json')
        self.assertEqual(request.headers['x-site-purge-signature'], sp.SitePurge(URL, KEY, ORIGIN).signature(REVISION, 1800000000))
        self.assertNotIn(KEY, str(request.headers) + request.content.decode())
        self.assertNotIn('authorization', request.headers)
        self.assertNotIn('cookie', request.headers)
        self.assertIs(caller(Website(200)).send(REVISION), True)

    def test_a_revision_that_is_not_64_lower_case_hex_sends_nothing(self):
        website = Website(200)
        for item in (None, 5, REVISION.upper(), REVISION[:-1], REVISION + 'a', 'g' * 64, REVISION.encode(), ''):
            with self.subTest(item=item):
                self.assertIs(caller(website).send(item), False)
        self.assertEqual(website.requests, [])

    def test_one_quick_retry_after_a_connection_failure_408_429_or_5xx(self):
        for first in (httpx.ConnectError('refused'), httpx.ReadTimeout('slow'), 408, 429, 500, 502, 503, 599):
            with self.subTest(first=first):
                website, sleep = Website(first, 200), mock.Mock()
                self.assertIs(caller(website, sleep=sleep).send(REVISION), True)
                self.assertEqual(len(website.requests), 2)
                sleep.assert_called_once_with(sp.RETRY_PAUSE)
                # Each attempt is signed afresh with its own timestamp.
                bodies = [json.loads(request.content) for request in website.requests]
                self.assertEqual([body['revision'] for body in bodies], [REVISION, REVISION])

    def test_a_refusal_the_same_call_cannot_change_is_not_retried(self):
        for status in (301, 302, 400, 401, 403, 404, 405, 409, 413, 415, 421):
            with self.subTest(status=status), self.assertLogs('booking.operations', 'WARNING') as logs:
                website, sleep = Website(status, 200), mock.Mock()
                self.assertIs(caller(website, sleep=sleep).send(REVISION), False)
                self.assertEqual(len(website.requests), 1)
                sleep.assert_not_called()
            line = json.loads(logs.records[0].getMessage())
            self.assertEqual(line, {'version': 1, 'project': installation()['project_id'], 'stage': 'site_purge',
                                    'outcome': 'failed', 'status': status, 'attempts': 1})

    def test_never_more_than_two_attempts(self):
        for answers, status in (((503, 503, 200), 503), ((httpx.ConnectError('x'), httpx.ConnectError('y'), 200), None),
                                ((500, httpx.ConnectError('z'), 200), None), ((httpx.ConnectError('x'), 429, 200), 429)):
            with self.subTest(answers=answers), self.assertLogs('booking.operations', 'WARNING') as logs:
                website = Website(*answers)
                self.assertIs(caller(website).send(REVISION), False)
                self.assertEqual(len(website.requests), 2)
            self.assertEqual(json.loads(logs.records[0].getMessage())['status'], status)
            self.assertEqual(json.loads(logs.records[0].getMessage())['attempts'], 2)

    def test_both_attempts_and_the_pause_stay_inside_the_two_second_budget(self):
        timeouts = []
        real = httpx.Client

        def client(**options):
            timeouts.append(options['timeout'])
            self.assertIs(options['follow_redirects'], False)
            self.assertIs(options['trust_env'], False)
            return real(**options)

        # Start 0; the first attempt is asked at 0 and answers at 1.75: the pause is what is left less 0.1, and the
        # second attempt gets half of what is left after it.
        sleep = mock.Mock()
        with mock.patch.object(httpx, 'Client', client):
            made = caller(Website(503, 200), clock=Clock(0.0, 0.0, 1.75, 1.75), sleep=sleep)
            self.assertIs(made.send(REVISION), True)
        self.assertAlmostEqual(sleep.call_args.args[0], 0.15)
        self.assertEqual(timeouts[0].connect, sp.BUDGET / 2)
        self.assertEqual(timeouts[0].read, sp.BUDGET / 2)
        self.assertEqual(len(timeouts), 2)
        self.assertAlmostEqual(timeouts[1].read, 0.125)
        # An early answer: the full pause, then half of what is left.
        timeouts.clear()
        sleep = mock.Mock()
        with mock.patch.object(httpx, 'Client', client):
            made = caller(Website(503, 200), clock=Clock(0.0, 0.0, 0.5, 0.5), sleep=sleep)
            self.assertIs(made.send(REVISION), True)
        sleep.assert_called_once_with(sp.RETRY_PAUSE)
        self.assertEqual([timeout.read for timeout in timeouts], [1.0, 0.75])

    def test_no_pause_and_no_second_attempt_once_the_budget_is_spent(self):
        website, sleep = Website(503, 200), mock.Mock()
        with self.assertLogs('booking.operations', 'WARNING') as logs:
            self.assertIs(caller(website, clock=Clock(0.0, 0.0, 1.95), sleep=sleep).send(REVISION), False)
        sleep.assert_not_called()
        self.assertEqual(len(website.requests), 1)
        self.assertEqual(json.loads(logs.records[0].getMessage())['attempts'], 1)
        # Nothing at all is sent when the budget is spent before the first attempt.
        website = Website(200)
        with self.assertLogs('booking.operations', 'WARNING') as logs:
            self.assertIs(caller(website, clock=Clock(0.0, 1.95)).send(REVISION), False)
        self.assertEqual(website.requests, [])
        self.assertEqual(json.loads(logs.records[0].getMessage()), {
            'version': 1, 'project': installation()['project_id'], 'stage': 'site_purge', 'outcome': 'failed',
            'status': None, 'attempts': 0})

    def test_an_unexpected_failure_never_raises(self):
        def broken(request):
            raise RuntimeError('synthetic.failure ' + KEY)
        with self.assertLogs('booking.operations', 'WARNING') as logs:
            self.assertIs(sp.SitePurge(URL, KEY, ORIGIN, transport=httpx.MockTransport(broken)).send(REVISION), False)
        self.assertNotIn(KEY, logs.output[0])
        with mock.patch('appointment_system.configuration.project_id', side_effect=RuntimeError('log broken')):
            self.assertIs(caller(Website(400)).send(REVISION), False)

    def test_the_failure_line_carries_no_address_key_revision_signature_or_timestamp(self):
        website = Website(httpx.ConnectError('failed to reach ' + URL))
        with self.assertLogs('booking.operations', 'WARNING') as logs:
            caller(website).send(REVISION)
        text = '\n'.join(logs.output)
        signature = sp.SitePurge(URL, KEY, ORIGIN).signature(REVISION, 1800000000)
        for leaked in (URL, ORIGIN, 'practice.example.test', KEY, REVISION, signature, '1800000000'):
            self.assertNotIn(leaked, text)
        self.assertEqual(len(logs.records), 1)


class Configure(Off):
    def test_off_unless_both_values_are_usable(self):
        cases = {'neither': ({}, False, False), 'both empty': ({sp.URL_NAME: '', sp.KEY_NAME: ''}, False, False),
                 'address only': ({sp.URL_NAME: URL}, True, False), 'key only': ({sp.KEY_NAME: KEY}, True, False),
                 'not https': ({sp.URL_NAME: 'http://practice.example.test/x', sp.KEY_NAME: KEY}, True, False),
                 'another origin': ({sp.URL_NAME: 'https://other.example.test/x', sp.KEY_NAME: KEY}, True, False),
                 'a short key': ({sp.URL_NAME: URL, sp.KEY_NAME: 'short'}, True, False),
                 'both': ({sp.URL_NAME: URL, sp.KEY_NAME: KEY}, True, True)}
        for name, (environment, declared, usable) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(sp.configure(environment), {'declared': declared, 'usable': usable})
                self.assertEqual(sp.evidence(), {'declared': declared, 'usable': usable})
                self.assertEqual(sp.current() is not None, usable)
                self.assertEqual(sp.after_response('app') == 'app', not usable)

    def test_the_bound_call_uses_its_values_and_the_configured_transport(self):
        transport = httpx.MockTransport(Website(200))
        sp.configure({sp.URL_NAME: URL, sp.KEY_NAME: KEY}, transport=transport)
        self.assertIs(sp.current().transport, transport)
        self.assertEqual((sp.current().url, sp.current().origin), (URL, ORIGIN))
        with mock.patch.object(sp, 'TRANSPORT', 'walk transport'):
            sp.configure({sp.URL_NAME: URL, sp.KEY_NAME: KEY})
            self.assertEqual(sp.current().transport, 'walk transport')
        # The evidence handed out is a copy.
        sp.evidence()['usable'] = False
        self.assertTrue(sp.evidence()['usable'])
        # A later configuration without the values turns it off again.
        sp.configure({})
        self.assertIsNone(sp.current())

    def test_an_origin_that_cannot_be_read_leaves_it_off(self):
        with mock.patch('appointment_system.configuration.origin', side_effect=RuntimeError('not loaded')):
            self.assertEqual(sp.configure({sp.URL_NAME: URL, sp.KEY_NAME: KEY}), {'declared': True, 'usable': False})
        self.assertIsNone(sp.current())


class Recorder:
    def __init__(self, events=None, failure=None):
        self.sent = []
        self.events = [] if events is None else events
        self.failure = failure

    def send(self, revision):
        self.events.append(('send', revision))
        self.sent.append(revision)
        if self.failure:
            raise self.failure
        return True


class PendingAndCommitted(Off):
    def connection(self, revision):
        connection = mock.Mock()
        connection.execute.return_value.fetchone.return_value = (revision,)
        return connection

    def test_while_off_no_statement_runs_and_nothing_is_sent(self):
        connection = self.connection(REVISION)
        self.assertIsNone(sp.pending(connection))
        connection.execute.assert_not_called()
        sp.committed(REVISION)  # nothing bound: no error, nothing to send

    def test_pending_reads_the_transaction_s_own_setting_and_keeps_only_a_revision(self):
        with mock.patch.object(sp, '_caller', Recorder()):
            connection = self.connection(REVISION)
            self.assertEqual(sp.pending(connection), REVISION)
            connection.execute.assert_called_once_with(
                "SELECT current_setting('appointment_system.public_read_revision', true)")
            for value in (None, '', REVISION.upper(), REVISION[:-1], 7, 'x' * 64):
                with self.subTest(value=value):
                    self.assertIsNone(sp.pending(self.connection(value)))

    def test_committed_sends_at_once_outside_a_request(self):
        recorder = Recorder()
        with mock.patch.object(sp, '_caller', recorder):
            sp.committed(REVISION)
            for item in (None, REVISION.upper(), 5):
                sp.committed(item)
        self.assertEqual(recorder.sent, [REVISION])

    def test_committed_collects_inside_a_request(self):
        recorder, collected = Recorder(), []
        token = sp._collected.set(collected)
        try:
            with mock.patch.object(sp, '_caller', recorder):
                sp.committed(REVISION)
                sp.committed(OTHER)
                sp.committed('not a revision')
        finally:
            sp._collected.reset(token)
        self.assertEqual((collected, recorder.sent), ([REVISION, OTHER], []))


class AfterTheAnswer(Off):
    def drive(self, wrapped, scope):
        events = []

        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}

        async def send(message):
            events.append(('answer', message['type']))

        async def main():
            await wrapped(scope, receive, send)

        anyio.run(main)
        return events

    def application(self, revisions, events):
        async def app(scope, receive, send):
            for revision in revisions:
                sp.committed(revision)
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'{}'})
            events.append(('app', 'done'))
        return app

    def test_each_request_s_clears_are_sent_after_its_answer_in_order(self):
        events = []
        recorder = Recorder(events)
        with mock.patch.object(sp, '_caller', recorder):
            wrapped = sp.AfterResponse(self.application([REVISION, OTHER], events), recorder)
            answered = self.drive(wrapped, {'type': 'http', 'path': '/api/checkout'})
        self.assertEqual(answered, [('answer', 'http.response.start'), ('answer', 'http.response.body')])
        self.assertEqual(events, [('app', 'done'), ('send', REVISION), ('send', OTHER)])
        self.assertIsNone(sp._collected.get())

    def test_a_request_with_nothing_committed_sends_nothing(self):
        recorder = Recorder()
        with mock.patch.object(sp, '_caller', recorder):
            self.drive(sp.AfterResponse(self.application([], []), recorder), {'type': 'http'})
        self.assertEqual(recorder.sent, [])

    def test_other_scopes_pass_straight_through_and_collect_nothing(self):
        seen = []

        async def app(scope, receive, send):
            seen.append(sp._collected.get())
            sp.committed(REVISION)

        recorder = Recorder()
        with mock.patch.object(sp, '_caller', recorder):
            for kind in ('lifespan', 'websocket'):
                anyio.run(sp.AfterResponse(app, recorder), {'type': kind}, None, None)
        self.assertEqual(seen, [None, None])
        # Outside a request the committed change is sent at once, as for the team tools.
        self.assertEqual(recorder.sent, [REVISION, REVISION])

    def test_a_failed_send_never_stops_the_next_one_or_reaches_the_visitor(self):
        events = []
        recorder = Recorder(events, failure=RuntimeError('website down'))
        with mock.patch.object(sp, '_caller', recorder):
            answered = self.drive(sp.AfterResponse(self.application([REVISION, OTHER], events), recorder), {'type': 'http'})
        self.assertEqual(recorder.sent, [REVISION, OTHER])
        self.assertEqual(len(answered), 2)

    def test_the_clear_is_sent_even_when_the_request_is_cancelled_after_its_commit(self):
        recorder = Recorder()

        async def main():
            with anyio.CancelScope() as outer:
                async def app(scope, receive, send):
                    sp.committed(REVISION)
                    outer.cancel()
                    await anyio.sleep(5)
                    raise AssertionError('not cancelled')
                await sp.AfterResponse(app, recorder)({'type': 'http'}, None, None)
            return outer.cancelled_caught

        with mock.patch.object(sp, '_caller', recorder):
            self.assertTrue(anyio.run(main))
        self.assertEqual(recorder.sent, [REVISION])

    def test_the_commit_of_a_failed_request_is_still_cleared(self):
        recorder = Recorder()

        async def app(scope, receive, send):
            sp.committed(REVISION)
            raise RuntimeError('after the commit')

        with mock.patch.object(sp, '_caller', recorder), self.assertRaises(RuntimeError):
            anyio.run(sp.AfterResponse(app, recorder), {'type': 'http'}, None, None)
        self.assertEqual(recorder.sent, [REVISION])

    def test_no_attribute_of_the_wrapped_application_is_reachable(self):
        inner = SimpleNamespace(asgi='bypass', routes=['private'], state='x')
        wrapped = sp.AfterResponse(inner, Recorder())
        self.assertEqual(set(vars(wrapped)), {'app', 'caller'})
        for name in ('asgi', 'routes', 'state', 'router', 'middleware'):
            with self.subTest(name=name):
                self.assertFalse(hasattr(wrapped, name))
        self.assertNotIn('__getattr__', vars(sp.AfterResponse))
        self.assertNotIn('__getattribute__', vars(sp.AfterResponse))

    def test_after_response_wraps_only_while_the_call_is_on(self):
        self.assertEqual(sp.after_response('application'), 'application')
        sp.configure({sp.URL_NAME: URL, sp.KEY_NAME: KEY})
        wrapped = sp.after_response('application')
        self.assertIsInstance(wrapped, sp.AfterResponse)
        self.assertEqual((wrapped.app, wrapped.caller), ('application', sp.current()))


class Driver:
    """A database connection double: every statement and the transaction's end, in order."""

    def __init__(self, events, *, revision=REVISION, failure=None, commit_failure=False):
        self.events, self.revision, self.failure, self.commit_failure = events, revision, failure, commit_failure

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.events.append(('rollback',) if kind else ('commit',))
        if self.commit_failure and kind is None:
            raise psycopg.OperationalError('synthetic commit lost')

    def execute(self, statement, parameters=()):
        self.events.append(('statement', statement))
        if statement == 'SELECT writer' and self.failure:
            raise self.failure
        if statement == sp.SETTING:
            return SimpleNamespace(fetchone=lambda: (self.revision,))
        if 'validate_caller' in statement:
            return SimpleNamespace(fetchone=lambda: (True,))
        return SimpleNamespace(fetchone=lambda: ({'saved': True},))


class Hooks(Off):
    """H2: each database seam clears once, after its commit, with the revision its own transaction left."""

    def store(self):
        target = installation()['database_targets']['web']
        return Store(make_conninfo(host=target['host'], dbname=target['database'], user=target['role'], password='synthetic.pw',
                                   sslmode='require'),
                     expected_host=target['host'])

    def control(self):
        from appointment_system.service_control import ControlDatabase, ControlSettings
        from .test_keys import ring
        settings = ControlSettings('host=localhost dbname=postgres user=abs_company password=synthetic.pw sslmode=require',
                                   installation()['database_targets']['company'], ring(purpose='company-session'))
        return ControlDatabase(settings)

    def seams(self):
        return (('Store._call', 'appointment_system.storage.psycopg.connect', lambda: self.store()._call('SELECT writer')),
                ('ControlDatabase.call', 'appointment_system.service_control.psycopg.connect',
                 lambda: self.control().call('SELECT writer')))

    def test_a_committed_writer_sends_its_revision_once_after_the_commit(self):
        for name, target, call in self.seams():
            with self.subTest(seam=name):
                events = []
                recorder = Recorder(events)
                with mock.patch.object(sp, '_caller', recorder), mock.patch(target, return_value=Driver(events)):
                    self.assertEqual(call(), {'saved': True})
                statements = [event[1] for event in events if event[0] == 'statement']
                self.assertEqual(statements[-2:], ['SELECT writer', sp.SETTING])
                self.assertEqual(events[-2:], [('commit',), ('send', REVISION)])
                self.assertEqual(recorder.sent, [REVISION])

    def test_while_off_the_setting_is_never_read(self):
        for name, target, call in self.seams():
            with self.subTest(seam=name):
                events = []
                with mock.patch(target, return_value=Driver(events)):
                    call()
                self.assertNotIn(('statement', sp.SETTING), events)
                self.assertEqual(events[-1], ('commit',))

    def test_a_rollback_a_lost_commit_or_a_malformed_setting_sends_nothing(self):
        failure = type('SyntheticFailure', (psycopg.Error,), {'sqlstate': '40001'})('synthetic')
        for name, target, call in self.seams():
            for case, driver in (('rollback', dict(failure=failure)), ('lost commit', dict(commit_failure=True)),
                                 ('no setting', dict(revision=None)), ('malformed', dict(revision=REVISION.upper())),
                                 ('short', dict(revision=REVISION[:10]))):
                with self.subTest(seam=name, case=case):
                    events = []
                    recorder = Recorder(events)
                    with mock.patch.object(sp, '_caller', recorder), mock.patch(target, return_value=Driver(events, **driver)):
                        try:
                            call()
                        except Exception:
                            pass
                    self.assertEqual(recorder.sent, [])

    def test_each_call_is_its_own_transaction_and_sends_its_own_revision(self):
        events = []
        recorder = Recorder(events)
        drivers = [Driver(events, revision=REVISION), Driver(events, revision=OTHER)]
        with mock.patch.object(sp, '_caller', recorder), \
                mock.patch('appointment_system.storage.psycopg.connect', side_effect=drivers):
            store = self.store()
            store._call('SELECT writer')
            store._call('SELECT writer')
        self.assertEqual(recorder.sent, [REVISION, OTHER])


class OwnerConnection:
    autocommit = True

    def __init__(self, events, *, actual=None, revision=REVISION):
        self.events, self.revision = events, revision
        target = OwnerHooks.facts()['database_targets']['migration']
        self.actual = actual or (target['database'], target['role'], True)

    @contextmanager
    def transaction(self):
        self.events.append(('begin',))
        try:
            yield
        except BaseException:
            self.events.append(('rollback',))
            raise
        self.events.append(('commit',))

    def execute(self, statement, parameters=()):
        self.events.append(('statement', statement))
        if 'current_database(),session_user,pg_has_role' in statement:
            return SimpleNamespace(fetchone=lambda: self.actual)
        if statement == 'SELECT current_database(),session_user':
            return SimpleNamespace(fetchone=lambda: self.actual[:2])
        if statement == sp.SETTING:
            return SimpleNamespace(fetchone=lambda: (self.revision,))
        return SimpleNamespace(fetchone=lambda: None)


class OwnerHooks(Off):
    @staticmethod
    def facts():
        value = installation()
        value['database_targets']['migration'] = dict(value['database_targets']['web'], role='abs_owner')
        return value

    def test_owner_reads_the_revision_before_its_commit_and_clears_after_it(self):
        from tools import setup
        events = []
        recorder = Recorder(events)
        with mock.patch.object(sp, '_caller', recorder):
            with setup.owner(OwnerConnection(events), Installation.parse(self.facts())):
                events.append(('work',))
        self.assertEqual(events[-4:], [('work',), ('statement', sp.SETTING), ('commit',), ('send', REVISION)])
        self.assertEqual(events[0], ('begin',))

    def test_owner_sends_nothing_on_a_refusal_a_failure_or_while_off(self):
        from tools import setup
        cases = (('not the owner', dict(actual=('postgres', 'abs_owner', False)), None),
                 ('failed work', {}, RuntimeError('work failed')), ('malformed', dict(revision='x'), None))
        for name, options, failure in cases:
            with self.subTest(case=name):
                events = []
                recorder = Recorder(events)
                with mock.patch.object(sp, '_caller', recorder):
                    try:
                        with setup.owner(OwnerConnection(events, **options), Installation.parse(self.facts())):
                            if failure:
                                raise failure
                    except (setup.SetupError, RuntimeError):
                        pass
                self.assertEqual(recorder.sent, [])
        events = []
        with setup.owner(OwnerConnection(events), Installation.parse(self.facts())):
            pass
        self.assertNotIn(('statement', sp.SETTING), events)

    def install_schema(self, before, after, *, on=True):
        from tools import setup
        events, revisions = [], [before, after]
        recorder = Recorder(events)
        connection = OwnerConnection(events)
        profile = mock.Mock()
        profile.installation = Installation.parse(self.facts())

        @contextmanager
        def migration_connection(url, installation_value):
            yield connection

        apply = mock.Mock(side_effect=lambda value: events.append(('apply',)))
        stored = mock.Mock(side_effect=lambda value: events.append(('stored',)) or revisions.pop(0))
        environment = {sp.URL_NAME: URL, sp.KEY_NAME: KEY} if on else {}
        with mock.patch('appointment_system.runtime.operator_release', return_value=(Path('release'), 'digest')), \
                mock.patch('appointment_system.configuration.load', return_value=profile), \
                mock.patch('tools.install.connections.migration_connection', migration_connection), \
                mock.patch('appointment_system.migrate.apply', apply), \
                mock.patch.object(setup, 'stored_revision', stored), \
                mock.patch.object(sp.SitePurge, 'send', lambda self, revision: recorder.send(revision)), \
                mock.patch('sys.stdout'):
            self.assertEqual(setup.main(['install-schema'], environment=environment), 0)
        return events, recorder

    def test_install_schema_clears_only_when_the_stored_revision_changed(self):
        events, recorder = self.install_schema(REVISION, OTHER)
        self.assertEqual([event for event in events if event[0] in ('stored', 'apply', 'send')],
                         [('stored',), ('apply',), ('stored',), ('send', OTHER)])
        events, recorder = self.install_schema(REVISION, REVISION)
        self.assertEqual(recorder.sent, [])
        events, recorder = self.install_schema(None, OTHER)
        self.assertEqual(recorder.sent, [OTHER])
        events, recorder = self.install_schema(REVISION, OTHER, on=False)
        self.assertNotIn(('stored',), events)
        self.assertEqual(recorder.sent, [])

    def test_stored_revision_reads_nothing_before_the_read_exists(self):
        from tools import setup

        class Connection:
            def __init__(self, exists, row):
                self.exists, self.row, self.statements = exists, row, []

            def execute(self, statement):
                self.statements.append(statement)
                if 'to_regclass' in statement:
                    return SimpleNamespace(fetchone=lambda: (self.exists,))
                return SimpleNamespace(fetchone=lambda: self.row)

        connection = Connection(False, (REVISION,))
        self.assertIsNone(setup.stored_revision(connection))
        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(setup.stored_revision(Connection(True, (REVISION,))), REVISION)
        self.assertIsNone(setup.stored_revision(Connection(True, None)))


if __name__ == '__main__':
    unittest.main()
