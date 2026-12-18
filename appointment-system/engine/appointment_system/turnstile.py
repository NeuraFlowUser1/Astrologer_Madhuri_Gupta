"""Cloudflare Turnstile's server check (plan session 3.4 §4.14; calls C13, C20).

One siteverify call per request. A token passes only when Cloudflare answers success for this
installation's own host, the one action expected (`phone_code`, `interest`, `direct_booking`) and a
challenge solved within 300 seconds. The request's own id is sent as Cloudflare's idempotency key, so a
retry of the same request is judged again instead of failing on a spent token. Cloudflare's published
test secrets (always pass, always fail, already spent) are used only in test and development
installations; in production they make the check unavailable. The secret never appears in a repr, an
answer or a log, and no token or verdict is stored.
"""
from dataclasses import dataclass,field
from datetime import datetime,timedelta,timezone
import json
import re
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from .request_budget import BudgetExpired,provider_timeout,chunks

ENDPOINT='https://challenges.cloudflare.com/turnstile/v0/siteverify'
SECRET_NAME='BOOKING_TURNSTILE_SECRET'
# The visitor's four checks (`booking_lookup`: "My booking" by code, chunk 04 B3, request K-5). The staff sign-in code's
# action went with the website's sign-ins (064; chunk 04 D4).
ACTIONS=frozenset({'phone_code','interest','direct_booking','booking_lookup'})
TOKEN=re.compile(r'[!-~]{1,2048}\Z')
SECRET=re.compile(r'[!-~]{8,256}\Z')
# The three published test secrets: 1x… passes, 2x… fails, 3x… answers "already spent".
TEST_SECRET=re.compile(r'[123]x0{31}AA\Z')
# Cloudflare answers every test secret with this host and no action.
TEST_HOST='example.com'
MAX_AGE=timedelta(seconds=300)
SKEW=timedelta(seconds=30)
# Errors that say the check itself cannot be made (our secret or request, or Cloudflare's fault),
# as opposed to a token that does not pass.
UNAVAILABLE_ERRORS=frozenset({'missing-input-secret','invalid-input-secret','bad-request','internal-error'})

VERIFIED='verified'
REFUSED='refused'
UNAVAILABLE='unavailable'


def _now():
    return datetime.now(timezone.utc)


def _solved_at(value):
    if type(value) is not str or len(value)>64:
        return None
    try:
        moment=datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None and moment.utcoffset() is not None else None


@dataclass(frozen=True)
class Turnstile:
    secret:str=field(repr=False)
    hostname:str
    environment:str
    transport:object=field(default=None,repr=False,compare=False)
    clock:object=field(default=_now,repr=False,compare=False)

    def __post_init__(self):
        if (type(self.secret) is not str or not SECRET.fullmatch(self.secret)
                or type(self.hostname) is not str or not 1<=len(self.hostname)<=253
                or self.environment not in ('development','test','production')):
            raise ValueError('Turnstile configuration is invalid.')

    @classmethod
    def from_environment(cls,environment,*,transport=None):
        """The host value and the installation's own host; None when the value is missing or malformed."""
        from .configuration import installation
        try:
            facts=installation()
            host=urlsplit(facts['origin']).hostname
            return cls(environment[SECRET_NAME],host,facts['environment'],transport=transport)
        except (KeyError,TypeError,ValueError):
            return None

    @property
    def test_secret(self):
        return TEST_SECRET.fullmatch(self.secret) is not None

    @property
    def usable(self):
        """C20: a published test secret always passes, so production never uses one."""
        return not (self.test_secret and self.environment=='production')

    def evidence(self):
        return {'configured':True,'test_secret':self.test_secret,'usable':self.usable}

    def verify(self,token,action,*,idempotency_key):
        """`verified`, `refused` (the token does not pass) or `unavailable` (the check cannot be made)."""
        if action not in ACTIONS:
            raise ValueError('Unsupported Turnstile action.')
        key=str(UUID(str(idempotency_key)))
        if not self.usable:
            return UNAVAILABLE
        if type(token) is not str or not TOKEN.fullmatch(token):
            return REFUSED
        body=json.dumps({'secret':self.secret,'response':token,'idempotency_key':key},separators=(',',':')).encode()
        try:
            with httpx.Client(transport=self.transport,timeout=provider_timeout(5),trust_env=False,follow_redirects=False) as client:
                with client.stream('POST',ENDPOINT,content=body,headers={'Content-Type':'application/json',
                                                                         'Accept':'application/json'}) as response:
                    raw=bytearray()
                    for chunk in chunks(response):
                        raw.extend(chunk)
                        if len(raw)>16384:
                            return UNAVAILABLE
                    if response.status_code!=200:
                        return UNAVAILABLE
                    answer=json.loads(bytes(raw))
        except (BudgetExpired,httpx.HTTPError,ValueError,UnicodeError,RecursionError):
            return UNAVAILABLE
        return self.judge(answer,action)

    def judge(self,answer,action):
        """Cloudflare's answer against this installation: host, action and the 300-second window."""
        if not isinstance(answer,dict) or type(answer.get('success')) is not bool:
            return UNAVAILABLE
        errors=answer.get('error-codes',[])
        if not isinstance(errors,list):
            return UNAVAILABLE
        if answer['success'] is not True:
            return UNAVAILABLE if any(error in UNAVAILABLE_ERRORS for error in errors if type(error) is str) else REFUSED
        practice=self.test_secret and self.environment!='production'
        hostname=answer.get('hostname')
        if hostname!=self.hostname and not (practice and hostname==TEST_HOST):
            return REFUSED
        if answer.get('action')!=action and not (practice and 'action' not in answer):
            return REFUSED
        solved=_solved_at(answer.get('challenge_ts'))
        now=self.clock()
        if solved is None or solved>now+SKEW or now-solved>MAX_AGE:
            return REFUSED
        return VERIFIED
