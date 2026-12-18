"""Bounded recovery of saved work; never creates another Razorpay order.

One claimed job per call bounds provider requests; lease expiry fences job
completion if a slow provider outlasts it. The external
scheduler repeats these calls. No appointment-date/receipt-expiry cutoff can
silently discard unresolved money. Missing credentials leave work pending.

Every read for a saved booking goes through `accounts.reading` (her merchant's
current key, also after the booking's own key was replaced; plan C14), and a
verified event is read through its own merchant's reading record (a retired
merchant's events too). Razorpay refusing a provider's key marks her account
once, after the job's own outcome is saved (C8, hooks 4 and 5); an outage never
marks anything. An event whose order is recorded under another merchant raises
the mix-up alarm (C16); an event about a payment that is not a website order is
closed with its stored body erased (C15).
"""

import re
from uuid import UUID

from .payment_accounts import Accounts,note_refused  # noqa: F401 (`recovery.Accounts` stays importable)
from .payment_evidence import fetch_and_record,PaymentEvidence
from .razorpay import Razorpay,RazorpayFailure,identifier,merchant_identity,order_receipt,saved_order_receipt
from .receipt_view import timestamp
from .financial_resources import fetch_resource,payment_fact,digest,recovery_delay

# Every receipt format the engine has ever written (`razorpay.order_receipt`); a receipt made by
# any of them, in either mode, is the engine's, so its notice is never closed as foreign.
RECEIPT_FORMATS=('provider-receipt-v1','astro-order-receipt-v1','sarsa-order-receipt-v1')
RECEIPT_SHAPE=re.compile(r'[a-z0-9]{1,4}_[0-9a-f]{32}\Z')


def engine_receipt(value):
    """True when an order receipt carries one of the engine's own prefixes and an intent id."""
    if type(value) is not str or not RECEIPT_SHAPE.fullmatch(value):
        return False
    intent=value[-32:]
    return any(order_receipt(intent,mode,receipt_format)==value
               for receipt_format in RECEIPT_FORMATS for mode in ('test','live'))


def receipt_intent(value):
    """The booking id an engine receipt was made for (`order_receipt`: prefix + the intent's hex)."""
    return str(UUID(hex=value[-32:]))


def _order_in_account(adapter,order_id):
    """One GET of the order with this merchant's own reading key: True found, False 404; else raises."""
    try:
        order=adapter.order(order_id)
    except RazorpayFailure as failure:
        if failure.code=='payment_resource_missing':
            return False
        raise
    if not isinstance(order,dict) or order.get('entity')!='order' or order.get('id')!=order_id:
        raise RazorpayFailure('payment_response_invalid')
    return True


def _refused(store,accounts,adapter,error):
    """Hooks 4 and 5: called after the job's own outcome is saved; never for an outage."""
    if error=='payment_credentials_rejected':
        note_refused(store,accounts,adapter)


def _items(response):
    if (not isinstance(response,dict) or response.get('entity')!='collection'
            or not isinstance(response.get('items'),list) or len(response['items'])>100
            or type(response.get('count')) is not int or response['count']!=len(response['items'])
            or any(not isinstance(item,dict) for item in response['items'])):
        raise RazorpayFailure('payment_response_invalid')
    return response['items']


def _matching_order(order,job):
    try:
        identifier(order.get('id'),'order')
    except (ValueError,AttributeError):
        return False
    return (order.get('entity')=='order' and order.get('receipt')==saved_order_receipt(job)
            and type(order.get('amount')) is int and order['amount']==job['amount_paise']
            and order.get('currency')==job['currency'] and order.get('partial_payment',False) is False)


def delay_for(attempt):
    return min(3600,15*(2**min(max(int(attempt)-1,0),8)))


def run_payment_recovery_once(store,accounts):
    jobs=store.claim_payment_recovery(limit=1)
    if not jobs:
        return {'processed':0}
    job=jobs[0]
    cursor,search_skip=job['recovery_cursor'],job['order_search_skip']
    delay=recovery_delay(job) if job.get('server_now') else delay_for(job['attempts'])
    error=None;adapter=None
    try:
        if job['state']=='not_attempted':
            if timestamp(job['hold_expires_at'])<=timestamp(job['server_now']):
                store.abandon_unattempted(job['context_id'],job['booking_id'])
            delay=15
        else:
            adapter=accounts.reading(job['merchant_id'],job['mode'],job['credential_version'])
            order_id=job['provider_order_id']
            if not order_id:
                items=_items(adapter.orders_page(job['booking_id'],skip=search_skip,
                    receipt_format=job['provider_receipt_format'],
                    **({'from_time':int(timestamp(job['order_search_from']).timestamp()),
                        'to_time':int(timestamp(job['order_search_until']).timestamp())} if isinstance(adapter,Razorpay) else {})))
                candidates=[item for item in items if item.get('receipt')==saved_order_receipt(job)]
                if any(not _matching_order(item,job) for item in candidates):
                    raise RazorpayFailure('payment_order_mismatch')
                matches=candidates
                if len(matches)>1:
                    store.advance_order_search(job,sorted(set(item['id'] for item in matches))[:2],len(items)<100)
                    raise RazorpayFailure('payment_order_mismatch')
                result=store.advance_order_search(job,sorted(set(item['id'] for item in matches))[:2],len(items)<100)
                if not isinstance(result,dict):raise RazorpayFailure('payment_response_invalid')
                search_skip=search_skip+90 if len(items)==100 else 0
                if result.get('code')=='conflict':raise RazorpayFailure('payment_order_mismatch')
                if result.get('code')=='match':
                    order_id=identifier(result.get('order_id'),'order')
                    remote=adapter.order(order_id)
                    if not _matching_order(remote,job):raise RazorpayFailure('payment_order_mismatch')
                    store.record_order_creation(job['context_id'],job['booking_id'],job,order_id)
            if order_id:
                items=_items(adapter.order_payments(order_id))
                payment_ids=[]
                for item in items:
                    if item.get('entity')!='payment' or item.get('order_id')!=order_id:
                        raise RazorpayFailure('payment_response_invalid')
                    try:
                        payment_ids.append(identifier(item.get('id'),'pay'))
                    except ValueError:
                        raise RazorpayFailure('payment_response_invalid') from None
                payment_ids=sorted(set(payment_ids))
                if payment_ids:
                    start=cursor%len(payment_ids)
                    selected=payment_ids[start:start+2]
                    for payment_id in selected:
                        fetch_and_record(store,adapter,job['context_id'],job['booking_id'],payment_id)
                    cursor=(start+len(selected))%len(payment_ids)
                # Empty list is only an observation. Never abandon/re-create.
    except RazorpayFailure as exc:
        # Generic provider faults retain the durable job; no sensitive provider
        # response is written to a public message or log.
        error=exc.code
    saved=store.finish_payment_recovery(job,delay,cursor,search_skip,error=error)
    _refused(store,accounts,adapter,error)
    return {'processed':1 if saved is True else 0,'retry':saved is not True or error is not None}


def run_payment_event_once(store,accounts,*,source=None):
    if source not in (None,'resource','inbox'):raise ValueError('payment_lane_invalid')
    resources=[] if source=='inbox' else store.claim_financial_resources()
    if resources:
        job=resources[0];error=None;provider=None
        try:
            provider=accounts.reading(job['merchant_id'],job['mode'],job['credential_version'])
            parent=payment_fact(provider.payment(job['payment_id']),payment_id=job['payment_id'],
                order_id=job['order_id'],amount=job['amount_paise'])
            fact=fetch_resource(provider,job['fact'])
            outcome=store.observe_financial_resource(job['booking_id'],job,fact,'provider_fetch',digest(fact),parent)
            if outcome.get('attention_reason'):raise RazorpayFailure(outcome['attention_reason'])
            if fact['kind']=='refund':
                store.observe_payment(job['context_id'],job['booking_id'],job,PaymentEvidence.model_validate(parent))
        except RazorpayFailure as failure:error=failure.code
        saved=store.finish_financial_resource(job,recovery_delay(job),error)
        _refused(store,accounts,provider,error)
        return {'processed':int(saved is True),'retry':saved is not True or error is not None}
    if source=='resource':return {'processed':0}
    jobs=store.claim_payment_events(limit=1)
    if not jobs:
        return {'processed':0}
    job=jobs[0]
    done=False;foreign=False;used=None;booking=None
    error='payment_order_not_linked'
    try:
        merchant,mode=job['account_id'],job['environment']
        reference=job['payload']
        # A verified notice of a kind the engine does not handle (saved as {event, unmapped}) is closed
        # like a foreign one: its body is erased and it is never retried (review A, finding 2; every
        # installation). No provider request is needed.
        foreign=isinstance(reference,dict) and reference.get('unmapped') is True
        adapter=used=None if foreign else accounts.reading(merchant,mode,None)
        payment_id,order_id=(None,None) if foreign else (reference.get('payment_id'),reference.get('order_id'))
        if not order_id and payment_id:
            payment=adapter.payment(payment_id)
            if not isinstance(payment,dict) or payment.get('entity')!='payment' or payment.get('id')!=payment_id or 'order_id' not in payment:
                raise RazorpayFailure('payment_response_invalid')
            order_id=payment['order_id']
            # A payment with no order at all is not a website payment (C15).
            foreign=order_id is None
        if foreign:
            pass
        elif not order_id:
            raise RazorpayFailure('payment_response_invalid')
        else:
            try:
                identifier(order_id,'order')
            except (ValueError,TypeError):
                raise RazorpayFailure('payment_response_invalid') from None
            booking=store.find_order(merchant,mode,order_id)
            if not booking:
                found=store.find_order_any_merchant(order_id)
                if found is not None:
                    if not isinstance(found,dict) or type(found.get('merchant_id')) is not str:
                        raise RazorpayFailure('payment_response_invalid')
                    if (merchant_identity(found['merchant_id']),found.get('mode'))!=(merchant_identity(merchant),mode):
                        # The mix-up alarm (C16): this merchant's verified notice names an order the
                        # website recorded under another account. It is real only if Razorpay shows the
                        # order in this merchant's own account (review A, finding 7: an astrologer could
                        # sign a notice naming another's order id). Real: both accounts close at once.
                        # Not there (404): kept for review and nobody closed. Either way the notice is
                        # kept (body kept, not linked, no longer retried, so a later repair of the keys
                        # is never undone by a retry). An outage raises and is retried, marking nothing.
                        if _order_in_account(adapter,order_id):
                            store.note_payment_account_mismatch(merchant,found['merchant_id'],mode)
                            done=True;error='payment_account_mismatch'
                        else:
                            done=True;error='payment_mismatch_unconfirmed'
                    # Otherwise it was recorded under its own merchant meanwhile: retried, then linked.
                else:
                    order=adapter.order(order_id)
                    if not isinstance(order,dict) or order.get('entity')!='order' or order.get('id')!=order_id:
                        raise RazorpayFailure('payment_response_invalid')
                    # An order the engine did not make (her other income) is not ours (C15); nor is an
                    # engine receipt whose intent is no booking here (another installation sharing her
                    # merchant; review A, finding 8). One this engine made but has not recorded yet
                    # (a lost save: its booking exists) stays not linked and is retried.
                    receipt=order.get('receipt')
                    foreign=not engine_receipt(receipt) or not store.booking_exists(receipt_intent(receipt))
        if booking and not foreign and not done:
            pinned=used=accounts.reading(booking['merchant_id'],booking['mode'],booking['credential_version'])
            resource=reference.get('resource_fact')
            if resource:
                intent=store.order_intent(booking['context_id'],booking['booking_id'])
                parent=payment_fact(pinned.payment(payment_id),payment_id=payment_id,order_id=order_id,amount=intent['amount_paise'])
                store.observe_financial_resource(booking['booking_id'],intent,resource,'signed_webhook',job['body_hash'],parent)
                current=fetch_resource(pinned,resource)
                outcome=store.observe_financial_resource(booking['booking_id'],intent,current,'provider_fetch',digest(current),parent)
                if outcome.get('attention_reason') in ('refund_totals_conflict','financial_resource_conflict'):
                    raise RazorpayFailure(outcome['attention_reason'])
                if resource['kind']=='refund':
                    fetch_and_record(store,pinned,booking['context_id'],booking['booking_id'],payment_id,
                                     require_refund=current['status']=='processed')
            elif payment_id:
                fetch_and_record(store,pinned,booking['context_id'],booking['booking_id'],payment_id,
                                 require_refund=reference.get('event')=='refund.processed')
            else:
                # Order-only events wake the existing reconciliation job. They
                # are not themselves evidence of a captured payment.
                store.wake_payment_recovery(booking['booking_id'])
            done=True
            error=None
    except RazorpayFailure as exc:
        error=exc.code;foreign=False
    if foreign:
        # Done with outcome `foreign_order`: a minimal reference stays (event id, merchant, mode,
        # event kind); the stored original body is erased; no longer due work.
        if store.close_foreign_payment_event(job) is True:
            return {'processed':1,'retry':False}
        # The database found it is ours after all (or the lease ended): never closed; released and
        # retried as not linked, never left leased.
    delay=recovery_delay(job) if job.get('server_now') else delay_for(job['attempts'])
    saved=store.finish_payment_event(job,done=done,delay=delay,error=error)
    _refused(store,accounts,used,error)
    result={'processed':1 if saved is True else 0,'retry':saved is not True or not done}
    if error in ('payment_account_mismatch','payment_mismatch_unconfirmed'):result['attention']=True
    return result
