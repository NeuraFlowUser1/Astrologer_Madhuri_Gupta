"""The visitor's phone code for a booking paid at the consultation (plan session 3.4 §4.13; E3, E5;
calls C10, C13; migration 054).

POST /api/phone-code/start {phone, language, turnstile_token}, /resend {challenge} and /check
{challenge, code}, bound to the booking context cookie as booking_verification.py. Python makes the
6-digit code, its keyed digest (key purpose `phone-code-digest`) and the code sealed for the SMS
(`message-values-encryption`); the database keeps the digest, the limits and the single-use grant, and
the outbox keeps the sealed code until the SMS is sent. No answer carries the code or the number, and a
code is never logged. Start needs a passing Turnstile check (C13); the SMS goes on the
`verification_sms` lane, so without a usable message mode, SMS connection or code message nothing is
stored and the answer is `code_unavailable`.
"""
from dataclasses import dataclass,field
import re
import secrets
from typing import Literal
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator

from .access import COOKIE_NAME,context_identifier,parse_context,authorize_context
from .connection import StorageUnavailable
from .errors import Rejected
from .keys import KeyRing,independent
from .models import BookingInput
from .protected_records import ProtectedRecords
from .receipt_view import timestamp
from .serialization import canonical

DIGEST_KEYS='BOOKING_PHONE_CODE_DIGEST_KEYS'
VALUES_KEYS='BOOKING_MESSAGE_VALUES_KEYS'
SEALED_PURPOSE='appointment:v1:phone-code'
GRANT_PURPOSE='appointment:v1:phone-grant'
GRANT=re.compile(r'[a-f0-9]{64}\Z')
CHALLENGE=re.compile(r'challenge:([0-9a-f-]{36}):[1-3]\Z')
CODE=re.compile(r'[0-9]{6}\Z')

# Every answer the three routes can give besides success, with its HTTP status (plan §7's codes).
STATUS={'context_expired':403,'request_conflict':409,'invalid_request':422,'code_unavailable':503,
        'turnstile_required':409,'turnstile_unavailable':503,'code_wait':429,'code_sends_used':429,
        'code_tries_used':429,'code_limit_reached':429,'code_wrong':422,'code_expired':410}
RETRY_AFTER={'code_sends_used':'600','code_tries_used':'600','code_limit_reached':'3600'}


def record(challenge):
    return 'phone-code:'+str(UUID(str(challenge)))


@dataclass(frozen=True)
class MessageValues:
    """The values only the code SMS carries, sealed for the outbox (the worker opens them to send)."""
    cipher:ProtectedRecords=field(repr=False)

    def __post_init__(self):
        if not isinstance(self.cipher,ProtectedRecords) or self.cipher.ring.purpose!='message-values-encryption':
            raise ValueError('Message values require their own key.')

    @classmethod
    def from_environment(cls,environment):
        from .secret_configuration import ring
        return cls(ProtectedRecords(ring(environment,VALUES_KEYS,'message-values-encryption')))

    def seal(self,challenge,code):
        if type(code) is not str or not CODE.fullmatch(code):
            raise ValueError('A code is six digits.')
        return self.cipher.seal(record(challenge),{'purpose':SEALED_PURPOSE,'challenge_id':str(UUID(str(challenge))),'code':code})

    def open(self,challenge,sealed):
        try:
            value=self.cipher.open(record(challenge),sealed,purpose=SEALED_PURPOSE)
        except Rejected:
            raise ValueError('The sealed code cannot be opened.') from None
        if set(value)!={'purpose','challenge_id','code'} or value['challenge_id']!=str(UUID(str(challenge))) \
                or type(value['code']) is not str or not CODE.fullmatch(value['code']):
            raise ValueError('The sealed code is invalid.')
        return value['code']


@dataclass(frozen=True)
class PhoneCodeSecrets:
    digest_key:KeyRing=field(repr=False)
    values:MessageValues=field(repr=False)

    def __post_init__(self):
        if (not isinstance(self.digest_key,KeyRing) or self.digest_key.purpose!='phone-code-digest'
                or not isinstance(self.values,MessageValues)):
            raise ValueError('The phone code requires separate keys.')
        independent((self.digest_key,self.values.cipher.ring))

    @classmethod
    def from_environment(cls,environment):
        from .secret_configuration import ring
        return cls(ring(environment,DIGEST_KEYS,'phone-code-digest'),MessageValues.from_environment(environment))

    @property
    def cipher(self):
        return self.values.cipher

    def digest(self,challenge,code,*,key_id=None):
        """The keyed digest the database compares; bound to the challenge, never to a generation."""
        return self.digest_key.digest('phone-code:code',canonical([str(UUID(str(challenge))),str(code)]),key_id=key_id)

    def new_code(self,challenge):
        """A fresh code for one send: (code digest, the active key's id, the sealed code)."""
        code=f'{secrets.randbelow(1000000):06d}'
        return self.digest(challenge,code),self.digest_key.active,self.values.seal(challenge,code)

    def grant_digest(self,context,grant):
        """The keyed digest the database keeps and checkout compares (never the grant itself). The active
        key: a key rotation ends the grants issued before it (they live 30 minutes)."""
        if type(grant) is not str or not GRANT.fullmatch(grant):
            raise ValueError('A grant is 64 hex.')
        return self.digest_key.digest('phone-code:grant',canonical([str(UUID(str(context))),grant]))

    def new_grant(self,operation,context):
        """A grant for one check: (the grant, its keyed digest, the grant sealed for a retry of `operation`)."""
        grant=secrets.token_hex(32)
        sealed=self.values.cipher.seal('phone-grant:'+str(UUID(str(operation))),{'purpose':GRANT_PURPOSE,'grant':grant})
        return grant,self.grant_digest(context,grant),sealed

    def open_grant(self,operation,sealed):
        try:
            value=self.values.cipher.open('phone-grant:'+str(UUID(str(operation))),sealed,purpose=GRANT_PURPOSE)
        except Rejected:
            raise ValueError('The sealed grant cannot be opened.') from None
        if set(value)!={'purpose','grant'} or type(value['grant']) is not str or not GRANT.fullmatch(value['grant']):
            raise ValueError('The sealed grant is invalid.')
        return value['grant']


def open_values(keys,job):
    """The code SMS's values for the `verification_sms` lane: {'code': '<6 digits>'}. ValueError otherwise."""
    values=keys.values if isinstance(keys,PhoneCodeSecrets) else keys
    if not isinstance(values,MessageValues) or not isinstance(job,dict):
        raise ValueError('Message values are unavailable.')
    snapshot=job.get('snapshot')
    challenge=snapshot.get('challenge_id') if isinstance(snapshot,dict) else None
    matched=CHALLENGE.fullmatch(job.get('event_key') or '') if type(job.get('event_key')) is str else None
    if (job.get('subject')!='code' or type(challenge) is not str or matched is None
            or matched.group(1)!=challenge or type(job.get('values_ciphertext')) is not str):
        raise ValueError('This job carries no code.')
    return {'code':values.open(challenge,job['values_ciphertext'])}


class StartCode(BaseModel):
    # The visitor's own request id (review (b) I1): a retry of the same request gets the same answer, and
    # on start it is also Cloudflare's idempotency key.
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    operation_id:UUID
    phone:str=Field(min_length=7,max_length=32)
    # Hinglish (`hi-Latn`, chunk 04 B1, RD-95): 079's start accepts it.
    language:Literal['en','hi','hi-Latn']
    turnstile_token:str|None=Field(default=None,min_length=1,max_length=2048)

    @field_validator('phone')
    @classmethod
    def mobile(cls,value):
        return BookingInput.international_mobile(value)


class ResendCode(BaseModel):
    model_config=ConfigDict(extra='forbid')
    operation_id:UUID
    challenge:UUID


class CheckCode(ResendCode):
    code:str=Field(pattern=r'^[0-9]{6}$')


def public_answer(value):
    """Only the code and its own facts; never a job, a code or a number."""
    if not isinstance(value,dict):
        raise StorageUnavailable()
    code=value.get('code')
    if code=='code_sent':
        try:
            public={'code':code,'challenge':str(UUID(str(value['challenge']))),'expires_at':value['expires_at'],
                    'resend_at':value['resend_at'],'sends_left':value['sends_left'],'tries_left':value['tries_left']}
        except (KeyError,TypeError,ValueError):
            raise StorageUnavailable() from None
        return public
    if code=='verified':
        # The check route opens the sealed grant itself (verified_answer); nothing else may pass one on.
        raise StorageUnavailable()
    if code not in STATUS:
        raise StorageUnavailable()
    body={'code':code}
    headers=None
    if code=='code_wrong' and type(value.get('tries_left')) is int:
        body['tries_left']=value['tries_left']
    if code=='code_wait':
        wait=value.get('retry_after')
        wait=wait if type(wait) is int and 1<=wait<=30 else 30
        body['retry_after']=wait
        headers={'Retry-After':str(wait)}
    elif code in RETRY_AFTER:
        headers={'Retry-After':RETRY_AFTER[code]}
    return JSONResponse(body,STATUS[code],headers=headers)


def refused(code):
    return JSONResponse({'code':code},STATUS[code])


def verified_answer(keys,operation,value):
    """A passing check: the grant, opened from the seal the database kept for this operation."""
    if not isinstance(value,dict) or 'expires_at' not in value or type(value.get('grant_sealed')) is not str:
        raise StorageUnavailable()
    try:grant=keys.open_grant(operation,value['grant_sealed'])
    except ValueError:raise StorageUnavailable() from None
    return {'code':'verified','grant':grant,'expires_at':value['expires_at']}


def add_phone_code_routes(app,store,settings,keys,turnstile,browser_request,limit,wake=None,*,message_mode=None,deliver=None):
    """`keys` a PhoneCodeSecrets or None; `turnstile` a turnstile.Turnstile or None; `message_mode` the
    installation's message mode (message_mode.py): without one that can send, no code is started."""
    def context(request):
        browser_request(request);limit(request,'checkout',booking=True)
        token=request.cookies.get(COOKIE_NAME);identifier=context_identifier(token,settings.context_key)
        snapshot=store.context_snapshot(identifier);row=snapshot.get('context')
        if row:row=dict(row,expires_at=timestamp(row['expires_at']))
        identifier,digest=parse_context(token,settings.context_key,row)
        authorize_context(row,digest,timestamp(snapshot['server_now']))
        return str(identifier)

    def sendable():
        return keys is not None and message_mode is not None and message_mode.sendable() is None

    def sent(result):
        answer=public_answer(result)
        if isinstance(answer,dict) and answer.get('code')=='code_sent' and isinstance(result.get('job'),str):
            # The code SMS is due at once: wake its lane (and send it now when the host offers that).
            if deliver is not None:
                try:deliver(result['job'])
                except Exception:pass
            if wake is not None:
                try:wake.publish()
                except Exception:pass
        return answer

    @app.post('/api/phone-code/start')
    def start(request:Request,body:StartCode):
        identifier=context(request)
        if not sendable():return refused('code_unavailable')
        operation=body.operation_id
        from .turnstile import VERIFIED,UNAVAILABLE,REFUSED
        if turnstile is None:verdict=UNAVAILABLE
        elif body.turnstile_token is None:verdict=REFUSED
        else:verdict=turnstile.verify(body.turnstile_token,'phone_code',idempotency_key=operation)
        # The database answers a retry of an operation it has already answered whatever the verdict; a
        # new operation needs a passing check.
        digest,key_id,sealed=keys.new_code(operation)
        result=store.phone_code_start(operation,identifier,body.phone,body.language,VERIFIED if verdict==VERIFIED else None,
                                      digest,key_id,sealed)
        if isinstance(result,dict) and result.get('code')=='turnstile_required' and verdict==UNAVAILABLE:
            return refused('turnstile_unavailable')
        return sent(result)

    @app.post('/api/phone-code/resend')
    def resend(request:Request,body:ResendCode):
        identifier=context(request)
        if not sendable():return refused('code_unavailable')
        digest,key_id,sealed=keys.new_code(body.challenge)
        return sent(store.phone_code_resend(body.operation_id,identifier,body.challenge,digest,key_id,sealed))

    @app.post('/api/phone-code/check')
    def check(request:Request,body:CheckCode):
        identifier=context(request)
        if keys is None:return refused('code_unavailable')
        key_id=store.phone_code_key(identifier,body.challenge)
        if key_id is None:return refused('code_expired')
        try:digest=keys.digest(body.challenge,body.code,key_id=key_id)
        except Rejected:return refused('code_expired')
        _,grant_digest,sealed=keys.new_grant(body.operation_id,identifier)
        value=store.phone_code_check(body.operation_id,identifier,body.challenge,digest,grant_digest,sealed)
        if isinstance(value,dict) and value.get('code')=='verified':
            return verified_answer(keys,body.operation_id,value)
        return public_answer(value)
