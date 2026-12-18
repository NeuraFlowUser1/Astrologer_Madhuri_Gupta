"""The move from practice money to real money (runbook `docs/format-3-payments-runbook.md` §9, steps 0 to 4), end to end
on a sealed copy installed into a throwaway production project (plan chunk 07 §6.1; ledger P3 E6, MR-24).

What runs where:

- The test installs a sealed copy (the folder named by `BOOKING_MOVE_TO_LIVE_SOURCE`, for example the real sealed
  release folder; by default a test-sealed copy built in a temporary folder from this package's own files) into a new
  Git project whose installation is `production`, and makes a fresh database for it on the owned target
  (`BOOKING_SQL_TEST_TARGET`).
- Everything else runs in one child process that imports only the installed copy (this file is its script; `python -I`
  keeps every other folder off the module path). It builds the database with the copy's own `tools/setup.py`, makes
  the team's account steps through `tools/payments.py`'s entry function `main`, and starts the copy's hosted
  composition (`hosting.create_hosted_application`) from a host environment, so "one redeploy" (runbook step 1) is the
  application started again from a new environment: `BOOKING_PAYMENT_MODE=live`, fresh live webhook secrets, live
  host values.
- Three boundaries are replaced, nothing else: the database transport (an owned local Unix socket instead of TLS, as
  `test_setup_contained` does), the payment company (a pretend Razorpay through `httpx.MockTransport`, given to each
  adapter by a test-only patch of its constructor, the pattern of `test_razorpay`) and the worker's signed read of the
  booking switch (a pretend worker through the projection reader's own `transport`). A guard in the child refuses and
  counts every other network connection, name lookup, new process and any opening of the source or release folders;
  the test asserts it counted nothing.

The cast (all invented): Asha has her own account and offers both routes (RD-88); Bina is paid into the website's
one account (RD-90); Cara's real keys are not ready at opening. What runs is the runbook's order: a practice payment
in test mode; step 0 (while its notice waits, the team's `ready-for-live` and a real record's `connect` refuse, naming
the open practice work; once the payment lane ran, `ready`); step 1's one redeploy; step 2's `connect` and `retire`;
step 3's `check` of everyone; step 4's opening; a live payment for Asha and one for Bina; old practice notices refused;
an undeclared and a malformed mode refused. Every key, secret and identity is made up here and never leaves the test.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).absolute()
RELEASE = HERE.parents[1]
# The folder to install from: a sealed release folder (strictly verified). Unset: a test-sealed copy of this package.
SOURCE = 'BOOKING_MOVE_TO_LIVE_SOURCE'
DATABASE = 'abs_move_to_live'
CHILD_FLAG = '--move-to-live-child'
ORIGIN = 'https://practice.example.test'
CLIENT_ADDRESS = '203.0.113.24'
GOOGLE_CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
# The website's people: (provider id, merchant, practice key, live key). Practice and real keys of one person are the
# same Razorpay account (runbook step 0), so one merchant id per holder.
ASHA = ('asha', 'AshaMerchant1', 'rzp_test_A1', 'rzp_live_A1')
WEBSITE = ('*', 'SiteMerchant1', 'rzp_test_W1', 'rzp_live_W1')
CARA = ('cara', 'CaraMerchant1', 'rzp_test_C1', 'rzp_live_C1')


def made(word):
    """A fresh invented secret (a `.` inside, so it never looks like a real key)."""
    return word + '.' + secrets.token_hex(12)


def business_document():
    """The saved document: the smallest complete format 3 document (`settings_v3_cases.base`) with three people."""
    from tests.settings_v3_cases import base, provider, service
    document = base()
    document['providers'] = [
        # RD-88: Asha lets the visitor choose between paying online and paying at the conversation.
        provider('asha', payment=dict(provider()['payment'], direct=True)),
        # RD-90: Bina is paid into the website's one account.
        provider('bina', names={'hi': 'बीना जी', 'en': 'Bina ji'}, payment=dict(provider()['payment'], account='website')),
        provider('cara', names={'hi': 'कारा जी', 'en': 'Cara ji'})]
    document['services'] = [service('asha-first', 'asha'), service('bina-first', 'bina'), service('cara-first', 'cara')]
    return document


# ---------------------------------------------------------------------------------------------------------------------
# The parent: installs the copy and makes the database, runs the child once, then each test reads one part of its record.
# ---------------------------------------------------------------------------------------------------------------------

@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class MoveToLive(unittest.TestCase):
    record = None

    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg import sql
        from tools.checks.sql_target import SQLTarget
        from tools.install.package import SEALED, build, install, inventory, verify
        from tests.fixtures import installation
        target = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        target.check_owned()
        socket_folder = target.native_socket()
        temporary = tempfile.TemporaryDirectory(prefix='abs-move-to-live-')
        cls.addClassCleanup(temporary.cleanup)
        home = Path(temporary.name)
        if os.environ.get(SOURCE):
            source = Path(os.environ[SOURCE]).absolute()
        else:
            source = home / 'sealed-copy'
            for name in inventory(RELEASE):
                destination = source / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(RELEASE / name, destination)
            build(source, release='2.0.0-rc.1', test_copy=True)
        # Strict: a development build is refused here, as every hosted entry refuses it.
        cls.release = verify(source)
        if not re.fullmatch(SEALED, cls.release['release']):
            raise AssertionError('A sealed release is required, not ' + cls.release['release'])
        project = home / 'website'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        facts = installation()
        facts['environment'] = 'production'
        facts['origin'] = ORIGIN
        logins = {'web': 'appointment_system_web', 'worker': 'abs_worker'}
        facts['database_targets'] = {purpose: {'host': 'localhost', 'database': DATABASE, 'role': role, 'port': 5432,
                                               'pooling': False} for purpose, role in logins.items()}
        facts['database_targets']['migration'] = {'host': 'localhost', 'database': DATABASE, 'role': 'postgres',
                                                  'port': 5432, 'pooling': False}
        settings = project / 'appointment-settings'
        settings.mkdir()
        (settings / 'project.json').write_text(json.dumps(facts))
        (settings / 'business-settings.json').write_text(json.dumps(business_document()))
        install(source, project, expected_root=project, installation_id=facts['installation_id'],
                project_id=facts['project_id'])
        cls.facts = facts
        with psycopg.connect(host=socket_folder, dbname='postgres', user='postgres', autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(DATABASE)))
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(DATABASE)))
            for role in logins.values():
                if admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone() is None:
                    admin.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
                                          'NOBYPASSRLS').format(sql.Identifier(role)))
                    cls.addClassCleanup(cls.forget_role, socket_folder, role)
        # Class clean-ups run last first: the database goes before the logins this test made.
        cls.addClassCleanup(cls.forget_database, socket_folder)
        environment = {name: value for name, value in os.environ.items()
                       if name not in ('PYTHONPATH', 'PYTHONHOME') and not name.startswith(('BOOKING_', 'PG', 'VERCEL'))}
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        blocked = sorted({str(RELEASE.parent), str(source)})
        reply = subprocess.run([sys.executable, '-I', str(HERE), CHILD_FLAG, str(project), socket_folder, *blocked],
                               cwd=project, env=environment, capture_output=True, text=True, timeout=300)
        if reply.returncode != 0:
            raise AssertionError('The move to live did not finish:\n' + reply.stderr[-6000:])
        cls.record = json.loads(reply.stdout.strip().splitlines()[-1])
        if os.environ.get(SOURCE):
            # The installed-from folder is exactly as it was (no file added, changed or removed).
            if verify(source) != cls.release:
                raise AssertionError('The source folder changed during the run.')

    @staticmethod
    def forget_database(socket_folder):
        import psycopg
        from psycopg import sql
        with psycopg.connect(host=socket_folder, dbname='postgres', user='postgres', autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(DATABASE)))

    @staticmethod
    def forget_role(socket_folder, role):
        import psycopg
        from psycopg import sql
        with psycopg.connect(host=socket_folder, dbname='postgres', user='postgres', autocommit=True) as admin:
            admin.execute(sql.SQL('DROP ROLE IF EXISTS {}').format(sql.Identifier(role)))

    def step(self, name):
        return self.record['steps'][name]

    def test_the_child_ran_the_installed_sealed_copy_and_nothing_else(self):
        copy = self.record['copy']
        self.assertEqual(copy['release_digest'], self.release['content_digest'])
        self.assertEqual(copy['release'], self.release['release'])
        self.assertTrue(copy['modules_inside_copy'], copy)
        self.assertEqual(copy['environment'], 'production')

    def test_the_guard_counted_no_connection_lookup_process_or_outside_file(self):
        self.assertEqual(self.record['guard'], [])
        self.assertEqual(self.record['leaks'], {'record': 0, 'team': 0})
        pretend = self.record['pretend']
        # Every provider request went to the pretend Razorpay, none to the network.
        self.assertGreater(pretend['requests'], 0)
        self.assertEqual(pretend['hosts'], ['api.razorpay.com'])

    def test_practice_payment_and_step_0(self):
        practice = self.step('practice')
        self.assertEqual([answer['code'] for answer in practice['connected']], ['active', 'active', 'active'])
        self.assertEqual(practice['payment']['checkout_mode'], 'test')
        self.assertTrue(practice['payment']['key_id'].startswith('rzp_test_'))
        self.assertEqual(practice['payment']['webhook'], [200, {'received': True}])
        self.assertEqual(practice['payment']['state'], 'confirmed')
        # Step 0: while the practice notice waits, the runbook's counts find practice work (its order and its notice).
        # Changed in session 07 (the main agent's ruling on lane E6's request in E7/requests.md, plan chunk 07 §6.1:
        # "refusal while test-mode work is unresolved" is made real in code): the team's step before the switch
        # (`ready-for-live`) and `connect` of a real record both refuse, naming the same counts, before Razorpay is
        # asked and changing nothing; once the payment lane ran, the counts are 0 and the step answers `ready`.
        counts = {'payment_orders': 1, 'payment_cases': 0, 'provider_inbox': 1}
        self.assertEqual(practice['step_0_before'], counts)
        open_work = {'status': 'refused', 'code': 'practice_work_open', 'practice_work': counts,
                     'message': 'Practice payment work is still open (1 unfinished practice payment, 1 unread practice '
                                'notice from Razorpay): let the payment lane finish it, or reset the database, before '
                                'moving to real money.'}
        refused = practice['refused']
        self.assertEqual(refused['ready'], dict(open_work, step='ready-for-live'))
        self.assertEqual(refused['connect'], dict(open_work, step='connect'))
        self.assertEqual(refused['provider_requests'], 0)
        self.assertTrue(refused['state_unchanged'])
        zero = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 0}
        self.assertEqual(practice['step_0_after'], zero)
        self.assertEqual(practice['ready_after'], {'code': 'ready', 'step': 'ready-for-live', 'practice_work': zero})

    def test_step_1_one_redeploy_declares_live_with_fresh_secrets(self):
        switch = self.step('switch')
        self.assertEqual(switch['evidence']['payment_mode'],
                         {'declared': 'live', 'build': 'sealed', 'accepted': ['live'], 'reason': 'payment_mode_declared'})
        self.assertEqual(switch['evidence']['provider_accounts'], ['*', 'asha', 'cara'])
        self.assertEqual(switch['evidence']['provider_accounts_refused'], [])
        # Before `connect` her practice row is still the database's, so the read still offers both routes; her online
        # checkout cannot start (the host has no record of that mode any more) and marks her; she then stays bookable
        # with the visit route only (RD-88), until her real record is connected.
        before = switch['before_connect']
        self.assertEqual(before['routes_at_redeploy'], ['online', 'direct'])
        self.assertEqual(before['checkout'], [503, 'payment_not_configured'])
        self.assertEqual(before['problem'], 'host_keys_missing')
        self.assertEqual((before['routes'], before['bookable']), (['direct'], True))

    def test_step_2_connect_retires_the_practice_rows_and_retire_closes_the_unready(self):
        connected = self.step('connect')
        for answer, (holder, merchant, _, live) in ((connected['asha'], ASHA), (connected['website'], WEBSITE)):
            self.assertEqual(answer['code'], 'active')
            self.assertEqual((answer['mode'], answer['merchant_id'], answer['key_last_four']), ('live', merchant, live[-4:]))
        for holder in ('asha', 'website'):
            rows = connected['state'][holder]
            self.assertEqual([(row['mode'], row['state']) for row in rows], [('live', 'active'), ('test', 'retired')])
        self.assertEqual(connected['cara']['check']['code'], 'missing')
        self.assertEqual(connected['cara']['check']['problem'], 'host_keys_missing')
        self.assertEqual(connected['cara']['retire'], {'code': 'retired', 'provider_id': 'cara', 'step': 'retire'})
        self.assertEqual(connected['cara']['waiting']['code'], 'waiting')
        self.assertEqual(connected['cara']['waiting']['mode'], 'live')

    def test_step_3_every_check_passes_or_says_why(self):
        checks = self.step('check')
        for holder in ('asha', 'website'):
            self.assertEqual((checks[holder]['code'], checks[holder]['mode'], checks[holder]['problem']), ('passed', 'live', None))
        self.assertEqual(checks['cara'], {'code': 'waiting', 'provider_id': 'cara', 'step': 'check'})

    def test_step_4_booking_opens_and_a_live_payment_completes(self):
        opening = self.step('opening')
        self.assertEqual(opening['routes'], {'asha': ['online', 'direct'], 'bina': ['online'], 'cara': []})
        self.assertEqual(opening['bookable'], {'asha': True, 'bina': True, 'cara': False})
        for who, key in (('asha', ASHA[3]), ('bina', WEBSITE[3])):
            payment = opening['payments'][who]
            self.assertEqual((payment['checkout_mode'], payment['key_id']), ('live', key))
            self.assertEqual(payment['webhook'], [200, {'received': True}])
            self.assertEqual(payment['state'], 'confirmed')
            self.assertEqual(payment['accepted_mode'], 'live')
        # After the redeploy no practice key reaches the payment company.
        self.assertEqual(opening['practice_keys_after_switch'], [])

    def test_old_practice_notices_are_refused_after_the_switch(self):
        refused = self.step('old_notices')
        self.assertEqual(refused, {'asha': [400, {'code': 'invalid_event'}], 'website': [400, {'code': 'invalid_event'}]})

    def test_an_undeclared_or_malformed_mode_is_refused(self):
        for case, reason in (('missing', 'payment_mode_missing'), ('malformed', 'payment_mode_invalid')):
            with self.subTest(case=case):
                answer = self.step('undeclared')[case]
                self.assertEqual(answer['evidence']['accepted'], [])
                self.assertEqual(answer['evidence']['reason'], reason)
                self.assertEqual(answer['connect'], {'code': 'mode_not_allowed', 'status': 'refused', 'step': 'connect'})
                self.assertEqual(answer['checkout'], [503, 'payment_not_configured'])
                self.assertEqual((answer['check']['code'], answer['check']['problem']), ('missing', 'host_keys_missing'))
                self.assertFalse(answer['bookable'])
                self.assertEqual((answer['restored']['code'], answer['restored']['problem']), ('passed', None))


# ---------------------------------------------------------------------------------------------------------------------
# The child: only the installed copy, behind the guard.
# ---------------------------------------------------------------------------------------------------------------------

class Guard:
    """Refuses and writes down every network connection, name lookup, new process and opening of a blocked folder."""

    def __init__(self, blocked):
        self.blocked = [Path(value) for value in blocked]
        self.seen = []

    def refuse(self, event, detail):
        self.seen.append([event, str(detail)[:200]])
        raise PermissionError('Refused by the move-to-live guard: ' + event)

    def __call__(self, event, arguments):
        if event == 'socket.connect':
            self.refuse(event, arguments[1])
        elif event in ('socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyname_ex', 'socket.gethostbyaddr'):
            self.refuse(event, arguments[0])
        elif event in ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.fork'):
            self.refuse(event, arguments[0] if arguments else '')
        elif event == 'open' and arguments and isinstance(arguments[0], (str, bytes, os.PathLike)):
            path = Path(os.fsdecode(arguments[0])).absolute()
            if path != HERE and any(path == root or root in path.parents for root in self.blocked):
                self.refuse(event, path.name)


class Pretend:
    """A pretend Razorpay: each key sees only its own account and mode, as the real one does."""

    def __init__(self, keys):
        self.keys = keys  # key id -> (merchant, mode, key secret)
        self.orders, self.payments, self.log = {}, {}, []

    def __call__(self, request):
        import httpx
        self.log.append((request.url.host, request.method, request.url.path, self.key(request)))
        account = self.account(request)
        if account is None:
            return httpx.Response(401, json={'error': {'code': 'BAD_REQUEST_ERROR'}})
        path = request.url.path.removeprefix('/v1/').split('/')
        if request.method == 'POST' and path == ['orders']:
            body = json.loads(request.content)
            order = {'id': 'order_' + uuid4().hex[:14], 'entity': 'order', 'amount': body['amount'], 'currency': 'INR',
                     'receipt': body['receipt'], 'partial_payment': False, 'status': 'created', 'amount_paid': 0,
                     'amount_due': body['amount'], 'attempts': 0, 'notes': [], 'created_at': 1}
            self.orders[order['id']] = (account, order)
            return httpx.Response(200, json=order)
        if request.method == 'GET' and path == ['orders']:
            items = [order for (owner, order) in self.orders.values() if owner == account
                     and request.url.params.get('receipt') in (None, order['receipt'])]
            items = items[:1] if request.url.params.get('count') == '1' else items
            return httpx.Response(200, json={'entity': 'collection', 'count': len(items), 'items': items})
        if request.method == 'GET' and path[0] == 'orders' and len(path) in (2, 3):
            owner, order = self.orders.get(path[1], (None, None))
            if owner != account:
                return httpx.Response(404, json={'error': {'code': 'BAD_REQUEST_ERROR'}})
            if len(path) == 2:
                return httpx.Response(200, json=order)
            items = [payment for payment in self.payments.values() if payment['order_id'] == order['id']]
            return httpx.Response(200, json={'entity': 'collection', 'count': len(items), 'items': items})
        if request.method == 'GET' and path[0] == 'payments' and len(path) == 2:
            payment = self.payments.get(path[1])
            if payment is None or self.orders[payment['order_id']][0] != account:
                return httpx.Response(404, json={'error': {'code': 'BAD_REQUEST_ERROR'}})
            return httpx.Response(200, json=payment)
        return httpx.Response(404, json={'error': {'code': 'BAD_REQUEST_ERROR'}})

    @staticmethod
    def key(request):
        value = request.headers.get('authorization', '')
        try:
            return base64.b64decode(value.split()[1]).decode().split(':')[0]
        except (IndexError, ValueError, UnicodeError):
            return None

    def account(self, request):
        try:
            key, secret = base64.b64decode(request.headers['authorization'].split()[1]).decode().split(':', 1)
        except (KeyError, IndexError, ValueError, UnicodeError):
            return None
        known = self.keys.get(key)
        return (known[0], known[1]) if known is not None and known[2] == secret else None

    def pay(self, order_id):
        """The visitor pays the whole order; Razorpay captures it (automatic capture, runbook step 3)."""
        _, order = self.orders[order_id]
        payment = {'id': 'pay_' + uuid4().hex[:14], 'entity': 'payment', 'amount': order['amount'], 'currency': 'INR',
                   'status': 'captured', 'order_id': order_id, 'method': 'upi', 'captured': True, 'amount_refunded': 0,
                   'refund_status': None, 'created_at': 2}
        self.payments[payment['id']] = payment
        order.update(status='paid', amount_paid=order['amount'], amount_due=0, attempts=1)
        return payment


class Child:
    """The runbook's order against the installed copy."""

    def __init__(self, project, socket_folder, direct):
        # `direct`: psycopg's own `connect`, for the owner's statements of this test (the copy's code goes through `local`).
        self.project, self.socket_folder, self.direct = project, socket_folder, direct
        self.facts = json.loads((project / 'appointment-settings/project.json').read_text())
        self.steps, self.days, self.outputs = {}, 1, []
        self.read_key = secrets.token_bytes(32)
        self.ring_keys = {purpose: secrets.token_bytes(32) for purpose in ('receipt', 'context', 'risk')}
        self.practice_hooks = {holder[0]: made(holder[0].strip('*') or 'site') for holder in (ASHA, WEBSITE, CARA)}
        self.live_hooks = {holder[0]: made(holder[0].strip('*') or 'site') for holder in (ASHA, WEBSITE, CARA)}
        self.key_secrets = {key: made('key') for holder in (ASHA, WEBSITE, CARA) for key in holder[2:]}
        self.pretend = Pretend({key: (holder[1], 'test' if key.startswith('rzp_test_') else 'live', self.key_secrets[key])
                                for holder in (ASHA, WEBSITE, CARA) for key in holder[2:]})

    # --- the database, as its owner, over the native socket ---

    def owner(self, statement, parameters=()):
        with self.direct(host=self.socket_folder, dbname=DATABASE, user='postgres', autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            row = cursor.fetchone() if cursor.description else None
            return row[0] if row else None

    def step_0(self):
        """Runbook step 0: the installation's database has no unresolved practice payment work."""
        return {'payment_orders': self.owner("SELECT count(*) FROM appointment_system.payment_orders WHERE mode='test' "
                                             'AND resolved_at IS NULL'),
                'payment_cases': self.owner('SELECT count(*) FROM appointment_system.payment_cases c JOIN '
                                            'appointment_system.payment_orders o USING(booking_id) '
                                            "WHERE o.mode='test' AND c.resolved_at IS NULL"),
                'provider_inbox': self.owner("SELECT count(*) FROM appointment_system.provider_inbox WHERE "
                                             "provider='razorpay' AND environment='test' AND processed_at IS NULL")}

    # --- the host environment of one deployment ---

    def ring(self, purpose):
        from appointment_system.keys import encode
        return json.dumps({'version': 1, 'installation_id': self.facts['installation_id'], 'environment': 'production',
                           'purpose': purpose, 'active': 'k1', 'keys': {'k1': encode(self.ring_keys[purpose])}})

    def url(self, role):
        return ('host=localhost port=5432 dbname=' + DATABASE + ' user=' + role + ' password=' + made('local')
                + ' sslmode=require')

    def value(self, holder, mode):
        """Her protected host value (runbook step 4; step 10 for the website's), one record of `mode`."""
        identifier, merchant, practice, live = holder
        key = practice if mode == 'test' else live
        hooks = self.practice_hooks if mode == 'test' else self.live_hooks
        document = {'version': 2, 'installation_id': self.facts['installation_id'], 'environment': 'production',
                    'provider': 'razorpay',
                    'accounts': [{'account_version': 'p1' if mode == 'test' else 'l1', 'merchant_id': merchant,
                                  'mode': mode, 'key_id': key, 'key_secret': self.key_secrets[key], 'state': 'active'}],
                    'webhooks': [{'merchant_id': merchant, 'mode': mode, 'secrets': [hooks[identifier]]}]}
        if identifier != '*':
            document['provider_id'] = identifier
        return json.dumps(document)

    def environment(self, values, mode):
        from appointment_system.payment_configuration import value_name
        environment = {'VERCEL': '1', 'VERCEL_ENV': 'production',
                       'BOOKING_DATABASE_URL': self.url('appointment_system_web'),
                       'BOOKING_WORKER_DATABASE_URL': self.url('abs_worker'),
                       'BOOKING_MIGRATION_DATABASE_URL': self.url('postgres'),
                       'BOOKING_CONTROL_READ_KEY': base64.urlsafe_b64encode(self.read_key).decode()}
        for purpose in self.ring_keys:
            environment['BOOKING_' + purpose.upper() + '_KEYS'] = self.ring(purpose)
        for holder, holder_mode in values:
            environment[value_name(holder[0])] = self.value(holder, holder_mode)
        if mode is not None:
            environment['BOOKING_PAYMENT_MODE'] = mode
        return environment

    def deploy(self, environment):
        """One deployment: the copy's hosted composition from this environment, as the host's entry starts it."""
        from fastapi.testclient import TestClient
        from appointment_system.hosting import create_hosted_application
        from appointment_system.runtime import contained_release
        _, digest = contained_release()
        app = create_hosted_application(dict(environment), release_digest=digest)
        client = TestClient(app, base_url=ORIGIN, headers={'x-vercel-forwarded-for': CLIENT_ADDRESS})
        from appointment_system.secret_configuration import booking_settings
        return client, booking_settings(environment)

    def team(self, environment, *arguments, keep_message=False):
        """One team step through `tools/payments.py`'s own entry function (runbook step 5's local command)."""
        from tools import payments
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = payments.main(list(arguments), environment=dict(environment))
        self.outputs.append(out.getvalue() + err.getvalue())
        answer = json.loads((out.getvalue() or err.getvalue()).strip())
        answer.pop('project', None)
        if code != 0 and not keep_message:
            answer.pop('message', None)
        return answer

    # --- the visitor ---

    def offered(self, client, service, day):
        response = client.get('/api/availability', params={'service_id': service, 'day': day, 'questions': 1})
        return response.status_code, response.json()

    def next_day(self):
        """A day of its own for each checkout (one booking and its buffer take two of a day's three starts)."""
        from zoneinfo import ZoneInfo
        self.days += 1
        return (datetime.now(ZoneInfo('Asia/Kolkata')).date() + timedelta(days=self.days)).isoformat()

    def checkout(self, client, settings, service, *, payment=None):
        status, offered = self.offered(client, service, self.next_day())
        if status != 200:
            raise AssertionError(('availability', service, status, offered))
        promise = offered['promise']
        secret = settings.receipt_key.issue()
        headers = {'Origin': ORIGIN, 'x-booking-receipt': secret}
        context = client.post('/api/checkout-context', json={}, headers=headers)
        if context.status_code != 200:
            raise AssertionError(('context', context.status_code, context.text))
        body = {'request_id': str(uuid4()), 'full_name': 'Synthetic Visitor', 'phone': '+919876543212',
                'service_id': service, 'starts_at': offered['slots'][0]['starts_at'], 'questions': 1,
                'birth_date': '1990-04-12', 'birth_time': '06:30', 'birth_place': 'Example town', 'notes': '',
                'normalization_version': 3, 'promise': promise, 'booking_for': 'self', 'language': 'en'}
        if payment is not None:
            body['payment'] = payment
        response = client.post('/api/checkout', json=body, headers=headers)
        return response, body, headers

    def notice(self, client, holder, secret, payment):
        """Razorpay's `payment.captured` notice for a payment, signed with `secret`."""
        body = json.dumps({'entity': 'event', 'account_id': 'acc_' + holder[1], 'event': 'payment.captured',
                           'contains': ['payment'], 'payload': {'payment': {'entity': payment}},
                           'created_at': 3}).encode()
        signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        response = client.post('/api/webhooks/razorpay', content=body,
                               headers={'x-razorpay-signature': signature, 'x-razorpay-event-id': 'evt_' + uuid4().hex[:14],
                                        'content-type': 'application/json'})
        return [response.status_code, response.json()]

    def worker_turns(self, environment):
        """The worker's payment notice lane until nothing is left (`recovery.run_payment_event_once`), on the host's
        own accounts."""
        from appointment_system.hosting import purpose_store
        from appointment_system.payment_configuration import host_payments
        from appointment_system.recovery import run_payment_event_once
        store, accounts = purpose_store(environment, 'worker'), host_payments(environment).accounts
        for _ in range(10):
            if run_payment_event_once(store, accounts, source='inbox')['processed'] == 0:
                return
        raise AssertionError('The payment lane did not finish.')

    def pay(self, client, settings, environment, holder, service, *, payment=None, hook=None, before_lane=None):
        """A visitor books online and pays; the notice arrives signed with the holder's current secret; the lane runs
        (`before_lane`, when given, runs while the notice still waits)."""
        response, body, headers = self.checkout(client, settings, service, payment=payment)
        if response.status_code != 200:
            raise AssertionError(('checkout', service, response.status_code, response.text))
        launch = response.json()['checkout']
        paid = self.pretend.pay(launch['order_id'])
        result = {'checkout_mode': launch['mode'], 'key_id': launch['key_id'],
                  'webhook': self.notice(client, holder, hook, paid)}
        result['step_0'] = self.step_0()
        if before_lane is not None:
            result['refused'] = before_lane()
        self.worker_turns(environment)
        status = client.post('/api/checkout/status', json={'request_id': body['request_id']}, headers=headers)
        result['state'] = status.json()['appointment_state'] if status.status_code == 200 else status.status_code
        result['accepted_mode'] = self.owner('SELECT a.mode FROM appointment_system.accepted_payments a JOIN '
                                             'appointment_system.bookings b ON b.id=a.booking_id WHERE b.request_id=%s',
                                             (body['request_id'],))
        return result

    def refused_while_practice_is_open(self, practice):
        """Runbook step 0 while the practice notice waits: the team's step before the switch refuses, naming the open
        practice work, and so does `connect` of Asha's real record (from the deployment the switch would make); neither
        asks the payment company anything or changes her account."""
        live = self.environment(((ASHA, 'live'), (WEBSITE, 'live'), (CARA, 'test')), 'live')
        requests, before = len(self.pretend.log), self.team(practice, 'state', '--provider', 'asha')['accounts']
        answer = {'ready': self.team(practice, 'ready-for-live', keep_message=True),
                  'connect': self.team(live, 'connect', '--provider', 'asha', '--version', 'l1', keep_message=True)}
        answer['provider_requests'] = len(self.pretend.log) - requests
        answer['state_unchanged'] = self.team(practice, 'state', '--provider', 'asha')['accounts'] == before
        return answer

    def routes(self, who):
        """The routes the read offers her now (077's `public_read_routes`), default first; none: not bookable."""
        return self.owner('SELECT to_jsonb(appointment_system.public_read_routes(p.specification,entry.item)) FROM '
                          'appointment_system.intake_settings s JOIN appointment_system.booking_policies p ON '
                          "p.version=s.policy_version CROSS JOIN LATERAL jsonb_array_elements(p.specification->'providers') "
                          "entry(item) WHERE s.singleton AND entry.item->>'id'=%s", (who,))

    def bookable(self, client, service):
        """Whether the website offers her free times (a closed person's service answers `invalid_request`)."""
        return self.offered(client, service, self.next_day())[0] == 200

    # --- the set-up the runbook starts from ---

    def install_database(self, environment):
        """The copy's own installer (`tools/setup.py`): schema, installation, logins."""
        from tools import setup
        for action in ('install-schema', 'initialize', 'register-logins'):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                if setup.main([action], dict(environment)) != 0:
                    raise AssertionError(('setup', action, err.getvalue()))

    def prepare(self):
        """What the website has before the practice payments (arranged as the owner, as the SQL fixtures do): each
        person's hours and Google calendar connected, the booking switch on and the worker's release recorded."""
        from appointment_system.google_oauth import RESOURCE_SCOPES
        from appointment_system.runtime import contained_release
        week = [{'weekday': day, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 10, 'extra_starts': []}
                for day in range(7)]
        hidden = {'whatsapp': {'shown': False, 'value': None}, 'phone': {'shown': True, 'value': '+919876543210'},
                  'email': {'shown': False, 'value': None}, 'map': {'shown': False, 'kind': None, 'label': None, 'url': None}}
        for who in ('asha', 'bina', 'cara'):
            self.owner('INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) VALUES(%s,%s) '
                       'ON CONFLICT DO NOTHING', (who, 'test'))
            self.owner('UPDATE appointment_system.provider_profiles SET hours=%s::jsonb,contact_hours=%s::jsonb,'
                       'contact=%s::jsonb,answering_phone=true WHERE provider_id=%s',
                       (json.dumps(week), json.dumps(week), json.dumps(hidden), who))
            grant, address = str(uuid4()), who + '@example.test'
            self.owner('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,'
                       "resources,scopes,encrypted_grant,grant_format) VALUES(%s,%s,%s,%s,%s,ARRAY[%s],%s::jsonb,%s,'v2')",
                       (grant, 'doctor-' + who, address, 'synthetic-' + who, GOOGLE_CLIENT, 'calendar_' + who,
                        json.dumps(sorted(RESOURCE_SCOPES['calendar'])), 'synthetic-encrypted' * 20))
            self.owner('INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,'
                       'grant_id) VALUES(%s,%s,%s,ARRAY[%s],%s)', ('calendar_' + who, address, GOOGLE_CLIENT,
                                                                   GOOGLE_CLIENT, grant))
        _, digest = contained_release()
        self.owner('SELECT appointment_system.configure_worker_release(%s)', (digest,))
        self.owner('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true')
        self.owner('SELECT appointment_system.refresh_public_read()')

    def leaks(self):
        """How often a secret (a key secret or a webhook secret) or, in the team's command output, a whole key id
        appears where it must not: the team's output shows only ids, last four characters and outcomes."""
        hidden = [*self.key_secrets.values(), *self.practice_hooks.values(), *self.live_hooks.values()]
        record = json.dumps(self.steps, default=str)
        team = ''.join(self.outputs)
        return {'record': sum(value in record for value in hidden),
                'team': sum(value in team for value in [*hidden, *self.key_secrets])}

    def worker(self, request):
        """The pretend worker's signed read of the booking switch (`projection.ProjectionReader`'s answer)."""
        import httpx
        import time
        from appointment_system.projection import signature
        from appointment_system.serialization import canonical
        state = self.owner("SELECT jsonb_build_object('enabled',enabled,'restore_generation',restore_generation::text,"
                           "'generation_sequence',generation_sequence::text,'revision',revision::text,"
                           "'activation_epoch',activation_epoch::text) FROM appointment_system.control_product_state")
        snapshot = dict(state, version=1, installation_id=self.facts['installation_id'], project=self.facts['project_id'],
                        environment='production', origin=ORIGIN)
        now = int(time.time() * 1000)
        value = dict(version=1, installation_id=self.facts['installation_id'], project=self.facts['project_id'],
                     environment='production', purpose='read', operation_id=None, issued_at_ms=now,
                     published_at_ms=now - 1000, snapshot=snapshot,
                     snapshot_hash=hashlib.sha256(canonical(snapshot)).hexdigest(), reconcile_pending=False,
                     nonce=request.headers['x-booking-state-nonce'])
        return httpx.Response(200, json=value | {'signature': signature(self.read_key, 'read', value)})

    # --- the run ---

    def run(self):
        practice_values = ((ASHA, 'test'), (WEBSITE, 'test'), (CARA, 'test'))
        practice = self.environment(practice_values, 'test')
        self.install_database(practice)
        self.prepare()

        # Practice: every account connected in test mode, one practice payment end to end.
        client, settings = self.deploy(practice)
        connected = [self.team(practice, 'connect', '--provider', 'asha', '--version', 'p1'),
                     self.team(practice, 'connect', '--website', '--version', 'p1'),
                     self.team(practice, 'connect', '--provider', 'cara', '--version', 'p1')]
        payment = self.pay(client, settings, practice, ASHA, 'asha-first', payment='online', hook=self.practice_hooks['asha'],
                           before_lane=lambda: self.refused_while_practice_is_open(practice))
        self.steps['practice'] = {'connected': connected, 'payment': payment, 'step_0_before': payment.pop('step_0'),
                                  'refused': payment.pop('refused'), 'step_0_after': self.step_0(),
                                  'ready_after': self.team(practice, 'ready-for-live')}
        practice_requests = len(self.pretend.log)

        # Step 1: one redeploy with the real records, fresh live secrets and `live` (Cara's real keys are not ready).
        live = self.environment(((ASHA, 'live'), (WEBSITE, 'live'), (CARA, 'test')), 'live')
        from appointment_system.payment_configuration import host_payments
        client, settings = self.deploy(live)
        routes = self.routes('asha')
        response, _, _ = self.checkout(client, settings, 'asha-first', payment='online')
        self.steps['switch'] = {
            'evidence': host_payments(live).evidence,
            'before_connect': {'routes_at_redeploy': routes,
                               'checkout': [response.status_code, response.json().get('code')],
                               'problem': self.owner("SELECT problem FROM appointment_system.provider_payment_accounts "
                                                     "WHERE provider_id='asha' AND state='active'"),
                               'routes': self.routes('asha'), 'bookable': self.bookable(client, 'asha-first')}}

        # Step 2: connect each real record (her practice row retires); retire whoever is not ready.
        self.steps['connect'] = {
            'asha': self.team(live, 'connect', '--provider', 'asha', '--version', 'l1'),
            'website': self.team(live, 'connect', '--website', '--version', 'l1'),
            'cara': {'check': self.team(live, 'check', '--provider', 'cara'),
                     'retire': self.team(live, 'retire', '--provider', 'cara'),
                     'waiting': self.team(live, 'waiting', '--provider', 'cara', '--merchant', 'acc_' + CARA[1])},
            'state': {'asha': self.team(live, 'state', '--provider', 'asha')['accounts'],
                      'website': self.team(live, 'state', '--website')['accounts']}}

        # Step 3: check every holder.
        self.steps['check'] = {'asha': self.team(live, 'check', '--provider', 'asha'),
                               'website': self.team(live, 'check', '--website'),
                               'cara': self.team(live, 'check', '--provider', 'cara')}

        # Step 4: booking opens; a live payment for each account completes.
        self.steps['opening'] = {
            'routes': {who: self.routes(who) for who in ('asha', 'bina', 'cara')},
            'bookable': {who: self.bookable(client, who + '-first') for who in ('asha', 'bina', 'cara')},
            'payments': {'asha': self.pay(client, settings, live, ASHA, 'asha-first', payment='online',
                                          hook=self.live_hooks['asha']),
                         'bina': self.pay(client, settings, live, WEBSITE, 'bina-first', hook=self.live_hooks['*'])}}
        for payment in self.steps['opening']['payments'].values():
            payment.pop('step_0')
        self.steps['opening']['practice_keys_after_switch'] = sorted(
            {key for _, _, _, key in self.pretend.log[practice_requests:] if key and key.startswith('rzp_test_')})

        # Old practice notices (signed with the practice secrets) after the switch.
        paid = next(iter(self.pretend.payments.values()))
        self.steps['old_notices'] = {'asha': self.notice(client, ASHA, self.practice_hooks['asha'], paid),
                                     'website': self.notice(client, WEBSITE, self.practice_hooks['*'], paid)}

        # A deployment whose mode is missing or malformed accepts no key at all: the team's connect is refused, the
        # visitor's checkout cannot start and marks the account, the check finds it missing; the live deployment's
        # check then reopens it (runbook, "If something goes wrong": keys missing).
        undeclared = {}
        for case, mode in (('missing', None), ('malformed', 'LIVE')):
            environment = self.environment(((ASHA, 'live'), (WEBSITE, 'live')), mode)
            client, settings = self.deploy(environment)
            response, _, _ = self.checkout(client, settings, 'bina-first')
            undeclared[case] = {'evidence': host_payments(environment).evidence['payment_mode'],
                                'connect': self.team(environment, 'connect', '--provider', 'asha', '--version', 'l1'),
                                'checkout': [response.status_code, response.json().get('code')],
                                'check': self.team(environment, 'check', '--website'),
                                'bookable': self.bookable(client, 'bina-first'),
                                'restored': self.team(live, 'check', '--website')}
        self.steps['undeclared'] = undeclared


def child(arguments):
    project, socket_folder, *blocked = arguments
    project = Path(project)
    package = project / 'appointment-system'
    sys.path[:0] = [str(package), str(package / 'engine')]
    guard = Guard(blocked)
    sys.addaudithook(guard)
    import httpx
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from unittest import mock
    from appointment_system.configuration import configure
    from appointment_system.serialization import decode
    configure(decode((project / 'appointment-settings/project.json').read_bytes()),
              decode((project / 'appointment-settings/business-settings.json').read_bytes()))
    connect = psycopg.connect
    run = Child(project, socket_folder, connect)

    def local(conninfo='', **options):
        """Only the declared database, over the owned socket (TLS settings have no meaning on a local socket)."""
        config = dict(conninfo_to_dict(conninfo) if conninfo else {}, **options)
        if config.get('host') != 'localhost' or config.get('dbname') != DATABASE or str(config.get('port', 5432)) != '5432':
            guard.refuse('psycopg.connect', config.get('host'))
        for name in ('host', 'port', 'password', 'sslmode', 'sslrootcert', 'channel_binding', 'tcp_user_timeout',
                     'keepalives_idle', 'keepalives_interval', 'keepalives_count'):
            config.pop(name, None)
        return connect(host=socket_folder, **config)

    from appointment_system.razorpay import Razorpay
    from appointment_system.projection import ProjectionReader
    razorpay_init, reader_init = Razorpay.__init__, ProjectionReader.__init__

    def adapter(self, credentials, *, transport=None):
        razorpay_init(self, credentials, transport=transport or httpx.MockTransport(run.pretend))

    def reader(self, read_key, origin, transport=None, clock=None):
        reader_init(self, read_key, origin, transport or httpx.MockTransport(run.worker), clock)

    with mock.patch.object(psycopg, 'connect', local), mock.patch.object(Razorpay, '__init__', adapter), \
            mock.patch.object(ProjectionReader, '__init__', reader):
        try:
            run.run()
        except BaseException:
            # What was seen before the failure, for the parent's message (ids and outcomes only, never a key).
            print(json.dumps({'steps': run.steps, 'guard': guard.seen}, default=str)[-4000:], file=sys.stderr)
            raise
    from appointment_system.runtime import contained_release
    root, digest = contained_release()
    release = json.loads((root / 'release.json').read_text())['release']
    inside = all(Path(module.__file__).absolute().is_relative_to(package) for name, module in list(sys.modules.items())
                 if name.split('.')[0] in ('appointment_system', 'tools', 'tests') and getattr(module, '__file__', None))
    print(json.dumps({'copy': {'release_digest': digest, 'release': release, 'modules_inside_copy': inside,
                               'environment': run.facts['environment']},
                      'guard': guard.seen, 'leaks': run.leaks(),
                      'pretend': {'requests': len(run.pretend.log), 'hosts': sorted({host for host, *_ in run.pretend.log})},
                      'steps': run.steps}, default=str))


if __name__ == '__main__' and sys.argv[1:2] == [CHILD_FLAG]:
    child(sys.argv[2:])
