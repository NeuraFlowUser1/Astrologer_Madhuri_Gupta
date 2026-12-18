"""Minimal version-one appointment emails from a saved delivery snapshot.

No notes, birth details, customer telephone or bearer receipt credentials enter
these messages. Frozen messages are reused by the dispatcher without rendering.

Format 3 (`payload.format == 3`, the claim's frozen facts, 053) is rendered only from
the message pack (`render_format3_message`): her messages carry everything the visitor
gave (D-130), each email has its own reply-to (her published email, or none), and the
visitor's confirmation, move and cancellation carry their calendar files. The visitor's
day-before reminder (chunk 04 B5, 080: kind `booking_reminder`) is the pack's kind `reminder`, and
every email to the visitor carries her private link (`{link}`) when the link ring is given
(`booking_link.LinkKeys`; the token from the booking's `link_epoch` frozen in the payload). Versions 1
and 2 keep `render_message` exactly.
"""
import hashlib
import html
import json
import re
from uuid import UUID
from zoneinfo import ZoneInfo
from .configuration import label, installation
from .appointment_facts import location_facts
from .mail_identity import tags_for

from .email_events import SENDER, SENDER_ADDRESS, PROJECT_TAG
from .resend_email import REPLY_TO, EmailFailure
from .receipt_view import timestamp


def message_hash(payload):
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def format_3(job):
    """A format-3 booking email: the claim's payload carries the frozen facts and `format: 3` (053)."""
    payload=job.get('payload') if isinstance(job,dict) else None
    return isinstance(payload,dict) and type(payload.get('format')) is int and payload['format']==3


FORMAT_3_KINDS={('booking_ack','customer'):('booking','moved'),('booking_ack','resource'):('bookingTeacher','movedTeacher'),
                ('booking_ack','agency'):('bookingTeacher','movedTeacher'),
                ('booking_cancelled','customer'):('cancelled',),('booking_cancelled','resource'):('cancelledTeacher',),
                ('booking_cancelled','agency'):('cancelledTeacher',),
                ('payment_review','resource'):('paymentReview',),('payment_review','agency'):('paymentReview',),
                # Chunk 04 (B5, 080): the visitor's day-before reminder.
                ('booking_reminder','customer'):('reminder',)}


def link_values(job,link_keys):
    """The visitor's `linkKey` (chunk 04, B3/B5) from the payload's frozen booking, or nothing without the ring."""
    from .booking_link import LinkKeys
    booking=job['payload']['booking']
    epoch=booking.get('link_epoch')
    if job['recipient_role']!='customer' or not isinstance(link_keys,LinkKeys) or type(epoch) is not int:return {}
    return {'linkKey':link_keys.token(str(UUID(booking['id'])),epoch)}


def render_format3_message(job,pack,link_keys=None):
    """One format-3 booking email from the current pack; the payload's `pack_kind` and `state` come from SQL.
    `link_keys` the private link's ring (`booking_link.LinkKeys`) or None (then no `{link}`)."""
    from . import message_pack
    from .resend_email import resend_attachments
    try:
        job_id=str(UUID(job['id']))
        data=job['payload']
        if pack is None:raise EmailFailure('message_pack_missing',definitely_rejected=True)
        kind,role,destination=job['kind'],job['recipient_role'],job['destination']
        allowed=FORMAT_3_KINDS.get((kind,role))
        if allowed is None or data['pack_kind'] not in allowed:raise ValueError()
        if (data.get('change_kind')=='rescheduled')!=(data['pack_kind'] in ('moved','movedTeacher')):raise ValueError()
        booking=data['booking']
        if booking['service_snapshot'].get('settings_version')!=3:raise ValueError()
        declared=installation()
        expected=(booking.get('email') if role=='customer' else
                  declared.get('resource_notifications',{}).get(booking.get('resource_id')) if role=='resource'
                  else declared['owners']['agency_email'])
        if not expected or destination!=expected:raise ValueError()
        language=data['language']
        kind_spec=pack.kind(data['pack_kind'])
        state=message_pack.state_from_key(kind_spec,data['state'])
        if role=='agency':
            # The technical team's copy of her notice carries no birth details (legal pack §7.2).
            if 'birth' in state:state=dict(state,birth=False)
        templates=pack.message(kind_spec.id,'email',language,state)
        values=message_pack.booking_values(pack,data,language,'email',state,kind_spec.id)
        values.update(link_values(job,link_keys))
        values.update(message_pack.link_values(pack,language,values))
        message_pack._need_values(templates,values,pack.links)
        organizer=(SENDER_ADDRESS,pack.brand[language]) if role=='customer' else None
        made=message_pack.render_email(pack,templates,language,values,state,kind_id=kind_spec.id,facts=data,organizer=organizer)
        if made['reply_to']!=(data.get('reply_to') if role=='customer' else None):raise ValueError()
        payload={'from':SENDER,'to':[destination],'subject':made['subject'],'text':made['text'],'html':made['html'],
                 'tags':tags_for(job_id,job.get('template_version',1))}
        if made['reply_to'] is not None:payload['reply_to']=made['reply_to']
        if made['attachments']:payload['attachments']=resend_attachments(made['attachments'])
        return payload
    except message_pack.NotSendable as refusal:
        raise EmailFailure(refusal.reason,definitely_rejected=True) from None
    except (KeyError,TypeError,ValueError,AttributeError,message_pack.PackInvalid):
        raise EmailFailure('email_message_invalid',definitely_rejected=True) from None


def expected_reply(job):
    """The reply-to a format-3 email must carry: the one frozen with the job (her email to a visitor, else none)."""
    data=job['payload']
    return data.get('reply_to') if job.get('recipient_role')=='customer' else None


def outcome_time(start):
    """An appointment's time as its outcome is told (RD-49): `Thu 17 Dec, 11:30 am`, in the practice's own zone."""
    hour=start.hour%12 or 12
    return f"{start:%a} {start.day} {start:%b}, {hour}:{start:%M} {'am' if start.hour<12 else 'pm'}"


def render_message(job):
    try:
        job_id=str(UUID(job['id']))
        reference=str(UUID(job['payload']['reference']))
        data=job['payload']
        brand=label()
        kind,role=job['kind'],job['recipient_role']
        destination=job['destination']
        v2=data.get('facts_version')==2 and type(data.get('facts_version')) is int
        if 'facts_version' in data and not v2:raise ValueError()
        allowed=role=='customer' or role=='client' and destination==REPLY_TO
        if v2 and role in ('resource','agency'):
            declared=installation()
            expected=(declared.get('resource_notifications',{}).get(data.get('resource_id'))
                if role=='resource' else declared['owners']['agency_email'])
            allowed=bool(expected) and destination==expected
        if not allowed:
            raise ValueError()
        payment=data.get('payment_method','online')
        place=None
        if v2:
            if (any(key not in data for key in ('payment_method','location','amount_due_paise'))
                    or payment not in ('online','at_clinic') or type(data.get('display_duration')) is not bool
                    or type(data.get('amount_due_paise')) is not int or data['amount_due_paise']<0
                    or type(data.get('resource_id')) is not str
                    or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}',data['resource_id'])
                    or type(data.get('resource_name')) is not str or not 1<=len(data['resource_name'])<=150
                    or any(ord(c)<32 or ord(c)==127 for c in data['resource_name'])):
                raise ValueError()
            place=location_facts(data.get('location'))
            if (data.get('meeting')=='in_person')!=(place is not None):raise ValueError()
            if 'direct_note' in data:raise ValueError()
        elif payment!='online' or data.get('meeting')=='in_person':raise ValueError()
        if kind=='payment_review' and role in ('client','agency','resource') and payment=='online':
            subject='A payment needs review — '+brand
            lines=['A payment needs your attention. This is not an appointment confirmation.',
                   'Booking reference: '+reference,'Open the private studio to review the payment.']
        elif kind=='booking_cancelled':
            subject='Appointment cancelled — '+brand
            lines=['This appointment has been cancelled.','Booking reference: '+reference,
                   'No online payment was taken for this appointment.' if payment=='at_clinic' else
                   ('For cancellations or changes, contact the clinic.' if v2 else
                    'Cancellation does not confirm a refund. Please contact us about any refund due.')]
        elif kind in ('booking_ack','booking_details','booking_receipt') and (kind=='booking_ack' or role=='customer'):
            zone=ZoneInfo(data['practice_timezone'])
            start=timestamp(data['starts_at']).astimezone(zone)
            time_label='India time' if zone.key=='Asia/Kolkata' else zone.key.rsplit('/',1)[-1].replace('_',' ')+' time ('+start.strftime('%Z')+')'
            meeting=data['meeting']
            if meeting not in ('internal','google_meet','in_person'):raise ValueError()
            amount=data['amount_paise']
            if type(amount) is not int or amount<=0 or data['currency']!='INR':raise ValueError()
            service=data['service']
            if not isinstance(service,str) or not 1<=len(service)<=200 or any(ord(c)<32 for c in service):raise ValueError()
            subject=('Your appointment details' if kind in ('booking_details','booking_receipt') else 'Appointment confirmed')+' — '+brand
            lines=['Your appointment is confirmed.' if role=='customer' else
                   ('An appointment with payment due at the clinic is confirmed.' if payment=='at_clinic' else 'A paid appointment is confirmed.'),
                   service,start.strftime('%d %B %Y at %I:%M %p')+' ('+time_label+')',
                   f'Amount: INR {amount//100:,}.{amount%100:02d}', 'Booking reference: '+reference]
            if v2:
                lines.insert(2,'Doctor: '+data['resource_name'])
            if payment=='at_clinic':
                lines+=['Pay at the clinic. No online payment has been taken.']
            # RD-49 (chunk 02, plan section 28): a move or a contact correction is told as its outcome only, never
            # who made it and never that it "changed" ("Your appointment is now on Thu 17 Dec, 11:30 am").
            if kind=='booking_ack' and data.get('change_kind')=='rescheduled':
                when=outcome_time(start)
                subject='Appointment on '+when+' — '+brand
                lines[0]=('Your appointment is now on ' if role=='customer' else 'This appointment is now on ')+when+'.'
                lines+=['No further payment is needed.']
            if kind=='booking_ack' and data.get('change_kind')=='contact_corrected':
                subject='Appointment contact details — '+brand
                lines[0]=("This appointment's messages now come to this email address." if role=='customer'
                          else "This appointment's contact details are now up to date.")
                lines+=['Your appointment time and fee are the same.']
            if kind=='booking_details' or kind=='booking_receipt' and meeting=='google_meet':
                link=data['meet_url']
                if meeting!='google_meet' or not isinstance(link,str) or not re.fullmatch(r'https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}',link):raise ValueError()
                lines+=['Join your online appointment: '+link]
            elif role=='customer' and meeting=='google_meet':
                lines+=['Your meeting details will follow in a separate email.']
            elif meeting=='in_person':
                lines+=['Visit the clinic: '+place['name'],place['address'],'Directions: '+place['maps_url']]
            elif role=='customer':lines+=['For meeting arrangements, reply to this email.']
            elif meeting=='internal':lines+=['Arrange this meeting directly with the customer. Open the private studio for the record.']
            else:lines+=['Open the private studio for the appointment record.']
        else:raise ValueError()
        if v2 and role=='customer':
            instruction='For cancellations or changes, contact the clinic.'
            if instruction not in lines:lines.append(instruction)
            lines.extend(contact['label']+': '+contact['phone'] for contact in installation().get('public_contacts',[]))
        lines+=['For help, reply to this email.',brand]
        return {'from':SENDER,'to':[destination],'reply_to':REPLY_TO,'subject':subject,
                'text':'\n\n'.join(lines),'html':'<!doctype html><html lang="en"><body>'+''.join('<p>'+html.escape(line)+'</p>' for line in lines)+'</body></html>',
                'tags':tags_for(job_id,job.get('template_version',1))}
    except (KeyError,TypeError,ValueError,AttributeError):
        raise EmailFailure('email_message_invalid',definitely_rejected=True) from None
