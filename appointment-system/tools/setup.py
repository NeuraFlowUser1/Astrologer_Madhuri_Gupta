"""First installation and company enrolment; never invoked by the web host.

Version 2.0 keeps no human password (contract `docs/room-plug.md` §6, §22): people sign in at the room, which reaches
this website only through the plug. `enroll-company` makes the installation's two company identities the plug's
leases use (`plug-team` for the team, `plug-client` for the client owner) through 062's `plug_provision_identities()`:
no password, no set-up link, nothing asked and nothing secret printed. Running it again changes nothing. `initialize`
also approves the five removal policies (`tools.privacy.approve_all`, chunk 04 D7), so the daily removal after the
backup works from the first day.

`bind-worker` (2.0.0-rc.2) binds the website's worker to this installed release: as the owner login, after the check
that the stored installation is this one, `configure_worker_release` with the package's own content digest (the value
the website and the worker's `BOOKING_RELEASE_DIGEST` carry), only when `worker_release` does not already name it.
Until then every worker run answers `release_mismatch`. Running it again changes nothing.

`change-address --origin <new address> [--alias <address>]...` (chunk 04 item D3) moves the installation to a new website
address after installation: as the maintenance login, migration 082's `operator_change_address` replaces the stored
installation with the same one whose address and aliases alone are new; then `appointment-settings/project.json` gets the
same two members, and the answer lists everything outside the database that names the address (`follow`), each with its
new value. Running it again changes nothing in the database and prints the list again. Runbook:
`docs/change-of-address.md`.
"""
import argparse
from contextlib import contextmanager
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# Direct invocation is supported on Windows and Linux without global imports.
# The installed script is always tools/setup.py inside its complete copy.
_entry=Path(__file__).absolute()
if any(path.is_symlink() for path in (_entry,*_entry.parents)):
    raise SystemExit('Contained setup links are forbidden.')
_root=_entry.parents[1]
sys.path[:0]=[str(_root),str(_root/'engine')]

from psycopg.types.json import Jsonb
from appointment_system.settings import Installation,BusinessSettings


class SetupError(Exception):
    pass


@contextmanager
def owner(connection,installation):
    if not isinstance(installation,Installation) or not connection.autocommit:
        raise SetupError('setup_target_invalid')
    target=installation.document['database_targets'].get('migration')
    if target is None:raise SetupError('setup_target_invalid')
    from appointment_system import site_purge
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
        connection.execute('SELECT pg_advisory_xact_lock(83124,5)')
        connection.execute('SELECT pg_advisory_xact_lock(83124,4)')
        actual=connection.execute("SELECT current_database(),session_user,pg_has_role(session_user,'appointment_system_owner','MEMBER')").fetchone()
        if actual!=(target['database'],target['role'],True):raise SetupError('setup_owner_required')
        yield
        # S16: the revision this owner transaction left for the page-clearing call, read before the commit.
        revision=site_purge.pending(connection)
    # After the commit (every team tool's owner step passes here): the website clears its pages once.
    site_purge.committed(revision)


def stored_revision(connection):
    """The read's stored revision, or None before the schema has the read (install-schema's before and after)."""
    if not connection.execute("SELECT to_regclass('appointment_system.public_read_state') IS NOT NULL").fetchone()[0]:return None
    row=connection.execute('SELECT revision FROM appointment_system.public_read_state WHERE singleton').fetchone()
    return row[0] if row else None


def installed(connection,installation):
    row=connection.execute('SELECT specification FROM appointment_system.installation WHERE singleton').fetchone()
    if row is None or row[0]!=installation.document:raise SetupError('setup_installation_mismatch')


def initialize(connection,installation,business):
    if not isinstance(business,BusinessSettings):raise SetupError('setup_business_invalid')
    with owner(connection,installation):
        previous=connection.execute('SELECT specification FROM appointment_system.installation WHERE singleton').fetchone()
        if previous is not None:
            installed(connection,installation)
            return {'status':'existing','changed':False}
        connection.execute('SELECT appointment_system.configure_installation(%s,%s,false)',
            (Jsonb(installation.document),Jsonb(business.document)))
        # Chunk 04 D7: the five removal policies approved in the same owner transaction (as the move tool's step 5),
        # so the daily removal after the backup works from the first day; every record is kept at least 366 days.
        from tools.privacy import approve_all
        approve_all(connection)
        return {'status':'initialized','booking_enabled':False,'changed':True}



def configure_resource_calendars(connection,installation,*,expected_profile,expected_worker,new_worker):
    """Atomically fence an idle old release before adding private calendar work.

    The caller prepares and verifies the complete new app/worker first. This is
    an owner setup operation, never a web endpoint or a reset of live work.
    """
    from appointment_system.serialization import fingerprint
    if (not isinstance(installation,Installation) or not installation.document.get('resource_calendars')
        or any(type(value) is not str or not re.fullmatch(r'[a-f0-9]{64}',value)
               for value in (expected_profile,expected_worker,new_worker))):
        raise SetupError('setup_calendar_cutover_invalid')
    with owner(connection,installation):
        saved=connection.execute('SELECT specification FROM appointment_system.installation WHERE singleton FOR UPDATE').fetchone()
        state=connection.execute('SELECT enabled,requested_enabled FROM appointment_system.control_product_state WHERE singleton FOR UPDATE').fetchone()
        worker=connection.execute('SELECT release_digest,active_run,active_until FROM appointment_system.worker_release WHERE singleton FOR UPDATE').fetchone()
        if saved is None or fingerprint(saved[0])!=expected_profile:
            raise SetupError('setup_installation_changed')
        target=installation.document
        if {k:v for k,v in saved[0].items() if k!='resource_calendars'}!={k:v for k,v in target.items() if k!='resource_calendars'}:
            raise SetupError('setup_installation_mismatch')
        if state!=(False,False):raise SetupError('setup_booking_must_be_closed')
        if worker is None or worker[0]!=expected_worker:raise SetupError('setup_worker_release_changed')
        if worker[1:]!=(None,None):raise SetupError('setup_worker_busy')
        busy=connection.execute("""SELECT
         EXISTS(SELECT 1 FROM appointment_system.delivery_jobs WHERE lease_expires_at>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.enquiry_delivery_jobs WHERE lease_expires_at>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.booking_verification_mail WHERE lease_expires_at>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.provider_inbox WHERE lease_expires_at>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.payment_orders WHERE lease_expires_at>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.payment_cases WHERE financial_lease_until>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.google_resource_grants WHERE refresh_lease_until>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.google_connections WHERE refresh_lease_until>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.google_workbooks WHERE lease_until>clock_timestamp()) OR
         EXISTS(SELECT 1 FROM appointment_system.control_publications WHERE lease_until>clock_timestamp())""").fetchone()[0]
        if busy:raise SetupError('setup_delivery_busy')
        connection.execute('SELECT appointment_system.configure_worker_release(%s)',(new_worker,))
        result=connection.execute('SELECT appointment_system.configure_resource_calendars(%s,%s)',
            (expected_profile,Jsonb(target['resource_calendars']))).fetchone()[0]
        if result.get('profile_digest')!=fingerprint(target):raise SetupError('setup_installation_mismatch')
        installed(connection,installation)
        return {'status':'calendars_configured','profile_digest':result['profile_digest'],'worker_digest':new_worker,'booking_enabled':False}


def register(connection,installation):
    """Register declared existing provider-created logins without rotating passwords."""
    with owner(connection,installation):
        installed(connection,installation)
        targets=installation.document['database_targets']
        purposes=tuple(name for name in ('web','staff','worker','company','backup','maintenance','journal','public_read','provider') if name in targets)
        for purpose in purposes:
            declared=targets[purpose]
            row=connection.execute('SELECT rolcanlogin FROM pg_roles WHERE rolname=%s',(declared['role'],)).fetchone()
            if row!=(True,):raise SetupError('setup_database_login_missing')
            previous=connection.execute('SELECT purpose,installation_id::text,environment,writer_contract,enabled FROM appointment_system.caller_logins WHERE login_role=%s',(declared['role'],)).fetchone()
            expected=(purpose,installation.installation_id,installation.document['environment'],1,True)
            if previous is not None and previous!=expected:raise SetupError('setup_database_login_requires_review')
        for purpose in purposes:
            accepted=connection.execute('SELECT appointment_system.provision_login(%s,%s)',
                (targets[purpose]['role'],purpose)).fetchone()
            if accepted!=(True,):raise SetupError('setup_database_login_rejected')
        return {'status':'registered','purposes':list(purposes),'passwords_changed':False}


# `bind-worker` (2.0.0-rc.2, RD-176): the worker's every run starts with `begin_recovery_run`, which answers
# `release_mismatch` until `worker_release` names the release the worker and the website run; only the schema owner's
# `configure_worker_release` writes that row.
WORKER_RELEASE='SELECT release_digest FROM appointment_system.worker_release WHERE singleton FOR UPDATE'
DIGEST=re.compile(r'[a-f0-9]{64}')


def bind_worker(connection,installation,digest):
    """`bind-worker`: the worker bound to the installed package's own content digest, inside the owner step after the
    installation check. A row that already names it is left alone (`configure_worker_release` also ends the worker's
    active run); the answer says how the row stood before: absent, same or other."""
    if not isinstance(digest,str) or DIGEST.fullmatch(digest) is None:raise SetupError('setup_release_invalid')
    with owner(connection,installation):
        installed(connection,installation)
        row=connection.execute(WORKER_RELEASE).fetchone()
        before='absent' if row is None else 'same' if row[0]==digest else 'other'
        if before!='same':connection.execute('SELECT appointment_system.configure_worker_release(%s)',(digest,))
    return {'status':'bound','before':before,'changed':before!='same','release_digest':digest}


def enroll(connection,installation):
    """`enroll-company`: the two company identities, made once (062's `plug_provision_identities`)."""
    with owner(connection,installation):
        installed(connection,installation)
        made=connection.execute('SELECT appointment_system.plug_provision_identities()').fetchone()[0]
    return {'status':'enrolled','changed':made['made']>0,'identities':['plug-team','plug-client']}


# `change-address`: 082's refusals as this command's codes.
ADDRESS_REFUSALS={'invalid installation settings':'setup_address_invalid',
                  'installation changed':'setup_installation_changed',
                  'installation identity cannot be replaced':'setup_installation_mismatch',
                  'installation is missing':'setup_installation_missing'}
# Where a website mounts its page-clearing endpoint unless its BOOKING_SITE_PURGE_URL says otherwise
# (`docs/contained-setup.md`, the host's protected values).
PURGE_PATH='/site/clear-pages'


@contextmanager
def maintenance_connection(dsn,installation):
    """The maintenance login, 082's one caller, as every team tool connects (verify-full TLS, channel binding, the
    declared host); only for the installation this process loaded."""
    from appointment_system.configuration import installation as configured
    if configured()!=installation.document:raise SetupError('setup_installation_mismatch')
    target=installation.document['database_targets'].get('maintenance')
    if target is None:raise SetupError('setup_target_invalid')
    import certifi,psycopg
    from appointment_system.connection import checked_config,StorageUnavailable
    try:
        config=checked_config(dsn,target['host'],purpose='maintenance')
        config.update(sslmode='verify-full',sslrootcert=certifi.where(),channel_binding='require',
                      connect_timeout=3,prepare_threshold=None,autocommit=True)
        connection=psycopg.connect(**config)
    except (StorageUnavailable,psycopg.Error):raise SetupError('setup_connection_unavailable') from None
    with connection:yield connection


def follow_list(old_origin,origin,aliases,purge_url=''):
    """Everything outside the database that names the website's address, each with its new value, in the order of
    `docs/change-of-address.md`. The page-clearing address keeps its path when it was on the old address."""
    path=purge_url[len(old_origin):] if purge_url.startswith(old_origin+'/') else PURGE_PATH
    hosts=', '.join(address.split('://',1)[1] for address in [origin,*aliases])
    return [
        'appointment-settings/project.json: rewritten by this command; commit it and publish the website again',
        'PUBLIC_READ_ORIGIN = '+origin,
        'SITE_URL = '+origin,
        'BOOKING_SITE_PURGE_URL = '+origin+path,
        "the worker's BOOKING_PUBLIC_ORIGIN = "+origin+': prepare the worker again (tools/install/worker.py) and publish '
        'it; booking follows once the worker has published the state with the new address',
        "Turnstile's hostnames: "+hosts,
        "Razorpay's webhook address: "+origin+'/api/webhooks/razorpay',
        "Resend's webhook address: "+origin+'/api/webhooks/resend',
        "Google's approval addresses: redirect "+origin+'/api/company/resources/callback, JavaScript origin '+origin,
        "MSG91's report webhook address (one for WhatsApp and SMS): "+origin+'/api/webhooks/msg91, with the same '
        'X-Booking-Webhook-Key header',
        'a new message pack with site = '+origin+', loaded with tools/messages.py load',
        'WhatsApp templates with a link button: the link on '+origin+', approved again',
        "the SMS registry's URL whitelist: "+hosts,
        'the old address forwards to the new: keep '+old_origin.split('://',1)[1]+" on the website's hosting; the "
        "website's own guard answers 308 to the same path on "+origin,
        "the room's record of this website: "+origin,
    ]


def _rewrite(path,origin,aliases):
    """The committed project file with only its address and aliases changed; False when it already has them."""
    from appointment_system.serialization import decode
    path=Path(path);document=decode(path.read_bytes())
    if (document.get('origin'),document.get('aliases'))==(origin,aliases):return False
    body=(json.dumps(dict(document,origin=origin,aliases=aliases),indent=2,sort_keys=True,ensure_ascii=False)+'\n').encode('utf-8')
    descriptor,temporary=tempfile.mkstemp(prefix='.appointment-settings-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'wb') as stream:
            stream.write(body);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:Path(temporary).unlink(missing_ok=True)
    if path.read_bytes()!=body:raise SetupError('setup_project_file_unverified')
    return True


def change_address(connection,installation,project_file,origin,aliases,*,purge_url=''):
    """`change-address`: the Python twin first (`address_change`, the installer's own checks), then 082 on the
    maintenance login in one transaction, the page-clearing call after its commit (S16), then the project file."""
    import psycopg
    from psycopg.types.json import Jsonb
    from appointment_system import site_purge
    from appointment_system.address_change import address_change
    old=installation.document
    answer=address_change(old,old,origin,aliases)
    if answer in ADDRESS_REFUSALS:raise SetupError(ADDRESS_REFUSALS[answer])
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
        try:
            result=connection.execute('SELECT appointment_system.operator_change_address(%s,%s,%s)',
                                      (Jsonb(old),origin,Jsonb(aliases))).fetchone()[0]
        except psycopg.Error as error:
            message=getattr(getattr(error,'diag',None),'message_primary',None)
            if message in ADDRESS_REFUSALS:raise SetupError(ADDRESS_REFUSALS[message]) from None
            raise
        revision=site_purge.pending(connection)
    site_purge.committed(revision)
    written=_rewrite(project_file,origin,aliases)
    return {'status':'address_changed' if result['changed'] else 'address_unchanged','changed':result['changed'],
            'origin':origin,'aliases':aliases,'project_file_written':written,
            'follow':follow_list(old['origin'],origin,aliases,purge_url)}


def main(argv=None,environment=None):
    parser=argparse.ArgumentParser(description='Configure this contained booking installation; secrets are never command arguments or printed.')
    parser.add_argument('action',choices=('install-schema','initialize','register-logins','enroll-company','bind-worker','change-address'))
    parser.add_argument('--origin',help='change-address: the website\'s new address, https:// and the host only')
    parser.add_argument('--alias',action='append',default=[],help='change-address: another address of the same website (repeat for each)')
    args=parser.parse_args(argv)
    address=args.action=='change-address'
    if address!=(args.origin is not None) or (args.alias and not address):
        parser.error('--origin (required) and --alias belong to change-address only')
    source=dict(os.environ if environment is None else environment)
    try:
        from appointment_system.runtime import operator_release
        from appointment_system.configuration import load
        from tools.install.package import DevelopmentHostingRefused
        # The strict check; D-116's value is refused wherever it is present (its relaxation ended with 2.0.0-rc.2).
        login='BOOKING_MAINTENANCE_DATABASE_URL' if address else 'BOOKING_MIGRATION_DATABASE_URL'
        urls=[source.get(login,'')]
        try:
            root,digest=operator_release(source);profile=load(root.parent/'appointment-settings/project.json')
        except DevelopmentHostingRefused:raise SetupError('setup_development_hosting_refused') from None
        # The page-clearing call (S16) after each committed change of the read; off unless both values are set.
        from appointment_system import site_purge
        site_purge.configure(source)
        if address:
            with maintenance_connection(urls[0],profile.installation) as connection:
                result=change_address(connection,profile.installation,root.parent/'appointment-settings/project.json',
                                      args.origin,args.alias,purge_url=source.get(site_purge.URL_NAME,''))
        else:
            from tools.install.connections import migration_connection
            with migration_connection(urls[0],profile.installation) as connection:
                if args.action=='install-schema':
                    target=profile.installation.document['database_targets']['migration']
                    actual=connection.execute('SELECT current_database(),session_user').fetchone()
                    if actual!=(target['database'],target['role']):raise SetupError('setup_target_invalid')
                    from appointment_system.migrate import apply
                    # A migration may recompute the read (S16): its stored revision before and after decides the clear.
                    before=stored_revision(connection) if site_purge.current() is not None else None
                    apply(connection);result={'status':'schema_verified'}
                    if site_purge.current() is not None:
                        after=stored_revision(connection)
                        if after!=before:site_purge.committed(after)
                elif args.action=='initialize':result=initialize(connection,profile.installation,profile.initial_business)
                elif args.action=='register-logins':result=register(connection,profile.installation)
                elif args.action=='bind-worker':result=bind_worker(connection,profile.installation,digest)
                else:result=enroll(connection,profile.installation)
        print(json.dumps({'project':profile.installation.document['project_id'],'action':args.action,**result},sort_keys=True))
        return 0
    except (KeyboardInterrupt,EOFError):
        print('Setup cancelled.',file=sys.stderr);return 1
    except Exception as error:
        code=str(error) if isinstance(error,SetupError) else 'setup_failed'
        print(json.dumps({'status':'failed','code':code}),file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
