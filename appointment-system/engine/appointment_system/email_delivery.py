"""Bounded durable mail consumer; never run automatically at application import."""
import secrets
from datetime import datetime,timezone
from .receipt_view import timestamp
from .email_messages import render_message, message_hash, format_3, render_format3_message, expected_reply
from .resend_email import EmailFailure


def run_email_delivery_once(store,sender,link_keys=None):
    """One booking email. `link_keys` the private link's ring (chunk 04; `booking_link.LinkKeys`) or None."""
    job=store.claim_email_delivery()
    if job is None:return {'processed':0}
    accepted=store.mail_acceptance('booking',job)
    if accepted in ('accepted','conflict'):return {'processed':1,'attention':accepted=='conflict'}
    provider=None
    error=None
    attention=False
    rejected=False
    advice=0
    try:
        payload=job.get('message_snapshot')
        # Format 3 (053): the pack's words, the reply-to frozen with the job, calendar files (S5).
        per_message=format_3(job)
        if payload is None:
            if per_message:
                from .message_pack import from_store,pack_row,PackInvalid
                try:pack=from_store(pack_row(store,job['payload']))
                except PackInvalid:raise EmailFailure('email_message_invalid',definitely_rejected=True) from None
                payload=render_format3_message(job,pack,link_keys)
            else:
                payload=render_message(job)
        digest=message_hash(payload)
        if job.get('message_hash') is not None and job['message_hash']!=digest:
            raise EmailFailure('email_snapshot_conflict',definitely_rejected=True)
        # This returns only after the first-attempt and budget transaction commits.
        # A storage exception must propagate without calling the provider.
        binding=sender.binding(job,payload)
        begun=store.begin_email_send(job,payload,digest,binding=binding)
        if begun is None:return {'processed':0,'deferred':True}
        job=dict(job,message_hash=begun.get('message_hash',digest))
        if timestamp(begun['send_deadline_at'])<=datetime.now(timezone.utc):
            raise EmailFailure('email_deadline_passed')
        if per_message:
            provider=sender.send(begun['message_snapshot'],job['id'],begun['first_attempt_at'],binding=binding,
                                 expected_reply_to=expected_reply(job),per_message=True)
        else:
            provider=sender.send(begun['message_snapshot'],job['id'],begun['first_attempt_at'],binding=binding,
                                 expected_reply_to=begun['message_snapshot']['reply_to'])
    except EmailFailure as failure:
        error=failure.code
        rejected=failure.definitely_rejected;advice=failure.retry_after
        attention=error in ('email_message_invalid','email_payload_invalid','email_snapshot_conflict','email_retry_window_closed','email_configuration_rejected','email_payload_rejected','email_deadline_passed','email_idempotency_conflict','message_pack_missing')
    delay=min(900,15*(2**min(job['attempts'],5))+secrets.randbelow(16))
    saved=store.finish_email_delivery(job,provider,error,attention,max(delay,advice),rejected=rejected)
    return {'processed':1 if saved else 0,'retry':not saved}
