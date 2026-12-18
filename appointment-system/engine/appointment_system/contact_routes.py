"""Durable contact HTTP contracts. Registered only with dedicated protection.

Contact's database switch defaults closed. Do not open it before delivery workers
and the production caller are wired and accepted; no legacy fallback is used.
"""
from typing import Literal
from uuid import UUID
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field
from .access import AccessDenied
from .connection import StorageUnavailable
from .contact import (EnquiryInput,EnquiryReference,EnquiryVerify,EnquiryResend,InterestInput,enquiry_payload,
    interest_payload,public_enquiry,public_interest)
from .security import request_fingerprint


class InterestRequest(InterestInput):
    """A course interest from session 3.4 (plan §4.10, §4.14): the page's language, and the Turnstile token
    Python checks before anything is admitted (it never reaches the database; `turnstile` is no field)."""
    language:Literal['en','hi','hi-Latn']  # chunk 04 (B1, RD-95): Hinglish, Hindi in Latin letters (076's interest_payload_valid)
    turnstile_token:str|None=Field(default=None,min_length=1,max_length=2048)


def interest_request_payload(body):
    """045's fourteen stored keys and the visitor's language (053's fifteenth)."""
    value,_=interest_payload(body)
    value=dict(value,language=body.language)
    return value,request_fingerprint(value)


def add_contact_routes(app,store,secrets,browser_request,limit,wake_publisher=None,*,delivery_ready=False,turnstile=None):
    def credential(request,body,scope):
        browser_request(request)
        limit(request,scope)
        if secrets is None:raise StorageUnavailable()
        saved=store.enquiry_protection(body.request_id)
        value=request.headers.get('x-enquiry-receipt')
        if saved is None:
            try:saved={'receipt_format':'v1','receipt_key_id':secrets.receipt_keys.metadata(value)['key_id']}
            except ValueError:raise AccessDenied() from None
        return secrets.receipt(body.request_id,value,format=saved['receipt_format'],key_id=saved['receipt_key_id']),saved

    def outcome(result):
        try:public=public_enquiry(result)
        except ValueError:raise StorageUnavailable() from None
        code=public.get('code')
        if code=='access_unavailable':raise AccessDenied()
        errors={'request_conflict':409,'contact_unavailable':503,'invalid_request':422,'please_wait':429,
            'verification_limit':429,'verification_changed':409,'verification_expired':410,'verification_incorrect':422}
        if code in errors:
            return JSONResponse({'code':code},errors[code],headers={'Retry-After':'60'} if errors[code]==429 else None)
        if code!='ok' or public.get('state') not in ('awaiting_verification','expired','locked','received'):
            raise StorageUnavailable()
        return public

    def interest_outcome(result,request_id):
        try:public=public_interest(result)
        except ValueError:raise StorageUnavailable() from None
        code=public.get('code')
        if code=='access_unavailable':raise AccessDenied()
        errors={'enquiry_closed':409,'offer_unavailable':409,'request_conflict':409,'contact_unavailable':503,
            'invalid_request':422,'please_wait':429,'interest_limit_reached':429,'turnstile_required':409,
            'turnstile_unavailable':503}
        if code in errors:
            return JSONResponse({'code':code},errors[code],headers={'Retry-After':'60'} if errors[code]==429 else None)
        if code!='ok' or str(UUID(str(public['request_id'])))!=str(request_id):raise StorageUnavailable()
        return public

    def wake(result,answer=outcome):
        # Publication must happen after the store call commits, including retries.
        if isinstance(result,dict) and result.get('code')=='ok' and wake_publisher is not None:
            wake_publisher.publish()
        return answer(result)

    @app.post('/api/contact/start')
    def start(request:Request,body:EnquiryInput):
        receipt,protection=credential(request,body,'contact_start')
        if delivery_ready is not True:raise StorageUnavailable()
        payload,fingerprint=enquiry_payload(body)
        digest,encrypted=secrets.challenge(body.request_id,payload['email'],1)
        return wake(store.start_enquiry(body.request_id,receipt,fingerprint,payload,digest,encrypted,
                    secrets.digest('email-quota',payload['email'].casefold()),
                    protection['receipt_key_id'],secrets.digest_key.active))

    @app.post('/api/interest/start')
    def start_interest(request:Request,body:InterestRequest):
        # Format-3 course interest (045, re-made in 053): no code step; verified at admission. Turnstile
        # first (session 3.4, C19): WhatsApp and SMS would be sent, so a program must not reach them.
        receipt,protection=credential(request,body,'contact_start')
        if delivery_ready is not True:raise StorageUnavailable()
        from .turnstile import VERIFIED,UNAVAILABLE
        if turnstile is None:return JSONResponse({'code':'turnstile_unavailable'},503)
        if body.turnstile_token is None:return JSONResponse({'code':'turnstile_required'},409)
        # The interest's own id is Cloudflare's idempotency key, so a retry of this request is judged again.
        verdict=turnstile.verify(body.turnstile_token,'interest',idempotency_key=body.request_id)
        if verdict==UNAVAILABLE:return JSONResponse({'code':'turnstile_unavailable'},503)
        if verdict!=VERIFIED:return JSONResponse({'code':'turnstile_required'},409)
        payload,fingerprint=interest_request_payload(body)
        email_key=secrets.digest('email-quota',payload['email'].casefold()) if payload['email'] else None
        return wake(store.start_interest(body.request_id,receipt,fingerprint,payload,
                    secrets.digest('phone-quota',payload['phone']),email_key,protection['receipt_key_id'],turnstile=VERIFIED),
                    lambda result:interest_outcome(result,body.request_id))

    @app.post('/api/contact/status')
    def status(request:Request,body:EnquiryReference):
        receipt,_=credential(request,body,'contact_read')
        return outcome(store.enquiry_status(body.request_id,receipt))

    @app.post('/api/contact/resend')
    def resend(request:Request,body:EnquiryResend):
        receipt,_=credential(request,body,'contact_start')
        if delivery_ready is not True:raise StorageUnavailable()
        saved=store.enquiry_verification_context(body.request_id,receipt)
        if not isinstance(saved,dict):raise AccessDenied()
        generation=min(saved['generation']+1,3)
        digest,encrypted=secrets.challenge(body.request_id,saved['email'],generation)
        return wake(store.resend_enquiry(body.request_id,receipt,body.operation_id,generation,digest,encrypted,secrets.digest_key.active))

    @app.post('/api/contact/verify')
    def verify(request:Request,body:EnquiryVerify):
        receipt,_=credential(request,body,'contact_verify')
        saved=store.enquiry_verification_context(body.request_id,receipt)
        if not isinstance(saved,dict):raise AccessDenied()
        digest=secrets.digest('code',body.request_id,body.generation,saved['email'],body.code,
            key_id=saved['code_digest_key_id'],format=saved['code_digest_format'])
        return wake(store.verify_enquiry(body.request_id,receipt,body.generation,digest))

    @app.get('/api/contact/policy')
    def policy():
        if secrets is None:raise StorageUnavailable()
        return {'version':1,'receipt_key_id':secrets.digest_key.active}
