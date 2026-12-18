"""One bounded Resend send attempt for an already committed, frozen mail job.

The caller owns SQL claim, immutable content, budget and appointment revision
checks. This transport never retries or falls back to Gmail/SMTP. An accepted
provider ID is not a claim of delivery to the recipient's inbox.
"""
from .configuration import installation,owners,sender,project_id,label,worker_origin,origin
from .request_budget import observe_provider

from .request_budget import BudgetExpired,provider_timeout,chunks,remaining

import base64
import binascii
import json
import re
from dataclasses import dataclass,field
from datetime import datetime,timedelta,timezone
from uuid import UUID

import httpx
from email_validator import validate_email,EmailNotValidError

from .email_events import SENDER,PROJECT_TAG
from .receipt_view import timestamp
from .webhook import _unique_object
from .mail_outcomes import classify
from .mail_identity import MailIdentity,new_key,retained_key
from .email_configuration import connection

REPLY_TO=sender()['reply_to']
ENDPOINT='https://api.resend.com/emails'
# Format 3 (legal pack §7.2): each message carries its own reply-to, frozen with the job when it
# was queued (her published email, or none), and may carry calendar files. Versions 1 and 2 keep
# the one REPLY_TO and the 16 KiB bound exactly; these apply only when the caller says per_message.
PER_MESSAGE_LIMIT=262144
ATTACHMENT_NAME=re.compile(r'booking-[0-9]{8}(?:-earlier-time|-earlier-event)?\.ics')
ATTACHMENT_TYPE=re.compile(r'text/calendar; charset=utf-8; method=(?:PUBLISH|CANCEL)')
ATTACHMENT_BYTES=16384


def resend_attachments(attachments):
    """The renderer's {filename, content_b64, content_type} as Resend's attachment objects."""
    return [{'filename':a['filename'],'content':a['content_b64'],'content_type':a['content_type']} for a in attachments]


def _attachments_valid(items):
    if not isinstance(items,list) or not 1<=len(items)<=2:return False
    names=set()
    for item in items:
        if (not isinstance(item,dict) or set(item)!={'filename','content','content_type'}
                or not isinstance(item['filename'],str) or not ATTACHMENT_NAME.fullmatch(item['filename'])
                or not isinstance(item['content_type'],str) or not ATTACHMENT_TYPE.fullmatch(item['content_type'])
                or not isinstance(item['content'],str) or item['filename'] in names):return False
        names.add(item['filename'])
        try:data=base64.b64decode(item['content'],validate=True)
        except (binascii.Error,ValueError):return False
        if (not 0<len(data)<=ATTACHMENT_BYTES or not data.startswith(b'BEGIN:VCALENDAR\r\n')
                or not data.endswith(b'END:VCALENDAR\r\n')
                or ('METHOD:'+item['content_type'].rsplit('=',1)[1]+'\r\n').encode() not in data):return False
    return True


def per_message_valid(payload,expected_reply_to,identity):
    """A format 3 payload: reply_to present only when frozen, equal to it; attachments optional."""
    fields={'from','to','subject','text','html','tags'}
    if expected_reply_to is not None:fields.add('reply_to')
    if isinstance(payload,dict) and 'attachments' in payload:fields.add('attachments')
    if (identity.format!='resend-v1' or not isinstance(payload,dict) or set(payload)!=fields
            or payload.get('reply_to')!=expected_reply_to
            or ('attachments' in payload and not _attachments_valid(payload['attachments']))):return False
    return expected_reply_to is None or isinstance(expected_reply_to,str)


class EmailFailure(Exception):
    def __init__(self,code,*,definitely_rejected=False,retryable=False,retry_after=0):
        super().__init__(code)
        self.code=code
        self.definitely_rejected=definitely_rejected
        self.retryable=retryable
        self.retry_after=retry_after


@dataclass(frozen=True)
class ResendSender:
    api_key:str=field(repr=False)
    transport:object=field(default=None,repr=False,compare=False)
    declared:object=field(default=None,repr=False,compare=False)
    # The message mode (message_mode.py, plan §4.5), always set by hosting.py. It applies to every
    # format 3 email (per_message=True: refused without a mode, review (a) A5) and, only while the
    # bootstrap settings file is format 3 (every_email), to the other emails too; versions 1 and 2
    # keep their path exactly.
    mode:object=field(default=None,repr=False,compare=False)
    every_email:bool=field(default=False,repr=False,compare=False)

    def __post_init__(self):
        if not isinstance(self.api_key,str) or not re.fullmatch(r're_[A-Za-z0-9_-]{16,256}',self.api_key):
            raise ValueError('Email sending configuration is incomplete.')

    @classmethod
    def from_environment(cls,environment):
        declared=connection(environment['BOOKING_EMAIL_CONNECTION'])
        return cls(declared.pinned(declared.active_key_id),declared=declared)

    def binding(self,job,payload):
        """Select a saved identity before SQL freezes the first send attempt."""
        try:
            identifier=str(UUID(str(job['id'])))
            format=job.get('mail_format') or 'resend-v1'
            identity=self.declared.identity(format) if self.declared else MailIdentity.current()
            account=self.declared.account_id if self.declared else identity.event_account_id
            version=(job.get('mail_credential_version') or
                     (self.declared.active_key_id if self.declared else 'injected-test-key'))
            if self.declared:self.declared.pinned(version)
            if job.get('mail_account_id') not in (None,account) or not identity.accepts(payload,identifier):raise ValueError()
            key=job.get('mail_idempotency_key')
            if key is None:
                if job.get('first_attempt_at') is not None or format!='resend-v1':raise ValueError()
                key=new_key(identifier,int(identity.binding(payload['tags'])[1]))
            key=retained_key(key,identifier,identity,booking_id=job.get('booking_id'),
                            kind=job.get('mail_key_kind'),role=job.get('mail_key_role'))
            return {'account_id':account,'event_account_id':identity.event_account_id,
                    'credential_version':version,'format':format,'idempotency_key':key}
        except (ValueError,TypeError,KeyError,AttributeError):
            raise EmailFailure('email_snapshot_conflict',definitely_rejected=True) from None

    @observe_provider('resend')
    def send(self,payload,job_id,first_attempt_at,*,now=None,expected_reply_to=REPLY_TO,binding=None,per_message=False):
        instant=timestamp(now) if now else datetime.now(timezone.utc)
        try:
            first=timestamp(first_attempt_at)
            # A bounded clock difference between database and function must not
            # strand a freshly committed send. Large future times still fail closed.
            if first is None or first>instant+timedelta(seconds=5) or instant>=first+timedelta(hours=23):
                raise EmailFailure('email_retry_window_closed')
            job=str(UUID(str(job_id)))
            binding=binding or self.binding({'id':job},payload)
            if set(binding)!={'account_id','event_account_id','credential_version','format','idempotency_key'}:raise ValueError()
            identity=self.declared.identity(binding['format']) if self.declared else MailIdentity.current()
            if binding['account_id']!=(self.declared.account_id if self.declared else identity.event_account_id):raise ValueError()
            if binding['event_account_id']!=identity.event_account_id:raise ValueError()
            api_key=self.declared.pinned(binding['credential_version']) if self.declared else self.api_key
            if per_message is True:
                reply=expected_reply_to
                if (not per_message_valid(payload,expected_reply_to,identity) or not identity.accepts(payload,job)
                        or not isinstance(payload['to'],list) or len(payload['to'])!=1
                        or any(not isinstance(payload[n],str) or not payload[n] for n in ('subject','text','html'))
                        or len(payload['subject'])>200 or any(c in payload['subject'] for c in '\r\n')):
                    raise ValueError()
                validate_email(payload['to'][0],check_deliverability=False,test_environment=installation()['environment']!='production')
                if reply is not None:
                    validate_email(reply,check_deliverability=False,test_environment=installation()['environment']!='production')
                raw=json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
                if len(raw)>PER_MESSAGE_LIMIT:
                    raise ValueError()
            elif per_message is not False:
                raise ValueError()
            else:
                fields={'from','to','reply_to','subject','text','html'}
                if identity.format!='resend-legacy-untagged-job-v1':fields.add('tags')
                reply=payload.get('reply_to') if isinstance(payload,dict) else None
                practice=payload.get('to')==[identity.reply_to] if isinstance(payload,dict) else False
                if (not isinstance(payload,dict) or set(payload)!=fields or not identity.accepts(payload,job) or reply!=expected_reply_to
                        or (expected_reply_to!=identity.reply_to and not practice)
                        or not isinstance(payload['to'],list) or len(payload['to'])!=1
                        or any(not isinstance(payload[n],str) or not payload[n] for n in ('subject','text','html'))
                        or len(payload['subject'])>200 or any(c in payload['subject'] for c in '\r\n')):
                    raise ValueError()
                validate_email(payload['to'][0],check_deliverability=False,test_environment=installation()['environment']!='production')
                validate_email(reply,check_deliverability=False,test_environment=installation()['environment']!='production')
                raw=json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
                if len(raw)>16384:
                    raise ValueError()
            if per_message is True and self.mode is None:
                # A format 3 email is never sent without a message mode (fail closed).
                raise EmailFailure('message_mode_missing',definitely_rejected=True)
            if self.mode is not None and (per_message is True or self.every_email is True):
                # Checked above on the payload as frozen; only the destination may change here.
                from .message_mode import MessageModeRefused
                try:route=self.mode.email(payload['to'][0])
                except MessageModeRefused as refusal:raise EmailFailure(refusal.reason,definitely_rejected=True) from None
                payload=dict(payload,to=[route.to])
                validate_email(route.to,check_deliverability=False,test_environment=installation()['environment']!='production')
                raw=json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
                if len(raw)>(PER_MESSAGE_LIMIT if per_message is True else 16384):
                    raise ValueError()
        except (ValueError,TypeError,EmailNotValidError):
            raise EmailFailure('email_payload_invalid',definitely_rejected=True) from None
        try:
            with httpx.Client(transport=self.transport,timeout=provider_timeout(10),trust_env=False,follow_redirects=False) as client:
                with client.stream('POST',ENDPOINT,content=raw,headers={
                    'Authorization':'Bearer '+api_key,'Content-Type':'application/json','Accept':'application/json',
                    'Idempotency-Key':binding['idempotency_key']}) as response:
                    body=bytearray()
                    for chunk in chunks(response):
                        body.extend(chunk)
                        if len(body)>16384:
                            raise EmailFailure('email_send_unconfirmed')
                    try:result=json.loads(body,object_pairs_hook=_unique_object)
                    except (ValueError,UnicodeError):result=None
                    if response.status_code!=200:
                        code,rejected,retryable,delay=classify(response.status_code,result,response.headers,now=instant)
                        raise EmailFailure(code,definitely_rejected=rejected,retryable=retryable,retry_after=delay)
                    if response.headers.get('content-type','').split(';')[0].strip()!='application/json':
                        raise EmailFailure('email_send_unconfirmed')
                    if not isinstance(result,dict):
                        raise ValueError()
                    return str(UUID(result['id']))
        except (BudgetExpired,httpx.HTTPError,ValueError,TypeError,KeyError,UnicodeError,RecursionError):
            raise EmailFailure('email_send_unconfirmed') from None
