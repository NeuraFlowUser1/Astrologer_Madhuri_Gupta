"""The move from 1.x (plan section 9; docs/move-from-1x.md), on databases made by the 1.x releases' own tools.

For 1.0.1-rc.5 (the one-provider Meet shape, six services) and 1.2.0-rc.4 (the clinic shape): the older release's own
check tool makes and migrates the database, its own engine functions and test fixtures fill it (upcoming, cancelled and
past bookings, a payment review case, a closure, a contact message, a Google resource with its grant, the website's
payment account), and its own `available_times` records the free starts of every service for 60 days. A project folder
holds that release's sealed package and settings. Then `tools/install/move.py` runs, stopped after every step and
resumed from its journal each time: the 1.x backup (that package's own export and restore check), the package swap, the
settings files, 2.0's migrations, the conversion's saves, the 2.0 backup and the report. Afterwards the format 3 engine
offers exactly the same free starts, every booking, claim, payment, contact and Google row is unchanged, the written
files pass the names search, and the plug answers format 3.

The room actions after the move (plan section 11, every part A and part B action) wait for lane B's 068 and are lane T's
(`tests/test_move_end_to_end.py`). Runs only when asked: `BOOKING_MOVE_PROOF_TARGET` names one of the older releases'
two containers (`abs-implementation-pg16` or `-pg18`), with the older releases beside this one and `BOOKING_AGE_BINARY`.
The older release's tool makes and owns the container, which the proof removes afterwards; never run it while another
tool holds a container of that name.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

RELEASE = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
TARGET = os.environ.get('BOOKING_MOVE_PROOF_TARGET')
AGE = os.environ.get('BOOKING_AGE_BINARY')
TEAM = 'agency@example.test'
# Runs inside the older release's folder with its own code and fixtures; the case and the output path come from the
# environment. Every row is made through that release's engine functions, as its own tests make them.
SEED = r'''
import json,os,unittest
from datetime import datetime,timedelta
from uuid import uuid4
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from tests.test_sql_staff import StaffFixture,CLIENT,ORIGIN
CASE=json.loads(open(os.environ['MOVE_PROOF_CASE']).read())

class Seed(StaffFixture):
    def offered(self,service):
        days=self.db.value("SELECT jsonb_agg(x->>'starts_at' ORDER BY x->>'starts_at') FROM generate_series(1,20) n CROSS JOIN LATERAL "
            "jsonb_array_elements(appointment_system.available_times("+literal(service)+",(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+n,1)->'slots') x;",
            role='appointment_system_web')
        return [datetime.fromisoformat(v).isoformat() for v in days]
    def paid(self,service,start,n,amount,**changes):
        b=self.booking(service_id=service,start=start,**changes)
        if changes.get('payment_method')=='at_clinic':
            b['claim']=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(b['booking'])+';');return b
        self.assertEqual(self.start_order(b),'t');self.assertEqual(self.record_order(b,order='order_m%d'%n),'ready')
        self.assertEqual(self.db.scalar("SELECT appointment_system.observe_payment("+literal(b['context'])+","+literal(b['booking'])+
            ",'SyntheticMerchant','live','fixture',"+literal('pay_m%d'%n)+","+literal('order_m%d'%n)+","+literal(('%02d'%n)*32)+
            ",'captured',"+str(amount)+",'INR',0,true);",role='appointment_system_web'),'confirmed')
        b['claim']=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(b['booking'])+';')
        return b
    def test_seed(self):
        db=self.db;saved=CASE['saved'];clinic=saved['version']==2
        plain=json.loads(json.dumps(saved));plain['booking_verification']={'email':False,'sms':False}
        plain['required_contacts']=[c for c in plain['required_contacts'] if c!='email']
        self.set_policy(BusinessSettings.parse(plain).document)
        service=saved['services'][0];price=service['pricing']['amount_paise'];how={'payment_method':'at_clinic'} if clinic else {}
        # Starts at least one appointment (with its buffers) apart, so no two seeded bookings overlap whatever the
        # service's length (the five-service shape's first service is longer than two starts).
        gap=timedelta(minutes=service['duration_minutes']+saved.get('buffer_before_minutes',0)+saved.get('buffer_after_minutes',0))
        starts=[]
        for start in self.offered(service['id']):
            if not starts or datetime.fromisoformat(start)>=datetime.fromisoformat(starts[-1])+gap:starts.append(start)
        self.assertGreaterEqual(len(starts),20)
        self.paid(service['id'],starts[0],1,price,**how);self.paid(service['id'],starts[5],2,price,**how)
        gone=self.paid(service['id'],starts[9],3,price,**how)
        done=self.staff.studio_appointment_cancel(self.session,CLIENT,ORIGIN,uuid4(),gone['claim'],1,'Synthetic cancellation')
        self.assertEqual(done['code'],'cancelled')
        past=self.paid(service['id'],starts[2],4,price,**how)
        db.sql("UPDATE appointment_system.bookings SET starts_at=starts_at-interval '30 days',ends_at=ends_at-interval '30 days',"
               "created_at=created_at-interval '30 days',hold_expires_at=hold_expires_at-interval '30 days',"
               "original_starts_at=original_starts_at-interval '30 days' WHERE id="+literal(past['booking'])+";"
               "UPDATE appointment_system.slot_claims SET starts_at=starts_at-interval '30 days',ends_at=ends_at-interval '30 days'"
               " WHERE id="+literal(past['claim'])+";")
        if not clinic:
            review=self.booking(service_id=service['id'],start=starts[13]);self.start_order(review);self.record_order(review,order='order_review')
            db.sql("UPDATE appointment_system.control_product_state SET enabled=false;")
            self.assertEqual(db.scalar("SELECT appointment_system.observe_payment("+literal(review['context'])+","+literal(review['booking'])+
                ",'SyntheticMerchant','live','fixture','pay_review','order_review',"+literal('b'*64)+",'captured',"+str(price)+",'INR',0,true);",
                role='appointment_system_web'),'payment_needs_review')
            db.sql("UPDATE appointment_system.control_product_state SET enabled=true;")
        first=datetime.fromisoformat(starts[17])
        closed=(self.staff.studio_calendar_close_resource(self.session,CLIENT,ORIGIN,uuid4(),'Synthetic closure',first,first+timedelta(hours=2),service['resource_id'])
                if clinic else self.staff.studio_calendar_close(self.session,CLIENT,ORIGIN,uuid4(),'Synthetic closure',first,first+timedelta(hours=2)))
        self.assertEqual(closed['code'],'closed')
        db.sql("INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,code_expires_at,resend_after) VALUES ("+
               literal(str(uuid4()))+","+literal('a'*64)+","+literal('b'*64)+","+literal('c'*64)+",'{}',clock_timestamp(),clock_timestamp());")
        grant=str(uuid4())
        db.sql("INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,encrypted_grant,grant_format) VALUES("+
               literal(grant)+",'client','practice@example.test','synthetic-owner',"+literal(CLIENT)+",ARRAY['calendar'],"+
               literal(CASE['scopes'])+"::jsonb,"+literal('synthetic-encrypted'*20)+",'v2');"
               "INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,grant_id) VALUES('calendar','practice@example.test',"+
               literal(CLIENT)+",ARRAY[]::text[],"+literal(grant)+") ON CONFLICT(resource) DO UPDATE SET grant_id=EXCLUDED.grant_id;")
        self.set_policy(saved)
        for role,purpose in (('abs_maintenance','maintenance'),('abs_backup','backup')):
            db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')
        # A test installation's account is the test mode's: a live account is adopted only in production (049).
        db.sql("UPDATE appointment_system.intake_settings SET public_open=false,payment_mode='test';")
        # A live 1.x installation binds its worker to its own package (the backup's snapshot checks it).
        db.scalar('SELECT appointment_system.configure_worker_release('+literal(CASE['release_digest'])+');')
'''
# Runs inside a package's folder (1.x before the swap, 2.0 after) with its own code: its own export over the backup login
# and its own restore check in an isolated container. The move tool's production script does the same over TLS; only
# the connection (the target's own socket) and the dump process (pg_dump inside the target) are the proof's.
BACKUP = r'''
import json,os,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path
import psycopg
folder,run=Path(sys.argv[1]),sys.argv[2];socket,target=sys.argv[3],sys.argv[4];package=Path.cwd()
from appointment_system.configuration import load,installation
load(package.parent/'appointment-settings/project.json')
from appointment_system.backup.protocol import Identity,unique_json
from appointment_system.backup.database import migration_hashes,export_connection,validate_archive
from appointment_system.backup.age_stream import hashed
# 2.0.0-rc.2: the restore check runs as each package ships it, with no replaced query (rc.2 counts every table in one
# container call, fix C; the 1.x package counts as 1.x does).
from tools.install.package import verify
release=verify(package);installed=installation();binary=os.environ['BOOKING_AGE_BINARY']
identity=Identity(installed['installation_id'],installed['project_id'],installed['environment'],installed['owners']['client_email'],release['content_digest'])
archive=folder/('appointment-'+identity.installation_id+'-'+run+'-1.dump.age');archive.unlink(missing_ok=True)
ledger=migration_hashes(package/'engine/appointment_system/migrations')
tables=unique_json((package/'database/relations.json').read_bytes())
def dump(snapshot):
    return subprocess.Popen(['docker','exec','--user','postgres',target,'pg_dump','-U','abs_backup','-d','postgres','--format=custom',
        '--schema=appointment_system','--no-owner','--no-privileges','--snapshot='+snapshot['snapshot']],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
with psycopg.connect(host=socket,dbname='postgres',user='abs_backup') as connection:
    with connection.transaction():
        facts=export_connection(connection,identity,ledger,tables,archive,os.environ['MOVE_AGE_RECIPIENT'],binary,dump_factory=dump)
sha,size=hashed(archive)
manifest=dict(version=1,purpose='database-export',**identity.fields(),source_run=run,source_attempt='1',
    source_commit=release['content_digest'][:40],archive_name=archive.name,archive_sha256=sha,archive_bytes=size,
    created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),schemas=['appointment_system'],
    database_contract=release['database_contract'],**{k:v for k,v in facts.items() if k!='snapshot'})
checked=validate_archive(archive,identity,manifest,os.environ['MOVE_AGE_IDENTITY'],binary,ledger)
print(json.dumps({'archive':archive.name,'archive_sha256':manifest['archive_sha256'],'migrations':len(ledger),
    'tables':len(manifest['table_counts']),'restore':checked['restored_authority']},sort_keys=True))
'''
KEPT = ('bookings', 'slot_claims', 'payment_orders', 'payment_observations', 'accepted_payments', 'payment_cases',
        'enquiries', 'google_resources', 'google_resource_grants', 'checkout_contexts')


def docker(*arguments, check=True, **options):
    return subprocess.run(['docker', *arguments], capture_output=True, text=True, check=check, **options)


def psql(statement, role='postgres'):
    done = docker('exec', '-i', '--user', 'postgres', TARGET, 'psql', '-X', '-U', role, '-d', 'postgres', '-Atq', '-v',
                  'ON_ERROR_STOP=1', input=statement, check=False)
    if done.returncode:
        raise AssertionError('SQL failed: ' + done.stderr[:1400])
    return done.stdout.strip()


def value(statement, role='postgres'):
    text = psql(statement, role)
    return None if text == '' else json.loads(text)


def clean_environment(**extra):
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('BOOKING_', 'PYTHON', 'MOVE_'))}
    environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='.' + os.pathsep + 'engine')
    environment.update(extra)
    return environment


def remove_target():
    """The older tool has no `--stop`: its container, data volume and socket folder go, nothing else."""
    if docker('inspect', TARGET, check=False).returncode:
        return
    mounts = json.loads(docker('inspect', '--format', '{{json .Mounts}}', TARGET).stdout)
    folders = [m['Source'] for m in mounts if m.get('Type') == 'bind' and m.get('Destination') == '/var/run/postgresql']
    if folders:
        docker('start', TARGET, check=False)
        docker('exec', '--user', 'root', TARGET, 'chown', '-R', f'{os.getuid()}:{os.getgid()}', '/var/run/postgresql')
    docker('rm', '-f', '-v', TARGET)
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)


def socket():
    mounts = json.loads(docker('inspect', '--format', '{{json .Mounts}}', TARGET).stdout)
    found = [m['Source'] for m in mounts if m.get('Type') == 'bind' and m.get('Destination') == '/var/run/postgresql']
    if len(found) != 1:
        raise AssertionError('The older release made no native socket.')
    return found[0]


def free_starts(services):
    answer = value("SELECT jsonb_object_agg(s||' '||d::date,CASE WHEN a ? 'slots' THEN (SELECT coalesce(jsonb_agg("
                   "(x->>'starts_at')::timestamptz ORDER BY x->>'starts_at'),'[]'::jsonb) FROM jsonb_array_elements(a->'slots') x)"
                   " ELSE a->'code' END) FROM jsonb_array_elements_text(" + "'" + json.dumps(services) + "'" +
                   "::jsonb) s CROSS JOIN generate_series((clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+1,"
                   "(clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date+60,interval '1 day') d CROSS JOIN LATERAL "
                   '(SELECT appointment_system.available_times(s,d::date,1) a) x;', role='appointment_system_web')
    return answer


def rows():
    """Each kept table's rows over the columns it had at 1.x, in key order (a digest per table and its count)."""
    out = {}
    for table in KEPT:
        columns = OLD_COLUMNS[table]
        listed = ','.join('"' + c + '"' for c in columns)
        out[table] = value("SELECT jsonb_build_object('rows',count(*),'digest',md5(coalesce(string_agg(r,E'\\n' ORDER BY r),''))) "
                           'FROM (SELECT row(' + listed + ')::text r FROM appointment_system.' + table + ') x;')
    return out


OLD_COLUMNS = {}


class Move:
    """One older release and one conversion fixture; the subclasses name them, and the publishing branch the
    website's backup and monitor files name (`main`: version 1 files; another: version 2 files, chunk 04 D6)."""
    release = name = None
    branch = 'main'

    @classmethod
    def setUpClass(cls):
        cls.older = (RELEASE.parent / cls.release).resolve()
        cls.fixture = json.loads((FIXTURES / (cls.name + '.json')).read_text())
        cls.folder = Path(tempfile.mkdtemp(prefix='move-proof-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        # The 1.x tool's --reset removes an existing container without handing its socket folder back (build map §15 T3-2).
        remove_target()
        made = subprocess.run([sys.executable, '-m', 'tools.checks.sql_target', TARGET, '--reset', '--native-socket'],
                              cwd=cls.older, env=clean_environment(), capture_output=True, text=True, timeout=900)
        if made.returncode:
            raise AssertionError(cls.release + ' target: ' + made.stderr[-1500:])
        cls.addClassCleanup(remove_target)
        from appointment_system.google_oauth import RESOURCE_SCOPES
        case = cls.folder / 'case.json'
        case.write_text(json.dumps({'saved': cls.fixture['saved'], 'scopes': sorted(RESOURCE_SCOPES['calendar']),
                                    'release_digest': json.loads((cls.older / 'release.json').read_text())['content_digest']}))
        (cls.folder / 'move_seed.py').write_text(SEED)
        seeded = subprocess.run([sys.executable, '-W', 'ignore', '-m', 'unittest', 'move_seed'], cwd=cls.older,
                                env=clean_environment(BOOKING_SQL_TEST_TARGET=TARGET, MOVE_PROOF_CASE=str(case),
                                                      PYTHONPATH=os.pathsep.join(('.', 'engine', str(cls.folder)))),
                                capture_output=True, text=True, timeout=900)
        if seeded.returncode:
            raise AssertionError(cls.release + ' rows: ' + seeded.stderr[-3000:])
        for table in KEPT:
            OLD_COLUMNS[table] = value("SELECT jsonb_agg(column_name ORDER BY ordinal_position) FROM information_schema.columns "
                                       "WHERE table_schema='appointment_system' AND table_name='" + table + "';")
        cls.services = [s['id'] for s in cls.fixture['saved']['services']]
        cls.before = free_starts(cls.services)
        cls.rows_before = rows()
        cls.migrations_before = value('SELECT jsonb_object_agg(version,sha256) FROM appointment_system.schema_migrations;')
        # The open bookings step 6 must number (069, build map 7.2): held, in payment review or confirmed, still to start.
        cls.open_before = value("SELECT coalesce(jsonb_agg(id ORDER BY id),'[]') FROM appointment_system.bookings "
                                "WHERE state IN ('held','payment_review','confirmed') AND starts_at>clock_timestamp()+interval '1 hour';")
        cls.closed_before = value("SELECT coalesce(jsonb_agg(id ORDER BY id),'[]') FROM appointment_system.bookings "
                                  "WHERE state NOT IN ('held','payment_review','confirmed') OR starts_at<clock_timestamp();")
        psql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')
        cls.project, cls.operator, cls.source = cls.prepare()
        # Survey review M2: the command's start reads the installation alone while business-settings.json is still
        # the 1.x document (step 4 rewrites it).
        from tools.install.move import declared_installation
        cls.first_document = json.loads((cls.project / 'appointment-settings/business-settings.json').read_text())
        cls.declared_first = declared_installation(cls.project, {'BOOKING_TEAM_EMAIL': TEAM})
        cls.journals = cls.run_move()
        psql('UPDATE appointment_system.control_product_state SET enabled=true,requested_enabled=true;')
        cls.after = free_starts(cls.services)
        cls.rows_after = rows()

    @classmethod
    def prepare(cls):
        """The website's project folder (its own Git root) with the older sealed package and its settings; the operator
        folder outside it; this release as a sealed throwaway copy (a development build is never installed)."""
        from tools.install.package import build
        project = cls.folder / 'website'
        (project / 'appointment-settings').mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        manifest = json.loads((cls.older / 'release.json').read_text())
        for name in list(manifest['files']) + ['release.json']:
            target = project / 'appointment-system' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cls.older / name, target)
        stored = value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        (project / 'appointment-settings/project.json').write_text(json.dumps(stored, indent=2, sort_keys=True) + '\n')
        bootstrap = value('SELECT appointment_system.current_business();')
        (project / 'appointment-settings/business-settings.json').write_text(json.dumps(bootstrap, indent=2) + '\n')
        # 1.x's automation files name the account and the repository (RD-41): the move writes them without.
        neutral = {'version': 1, 'installation_id': stored['installation_id'], 'environment': stored['environment']}
        # Chunk 04 D6: a website publishing from its own branch keeps version 2 files naming it (`test_move_window`
        # borrows this method without the attribute: its websites publish from `main`).
        branch = getattr(cls, 'branch', 'main')
        if branch != 'main':
            neutral.update(version=2, production_branch=branch)
        (project / 'appointment-settings/backup.json').write_text(json.dumps(dict(
            neutral, owner_email=stored['owners']['client_email'], folder='synthetic-folder',
            folder_name='Synthetic backups', repository='synthetic-team-name/website', cron='37 1 * * *',
            retention={'mode': 'recent', 'recent_copies': 3, 'daily_days': 0, 'monthly_months': 0})) + '\n')
        (project / 'appointment-settings/monitor.json').write_text(json.dumps(dict(
            neutral, repository='synthetic-team-name/website', cron='8,23,38,53 * * * *')) + '\n')
        # The website's background workflows as the 1.x installer wrote them (the move rewrites the ones it has).
        workflows = project / '.github' / 'workflows'
        workflows.mkdir(parents=True)
        for item in sorted((cls.older / 'deploy/workflows').glob('*.yml')):
            shutil.copyfile(item, workflows / item.name)
        source = cls.folder / 'release'
        shutil.copytree(RELEASE, source, ignore=shutil.ignore_patterns('__pycache__', '.coverage*', 'node_modules'))
        (source / 'release.json').unlink()
        build(source, release='2.0.0-rc.2', test_copy=True)
        operator = cls.folder / 'operator'
        operator.mkdir()
        facts = dict(cls.fixture['facts'])
        (operator / 'facts.json').write_text(json.dumps(facts))
        cls.keys = cls.age_keys()
        return project, operator, source

    @classmethod
    def age_keys(cls):
        generator = str(Path(AGE).with_name('age-keygen'))
        identity = subprocess.run([generator], capture_output=True, text=True, check=True, timeout=10).stdout
        recipient = subprocess.run([generator, '-y'], input=identity, capture_output=True, text=True, check=True,
                                   timeout=10).stdout.strip()
        return identity, recipient

    @classmethod
    def wiring(cls):
        from contextlib import contextmanager
        import psycopg
        from tools.install.move import Wiring
        path = socket()

        @contextmanager
        def owner():
            with psycopg.connect(host=path, dbname='postgres', user='postgres', autocommit=True) as connection:
                yield connection

        @contextmanager
        def maintenance():
            with psycopg.connect(host=path, dbname='postgres', user='abs_maintenance', autocommit=True) as connection:
                yield connection

        def backup(stage, package, folder):
            from tools.install.move import RUNS
            done = subprocess.run([sys.executable, '-c', BACKUP, str(folder), RUNS[stage], path, TARGET], cwd=package, text=True,
                                  env=clean_environment(BOOKING_AGE_BINARY=AGE, BOOKING_TEAM_EMAIL=TEAM,
                                                        MOVE_AGE_RECIPIENT=cls.keys[1], MOVE_AGE_IDENTITY=cls.keys[0]),
                                  capture_output=True, timeout=1800)
            if done.returncode:
                raise AssertionError(stage + ' backup: ' + done.stderr[-2000:])
            return json.loads(done.stdout)
        return Wiring(owner, maintenance, backup)

    @classmethod
    def run_move(cls):
        """Stopped after every step and resumed from the journal each time (the interrupted move)."""
        from tools.install.move import STEPS, move
        journals = []
        for step in STEPS:
            journal = move(cls.project, expected_root=cls.project, source=cls.source, operator=cls.operator,
                           facts=cls.operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                           wiring=cls.wiring(), environment={'BOOKING_TEAM_EMAIL': TEAM}, stop_after=step)
            journals.append(sorted(journal['steps']))
        return journals

    def test_every_step_stopped_and_resumed(self):
        from tools.install.move import STEPS
        self.assertEqual(self.journals, [sorted(STEPS[:i + 1]) for i in range(len(STEPS))])

    def test_the_format_3_engine_offers_the_same_free_starts(self):
        self.assertTrue(any(isinstance(v, list) and v for v in self.before.values()))
        self.assertEqual(sorted(self.after), sorted(self.before))
        for key in sorted(self.before):
            self.assertEqual(self.after[key], self.before[key], key)

    def test_bookings_payments_messages_and_google_rows_come_through(self):
        self.assertGreaterEqual(self.rows_before['bookings']['rows'], 4)
        self.assertEqual(self.rows_after, self.rows_before)

    def test_the_migrations_and_the_saved_document(self):
        applied = value('SELECT jsonb_object_agg(version,sha256) FROM appointment_system.schema_migrations;')
        for name, digest in self.migrations_before.items():
            self.assertEqual(applied[name], digest, name)
        self.assertEqual(len(applied), len(list((self.source / 'engine/appointment_system/migrations').glob('[0-9]*.sql'))))
        saved = value('SELECT appointment_system.current_business();')
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        self.assertEqual(saved, conversion['document'])
        stored = value('SELECT specification FROM appointment_system.installation WHERE singleton;')
        self.assertEqual(stored, conversion['stored_after'])
        self.assertEqual(stored['owners']['agency_email'], TEAM)

    def test_the_files_written_and_the_names_search(self):
        from tools.install.move import names_search, written_files
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        for name, body in written_files(conversion).items():
            self.assertEqual((self.project / name).read_bytes(), body, name)
        committed = json.loads((self.project / 'appointment-settings/project.json').read_text())
        self.assertNotIn('agency_email', committed['owners'])
        files = {n: (self.project / n).read_bytes() for n in written_files(conversion)}
        self.assertEqual(names_search(files, [__import__('re').compile(TEAM)]), {})
        self.assertEqual(sorted(conversion['names_in_1x_inputs']), ['appointment-settings/backup.json',
                                                                    'appointment-settings/monitor.json',
                                                                    'appointment-settings/project.json'])
        backup = json.loads((self.project / 'appointment-settings/backup.json').read_text())
        self.assertNotIn('owner_email', backup)
        self.assertNotIn('repository', backup)
        self.assertNotIn('repository', json.loads((self.project / 'appointment-settings/monitor.json').read_text()))
        for name in ('conversion-report.json', 'conversion-report.md', 'names-search.json'):
            self.assertTrue((self.operator / name).is_file(), name)
        steps = json.loads((self.operator / 'move-intent.json').read_text())['steps']
        for step, run in (('backed_up', '1'), ('backed_up_2', '2')):
            self.assertTrue(steps[step]['archive'].endswith('-' + run + '-1.dump.age'))
            self.assertTrue((self.operator / steps[step]['archive']).is_file())
            self.assertEqual(steps[step]['restore'], 'off_new_generation')
        rollback = json.loads((self.operator / 'move-intent.json').read_text())['rollback']
        self.assertEqual(json.loads((self.project / rollback / 'release.json').read_text())['release'], self.release)

    def test_the_start_read_the_1x_project_file_s_installation_alone(self):
        self.assertIn(self.first_document['version'], (1, 2))
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        self.assertEqual((self.declared_first['installation_id'], self.declared_first['database_targets']),
                         (conversion['stored_before']['installation_id'], conversion['stored_before']['database_targets']))

    def test_every_open_1x_booking_is_numbered_once(self):
        """069 (build map 7.2): step 6 gave every open 1.x booking a booking number, once, and nothing else of it
        changed (the rows' digests above); past and cancelled bookings have none; the report says how many."""
        moved = value("SELECT jsonb_agg(jsonb_build_object('id',id,'number',booking_number,'language',language,'receipt',"
                      "receipt_number) ORDER BY id) FROM appointment_system.bookings "
                      "WHERE service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb;")
        numbered = [row for row in moved if row['number'] is not None]
        self.assertGreaterEqual(len(self.open_before), 2)
        self.assertGreaterEqual(len(self.closed_before), 2)
        self.assertEqual([row['id'] for row in numbered], self.open_before)
        self.assertFalse({row['id'] for row in numbered} & set(self.closed_before))
        numbers = [row['number'] for row in numbered]
        self.assertTrue(all(re.fullmatch('[1-9][0-9]{7}', number) for number in numbers), numbers)
        self.assertEqual(len(set(numbers)), len(numbers))
        self.assertEqual({(row['language'], row['receipt']) for row in moved}, {(None, None)})
        steps = json.loads((self.operator / 'move-intent.json').read_text())['steps']
        self.assertEqual(steps['converted']['numbered'], len(numbered))
        self.assertEqual(json.loads((self.operator / 'conversion-report.json').read_text())['numbered_bookings'], len(numbered))
        self.assertIn('Open bookings given a booking number at step 6: %d.' % len(numbered),
                      (self.operator / 'conversion-report.md').read_text())
        # A repeat (a step 6 resumed after its commit) numbers nothing twice.
        self.assertEqual(value('SELECT appointment_system.operator_number_open_bookings();', role='abs_maintenance'),
                         {'numbered': 0})

    def test_the_workflows_are_this_release_s_for_the_website_s_branch(self):
        """Chunk 04 D6 (RD-86): step 4 rewrote every workflow the website had from this release's templates for the
        branch its backup and monitor files name (their version kept), and its evidence holds each file's hash."""
        import hashlib
        from tools.automation.production import WORKFLOWS, render_workflow
        evidence = json.loads((self.operator / 'move-intent.json').read_text())['steps']['settings_written']
        for name in sorted(WORKFLOWS):
            body = (self.project / '.github/workflows' / name).read_bytes()
            self.assertEqual(body, render_workflow(name, (self.source / 'deploy/workflows' / name).read_bytes(),
                                                   self.branch), name)
            self.assertIn(("refs/heads/" + self.branch).encode(), body, name)
            if self.branch != 'main':
                self.assertNotIn(b'refs/heads/main', body, name)
            self.assertEqual(evidence['.github/workflows/' + name], hashlib.sha256(body).hexdigest(), name)
        for name in ('backup.json', 'monitor.json'):
            written = json.loads((self.project / 'appointment-settings' / name).read_text())
            self.assertEqual((written['version'], written.get('production_branch', 'main')),
                             (1 if self.branch == 'main' else 2, self.branch), name)

    def test_the_five_removal_policies_are_approved(self):
        """Chunk 04 D7: step 5 approved the five removal policies with the standing reference, so the daily removal
        after the backup works from the first day."""
        from tools.privacy import POLICIES, STANDING_REFERENCE
        self.assertEqual(value("SELECT jsonb_object_agg(policy_id,approved_by) FROM "
                               'appointment_system.control_privacy_policy_approvals;'),
                         {policy: STANDING_REFERENCE for policy in POLICIES})

    def test_the_1x_account_is_the_provider_s_own_or_the_website_s(self):
        """Chunk 04 A1/A3 (RD-78, RD-88): the clinic keeps both routes for both doctors, who share the website's
        account, so step 6 adopted the 1.x account once, as the website's (`*`, no provider); a one-provider website
        adopted it as its provider's own. Either way one active account, the 1.x merchant's."""
        conversion = json.loads((self.operator / 'conversion.json').read_text())
        providers = conversion['document']['providers']
        clinic = self.fixture['saved']['version'] == 2
        expected = {'online': True, 'direct_note': providers[0]['payment']['direct_note']}
        if clinic:
            expected.update(direct=True, account='website')
        self.assertEqual([p['payment'] for p in providers], [expected] * len(providers))
        self.assertNotIn('direct_per_phone', conversion['document'])
        merchant = value('SELECT to_jsonb(merchant_id) FROM appointment_system.intake_settings WHERE singleton;')
        self.assertEqual(value("SELECT jsonb_agg(jsonb_build_array(provider_id,holder,merchant_id)) FROM "
                               "appointment_system.provider_payment_accounts WHERE state='active';"),
                         [[None, '*', merchant] if clinic else ['default', 'default', merchant]])

    def test_the_plug_answers_format_3(self):
        psql("SELECT appointment_system.provision_login('abs_company','company');")
        self.assertEqual(value('SELECT appointment_system.plug_hello_facts();', role='abs_company')['format'], 3)


@unittest.skipUnless(TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and AGE
                     and (RELEASE.parent / '1.0.1-rc.5').is_dir(), 'A named older-release proof target, the older '
                     'release beside this one and BOOKING_AGE_BINARY are required.')
class MoveFrom101rc5(Move, unittest.TestCase):
    release, name = '1.0.1-rc.5', 'one-provider-meet-six'


@unittest.skipUnless(TARGET in ('abs-implementation-pg16', 'abs-implementation-pg18') and AGE
                     and (RELEASE.parent / '1.2.0-rc.4').is_dir(), 'A named older-release proof target, the older '
                     'release beside this one and BOOKING_AGE_BINARY are required.')
class MoveFrom120rc4(Move, unittest.TestCase):
    release, name, branch = '1.2.0-rc.4', 'clinic', 'prod'


if __name__ == '__main__':
    unittest.main()
