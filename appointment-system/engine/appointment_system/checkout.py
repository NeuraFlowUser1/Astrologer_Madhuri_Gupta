"""Durable reservation and bounded, receipt-authorized payment launch."""

import re
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .access import AccessDenied, COOKIE_NAME, authorize_context, parse_context,context_identifier
from .errors import Rejected
from .connection import StorageUnavailable
from .models import BookingRequest
from .order_creation import create_once
from .payment_evidence import PaymentEvidence
from .razorpay import RazorpayFailure,saved_order_receipt
from .receipt_view import receipt_view, timestamp
from .recovery import _items
from .security import receipt_digest


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID


def pinned(accounts, row):
    """Order creation: the booking's exact (active) version only."""
    if accounts is None:
        raise StorageUnavailable('Payments are not configured.')
    return accounts.pinned(row['merchant_id'], row['mode'], row['credential_version'])


def reading(accounts, row):
    """Every GET on a saved booking (C14): her merchant's current key, also after a replacement."""
    if accounts is None:
        raise StorageUnavailable('Payments are not configured.')
    return accounts.reading(row['merchant_id'], row['mode'], row['credential_version'])


def note_missing_host_keys(store, accounts, webhook, mode_rule, result):
    """C17: her active account named by the refusal, with no usable record on this host, is marked."""
    account, provider = result.get('account'), result.get('provider_id')
    if not isinstance(account, dict) or type(provider) is not str:
        return False
    merchant, mode, version = (account.get(key) for key in ('merchant_id', 'mode', 'credential_version'))
    if any(type(value) is not str for value in (merchant, mode, version)):
        return False
    from .payment_readiness import usable_record
    if usable_record(accounts, webhook, provider, merchant, mode, version, mode_rule=mode_rule):
        return False
    try:
        return store.note_provider_payment_problem(provider, merchant, mode, version, 'host_keys_missing') is True
    except StorageUnavailable:
        return False


def turnstile_verdict(turnstile, token, request_id):
    """'verified' or 'unavailable' for the database; None when the token does not pass."""
    from .turnstile import VERIFIED, UNAVAILABLE
    if turnstile is None:
        return UNAVAILABLE
    verdict = turnstile.verify(token, 'direct_booking', idempotency_key=request_id)
    return verdict if verdict in (VERIFIED, UNAVAILABLE) else None


def resume_checkout(store, accounts, settings, request_id, secret, wake,*,sending_ready=None):
    saved = store.receipt_snapshot(request_id)
    view = receipt_view(saved, request_id, secret, settings.receipt_key,sending_ready=sending_ready)
    row = saved['booking']
    if saved.get('booking_product_enabled') is False:
        return dict(receipt=view,checkout=None)
    if (view['appointment_state'] != 'held' or row['order_state'] != 'ready'
            or row.get('resolved_at') is not None or view['payment_state'] in
            ('captured', 'refunded', 'partially_refunded', 'needs_attention')):
        return dict(receipt=view, checkout=None)
    adapter = reading(accounts, row)
    job = store.claim_checkout_resume(row['booking_id'])
    if not job:
        return dict(receipt=view, checkout=None, retry_after=15)
    launch = False
    error = None
    followup_cursor = job['recovery_cursor']
    try:
        order = adapter.order(row['provider_order_id'])
        if (order.get('id') != row['provider_order_id'] or order.get('entity') != 'order'
                or order.get('receipt') != saved_order_receipt(row)
                or type(order.get('amount')) is not int or order['amount'] != row['amount_paise']
                or order.get('currency') != row['currency'] or order.get('partial_payment', False) is not False):
            raise RazorpayFailure('payment_order_mismatch')
        items = _items(adapter.order_payments(row['provider_order_id']))
        # A full page is ambiguous, not proof that every attempt was inspected.
        if len(items) >= 100:
            raise RazorpayFailure('payment_response_incomplete')
        try:
            evidence = [PaymentEvidence.model_validate(item) for item in items]
        except (ValueError,Rejected):
            raise RazorpayFailure('payment_response_invalid') from None
        if (len({item.id for item in evidence}) != len(evidence)
                or any(item.order_id != row['provider_order_id'] for item in evidence)):
            raise RazorpayFailure('payment_response_invalid')
        # Persist at most two financially relevant observations per HTTP call.
        # Larger sets stay with the durable, cursor-based recovery consumer.
        relevant = [item for item in evidence if item.status != 'failed' or item.captured or item.amount_refunded]
        if len(evidence) > 2:
            followup_cursor = max(1, followup_cursor)
        # Failed attempts also replace older pending observations in receipts.
        # Financial/pending evidence takes priority within the bounded batch.
        ordered = relevant + [item for item in evidence if item not in relevant]
        for item in ordered[:2]:
            store.observe_payment(row['context_id'], row['booking_id'], row, item)
        launch = (not relevant and order.get('status') in ('created', 'attempted')
            and type(order.get('amount_paid')) is int and order['amount_paid'] == 0
            and type(order.get('amount_due')) is int and order['amount_due'] == row['amount_paise']
            and all(item.amount == row['amount_paise'] and item.currency == row['currency'] for item in evidence))
    except RazorpayFailure as exc:
        error = exc.code
    # Lease fencing prevents a slow request returning a launch after another
    # worker took ownership. Database commit failure propagates, never launches.
    finished = store.finish_checkout_resume(job, 15, followup_cursor, job['order_search_skip'], error=error)
    if error == 'payment_credentials_rejected':
        # Hook 2 (C8): after the launch's own outcome is saved; an outage never marks.
        from .payment_accounts import note_refused
        note_refused(store, accounts, adapter)
    if wake is not None:
        wake.publish()
    current = receipt_view(store.receipt_snapshot(request_id), request_id, secret, settings.receipt_key,sending_ready=sending_ready)
    if (finished is not True or not launch or current['appointment_state'] != 'held'
            or current['payment_state'] not in ('unobserved', 'failed_observed')
            or store.checkout_launchable(row['booking_id']) is not True):
        return dict(receipt=current, checkout=None, retry_after=15)
    current = dict(current, next_actions=['resume_payment', 'check_status'])
    # Format 3 (056, plan session-2-3 §4.1): the payment order's own mode, so the booking panel's module accepts
    # a practice key only for a practice order and a live key only for a live one. Versions 1/2 unchanged.
    mode = {}
    if 'booking_number' in current:
        if row.get('mode') not in ('test', 'live'):
            raise StorageUnavailable('Payment preparation is temporarily unavailable.')
        mode = {'mode': row['mode']}
    return dict(receipt=current, checkout=dict(key_id=adapter.credentials.key_id,
        order_id=row['provider_order_id'], amount_paise=row['amount_paise'], currency=row['currency'], **mode,
        **({'email_optional':row['has_booking_email'] is False} if type(row.get('has_booking_email')) is bool else {})))


def add_checkout_routes(app, store, settings, accounts, browser_request, limit, wake,*,verification_keys=None,sending_ready=None,webhook_account=None,provider_store=None,mode_rule=None,turnstile=None,phone_code_keys=None):
    @app.post('/api/checkout/resume')
    def resume(request: Request, body: ResumeRequest):
        browser_request(request)
        limit(request, 'checkout')
        try:
            return resume_checkout(store, accounts, settings, body.request_id,
                                   request.headers.get('x-booking-receipt'), wake,sending_ready=sending_ready)
        except RazorpayFailure:
            raise StorageUnavailable('Payment recovery is temporarily unavailable.') from None

    @app.post('/api/checkout')
    def checkout(request: Request, body: BookingRequest):
        browser_request(request)
        limit(request, 'checkout')
        secret = request.headers.get('x-booking-receipt')
        try:
            receipt_digest(body.request_id, secret, settings.receipt_key)
        except ValueError:
            raise AccessDenied() from None
        token=request.cookies.get(COOKIE_NAME)
        context_id=context_identifier(token,settings.context_key)
        snapshot = store.context_snapshot(context_id)
        row = snapshot.get('context')
        if row:
            row = dict(row, expires_at=timestamp(row['expires_at']))
        context_id,digest=parse_context(token,settings.context_key,row)
        authorize_context(row, digest, timestamp(snapshot['server_now']))
        from .payment_readiness import ready_accounts
        # Settings format 3 (C5): the list of every provider's ready record; the database picks hers (or none,
        # when she is paid directly, which needs no account). Chunk 03 (plan section 8.1): a request in the
        # version 1 or 2 shape (a page opened before the move) never reserves against a merchant: the database
        # answers its committed admission with `existing` (its receipt) and anything else with `upgrade_required`.
        if body.promise is not None:
            expected = ready_accounts(accounts, webhook_account, provider_store, mode_rule=mode_rule)
        else:
            expected = None
        # The transaction distinguishes existing commitments from a proven
        # uncommitted attempt before returning a safe-to-clear rejection.
        arguments={'expected_merchant':expected}
        if body.verification_grant is not None:arguments['verification_keys']=verification_keys
        if body.phone_grant is not None:arguments['phone_code_keys']=phone_code_keys
        if body.turnstile_token is not None:
            # Session 3.4 (C12, C13): only a direct booking made while the owner's code switch is off
            # needs it, and the database decides that; Python forwards its verdict, never the token.
            # The request's own id is Cloudflare's idempotency key, so a retry is judged again.
            arguments['turnstile']=turnstile_verdict(turnstile, body.turnstile_token, body.request_id)
        result = store.reserve(context_id, body, secret, settings.receipt_key, **arguments)
        if result.get('code') not in ('reserved', 'existing'):
            code = result.get('code')
            messages = {
                'payment_not_configured': 'We could not start payment. No appointment has been confirmed. Please try again later or contact the practice.',
                'upgrade_required': 'Please refresh the booking page to use the current booking options.',
                'payment_method_unavailable': 'Please choose an available payment option.',
                'request_conflict': 'These details differ from your saved request. Please return to your booking.',
                'request_rejected': 'This request cannot be reused. Please choose a time again.',
                'checkout_in_progress': 'Please finish or check your existing booking first.',
                'intake_closed': 'Online booking is not available at the moment.',
                'quote_changed': 'The consultation details have changed. Please review them again.',
                'promise_changed': 'The fee or booking rules changed in the meantime. Please review the new details and confirm again.',
                'option_unavailable': 'This booking option is no longer available. Please refresh the booking page.',
                'verification_required': 'Please verify your email before continuing.',
                'invalid_details': 'Please check your contact and birth details.',
                'preparation_required': 'Please fill the required consultation details.',
                'service_unavailable': 'Please choose an available consultation.',
                'invalid_time': 'Please choose an available appointment time.',
                'time_unavailable': 'That time is no longer available. Please choose another.',
                'context_expired': 'Please refresh the booking page before continuing.',
                'rate_limited': 'Please wait before trying another booking.',
                'phone_code_required': 'Please confirm your mobile number with the code we send you.',
                'turnstile_required': 'Please complete the check on this page and try again.',
                'turnstile_unavailable': 'We could not complete the check just now. Please try again shortly.',
                # Meeting kinds per service (chunk 02, G1): the chosen kind is the database's to judge.
                'meeting_required': 'Please choose how you would like to meet.',
                'meeting_unavailable': 'This way of meeting is not available just now. Please choose another.',
                'invalid_request': 'Please check the details and try again.',
                # Chunk 04: the route when the provider offers both (A1, RD-88), and a child's booking (B4, RD-79).
                'payment_choice_required': 'Choose how you want to pay.',
                'guardian_required': 'A parent or guardian must book for a child and agree.',
            }
            if code not in messages:
                raise StorageUnavailable('Reservation outcome unavailable.')
            answer = dict(code=code, message=messages[code])
            # Chunk 04 (B4): the one field the database names for a missing age, so the page can mark it.
            if code == 'invalid_details' and result.get('fields') == ['age_years']:
                answer['fields'] = ['age_years']
            if code == 'payment_not_configured' and body.promise is not None:
                # Her account is named for the mark only; it never reaches the visitor.
                if note_missing_host_keys(store, accounts, webhook_account, mode_rule, result) and wake is not None:
                    # The mark's re-check is due in 15 minutes: tell the quiet timer.
                    try:
                        wake.publish()
                    except Exception:
                        pass
            if code == 'promise_changed':
                # Only the current promise and its hash pass through, so the
                # panel redraws and resubmits (new request id) without a read.
                promise, digest = result.get('promise'), result.get('promise_digest')
                if (not isinstance(promise, dict) or type(digest) is not str
                        or not re.fullmatch(r'[a-f0-9]{64}', digest)):
                    raise StorageUnavailable('Reservation outcome unavailable.')
                answer.update(promise=promise, promise_digest=digest)
            return JSONResponse(answer, 422 if code in ('invalid_details','preparation_required','meeting_required','invalid_request',
                                                        'payment_choice_required','guardian_required') else 503 if code in ('payment_not_configured','turnstile_unavailable') else 429 if code == 'rate_limited' else 409)
        saved = store.receipt_snapshot(body.request_id)
        receipt = receipt_view(saved, body.request_id, secret, settings.receipt_key, sending_ready=sending_ready)
        row = saved['booking']
        if row['context_id'] != str(context_id) or row['booking_id'] != str(result['booking_id']):
            raise AccessDenied()
        if receipt.get('payment_method') in ('at_clinic', 'direct'):
            # SQL committed the appointment and claim. No provider order exists
            # (paid at the clinic, or paid to the provider at the consultation).
            if receipt['appointment_state'] not in ('confirmed', 'cancelled'):
                raise StorageUnavailable('Appointment confirmation unavailable.')
            if wake is not None:
                try:
                    wake.publish()
                except Exception:
                    # The durable delivery jobs remain queued. A failed wake
                    # must not turn a committed booking paid outside into an error.
                    pass
            return dict(receipt=receipt, checkout=None)
        try:
            adapter = pinned(accounts, row)
            create_once(store, adapter, context_id, row['booking_id'], accounts=accounts)
            if wake is not None:
                wake.publish()
            return resume_checkout(store, accounts, settings, body.request_id, secret, wake,sending_ready=sending_ready)
        except RazorpayFailure:
            # The committed reservation remains visible/recoverable. No new
            # request, another provider order, or automatic retry is invented.
            raise StorageUnavailable('Payment preparation is temporarily unavailable.') from None
