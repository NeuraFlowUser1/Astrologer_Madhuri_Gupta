"""The plug's operator tool (contract `docs/room-plug.md` §23): run on the team's own computer only, from this release
folder, never by the web host. Guide: `docs/plug-operator.md`.

    python -m tools.plug shut [--reason "..."]          python -m tools.plug shut --all [--reason "..."]
    python -m tools.plug reopen [--reason "..."]
    python -m tools.plug status
    python -m tools.plug booking-off --reason "..."      python -m tools.plug booking-on [--reason "..."]
    python -m tools.plug limits --reads <n> --writes <n> --hourly <n>

Every step goes through this installation's database owner login: its address comes from
`BOOKING_MIGRATION_DATABASE_URL` or, when that is not set, from a hidden prompt; it is never an argument and never
printed. `shut --all` reads one database address per line from a pipe (the operator store's own output), never from a
terminal. `booking-off` and `booking-on` then ring the website's worker with `BOOKING_WAKE_KEY` when it is set, so the
public pages follow within about a minute; without it, or when the ring fails, the worker's next tick publishes the
change. Every step prints one JSON line of fixed words, counts and public key thumbprints: never a person, an
address or a secret.

People, their keys and their passwords live only in the room (RD-48): this tool never adds or removes anyone. `reopen`
is refused while a rotation of the room's signing keys is due (the security review's H2).
"""
import argparse
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import re
import sys
import uuid
import warnings

_entry = Path(__file__).absolute()
if any(path.is_symlink() for path in (_entry, *_entry.parents)):
    raise SystemExit('Contained plug links are forbidden.')
_root = _entry.parents[1]
sys.path[:0] = [str(_root), str(_root / 'engine')]

STEPS = ('shut', 'reopen', 'status', 'booking-off', 'booking-on', 'limits')
DATABASE = 'BOOKING_MIGRATION_DATABASE_URL'
WAKE_KEY = 'BOOKING_WAKE_KEY'
MAX_SITES = 200
_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')
_ADDRESS_KEYS = frozenset({'host', 'port', 'dbname', 'user', 'password', 'sslmode', 'sslrootcert', 'channel_binding'})
REASONS = {'shut': 'Shut by the operator tool', 'reopen': 'Reopened by the operator tool',
           'booking-on': 'Booking switched on by the operator tool'}
# Database refusals as the tool's own codes; anything else is `plug_failed`.
_SQLSTATES = {'P0422': 'plug_request_invalid', 'P0409': 'plug_state_changed', '42501': 'plug_login_refused',
              '42883': 'plug_not_installed', 'P0503': 'plug_database_busy'}


class PlugToolError(Exception):
    @property
    def code(self):
        return self.args[0]


# ---------- the steps, each one call of migration 061 or 062 ----------

class Steps:
    """One installation's steps over an open connection (psycopg's `execute(...).fetchone()`)."""

    def __init__(self, connection):
        self.connection = connection

    def _one(self, statement, parameters=(), success=None):
        try:
            value = self.connection.execute(statement, parameters).fetchone()[0]
        except Exception as error:
            raise PlugToolError(_SQLSTATES.get(getattr(error, 'sqlstate', None), 'plug_failed')) from None
        if not isinstance(value, dict) or type(value.get('code')) is not str:
            raise PlugToolError('plug_answer_invalid')
        if success is not None and value['code'] not in success:
            raise PlugToolError('plug_' + value['code'] if re.fullmatch(r'[a-z_]{1,40}', value['code'])
                                else 'plug_answer_invalid')
        return value

    def shut(self, reason):
        return self._one('SELECT appointment_system.plug_operator_shut(%s)', (reason,))

    def reopen(self, reason):
        return self._one('SELECT appointment_system.plug_reopen(%s)', (reason,), success=('reopened',))

    def status(self):
        return self._one('SELECT appointment_system.plug_operator_status()')

    def booking(self, operation, enabled, reason):
        try:
            value = self.connection.execute('SELECT appointment_system.operator_booking_switch(%s,%s,%s)',
                                            (operation, enabled, reason)).fetchone()[0]
        except Exception as error:
            raise PlugToolError(_SQLSTATES.get(getattr(error, 'sqlstate', None), 'plug_failed')) from None
        if not isinstance(value, dict) or not isinstance(value.get('receipt'), dict):
            raise PlugToolError('plug_answer_invalid')
        return {'code': 'switched', 'operation_id': str(operation), 'requested_enabled': value['receipt'].get(
            'requested_enabled'), 'progress': value.get('progress')}

    def limits(self, reads, writes, hourly):
        return self._one('SELECT appointment_system.plug_operator_limits(%s,%s,%s)', (reads, writes, hourly))


# ---------- reaching the databases ----------

def hidden(prompt):
    if not sys.stdin.isatty():
        raise PlugToolError('plug_private_terminal_required')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise PlugToolError('plug_private_terminal_required') from None


@contextmanager
def open_site(source):
    """This installation's database, through its owner login, in one owner transaction (the team tools' own
    guard: `tools.setup.owner` checks the login and the installation). Yields (connection, project id)."""
    from appointment_system.runtime import contained_release
    from appointment_system.configuration import load
    from tools.install.connections import migration_connection
    from tools.setup import installed, owner
    from appointment_system import site_purge
    root, _ = contained_release()
    profile = load(root.parent / 'appointment-settings/project.json')
    site_purge.configure(source)
    address = source.get(DATABASE) or hidden('Database owner address (input hidden): ')
    source.pop(DATABASE, None)
    with migration_connection(address, profile.installation) as connection:
        with owner(connection, profile.installation):
            installed(connection, profile.installation)
            yield connection, profile.installation.document['project_id']


def address_config(address):
    """One operator-store address for `shut --all`: a password login with verified TLS and nothing else."""
    from psycopg.conninfo import conninfo_to_dict
    try:
        config = conninfo_to_dict(address)
    except Exception:
        raise PlugToolError('plug_address_invalid') from None
    if (set(config) - _ADDRESS_KEYS or not config.get('host') or not config.get('dbname') or not config.get('user')
            or not config.get('password') or config.get('sslmode', 'verify-full') not in ('require', 'verify-full')
            or config.get('channel_binding', 'require') not in ('prefer', 'require')):
        raise PlugToolError('plug_address_invalid')
    return config


@contextmanager
def open_address(address):
    """One website of the operator store, with the migration login's connection rules; yields (connection, project)."""
    import certifi
    import psycopg
    config = address_config(address)
    config.update(sslmode='verify-full', sslrootcert=certifi.where(), channel_binding='require', connect_timeout=5,
                  prepare_threshold=None, autocommit=True)
    try:
        with psycopg.connect(**config) as connection:
            with connection.transaction():
                connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
                project = connection.execute("SELECT specification->>'project_id' FROM appointment_system.installation "
                                             'WHERE singleton').fetchone()
                yield connection, project[0] if project else None
    except psycopg.Error:
        raise PlugToolError('plug_connection_unavailable') from None


def addresses(stream):
    """The operator store's addresses, one per line, only from a pipe or a file (never typed)."""
    if stream.isatty():
        raise PlugToolError('plug_addresses_from_pipe_required')
    found = [line.strip() for line in stream.read(MAX_SITES * 4096).splitlines() if line.strip()]
    if not 1 <= len(found) <= MAX_SITES or len(set(found)) != len(found):
        raise PlugToolError('plug_addresses_invalid')
    return found


def ring(source):
    """Ask the website's worker to publish now (best effort): sent, failed or not_configured."""
    key = source.pop(WAKE_KEY, None)
    if not key:
        return 'not_configured'
    try:
        from appointment_system.configuration import worker_origin
        from appointment_system.wake import WakePublisher
        return 'sent' if WakePublisher(worker_origin() + '/wake', key).publish() else 'failed'
    except Exception:
        return 'failed'


# ---------- the command line ----------

def _reason(args, step, least=1, most=500):
    reason = (args.reason if args.reason is not None else REASONS.get(step, '')).strip()
    if not least <= len(reason) <= most or any(ord(c) < 32 or ord(c) == 127 for c in reason):
        raise PlugToolError('plug_reason_invalid')
    return reason


def _work(args):
    """The step as a function of `Steps`, checked before any connection is made."""
    step = args.step
    if step in ('shut', 'reopen'):
        reason = _reason(args, step)
        return (lambda steps: steps.shut(reason)) if step == 'shut' else (lambda steps: steps.reopen(reason))
    if step == 'status':
        return lambda steps: steps.status()
    if step in ('booking-off', 'booking-on'):
        if step == 'booking-off' and args.reason is None:
            raise PlugToolError('plug_reason_required')
        reason = _reason(args, step, 5, 300)
        operation = uuid.uuid4() if args.operation is None else _operation(args.operation)
        return lambda steps: steps.booking(operation, step == 'booking-on', reason)
    if not (1 <= (args.reads or 0) <= 6000 and 1 <= (args.writes or 0) <= 600 and 1 <= (args.hourly or 0) <= 100000):
        raise PlugToolError('plug_limits_invalid')
    return lambda steps: steps.limits(args.reads, args.writes, args.hourly)


def _operation(text):
    if not _UUID.match(text) or text == str(uuid.UUID(int=0)):
        raise PlugToolError('plug_operation_invalid')
    return uuid.UUID(text)


def parser():
    made = argparse.ArgumentParser(description="The plug's operator steps for this installation; addresses are never "
                                               'arguments and never printed.')
    made.add_argument('step', choices=STEPS)
    made.add_argument('--all', action='store_true', help="shut: every website whose address arrives on the pipe")
    made.add_argument('--reason', help='shut, reopen (1-500 characters); booking-off, booking-on (5-300)')
    made.add_argument('--operation', help='booking-off, booking-on: repeat an earlier attempt with its operation id')
    made.add_argument('--reads', type=int, help='limits: reads a minute (1-6000)')
    made.add_argument('--writes', type=int, help='limits: writes a minute (1-600)')
    made.add_argument('--hourly', type=int, help='limits: requests an hour (1-100000)')
    return made


def _print(line, stream=None):
    print(json.dumps(line, sort_keys=True, ensure_ascii=False, default=str), file=stream or sys.stdout)


def run(args, source, *, site=open_site, address=open_address, wake=ring, stdin=None):
    """One step. Returns the exit status; prints one JSON line per website."""
    work = _work(args)
    if args.all:
        if args.step != 'shut':
            raise PlugToolError('plug_all_only_for_shut')
        failed = 0
        for index, value in enumerate(addresses(stdin or sys.stdin), 1):
            try:
                with address(value) as (connection, project):
                    answer = work(Steps(connection))
                _print({'step': 'shut', 'site': index, 'project': project, **answer})
            except PlugToolError as error:
                failed += 1
                _print({'step': 'shut', 'site': index, 'status': 'failed', 'code': error.code}, sys.stderr)
        return 1 if failed else 0
    with site(source) as (connection, project):
        answer = work(Steps(connection))
    if args.step in ('booking-off', 'booking-on'):
        answer['ring'] = wake(source)
    _print({'project': project, 'step': args.step, **answer})
    return 0


def failure(error):
    """The code printed for a failed step: the tool's own, or the setup and connection guards' own fixed words."""
    if isinstance(error, PlugToolError):
        return error.code
    words = str(error)
    if type(error).__name__ in ('SetupError', 'ConversionError') and re.fullmatch(r'[a-z][a-z_]{2,79}', words):
        return words
    return 'plug_failed'


def main(argv=None, environment=None):
    args = parser().parse_args(argv)
    source = dict(os.environ if environment is None else environment)
    try:
        return run(args, source)
    except (KeyboardInterrupt, EOFError):
        print('Plug step cancelled.', file=sys.stderr)
        return 1
    except Exception as error:
        _print({'status': 'failed', 'step': args.step, 'code': failure(error)}, sys.stderr)
        return 1
    finally:
        source.clear()


if __name__ == '__main__':
    raise SystemExit(main())
