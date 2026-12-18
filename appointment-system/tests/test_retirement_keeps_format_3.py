"""Versions 1 and 2 leave the engine, and a format 3 website's answers stay exactly as they were (chunk 03 plan section
20; lane V).

A database is made with the migrations before chunk 03 (to 068) and filled as a format 3 website with one provider
is: her payment account, her calendar connected for Google Meet, her profile, and three bookings on three days. Its
answers are recorded: the public read, the booking policy, the free times of twelve days for one and two questions,
the fourteen-day range, the booking promise, the staff answer of each booking in the owner's scope and in her own,
each booking's receipt, and a checkout made and rolled back. Then 069 onward is applied by the target tool's own
`migrate` (each file in its own transaction) and every answer is recorded again. They are equal, except the rolled-back
checkout's own new booking id and the time its context was made, and the staff answer's two decided changes named
below (`PROVIDER_RECEIPT_LEFT_OUT`, `DETAIL_ADDED`).

Runs only when asked, as the move proof does (`BOOKING_MOVE_PROOF_TARGET` names `abs-implementation-pg16` or `-pg18`):
the target is made for this module and removed after it. All invented.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from tools.checks.sql_target import SQLTarget, command, delegated_proof

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / 'engine' / 'appointment_system' / 'migrations'
TARGET = os.environ.get('BOOKING_MOVE_PROOF_TARGET')
FIRST_OF_CHUNK_03 = '069'
# The staff answer's decided changes after 068 (session 07; `E7/removed-tests.md`), the only ones allowed beside the
# checkout's: 070 (chunk 03, security review 03 S-7) leaves the receipt's payment facts out in her own scope, and 081
# (chunk 04 B4, A1, B5; RD-79, RD-81, RD-88) gives a booking's detail the booker, relation, age, guardian and reminder.
PROVIDER_RECEIPT_LEFT_OUT = ('payment_state', 'captured_paise', 'refunded_paise', 'payment_checked_at', 'order_state',
                             'attempted_at', 'provider_order_id', 'resolution', 'resolved_at', 'paid_at', 'payment_reference')
DETAIL_ADDED = ('booker_name', 'relation', 'age_years', 'guardian_agreed', 'reminder')

# Runs in this release's folder against the target: `fill` makes the website and prints what `record` needs; `record`
# prints every answer. The checkout's ids are fixed, so both records send the same request.
SCRIPT = r'''
import json,os,sys,unittest
from datetime import date,timedelta
from tools.checks.sql_target import SQLTarget,literal

WEB='appointment_system_web'


def plain(value):
    if isinstance(value,dict):return {k:plain(v) for k,v in value.items() if k!='server_now'}
    if isinstance(value,list):return [plain(v) for v in value]
    if isinstance(value,str):
        try:parsed=json.loads(value)
        except ValueError:return value
        if isinstance(parsed,(dict,list)):return plain(parsed)
    return value


def fill():
    from tests.sql_settings_v3 import BookingV3Fixture
    class Website(BookingV3Fixture,unittest.TestCase):
        def runTest(self):pass
    Website.setUpClass();website=Website();website.setUp()
    made=[]
    for days in range(2,12):
        slots=website.available(day=website.local_day(days)).get('slots')
        if not slots or len(made)==3:continue
        draft=website.draft(start=slots[0]['starts_at']);answer=website.reserve(draft)
        if answer.get('code')!='reserved':raise SystemExit('not reserved: '+json.dumps(answer))
        made.append({'request':draft['request'],'booking':answer['booking_id']})
    claims=website.db.value("SELECT coalesce(jsonb_agg(id::text ORDER BY starts_at),'[]') FROM appointment_system.slot_claims "
                            "WHERE booking_id IS NOT NULL;")
    print(json.dumps({'day':str(website.day),'bookings':made,'claims':claims}))


def record(state):
    db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);db.check_owned()
    spec=db.value('SELECT appointment_system.current_business();')
    out={'public_read':db.value('SELECT appointment_system.public_read_document();'),
         'policy':db.value('SELECT appointment_system.public_policy();',role=WEB)}
    first=date.fromisoformat(state['day'])-timedelta(days=1)
    for service in spec['services']:
        for days in range(12):
            day=str(first+timedelta(days=days))
            for questions in (1,2):
                out['times %s %s %d'%(service['id'],day,questions)]=db.value('SELECT appointment_system.available_times('+
                    literal(service['id'])+','+literal(day)+'::date,'+str(questions)+');',role=WEB)
        out['range '+service['id']]=db.value('SELECT appointment_system.available_times_range('+literal(service['id'])+','+
                                             literal(str(first))+'::date,14,1);',role=WEB)
        out['promise '+service['id']]=db.value('SELECT appointment_system.booking_promise('+literal(service['provider_id'])+','+
                                               literal(service['id'])+');')
    for scope in ({'kind':'owner','actor':'company:synthetic','provider_id':None},
                  {'kind':'provider','actor':'provider:asha','provider_id':'asha'}):
        for claim in state['claims']:
            out['staff %s %s'%(scope['kind'],claim)]=db.value('SELECT appointment_system.staff_appointment_answer('+
                literal(scope)+'::jsonb,'+literal(claim)+'::uuid);')
    for booking in state['bookings']:
        out['receipt '+booking['request']]=db.value('SELECT appointment_system.api_receipt_snapshot('+
                                                    literal(booking['request'])+'::uuid);',role=WEB)
    service=spec['services'][0]
    free=out['times %s %s 1'%(service['id'],state['day'])].get('slots') or []
    if not free:raise SystemExit('no free start on '+state['day'])
    context,request,receipt='11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222','ab'*32
    promise=db.scalar('SELECT appointment_system.settings_digest(appointment_system.booking_promise('+
                      literal(service['provider_id'])+','+literal(service['id'])+'));')
    payload={'request_id':request,'full_name':'Synthetic Visitor','phone':'+919876543212','service_id':service['id'],
             'starts_at':free[-1]['starts_at'],'questions':1,'birth_date':'1990-04-12','birth_time':'06:30',
             'birth_place':'Synthetic town','notes':'','normalization_version':3,'promise':promise,'booking_for':'self',
             'language':'hi'}
    digest=db.scalar('SELECT appointment_system.settings_digest('+literal(payload)+'::jsonb);')
    ready=db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('provider_id',provider_id,'merchant_id',merchant_id,'mode',mode,"
                   "'credential_version',credential_version) ORDER BY provider_id),'[]') FROM appointment_system.provider_payment_accounts;")
    pair=','.join(literal(x) for x in (context,request,receipt,digest))
    out['checkout']=db.scalar('BEGIN;SELECT appointment_system.api_create_context('+literal(context)+','+literal('cd'*32)+');'
                              'SELECT appointment_system.admit_checkout('+pair+');SELECT appointment_system.reserve_configured_checkout('+
                              pair+','+literal(payload)+'::jsonb,'+literal(ready)+'::jsonb);ROLLBACK;',role=WEB).splitlines()
    print(json.dumps(plain(out),sort_keys=True))


if sys.argv[1]=='fill':fill()
else:record(json.loads(sys.argv[2]))
'''


def settled(db):
    """Waits for the image's own first start to finish (its set-up server stops once before the real one starts, so
    the first answer alone proves nothing), then for the real server's first answer."""
    for _ in range(240):
        logs = command(['logs', db.name])
        if 'init process complete' in logs.stdout + logs.stderr:
            break
        time.sleep(.25)
    else:
        raise AssertionError('The proof target never finished its first start.')
    for _ in range(240):
        if not db.sql('SELECT 1;', check=False).returncode:
            return
        time.sleep(.25)
    raise AssertionError('The proof target never answered.')


def before_chunk_03(db):
    """The migrations before chunk 03, each in its own transaction as the target tool applies them; their count."""
    paths = [path for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')) if path.name < FIRST_OF_CHUNK_03]
    for path in paths:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        db.sql("BEGIN;\n" + path.read_text() + "\nINSERT INTO appointment_system.schema_migrations(version,sha256) VALUES ('" +
               path.name + "','" + digest + "');\nCOMMIT;")
    return len(paths)


def run(*arguments):
    """The script in this release's folder, the target lent to it (`delegated_proof`); the last line it prints, read."""
    environment = dict(os.environ, BOOKING_SQL_TEST_TARGET=TARGET, PYTHONPATH='.' + os.pathsep + 'engine',
                       PYTHONDONTWRITEBYTECODE='1')
    with delegated_proof(TARGET):
        done = subprocess.run([sys.executable, '-W', 'ignore', '-c', SCRIPT, *arguments], cwd=ROOT, env=environment,
                              capture_output=True, text=True, timeout=1200)
    if done.returncode:
        raise AssertionError('The website script failed: ' + (done.stderr or done.stdout)[-2000:])
    return json.loads(done.stdout.strip().splitlines()[-1])


def differences(before, after, path=''):
    """Every place two records differ, as `path: before | after`."""
    if type(before) is not type(after):
        return [path + ': ' + repr(before)[:80] + ' | ' + repr(after)[:80]]
    if isinstance(before, dict):
        found = [path + '/' + key + ': present on one side only' for key in sorted(set(before) ^ set(after))]
        for key in sorted(set(before) & set(after)):
            found += differences(before[key], after[key], path + '/' + key)
        return found
    if isinstance(before, list):
        if len(before) != len(after):
            return [path + ': %d items | %d items' % (len(before), len(after))]
        return [line for index, pair in enumerate(zip(before, after)) for line in differences(*pair, path + '[%d]' % index)]
    return [] if before == after else [path + ': ' + repr(before)[:80] + ' | ' + repr(after)[:80]]


@unittest.skipUnless(TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18'),
                     'A named proof target (BOOKING_MOVE_PROOF_TARGET), made for this module and removed after it.')
class RetirementKeepsFormat3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SQLTarget(TARGET)
        cls.db.start(reset=True, native_socket=True)
        settled(cls.db)
        cls.addClassCleanup(cls.db.stop)
        cls.made_at = before_chunk_03(cls.db)
        cls.made_at_last = cls.db.scalar('SELECT max(version) FROM appointment_system.schema_migrations;')
        state = run('fill')
        cls.state = state
        cls.before = run('record', json.dumps(state))
        started = time.monotonic()
        cls.migrated = cls.db.migrate()
        cls.seconds = time.monotonic() - started
        cls.applied = int(cls.db.scalar('SELECT count(*) FROM appointment_system.schema_migrations;'))
        cls.after = run('record', json.dumps(state))

    def test_the_website_was_made_before_chunk_03_and_every_later_migration_then_applied(self):
        self.assertTrue(self.made_at_last.startswith('068_'), self.made_at_last)
        self.assertEqual(self.applied, self.migrated)
        self.assertGreater(self.migrated, self.made_at)
        self.assertLess(self.seconds, 60)

    def test_the_record_is_a_working_format_3_website(self):
        self.assertEqual(self.before['policy']['settings_version'], 3)
        self.assertEqual(len(self.state['bookings']), 3)
        self.assertEqual(len([key for key in self.before if key.startswith('staff ')]), 6)
        self.assertTrue(all(self.before['receipt ' + booking['request']]['booking'] for booking in self.state['bookings']))
        days = [answer for key, answer in self.before.items() if key.startswith('times ')]
        self.assertEqual(len(days), 24)
        self.assertTrue(any(answer.get('slots') for answer in days))
        self.assertEqual(self.before['checkout'][2]['code'], 'reserved')

    def test_every_answer_is_the_same_after_the_retirement(self):
        # The rolled-back checkout makes its context and booking afresh each time: its own time and new id differ.
        expected = {'/checkout[0]', '/checkout[2]/booking_id'}
        # Session 07 (plan section 4.6): the staff answer's two decided changes after 068, each checked on its side.
        for key in [key for key in self.before if key.startswith('staff ')]:
            for name in DETAIL_ADDED:
                self.assertNotIn(name, self.before[key], key)
                self.assertIn(name, self.after[key], key)
                expected.add('/' + key + '/' + name)
            if key.startswith('staff provider '):
                for name in PROVIDER_RECEIPT_LEFT_OUT:
                    self.assertIn(name, self.before[key]['receipt'], key)
                    self.assertNotIn(name, self.after[key]['receipt'], key)
                    expected.add('/' + key + '/receipt/' + name)
        found = differences(self.before, self.after)
        self.assertEqual({line.split(':')[0] for line in found}, expected, found)
