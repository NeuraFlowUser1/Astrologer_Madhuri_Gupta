"""Read-only customer booking lookup; identity pairs never become credentials.

Two ways in (chunk 04 B3, RD-92; migration 079), besides the private link (booking_link.py):
- `POST /api/booking/details`: the full name and phone saved with a booking (`lookup` absent or `name_phone`); while the
  settings say `lookup: code` it answers `lookup_by_code` (409);
- `POST /api/booking/lookup/start|resend|check|list`: a one-time code, bound to the booking context cookie, Turnstile
  (action `booking_lookup`) at start, the phone code's tables and keys with the purpose `booking_lookup` and its limits
  counted apart from the booking code's. The code goes by SMS when SMS can send it, else by email to the address on the
  number's latest confirmed booking; the start answer names the channel only and is the same whether or not the number
  has bookings. A passing check gives a grant (30 minutes) that `list` reads, not uses up: by SMS the number's bookings,
  by email only those carrying both the number and that address (security review 04 H1), upcoming first, then earlier
  and cancelled, as the details answer gives them (receipt facts only: never the note, the preparation, the age, the
  booker or the phone).

Every lookup and link request is admitted first (`guard`): the website's own origin, an activation epoch, and the
per-address limits (`consume_booking_lookup_limits`); the phone code's per-number limits are the database's.
"""
import base64
from datetime import timezone
import json
import re
from typing import Literal
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .access import AccessDenied, COOKIE_NAME, authorize_context, context_identifier, parse_context
from .appointment_facts import BOOKING_NUMBER, SERVICE_ID
from .connection import StorageUnavailable
from .models import BookingInput
from .rate_limit import RateLimited, risk_digest
from .receipt_view import receipt_facts, timestamp

PATH = '/api/booking/details'
LOOKUP_PATHS = {'start': '/api/booking/lookup/start', 'resend': '/api/booking/lookup/resend',
                'check': '/api/booking/lookup/check', 'list': '/api/booking/lookup/list'}
UUID_TEXT = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z')
CURSOR_TEXT = re.compile(r'[A-Za-z0-9_-]{1,512}\Z')
WHITESPACE = '\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'
SUMMARY_FIELDS = ('request_id','booking_revision','service_name','starts_at','ends_at','timezone','appointment_state')
RESOURCE_SUMMARY_FIELDS = ('facts_version','resource_id','resource_name','display_duration')
# The code routes' answers besides success, with their HTTP status (build map 11 §6): the phone code's, and the lookup's.
STATUS = {'context_expired': 403, 'request_conflict': 409, 'invalid_request': 422, 'turnstile_required': 409,
          'turnstile_unavailable': 503, 'code_wait': 429, 'code_sends_used': 429, 'code_tries_used': 429,
          'code_limit_reached': 429, 'code_wrong': 422, 'code_expired': 410, 'lookup_unavailable': 503,
          'lookup_expired': 410}
RETRY_AFTER = {'code_sends_used': '600', 'code_tries_used': '600', 'code_limit_reached': '3600'}
CHANNELS = ('sms', 'email')
UNAVAILABLE = {'code':'temporarily_unavailable','message':'We cannot complete this request right now. Please try again shortly.'}


def selected(value):
    """A booking selection: one canonical, non-zero id."""
    if type(value) is not str or not UUID_TEXT.fullmatch(value) or not UUID(value).int:
        raise ValueError('Invalid booking selection.')
    return UUID(value)


def cursor_text(value):
    if value is None or not CURSOR_TEXT.fullmatch(value):
        raise ValueError('Refresh the booking list.')
    return value


def one_selection(body):
    if body.cursor is not None and body.request_id is not None:
        raise ValueError('Use one booking selection.')
    return body


class LookupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    full_name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=1, max_length=32)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    request_id: UUID | None = None

    @field_validator('full_name')
    @classmethod
    def name_controls(cls, value):
        if any((ord(c)<32 or ord(c)==127) and c not in WHITESPACE for c in value):
            raise ValueError('Unsupported name characters.')
        if len(value.strip(WHITESPACE))<2:
            raise ValueError('Enter the full name saved with the booking.')
        return value

    @field_validator('phone')
    @classmethod
    def mobile(cls, value):
        result = BookingInput.international_mobile(value.strip())
        if not result:
            raise ValueError('Enter the phone number saved with the booking.')
        return result

    @field_validator('request_id', mode='before')
    @classmethod
    def reference(cls, value):
        return selected(value)

    @field_validator('cursor')
    @classmethod
    def cursor_characters(cls, value):
        return cursor_text(value)

    @model_validator(mode='after')
    def selection(self):
        return one_selection(self)


class StartLookup(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    operation_id: UUID
    phone: str = Field(min_length=7, max_length=32)
    language: Literal['en', 'hi', 'hi-Latn']
    turnstile_token: str | None = Field(default=None, min_length=1, max_length=2048)

    @field_validator('phone')
    @classmethod
    def mobile(cls, value):
        return BookingInput.international_mobile(value)


class ResendLookup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation_id: UUID
    challenge: UUID


class CheckLookup(ResendLookup):
    code: str = Field(pattern=r'^[0-9]{6}$')


class ListLookup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    grant: str = Field(pattern=r'^[a-f0-9]{64}$')
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    request_id: UUID | None = None

    @field_validator('request_id', mode='before')
    @classmethod
    def reference(cls, value):
        return selected(value)

    @field_validator('cursor')
    @classmethod
    def cursor_characters(cls, value):
        return cursor_text(value)

    @model_validator(mode='after')
    def selection(self):
        return one_selection(self)


def decode_cursor(value):
    """Opaque ordering only; the database always re-applies the identity match."""
    if value is None:
        return (None, None, None, None)
    try:
        from .serialization import decode
        raw = base64.b64decode(value+'='*((-len(value))%4),altchars=b'-_',validate=True)
        body = decode(raw, maximum=512)
        if (type(body) is not dict or set(body)!={'v','as_of','bucket','start','id'}
                or type(body['v']) is not int or body['v']!=1
                or type(body['bucket']) is not int or body['bucket'] not in (0,1)
                or type(body['id']) is not str or not UUID_TEXT.fullmatch(body['id']) or not UUID(body['id']).int):
            raise ValueError()
        def utc(value):
            if type(value) is not str or len(value)>40 or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)',value):
                raise ValueError()
            result = timestamp(value)
            if result.utcoffset().total_seconds()!=0:
                raise ValueError()
            return result
        return (utc(body['as_of']),body['bucket'],utc(body['start']),UUID(body['id']))
    except Exception:
        # Cursor bytes and identities must never enter error text.
        raise ValueError('Refresh the booking list.') from None


def encode_cursor(as_of, row):
    def utc(value):
        return timestamp(value).astimezone(timezone.utc).isoformat(timespec='microseconds')
    body={'v':1,'as_of':utc(as_of),'bucket':row['bucket'],'start':utc(row['starts_at']),'id':row['request_id']}
    return base64.urlsafe_b64encode(json.dumps(body,separators=(',',':'),allow_nan=False).encode()).decode().rstrip('=')


def preparse_admission(store, settings, verified_address):
    def admit(request):
        if request.headers.getlist('origin') != [settings.origin]:
            raise AccessDenied()
        epoch=getattr(request.state,'booking_activation_epoch',None)
        if epoch is None:
            raise StorageUnavailable()
        result=store.consume_booking_lookup_limits(risk_digest(verified_address(request),settings.risk_key),epoch)
        if type(result) is not dict or type(result.get('allowed')) is not bool:
            raise StorageUnavailable()
        if not result['allowed']:
            raise RateLimited(result.get('retry_after',60))
    return admit


def guard(store, settings, verified_address):
    """The details route's admission (RequestBoundary) for the lookup and link routes, answered in place: None when
    admitted, otherwise the same refusal the details route gets. Never says who asked or why beyond its code."""
    admit=preparse_admission(store, settings, verified_address)

    def admitted(request):
        from .service_control import ControlError
        try:
            admit(request)
        except AccessDenied:
            return JSONResponse({'code':'access_unavailable','message':'Please open this page on our website.'},403)
        except RateLimited as error:
            return JSONResponse({'code':'please_wait','message':'Please wait before trying again.'},429,
                                headers={'Retry-After':str(error.retry_after)})
        except ControlError as error:
            return JSONResponse({'code':error.code,'message':'Please refresh this page to continue.'},error.status)
        except StorageUnavailable:
            return JSONResponse(UNAVAILABLE,503)
        return None
    return admitted


def detail_answer(value, request_id):
    """One booking's receipt facts, as the details route answers a selection (also the link's and the code's)."""
    if value.get('booking') is None:
        return JSONResponse({'code':'booking_not_found','message':'We could not find a booking with these details.'},404)
    facts=receipt_facts(value,request_id)
    return {'version':1,'kind':'detail','receipt':facts,'capabilities':{
        'refresh':True,'download_pdf':facts['appointment_state']=='confirmed' and bool(facts.get('booking_revision')) and facts.get('meeting_mode') in ('google_meet','internal','in_person','phone')}}


def list_answer(value):
    """At most 20 whole summaries and a cursor only when the store has a 21st (the details route's list)."""
    rows=value.get('items')
    if type(rows) is not list or len(rows)>21:
        raise StorageUnavailable()
    items=[]
    for row in rows[:20]:
        if (type(row) is not dict or not set(SUMMARY_FIELDS).issubset(row)
                or type(row.get('bucket')) is not int or row['bucket'] not in (0,1)):
            raise StorageUnavailable()
        summary={key:row[key] for key in SUMMARY_FIELDS}
        if any(key in row for key in RESOURCE_SUMMARY_FIELDS):
            if (any(key not in row for key in RESOURCE_SUMMARY_FIELDS)
                    or type(row['facts_version']) is not int or row['facts_version']!=2
                    or type(row['resource_id']) is not str
                    or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}',row['resource_id'])
                    or type(row['resource_name']) is not str or not 1<=len(row['resource_name'])<=150
                    or any(ord(c)<32 or ord(c)==127 for c in row['resource_name'])
                    or type(row['display_duration']) is not bool):
                raise StorageUnavailable()
            summary.update({key:row[key] for key in RESOURCE_SUMMARY_FIELDS})
        # A format 3 booking's own number (session 3.4, plan 4.16) and the service it is for (056); versions 1
        # and 2 have neither, and one without the other is refused.
        if 'booking_number' in row or 'service_id' in row:
            if (type(row.get('booking_number')) is not str or not BOOKING_NUMBER.fullmatch(row['booking_number'])
                    or type(row.get('service_id')) is not str or not SERVICE_ID.fullmatch(row['service_id'])):
                raise StorageUnavailable()
            summary['booking_number']=row['booking_number']
            summary['service_id']=row['service_id']
        items.append(summary)
    return {'version':1,'kind':'list','server_now':value['server_now'],'items':items,
            'next_cursor':encode_cursor(value['as_of'],rows[19]) if len(rows)>20 else None}


def refresh_cursor():
    return JSONResponse({'code':'invalid_cursor','message':'Search again to refresh the list.','fields':['cursor']},422)


def add_routes(app, store):
    @app.post(PATH)
    def details(request: Request, body: LookupRequest):
        try:
            cursor=decode_cursor(body.cursor)
        except ValueError:
            return refresh_cursor()
        epoch=getattr(request.state,'booking_activation_epoch',None)
        if epoch is None:
            raise StorageUnavailable()
        value=store.booking_details(body.full_name,body.phone,epoch,body.request_id,*cursor)
        if type(value) is not dict:
            raise StorageUnavailable()
        if value.get('code')=='lookup_by_code':
            # 079: this website opens bookings only with a one-time code (`lookup: code`).
            return JSONResponse({'code':'lookup_by_code','message':'Find your booking with a one-time code.'},409)
        if value.get('code') in ('invalid_cursor','invalid_name'):
            field='cursor' if value['code']=='invalid_cursor' else 'full_name'
            return JSONResponse({'code':value['code'],'message':'Search again to refresh the list.' if field=='cursor' else 'Please enter the full name saved when booking.','fields':[field]},422)
        if body.request_id is not None:
            return detail_answer(value,body.request_id)
        return list_answer(value)


def code_answer(value, *, sending=True):
    """A start or resend: the code's own facts and its channel, never a job, a code, a number or an address; or a
    refusal with its status. A store answer of any other shape (and `code_sent` to a check) is storage unavailable."""
    if not isinstance(value,dict):
        raise StorageUnavailable()
    code=value.get('code')
    if code=='code_sent' and sending:
        try:
            public={'code':code,'challenge':str(UUID(str(value['challenge']))),'channel':value['channel'],
                    'expires_at':value['expires_at'],'resend_at':value['resend_at'],'sends_left':value['sends_left'],
                    'tries_left':value['tries_left']}
        except (KeyError,TypeError,ValueError):
            raise StorageUnavailable() from None
        if public['channel'] not in CHANNELS:
            raise StorageUnavailable()
        return public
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


def add_code_routes(app, store, settings, keys, turnstile, verified_address, wake=None, *, message_mode=None):
    """`keys` the phone code's PhoneCodeSecrets (or None); `turnstile` a turnstile.Turnstile (or None); `message_mode`
    the installation's message mode: without keys or a mode that can send, every start is `lookup_unavailable`."""
    from .phone_code import verified_answer
    from .turnstile import REFUSED, UNAVAILABLE as NO_CHECK, VERIFIED
    admitted=guard(store, settings, verified_address)

    def context(request):
        token=request.cookies.get(COOKIE_NAME)
        identifier=context_identifier(token,settings.context_key)
        snapshot=store.context_snapshot(identifier);row=snapshot.get('context')
        if row:row=dict(row,expires_at=timestamp(row['expires_at']))
        identifier,digest=parse_context(token,settings.context_key,row)
        authorize_context(row,digest,timestamp(snapshot['server_now']))
        return str(identifier)

    def opened(request):
        """(the context id, None) once admitted with a live context, else (None, the refusal)."""
        refusal=admitted(request)
        if refusal is not None:
            return None,refusal
        try:
            return context(request),None
        except AccessDenied:
            return None,refused('context_expired')

    def sendable():
        return keys is not None and message_mode is not None and message_mode.sendable() is None

    def sent(value):
        answer=code_answer(value)
        # Every code_sent wakes the lanes, whether or not a message was queued, so no timing tells a number with
        # bookings from one without.
        if isinstance(answer,dict) and wake is not None:
            try:wake.publish()
            except Exception:pass
        return answer

    @app.post(LOOKUP_PATHS['start'])
    def start(request: Request, body: StartLookup):
        identifier,refusal=opened(request)
        if refusal is not None:
            return refusal
        if not sendable():
            return refused('lookup_unavailable')
        operation=body.operation_id
        if turnstile is None:
            verdict=NO_CHECK
        elif body.turnstile_token is None:
            verdict=REFUSED
        else:
            try:verdict=turnstile.verify(body.turnstile_token,'booking_lookup',idempotency_key=operation)
            except ValueError:verdict=NO_CHECK
        digest,key_id,sealed=keys.new_code(operation)
        value=store.booking_lookup_start(operation,identifier,body.phone,body.language,VERIFIED if verdict==VERIFIED else None,
                                         digest,key_id,sealed)
        if isinstance(value,dict) and value.get('code')=='turnstile_required' and verdict==NO_CHECK:
            return refused('turnstile_unavailable')
        return sent(value)

    @app.post(LOOKUP_PATHS['resend'])
    def resend(request: Request, body: ResendLookup):
        identifier,refusal=opened(request)
        if refusal is not None:
            return refusal
        if not sendable():
            return refused('lookup_unavailable')
        digest,key_id,sealed=keys.new_code(body.challenge)
        return sent(store.booking_lookup_resend(body.operation_id,identifier,body.challenge,digest,key_id,sealed))

    @app.post(LOOKUP_PATHS['check'])
    def check(request: Request, body: CheckLookup):
        identifier,refusal=opened(request)
        if refusal is not None:
            return refusal
        if keys is None:
            return refused('lookup_unavailable')
        key_id=store.booking_lookup_key(identifier,body.challenge)
        if key_id is None:
            return refused('code_expired')
        from .errors import Rejected
        try:digest=keys.digest(body.challenge,body.code,key_id=key_id)
        except Rejected:return refused('code_expired')
        _,grant_digest,grant_sealed=keys.new_grant(body.operation_id,identifier)
        value=store.booking_lookup_check(body.operation_id,identifier,body.challenge,digest,grant_digest,grant_sealed)
        if isinstance(value,dict) and value.get('code')=='verified':
            return verified_answer(keys,body.operation_id,value)
        return code_answer(value,sending=False)

    @app.post(LOOKUP_PATHS['list'])
    def listing(request: Request, body: ListLookup):
        identifier,refusal=opened(request)
        if refusal is not None:
            return refusal
        if keys is None:
            return refused('lookup_expired')
        try:
            cursor=decode_cursor(body.cursor)
        except ValueError:
            return refresh_cursor()
        value=store.booking_lookup_list(identifier,keys.grant_digest(identifier,body.grant),request.state.booking_activation_epoch,
                                        body.request_id,*cursor)
        if type(value) is not dict:
            raise StorageUnavailable()
        if value.get('code')=='lookup_expired':
            return refused('lookup_expired')
        if value.get('code')=='invalid_cursor':
            return refresh_cursor()
        if body.request_id is not None:
            return detail_answer(value,body.request_id)
        return list_answer(value)


def add_my_booking_routes(app, store, settings, verified_address, *, phone_code_keys=None, link_keys=None, turnstile=None,
                          wake=None, message_mode=None):
    """"My booking" by one-time code and by private link (079): what `create_application` adds (request K-2)."""
    from .booking_link import add_link_route
    add_code_routes(app, store, settings, phone_code_keys, turnstile, verified_address, wake, message_mode=message_mode)
    add_link_route(app, store, settings, link_keys, verified_address)
