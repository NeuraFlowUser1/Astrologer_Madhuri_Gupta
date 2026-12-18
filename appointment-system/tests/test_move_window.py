"""The 1.x website during the move window, and its old rows after the move (chunk 03 plan section 8.4; lane V).

A 1.x website keeps running its 1.x deployment until 2.0 is deployed over it (`docs/move-from-1x.md`, "After the
move"), so for those minutes its pages call a database the move has migrated to 073. On a database the 1.x release's
own tools made and filled (the move proof's harness, `tests/test_move_from_1x.py`, whose set-up this module reuses),
the 1.x package's own public routes run, in that release's folder with its own code, three times: before the move (the
1.x database), in the window (after step 5: migrated, the 1.x document still saved) and after the move (format 3
saved, 2.0 not yet deployed). Each time they run as the 1.x page sees booking off (the state the move publishes), with
the published state lagging (the page thinks booking is on, the database has it off) and with booking on. Each answer
is recorded (`MOVE_WINDOW_RECORD`, if set, names a folder for the record chunk 10 orders the deploy from) and compared
with the answer before the move:

- with booking off, published or not, every answer is the one the 1.x database gave, except the contact message's
  check, which 072 refuses until the conversion (review C1): the only route a visitor can notice in the window;
- a receipt, the booking lookup and a receipt copy of an old booking answer as before in every phase (the permanent
  readers, plan section 8.2 item 2), and so does every old booking's receipt as the web login reads it (all of them);
- with booking on, what a 1.x page would meet is recorded: why booking must stay off until 2.0 is deployed.

Runs only when asked, as the move proof does (`BOOKING_MOVE_PROOF_TARGET` names `abs-implementation-pg16` or `-pg18`,
the older releases beside this one, `BOOKING_AGE_BINARY`). All invented.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest

from . import test_move_from_1x as harness

# Runs inside the older release's folder with its own code. `seed` makes four confirmed bookings whose receipts the
# routes can open (that release's own store reserves them; the installation's payment state is put back after);
# `observe` runs the public routes in the three booking states and prints the answers.
WINDOW = r'''
import json,os,sys
from datetime import date,timedelta
from uuid import uuid4
import tests  # that release's own start-up: its installation profile, before any engine module reads it
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.receipt_view import timestamp
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import fingerprint
from appointment_system.settings import BusinessSettings
import psycopg
from appointment_system.connection import StorageUnavailable
from appointment_system.service_control import ControlError
from appointment_system.storage import Store
from tools.checks.sql_target import SQLTarget,literal
from tests.test_application import Reader,environment
from tests.test_contact_protection import keys as contact_keys
from tests.test_mail_contracts import document as mail_document
from appointment_system.email_configuration import connection as mail_connection
mode,known_path=sys.argv[1],sys.argv[2]
db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);db.check_owned()
for role,purpose in (('appointment_system_web','web'),('abs_worker','worker')):
    db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')


class SocketStore(Store):
    """That release's own `Store._call` (its timeouts, its caller check, its mapping of the database's refusals to the
    routes' answers) over the target's own socket instead of its TLS address; the test bridge (`tests/sql_store.py`)
    would raise every refusal as a failed assertion instead."""
    def __init__(self,role,purpose):
        self.role,self._purpose=role,purpose

    def _call(self,statement,parameters=(),*,diagnostic=False,job_authority=None):
        if job_authority is not None:raise AssertionError('No job authority is used here.')
        try:
            with psycopg.connect(host=os.environ['MOVE_WINDOW_SOCKET'],dbname='postgres',user=self.role,prepare_threshold=None,connect_timeout=3) as connection:
                connection.execute("SET LOCAL statement_timeout = '5s'");connection.execute("SET LOCAL lock_timeout = '2s'")
                facts=installation()
                matched=connection.execute('SELECT appointment_system.validate_caller(%s,%s,%s,%s)',
                     (facts['installation_id'],facts['environment'],self._purpose,1)).fetchone()[0]
                if matched is not True:raise StorageUnavailable('This database does not match the declared installation and purpose.')
                return connection.execute(statement,parameters).fetchone()[0]
        except psycopg.Error as error:
            if error.sqlstate in ('P0444','P0409'):
                raise ControlError('booking_disabled' if error.sqlstate=='P0444' else 'booking_activation_changed',
                                   404 if error.sqlstate=='P0444' else 409) from None
            raise StorageUnavailable('Booking storage is temporarily unavailable.') from None


class Published(Reader):
    """The published booking state as the 1.x website reads it, with the database's own activation (the fixed one of
    that release's tests would make every lookup answer `booking_activation_changed`)."""
    async def read(self):
        self.calls+=1
        return {'enabled':self.enabled,'activation_epoch':db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')}


settings=booking_settings(environment());contact=contact_keys();origin=installation()['origin']
public=SocketStore('appointment_system_web','web');worker=SocketStore('abs_worker','worker')
NAME,PHONE,EMAIL='Window Customer','+919812345678','window.customer@example.com'
# The bookings whose copies are asked for carry another name, so the lookup's answer never shows a copy's state.
COPY_NAME,COPY_PHONE='Copy Customer','+919812345679'

def booking_state(on):
    db.sql('UPDATE appointment_system.control_product_state SET enabled='+on+',requested_enabled='+on+';')

def seed():
    spec=db.value('SELECT appointment_system.current_business();');service=spec['services'][0]
    saved_version=db.scalar('SELECT policy_version FROM appointment_system.intake_settings WHERE singleton;')
    # As the move proof's seed does: the bookings are made with the booking email code off, then the saved document
    # is put back.
    plain=json.loads(json.dumps(spec));plain['booking_verification']={'email':False,'sms':False}
    plain['required_contacts']=[c for c in plain['required_contacts'] if c!='email']
    plain=BusinessSettings.parse(plain).document;version=fingerprint(plain)
    db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('+literal(version)+','+literal(plain)+
           '::jsonb) ON CONFLICT DO NOTHING;UPDATE appointment_system.intake_settings SET policy_version='+literal(version)+';')
    saved=db.value("SELECT jsonb_build_object('open',public_open,'mode',payment_mode) FROM appointment_system.intake_settings WHERE singleton;")
    # A live website's mail connection (as that release's own receipt copy tests set it), so a copy can be asked for.
    declared=mail_connection(json.dumps(mail_document()))
    db.scalar('SELECT appointment_system.configure_mail_connection('+literal({'account_id':declared.account_id,
              'active_key_id':declared.active_key_id,'retained_keys':list(declared.keys),
              'legacy_identities':mail_document()['legacy_identities']})+'::jsonb,20,600);')
    booking_state('true')
    db.sql("UPDATE appointment_system.intake_settings SET public_open=true,payment_mode='live';"
           'UPDATE appointment_system.contact_intake SET public_open=true;')
    starts=[]
    for n in range(3,60):  # the first four days with a free start within each shape's own horizon
        day=db.value('SELECT appointment_system.available_times('+literal(service['id'])+',(clock_timestamp() AT TIME ZONE '
                     "'Asia/Kolkata')::date+"+str(n)+',1);',role='appointment_system_web')
        if day.get('slots'):starts.append(day['slots'][0]['starts_at'])
        if len(starts)==4:break
    account={'merchant_id':'SyntheticMerchant','mode':'live','credential_version':'fixture'}
    known=[]
    for n,start in enumerate(starts):
        context,request,credential=str(uuid4()),str(uuid4()),settings.receipt_key.issue()
        public.create_context(context,uuid4().hex*2)
        draft={'request_id':request,'full_name':NAME if n==0 else COPY_NAME,'email':EMAIL,'phone':PHONE if n==0 else COPY_PHONE,'service_id':service['id'],
               'quote_version':version,'starts_at':start,'questions':1,'birth_date':None,'birth_time':'','birth_place':'','notes':''}
        if spec['version']==2:draft['payment_method']='at_clinic'
        reserved=public.reserve(context,draft,credential,settings.receipt_key,account)
        assert reserved['code']=='reserved',reserved
        if spec['version']==1:
            booking=reserved['booking_id'];order='order_w%d'%n
            assert db.scalar('SELECT appointment_system.start_order_creation('+literal(context)+','+literal(booking)+');',role='appointment_system_web')=='t'
            assert db.scalar('SELECT appointment_system.record_order_creation('+literal(context)+','+literal(booking)+
                ",'SyntheticMerchant','live','fixture',"+literal(order)+');',role='appointment_system_web')=='ready'
            assert db.scalar('SELECT appointment_system.observe_payment('+literal(context)+','+literal(booking)+
                ",'SyntheticMerchant','live','fixture',"+literal('pay_w%d'%n)+','+literal(order)+','+literal(('%x'%(10+n))*64)+
                ",'captured',"+str(service['pricing']['amount_paise'])+",'INR',0,true);",role='appointment_system_web')=='confirmed'
        known.append({'request_id':request,'receipt':credential})
    assert len(known)==4,starts
    db.sql('UPDATE appointment_system.intake_settings SET public_open='+literal(saved['open'])+',payment_mode='+literal(saved['mode'])+
           ',policy_version='+literal(saved_version)+';')
    booking_state('false')
    open(known_path,'w').write(json.dumps({'bookings':known,'service':service['id'],'day':starts[0][:10]}))

def answer(response):
    try:body=response.json()
    except ValueError:body=response.text
    return [response.status_code,body]

def observe(copy):
    known=json.loads(open(known_path).read());first,copied=known['bookings'][0],known['bookings'][copy]
    saved=db.value("SELECT jsonb_build_object('enabled',enabled,'requested',requested_enabled) FROM appointment_system.control_product_state;")
    out,references={},{}
    for state in ('off','lag','on'):
        db.sql('TRUNCATE appointment_system.request_limits;');booking_state('true' if state=='on' else 'false')
        # As served: an unexpected error is the application's own 500 answer, not a raised exception.
        client=TestClient(create_application(public,settings,verified_client_address=lambda request:'127.0.0.1',
            projection_reader=Published(state!='off'),worker_store=worker,contact_secrets=contact,contact_delivery_ready=True,
            # A website whose email sending is set up (a receipt copy is offered); nothing is sent here, the copy only
            # queues its job.
            email_sender=object()),base_url=origin,raise_server_exceptions=False)
        headers={'Origin':origin};found={}
        found['policy']=answer(client.get('/api/booking-policy'))
        found['availability']=answer(client.get('/api/availability',params={'service_id':known['service'],'day':known['day'],'questions':1}))
        found['checkout_context']=answer(client.post('/api/checkout-context',json={},headers=headers))
        found['receipt']=answer(client.post('/api/checkout/status',json={'request_id':first['request_id']},
                                            headers=dict(headers,**{'x-booking-receipt':first['receipt']})))
        found['lookup']=answer(client.post('/api/booking/details',json={'full_name':NAME,'phone':PHONE},headers=headers))
        found['receipt_copy']=answer(client.post('/api/checkout/email-details',json={'request_id':copied['request_id'],
            'operation_id':'00000000-0000-4000-8000-%012d'%copy,'expected_revision':1,'email':None},headers=dict(headers,**{'x-booking-receipt':copied['receipt']})))
        found['contact_policy']=answer(client.get('/api/contact/policy'))
        reference,credential=str(uuid4()),contact.receipt_keys.issue()
        contact_headers=dict(headers,**{'x-enquiry-receipt':credential})
        started=client.post('/api/contact/start',headers=contact_headers,json={'request_id':reference,'name':'Window Customer',
            'email':EMAIL,'phone':'','subject':'Synthetic enquiry','message':'A synthetic enquiry during the move window.'})
        found['contact_start']=answer(started)
        if started.status_code==200:
            job=worker.claim_enquiry_delivery('email')
            code=contact.open_code(job['code_ciphertext'],reference,EMAIL,job['generation'],timestamp(job['code_expires_at']),format=job['code_format'])
            found['contact_verify']=answer(client.post('/api/contact/verify',headers=contact_headers,
                                                       json={'request_id':reference,'generation':1,'code':code}))
        client.close();out[state]=found;references[state]=reference
    db.sql('UPDATE appointment_system.control_product_state SET enabled='+literal(saved['enabled'])+',requested_enabled='+
           literal(saved['requested'])+';')
    print(json.dumps({'answers':out,'contact_references':references},sort_keys=True))

seed() if mode=='seed' else observe(int(mode))
'''
PHASES = ('before', 'window', 'after')
STATES = ('off', 'lag', 'on')


def receipts(copied):
    """Every old booking's receipt facts as the 1.x page's login reads them (the permanent reader), by request; the
    bookings whose copies the routes ask for are left out (their copy state changes on purpose)."""
    requests = harness.value("SELECT coalesce(jsonb_agg(request_id ORDER BY request_id),'[]') FROM appointment_system.bookings;")
    listed = ','.join("'" + r + "'" for r in requests if r not in copied)
    return harness.value("SELECT jsonb_object_agg(r,appointment_system.api_receipt_snapshot(r)->'booking') FROM "
                         'unnest(ARRAY[' + listed + ']::uuid[]) r;', role='appointment_system_web')
TIME = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)$')


def answer(statement, role):
    """`statement`'s answer as `role`, or the database's refusal (its first error line)."""
    try:
        return {'answer': harness.value(statement, role=role)}
    except AssertionError as refused:
        return {'refused': re.search(r'ERROR:\s+(.*)', str(refused)).group(1).strip()}


def operation(copy):
    """The receipt copy's operation for the booking `copy` (the window script's own choice, one per copied booking)."""
    return '00000000-0000-4000-8000-%012d' % copy


def plain(value, labels):
    """`value` with the run's own identifiers named by their part (`labels`) and each instant written `<time>`."""
    if isinstance(value, dict):
        return {labels.get(k, k): plain(v, labels) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v, labels) for v in value]
    if isinstance(value, str):
        return labels.get(value, '<time>' if TIME.match(value) else value)
    return value


class Window:
    """The move proof's set-up (`test_move_from_1x.Move`, borrowed, not inherited: its own tests run in its module),
    with the 1.x routes run before the move, after step 5 and after the move."""
    release = name = None
    setUpClass = harness.Move.__dict__['setUpClass']
    prepare = harness.Move.__dict__['prepare']
    age_keys = harness.Move.__dict__['age_keys']

    @classmethod
    def wiring(cls):
        """The proof's wiring, its owner connection timing each migration the move's step 5 applies (plan 8.3 item 4:
        chunk 10's times; `migrate.apply` itself holds every statement to 30 seconds and every lock to 2)."""
        from contextlib import contextmanager
        from appointment_system.migrate import migration_sources
        from tools.install.move import Wiring
        made = harness.Move.__dict__['wiring'].__func__(cls)
        files = {text: name for name, text, _ in migration_sources()}

        class Timed:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *arguments, **options):
                started = time.monotonic()
                try:
                    return self.connection.execute(statement, *arguments, **options)
                finally:
                    if statement in files:
                        cls.times[files[statement]] = round(time.monotonic() - started, 3)

        @contextmanager
        def owner():
            with made.owner() as connection:
                yield Timed(connection)
        return Wiring(owner, made.maintenance, made.backup)

    @classmethod
    def older_run(cls, *arguments):
        done = subprocess.run([sys.executable, '-W', 'ignore', '-c', WINDOW, *arguments], cwd=cls.older, text=True,
                              env=harness.clean_environment(BOOKING_SQL_TEST_TARGET=harness.TARGET, MOVE_WINDOW_SOCKET=harness.socket()),
                              capture_output=True, timeout=900)
        if done.returncode:
            raise AssertionError(cls.release + ' window ' + arguments[0] + ': ' + done.stderr[-3000:])
        return done.stdout

    @classmethod
    def entries_of_2_0(cls):
        """What 2.0's own logins meet between step 5 and step 6 (plan 8.4's second item): the plug's format (the company
        login the move proof provisions after the move, here first), and a visitor's policy and free times with booking
        off (the move's state) and, for the version gate itself, on (put back after)."""
        from tools.checks.sql_target import literal
        harness.psql("SELECT appointment_system.provision_login('abs_company','company');")
        web = 'appointment_system_web'
        statements = {'policy': 'SELECT appointment_system.public_policy();',
                      'times': 'SELECT appointment_system.available_times(' + literal(cls.known['service']) + ',' +
                               literal(cls.known['day']) + '::date,1);'}
        found = {'plug_format': harness.value('SELECT appointment_system.plug_hello_facts();', role='abs_company')['format']}
        state = harness.value("SELECT jsonb_build_array(enabled,requested_enabled) FROM appointment_system.control_product_state;")
        for on in (False, True):
            harness.psql('UPDATE appointment_system.control_product_state SET enabled=' + str(on).lower() +
                         ',requested_enabled=' + str(on).lower() + ';')
            found['on' if on else 'off'] = {name: answer(statement, web) for name, statement in statements.items()}
        harness.psql('UPDATE appointment_system.control_product_state SET enabled=' + str(state[0]).lower() +
                     ',requested_enabled=' + str(state[1]).lower() + ';')
        return found

    @classmethod
    def run_move(cls):
        from tools.install.move import STEPS, move
        cls.known_path = cls.folder / 'known.json'
        cls.older_run('seed', str(cls.known_path))
        cls.known = json.loads(cls.known_path.read_text())
        cls.answers, cls.contacts, cls.receipts, cls.times = {}, {}, {}, {}

        def observe(phase, copy):
            seen = json.loads(cls.older_run(str(copy), str(cls.known_path)))
            cls.answers[phase], cls.contacts[phase] = seen['answers'], seen['contact_references']
            cls.receipts[phase] = receipts([b['request_id'] for b in cls.known['bookings'][1:]])
        observe('before', 1)
        journals = []
        for stop in ('migrated', None):
            journal = move(cls.project, expected_root=cls.project, source=cls.source, operator=cls.operator,
                           facts=cls.operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                           wiring=cls.wiring(), environment={'BOOKING_TEAM_EMAIL': harness.TEAM}, stop_after=stop)
            journals.append(sorted(journal['steps']))
            if stop:
                cls.window_version = harness.value("SELECT appointment_system.current_business()->'version';")
                cls.window_migrations = harness.value('SELECT count(*) FROM appointment_system.schema_migrations;')
                cls.window_2_0 = cls.entries_of_2_0()
                observe('window', 2)
        observe('after', 3)
        record = os.environ.get('MOVE_WINDOW_RECORD')
        if record:
            Path(record).mkdir(parents=True, exist_ok=True)
            (Path(record) / (cls.name + '.json')).write_text(json.dumps({'release': cls.release, 'answers': cls.answers,
                                                                        'migration_seconds': cls.times, 'window_2_0': cls.window_2_0,
                                                                        'receipts': cls.receipts},
                                                                        indent=1, sort_keys=True) + '\n')
        return journals

    def labels(self):
        named = {}
        for n, booking in enumerate(self.known['bookings']):
            named[booking['request_id']] = 'booking-%d' % n
        return named

    def phase(self, phase, state):
        return plain(self.answers[phase][state], dict(self.labels(), **{self.contacts[phase][state]: 'contact-message'}))

    def test_the_window_is_after_step_5_with_the_1x_document_still_saved(self):
        self.assertEqual(self.journals[0], sorted(('checked', 'backed_up', 'swapped', 'settings_written', 'migrated')))
        self.assertIn(self.window_version, (1, 2))
        self.assertEqual(self.window_migrations,
                         len(list((self.source / 'engine/appointment_system/migrations').glob('[0-9]*.sql'))))

    def test_between_step_5_and_6_2_0_s_entries_refuse_and_the_plug_names_the_old_format(self):
        # Plan 8.1 and 8.4: `plug.hello` still names the format (the room answers `settings_format_old`); a visitor meets
        # booking's own refusal while it is off (the move's state), and the version gate (072) once it is on.
        found = self.window_2_0
        self.assertEqual(found['plug_format'], self.window_version)
        for name in ('policy', 'times'):
            self.assertEqual(found['off'][name], {'refused': 'booking disabled'}, name)
        self.assertEqual(found['on']['policy'], {'refused': 'settings version not supported here'})
        self.assertEqual(found['on']['times']['answer']['code'], 'service_unavailable')

    def test_step_5_applied_every_2_0_migration_in_its_one_transaction_within_the_limits(self):
        first = '038' if self.release.startswith('1.0') else '041'
        self.assertEqual(min(self.times)[:3], first)
        for name in ('069_read_limit_and_move_numbers.sql', '070_staff_own.sql', '071_frozen_rules.sql',
                     '072_format_3_only.sql', '073_retire_versions_1_2.sql'):
            self.assertLess(self.times[name], 30, name)

    def test_with_booking_off_the_1x_page_meets_what_it_met_before_except_the_contact_message(self):
        # The only differences a visitor can meet while booking is off (published or not). In the window the contact
        # message's check: 072 refuses it until step 6 saves format 3 (review C1); the 1.x route answers 503 and keeps
        # the code. After step 6 the message's start: format 3 refuses the 1.x email-code contact entries (041's
        # `refuse_format_3_enquiry`), until 2.0 is deployed over the 1.x website (chunk 10's runbook).
        changed = {'window': {'contact_verify': 503}, 'after': {'contact_start': 503}}
        for phase in ('window', 'after'):
            for state in ('off', 'lag'):
                before, now = self.phase('before', state), self.phase(phase, state)
                with self.subTest(phase=phase, state=state):
                    self.assertEqual(before['contact_verify'][0], 200, before['contact_verify'])
                    for route, status in changed[phase].items():
                        self.assertEqual(now[route][0], status, now[route])
                    if phase == 'after':
                        self.assertNotIn('contact_verify', now)
                    for route in sorted(set(before) - {'contact_start', 'contact_verify'}):
                        self.assertEqual(now[route], before[route], route)
                    if phase == 'window':
                        self.assertEqual(now['contact_start'], before['contact_start'])

    def test_an_old_booking_s_receipt_lookup_and_copy_answer_as_before_in_every_phase(self):
        for phase in ('window', 'after'):
            for state in STATES:
                before, now = self.phase('before', state), self.phase(phase, state)
                with self.subTest(phase=phase, state=state):
                    self.assertEqual(now['receipt'], before['receipt'])
                    self.assertEqual(now['lookup'], before['lookup'])
                    copy_before, copy_now = before['receipt_copy'], now['receipt_copy']
                    if state == 'on':
                        self.assertEqual(copy_before[0], 200, copy_before)
                        # Each phase copies its own booking (a copy has its own cooldown): the same answer for it.
                        copied = PHASES.index(phase) + 1
                        self.assertEqual(plain(copy_now, {'booking-%d' % copied: 'booking-1',
                                                          operation(copied): operation(1)}), copy_before)
                    else:
                        self.assertEqual(copy_now, copy_before)

    def test_every_old_booking_s_receipt_reads_byte_identical_after_the_move(self):
        # The seed's bookings (upcoming, cancelled, past, a payment review case for the one-provider shape) and this
        # module's first.
        self.assertGreaterEqual(len(self.receipts['before']), 5)
        for phase in ('window', 'after'):
            self.assertEqual(self.receipts[phase], self.receipts['before'], phase)

    def test_with_booking_on_the_1x_page_is_refused_until_2_0_is_deployed(self):
        window = self.phase('window', 'on')
        self.assertEqual(window['policy'][0], 503, window['policy'])
        self.assertEqual(window['contact_verify'][0], 503, window['contact_verify'])
        for route in ('availability', 'checkout_context'):
            self.assertNotEqual(window[route], self.phase('before', 'on')[route], route)


@unittest.skipUnless(harness.TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and harness.AGE
                     and (harness.RELEASE.parent / '1.0.1-rc.5').is_dir(), 'A named older-release proof target, the '
                     'older release beside this one and BOOKING_AGE_BINARY are required.')
class WindowFrom101rc5(Window, unittest.TestCase):
    release, name = '1.0.1-rc.5', 'one-provider-meet-six'


@unittest.skipUnless(harness.TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and harness.AGE
                     and (harness.RELEASE.parent / '1.2.0-rc.4').is_dir(), 'A named older-release proof target, the '
                     'older release beside this one and BOOKING_AGE_BINARY are required.')
class WindowFrom120rc4(Window, unittest.TestCase):
    release, name = '1.2.0-rc.4', 'clinic'


if __name__ == '__main__':
    unittest.main()
