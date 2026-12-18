"""Versioned contact emails. Codes exist only in memory or protected ciphertext.

A format-3 course interest's emails (053: the visitor's thank-you `acknowledgement` and her
`teacher_notice`) are rendered from the message pack only (`render_format3_contact`), with the
reply-to frozen with the job: her published email on the visitor's, none on hers (the
visitor's email is in its body). Every other enquiry keeps its message exactly.
"""
import html
import hmac
import json
from uuid import UUID
from .configuration import label,origin
from .mail_identity import tags_for
from .email_events import SENDER,PROJECT_TAG
from .resend_email import REPLY_TO,EmailFailure
from .receipt_view import timestamp


def course_interest(payload):
    """A format-3 course interest (045). Version 1/2 enquiries keep their messages byte for byte."""
    return isinstance(payload,dict) and type(payload.get('format')) is int and payload['format']==3


def format_3_interest(payload):
    """The claim's frozen interest facts (053): `format: 3` with the pack kind and state SQL derived."""
    return course_interest(payload) and 'pack_kind' in payload


FORMAT_3_CONTACT={'acknowledgement':'enqAck','teacher_notice':'enqTeacher'}


def render_format3_contact(job,pack):
    from . import message_pack
    from .configuration import installation
    try:
        job_id=str(UUID(str(job['id'])))
        data=job['payload']
        if pack is None:raise EmailFailure('message_pack_missing',definitely_rejected=True)
        kind=job['kind']
        if FORMAT_3_CONTACT.get(kind)!=data['pack_kind']:raise ValueError()
        interest=data['interest']
        expected=(interest['email'] if kind=='acknowledgement' else
                  installation().get('resource_notifications',{}).get(interest['teacher_id']))
        if not expected or job['destination']!=expected:raise ValueError()
        language=data['language']
        kind_spec=pack.kind(data['pack_kind'])
        state=message_pack.state_from_key(kind_spec,data['state'])
        templates=pack.message(kind_spec.id,'email',language,state)
        values=message_pack.interest_values(pack,data,language,'email')
        message_pack._need_values(templates,values,pack.links)
        made=message_pack.render_email(pack,templates,language,values,state,kind_id=kind_spec.id,facts=data)
        if made['reply_to']!=contact_reply(job):raise ValueError()
        payload={'from':SENDER,'to':[job['destination']],'subject':made['subject'],'text':made['text'],
                 'html':made['html'],'tags':tags_for(job_id,job.get('template_version',1))}
        if made['reply_to'] is not None:payload['reply_to']=made['reply_to']
        return payload
    except message_pack.NotSendable as refusal:
        raise EmailFailure(refusal.reason,definitely_rejected=True) from None
    except (KeyError,TypeError,ValueError,AttributeError,message_pack.PackInvalid):
        raise EmailFailure('email_message_invalid',definitely_rejected=True) from None


def contact_reply(job):
    """The reply-to frozen with a format-3 interest job: her published email on the visitor's thank-you, else none."""
    return job['payload'].get('reply_to') if job['kind']=='acknowledgement' else None


def visitor_reply(payload,reply):
    # An interest may come without an email (mobile first): replies then go to the practice inbox.
    return REPLY_TO if reply=='' and course_interest(payload) else reply


def render_contact_message(job,keys):
    try:
        job_id=str(UUID(str(job['id'])))
        reference=str(UUID(str(job['request_id'])))
        kind=job['kind']
        if kind=='verification':
            code=keys.open_code(job['code_ciphertext'],reference,job['payload']['email'],
                                job['generation'],timestamp(job['code_expires_at']),format=job['code_format'])
            subject='Verify your enquiry — '+label()
            lines=['Your enquiry verification code is: '+code,
                   'This code expires five minutes after it was requested. Enter it on the enquiry page.',
                   'If you did not request this code, you can ignore this email.']
        elif kind=='acknowledgement':
            subject='We received your enquiry — '+label()
            invitation='For information, visit '+origin()
            lines=['Your enquiry has been saved. This is not an appointment confirmation.',
                   'Enquiry reference: '+reference,invitation,'For help, reply to this email.']
            # No shared help desk for course interests (D-47): no reply invitation.
            if course_interest(job['payload']):lines=lines[:-1]
        elif kind=='practice_notice':
            subject='A new enquiry — '+label()
            lines=['A new course interest has been saved. This is not an appointment booking.' if course_interest(job['payload'])
                   else 'A verified enquiry has been saved. This is not an appointment booking.',
                   'Enquiry reference: '+reference,
                   'Its record is queued for your enquiry records.']
        else:raise ValueError()
        destination=REPLY_TO if kind=='practice_notice' else job['payload']['email']
        if destination!=job['destination']:raise ValueError()
        reply=job['payload']['email'] if kind=='practice_notice' and job.get('template_version',1)>=2 else REPLY_TO
        reply=visitor_reply(job['payload'],reply)
        return {'from':SENDER,'to':[destination],'reply_to':reply,'subject':subject,
                'text':'\n\n'.join(lines),'html':'<!doctype html><html lang="en"><body>'+''.join('<p>'+html.escape(v)+'</p>' for v in lines)+'</body></html>',
                'tags':tags_for(job_id,job.get('template_version',1))}
    except (KeyError,ValueError,TypeError,AttributeError):
        raise EmailFailure('email_message_invalid',definitely_rejected=True) from None


def seal_message(keys,job,payload):
    from .serialization import canonical
    identifier=str(UUID(str(job['id'])))
    body={'purpose':'appointment:v1:enquiry-message','job_id':identifier,'payload':payload,
          'digest_key_id':keys.digest_key.active}
    raw=canonical(body).decode()
    return keys.cipher.seal(keys.record('message',identifier),body),keys.digest('message',identifier,raw)


def open_message(keys,job):
    from cryptography.fernet import InvalidToken
    try:
        encrypted=job['message_ciphertext']
        identifier=str(UUID(str(job['id'])));format=job['message_format']
        if not isinstance(encrypted,str) or len(encrypted)>32768:raise ValueError()
        data,raw_bytes=keys.cipher.read(keys.record('message',identifier),encrypted,
            format=format,purpose='appointment:v1:enquiry-message')
        raw=raw_bytes.decode()
        expected={'purpose','job_id','payload'}|({'digest_key_id'} if format=='v1' else set())
        digest=(keys.digest('message',identifier,raw,key_id=data['digest_key_id']) if format=='v1'
                else keys.digest('message',raw,format=job['message_digest_format']))
        if (set(data)!=expected or data['job_id']!=identifier
            or not hmac.compare_digest(digest,job['message_digest'])):raise ValueError()
        payload=data['payload']
        if payload['to']!=[job['destination']]:raise ValueError()
        if format_3_interest(job['payload']):
            if payload.get('reply_to')!=contact_reply(job) or ('reply_to' in payload)!=(contact_reply(job) is not None):
                raise ValueError()
            return payload
        old_versioned=job.get('mail_format') in ('resend-legacy-job-v1','resend-legacy-untagged-job-v1')
        expected_reply=job['payload']['email'] if job['kind']=='practice_notice' and (job.get('template_version',1)>=2 or old_versioned) else REPLY_TO
        if expected_reply=='':expected_reply=visitor_reply(job['payload'],expected_reply)
        if payload['reply_to']!=expected_reply:raise ValueError()
        return payload
    except (InvalidToken,KeyError,ValueError,TypeError,UnicodeError):
        raise EmailFailure('email_snapshot_conflict',definitely_rejected=True) from None
