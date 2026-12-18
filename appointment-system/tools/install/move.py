"""The move of one website from a sealed 1.x release to booking 2.0 (chunk 02 plan section 9; docs/move-from-1x.md).

Run on the team's computer, from this release's folder, against one website's project folder, with booking already
switched OFF through the 1.x company page and the worker stopped. Eight steps, each recorded in an intent journal kept
in the operator folder (outside the website's public repository), so an interrupted move resumes where it stopped:

1. `checked`        the installed package is one of the sealed 1.x releases named below (by digest); booking is OFF and
                    settled; the worker is idle (read-only, migration login); the saved document, the installation and
                    the facts are read and converted (`tools/format3/convert.py`; nothing is written yet); a kept
                    online route needs the 1.x payment account step 6 adopts (refused here without one, 2.0.0-rc.2).
2. `backed_up`      the 1.x backup, taken and verified with the 1.x package's own export and restore check.
3. `swapped`        the 1.x package moves to `.appointment-rollbacks/`, this release takes its place.
4. `settings_written` `appointment-settings/` rewritten: project.json without the team's address (RD-41) and with 2.0's
                    members, business-settings.json = the converted document; the names search over every file written;
                    the background workflows the website already has rewritten for its branch (chunk 04 D6).
5. `migrated`       2.0's migrations, from 038 or 041 to the last (`appointment_system.migrate.apply`), then the five
                    removal policies approved (`tools.privacy.approve_all`, chunk 04 D7).
6. `converted`      the worker's release bound to this release (owner login, `configure_worker_release`), then one
                    transaction on the maintenance login: the stored installation replaced (`operator_replace_installation`),
                    the settings, each profile, the pack, the 1.x payment account adopted (066; by the website's own
                    account when the converted providers share it, chunk 04 A3), and last a booking number for every
                    open 1.x booking (`operator_number_open_bookings`, 069).
7. `backed_up_2`    a 2.0 backup, taken and verified with this release's own export and restore check.
8. `reported`       `conversion-report.json` and `conversion-report.md` beside the journal, with how many open
                    bookings step 6 numbered.

The tool never switches booking on, never restores across the line, and never reads or prints a secret value. The
plug's hosting values, the provider login's password, the worker's deploy, the payment key rename and booking ON are
chunk 10's runbook. A refusal prints one code (for a failed backup also the package's own `backup_…` code, as
`detail`); nothing after the refused step has happened.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import UUID, uuid4

from ..checks.public_names import names_search
from .package import CLONE_ROUTE, MANIFEST, NotGitRoot, PackageError, canonical, git_root, inventory, locked, verify

JOURNAL = 'move-intent.json'
FORMAT = 'move-intent/1'
STEPS = ('checked', 'backed_up', 'swapped', 'settings_written', 'migrated', 'converted', 'backed_up_2', 'reported')
# The sealed 1.x releases a move accepts, by content digest: the three published on 26 November 2026 and their
# rollback sources (the releases they replaced). Any other package refuses.
ACCEPTED = {
    '83ef88490f73e24e363a19e71e282b188df3ef8a79c8243b65286429562e022c': '1.0.1-rc.5',
    '241ea2b367777fbb26afea0637abbfbaad5478af614c35507abdec3e24d1d302': '1.0.1-rc.4',
    '9385323f1fbe99864911500b12240cbc59ac921aef1108bed3fedf40fd055111': '1.0.2-rc.3',
    '543b61005ae7205cca96af33d7cc7b3430ef736700f703435a1771eadfda2edb': '1.0.2-rc.2',
    '8f64c5fe4c4438e28a1b2b8b213f98031a1fe5499dd90779b62256e338e79e14': '1.2.0-rc.4',
    '5ea5ec0e5c92af8a1fc31513c66657c47f05c93303bb76622c0c674380e4ce71': '1.2.0-rc.3',
}
OLD_CONTRACTS = {'engine_contract': 1, 'database_contract': 1, 'worker_contract': 1}
REASON = 'Settings moved from 1.x to format 3'
# The two backups' run numbers in their manifests and archive names (an operator backup made by the move).
RUNS = {'1.x': '1', '2.0': '2'}
# Every table whose rows say the worker or a lane is still busy (tools/setup.py configure_resource_calendars).
LEASES = (('delivery_jobs', 'lease_expires_at'), ('enquiry_delivery_jobs', 'lease_expires_at'),
          ('booking_verification_mail', 'lease_expires_at'), ('provider_inbox', 'lease_expires_at'),
          ('payment_orders', 'lease_expires_at'), ('payment_cases', 'financial_lease_until'),
          ('google_resource_grants', 'refresh_lease_until'), ('google_connections', 'refresh_lease_until'),
          ('google_workbooks', 'lease_until'), ('control_publications', 'lease_until'))


class MoveError(Exception):
    """A refusal; `str(error)` is one code (`move_…`), never a value. `detail` is, for a failed backup, the package's
    own fixed code (`backup_…`, 2.0.0-rc.2), so the step that refused is known without any value."""

    def __init__(self, code, detail=None):
        super().__init__(code)
        self.detail = detail


@dataclass(frozen=True)
class Wiring:
    """The move's outside boundaries, each a callable. `owner()` and `maintenance()` are context managers yielding an
    autocommit psycopg connection as the declared migration and maintenance logins; `backup(stage, package, folder)`
    takes and verifies one backup with that package's own export and restore check and answers its evidence."""
    owner: object
    maintenance: object
    backup: object


# ---------- the journal ----------
def _write_atomic(path, body):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.move-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    if path.read_bytes() != body:
        raise MoveError('move_write_unverified')


def _read_json(path, maximum=8 * 1024 * 1024):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise MoveError('move_file_invalid')
    try:
        return json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError) as error:
        raise MoveError('move_file_invalid') from error


def _journal(operator):
    path = operator / JOURNAL
    return _read_json(path) if path.exists() else None


def _journal_paths(journal, root):
    """A resumed journal's paths, judged by the rules its first write followed (security review L6): `move_id` a
    canonical UUID, `from_release` one of the accepted 1.x digests, `rollback` exactly
    `.appointment-rollbacks/<from_release>-<move_id>`, and `project` this project's folder name. Nothing in a journal
    may point the swap or its clean-up anywhere else."""
    move_id, old = journal.get('move_id'), journal.get('from_release')
    if type(move_id) is not str or type(old) is not str or old not in ACCEPTED:
        return False
    try:
        canonical_id = str(UUID(move_id))
    except ValueError:
        return False
    return (move_id == canonical_id and journal.get('project') == root.name
            and journal.get('rollback') == '.appointment-rollbacks/' + old + '-' + move_id)


def _record(operator, journal, step, evidence):
    journal['steps'][step] = evidence
    _write_atomic(operator / JOURNAL, canonical(journal) + b'\n')


# ---------- packages ----------
def _old_release(package):
    """A sealed 1.x package: its manifest's own digest, its files, and a digest this tool names."""
    path = package / MANIFEST
    value = _read_json(path, 1024 * 1024)
    if (type(value) is not dict or any(value.get(k) != v for k, v in OLD_CONTRACTS.items())
            or value.get('content_digest') not in ACCEPTED or value.get('release') != ACCEPTED[value['content_digest']]):
        raise MoveError('move_release_not_accepted')
    unsigned = {k: v for k, v in value.items() if k != 'content_digest'}
    if hashlib.sha256(canonical(unsigned)).hexdigest() != value['content_digest']:
        raise MoveError('move_release_not_accepted')
    try:
        files = inventory(package)
    except PackageError:
        raise MoveError('move_release_files_differ') from None
    if files != value.get('files'):
        raise MoveError('move_release_files_differ')
    return value


def _installed(root, release):
    """The package in the project: 'old' (an accepted 1.x release), 'new' (this release) or a refusal."""
    package = root / 'appointment-system'
    if package.is_symlink() or not package.is_dir():
        raise MoveError('move_package_missing')
    value = _read_json(package / MANIFEST, 1024 * 1024)
    if value.get('content_digest') == release['content_digest']:
        verify(package)
        return 'new', value
    return 'old', _old_release(package)


def _swap(root, source, release, journal):
    """Step 3: the 1.x package to `.appointment-rollbacks/<its digest>-<id>`, this release copied in its place."""
    package = root / 'appointment-system'
    rollback = root / journal['rollback']
    if rollback.parent.is_symlink():
        raise MoveError('move_rollback_unsafe')
    state, _ = _installed(root, release) if package.exists() else ('missing', None)
    if state == 'new':
        return
    staged = root / ('.appointment-stage-move-' + journal['move_id'][:8])
    if staged.exists():
        shutil.rmtree(staged)
    try:
        for name in release['files']:
            path = staged / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, path)
        shutil.copyfile(source / MANIFEST, staged / MANIFEST)
        verify(staged)
        if state == 'old':
            rollback.parent.mkdir(exist_ok=True)
            if rollback.exists():
                raise MoveError('move_rollback_exists')
            os.replace(package, rollback)
        elif not rollback.is_dir():
            raise MoveError('move_package_missing')
        os.replace(staged, package)
    finally:
        if staged.exists():
            shutil.rmtree(staged)
    verify(package)
    _old_release(rollback)


# ---------- the database ----------
def _exists(connection, table):
    return connection.execute('SELECT to_regclass(%s) IS NOT NULL', ('appointment_system.' + table,)).fetchone()[0]


def _settled(connection):
    """Booking OFF and settled, the worker idle: read-only, in one snapshot."""
    state = connection.execute('SELECT enabled,requested_enabled FROM appointment_system.control_product_state '
                               'WHERE singleton').fetchone()
    if state != (False, False):
        raise MoveError('move_booking_not_off')
    worker = connection.execute('SELECT active_run,active_until FROM appointment_system.worker_release WHERE singleton'
                                ).fetchone() if _exists(connection, 'worker_release') else (None, None)
    if worker is not None and worker != (None, None):
        raise MoveError('move_worker_busy')
    for table, column in LEASES:
        if _exists(connection, table) and connection.execute(
                'SELECT EXISTS(SELECT 1 FROM appointment_system.' + table + ' WHERE ' + column + '>clock_timestamp())'
        ).fetchone()[0]:
            raise MoveError('move_worker_busy')


def _read_saved(connection):
    row = connection.execute('SELECT p.specification FROM appointment_system.intake_settings s JOIN '
                             'appointment_system.booking_policies p ON p.version=s.policy_version WHERE s.singleton'
                             ).fetchone()
    stored = connection.execute('SELECT specification FROM appointment_system.installation WHERE singleton').fetchone()
    if row is None or stored is None:
        raise MoveError('move_installation_missing')
    return row[0], stored[0]


def _counts(connection, providers):
    """What the report counts (no personal data): upcoming bookings per provider, open reviews, Google resources and
    their states, the payment account's state."""
    # Before 038 a booking has no resource: every booking is the one provider's ("default").
    upcoming = dict(connection.execute(
        "SELECT coalesce(to_jsonb(b)->>'resource_id','default'),count(*) FROM appointment_system.bookings b WHERE "
        "state IN ('confirmed','held','payment_review') AND starts_at>clock_timestamp() GROUP BY 1").fetchall())
    reviews = connection.execute('SELECT count(*) FROM appointment_system.payment_cases WHERE resolved_at IS NULL'
                                 ).fetchone()[0] if _exists(connection, 'payment_cases') else 0
    google = {}
    if _exists(connection, 'google_resources'):
        grants = _exists(connection, 'google_resource_grants')
        for resource, state in connection.execute(
                'SELECT r.resource,' + ("CASE WHEN g.id IS NULL THEN 'no_grant' WHEN g.revoked_at IS NOT NULL THEN "
                                        "'revoked' WHEN g.last_error_code IS NOT NULL THEN lower(g.last_error_code) "
                                        "ELSE 'active' END FROM appointment_system.google_resources r LEFT JOIN "
                                        'appointment_system.google_resource_grants g ON g.id=r.grant_id'
                                        if grants else "'legacy' FROM appointment_system.google_resources r")
                + ' ORDER BY 1').fetchall():
            google[resource] = state
    account = connection.execute('SELECT CASE WHEN merchant_id IS NULL THEN NULL ELSE payment_mode END FROM '
                                 'appointment_system.intake_settings WHERE singleton').fetchone()[0]
    return {'upcoming_bookings': {p: int(upcoming.get(p, 0)) for p in providers if upcoming.get(p)},
            'open_reviews': int(reviews), 'google_resources': google,
            'payment_account': None if account is None else 'adopted_' + account}


# ---------- the names search (RD-41; one implementation, `tools/checks/public_names.py`, RD-73) ----------
def _patterns(names, team_email):
    """The team's names (the operator's private list, never in this package: its company names and its own domain)
    and its address. The address's mail domain alone is not searched: a shared one (a free mail service) would match
    every client's address."""
    patterns = [re.compile(item, re.IGNORECASE) for item in names]
    if team_email:
        patterns.append(re.compile(re.escape(team_email), re.IGNORECASE))
    return patterns


# ---------- the files ----------
def _pretty(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8')


# RD-41 (plan section 9.1): the backup and monitor files keep only neutral facts; the owner is the installation's own
# client address and the repository is the repository variable BOOKING_REPOSITORY (tools/automation/backup.py, monitor.py).
AUTOMATION = {'backup.json': ('owner_email', 'repository'), 'monitor.json': ('repository',)}


def _automation(inputs):
    """The 1.x backup and monitor files, without the members that move to the workflows' environment."""
    out = {}
    for name, dropped in AUTOMATION.items():
        body = inputs.get('appointment-settings/' + name)
        if body is None:
            continue
        try:
            value = json.loads(body)
        except ValueError:
            raise MoveError('move_settings_invalid') from None
        if type(value) is not dict:
            raise MoveError('move_settings_invalid')
        out[name] = {key: item for key, item in value.items() if key not in dropped}
    return out


def written_files(conversion):
    """Step 4's files, exactly as they are written into the website's `appointment-settings/`."""
    files = {'appointment-settings/project.json': _pretty(conversion['installation_changes']['committed']),
             'appointment-settings/business-settings.json': _pretty(conversion['document'])}
    for name, value in sorted(conversion.get('automation', {}).items()):
        files['appointment-settings/' + name] = _pretty(value)
    return files


def _settings(root, conversion, patterns):
    settings = root / 'appointment-settings'
    if settings.is_symlink() or not settings.is_dir():
        raise MoveError('move_settings_missing')
    files = written_files(conversion)
    hits = names_search(files, patterns)
    if hits:
        raise MoveError('move_names_in_written_files')
    for name, body in files.items():
        path = root / name
        if path.is_symlink():
            raise MoveError('move_settings_unsafe')
        if not path.exists() or path.read_bytes() != body:
            _write_atomic(path, body)
    evidence = {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}
    # Chunk 04 D6 (RD-86): the background workflows the website already has, rewritten from this release's templates
    # for the branch its backup and monitor files name (version 2 kept as it was written above).
    from tools.automation.production import ProductionBranchError, website_workflows
    try:
        workflows = website_workflows(root, existing_only=True)
    except ProductionBranchError:
        raise MoveError('move_workflows_invalid') from None
    evidence.update({'.github/workflows/' + name: hashlib.sha256(body).hexdigest() for name, body in workflows.items()})
    return evidence


# ---------- the conversion's saves ----------
def _bind_worker(connection, release_digest):
    """The worker's release bound to this release (`configure_worker_release`, the owner's own operation, as
    `tools/setup.py` binds a new worker): the stopped 1.x worker can no longer take a turn, and the 2.0 backup's snapshot
    matches this release. Answers whether it was already bound."""
    bound = connection.execute('SELECT release_digest FROM appointment_system.worker_release WHERE singleton').fetchone()
    if bound == (release_digest,):
        return 'existing'
    connection.execute('SELECT appointment_system.configure_worker_release(%s)', (release_digest,))
    return 'bound'


# The refusals of `operator_replace_installation` (066), as the move's codes (the same text from the Python twin,
# `settings_legacy.installation_replacement`, at step 1).
REPLACEMENT = {'installation changed': 'move_installation_changed',
               'installation identity cannot be replaced': 'move_identity_changed',
               'booking must be closed': 'move_booking_not_off',
               'installation is missing': 'move_installation_missing',
               'calendar mappings must match existing resources and preserve saved owners': 'move_calendars_changed',
               'invalid installation settings': 'move_installation_invalid'}
# The database's refusal of a converted document whose public read would pass its size limit (069, read_budget).
SAVES = {'read too large': 'move_read_too_large'}


def _operations(move_id, providers):
    """The operator saves' operation ids, fixed per move so a repeat after a lost answer replays them (066)."""
    base = UUID(move_id).int
    return {name: str(UUID(int=(base + number) % (1 << 128))) for number, name in
            enumerate(['settings'] + ['profile:' + p for p in providers], 1)}


def _convert(connection, conversion, move_id, adopt):
    """Step 6's one transaction on the maintenance login: the stored installation replaced through
    `operator_replace_installation` (066; still judged against the saved 1.x document), then the settings, each
    provider's row, the pack, the website's account adoption and, last, the open 1.x bookings' numbers (069). Nothing
    is written unless all of it is."""
    import psycopg
    from psycopg.types.json import Jsonb
    providers = [p['id'] for p in conversion['document']['providers']]
    operations = _operations(move_id, providers)
    with connection.transaction():
        try:
            replaced = connection.execute('SELECT appointment_system.operator_replace_installation(%s,%s)', (
                Jsonb(conversion['stored_before']), Jsonb(conversion['stored_after']))).fetchone()[0]
        except psycopg.Error as error:
            message = getattr(getattr(error, 'diag', None), 'message_primary', None)
            if message in REPLACEMENT:
                raise MoveError(REPLACEMENT[message]) from None
            raise
        try:
            answers = {'installation': replaced, 'settings': connection.execute(
                'SELECT appointment_system.operator_save_settings(%s,%s,%s)', (
                operations['settings'], Jsonb(conversion['document']), REASON)).fetchone()[0]}
            for provider in providers:
                answers['profile:' + provider] = connection.execute(
                    'SELECT appointment_system.operator_save_profile(%s,%s,%s,%s)',
                    (operations['profile:' + provider], provider, Jsonb(conversion['profiles'][provider]),
                     REASON)).fetchone()[0]
        except psycopg.Error as error:
            message = getattr(getattr(error, 'diag', None), 'message_primary', None)
            if message in SAVES:
                raise MoveError(SAVES[message]) from None
            raise
        answers['pack'] = connection.execute('SELECT appointment_system.operator_save_pack(%s,%s)',
                                             (Jsonb(conversion['pack']), REASON)).fetchone()[0]
        # One transaction: once it has committed, a resumed move finds the converted document saved and skips it.
        for provider in adopt:
            answers['account:' + provider] = connection.execute(
                'SELECT appointment_system.operator_adopt_site_account(%s)', (provider,)).fetchone()[0]
        # Last: every open 1.x booking gets its number, once (069; build map 7.2). Nothing is sent.
        answers['numbers'] = connection.execute('SELECT appointment_system.operator_number_open_bookings()').fetchone()[0]
    return {'pack_digest': conversion['pack']['digest'], 'saved': sorted(answers),
            'installation': 'replaced' if replaced.get('replaced') else 'existing', 'numbered': answers['numbers']['numbered']}


def _numbered(connection):
    """How many 1.x bookings hold a number: only step 6 gives them one (069), so after it, the count it numbered."""
    return connection.execute("SELECT count(*) FROM appointment_system.bookings WHERE booking_number IS NOT NULL AND "
                              "service_snapshot->'settings_version' IS DISTINCT FROM '3'::jsonb").fetchone()[0]


def _saved_now(connection):
    return connection.execute('SELECT appointment_system.current_business()').fetchone()[0]


# ---------- the move ----------
def _operator_folder(operator, root):
    operator = Path(operator).absolute()
    if any(p.is_symlink() for p in (operator, *operator.parents)) or not operator.is_dir():
        raise MoveError('move_operator_folder_invalid')
    if operator == root or root in operator.parents:
        raise MoveError('move_operator_folder_inside_project')
    return operator


def _facts(path):
    return _read_json(path, 1024 * 1024)


# The holder the account functions name for the website's own payment account (chunk 04 A3; 076 `payment_holder`).
WEBSITE_ACCOUNT = '*'


def _adopt(conversion):
    """Who adopts the 1.x installation's one payment account at step 6: the website's own account (`'*'`, once) when
    the converted providers share it (`payment.account: "website"`, the converter's rule for a version 2 website that
    pays every provider into one account), else each provider paid online into her own (chunk 04 A3)."""
    holders = []
    for provider in conversion['document']['providers']:
        payment = provider['payment']
        holder = WEBSITE_ACCOUNT if payment.get('account') == 'website' else provider['id']
        if payment['online'] and holder not in holders:
            holders.append(holder)
    return holders


def _account_to_adopt(operator, conversion, counts):
    """Step 1 (2.0.0-rc.2, RD-180): a kept online route needs the 1.x installation's payment account, which step 6
    adopts (`operator_adopt_site_account`, 066: it refuses `invalid_account` when the website never had one). Without
    one the move is refused here, read-only, with `move-refusal.json` naming the holders, instead of failing at step 6
    after step 5's migrations (the clinic's rehearsal B, 18 Dec 2026)."""
    holders = _adopt(conversion)
    if holders and counts.get('payment_account') is None:
        named = ', '.join('the website (one account for every provider)' if h == WEBSITE_ACCOUNT else h for h in holders)
        _write_atomic(operator / 'move-refusal.json', canonical({'problems': [
            'The converted settings keep the online payment route for ' + named + ', but the 1.x installation has no '
            'payment account to adopt. Save the 1.x settings without the online route while booking is off (online '
            'payment can be added after the move, with its account), or connect the account on 1.x first; then start '
            'a new move.']}) + b'\n')
        raise MoveError('move_payment_account_missing')


def move(project, *, expected_root, source, operator, facts, names, provider_login, wiring, environment=None,
         stop_after=None):
    """Run or resume the move. `source` is this release's folder; `operator` the operator folder (journal, conversion,
    report, backups); `facts` the conversion facts file; `names` the team's names patterns (the operator's private
    list); `environment` the process environment (BOOKING_TEAM_EMAIL). `stop_after` ends the run after that step (the
    interrupted-move proof). Answers the journal."""
    from tools.format3.convert import ConversionRefused, convert, stored_installation
    environment = os.environ if environment is None else environment
    team_email = environment.get('BOOKING_TEAM_EMAIL', '')
    root = git_root(project, expected_root)
    operator = _operator_folder(operator, root)
    source = Path(source).resolve()
    # Only a sealed release is ever installed (a development build is refused here, as by every installer).
    release = verify(source)
    if source == root.resolve() or root.resolve() in source.parents:
        raise MoveError('move_source_inside_project')
    if stop_after is not None and stop_after not in STEPS:
        raise MoveError('move_step_unknown')
    patterns = _patterns(names, team_email)
    with locked(root):
        journal = _journal(operator)
        if journal is None:
            state, old = _installed(root, release)
            if state != 'old':
                raise MoveError('move_release_not_accepted')
            move_id = str(uuid4())
            journal = {'move': FORMAT, 'move_id': move_id, 'from_release': old['content_digest'],
                       'to_release': release['content_digest'], 'project': root.name, 'steps': {},
                       'rollback': '.appointment-rollbacks/' + old['content_digest'] + '-' + move_id}
        elif (type(journal) is not dict or journal.get('move') != FORMAT or journal.get('to_release') !=
              release['content_digest'] or type(journal.get('steps')) is not dict
              or any(step not in STEPS for step in journal['steps']) or not _journal_paths(journal, root)):
            raise MoveError('move_journal_differs')
        done = journal['steps']

        def finished(step):
            return stop_after is not None and STEPS.index(step) >= STEPS.index(stop_after)

        conversion_path = operator / 'conversion.json'
        if 'checked' not in done:
            with wiring.owner() as connection:
                with connection.transaction():
                    connection.execute('SET TRANSACTION READ ONLY')
                    _settled(connection)
                    saved, stored = _read_saved(connection)
                    try:
                        from tools.format3.convert import _provider_ids, _saved
                        counts = _counts(connection, _provider_ids(_saved(saved)))
                    except ConversionRefused as refusal:
                        _write_atomic(operator / 'move-refusal.json', canonical({'problems': refusal.problems}) + b'\n')
                        raise MoveError('move_conversion_refused') from None
            if stored.get('owners', {}).get('agency_email', '').lower() != team_email.lower():
                raise MoveError('move_team_email_differs')
            inputs = {}
            for name in ('project.json', 'business-settings.json', 'backup.json', 'monitor.json'):
                path = root / 'appointment-settings' / name
                if path.is_file() and not path.is_symlink():
                    inputs['appointment-settings/' + name] = path.read_bytes()
            try:
                made = convert(saved, stored, _facts(facts), counts=counts, provider_login=provider_login)
            except ConversionRefused as refusal:
                _write_atomic(operator / 'move-refusal.json', canonical({'problems': refusal.problems}) + b'\n')
                raise MoveError('move_conversion_refused') from None
            conversion = {'document': made.document, 'profiles': made.profiles, 'pack': made.pack,
                          'installation_changes': made.installation_changes, 'report': made.report,
                          'stored_before': stored, 'stored_after': stored_installation(made.installation_changes,
                                                                                       team_email),
                          'saved_before_digest': hashlib.sha256(canonical(saved)).hexdigest(),
                          'automation': _automation(inputs), 'names_in_1x_inputs': names_search(inputs, patterns)}
            if names_search(written_files(conversion), patterns):
                raise MoveError('move_names_in_written_files')
            # The converted website's public read would certainly pass its size limit: refused before anything is
            # written (read_budget's lower bound; step 6's saves are judged exactly by the database, 069).
            from appointment_system.read_budget import LIMIT, lower_bound
            if lower_bound(conversion['document']) > LIMIT:
                raise MoveError('move_read_too_large')
            # The database's replacement rules, judged here by their Python twin before anything is written (066).
            from appointment_system.settings_legacy import installation_replacement
            judged = installation_replacement(stored, stored, conversion['stored_after'])
            if judged not in ('replace', 'unchanged'):
                raise MoveError(REPLACEMENT.get(judged, 'move_installation_invalid'))
            _account_to_adopt(operator, conversion, counts)
            _write_atomic(conversion_path, canonical(conversion) + b'\n')
            _record(operator, journal, 'checked', {'conversion_sha256': hashlib.sha256(conversion_path.read_bytes())
                                                   .hexdigest(), 'saved_before_digest': conversion['saved_before_digest']})
            if finished('checked'):
                return journal
        conversion = _read_json(conversion_path)
        if hashlib.sha256(conversion_path.read_bytes()).hexdigest() != done['checked']['conversion_sha256']:
            raise MoveError('move_conversion_changed')
        for step in STEPS[1:]:
            if step in done:
                continue
            evidence = _step(step, root, source, release, operator, journal, conversion, patterns, wiring)
            _record(operator, journal, step, evidence)
            if finished(step):
                return journal
        return journal


def _step(step, root, source, release, operator, journal, conversion, patterns, wiring):
    if step == 'backed_up':
        with wiring.owner() as connection:
            with connection.transaction():
                connection.execute('SET TRANSACTION READ ONLY')
                _settled(connection)
                saved, _ = _read_saved(connection)
        if hashlib.sha256(canonical(saved)).hexdigest() != conversion['saved_before_digest']:
            raise MoveError('move_saved_settings_changed')
        package = root / 'appointment-system'
        if _installed(root, release)[0] != 'old':
            raise MoveError('move_release_not_accepted')
        return wiring.backup('1.x', package, operator)
    if step == 'swapped':
        _swap(root, source, release, journal)
        return {'rollback': journal['rollback'], 'release': release['content_digest']}
    if step == 'settings_written':
        return _settings(root, conversion, patterns)
    if step == 'migrated':
        from appointment_system.migrate import apply
        with wiring.owner() as connection:
            before = connection.execute('SELECT count(*) FROM appointment_system.schema_migrations').fetchone()[0]
            apply(connection)
            after = connection.execute('SELECT count(*) FROM appointment_system.schema_migrations').fetchone()[0]
            # Chunk 04 D7: the five removal policies approved (kept if already approved), so the daily removal after
            # the backup works from the first day; the journal's evidence of this step is unchanged.
            from tools.privacy import approve_all
            approve_all(connection)
        return {'applied': int(after) - int(before), 'migrations': int(after)}
    if step == 'converted':
        with wiring.owner() as connection:
            with connection.transaction():
                worker = _bind_worker(connection, release['content_digest'])
            saved = _saved_now(connection)
            numbered = _numbered(connection)
        if saved == conversion['document']:
            # The maintenance transaction committed before an interruption: its replacement answers `replaced: false`.
            return {'worker': worker, 'settings': 'existing', 'numbered': int(numbered)}
        if hashlib.sha256(canonical(saved)).hexdigest() != conversion['saved_before_digest']:
            raise MoveError('move_saved_settings_changed')
        with wiring.maintenance() as connection:
            answer = _convert(connection, conversion, journal['move_id'], _adopt(conversion))
        return dict(answer, worker=worker)
    if step == 'backed_up_2':
        return wiring.backup('2.0', root / 'appointment-system', operator)
    from tools.format3.convert import report_markdown
    numbered = journal['steps']['converted']['numbered']
    report = dict(conversion['report'], numbered_bookings=numbered)
    _write_atomic(operator / 'conversion-report.json', canonical(report) + b'\n')
    _write_atomic(operator / 'conversion-report.md', (report_markdown(conversion['report']) +
                  '\n## Booking numbers\n\nOpen bookings given a booking number at step 6: %d.\n' % numbered).encode('utf-8'))
    names = {'written': {}, 'inputs_1x': conversion['names_in_1x_inputs']}
    _write_atomic(operator / 'names-search.json', canonical(names) + b'\n')
    return {'report_sha256': hashlib.sha256(canonical(report)).hexdigest()}


# ---------- the command ----------
# Run by the package being backed up, inside its own folder, with its own code (1.x before the swap, 2.0 after): its own
# read-only export over the backup login and its own restore check in an isolated container (backup/database.py).
BACKUP = r"""
import json,re,sys
try:
    import hashlib,os
    from datetime import datetime,timezone
    from pathlib import Path
    folder,run=Path(sys.argv[1]),sys.argv[2];package=Path.cwd()
    from appointment_system.configuration import load,installation
    load(package.parent/'appointment-settings/project.json')
    from appointment_system.backup.protocol import Identity,unique_json
    from appointment_system.backup.database import migration_hashes,export_age,validate_archive
    from appointment_system.backup.age_stream import hashed
    from tools.install.package import verify
    release=verify(package);installed=installation();binary=os.environ['BOOKING_AGE_BINARY']
    identity=Identity(installed['installation_id'],installed['project_id'],installed['environment'],installed['owners']['client_email'],release['content_digest'])
    archive=folder/('appointment-'+identity.installation_id+'-'+run+'-1.dump.age');archive.unlink(missing_ok=True)
    ledger=migration_hashes(package/'engine/appointment_system/migrations')
    tables=unique_json((package/'database/relations.json').read_bytes())
    facts=export_age(os.environ['BOOKING_BACKUP_DATABASE_URL'],identity,ledger,tables,archive,os.environ['BOOKING_BACKUP_AGE_RECIPIENT'],binary)
    # The manifest the backup pipeline makes around an export (backup/pipeline.py export), for an operator backup made by
    # the move rather than a scheduled run: run 1 (the 1.x backup) or 2 (the 2.0 one), attempt 1, the commit field from
    # the release's own digest.
    sha,size=hashed(archive)
    manifest=dict(version=1,purpose='database-export',**identity.fields(),source_run=run,source_attempt='1',
        source_commit=release['content_digest'][:40],archive_name=archive.name,archive_sha256=sha,archive_bytes=size,
        created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),schemas=['appointment_system'],
        database_contract=release['database_contract'],**{k:v for k,v in facts.items() if k!='snapshot'})
    checked=validate_archive(archive,identity,manifest,os.environ['BOOKING_BACKUP_AGE_IDENTITY'],binary,ledger)
    print(json.dumps({'archive':archive.name,'archive_sha256':manifest['archive_sha256'],'migrations':len(ledger),
     'tables':len(manifest['table_counts']),'restore':checked['restored_authority']},sort_keys=True))
except Exception as error:
    # 2.0.0-rc.2: the package's own fixed code on the error stream, one JSON line; a BackupError carries only its code,
    # and nothing else from an error (its text, a traceback, a value) is printed.
    code=str(error) if type(error).__name__=='BackupError' else ''
    print(json.dumps({'code':code if re.fullmatch('backup_[a-z0-9_]{1,60}',code) else 'backup_child_failed'}),file=sys.stderr)
    raise SystemExit(1)
"""


def declared_installation(project, environment):
    """The project file's installation, parsed alone (the team's address from BOOKING_TEAM_EMAIL once the file holds
    none). Never `configuration.load`: that also parses the sibling business-settings.json through the running engine,
    which on a first run is still the 1.x document (step 4 rewrites it) and which 2.0's engine refuses (build map 09,
    survey review M2). The 1.x document is read only from the database, through the converter (`tools/format3`)."""
    from appointment_system.configuration import with_team_email
    from appointment_system.serialization import decode
    from appointment_system.settings import Installation
    path = Path(project) / 'appointment-settings' / 'project.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
        raise MoveError('move_settings_missing')
    try:
        return Installation.parse(with_team_email(decode(path.read_bytes()), environment)).document
    except Exception:
        raise MoveError('move_settings_invalid') from None


@contextmanager
def _connection(installation, address, purpose):
    """The declared login, as every team tool connects (verify-full TLS, channel binding, the declared host)."""
    import certifi
    import psycopg
    # 2.0.0-rc.2 (the first live move, 18 Dec 2026): judged against the declared installation itself. The move binds none to
    # the process (its business document is still 1.x's until step 4), so `checked_config` refused every real run.
    from appointment_system.connection import judged_config
    config = judged_config(address, installation['database_targets'][purpose], purpose=purpose)
    config.update(sslmode='verify-full', sslrootcert=certifi.where(), channel_binding='require', connect_timeout=3,
                  prepare_threshold=None, autocommit=True)
    with psycopg.connect(**config) as connection:
        yield connection


def package_backup(environment):
    """The backup step's production boundary: the given package's own export and restore check
    (`appointment_system.backup.database.export_age` and `validate_archive`), run inside that package by its own
    Python, with the backup login and the age keys from the process environment. Answers the archive's evidence."""
    import subprocess
    import sys

    def run(stage, package, folder):
        child = {k: v for k, v in environment.items() if k in (
            'PATH', 'HOME', 'LANG', 'BOOKING_BACKUP_DATABASE_URL', 'BOOKING_BACKUP_AGE_RECIPIENT',
            'BOOKING_BACKUP_AGE_IDENTITY', 'BOOKING_TEAM_EMAIL', 'BOOKING_AGE_BINARY')}
        child.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(package) + os.pathsep + str(package / 'engine'))
        done = subprocess.run([sys.executable, '-c', BACKUP, str(folder), RUNS[stage]], cwd=package, env=child, text=True,
                              capture_output=True, timeout=1800)
        if done.returncode:
            raise MoveError('move_backup_failed', _child_code(done.stderr))
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise MoveError('move_backup_failed', 'backup_answer_invalid') from None
    return run


def _child_code(stream):
    """The backup child's own code from its last error line (2.0.0-rc.2), else one fixed word; never any other text."""
    for line in reversed((stream or '').strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        code = value.get('code') if type(value) is dict else None
        if type(code) is str and re.fullmatch('backup_[a-z0-9_]{1,60}', code):
            return code
        break
    return 'backup_child_failed'


def main(argv=None, environment=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description='Move one website from a sealed 1.x release to this release; secrets '
                                                 'come only from the process environment and are never printed.')
    parser.add_argument('project', type=Path)
    parser.add_argument('--expected-root', required=True, type=Path)
    parser.add_argument('--operator-folder', required=True, type=Path)
    parser.add_argument('--facts', required=True, type=Path)
    parser.add_argument('--names', required=True, type=Path, help='the team\'s private names list (JSON list of patterns)')
    parser.add_argument('--provider-login', required=True)
    parser.add_argument('--stop-after', choices=STEPS)
    args = parser.parse_args(argv)
    source = dict(os.environ if environment is None else environment)
    try:
        names = _read_json(args.names, 65536)
        if type(names) is not list or not all(type(n) is str and 1 <= len(n) <= 200 for n in names):
            raise MoveError('move_names_invalid')
        # The declared targets come from the project file's installation alone (never its 1.x business document);
        # every step then compares with the database's stored copy.
        declared = declared_installation(args.project, source)
        wiring = Wiring(lambda: _connection(declared, source.get('BOOKING_MIGRATION_DATABASE_URL', ''), 'migration'),
                        lambda: _connection(declared, source.get('BOOKING_MAINTENANCE_DATABASE_URL', ''), 'maintenance'),
                        package_backup(source))
        journal = move(args.project, expected_root=args.expected_root, source=Path(__file__).resolve().parents[2],
                       operator=args.operator_folder, facts=args.facts, names=names, provider_login=args.provider_login,
                       wiring=wiring, environment=source, stop_after=args.stop_after)
        print(json.dumps({'move': 'done' if 'reported' in journal['steps'] else 'stopped',
                          'steps': [s for s in STEPS if s in journal['steps']]}, sort_keys=True))
        return 0
    except NotGitRoot:
        # Chunk 04 D5: a mirror folder inside a bigger repository is moved from a fresh clone of its own repository.
        print(json.dumps({'status': 'failed', 'code': 'move_not_git_root', 'next': CLONE_ROUTE.replace(
            'docs/contained-setup.md, "From a fresh clone"', 'docs/move-from-1x.md, "From a fresh clone"')}), file=sys.stderr)
        return 1
    except (MoveError, PackageError) as error:
        code = str(error) if isinstance(error, MoveError) else 'move_package_refused'
        refusal = {'status': 'failed', 'code': code}
        if getattr(error, 'detail', None):
            refusal['detail'] = error.detail
        print(json.dumps(refusal), file=sys.stderr)
        return 1
    except Exception:
        print(json.dumps({'status': 'failed', 'code': 'move_failed'}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
