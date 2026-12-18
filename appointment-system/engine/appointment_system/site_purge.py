"""The booking system's page-clearing call (spec S16; the first installation's session 2.3, plan §4.3 item 4).

Every transaction that changes the public read leaves the new revision in its own setting
`appointment_system.public_read_revision` (`refresh_public_read()`, migration 042). After such a
transaction has committed, the process that made it asks the website to clear its cached pages: one
signed `POST` to the fixed configured address `BOOKING_SITE_PURGE_URL`, with
`{"revision": <64 hex>, "timestamp": <seconds>}` and `X-Site-Purge-Signature` = HMAC-SHA-256 over
`site-purge|<origin>|<timestamp>|<revision>` with `BOOKING_SITE_PURGE_KEY` (the website's side is
`hosting/site-purge.mjs`). A 2-second budget, at most one quick retry inside it; a failure is logged
(no address, key or value) and nothing more: pages are never older than 60 seconds anyway (S17).

The address must be `https://` on the installation's own origin; otherwise, or while either value is
missing, the call is off and the configuration evidence says so. While it is off nothing here runs a
statement or opens a connection, so an installation without the two values behaves exactly as before.

Where it is called (each after its own commit): `storage.Store._call` (every database call of the web
application and of the worker's internal routes, every purpose), `service_control.ControlDatabase.call`
(the company area), `tools/setup.py`'s `owner()` (every team tool's owner step: set-up, payments,
messages, privacy) and set-up's `install-schema`. In the hosted application the calls collected during a
request are sent after its answer has been sent (`after_response`), so a visitor's request never waits
for the website; outside a request (the team tools on this computer) the call is made at once.
"""
from contextvars import ContextVar
import hashlib
import hmac
import json
import logging
import re
import time
from urllib.parse import urlsplit

URL_NAME = 'BOOKING_SITE_PURGE_URL'
KEY_NAME = 'BOOKING_SITE_PURGE_KEY'
SETTING = "SELECT current_setting('appointment_system.public_read_revision', true)"
REVISION = re.compile('[a-f0-9]{64}')
KEY = re.compile('[A-Za-z0-9_-]{43,128}')
ADDRESS = re.compile('[\x21-\x7e]{9,512}')
BUDGET = 2.0
RETRY_PAUSE = 0.2
# A walk on this computer may set an httpx transport here (its own certificate), as the provider
# modules take one; nothing in the product sets it.
TRANSPORT = None

log = logging.getLogger('booking.operations')
_collected = ContextVar('booking_site_purge', default=None)
_caller = None
_evidence = {'declared': False, 'usable': False}


class SitePurge:
    """One installation's signed call to its website's clear endpoint; never raises from `send`."""

    def __init__(self, url, key, origin, *, transport=None, clock=time.monotonic, wall=time.time, sleep=time.sleep):
        if type(key) is not str or not KEY.fullmatch(key):
            raise ValueError('Invalid site purge key.')
        if type(url) is not str or not ADDRESS.fullmatch(url) or type(origin) is not str:
            raise ValueError('Invalid site purge address.')
        parts = urlsplit(url)
        if (parts.scheme != 'https' or parts.username is not None or parts.password is not None or parts.query
                or parts.fragment or not parts.hostname or parts.scheme + '://' + parts.netloc != origin):
            raise ValueError('The site purge address must be on the installation origin.')
        self.url, self.origin, self._key = url, origin, key.encode('utf-8')
        self.transport, self.clock, self.wall, self.sleep = transport, clock, wall, sleep

    def signature(self, revision, timestamp):
        message = ('site-purge|' + self.origin + '|' + str(timestamp) + '|' + revision).encode('utf-8')
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def send(self, revision):
        """POST once (one quick retry on a connection failure, 408, 429 or 5xx) inside 2 seconds; True when cleared."""
        if type(revision) is not str or not REVISION.fullmatch(revision):
            return False
        status, attempts = None, 0
        try:
            import httpx
            start = self.clock()
            while attempts < 2:
                left = BUDGET - (self.clock() - start)
                if left < 0.1:
                    break
                attempts += 1
                timestamp = int(self.wall())
                body = json.dumps({'revision': revision, 'timestamp': timestamp}, separators=(',', ':')).encode()
                headers = {'Content-Type': 'application/json', 'X-Site-Purge-Signature': self.signature(revision, timestamp)}
                try:
                    # Each phase gets half of what is left, so connecting and answering stay inside the budget.
                    with httpx.Client(timeout=httpx.Timeout(left / 2), follow_redirects=False, trust_env=False,
                                      transport=self.transport) as client:
                        status = client.post(self.url, content=body, headers=headers).status_code
                except httpx.HTTPError:
                    status = None
                if status is not None and 200 <= status < 300:
                    return True
                if status is not None and status not in (408, 429) and status < 500:
                    break  # a refusal the same call cannot change (a wrong key, a clock outside the window)
                pause = min(RETRY_PAUSE, BUDGET - (self.clock() - start) - 0.1)
                if attempts < 2 and pause > 0:
                    self.sleep(pause)
        except Exception:
            status = None
        self._failed(status, attempts)
        return False

    @staticmethod
    def _failed(status, attempts):
        try:
            from .configuration import project_id
            log.warning(json.dumps(dict(version=1, project=project_id(), stage='site_purge', outcome='failed',
                                        status=status, attempts=attempts), separators=(',', ':')))
        except Exception:
            pass  # A failed log line never changes the committed work.


def configure(environment, *, transport=None):
    """Binds this process's call from its host values (after the installation is loaded); returns the evidence."""
    global _caller, _evidence
    url, key = environment.get(URL_NAME) or '', environment.get(KEY_NAME) or ''
    caller = None
    if url or key:
        try:
            from .configuration import origin
            caller = SitePurge(url, key, origin(), transport=transport if transport is not None else TRANSPORT)
        except Exception:
            caller = None
    _caller = caller
    _evidence = {'declared': bool(url or key), 'usable': caller is not None}
    return dict(_evidence)


def current():
    return _caller


def evidence():
    """For the configuration evidence: whether the values are declared, and whether the call is on."""
    return dict(_evidence)


def pending(connection):
    """Inside the writer's transaction, before its commit: the revision it left, or None (also while off)."""
    if _caller is None:
        return None
    value = connection.execute(SETTING).fetchone()[0]
    return value if type(value) is str and REVISION.fullmatch(value) else None


def committed(revision):
    """After the commit: collected for after the answer inside a request, else sent at once."""
    caller = _caller
    if caller is None or type(revision) is not str or not REVISION.fullmatch(revision):
        return
    collected = _collected.get()
    if collected is not None:
        collected.append(revision)
        return
    caller.send(revision)


class AfterResponse:
    """The hosted ASGI application, with each request's committed clear calls made after its answer."""

    # No attribute is passed through to the wrapped application (review (b) finding 13): Vercel's Python
    # runtime serves an object's `asgi` attribute when it has one, so a future framework attribute of that
    # name, reached through delegation, would bypass this wrapper. The host sees only this ASGI callable.
    def __init__(self, app, caller):
        self.app, self.caller = app, caller

    async def __call__(self, scope, receive, send):
        if scope.get('type') != 'http':
            return await self.app(scope, receive, send)
        revisions = []
        token = _collected.set(revisions)
        try:
            await self.app(scope, receive, send)
        finally:
            _collected.reset(token)
            if revisions:
                await self._clear(list(revisions))

    async def _clear(self, revisions):
        import anyio
        # The writes are committed: clear even when the request was cancelled after them.
        with anyio.CancelScope(shield=True):
            for revision in revisions:
                try:
                    await anyio.to_thread.run_sync(self.caller.send, revision)
                except Exception:
                    pass


def after_response(app):
    """`app` unchanged while the call is off (every installation without the two values)."""
    return app if _caller is None else AfterResponse(app, _caller)
