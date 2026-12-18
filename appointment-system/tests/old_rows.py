"""Old rows written directly: what 1.x engines and the retired hand-over left in a database, made as they made it.

Chunk 03 (MR-13; build map rows VP-3 and VP-5): versions 1 and 2 and the hand-over tools are gone from 2.0, but the live
websites keep the rows they made. A test of a rule over those rows writes them here, as the database owner, through
`jsonb_populate_record` (never through a save, a checkout or a retired tool), on a database whose saved document is
format 3, the state of a moved website. Each shape names the code that made it at `1dbc250` and how it was captured
(the capture is kept with the release's build records, not shipped). Values that named a real website are replaced
by neutral ones the same constraints accept.

Shared: lanes VR and X add their own shapes (the 1.x bookings of plan section 8.2) beside these. Lane X2's shapes are
captured files in `tests/fixtures/old-rows/`, written by `OldRows` (below; map rows V-8, VP-7).
"""
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from .fixtures import installation
from .format_3_twin import business_3

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
SHAPES = Path(__file__).resolve().parent / 'fixtures' / 'old-rows'


def _admin(target, database='postgres'):
    return psycopg.connect(host=target.native_socket(), dbname=database, user='postgres', autocommit=True)


def template(target, prefix):
    """A new database with every migration recorded, the fixture installation and the format 3 twin saved with the
    booking switch off (as a move leaves it), and a login for every declared purpose. Its installation also declares
    the migration login (this connection's `postgres`, as the hand-over's own proofs declared it), the one login that
    may write historical rows while a hand-over is fenced (migration 007). Copy it with `database`."""
    target.check_owned()
    name = prefix + '_template_' + uuid4().hex[:12]
    with closing(_admin(target)) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        with closing(_admin(target, name)) as connection:
            for path in sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')):
                connection.execute(path.read_text(), prepare=False)
                connection.execute('INSERT INTO appointment_system.schema_migrations(version,sha256) VALUES(%s,%s)',
                                   (path.name, hashlib.sha256(path.read_bytes()).hexdigest()))
            profile = installation()
            for declared in profile['database_targets'].values():
                declared['database'] = name
            logins = dict(profile['database_targets'])
            profile['database_targets']['migration'] = dict(logins['web'], role='postgres', pooling=False)
            connection.execute('SELECT appointment_system.configure_installation(%s,%s,false)',
                               (Jsonb(profile), Jsonb(business_3())))
            for purpose, declared in logins.items():
                connection.execute('SELECT appointment_system.provision_login(%s,%s)', (declared['role'], purpose))
    except BaseException:
        drop(target, name)
        raise
    return name


def database(target, source, prefix):
    """A fresh copy of a `template` database, its saved declaration naming the copy (written as the database owner,
    as `plug_fixtures.install` writes a saved declaration); the caller drops it with `drop`."""
    name = prefix + '_' + uuid4().hex[:12]
    with closing(_admin(target)) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {}').format(sql.Identifier(name), sql.Identifier(source)))
    try:
        with closing(_admin(target, name)) as connection:
            declared = connection.execute('SELECT specification FROM appointment_system.installation WHERE singleton').fetchone()[0]
            for login in declared['database_targets'].values():
                login['database'] = name
            connection.execute('UPDATE appointment_system.installation SET specification=%s WHERE singleton', (Jsonb(declared),))
    except BaseException:
        drop(target, name)
        raise
    return name


def drop(target, name):
    with closing(_admin(target)) as admin:
        admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


def write(connection, table, rows, schema='appointment_system'):
    """Each row as the hand-over's `insert` wrote it: its own columns only (the rest take their defaults)."""
    relation = sql.Identifier(schema, table)
    for row in rows:
        fields = sql.SQL(',').join(map(sql.Identifier, sorted(row)))
        connection.execute(sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_record(NULL::{},%s)').format(
            relation, fields, fields, relation), (Jsonb(row),))


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def manifest(tables):
    """The hand-over's verification manifest over `{table: (key fields, rows)}` and its digest, computed as
    `tools/conversion/verification.py` `capture` and `verify` computed them (checked equal offline)."""
    value = {}
    for table, (fields, rows) in sorted(tables.items()):
        value[table] = {'fields': list(fields), 'keys': [{field: row[field] for field in fields} for row in rows],
                        'count': len(rows),
                        'sha256': hashlib.sha256(_canonical(sorted(_canonical(row).decode() for row in rows))).hexdigest()}
    return value, hashlib.sha256(_canonical(value)).hexdigest()


# A pre-1.0 database's retained enquiry source (the native layout `legacy-004-31`: its own tables, unchanged by the
# hand-over, kept beside the canonical copy for the comparison and erased only by an approved privacy completion,
# migration 028). The two tables as that layout made them (`tests/legacy_schema/004/023_contact_intake.sql` and
# `024_contact_delivery.sql` at 1dbc250), under a neutral schema and writer name.
RETAINED_SCHEMA = 'retained_booking'
RETAINED_WRITER = 'retained_booking_web'
RETAINED_RUNTIME = 'retained_booking_runtime'
RETAINED_LAYOUT = 'legacy-004-31'
_ROLES = '''
DO $roles$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='retained_booking_runtime') THEN CREATE ROLE retained_booking_runtime NOLOGIN; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='retained_booking_web') THEN CREATE ROLE retained_booking_web LOGIN; END IF;
END $roles$;
GRANT retained_booking_runtime TO retained_booking_web;
'''
_SOURCE = '''
CREATE SCHEMA retained_booking;
CREATE TABLE retained_booking.enquiries (
 request_id uuid PRIMARY KEY,
 email_key text NOT NULL CHECK(email_key ~ '^[a-f0-9]{64}$'),
 receipt_digest text NOT NULL CHECK(receipt_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 generation integer NOT NULL DEFAULT 1 CHECK(generation BETWEEN 1 AND 3),
 code_digest text CHECK(code_digest ~ '^[a-f0-9]{64}$'),
 code_ciphertext text CHECK(length(code_ciphertext) BETWEEN 100 AND 8192),
 code_expires_at timestamptz NOT NULL,
 resend_after timestamptz NOT NULL,
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 verified_at timestamptz,
 receipt_expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '24 hours',
 CHECK((code_digest IS NULL)=(code_ciphertext IS NULL)),
 CHECK(verified_at IS NULL OR (code_digest IS NULL AND code_ciphertext IS NULL))
);
CREATE TABLE retained_booking.enquiry_delivery_jobs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 request_id uuid NOT NULL REFERENCES retained_booking.enquiries(request_id),
 kind text NOT NULL CHECK(kind IN ('verification','acknowledgement','practice_notice','client_sheet','agency_sheet')),
 generation integer NOT NULL CHECK(generation BETWEEN 0 AND 3),
 state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','accepted','done','uncertain','failed','attention','expired','suppressed')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 deadline_at timestamptz NOT NULL,
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
 lease_token uuid,lease_expires_at timestamptz,
 first_attempt_at timestamptz,provider_id text,last_error_code text,
 UNIQUE(request_id,kind,generation),
 CHECK((kind='verification' AND generation>0) OR (kind<>'verification' AND generation=0))
);
ALTER TABLE retained_booking.enquiry_delivery_jobs ADD COLUMN destination text;
ALTER TABLE retained_booking.enquiry_delivery_jobs ADD COLUMN message_ciphertext text CHECK(length(message_ciphertext) BETWEEN 100 AND 32768);
ALTER TABLE retained_booking.enquiry_delivery_jobs ADD COLUMN message_digest text CHECK(message_digest ~ '^[a-f0-9]{64}$');
ALTER TABLE retained_booking.enquiry_delivery_jobs ADD COLUMN template_version integer NOT NULL DEFAULT 1 CHECK(template_version=1);
GRANT USAGE ON SCHEMA retained_booking TO retained_booking_runtime;
REVOKE ALL ON retained_booking.enquiries,retained_booking.enquiry_delivery_jobs FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE ON retained_booking.enquiries,retained_booking.enquiry_delivery_jobs TO retained_booking_runtime;
'''
# What the hand-over's completion did to them (`tools/conversion/handover.py` `fence` and `tools/conversion/retained.py`
# `prepare` at 1dbc250): the old writers lose every table right, the owner may read them and clear only the personal
# columns, and the guard replaces the old identity triggers. The mapping's digests are of the rows as they stand.
_FENCE = '''
REVOKE ALL ON retained_booking.enquiries,retained_booking.enquiry_delivery_jobs FROM retained_booking_web,retained_booking_runtime,PUBLIC;
'''
_PIN = '''
INSERT INTO appointment_system.conversion_retained_enquiries(handover_id,request_id,source_schema,enquiry_hash,job_hashes)
 SELECT %s,e.request_id,'retained_booking',encode(sha256(convert_to(to_jsonb(e)::text,'UTF8')),'hex'),
  coalesce((SELECT jsonb_object_agg(j.id,encode(sha256(convert_to(to_jsonb(j)::text,'UTF8')),'hex'))
   FROM retained_booking.enquiry_delivery_jobs j WHERE j.request_id=e.request_id),'{}'::jsonb)
 FROM retained_booking.enquiries e WHERE e.verified_at IS NULL
'''
_GUARD = '''
GRANT USAGE ON SCHEMA retained_booking TO appointment_system_owner;
GRANT SELECT ON retained_booking.enquiries,retained_booking.enquiry_delivery_jobs TO appointment_system_owner;
GRANT UPDATE (payload,code_digest,code_ciphertext) ON retained_booking.enquiries TO appointment_system_owner;
GRANT UPDATE (destination,message_ciphertext,state,lease_token,lease_expires_at) ON retained_booking.enquiry_delivery_jobs
 TO appointment_system_owner;
CREATE TRIGGER retained_source_guard BEFORE INSERT OR UPDATE OR DELETE ON retained_booking.enquiries
 FOR EACH ROW EXECUTE FUNCTION appointment_system.retained_enquiry_guard();
CREATE TRIGGER retained_source_guard BEFORE INSERT OR UPDATE OR DELETE ON retained_booking.enquiry_delivery_jobs
 FOR EACH ROW EXECUTE FUNCTION appointment_system.retained_enquiry_guard();
'''


def retained_source(connection):
    """The old layout's two enquiry tables with its writer roles (cluster roles, made once, as the old layout made
    them), before the hand-over. The caller writes the old rows into them."""
    connection.execute(_ROLES, prepare=False)
    connection.execute(_SOURCE, prepare=False)


def retained_enquiry(source):
    """The canonical copy the hand-over made of an unverified enquiry whose code had expired (`tools/conversion/
    records.py` `_direct` at 1dbc250): the same facts, no usable code, the old receipt format kept by name."""
    return dict(source, code_digest=None, code_ciphertext=None, code_format='v1', code_digest_format='v1',
                code_digest_key_id=None, receipt_format='historical-enquiry-v1', receipt_key_id=None)


def retained_job(source):
    """The canonical copy of a finished verification message (`records.py` `_job` and the mail translation at
    1dbc250): no lease, a final state in the new names, no message left to send."""
    states = {'accepted': 'completed', 'delivered': 'completed', 'done': 'completed', 'expired': 'suppressed',
              'uncertain': 'delivery_unknown', 'attention': 'needs_review'}
    return dict(source, lease_token=None, lease_expires_at=None, message_ciphertext=None,
                state=states.get(source['state'], source['state']), mail_format='resend-v1', message_format='v1',
                message_digest_format='v1')


def historical_booking():
    """One paid pre-1.0 booking as the hand-over imported it (`records.py` at 1dbc250; captured), neutral: its policy,
    context, admission, booking, slot, order, payment observation and accepted payment, in insert order."""
    context, request, booking, claim, observation = (str(uuid4()) for _ in range(5))
    epoch = str(uuid4())
    policy = {'advance_days': 10, 'hold_minutes': 10, 'notice_minutes': 30, 'receipt_after_hours': 24,
              'services': [{'id': 'consultation', 'name': 'Saved paid appointment', 'amount_paise': 210000,
                            'duration_minutes': 30, 'currency': 'INR'}]}
    version = hashlib.sha256(_canonical(policy)).hexdigest()
    snapshot = {'id': 'consultation', 'name': 'Saved paid appointment', 'amount_paise': 210000, 'duration_minutes': 30,
                'currency': 'INR'}
    return booking, [
        ('booking_policies', [{'version': version, 'specification': policy}]),
        ('checkout_contexts', [{'id': context, 'active_checkout_id': booking, 'credential_digest': 'a' * 64,
                                'credential_format': 'v1',
                                'credential_key_id': None, 'created_at': '2026-10-01T10:00:00+00:00',
                                'expires_at': '2026-10-02T10:00:00+00:00', 'activation_epoch': epoch}]),
        ('checkout_admissions', [{'request_id': request, 'context_id': context, 'receipt_digest': 'b' * 64,
                                  'request_fingerprint': 'c' * 64, 'outcome': 'committed', 'activation_epoch': epoch}]),
        ('bookings', [{'id': booking, 'request_id': request, 'context_id': context, 'state': 'confirmed',
                       'service_id': 'consultation', 'policy_version': version, 'service_snapshot': snapshot,
                       'amount_paise': 210000, 'currency': 'INR', 'starts_at': '2031-04-04T10:30:00+00:00',
                       'ends_at': '2031-04-04T11:00:00+00:00', 'original_starts_at': '2031-04-04T10:30:00+00:00',
                       'practice_timezone': 'Asia/Kolkata', 'full_name': 'Synthetic Customer',
                       'email': 'fixture@example.test', 'phone': '+919999999999', 'preparation': {},
                       'hold_expires_at': '2026-10-01T10:10:00+00:00', 'receipt_expires_at': '2031-04-05T11:00:00+00:00',
                       'created_at': '2026-10-01T10:00:00+00:00', 'activation_epoch': epoch, 'payment_method': 'online',
                       'calendar_protocol': 'v1', 'provider_receipt_format': 'provider-receipt-v1'}]),
        ('slot_claims', [{'id': claim, 'booking_id': booking, 'starts_at': '2031-04-04T10:30:00+00:00',
                          'ends_at': '2031-04-04T11:00:00+00:00', 'resource_id': 'default'}]),
        ('payment_orders', [{'booking_id': booking, 'merchant_id': 'merchant123', 'mode': 'test',
                             'credential_version': 'old_v1', 'provider_order_id': 'order_fixture', 'state': 'ready',
                             'attempted_at': '2026-10-01T10:01:00+00:00',
                             'order_search_from': '2026-10-01T09:56:00+00:00',
                             'order_search_until': '2026-10-02T10:01:00+00:00'}]),
        ('payment_observations', [{'id': observation, 'booking_id': booking, 'merchant_id': 'merchant123',
                                   'mode': 'test', 'payment_id': 'pay_fixture', 'provider_order_id': 'order_fixture',
                                   'evidence_hash': 'd' * 64, 'status': 'captured', 'amount_paise': 210000,
                                   'currency': 'INR', 'captured': True}]),
        ('accepted_payments', [{'booking_id': booking, 'observation_id': observation, 'merchant_id': 'merchant123',
                                'mode': 'test', 'payment_id': 'pay_fixture'}]),
    ]


def hand_over(connection, tables, source_counts):
    """The hand-over's import and completion, written as it left them: its record while the old writers are fenced
    (the historical import authority, migration 007), `tables` (an insert-ordered list of `(table, rows)`) as its
    `insert` wrote them (a context's active booking set after the booking), its completion with the verification
    manifest of those rows, then the retained source fenced, pinned and guarded. Answers its id."""
    identifier = str(uuid4())
    patches = []
    with connection.transaction():
        connection.execute(_FENCE)
        write(connection, 'conversion_handover', [{
            'id': identifier, 'installation_id': installation()['installation_id'], 'source_layout': RETAINED_LAYOUT,
            'source_digest': hashlib.sha256(_canonical(source_counts)).hexdigest(), 'phase': 'fenced',
            'writer_roles': [RETAINED_WRITER],
            'provider_accounts': [{'provider': 'razorpay', 'account_id': 'merchant123', 'mode': 'test'}],
            'source_counts': source_counts, 'release_digest': 'a' * 64}])
        for table, rows in tables:
            if table == 'checkout_contexts':
                patches += [(row['id'], row.pop('active_checkout_id')) for row in rows if row.get('active_checkout_id')]
            write(connection, table, rows)
        for context, booking in patches:
            connection.execute('UPDATE appointment_system.checkout_contexts SET active_checkout_id=%s WHERE id=%s',
                               (booking, context))
        keys = {'booking_policies': ['version'], 'payment_orders': ['booking_id'], 'accepted_payments': ['booking_id'],
                'checkout_admissions': ['request_id'], 'enquiries': ['request_id']}
        verified, digest = manifest({table: (keys.get(table, ['id']), rows) for table, rows in tables})
        connection.execute("UPDATE appointment_system.conversion_handover SET phase='complete',target_digest=%s,"
                           "target_counts=%s,verification_manifest=%s,verified_target_digest=%s,"
                           "completed_at=clock_timestamp() WHERE id=%s",
                           (digest, Jsonb({table: len(rows) for table, rows in tables}), Jsonb(verified), digest,
                            identifier))
        connection.execute("SET LOCAL TimeZone='UTC'")
        connection.execute(_PIN, (identifier,))
        connection.execute(_GUARD, prepare=False)
    return identifier


# ---------- Captured shapes (lane X2; map rows V-8 and VP-7, the design of `E/notes-vr.md` section 2.1) ----------
#
# Each file in `tests/fixtures/old-rows/` holds, per scenario, every row 2.0's own version 1 or 2 checkout, payment and
# closure functions wrote (read with `to_jsonb`, table by table in the order they were made), the policy documents its
# bookings name, the singleton settings columns it changed, the reads the tests compare, the capture's instant, local
# day and activation epoch. They were captured on a database migrated to 071, the last state in which 2.0 still made
# such rows, by a one-off capture script kept with the release's build records (not shipped), through the
# same fixture code the tests used before 073 (chunk 02 proved that path's answers byte-identical to 1.x's). The JSON
# is their source of truth: 073 has dropped what made them, so they cannot be captured again from this package.

_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_INSTANT = re.compile(r'"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?[+-]\d{2}:\d{2})"')
_DAY = re.compile(r'(?<![\dT:-])(\d{4}-\d{2}-\d{2})(?![\dT:-])')
# Values a second write of the same scenario must not repeat (each column's unique key, migrations 001-071): a fresh
# 64-hex digest, or the captured text with a fresh suffix.
_FRESH_DIGESTS = {'checkout_contexts': 'credential_digest', 'checkout_admissions': 'receipt_digest'}
_FRESH_TEXTS = {'payment_orders': 'provider_order_id', 'payment_observations': 'payment_id', 'accepted_payments': 'payment_id'}


@lru_cache(maxsize=None)
def _shape_text(name):
    return (SHAPES / (name + '.json')).read_text()


def shape(name):
    """A captured shape: `{'name', 'states': {state: scenario}}` (a fresh copy each time)."""
    return json.loads(_shape_text(name))


def reads(name, state=None):
    """A captured scenario's reads as the capture made them (ids and instants as captured): the old rows' own payloads
    for the tests that read them with no database (a worker's claim of the booking's calendar or Sheet job, its Sheet
    projection)."""
    states = shape(name)['states']
    return states[state if state is not None else min(states)]['reads']


_WHOLE_INSTANT = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)$')
CLOCK = ('as_of', 'server_now')


def comparable(value, *, without=()):
    """An answer as a golden comparison reads it: instants as instants (their text's fraction digits may differ), and
    the answer's own clock (`CLOCK`) and the keys in `without` left out, at every depth."""
    if isinstance(value, dict):
        return {key: comparable(item, without=without) for key, item in value.items() if key not in CLOCK + tuple(without)}
    if isinstance(value, list):
        return [comparable(item, without=without) for item in value]
    if isinstance(value, str) and _WHOLE_INSTANT.match(value):
        return datetime.fromisoformat(value)
    return value


def turned(document, turn):
    """A version 1 or 2 document with every weekly window's weekday moved forward by `turn` days (a captured shape's
    seven weekday turns, `OldRows.write_aligned`)."""
    document = json.loads(json.dumps(document))
    for holder in ([document] if document['version'] == 1 else document['resources']):
        for window in holder['weekly_windows']:
            window['weekday'] = (window['weekday'] + turn) % 7
    return document


def free_starts(reads, zone='Asia/Kolkata'):
    """A captured `free_starts_local` read (per `service day`, the local start times, or the refusal's code) as the
    tests read free starts: per `service day`, each start as an ISO instant in UTC."""
    answer = {}
    for key, value in reads['free_starts_local'].items():
        if isinstance(value, str) and (not value or value[0].isdigit()):
            day = date.fromisoformat(key.split(' ')[1])
            value = [datetime.combine(day, time.fromisoformat(start), tzinfo=ZoneInfo(zone)).astimezone(timezone.utc).isoformat()
                     for start in value.split()]
        answer[key] = value
    return answer


def _moved_instant(match, delta):
    return '"' + (datetime.fromisoformat(match.group(1)) + delta).isoformat() + '"'


def rekeyed(value, mapping, delta, *, days=False):
    """`value` with every captured id replaced through `mapping` (uuids anywhere, other ids as whole strings), every
    instant moved by `delta`, and, with `days`, every bare local day moved by `delta`'s whole days too."""
    text = json.dumps(value)
    text = _INSTANT.sub(lambda match: _moved_instant(match, delta), text)
    if days:
        text = _DAY.sub(lambda match: (date.fromisoformat(match.group(1)) + timedelta(days=delta.days)).isoformat(), text)
    text = _UUID.sub(lambda match: mapping.get(match.group(0), match.group(0)), text)
    for old, new in mapping.items():
        if not _UUID.fullmatch(old):
            text = text.replace(json.dumps(old), json.dumps(new))
    return json.loads(text)


_REFERENCES = """
SELECT c.conname, cn.nspname, cr.relname, pn.nspname, pr.relname,
 (SELECT array_agg(a.attname::text ORDER BY k.n) FROM unnest(c.conkey) WITH ORDINALITY k(attnum,n)
   JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.attnum),
 (SELECT array_agg(a.attname::text ORDER BY k.n) FROM unnest(c.confkey) WITH ORDINALITY k(attnum,n)
   JOIN pg_attribute a ON a.attrelid=c.confrelid AND a.attnum=k.attnum)
FROM pg_constraint c JOIN pg_class cr ON cr.oid=c.conrelid JOIN pg_namespace cn ON cn.oid=cr.relnamespace
 JOIN pg_class pr ON pr.oid=c.confrelid JOIN pg_namespace pn ON pn.oid=pr.relnamespace
WHERE c.contype='f' AND cn.nspname=%s AND cr.relname=ANY(%s) ORDER BY c.conname"""


def references(connection, tables, schema='appointment_system'):
    """Every foreign key of `tables` holds (rows written with the checks off are checked here, as the database would
    have checked them, MATCH SIMPLE: a key with a NULL column is not checked). Raises naming the first that does not."""
    for name, child_schema, child, parent_schema, parent, columns, keys in connection.execute(_REFERENCES, (schema, list(tables))).fetchall():
        filled = sql.SQL(' AND ').join(sql.SQL('c.{} IS NOT NULL').format(sql.Identifier(column)) for column in columns)
        joined = sql.SQL(' AND ').join(sql.SQL('p.{}=c.{}').format(sql.Identifier(key), sql.Identifier(column))
                                       for column, key in zip(columns, keys))
        broken = connection.execute(sql.SQL('SELECT count(*) FROM {} c WHERE {} AND NOT EXISTS(SELECT 1 FROM {} p WHERE {})').format(
            sql.Identifier(child_schema, child), filled, sql.Identifier(parent_schema, parent), joined)).fetchone()[0]
        if broken:
            raise AssertionError('old rows break the reference ' + name)


class OldRows:
    """Writes captured old rows into a database whose saved document is format 3 (a moved website), as the database
    owner and in one transaction: each row exactly as captured, with only its ids made fresh and its instants moved.
    Triggers and foreign-key checks are not run while they are written (`session_replication_role` `replica`, as a
    data-only restore writes rows): every derived row the engine made at the time is itself among the captured rows, so
    nothing is made twice, and the admission guards (migration 007), which refuse a new old row on a website whose
    booking is off, are not met. The written rows keep every invariant (`tests/test_old_rows.py`)."""

    def __init__(self, target, database='postgres'):
        self.target = target
        self.database = database

    def connect(self):
        return psycopg.connect(host=self.target.native_socket(), dbname=self.database, user='postgres', autocommit=True)

    def policy(self, document):
        """A version 1 or 2 document saved as a `booking_policies` row only (never made current, so 073's refusal is not
        met; plan section 8.2 item 4). Answers its version."""
        version = hashlib.sha256(_canonical(document)).hexdigest()
        with closing(self.connect()) as connection:
            connection.execute('INSERT INTO appointment_system.booking_policies(version,specification) VALUES(%s,%s) '
                               'ON CONFLICT DO NOTHING', (version, Jsonb(document)))
        return version

    def scenario(self, name, state=None):
        states = shape(name)['states']
        return states[state if state is not None else min(states)]

    def site_account(self, name, state=None):
        """The installation's one payment account as the 1.x engine left it in `intake_settings` (073 keeps the columns
        and drops only what set them, `configure_payment_account`). Answers it."""
        captured = next(rows[0] for table, key, rows in self.scenario(name, state)['changed'] if table == 'intake_settings')
        account = {column: captured[column] for column in ('merchant_id', 'payment_mode', 'credential_version')}
        with closing(self.connect()) as connection:
            connection.execute('UPDATE appointment_system.intake_settings SET merchant_id=%(merchant_id)s,'
                               'payment_mode=%(payment_mode)s,credential_version=%(credential_version)s WHERE singleton', account)
        return account

    def write(self, name, *, state=None, starts=None, days=None, ids=None):
        """Writes one captured scenario and answers its new ids and reads: `booking`, `request`, `receipt` and `context`
        (where the scenario names one), `bookings`, `ids` (captured id to new), `delta` and the moved `reads`.

        Every instant moves by one offset: so that the scenario's first booking starts at `starts`; else by `days` whole
        days; else by the whole days since the capture, so each row keeps its distance from now (less under a day).
        `ids` maps captured ids to chosen new ones; every other id is fresh."""
        scenario = self.scenario(name, state)
        rows = scenario['rows']
        bookings = [row for table, items in rows if table == 'bookings' for row in items]
        if starts is not None:
            delta = datetime.fromisoformat(str(starts)) - datetime.fromisoformat(bookings[0]['starts_at'])
        elif days is not None:
            delta = timedelta(days=days)
        else:
            with closing(self.connect()) as connection:
                now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
            delta = timedelta(days=(now - datetime.fromisoformat(scenario['captured_at'])).days)
        mapping = {found: str(uuid4()) for found in sorted(set(_UUID.findall(json.dumps(rows))))}
        for table, items in rows:
            for row in items:
                if table in _FRESH_DIGESTS and row.get(_FRESH_DIGESTS[table]):
                    mapping[row[_FRESH_DIGESTS[table]]] = uuid4().hex * 2
                if table in _FRESH_TEXTS and row.get(_FRESH_TEXTS[table]):
                    mapping.setdefault(row[_FRESH_TEXTS[table]], row[_FRESH_TEXTS[table]] + '_' + uuid4().hex[:8])
        mapping.update(ids or {})
        with closing(self.connect()) as connection:
            mapping[scenario['epoch']] = str(connection.execute(
                'SELECT activation_epoch FROM appointment_system.control_product_state').fetchone()[0])
            # A policy is keyed by its own digest: one a scenario's rows made (a turned saved document) is also among the
            # policies its bookings name, and is written once.
            named = {policy['version'] for policy in scenario['policies']}
            moved = [(table, [row for row in items if table != 'booking_policies' or row['version'] not in named])
                     for table, items in rekeyed(rows, mapping, delta)]
            with connection.transaction():
                connection.execute("SET LOCAL session_replication_role='replica'")
                for policy in scenario['policies']:
                    connection.execute('INSERT INTO appointment_system.booking_policies(version,specification) '
                                       'VALUES(%s,%s) ON CONFLICT DO NOTHING', (policy['version'], Jsonb(policy['specification'])))
                for table, items in moved:
                    write(connection, table, items)
                references(connection, [table for table, items in moved])
        answer = {'bookings': [mapping[row['id']] for row in bookings], 'ids': mapping, 'delta': delta,
                  'reads': rekeyed(scenario.get('reads', {}), mapping, delta, days=True)}
        for key in ('booking', 'request', 'context'):
            if key in scenario:
                answer[key] = mapping[scenario[key]]
        if 'receipt' in scenario:
            answer['receipt'] = mapping[scenario['receipt']]
        return answer

    def write_aligned(self, name):
        """For a shape whose reads depend on the weekday (the free starts of a weekly schedule): its scenarios are the
        same capture with the saved document's weekdays turned by 0 to 6 days. Picks the turn under which each captured
        local day has today's matching day's weekday, and moves every instant by the whole days between them. Answers
        `write`'s answer with the `turn` and the turned `saved` document."""
        states = shape(name)['states']
        captured = {scenario['today'] for scenario in states.values()}
        if len(captured) != 1:
            raise AssertionError('a weekday-aligned shape is captured on one local day')
        with closing(self.connect()) as connection:
            today = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'Asia/Kolkata')::date").fetchone()[0]
        days = (today - date.fromisoformat(captured.pop())).days
        turn = str((-days) % 7)
        answer = self.write(name, state=turn, days=days)
        answer.update(turn=int(turn), saved=states[turn]['saved'])
        return answer
