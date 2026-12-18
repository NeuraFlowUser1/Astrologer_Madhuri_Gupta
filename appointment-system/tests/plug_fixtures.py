"""Leases for SQL tests of kept behaviour (contract `docs/room-plug.md` §6, §9.1), all invented.

`provider_login(target)` declares and registers the provider login `abs_provider` on an owned test target;
`with_provider(declared)` adds that declaration to an installation a fixture configures again before every test.
`install(target, declared, document)` configures the installation a module needs whatever another module left on the same
target, and `standard(target)` puts back the one most modules declare (see `install`).
`lease(target, *, role, provider=None, fresh=True)` writes, directly and as the database owner, an open lease and its
session row (a company session of the role's identity in owner scope, a provider session of method `plug` in provider
scope), as `plug_open` would leave them for a room session that started a minute ago. It answers what the plug hands
the engine: `(session digest, CSRF hash, client, place)`. A stale lease (`fresh=False`) belongs to a room session that
started twenty minutes ago and has not been used since, so its freshness has lapsed while it stays alive. A client
lease keeps the key's effective features as `plug_open` leaves them (065, security review L3): by default every feature
(a key with every row On), or the given `features`; the master's lease has none.
"""
from copy import deepcopy
from uuid import uuid4

from tools.checks.sql_target import literal

CLIENT = '123456789-syntheticclient.apps.googleusercontent.com'
IDENTITIES = {'master': 'plug-team', 'client_owner': 'plug-client'}


def provider_target(login='abs_provider'):
    return {'host': 'localhost', 'database': 'postgres', 'role': login, 'port': 5432, 'pooling': False}


def with_provider(declared, login='abs_provider'):
    """A declared installation that also declares the provider login (for fixtures that configure the installation
    again before every test: the engine refuses a changed declaration)."""
    result = deepcopy(declared)
    result['database_targets']['provider'] = provider_target(login)
    return result


def provider_login(target, login='abs_provider'):
    """The installation declares the provider login (added to the saved declaration when it is missing) and the
    login is made and registered (purpose `provider`)."""
    target.sql('UPDATE appointment_system.installation SET specification=jsonb_set(specification,'
               "'{database_targets,provider}'," + literal(provider_target(login)) + '::jsonb) WHERE singleton '
               "AND NOT specification->'database_targets' ? 'provider';")
    target.scalar('SELECT appointment_system.provision_login(' + literal(login) + ",'provider');")
    return login


def standard_declaration():
    """The installation most test modules declare: the test installation with the web login's own role."""
    from .fixtures import installation
    declared = installation()
    declared['database_targets']['web']['role'] = 'appointment_system_web'
    return declared


def install(target, declared, document):
    """`configure_installation(declared, document)` on a shared owned target, whatever an earlier module left there.

    The engine refuses, on purpose, to replace a saved installation's declaration ("installation identity cannot be
    replaced"), keeps the first saved document on a repeat run, and never goes back from format 3; modules declare
    different installations (the provider login, calendar maps) and documents, so the module that ran first decided
    for every later one. Here, as the database owner, the saved declaration is written to this module's own (as
    `test_sql_private_calendars` reconstructs one), this module's document becomes the saved one with fresh provider
    rows (as `sql_settings_v3.SettingsV3Fixture.use` and `forget_format_3` arrange it), the booking switch is on with no
    unfinished restore (as `test_sql_company.CompanyFixture` does), and the plug is open with no session cutoff or key
    rotation due. Then the engine's own `configure_installation` runs. Answers the engine's answer."""
    spec = literal(declared) + '::jsonb'
    version = 'appointment_system.settings_digest(' + literal(document) + '::jsonb)'
    target.sql(
        'UPDATE appointment_system.installation SET specification=' + spec + ' WHERE singleton AND specification IS '
        'DISTINCT FROM ' + spec + ';'
        "DO $use$ BEGIN IF EXISTS(SELECT 1 FROM appointment_system.intake_settings WHERE singleton AND policy_version<>"
        + version + ') THEN TRUNCATE appointment_system.provider_profiles CASCADE;'
        'INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' + version + ',' +
        literal(document) + '::jsonb) ON CONFLICT DO NOTHING;'
        'UPDATE appointment_system.intake_settings SET policy_version=' + version + ' WHERE singleton; END IF; END $use$;'
        'TRUNCATE appointment_system.control_restore_operations CASCADE;'
        'UPDATE appointment_system.control_product_state SET winning_operation=NULL,enabled=true,requested_enabled=true;'
        'DELETE FROM appointment_system.control_command_progress;DELETE FROM appointment_system.control_publications;'
        'DELETE FROM appointment_system.control_operations;'
        'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL,'
        'sessions_after=NULL,rotation_due_since=NULL,shut_kids=NULL;')
    return target.scalar('SELECT appointment_system.configure_installation(' + spec + ',' + literal(document) +
                         '::jsonb,true);')


def standard(target):
    """Puts back the standard installation and the standard test document, for the modules that run after this one:
    the format 3 twin of `fixtures.business()` (chunk 03, lane VR: versions 1 and 2 leave the engine, plan §8)."""
    from .format_3_twin import business_3
    return install(target, standard_declaration(), business_3())


def _digest():
    return uuid4().hex + uuid4().hex


def lease(target, *, role, provider=None, fresh=True, sub=None, sid=None, features=None):
    """An open lease and its session row; `(session, csrf, client, place)`."""
    from appointment_system.plug_catalogue import FEATURES, effective
    if role not in ('master', 'client_owner', 'client_staff') or (role == 'client_staff') != (provider is not None):
        raise ValueError('A role, and a provider for client staff only.')
    if role == 'master' and features is not None:
        raise ValueError('The master\'s lease has no features.')
    kept = None if role == 'master' else sorted(effective(tuple(sorted(FEATURES if features is None else features))))
    target.scalar('SELECT appointment_system.plug_provision_identities();')
    sub, sid = sub or str(uuid4()), sid or _digest()
    session, csrf = _digest(), _digest()
    started = "clock_timestamp()-interval '1 minute'" if fresh else "clock_timestamp()-interval '20 minutes'"
    owner = role != 'client_staff'
    statement = (
        'WITH t AS (SELECT ' + started + " AS sst), made AS (INSERT INTO appointment_system.plug_leases(sid,sub,role,"
        'provider_id,scope,identity,session_digest,sst,sxp,created_at,ends_at,last_used_at,fresh_until,features) '
        'SELECT ' + ','.join((literal(sid), literal(sub), literal(role), literal(provider),
                               literal('owner' if owner else 'provider'), literal(IDENTITIES.get(role)),
                               literal(session))) +
        ",t.sst,t.sst+interval '8 hours',clock_timestamp(),t.sst+interval '8 hours',clock_timestamp(),"
        "t.sst+interval '10 minutes'," + ('NULL' if kept is None else
                                          'ARRAY[' + ','.join(literal(name) for name in kept) + ']::text[]') +
        ' FROM t RETURNING *) ')
    if owner:
        statement += (
            'INSERT INTO appointment_system.control_company_sessions(token_hash,subject,csrf_hash,restore_generation,'
            'created_at,expires_at,fresh_until,credential_revision,last_used_at,device_label,source_digest) '
            'SELECT made.session_digest,made.identity,' + literal(csrf) + ',p.restore_generation,made.sst,made.ends_at,'
            "made.fresh_until,1,made.last_used_at,'plug',encode(sha256(convert_to('plug-lease:'||made.id::text,'UTF8')),'hex') "
            'FROM made,appointment_system.control_product_state p WHERE p.singleton;')
    else:
        statement += (
            'INSERT INTO appointment_system.provider_sessions(token_digest,provider_id,csrf_hash,method,code_only,'
            'must_set_password,restore_generation,credential_revision,created_at,expires_at,fresh_until,last_used_at,'
            'device_label,source_digest) SELECT made.session_digest,made.provider_id,' + literal(csrf) +
            ",'plug',true,false,p.restore_generation,1,made.sst,made.ends_at,made.fresh_until,made.last_used_at,'plug',"
            "encode(sha256(convert_to('plug-lease:'||made.id::text,'UTF8')),'hex') "
            'FROM made,appointment_system.control_product_state p WHERE p.singleton;')
    target.sql(statement)
    origin = target.scalar("SELECT appointment_system.installation_value('origin');")
    if owner:
        return session, csrf, CLIENT, origin + '/company/booking-support'
    return session, csrf, 'provider', origin + '/studio'
