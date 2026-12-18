"""The upgrade proofs from 1.0.1-rc.5 (chunk 01 plan §18) and 1.2.0-rc.4 (chunk 02 plan §11): a database made by
that release's own tools keeps its rows through 2.0.

A database is made and migrated (001-037, or 001-040) by the older release's own check tool, filled through that
release's own engine functions and test fixtures, then 2.0's own upgrade path (`migrate.apply`) applies the rest, to
the last migration, on it.

- 1.0.1-rc.5: a version 1 document, past, upcoming and cancelled bookings, a payment review case, a contact message, a
  Google resource row and company login attempts with a stored password.
- 1.2.0-rc.4: the same rows made under its own test document, then a version 2 document shaped like the clinic's (two
  doctors, three services, paid online or at the clinic, in person; `tests/fixtures/conversion/clinic.json`) with
  bookings at the clinic for both doctors, a closure of one doctor's time, a Google grant and its calendar.

The proof: every migration applies; the older migrations' checksums are unchanged; the rows of the booking, payment,
message, Google and login-attempt tables are unchanged (count and digest, over the columns they had); the move's
step 1 reads and converts the saved document and its step 6 (the one-way save among it) accepts it; no password
hash remains and no credential row or login attempt is gone; 064's checks held and the `prosrc` check passes over
the upgraded schema (`tests/migration_checks.py`); `plug.hello` answers the document's format (1 or 2) and an
action that needs format 3 answers `settings_format_old`.

It runs only when asked, with `BOOKING_UPGRADE_PROOF_TARGET` naming one of the two containers the older releases' tool
uses (`abs-implementation-pg16` or `abs-implementation-pg18`), and only from the factory's release folder, where the
older releases sit beside this one. The older release's tool makes and owns the container, which the proof removes
afterwards (that tool has no `--stop`); never run it while 2.0's tool holds a container of that name.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

RELEASE = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
TARGET = os.environ.get('BOOKING_UPGRADE_PROOF_TARGET')
# The tables whose rows must come through unchanged (plan §18), by kind.
KEPT_TABLES = ('bookings', 'slot_claims', 'checkout_contexts', 'payment_orders', 'payment_observations',
               'accepted_payments', 'payment_cases', 'delivery_jobs', 'enquiries', 'enquiry_delivery_jobs', 'google_resources',
               'company_login_attempts', 'company_credentials', 'control_company_identities', 'booking_policies')
# 1.2.0-rc.4's grants and closures come through too (both tables exist from 040).
KEPT_LATER = ('google_resource_grants', 'resource_closure_actions')
# The rows 2.0 adds on purpose, left out of the comparison (and checked on their own): 062's two company identities.
ADDED = {'control_company_identities': "subject NOT IN ('plug-team','plug-client')"}

# Runs inside 1.0.1-rc.5's own folder, with its own code and fixtures (argv: nothing; the target in the environment).
SEED = r'''
import unittest
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from appointment_system.company_auth import password_hash
from tools.checks.sql_target import literal
from tests.test_sql_staff import StaffFixture,CLIENT,ORIGIN

class Seed(StaffFixture):
    def confirm(self,start,name):
        """A paid, confirmed booking with its own order and payment (the fixture's own steps, one order id each)."""
        b=self.booking(start=start);self.assertEqual(self.start_order(b),'t')
        self.assertEqual(self.record_order(b,order='order_'+name),'ready')
        self.assertEqual(self.db.scalar("SELECT appointment_system.observe_payment("+literal(b['context'])+","+literal(b['booking'])+
            ",'SyntheticMerchant','live','fixture',"+literal('pay_'+name)+","+literal('order_'+name)+","+
            literal(name.encode().hex().ljust(64,'0')[:64])+",'captured',210000,'INR',0,true);",role='appointment_system_web'),'confirmed')
        b['claim']=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(b['booking'])+';')
        return b

    def test_seed(self):
        db=self.db
        self.confirm(self.starts[0],'upcoming')
        cancelled=self.confirm(self.starts[2],'cancelled')
        done=self.staff.studio_appointment_cancel(self.session,CLIENT,ORIGIN,uuid4(),cancelled['claim'],1,'Synthetic cancellation')
        self.assertEqual(done['code'],'cancelled')
        past=self.confirm(self.starts[4],'past')
        db.sql("UPDATE appointment_system.bookings SET starts_at=starts_at-interval '30 days',ends_at=ends_at-interval '30 days',"
               "created_at=created_at-interval '30 days',hold_expires_at=hold_expires_at-interval '30 days',"
               "original_starts_at=original_starts_at-interval '30 days' WHERE id="+literal(past['booking'])+";"
               "UPDATE appointment_system.slot_claims SET starts_at=starts_at-interval '30 days',ends_at=ends_at-interval '30 days'"
               " WHERE id="+literal(past['claim'])+";")
        review=self.booking(start=self.starts[6]);self.start_order(review);self.record_order(review,order='order_review')
        db.sql("UPDATE appointment_system.control_product_state SET enabled=false;")
        self.assertEqual(db.scalar("SELECT appointment_system.observe_payment("+literal(review['context'])+","+literal(review['booking'])+
            ",'SyntheticMerchant','live','fixture','pay_review','order_review',"+literal('b'*64)+",'captured',210000,'INR',0,true);",
            role='appointment_system_web'),'payment_needs_review')
        db.sql("UPDATE appointment_system.control_product_state SET enabled=true;")
        db.sql("INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,"
               "code_expires_at,resend_after) VALUES ("+literal(str(uuid4()))+","+literal('a'*64)+","+literal('b'*64)+","+
               literal('c'*64)+",'{}',clock_timestamp(),clock_timestamp());")
        db.sql("INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients) "
               "VALUES('calendar','owner@example.test',"+literal(CLIENT)+",ARRAY[]::text[]) ON CONFLICT DO NOTHING;")
        db.scalar("SELECT appointment_system.provision_login('abs_company','company');")
        db.scalar("SELECT appointment_system.provision_company_password('company.owner',"+
                  literal(password_hash('Synthetic company password for the upgrade proof'))+");")
        for _ in range(2):
            attempt=db.value("SELECT appointment_system.company_login_begin('company.owner',"+literal(uuid4().hex*2)+","+
                             literal('d'*64)+");",role='abs_company')
            self.assertIn('attempt_id',attempt)
        self.assertGreaterEqual(int(db.scalar('SELECT count(*) FROM appointment_system.bookings;')),4)
        self.assertEqual(db.scalar('SELECT count(*) FROM appointment_system.payment_cases;'),'1')

if __name__=='__main__':unittest.main()
'''


# Runs inside 1.2.0-rc.4's own folder, with its own code and fixtures; the clinic's version 2 document comes from the
# file named by UPGRADE_PROOF_CASE. The rows of the 1.0.1-rc.5 seed first (under the fixture's own document), then the
# clinic's: bookings at the clinic for both doctors, one doctor's time closed, a Google grant and its calendar.
SEED_120 = SEED.replace("if __name__=='__main__':unittest.main()", "") + r'''
import json,os
from datetime import datetime,timedelta
from appointment_system.settings import BusinessSettings
CASE=json.loads(open(os.environ['UPGRADE_PROOF_CASE']).read())

class Clinic(Seed):
    def test_seed(self):
        super().test_seed()
        db=self.db;saved=CASE['saved']
        plain=json.loads(json.dumps(saved));plain['booking_verification']={'email':False,'sms':False}
        self.set_policy(BusinessSettings.parse(plain).document)
        for n,service in enumerate(saved['services'][:2]):
            starts=db.value("SELECT jsonb_agg(x->>'starts_at' ORDER BY x->>'starts_at') FROM generate_series(1,20) n CROSS JOIN LATERAL "
                "jsonb_array_elements(appointment_system.available_times("+literal(service['id'])+",(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+n,1)->'slots') x;",
                role='appointment_system_web')
            self.assertGreaterEqual(len(starts),6)
            for k in (0,3):self.booking(service_id=service['id'],start=datetime.fromisoformat(starts[k]).isoformat(),payment_method='at_clinic')
            if n==0:
                first=datetime.fromisoformat(starts[5])
                closed=self.staff.studio_calendar_close_resource(self.session,CLIENT,ORIGIN,uuid4(),'Synthetic closure',first,
                                                                 first+timedelta(hours=2),service['resource_id'])
                self.assertEqual(closed['code'],'closed')
        grant=str(uuid4())
        db.sql("INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,encrypted_grant,grant_format) VALUES("+
               literal(grant)+",'client','practice@example.test','synthetic-owner',"+literal(CLIENT)+",ARRAY['calendar'],"+
               literal(CASE['scopes'])+"::jsonb,"+literal('synthetic-encrypted'*20)+",'v2');"
               "UPDATE appointment_system.google_resources SET grant_id="+literal(grant)+" WHERE resource='calendar';")
        self.set_policy(saved)
        self.assertEqual(db.value('SELECT appointment_system.current_business();')['version'],2)
        self.assertGreaterEqual(int(db.scalar('SELECT count(*) FROM appointment_system.bookings;')),8)

del Seed
if __name__=='__main__':unittest.main()
'''


def docker(*arguments, check=True, **options):
    return subprocess.run(['docker', *arguments], capture_output=True, text=True, check=check, **options)


def psql(statement, role='postgres'):
    result = docker('exec', '-i', '--user', 'postgres', TARGET, 'psql', '-X', '-U', role, '-d', 'postgres', '-Atq',
                    '-v', 'ON_ERROR_STOP=1', input=statement, check=False)
    if result.returncode:raise AssertionError('SQL failed: ' + result.stderr[:1400])
    return result.stdout.strip()


def value(statement, role='postgres'):
    text = psql(statement, role)
    return None if text == '' else json.loads(text)


def old_tool(older, *arguments):
    environment = {key: item for key, item in os.environ.items() if not key.startswith(('BOOKING_', 'PYTHON'))}
    environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='.' + os.pathsep + 'engine')
    return subprocess.run([sys.executable, '-m', 'tools.checks.sql_target', TARGET, *arguments], cwd=older,
                          env=environment, capture_output=True, text=True, timeout=900)


def remove_old_target():
    """The older tool has no `--stop`: remove its container, its data volume and its socket folder, nothing else (the
    folder belongs to the image's postgres user, so the running container hands it back first)."""
    import shutil
    if docker('inspect', TARGET, check=False).returncode:return
    mounts = json.loads(docker('inspect', '--format', '{{json .Mounts}}', TARGET).stdout)
    folders = [m['Source'] for m in mounts if m.get('Type') == 'bind' and m.get('Destination') == '/var/run/postgresql']
    if folders:
        docker('start', TARGET, check=False)
        docker('exec', '--user', 'root', TARGET, 'chown', '-R', f'{os.getuid()}:{os.getgid()}', '/var/run/postgresql')
    docker('rm', '-f', '-v', TARGET)
    for folder in folders:shutil.rmtree(folder, ignore_errors=True)


def socket():
    mounts = json.loads(docker('inspect', '--format', '{{json .Mounts}}', TARGET).stdout)
    found = [m['Source'] for m in mounts if m.get('Type') == 'bind' and m.get('Destination') == '/var/run/postgresql']
    if len(found) != 1:raise AssertionError('The older release made no native socket.')
    return found[0]


def snapshot(kept):
    """Per kept table: its columns in the older release, then its row count and a digest over exactly those columns,
    in key order."""
    tables = {}
    for table in kept:
        columns = value("SELECT jsonb_agg(column_name ORDER BY ordinal_position) FROM information_schema.columns "
                        "WHERE table_schema='appointment_system' AND table_name='" + table + "';")
        if not columns:raise AssertionError('The older release has no table ' + table)
        tables[table] = columns
    return tables


def digests(tables):
    answer = {}
    for table, columns in tables.items():
        listed = ','.join('"' + column + '"' for column in columns)
        answer[table] = value("SELECT jsonb_build_object('rows',count(*),'digest',md5(coalesce(string_agg(r,E'\\n' ORDER BY r),''))) "
                              "FROM (SELECT row(" + listed + ")::text r FROM appointment_system." + table +
                              (" WHERE " + ADDED[table] if table in ADDED else "") + ") x;")
    return answer


class Upgrade:
    """One older release, its seed and what its document is; the subclasses name them."""
    release = seed = None
    first_new = version = None
    kept = KEPT_TABLES

    @classmethod
    def setUpClass(cls):
        older = RELEASE.parent / cls.release
        # The 1.x tool's --reset removes an existing container without handing its socket folder back (build map §15 T3-2).
        remove_old_target()
        made = old_tool(older, '--reset', '--native-socket')
        if made.returncode:raise AssertionError(cls.release + ' target: ' + made.stderr[-1500:])
        cls.addClassCleanup(remove_old_target)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'upgrade_seed.py').write_text(cls.seed)
            from appointment_system.google_oauth import RESOURCE_SCOPES
            Path(folder, 'case.json').write_text(json.dumps({
                'saved': json.loads((FIXTURES / 'clinic.json').read_text())['saved'],
                'scopes': sorted(RESOURCE_SCOPES['calendar'])}))
            environment = {key: item for key, item in os.environ.items() if not key.startswith(('BOOKING_', 'PYTHON'))}
            environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join(('.', 'engine', folder)),
                               BOOKING_SQL_TEST_TARGET=TARGET, UPGRADE_PROOF_CASE=str(Path(folder, 'case.json')))
            seeded = subprocess.run([sys.executable, '-W', 'ignore', '-m', 'unittest', 'upgrade_seed'], cwd=older,
                                    env=environment, capture_output=True, text=True, timeout=900)
        if seeded.returncode:raise AssertionError(cls.release + ' rows: ' + seeded.stderr[-3000:])
        cls.old_migrations = value("SELECT jsonb_object_agg(version,sha256) FROM appointment_system.schema_migrations;")
        cls.tables = snapshot(cls.kept)
        cls.before = digests(cls.tables)
        cls.hashes_before = int(psql('SELECT count(*) FROM appointment_system.company_credentials WHERE password_hash IS NOT NULL;'))
        cls.applied = cls.upgrade()
        cls.after = digests(cls.tables)

    @classmethod
    def upgrade(cls):
        """2.0's own upgrade path: `migrate.apply` over a native connection to the older release's socket."""
        import psycopg
        from appointment_system.migrate import apply
        with psycopg.connect(host=socket(), dbname='postgres', user='postgres', autocommit=True) as connection:
            apply(connection)
        return value("SELECT jsonb_object_agg(version,sha256) FROM appointment_system.schema_migrations;")

    def test_every_migration_applies_and_the_older_ones_keep_their_checksums(self):
        shipped = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                   for path in (RELEASE / 'engine/appointment_system/migrations').glob('[0-9][0-9][0-9]_*.sql')}
        self.assertEqual(sorted(self.old_migrations), sorted(name for name in shipped if name < self.first_new))
        for name, digest in self.old_migrations.items():self.assertEqual(shipped[name], digest, name)
        self.assertEqual(self.applied, shipped)

    def test_the_rows_come_through_unchanged(self):
        self.assertGreaterEqual(self.before['bookings']['rows'], 4)
        for table in ('payment_cases', 'enquiries', 'google_resources', 'company_login_attempts', 'company_credentials',
                      'payment_orders', 'accepted_payments'):
            self.assertGreaterEqual(self.before[table]['rows'], 1, table)
        for table in self.kept:
            # 064 empties every stored password and disables its credential: those rows are compared by count above.
            if table == 'company_credentials':continue
            self.assertEqual(self.after[table], self.before[table], table)

    def test_the_plug_s_two_company_identities_are_the_only_rows_added_to_the_identities(self):
        self.assertEqual(value("SELECT jsonb_agg(subject ORDER BY subject) FROM appointment_system.control_company_identities "
                               "WHERE subject IN ('plug-team','plug-client');"), ['plug-client', 'plug-team'])

    def test_step_6_s_checks_and_the_one_way_save_accept_the_saved_document(self):
        """Chunk 03 plan section 11 (build map 10 request V-10): since 072 the engine serves format 3 alone and
        `BusinessSettings.parse` refuses a version 1 or 2 document (decision J10; its reader moved unchanged to
        `tools/format3/legacy.py`), so "the saved document still parses as its own version" now reads: the move's
        step 1 reads it with that reader and converts it, and step 6 (the installation replaced, the one-way save and
        the rest of its one transaction, on the maintenance login) accepts it. Step 6 runs here inside a transaction
        that is rolled back, so the database keeps its 1.x document for the other proofs."""
        import psycopg
        from appointment_system.errors import Rejected
        from appointment_system.settings import BusinessSettings
        from appointment_system.settings_legacy import installation_replacement
        from tools.format3 import legacy
        from tools.format3.convert import _provider_ids, _saved, convert, stored_installation
        from tools.install.move import _adopt, _convert, _counts, _read_saved
        document = value('SELECT appointment_system.current_business();')
        self.assertEqual(document['version'], self.version)
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse(document)
        self.assertEqual(refused.exception.code, 'settings_version_not_supported')
        self.assertEqual(legacy.parse(document)['version'], self.version)
        fixture = json.loads((FIXTURES / (self.facts + '.json')).read_text())
        with psycopg.connect(host=socket(), dbname='postgres', user='postgres', autocommit=True) as connection:
            saved, stored = _read_saved(connection)
            self.assertEqual(saved, document)
            counts = _counts(connection, _provider_ids(_saved(saved)))
        made = convert(saved, stored, fixture['facts'], counts=counts, provider_login='abs_provider')
        after = stored_installation(made.installation_changes, stored['owners']['agency_email'])
        self.assertIn(installation_replacement(stored, stored, after), ('replace', 'unchanged'))
        conversion = {'document': made.document, 'profiles': made.profiles, 'pack': made.pack,
                      'stored_before': stored, 'stored_after': after}
        # Step 6's one transaction, inside one that is rolled back, on the database owner's connection (the move's own
        # maintenance login runs it in `test_move_from_1x`), after what a 1.x website holds by then, arranged here:
        # booking off (step 1 refuses anything else); the test installation's account in test mode (049 adopts a live
        # account only in production; the move proof's seed does the same); and, on the 1.2.0-rc.4 database, the
        # one-provider rows of the seed's first part settled (its clinic document was put in by the fixture's own
        # `set_policy`, which skips 1.2.0-rc.4's rule that no version 2 document is saved while `default` holds
        # active claims, 040:277).
        with psycopg.connect(host=socket(), dbname='postgres', user='postgres', autocommit=True) as connection:
            with connection.transaction(force_rollback=True):
                connection.execute('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false')
                connection.execute("UPDATE appointment_system.intake_settings SET public_open=false,payment_mode='test'")
                connection.execute('UPDATE appointment_system.slot_claims SET released_at=clock_timestamp() WHERE released_at '
                                   'IS NULL AND resource_id<>ALL(%s)', ([item['id'] for item in made.document['providers']],))
                answer = _convert(connection, conversion, str(uuid4()), _adopt(conversion))
        self.assertTrue({'installation', 'settings', 'pack', 'numbers'} <= set(answer['saved']), answer)
        self.assertEqual(value('SELECT appointment_system.current_business();'), document)

    def test_no_password_hash_remains_and_no_credential_or_attempt_is_gone(self):
        self.assertGreaterEqual(self.hashes_before, 1)
        self.assertEqual(psql('SELECT count(*) FROM appointment_system.company_credentials WHERE password_hash IS NOT NULL OR enabled '
                              'OR set_up_required;'), '0')
        self.assertEqual(int(psql('SELECT count(*) FROM appointment_system.company_credentials;')),
                         self.before['company_credentials']['rows'])
        self.assertEqual(psql("SELECT count(*) FROM appointment_system.control_company_sessions WHERE revoked_at IS NULL;"), '0')
        self.assertEqual(psql("SELECT count(*) FROM appointment_system.studio_sessions WHERE revoked_at IS NULL;"), '0')

    def test_064_s_checks_held_and_the_sign_ins_are_gone(self):
        for name in ('company_login_begin', 'provision_company_password', 'company_login_password', 'studio_session',
                     'provider_code_start'):
            self.assertEqual(psql("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
                                  "AND proname='" + name + "';"), '0', name)
        for table in ('provider_accounts', 'company_second_steps', 'company_set_up_links'):
            self.assertEqual(psql("SELECT to_regclass('appointment_system." + table + "') IS NULL;"), 't', table)
        self.assertEqual(psql("SELECT count(*) FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace "
                              "AND has_function_privilege('public',oid,'EXECUTE');"), '0')

    def test_the_prosrc_check_passes(self):
        from .migration_checks import prosrc_findings
        self.assertEqual(prosrc_findings(value), [])

    def test_the_plug_answers_the_document_s_format(self):
        psql("SELECT appointment_system.provision_login('abs_company','company');")
        facts = value('SELECT appointment_system.plug_hello_facts();', role='abs_company')
        self.assertEqual(facts['format'], self.version)
        from .test_sql_plug_leases import ALL, ARGS, KID, at, hexdigest, sql_value
        psql('SELECT appointment_system.plug_provision_identities();')
        sub = str(uuid4())
        def open_(action):
            values = {'jti': hexdigest(), 'sub': sub, 'role': 'client_owner', 'provider': None, 'grants': ALL,
                      'sid': hexdigest(), 'sst': at(-60), 'sxp': at(7200), 'auth_time': at(-60), 'amr': ['pwd'],
                      'action': action, 'operation': None, 'claim': None, 'reference': None, 'case': None, 'resource': None,
                      'digest': hexdigest(), 'csrf': hexdigest(), 'document': None, 'profile_provider': None,
                      'kids': [KID]}
            # Any later argument of plug_open (P1's own tests name them) is left NULL here.
            return value('SELECT appointment_system.plug_open(' + ','.join(sql_value(values.get(name), kind) + '::' + kind
                                                                          for name, kind in ARGS) + ');', role='abs_company')
        self.assertEqual(open_('bookings.range')['code'], 'settings_format_old')
        hello = open_('plug.hello');self.assertEqual((hello['code'], hello['format']), ('ok', self.version))


@unittest.skipUnless(TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18')
                     and (RELEASE.parent / '1.0.1-rc.5').is_dir(),
                     'Named older-release proof target and the older release beside this one required.')
class UpgradeFrom101rc5(Upgrade, unittest.TestCase):
    release, seed, first_new, version = '1.0.1-rc.5', SEED, '038', 1
    facts = 'one-provider-meet-six'


@unittest.skipUnless(TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18')
                     and (RELEASE.parent / '1.2.0-rc.4').is_dir(),
                     'Named older-release proof target and the older release beside this one required.')
class UpgradeFrom120rc4(Upgrade, unittest.TestCase):
    release, seed, first_new, version = '1.2.0-rc.4', SEED_120, '041', 2
    facts = 'clinic'
    kept = KEPT_TABLES + KEPT_LATER

    def test_the_clinic_s_rows_are_there(self):
        self.assertGreaterEqual(self.before['bookings']['rows'], 8)
        for table in KEPT_LATER:
            self.assertGreaterEqual(self.before[table]['rows'], 1, table)
        document = value('SELECT appointment_system.current_business();')
        self.assertEqual(sorted(r['id'] for r in document['resources']), ['doctor-one', 'doctor-two'])


if __name__ == '__main__':
    unittest.main()
