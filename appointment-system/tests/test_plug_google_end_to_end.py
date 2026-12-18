"""The full Google approval through the plug, end to end (contract `docs/room-plug.md` §15.2, §17, §22; plan chunk 01
§19.4), all invented: the room asks for a one-time link, the approver opens it on the website's approval page in
another browser, Google's consent starts through `owner-start` (a repair link) or `connect-start` (a connect link),
the engine's own pretend Google answers at the callback, and the website installs the permission at once with the
issuing lease's own session (or the attempt waits for `connections.finish`).

It also keeps every real-database check of the approval flow from the removed `test_sql_resource_http.py` (build map
§9, request R12), each now reached through the plug. The fixture is `test_plug_end_to_end.Website`.
"""
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from appointment_system.service_control import ControlError
from tools.checks.sql_target import literal
from . import plug_room as room
from .test_plug_end_to_end import GOOGLE_CLIENT, Person, Session, Website

APPROVED = '/company/google-repair#approved='
EMAILS = {'calendar_meera': 'meera@example.test', 'client_sheet': 'practice@example.test',
          'agency_sheet': 'agency@example.test'}


class Approval(Website):
    def setUp(self):
        super().setUp()
        self.master = Person('master')
        self.team = Session(self.master)

    # ---- the steps outside the room ----
    def browser_for(self):
        """A browser that has never seen the website (the approver's own)."""
        browser = TestClient(self.app, base_url=room.WEBSITE_ORIGIN, follow_redirects=False)
        self.addCleanup(browser.close)
        return browser

    def open(self, link, browser=None):
        """The approver opens the link: the approval page, then its start step. Answers (start answer, browser)."""
        browser = browser or self.browser_for()
        kind, value = urlsplit(link).fragment.split('=', 1)
        identifier, secret = value.split('.')
        page = browser.get('/company/google-repair')
        self.assertEqual(page.status_code, 200)
        self.assertIn('The link works once and expires after ten minutes.',
                      browser.get('/api/company/google-repair.js').text)
        step = {'connect': 'connect-start', 'link': 'owner-start'}[kind]
        start = browser.post('/api/company/resources/' + step, json={'operation_id': identifier, 'secret': secret},
                             headers={'Origin': room.WEBSITE_ORIGIN})
        return start, browser

    def answer(self, start, browser, resource, **query):
        """Google's screens done by the resource's owner, then Google sends the browser back to the callback."""
        state = self.google.expect(start.json()['authorization_url'], resource, EMAILS[resource])
        params = {'state': state, 'code': 'synthetic-code'} | query
        return browser.get('/api/company/resources/callback', params={k: v for k, v in params.items() if v is not None})

    def approve(self, link, resource, *, browser=None):
        start, browser = self.open(link, browser)
        self.assertEqual(start.status_code, 200, start.text)
        back = self.answer(start, browser, resource)
        self.assertEqual(back.status_code, 303, back.text)
        return back.headers['location']

    def connect(self, session, resource):
        answer = self.ok(session, 'connections.link', {'operation_id': room.operation(), 'resource': resource,
                                                       'reason': 'Connect from the room'})
        return answer['connect_link']

    def grants(self):
        return self.count('google_resource_grants', 'revoked_at IS NULL')

    def connected(self, session):
        return {item['resource']: item['connected']
                for item in self.ok(session, 'website.read')['connections']['google']['resources']}

    def pending(self, session):
        return self.ok(session, 'website.read')['connections']['google']['pending']

    def obligation(self, booking, role='client'):
        """A paid booking whose row in the `role` record copy is still to be written (its checkout queued that row;
        the payment is arranged directly, because these bookings are paid to the provider, not online)."""
        self.assertEqual(self.count('delivery_jobs', "kind='sheet_booking' AND state='pending' AND recipient_role=" +
                                    literal(role + '_sheet') + ' AND booking_id=' + literal(booking['booking'])), 1)
        self.db.sql('SET session_replication_role=replica;'
                    'INSERT INTO appointment_system.accepted_payments(booking_id,observation_id,merchant_id,mode,payment_id)'
                    ' VALUES(' + literal(booking['booking']) + ",gen_random_uuid(),'SyntheticMerchant','test',"
                    "'pay_synthetic');")


class Installed(Approval):
    def test_a_provider_calendar_the_client_copy_and_the_team_copy_are_installed_at_once(self):
        client = Session(Person('client_owner'))
        self.assertNotIn('connections', self.ok(client, 'website.read'))
        self.ok(self.team, 'website.read')
        sessions_before = self.count('control_company_sessions')
        leases_before = self.count('plug_leases')

        # A provider's calendar, the client's record copy and the team's own record copy, each by the master.
        location = self.approve(self.connect(self.team, 'calendar_meera'), 'calendar_meera')
        self.assertEqual(location, APPROVED + 'installed')
        self.assertEqual(self.google.asked, sorted(self.google.scopes('calendar_meera')))
        self.assertTrue(self.connected(self.team)['calendar_meera'])
        self.assertEqual(self.approve(self.connect(self.team, 'client_sheet'), 'client_sheet'), APPROVED + 'installed')
        self.assertTrue(self.connected(self.team)['client_sheet'])
        self.assertEqual(self.approve(self.connect(self.team, 'agency_sheet'), 'agency_sheet'), APPROVED + 'installed')
        self.assertTrue(self.connected(self.team)['agency_sheet'])
        # A client key never reads the connections, the team's own copy least of all (contract §17).
        self.assertNotIn('agency', str(self.ok(client, 'website.read')))
        self.assertEqual(self.grants(), 3)
        self.assertEqual(self.pending(self.team), [])
        # The approval pages made no company session and no lease (R12: no login is made for the approver).
        self.assertEqual(self.count('control_company_sessions'), sessions_before)
        self.assertEqual(self.count('plug_leases'), leases_before)
        self.assertEqual(self.count('google_resource_attempts', "result='saved'"), 3)

    def test_a_link_works_once_and_dies_with_its_lease(self):
        link = self.connect(self.team, 'calendar_meera')
        self.assertEqual(self.approve(link, 'calendar_meera'), APPROVED + 'installed')
        again, _ = self.open(link)
        self.assertEqual(again.status_code, 401)
        # Signing out ends the lease and every link it issued; the link no longer starts Google.
        link = self.connect(self.team, 'client_sheet')
        self.assertEqual(self.ok(self.team, 'plug.sign_out'), {'code': 'signed_out'})
        calls = len(self.google.calls)
        start, _ = self.open(link)
        self.assertEqual(start.status_code, 401)
        self.assertEqual(len(self.google.calls), calls)

    def test_an_answer_the_website_could_not_install_waits_for_google_finish(self):
        # R12: a callback alone stages and installs nothing; here a passing failure stops the install at once, and
        # the master finishes it with `connections.finish` (one signed request, RD-48).
        link = self.connect(self.team, 'calendar_meera')
        failing = patch('appointment_system.owner_operations.finish_for',
                        side_effect=ControlError('company_unavailable', 503))
        with failing:
            self.assertEqual(self.approve(link, 'calendar_meera'), APPROVED + 'pending')
        self.assertEqual(self.grants(), 0)
        pending = self.pending(self.team)
        self.assertEqual([item['resource'] for item in pending], ['calendar_meera'])
        body = {'attempt_id': pending[0]['attempt_id']}
        self.refused(Session(Person('client_owner')), 'connections.finish', body, code='not_allowed', status=403)
        self.assertEqual(self.ok(self.team, 'connections.finish', body)['code'], 'saved')
        self.assertEqual(self.grants(), 1)
        self.assertTrue(self.connected(self.team)['calendar_meera'])
        self.assertEqual(self.pending(self.team), [])


class MinuteNine(Approval):
    """The issuer's room session began nine minutes ago; it issues a repair link (its request makes the session fresh
    for ten minutes, P-2), and the approver opens it at minute nine of the link; Google answers before minute ten: it
    works (`owner_resource_link_context` and `resource_consent_current` re-check the issuing lease's freshness at both
    steps). After the link's ten minutes, Google's answer is recorded as failed."""

    def setUp(self):
        super().setUp()
        self.team = Session(self.master, started=540)
        self.booking = self.book('meera', 2)
        self.obligation(self.booking)

    def repair(self):
        answer = self.ok(self.team, 'connections.link', {
            'operation_id': room.operation(), 'resource': 'client_sheet', 'reference': self.booking['reference'],
            'reason': 'Repair from the room'})
        self.assertEqual(self.record('connections.link')['booking_id'], self.booking['booking'])
        self.assertIn('/company/google-repair#link=', answer['owner_link'])
        return answer['owner_link']

    def test_minute_nine_still_works(self):
        self.ok(self.team, 'website.read')
        lease = self.lease(self.team)
        self.assertEqual(self.db.scalar("SELECT extract(epoch FROM fresh_until-last_used_at)::int FROM appointment_system."
                                        'plug_leases WHERE id=' + literal(lease['id']) + ';'), '600')
        link = self.repair()
        self.advance(540)
        start, browser = self.open(link)
        self.assertEqual(start.status_code, 200, start.text)
        self.advance(50)
        back = self.answer(start, browser, 'client_sheet')
        self.assertEqual((back.status_code, back.headers['location']), (303, APPROVED + 'installed'))
        self.assertEqual(self.grants(), 1)

    def test_after_ten_minutes_googles_answer_is_recorded_as_failed(self):
        link = self.repair()
        self.advance(540)
        start, browser = self.open(link)
        self.assertEqual(start.status_code, 200, start.text)
        self.advance(70)
        back = self.answer(start, browser, 'client_sheet')
        self.assertEqual(back.status_code, 303, back.text)
        self.assertEqual(back.headers['location'], APPROVED + 'failed')
        self.assertEqual(self.grants(), 0)
        self.assertEqual(self.pending(self.team), [])

    def test_a_link_opened_after_its_ten_minutes_never_starts_google(self):
        link = self.repair()
        self.advance(601)
        start, _ = self.open(link)
        self.assertEqual(start.status_code, 401)
        self.assertNotIn(self.google.token, self.google.calls)


class Refusals(Approval):
    """The approval-flow checks of the removed `test_sql_resource_http.py` (R12), through the plug."""

    def test_invalid_repair_links_and_nil_ids_never_request_google_access(self):
        booking = self.book('meera', 2)
        body = {'operation_id': room.operation(), 'resource': 'client_sheet', 'reference': booking['reference'],
                'reason': 'Repair from the room'}
        self.refused(self.team, 'connections.link', body, code='existing_obligation_required', status=409)
        for field in ('operation_id', 'reference'):
            answer = self.send(self.team, 'connections.link', body | {field: str(UUID(int=0))})
            self.assertIn(answer.status_code, (401, 422), (field, answer.text))
        browser = self.browser_for()
        for headers, status in (({'Origin': 'https://foreign.example.test'}, 403), ({'Origin': room.WEBSITE_ORIGIN}, 401)):
            for step in ('owner-start', 'connect-start'):
                start = browser.post('/api/company/resources/' + step,
                                     json={'operation_id': str(uuid4()), 'secret': 'a' * 64}, headers=headers)
                self.assertEqual(start.status_code, status, (step, start.text))
        answer = self.send(self.team, 'connections.finish', {'attempt_id': str(UUID(int=0))})
        self.assertIn(answer.status_code, (401, 409, 422), answer.text)
        self.assertEqual(self.google.calls, [])
        self.assertEqual(self.grants(), 0)

    def test_a_cancelled_or_failed_reconnection_keeps_the_installed_permission(self):
        self.assertEqual(self.approve(self.connect(self.team, 'calendar_meera'), 'calendar_meera'),
                         APPROVED + 'installed')
        saved = self.db.scalar("SELECT md5(string_agg(row_to_json(g)::text,'' ORDER BY id)) "
                               'FROM appointment_system.google_resource_grants g;')
        for failure in ('cancelled', 'provider'):
            with self.subTest(failure=failure):
                start, browser = self.open(self.connect(self.team, 'calendar_meera'))
                self.google.failing = failure == 'provider'
                query = {'error': 'access_denied', 'code': None} if failure == 'cancelled' else {'code': 'refused-code'}
                back = self.answer(start, browser, 'calendar_meera', **query)
                self.google.failing = False
                self.assertEqual((back.status_code, back.headers['location']), (303, APPROVED + 'failed'))
                self.assertEqual(self.pending(self.team), [])
                self.assertEqual(self.db.scalar("SELECT md5(string_agg(row_to_json(g)::text,'' ORDER BY id)) "
                                                'FROM appointment_system.google_resource_grants g;'), saved)

    def test_a_malformed_callback_or_an_unrelated_browser_cannot_consume_an_attempt(self):
        start, browser = self.open(self.connect(self.team, 'calendar_meera'))
        state = self.google.expect(start.json()['authorization_url'], 'calendar_meera', EMAILS['calendar_meera'])
        stranger = self.browser_for()
        back = stranger.get('/api/company/resources/callback', params={'state': state, 'code': 'synthetic-code'})
        self.assertEqual(back.status_code, 401)
        for params in ({'state': state, 'code': 'x', 'error': 'access_denied'}, {'state': state, 'code': 'x' * 4097},
                       {'state': state, 'extra': 'untrusted'}, {'state': 'malformed', 'code': 'x'}):
            with self.subTest(keys=tuple(params)):
                self.assertEqual(browser.get('/api/company/resources/callback', params=params).status_code, 401)
        doubled = browser.get('/api/company/resources/callback?state=' + state + '&state=' + state + '&code=x')
        self.assertEqual(doubled.status_code, 401)
        self.assertEqual(self.google.calls, [])
        back = browser.get('/api/company/resources/callback', params={'state': state, 'code': 'synthetic-code'})
        self.assertEqual((back.status_code, back.headers['location']), (303, APPROVED + 'installed'))
        replay = browser.get('/api/company/resources/callback', params={'state': state, 'code': 'synthetic-code'})
        self.assertEqual(replay.status_code, 401)

    def test_the_approval_page_is_private(self):
        browser = self.browser_for()
        for path in ('/company/google-repair', '/api/company/google-repair.js'):
            page = browser.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn('no-store', page.headers['cache-control'])
            self.assertNotIn('synthetic-secret', page.text)
            self.assertNotIn(GOOGLE_CLIENT, page.text)
        self.assertEqual(self.google.calls, [])
