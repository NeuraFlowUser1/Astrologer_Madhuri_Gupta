"""The light public read (specification S19): one database call, nothing of the booking application.

Visitors' pages are drawn from this answer, so its process stays small. Besides the standard
library it uses the contained release check, the project settings loader, the declared connection
check (which needs nothing more than the loader already brought) and psycopg with the engine's TLS
root, never the hosted application or a provider module. Any failure answers 503 and writes one line to
standard error (the host's log: a fixed stage and the exception's class name, never a message or a value),
and every answer says `Cache-Control: no-store`: the drawn pages are the only cached layer (S17).

One module answers two addresses (session 3.1, C6): `/api/public-read` the read and
`/api/openings` her next free times (plan §4.5); any other path answers 404. Before either, the
request must name the installation's own website address, exactly as the booking application's
`hosting.CanonicalHost` requires (session 3.1, R1): any other Host, or none, answers 421. When the
host value `BOOKING_PUBLIC_READ_KEY` is set (the first installation's session 2.3, C6), a request must also carry
it in `X-Site-Read` (compared in constant time) or it answers the unknown address's 404, before any
database connection; unset, nothing changes. Each request is one connection as the read's own login
and one query, in a READ COMMITTED, READ ONLY transaction.
"""
import hmac
import json
import re
import sys
from pathlib import Path

import certifi
import psycopg

from .configuration import load, origin
from .connection import checked_config
from .runtime import hosted_release

PURPOSE = 'public_read'
HEADERS = (('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'), ('X-Content-Type-Options', 'nosniff'))
UNAVAILABLE = json.dumps({'code': 'temporarily_unavailable',
                          'message': 'We cannot complete this request right now. Please try again shortly.'}).encode()
NOT_ALLOWED = json.dumps({'code': 'method_not_allowed'}).encode()
NOT_FOUND = json.dumps({'code': 'not_found'}).encode()
MISDIRECTED = json.dumps({'code': 'website_address_required'}).encode()
REVISION = re.compile('[a-f0-9]{64}')
PROVIDER = re.compile('[a-z0-9][a-z0-9-]{0,79}')
DAY = re.compile('[0-9]{4}-[0-9]{2}-[0-9]{2}')
CLOCK = re.compile('[0-9]{2}:[0-9]{2}')
SITE_KEY = re.compile('[A-Za-z0-9_-]{43,128}')
# The address each answer is served at. Each has its own generated entry file, byte-identical
# (`api/public-read.py`, `api/openings.py`, written by `tools/install/host.py`; the first installation's session 2.3,
# C4), so no rewrite is needed: the module dispatches by the request's own path.
ROUTES = {'/api/public-read': 'read', '/api/openings': 'openings'}


def log(stage, error):
    """One line in the host's log for a failure that answers 503 (review (b) finding 2): a fixed stage and the
    exception's class name only, never its message, a value, an address or anything of the environment."""
    print('appointment-system: the public read is unavailable (' + stage + '): ' + type(error).__name__,
          file=sys.stderr)


def answer(start_response, status, body, *extra):
    start_response(status, [('Content-Type', 'application/json'), ('Content-Length', str(len(body))), *HEADERS, *extra])
    return [body]


def unavailable(environ, start_response):
    return answer(start_response, '503 Service Unavailable', UNAVAILABLE)


def site_key(environment):
    """`BOOKING_PUBLIC_READ_KEY` as bytes, or None while it is unset or empty (other installations).

    A value that is set but not 43-128 characters of `A-Z a-z 0-9 _ -` refuses the whole entry, which
    then answers 503 on every request: a mistyped key never opens the read to everyone.
    """
    value = environment.get('BOOKING_PUBLIC_READ_KEY')
    if value is None or value == '':
        return None
    if type(value) is not str or not SITE_KEY.fullmatch(value):
        raise ValueError('Invalid site read key.')
    return value.encode()


def openings_list(value):
    """At most three starts, each exactly {date, time}, earliest first (the contract of §4.5)."""
    return (type(value) is list and len(value) <= 3
            and all(type(item) is dict and set(item) == {'date', 'time'} and type(item['date']) is str
                    and type(item['time']) is str and DAY.fullmatch(item['date']) and CLOCK.fullmatch(item['time'])
                    for item in value)
            and all((first['date'], first['time']) < (second['date'], second['time'])
                    for first, second in zip(value, value[1:])))


class PublicRead:
    """A WSGI application: per request one connection as the read's own login, one query."""

    def __init__(self, dsn, target, key=None):
        checked_config(dsn, target['host'], purpose=PURPOSE)
        self.dsn, self.host = dsn, target['host']
        # The website's own key (`site_key`), or None: then every request with the right host may read.
        self.key = key
        # The website's own address, from the one source hosting.CanonicalHost reads (the bound
        # installation's origin), taken once per process as there.
        self.site = origin().split('://', 1)[1]

    def value(self, statement):
        config = checked_config(self.dsn, self.host, purpose=PURPOSE)
        config.update(sslmode='verify-full', sslrootcert=certifi.where(), connect_timeout=3)
        with psycopg.connect(**config, prepare_threshold=None) as connection:
            # READ COMMITTED (the default) and READ ONLY: each answer function takes its one snapshot
            # after the caller check's wait on the maintenance barrier (S16, C12).
            connection.read_only = True
            connection.execute("SET LOCAL statement_timeout='3s'")
            connection.execute("SET LOCAL lock_timeout='2s'")
            return connection.execute(statement).fetchone()[0]

    def read(self):
        value = self.value('SELECT appointment_system.public_read()')
        # The database built the body and the revision of that very body; only its shape is checked.
        if (type(value) is not dict or set(value) != {'body', 'revision'} or type(value['revision']) is not str
                or not REVISION.fullmatch(value['revision']) or type(value['body']) is not dict
                or value['body'].get('contract') != 1 or 'revision' in value['body']):
            raise ValueError('Unexpected public read.')
        return json.dumps(value['body'] | {'revision': value['revision']}, ensure_ascii=False,
                          sort_keys=True, separators=(',', ':')).encode()

    def openings(self):
        value = self.value('SELECT appointment_system.public_openings()')
        # The database built the whole answer; only its shape is checked, as for the read.
        if (type(value) is not dict or set(value) != {'contract', 'revision', 'providers'}
                or type(value['contract']) is not int or value['contract'] != 1
                or type(value['revision']) is not str or not REVISION.fullmatch(value['revision'])
                or type(value['providers']) is not dict
                or not all(type(key) is str and PROVIDER.fullmatch(key) and openings_list(starts)
                           for key, starts in value['providers'].items())):
            raise ValueError('Unexpected openings.')
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()

    def __call__(self, environ, start_response):
        # CanonicalHost's rule, before the method and the path: exactly the origin's host.
        if environ.get('HTTP_HOST') != self.site:
            return answer(start_response, '421 Misdirected Request', MISDIRECTED)
        route = ROUTES.get(environ.get('PATH_INFO'))
        if route is None:
            return answer(start_response, '404 Not Found', NOT_FOUND)
        if self.key is not None:
            # The site key (C6), before the method and before any database connection: a stranger's
            # request gets exactly the unknown address's answer.
            given = environ.get('HTTP_X_SITE_READ', '')
            if not hmac.compare_digest((given if type(given) is str else '').encode(), self.key):
                return answer(start_response, '404 Not Found', NOT_FOUND)
        method = environ.get('REQUEST_METHOD')
        if method not in ('GET', 'HEAD'):
            return answer(start_response, '405 Method Not Allowed', NOT_ALLOWED, ('Allow', 'GET, HEAD'))
        try:
            body = getattr(self, route)()
        except Exception as error:  # S19: whatever failed, the visitor gets 503 and nothing about the cause.
            log(route, error)
            return unavailable(environ, start_response)
        result = answer(start_response, '200 OK', body)
        return [b''] if method == 'HEAD' else result


def create_public_read(project_file, environment):
    """Bound once per process, like the hosted application: its own verified copy and settings.

    The copy is bound by `runtime.hosted_release` (the strict check; D-116's value refused wherever it is present),
    exactly as `api/index.py`.
    """
    stage = 'release'
    try:
        root, _ = hosted_release(project_file, environment)
        stage = 'settings'
        path = Path(project_file).absolute()
        # The binding runtime.create_application makes, without importing what that one starts.
        if (path != root.parent / 'appointment-settings/project.json'
                or any(value.is_symlink() for value in (path, *path.parents))):
            raise ValueError('This package requires its own project settings.')
        facts = load(path).installation.document
        stage = 'host'
        if (environment.get('VERCEL') != '1' or environment.get('VERCEL_ENV') != 'production'
                or facts['environment'] != 'production'):
            raise ValueError('Only the production host serves the public read.')
        stage = 'site key'
        key = site_key(environment)
        stage = 'connection settings'
        return PublicRead(environment['BOOKING_PUBLIC_READ_DATABASE_URL'], facts['database_targets'][PURPOSE], key)
    except Exception as error:  # S19: a read that cannot start answers 503 rather than failing to load.
        log(stage, error)
        return unavailable
