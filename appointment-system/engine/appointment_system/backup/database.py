"""Consistent read-only export and network-isolated independent restore proof."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import os
import re
import secrets
import subprocess
import threading
import time
from uuid import uuid4
import certifi
import psycopg
from psycopg import sql
from ..configuration import installation
from ..connection import checked_config,StorageUnavailable
from .protocol import BackupError,checked,canonical,digest,unique_json
from .snapshot import capture
from .age_stream import encrypt,hashed,stop,authenticated_archive,restore_stream

# One pin list (chunk 04 E1): the test targets (`tools/checks/sql_target.py`) read the same file; both images are Debian.
PINS=Path(__file__).resolve().parents[3]/'contracts/postgres-images.json'

def pinned_images(path=PINS):
    """The dump and restore images by major version, each pinned by digest; any other file is refused."""
    try:images=unique_json(Path(path).read_bytes())['images']
    except (OSError,ValueError,TypeError,KeyError,BackupError):raise BackupError('backup_dump_tool_invalid') from None
    if (type(images) is not dict or set(images)!={'16','18'}
            or not all(type(image) is str and re.fullmatch(r'postgres@sha256:[0-9a-f]{64}',image) for image in images.values())):
        raise BackupError('backup_dump_tool_invalid')
    return {int(major):image for major,image in images.items()}

IMAGES=pinned_images()
DOCKER=['docker','--host','unix:///var/run/docker.sock']
LABEL='appointment.backup.validator'
SAFE_ENV=lambda:{key:os.environ[key] for key in ('PATH','LANG','LC_ALL') if key in os.environ}

def migration_hashes(root):
    paths=sorted(Path(root).glob('[0-9][0-9][0-9]_*.sql'))
    if not paths or any(path.is_symlink() for path in paths):raise BackupError('backup_release_migrations_invalid')
    return {path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}

@contextmanager
def source_connection(dsn,*,before=None):
    """The backup login's read-only connection, inside one transaction. `before` is called with the server's major
    version once the connection is open and before the transaction begins (2.0.0-rc.2: the dump image's fetch)."""
    try:
        target=installation()['database_targets']['backup'];config=checked_config(dsn,target['host'],purpose='backup')
        config.update(sslmode='verify-full',sslrootcert=certifi.where(),channel_binding='require',connect_timeout=3,
            options='-c default_transaction_read_only=on -c lock_timeout=2000',prepare_threshold=None)
        with psycopg.connect(**config) as connection:
            if before is not None:before(connection.info.server_version//10000)
            with connection.transaction():yield connection,config
    except BackupError:raise
    except (StorageUnavailable,psycopg.Error):raise BackupError('backup_snapshot_unavailable') from None

def start_dump(config,snapshot):
    major=snapshot['postgres_major'];certificate=Path(config['sslrootcert']).resolve()
    if major not in IMAGES or not certificate.is_file():raise BackupError('backup_dump_tool_invalid')
    settings={'PGHOST':config['host'],'PGPORT':config.get('port','5432'),'PGDATABASE':config['dbname'],
        'PGUSER':config['user'],'PGPASSWORD':config['password'],'PGSSLMODE':'verify-full',
        'PGSSLROOTCERT':'/run/appointment-ca.pem','PGCHANNELBINDING':'require','PGCONNECT_TIMEOUT':'3',
        'PGOPTIONS':'-c default_transaction_read_only=on -c statement_timeout=120000 -c lock_timeout=2000'}
    args=DOCKER+['run','--rm','--read-only','--memory=256m','--cpus=1','--pids-limit=64',
        '--cap-drop=ALL','--security-opt=no-new-privileges','--mount','type=bind,src='+str(certificate)+',dst=/run/appointment-ca.pem,readonly']
    for name in settings:args+=['-e',name]
    args+=[IMAGES[major],'pg_dump','--format=custom','--compress=gzip:6','--schema=appointment_system',
        '--snapshot='+snapshot['snapshot'],'--no-owner','--no-privileges','--no-password','--lock-wait-timeout=2000']
    try:return subprocess.Popen(args,env=SAFE_ENV()|settings,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    except OSError:raise BackupError('backup_dump_start_failed') from None

# 2.0.0-rc.2 (fix D, the first live move, 18 Dec 2026): pg_dump of 2.0's schema took about 173 of its 240 seconds at the
# 0.2-second round trip from GitHub's runners to the Singapore databases (about 860 round trips), and a first-time image
# pull counted inside that timer. The dump's timer is now 600 seconds (the snapshot's idle limit, snapshot.py, is 660),
# and the pinned image is fetched before the snapshot is opened, with its own limit.
DUMP_TIMEOUT=600
PULL_TIMEOUT=300

def pull_image(major,*,timeout=PULL_TIMEOUT):
    """The pinned dump image of this major version present on this computer, fetched by its digest when it is not; run
    before the source snapshot is opened, so a first-time fetch counts against neither the snapshot nor the dump."""
    if type(major) is not int or major not in IMAGES:raise BackupError('backup_dump_tool_invalid')
    try:
        present=subprocess.run(DOCKER+['image','inspect',IMAGES[major]],env=SAFE_ENV(),stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=30)
        if present.returncode==0:return 'present'
        pulled=subprocess.run(DOCKER+['pull','--quiet',IMAGES[major]],env=SAFE_ENV(),stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=timeout)
    except (OSError,subprocess.SubprocessError):raise BackupError('backup_dump_image_unavailable') from None
    if pulled.returncode:raise BackupError('backup_dump_image_unavailable')
    return 'pulled'

def export_connection(connection,identity,ledger,tables,destination,recipient,binary,*,dump_factory):
    """Native proof may supply its labelled local dump process; serving cannot."""
    snapshot=capture(connection,identity,ledger,tables)
    process=dump_factory(snapshot);timer=threading.Timer(DUMP_TIMEOUT,stop,args=(process,));timer.start()
    try:
        encrypt(process.stdout,destination,recipient,binary)
        if process.wait(timeout=10):raise BackupError('backup_dump_failed')
        return snapshot
    except BackupError:
        Path(destination).unlink(missing_ok=True);raise
    except (OSError,subprocess.SubprocessError):
        Path(destination).unlink(missing_ok=True);raise BackupError('backup_dump_failed') from None
    finally:timer.cancel();process.stdout.close();stop(process);process.wait(timeout=10)

def export_age(dsn,identity,ledger,tables,destination,recipient,binary):
    with source_connection(dsn,before=pull_image) as (connection,config):
        return export_connection(connection,identity,ledger,tables,destination,recipient,binary,
            dump_factory=lambda snapshot:start_dump(config,snapshot))

class IsolatedPostgres:
    """Always a new owned container: no host DSN or arbitrary cleanup target."""
    def __init__(self,major):
        if type(major) is not int or major not in IMAGES:raise BackupError('backup_database_version_invalid')
        self.major=major;self.name='appointment-restore-'+secrets.token_hex(8);self.owner=secrets.token_hex(16)
        self.started=False

    def run(self,args,*,body=None,capture=False,timeout=30,limit=65536):
        try:
            result=subprocess.run(DOCKER+args,input=body,env=SAFE_ENV(),stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,timeout=timeout)
            if result.returncode or capture and len(result.stdout)>limit:raise BackupError('backup_restore_command_failed')
            return result.stdout if capture else None
        except (OSError,subprocess.SubprocessError):raise BackupError('backup_restore_command_failed') from None

    def query(self,statement):
        output=self.run(['exec','--user','postgres',self.name,'psql','-X','-U','postgres','-d','appointment_restore',
            '-v','ON_ERROR_STOP=1','-Atq','-c',statement],capture=True)
        return output.decode().strip()

    def __enter__(self):
        # 2.0.0-rc.2 (review S1): the pinned image fetched first, with its own limit (`pull_image`, its own code
        # `backup_dump_image_unavailable`), so a first-time fetch on a fresh runner (the daily validation's) never counts
        # against `docker run`'s 45 seconds. No container exists yet, so there is nothing to remove.
        pull_image(self.major)
        try:
            password=secrets.token_urlsafe(32)
            args=DOCKER+['run','--detach','--name',self.name,'--label',LABEL+'='+self.owner,'--network','none',
                '--user=postgres','--read-only','--memory=1g','--cpus=1','--pids-limit=128','--shm-size=64m',
                '--cap-drop=ALL','--security-opt=no-new-privileges',
                '--tmpfs','/tmp:rw,noexec,nosuid,size=1073741824,mode=1777',
                '--tmpfs','/var/run/postgresql:rw,noexec,nosuid,size=16777216,mode=1777',
                '-e','POSTGRES_PASSWORD','-e','POSTGRES_DB=appointment_restore','-e','PGDATA=/tmp/appointment-data',IMAGES[self.major]]
            created=subprocess.run(args,env=SAFE_ENV()|{'POSTGRES_PASSWORD':password},stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,timeout=45)
            if created.returncode:raise BackupError('backup_restore_start_failed')
            self.started=True;deadline=time.monotonic()+35
            while time.monotonic()<deadline:
                logs=self.run(['logs',self.name],capture=True,limit=262144)
                ready=subprocess.run(DOCKER+['exec',self.name,'pg_isready','-U','postgres','-d','appointment_restore'],
                    env=SAFE_ENV(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
                if b'init process complete' in logs and ready.returncode==0:break
                time.sleep(.25)
            else:raise BackupError('backup_restore_not_ready')
            self.query('CREATE EXTENSION btree_gist; CREATE ROLE appointment_system_owner NOLOGIN;')
            return self
        except (OSError,subprocess.SubprocessError):
            self.close();raise BackupError('backup_restore_start_failed') from None
        except BackupError:self.close();raise

    def close(self):
        inspected=subprocess.run(DOCKER+['inspect','--format','{{index .Config.Labels "'+LABEL+'"}}',self.name],
            env=SAFE_ENV(),capture_output=True,timeout=15)
        if inspected.returncode==0:
            if inspected.stdout.decode().strip()!=self.owner:raise BackupError('backup_restore_cleanup_refused')
            self.run(['rm','--force','--volumes',self.name])
        remaining=self.run(['ps','--all','--filter','name=^/'+self.name+'$','--format','{{.Names}}'],capture=True)
        if remaining:raise BackupError('backup_restore_cleanup_unconfirmed')
        self.started=False

    def __exit__(self,*_):self.close()

    def load(self,archive):
        """The authenticated archive restored into this container (2.0.0-rc.2, fix E). The decrypted dump is streamed
        into a file on the container's own tmpfs; its three sections are then restored in order (pre-data, data,
        post-data) through one psql session in one transaction that stops at the first error, as `pg_restore
        --single-transaction --exit-on-error` did. Only the pre-data section passes `without_neon_column_options`;
        rows are never filtered. Answers how many of Neon's own column options were left out; the file is deleted."""
        deadline=time.monotonic()+RESTORE_TIMEOUT
        try:
            process=subprocess.Popen(DOCKER+['exec','-i','--user','postgres',self.name,'sh','-c','umask 077 && cat >'+RESTORE_FILE],
                env=SAFE_ENV(),stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError:raise BackupError('backup_restore_command_failed') from None
        timer=threading.Timer(RESTORE_TIMEOUT,stop,args=(process,));timer.start()
        try:
            restore_stream(archive,process.stdin);process.stdin.close()
            if process.wait(timeout=10):raise BackupError('backup_restore_failed')
        finally:
            timer.cancel()
            if not process.stdin.closed:
                try:process.stdin.close()
                except OSError:pass
            stop(process);process.wait(timeout=10)
        schema,left_out=without_neon_column_options(self.section('pre-data',subprocess.PIPE,deadline))
        self.restore(schema,deadline)
        # The dump's copy leaves the container's memory before the check; after a failure the container goes whole.
        self.run(['exec','--user','postgres',self.name,'rm','-f',RESTORE_FILE])
        return left_out

    def section(self,name,stdout,deadline):
        """One section of the dump as SQL (`pg_restore -f -`, no owner, no privileges): answered as bytes when
        `stdout` is a pipe (bounded), else written straight into `stdout`. Any failure is `backup_restore_failed`."""
        remaining=deadline-time.monotonic()
        if remaining<=0:raise BackupError('backup_restore_failed')
        try:
            done=subprocess.run(DOCKER+['exec','--user','postgres',self.name,'pg_restore','--no-owner','--no-privileges',
                '--section='+name,'--file=-',RESTORE_FILE],env=SAFE_ENV(),stdout=stdout,stderr=subprocess.DEVNULL,timeout=remaining)
        except (OSError,subprocess.SubprocessError):raise BackupError('backup_restore_failed') from None
        if done.returncode or (stdout is subprocess.PIPE and len(done.stdout)>PRE_DATA_LIMIT):
            raise BackupError('backup_restore_failed')
        return done.stdout

    def restore(self,schema,deadline):
        """The three sections in one psql session: `--single-transaction` (BEGIN before, COMMIT after) and
        `ON_ERROR_STOP=1` (the first error ends the session and nothing is committed)."""
        try:
            session=subprocess.Popen(DOCKER+['exec','-i','--user','postgres',self.name,'psql','-X','-q','-U','postgres',
                '-d','appointment_restore','-v','ON_ERROR_STOP=1','--single-transaction','--file=-'],
                env=SAFE_ENV(),stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError:raise BackupError('backup_restore_command_failed') from None
        timer=threading.Timer(max(deadline-time.monotonic(),0),stop,args=(session,));timer.start()
        try:
            # The next section starts on a line of its own, whatever the schema's last line was.
            session.stdin.write(schema if schema.endswith(b'\n') or not schema else schema+b'\n');session.stdin.flush()
            for name in ('data','post-data'):self.section(name,session.stdin,deadline)
            session.stdin.close()
            if session.wait(timeout=max(deadline-time.monotonic(),1)):raise BackupError('backup_restore_failed')
        except (OSError,subprocess.SubprocessError):raise BackupError('backup_restore_failed') from None
        finally:
            timer.cancel()
            if not session.stdin.closed:
                try:session.stdin.close()
                except OSError:pass
            stop(session);session.wait(timeout=10)

# 2.0.0-rc.2 (fix E, the first live move, 18 Dec 2026): Neon's server keeps a column option of its own, `pg_attver`, on
# columns added after a project's creation (299 of them in that website's 2.0 schema), and pg_dump faithfully writes it:
# `ALTER TABLE ONLY appointment_system.bookings ALTER COLUMN resource_id SET (pg_attver=24705952);`. Its value is the
# server's write-ahead log position in bytes when the column was made, so any length up to 20 digits (a 64-bit
# position; review M1: 9 digits would end at about 0.93 GiB of the server's life). The pinned PostgreSQL 16
# in the restore container refuses it (`unrecognized parameter "pg_attver"`), so every Neon-made 2.0 dump failed its
# restore check. (The pinned PostgreSQL 18 keeps an option of that name on every column itself, its pg_dump leaves it
# out, and it accepts the statement while keeping its own value.) Exactly that statement, alone on its line, is left out
# of the pre-data section; any other column option and any other unknown option stay, and so does a pg_attver beside
# another option, which the server judges (16 refuses it). No migration of this package names pg_attver
# (tests/test_backup_neon_column_options.py), so the line cannot be part of a function body.
IDENTIFIER=rb'(?:[a-z_][a-z0-9_$]*|"(?:[^"]|"")+")'
NEON_COLUMN_OPTION=re.compile(rb'ALTER TABLE ONLY appointment_system\.'+IDENTIFIER+rb' ALTER COLUMN '+IDENTIFIER
                              +rb' SET \(pg_attver=[0-9]{1,20}\);')
RESTORE_FILE='/tmp/appointment-restore.dump'
RESTORE_TIMEOUT=240
PRE_DATA_LIMIT=64*1024*1024

def without_neon_column_options(pre_data):
    """(the pre-data SQL without Neon's own column-option statements, how many were left out); every other byte kept."""
    if type(pre_data) is not bytes:raise BackupError('backup_restore_failed')
    kept=[];left_out=0
    for line in pre_data.split(b'\n'):
        if NEON_COLUMN_OPTION.fullmatch(line):left_out+=1
        else:kept.append(line)
    return b'\n'.join(kept),left_out

# Chunk 04 (076, build map 11 section 3.6): a payment order may be on its person's own account or on the website's (holder
# `*`, RD-90); a receipt number is checked against its prefix's series (receipt counters by prefix and year).
INVARIANTS="""SELECT jsonb_build_object(
 'confirmed_without_matching_payment',(SELECT count(*) FROM appointment_system.bookings b
  WHERE b.state='confirmed' AND b.payment_method='online' AND NOT EXISTS(SELECT 1 FROM appointment_system.accepted_payments a
   JOIN appointment_system.payment_observations p ON p.id=a.observation_id
   WHERE a.booking_id=b.id AND p.amount_paise=b.amount_paise AND p.currency=b.currency AND p.status='captured')),
 'active_claim_wrong_state',(SELECT count(*) FROM appointment_system.slot_claims c JOIN appointment_system.bookings b ON b.id=c.booking_id
  WHERE c.released_at IS NULL AND b.state NOT IN ('held','confirmed')),
 'live_booking_missing_claim',(SELECT count(*) FROM appointment_system.bookings b WHERE b.state IN ('held','confirmed')
  AND NOT EXISTS(SELECT 1 FROM appointment_system.slot_claims c WHERE c.booking_id=b.id AND c.released_at IS NULL)),
 'overlapping_claims',(SELECT count(*) FROM appointment_system.slot_claims a JOIN appointment_system.slot_claims b ON a.id<b.id
  AND a.resource_id=b.resource_id AND a.released_at IS NULL AND b.released_at IS NULL AND tstzrange(a.starts_at,a.ends_at,'[)')&&tstzrange(b.starts_at,b.ends_at,'[)')),
 'foreign_context_pointer',(SELECT count(*) FROM appointment_system.checkout_contexts c JOIN appointment_system.bookings b ON b.id=c.active_checkout_id WHERE c.id<>b.context_id),
 'claim_resource_mismatch',(SELECT count(*) FROM appointment_system.slot_claims c JOIN appointment_system.bookings b ON b.id=c.booking_id WHERE c.resource_id<>b.resource_id),
 'booking_resource_mismatch',(SELECT count(*) FROM appointment_system.bookings b WHERE b.resource_id<>coalesce(b.service_snapshot->>'resource_id','default')),
 'clinic_payment_conflict',(SELECT count(*) FROM appointment_system.bookings b WHERE b.payment_method='at_clinic' AND
  (EXISTS(SELECT 1 FROM appointment_system.payment_orders p WHERE p.booking_id=b.id)
   OR EXISTS(SELECT 1 FROM appointment_system.accepted_payments p WHERE p.booking_id=b.id))),
 'unvalidated_constraints',(SELECT count(*) FROM pg_constraint WHERE connamespace='appointment_system'::regnamespace AND NOT convalidated),
 'provider_profile_mismatch',(SELECT count(*) FROM (SELECT item->>'id' AS provider_id FROM appointment_system.intake_settings s
  JOIN appointment_system.booking_policies p ON p.version=s.policy_version
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers' ELSE '[]'::jsonb END) item) listed
  FULL JOIN appointment_system.provider_profiles r USING(provider_id) WHERE listed.provider_id IS NULL OR r.provider_id IS NULL),
 'booking_not_on_provider',(SELECT count(*) FROM appointment_system.bookings b JOIN appointment_system.booking_policies p ON p.version=b.policy_version
  WHERE p.specification->'version'='3'::jsonb AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p.specification->'providers') item WHERE item->>'id'=b.resource_id)),
 'provider_shown_not_active',(SELECT count(*) FROM appointment_system.intake_settings s
  JOIN appointment_system.booking_policies p ON p.version=s.policy_version
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN p.specification->'version'='3'::jsonb THEN p.specification->'providers' ELSE '[]'::jsonb END) item
  WHERE item->'shown'='true'::jsonb AND item->>'status'<>'active'),
 'payment_order_not_hers',(SELECT count(*) FROM appointment_system.payment_orders o
  JOIN appointment_system.bookings b ON b.id=o.booking_id
  WHERE b.service_snapshot->'settings_version'='3'::jsonb AND NOT EXISTS(SELECT 1 FROM appointment_system.provider_payment_accounts a
   WHERE a.holder IN (b.resource_id,'*') AND a.merchant_id=o.merchant_id AND a.mode=o.mode AND a.credential_version=o.credential_version)),
 'direct_payment_conflict',(SELECT count(*) FROM appointment_system.bookings b
  WHERE (b.payment_method='direct' AND (EXISTS(SELECT 1 FROM appointment_system.payment_orders o WHERE o.booking_id=b.id)
    OR EXISTS(SELECT 1 FROM appointment_system.accepted_payments a WHERE a.booking_id=b.id)))
   OR (b.service_snapshot->'settings_version'='3'::jsonb AND b.service_snapshot#>>'{promise,payment}' IS DISTINCT FROM b.payment_method)),
 'booking_number_missing',(SELECT count(*) FROM appointment_system.bookings b
  WHERE b.service_snapshot->'settings_version'='3'::jsonb AND b.booking_number IS NULL),
 'receipt_number_out_of_sequence',(SELECT count(*) FROM appointment_system.bookings b
  LEFT JOIN appointment_system.receipt_counters c ON c.receipt_prefix=split_part(b.receipt_number,'/',1) AND c.financial_year=split_part(b.receipt_number,'/',2)
  WHERE b.receipt_number IS NOT NULL AND (c.receipt_prefix IS NULL OR split_part(b.receipt_number,'/',3)::integer>c.last_number)),
 'phone_grant_unbound',(SELECT count(*) FROM appointment_system.phone_code_grants g
  LEFT JOIN appointment_system.bookings b ON b.request_id=g.consumed_request
  WHERE g.consumed_request IS NOT NULL AND (b.id IS NULL OR (b.personal_erased_at IS NULL AND g.phone IS DISTINCT FROM coalesce(
   (SELECT r.previous_phone FROM appointment_system.receipt_recoveries r WHERE r.request_id=b.request_id AND r.previous_phone IS NOT NULL
    ORDER BY r.created_at,r.operation_id LIMIT 1),b.phone))))
  +(SELECT count(*) FROM appointment_system.bookings b
  WHERE b.payment_method='direct' AND b.service_snapshot->'settings_version'='3'::jsonb
   AND b.service_snapshot#>'{promise,phone_code}'='true'::jsonb AND b.personal_erased_at IS NULL
   AND b.created_at>clock_timestamp()-interval '366 days'
   AND NOT EXISTS(SELECT 1 FROM appointment_system.phone_code_grants g WHERE g.consumed_request=b.request_id))
);"""

def check_restored(target,identity,manifest,ledger):
    restored=unique_json(target.query("SELECT coalesce(jsonb_object_agg(version,sha256),'{}'::jsonb) FROM appointment_system.schema_migrations;"))
    if restored!=ledger:raise BackupError('backup_restored_migrations_mismatch')
    names=unique_json(target.query("SELECT jsonb_agg(n.nspname||'.'||c.relname ORDER BY c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='appointment_system' AND c.relkind IN ('r','p') AND NOT c.relispartition;"))
    if set(names)!=set(manifest['table_counts']):raise BackupError('backup_restored_relations_mismatch')
    # 2.0.0-rc.2 (fix C): every manifest table is counted in the restored database by one container call (one call per
    # table took 0.11-0.13 s each when idle and about 0.4 s under load, against the same 30-second budget); each count is
    # still the restored database's own and is compared with the manifest's exactly.
    deadline=time.monotonic()+30
    rows=[sql.SQL('({},(SELECT count(*) FROM {}.{}))').format(sql.Literal(table),sql.Identifier(table.split('.')[0]),
          sql.Identifier(table.split('.')[1])) for table in manifest['table_counts']]
    query=sql.SQL("SET statement_timeout='25s'; SELECT coalesce(jsonb_object_agg(t,n),'{{}}'::jsonb) FROM (VALUES {}) v(t,n)"
                  ).format(sql.SQL(',').join(rows)).as_string()
    restored_counts=unique_json(target.query(query))
    if time.monotonic()>deadline:raise BackupError('backup_restore_count_timeout')
    if (type(restored_counts) is not dict or set(restored_counts)!=set(manifest['table_counts'])
        or any(type(restored_counts[table]) is not int or restored_counts[table]!=count for table,count in manifest['table_counts'].items())):
        raise BackupError('backup_restore_counts_mismatch')
    invariants=unique_json(target.query(INVARIANTS))
    from .protocol import INVARIANT_NAMES
    if (type(invariants) is not dict or set(invariants)!=set(INVARIANT_NAMES)
        or any(type(n) is not int or n!=0 for n in invariants.values())):raise BackupError('backup_restored_invariants_failed')
    config=unique_json(target.query('SELECT appointment_system.control_snapshot();'))
    if (config['installation_id']!=identity.installation_id or config['project']!=identity.project or config['environment']!=identity.environment
        or config['restore_generation']!=manifest['restore_generation'] or config['generation_sequence']!=manifest['generation_sequence']):
        raise BackupError('backup_restored_identity_mismatch')
    target.query('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA appointment_system FROM PUBLIC; REVOKE ALL ON SCHEMA appointment_system FROM PUBLIC;')
    operation=str(uuid4())
    query=sql.SQL('SELECT appointment_system.control_restore_barrier({},{}::jsonb)').format(sql.Literal(operation),sql.Literal(canonical(config).decode())).as_string()
    recovered=unique_json(target.query(query))['snapshot']
    if (recovered['enabled'] is not False or recovered['restore_generation']==config['restore_generation']
        or int(recovered['generation_sequence'])!=int(config['generation_sequence'])+1
        or target.query('SELECT enabled OR requested_enabled FROM appointment_system.control_product_state WHERE singleton;')!='f'):
        raise BackupError('backup_restore_barrier_failed')
    return {'migration_count':len(ledger),'invariants_digest':digest(invariants),'restored_authority':'off_new_generation'}

def validate_archive(path,identity,manifest,private_identity,binary,ledger):
    checked(manifest,'database-export',identity)
    if manifest['migrations']!=ledger:raise BackupError('backup_release_migrations_mismatch')
    with authenticated_archive(path,private_identity,binary,manifest['archive_sha256'],manifest['archive_bytes']) as archive:
        with IsolatedPostgres(manifest['postgres_major']) as target:
            target.load(archive)
            return check_restored(target,identity,manifest,ledger)
