"""Final booking HTTP boundary; deployment routing is connected at cutover.

Contact uses separate durable contracts. Retired public submission paths are blocked. No unpaid-booking aliases,
mock modes, admin pages or external fallback URLs exist in this app. The website points to the room only through
`/admin` (chunk 04 D2, contract `docs/room-plug.md` §22): one temporary redirect to the room for this website, built
from the plug's own hosting value, while the plug is configured.
"""

from .request_budget import BudgetMiddleware,BudgetExpired,reference

from dataclasses import dataclass,field
from datetime import date,datetime,time,timedelta
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI,Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict

from .retired_routes import RetiredSubmissions
from .access import (AccessDenied,COOKIE_NAME,CONTEXT_SECONDS,authorize_context,new_context,parse_context,context_identifier)
from .availability import IntakeClosed,available_times
from .connection import StorageUnavailable
from .policy import InvalidSelection
from .rate_limit import RateLimited,consume_limit
from .receipt_view import receipt_view,timestamp
from .webhook import EventConflict,InvalidWebhook,MAX_WEBHOOK_BYTES,accept_webhook
from .credentials import ReceiptKeys,ContextKeys
from .keys import KeyRing,independent


@dataclass(frozen=True)
class Settings:
    origin: str
    receipt_key: ReceiptKeys = field(repr=False)
    context_key: ContextKeys = field(repr=False)
    risk_key: KeyRing = field(repr=False)

    def __post_init__(self):
        parsed=urlsplit(self.origin)
        if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment or self.origin!=f'https://{parsed.netloc}'
                or not isinstance(self.receipt_key,ReceiptKeys)
                or not isinstance(self.context_key,ContextKeys)
                or not isinstance(self.risk_key,KeyRing) or self.risk_key.purpose!='risk'):
            raise ValueError('Secure booking application settings are required.')
        independent((self.receipt_key.ring,self.context_key.ring,self.risk_key))


def admin_path(path):
    """`/admin`, `/admin/` and every address under it, in any letter case."""
    path=path.lower()
    return path=='/admin' or path.startswith('/admin/')


class AdminForward:
    """`/admin` and everything under it (chunk 04 D2, RD-74), booking on or off: `GET` and `HEAD` answer one `302` to
    `<the plug's issuer>/open/<installation id>`, never cached and sending no referrer; the query string and the
    rest of the path are dropped, so nothing a visitor adds reaches the address (no open redirect). Other methods
    answer `405`. While the plug is not configured the request goes on as one for an address this application does
    not have. The room's origin comes only from the hosting value, so no file names it."""

    def __init__(self,app,plug=None):
        self.app=app
        # The plug's audience is `plug:<installation id>` by construction (`plug_config.config_from_environment`).
        self.target=(None if plug is None else
                     (plug.config.issuer+'/open/'+plug.config.audience.removeprefix('plug:')).encode('ascii'))

    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or self.target is None or not admin_path(scope['path']):
            return await self.app(scope,receive,send)
        if scope['method'] in ('GET','HEAD'):
            status,headers=302,[(b'location',self.target)]
        else:
            status,headers=405,[(b'allow',b'GET, HEAD')]
        await send({'type':'http.response.start','status':status,'headers':headers+[(b'content-length',b'0'),
            (b'cache-control',b'no-store'),(b'referrer-policy',b'no-referrer'),(b'x-content-type-options',b'nosniff')]})
        await send({'type':'http.response.body','body':b''})


class ReceiptRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id: UUID


class RequestBoundary:
    def __init__(self,app,lookup_admission=None):
        self.app=app
        self.lookup_admission=lookup_admission

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        # The plug's addresses: PlugBoundary (outermost) already judged the request's shape and size and makes its
        # own headers (contract §1); nothing here reads or replaces them (build map R1).
        if scope['path'].startswith('/api/plug/'):
            return await self.app(scope,receive,send)
        lookup=scope['path']=='/api/booking/details'
        # Chunk 04 B3 (request K-2): the lookup and link routes answer privately too; they admit themselves
        # (booking_lookup.guard), so the admission below stays the details route's.
        private=lookup or scope['path']=='/api/booking/link' or scope['path'].startswith('/api/booking/lookup/')
        async def protected_send(message):
            if message['type']=='http.response.start':
                message=dict(message)
                # One value of each header set here (a route's own value, as the approval page's, is replaced).
                replaced=(b'cache-control',b'referrer-policy',b'x-content-type-options')+((b'x-robots-tag',) if private else ())
                headers=[(k,v) for k,v in message.get('headers',[]) if k.lower() not in replaced]
                message['headers']=headers+[(b'cache-control',b'private, no-store' if private else b'no-store'),(b'referrer-policy',b'no-referrer'),
                    (b'x-content-type-options',b'nosniff')]
                if private:
                    message['headers'].append((b'x-robots-tag',b'noindex, nofollow'))
            await send(message)
        if lookup and scope['method']=='POST':
            from starlette.concurrency import run_in_threadpool
            from .service_control import ControlError
            try:
                if self.lookup_admission is None:
                    raise StorageUnavailable()
                await run_in_threadpool(self.lookup_admission,Request(scope))
            except AccessDenied:
                response=JSONResponse({'code':'access_unavailable','message':'Please open this page on our website.'},403)
            except RateLimited as error:
                response=JSONResponse({'code':'please_wait','message':'Please wait before trying again.'},429,headers={'Retry-After':str(error.retry_after)})
            except ControlError as error:
                response=JSONResponse({'code':error.code,'message':'Please refresh this page to continue.'},error.status)
            except (StorageUnavailable,BudgetExpired):
                response=JSONResponse({'code':'temporarily_unavailable','message':'We cannot complete this request right now. Please try again shortly.'},503)
            except Exception:
                # This middleware sits outside route exception handling. Never
                # include a source address, identity pair or exception text.
                response=JSONResponse({'code':'temporarily_unavailable','message':'We cannot complete this request right now. Please try again shortly.'},503)
            else:
                response=None
            if response is not None:
                return await response(scope,receive,protected_send)
        if scope['method'] in ('POST','PUT','PATCH'):
            headers=dict(scope.get('headers',[]))
            # MSG91 pauses a report address that answers 4xx, so its route judges its own body after
            # its key (plan §4.4): only the size bound applies here.
            reports=scope['path']=='/api/webhooks/msg91'
            if not reports and (headers.get(b'content-type',b'').split(b';',1)[0].strip().lower()!=b'application/json'
                    or headers.get(b'content-encoding',b'identity').lower()!=b'identity'):
                return await JSONResponse({'code':'json_required','message':'Please send a supported request.'},415)(scope,receive,protected_send)
            webhook=scope['path'] in ('/api/webhooks/razorpay','/api/webhooks/resend','/api/webhooks/msg91')
            maximum=MAX_WEBHOOK_BYTES if webhook else 16384
            body=bytearray()
            while True:
                message=await receive()
                if message['type']=='http.disconnect':
                    return
                body.extend(message.get('body',b''))
                if len(body)>maximum:
                    return await JSONResponse({'code':'request_too_large','message':'This request is too large.'},413)(scope,receive,protected_send)
                if not message.get('more_body',False):
                    break
            if not webhook:
                from .serialization import decode
                from .errors import Rejected
                try:decode(bytes(body),maximum=maximum)
                except Rejected:
                    return await JSONResponse({'code':'invalid_request','message':'Please check the information and try again.'},422)(scope,receive,protected_send)
            sent=False
            async def bounded_receive():
                nonlocal sent
                if not sent:
                    sent=True
                    return {'type':'http.request','body':bytes(body),'more_body':False}
                return await receive()
            return await self.app(scope,bounded_receive,protected_send)
        return await self.app(scope,receive,protected_send)


def create_application(store,settings,*,verified_client_address,webhook_account=None,studio_services=None,worker_key=None,email_webhook=None,email_worker_key=None,email_sender=None,recovery_worker_key=None,payment_accounts=None,wake_publisher=None,contact_secrets=None,contact_delivery_ready=False,company_settings=None,company_database=None,control_publisher=None,worker_store=None,projection_reader=None,booking_verification_keys=None,recovery_release=None,provider_store=None,payment_mode_rule=None,message_mode=None,message_connector=None,message_webhook=None,message_values_keys=None,phone_code_keys=None,turnstile=None,plug=None,booking_link_keys=None):
    """Host integration must supply a tested, trusted client-address resolver.

    This is intentionally not inferred from user-supplied proxy headers. A
    missing resolver is a configuration error, never an unlimited-access mode.

    `plug` the plug's
    wiring (`plug_routes.PlugWiring`), or None while the plug is not configured: every `/api/plug/*` address then
    answers as an address this application does not have (contract §4 step 1).
    """
    if not isinstance(settings,Settings) or not callable(verified_client_address):
        raise ValueError('Booking application configuration is incomplete.')
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.state.operational_store=store
    provider_store=store if provider_store is None else provider_store
    from .storage import UnavailableStore
    worker_store=worker_store if worker_store is not None else UnavailableStore()
    from .booking_lookup import preparse_admission,add_routes as add_booking_details_routes
    app.add_middleware(RequestBoundary,lookup_admission=preparse_admission(store,settings,verified_client_address))
    add_booking_details_routes(app,store)
    app.add_middleware(RetiredSubmissions)
    # The last declared middleware is outermost: include slow body reception.
    app.add_middleware(BudgetMiddleware)
    from .visibility import BookingVisibility
    app.add_middleware(BookingVisibility,reader=projection_reader)
    # The plug (build map R1): its boundary is added last, so it is outermost and judges `/api/plug/*` first.
    from .plug_routes import PlugBoundary,add_plug_routes
    app.add_middleware(PlugBoundary,wiring=plug)
    add_plug_routes(app,plug)
    # `/admin` (chunk 04 D2): outermost of all, so it answers before any booking or body check, booking on or off.
    app.add_middleware(AdminForward,plug=plug)

    @app.get('/api/health',include_in_schema=False)
    def process_health():
        # Process liveness, independent of provider/account/database readiness.
        return JSONResponse({'status':'online'},headers={'Cache-Control':'no-store'})
    from .company_control import router as company_router,PRIVATE_HEADERS
    from .service_control import ControlError,settings_from_environment
    company_host=getattr(store,'_expected_host','')
    company_config=company_settings or settings_from_environment(company_host)
    from .service_control import ControlDatabase
    from .control_publication import Publisher,settings_from_environment as publication_settings
    company_database=company_database or (ControlDatabase(company_config) if company_config else None)
    control_publisher=control_publisher or (Publisher(company_database,publication_settings()) if company_database else None)
    # The worker's publication route is all that is left of the company routes (contract §22).
    app.include_router(company_router(publisher=control_publisher,worker_key=recovery_worker_key))

    @app.exception_handler(BudgetExpired)
    async def budget_exhausted(request,error):
        from .diagnostics import note
        note(request,'time_budget')
        return JSONResponse({'code':'request_pending','message':'This request could not finish in time. Please check its status before trying again.','reference':reference()},503,headers={'Cache-Control':'no-store'})

    @app.exception_handler(ControlError)
    async def controlled_error(request,error):
        message=error.message or ('Online booking is unavailable. Please use the contact page.' if error.code=='booking_disabled'
                                  else 'Please refresh this page or sign in again to continue.')
        return JSONResponse({'code':error.code,'message':message},status_code=error.status,headers=PRIVATE_HEADERS)

    from .errors import Rejected
    @app.exception_handler(Rejected)
    async def rejected_request(request,error):
        # These errors contain only the defined public wording and field names.
        return JSONResponse(error.public(),status_code=error.status,headers=PRIVATE_HEADERS)

    def browser_request(request):
        if request.headers.get('origin')!=settings.origin:
            raise AccessDenied()

    def limit(request,scope,*,booking=False):
        consume_limit(store,scope,verified_client_address(request),settings.risk_key,booking=booking)

    from .resource_consent import router as resource_consent_router
    app.include_router(resource_consent_router(studio_services,company_config,company_database,limit,wake=wake_publisher,plug=plug))

    from .contact_routes import add_contact_routes
    add_contact_routes(app,store,contact_secrets,browser_request,limit,wake_publisher,delivery_ready=contact_delivery_ready,
        turnstile=turnstile)

    from .checkout_verification import add_checkout_verification_route
    add_checkout_verification_route(app,store,settings,payment_accounts,browser_request,limit,wake_publisher)
    from .checkout import add_checkout_routes
    add_checkout_routes(app,store,settings,payment_accounts,browser_request,limit,wake_publisher,verification_keys=booking_verification_keys,sending_ready=email_sender is not None,webhook_account=webhook_account,provider_store=provider_store,mode_rule=payment_mode_rule,turnstile=turnstile,
        phone_code_keys=phone_code_keys)
    from .receipt_copy import add_receipt_copy_routes
    add_receipt_copy_routes(app,store,settings,browser_request,limit,wake_publisher,sending_ready=email_sender is not None)
    from .booking_verification import add_booking_verification_routes
    from .booking_verification_delivery import run_booking_code_once
    deliver=(lambda job:run_booking_code_once(worker_store,email_sender,booking_verification_keys,job=job)) if email_sender is not None and booking_verification_keys is not None else None
    add_booking_verification_routes(app,store,settings,booking_verification_keys,browser_request,limit,wake_publisher,deliver=deliver)
    # The visitor's phone code (plan §4.13-§4.14): it answers code_unavailable while the message mode
    # sends nothing, so no code is stored that could never arrive.
    from .phone_code import add_phone_code_routes
    add_phone_code_routes(app,store,settings,phone_code_keys,turnstile,browser_request,limit,wake_publisher,message_mode=message_mode)
    # Chunk 04 B3 (request K-2): "My booking" by one-time code and by private link (079).
    from .booking_lookup import add_my_booking_routes
    add_my_booking_routes(app,store,settings,verified_client_address,phone_code_keys=phone_code_keys,link_keys=booking_link_keys,
        turnstile=turnstile,wake=wake_publisher,message_mode=message_mode)
    @app.exception_handler(Exception)
    async def unexpected(request,error):
        from .diagnostics import request_reference
        identity=request_reference(request)
        return JSONResponse({'code':'temporarily_unavailable','message':'We cannot complete this request right now. Please try again shortly.'},503,
            headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','X-Booking-Reference':identity or ''})

    @app.exception_handler(AccessDenied)
    async def denied(request,error):
        return JSONResponse({'code':'access_unavailable','message':'We cannot safely open this booking here. Please use your original booking page or contact us.'},403)

    @app.exception_handler(StorageUnavailable)
    async def unavailable(request,error):
        from .diagnostics import note
        note(request,'storage_unavailable')
        return JSONResponse({'code':'temporarily_unavailable','message':'We cannot complete this request right now. Please try again shortly.'},503)

    @app.exception_handler(IntakeClosed)
    async def closed(request,error):
        return JSONResponse({'code':'booking_unavailable','message':'Online booking is not available at the moment. Please contact us for help.'},503)

    @app.exception_handler(RateLimited)
    async def limited(request,error):
        return JSONResponse({'code':'please_wait','message':'Please wait before trying again.'},429,
                            headers={'Retry-After':str(error.retry_after)})

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(InvalidSelection)
    async def invalid(request,error):
        # Do not return Pydantic's raw input values (names/contact/notes).
        if request.url.path=='/api/booking/details' and isinstance(error,RequestValidationError):
            allowed={'full_name','phone','cursor','request_id'}
            fields=sorted({entry['loc'][1] for entry in error.errors()
                if len(entry.get('loc',()))>1 and entry['loc'][0]=='body' and entry['loc'][1] in allowed})
            return JSONResponse({'code':'invalid_request','message':'Please check the details and try again.','fields':fields},422)
        return JSONResponse({'code':'invalid_request','message':'Please check the details and try again.'},422)

    # The eleven-lane contract is the only asynchronous consumer entry point.
    # Old empty-body routes cannot bypass release/generation/turn admission.
    # WhatsApp, SMS and the team's emails (plan §4.3): the lanes run only with a message mode, which
    # alone decides whether and where anything is sent (§4.5).
    from .message_delivery import MessageLanes
    # Chunk 04 B3/B5 (request M-4): the lanes make the visitor's `linkKey` for `{link}` with the private link's ring.
    message_lanes=(MessageLanes(message_mode,message_connector,email_sender,message_values_keys,link_keys=booking_link_keys)
                   if message_mode is not None else None)
    from .recovery_contract import add_routes as add_common_worker_routes
    add_common_worker_routes(app,worker_store,recovery_release,recovery_key=recovery_worker_key,
        email_key=email_worker_key,google_key=worker_key,sender=email_sender,code_keys=booking_verification_keys,
        contact_keys=contact_secrets,google=studio_services,accounts=payment_accounts,publisher=control_publisher,
        webhook=webhook_account,mode_rule=payment_mode_rule,messages=message_lanes)

    @app.get('/api/booking-policy')
    def booking_policy(request:Request):
        limit(request,'availability',booking=True)
        policy=store.public_policy()
        policy["receipt_access"]={"version":1,"key_id":settings.receipt_key.ring.active}
        return policy

    # The day answer (unchanged) or her whole window in one answer (056, plan §4.2): exactly one form per
    # request (`day`, or `from` with `days`), checked before the limit, as the required `day` was before.
    from fastapi import Query
    from .availability import available_range
    @app.get('/api/availability')
    def availability(request:Request,service_id:str,day:date|None=None,questions:int=1,
                     from_:date|None=Query(None,alias='from'),days:int|None=None):
        if not ((day is not None and from_ is None and days is None) or (day is None and from_ is not None and days is not None)):
            raise InvalidSelection('Please choose a valid appointment date.')
        limit(request,'availability',booking=True)
        if day is not None:
            return available_times(store,service_id,day,questions)
        return available_range(store,service_id,from_,days,questions)

    @app.post('/api/checkout-context')
    def checkout_context(request:Request):
        browser_request(request)
        limit(request,'context')
        epoch=store.require_booking_admission()
        # Context issue follows schedule browsing, independently of payments. Existing
        # receipts retain independent recovery access through the status route.
        # The boolean read shows no settings document, so it serves every format.
        if store.booking_browsing_open() is not True:
            raise IntakeClosed()
        token=request.cookies.get(COOKIE_NAME)
        if token:
            try:
                context_id=context_identifier(token,settings.context_key)
                saved=store.context_snapshot(context_id)
                row=saved.get('context')
                if row:
                    row=dict(row,expires_at=timestamp(row['expires_at']))
                context_id,digest=parse_context(token,settings.context_key,row)
                authorize_context(row,digest,timestamp(saved['server_now']))
                if row.get("activation_epoch")==str(epoch):
                    return {'ready':True,'renewed':False}
            except AccessDenied:
                pass
        context_id,token,digest=new_context(settings.context_key)
        metadata=settings.context_key.metadata(token)
        store.create_context(context_id,digest,metadata=metadata)
        response=JSONResponse({'ready':True,'renewed':True})
        response.set_cookie(COOKIE_NAME,token,max_age=CONTEXT_SECONDS,secure=True,httponly=True,samesite='strict',path='/')
        return response

    @app.post('/api/checkout/status')
    def checkout_status(request:Request,body:ReceiptRequest):
        browser_request(request)
        limit(request,'receipt')
        snapshot=store.receipt_snapshot(body.request_id)
        return receipt_view(snapshot,body.request_id,request.headers.get('x-booking-receipt'),settings.receipt_key,sending_ready=email_sender is not None)

    @app.post('/api/webhooks/razorpay')
    async def razorpay_webhook(request:Request):
        if webhook_account is None:
            raise StorageUnavailable('Payment events are not configured.')
        # No browser Origin/IP quota on signed provider delivery.
        body=await request.body()
        from starlette.concurrency import run_in_threadpool
        try:
            return await run_in_threadpool(accept_webhook,provider_store,webhook_account,body,
                request.headers.get('x-razorpay-signature'),request.headers.get('x-razorpay-event-id'),
                on_saved=wake_publisher.publish if wake_publisher else None)
        except InvalidWebhook:
            return JSONResponse({'code':'invalid_event'},400)
        except EventConflict:
            return JSONResponse({'code':'event_conflict'},409)

    @app.post('/api/webhooks/resend')
    async def resend_webhook(request:Request):
        if email_webhook is None:
            raise StorageUnavailable('Email events are not configured.')
        body=await request.body()
        from starlette.concurrency import run_in_threadpool
        try:
            return await run_in_threadpool(email_webhook.receive,provider_store,body,request.headers,
                on_saved=wake_publisher.publish if wake_publisher else None)
        except InvalidWebhook:
            return JSONResponse({'code':'invalid_event'},400)
        except EventConflict:
            return JSONResponse({'code':'event_conflict'},409)

    @app.post('/api/webhooks/msg91')
    async def msg91_webhook(request:Request):
        # MSG91 signs nothing: the custom header carries one of the report keys (plan §4.4, C18).
        # A missing or wrong key answers 401 (MSG91 then pauses the address); any other body answers
        # 200, even one naming nothing known, and is never stored. A storage outage answers 503,
        # which MSG91 retries instead of pausing.
        if message_webhook is None:
            return JSONResponse({'code':'temporarily_unavailable'},503)
        if not message_webhook.accepts(request.headers):
            return JSONResponse({'code':'unauthorized'},401)
        body=await request.body()
        from starlette.concurrency import run_in_threadpool
        from .message_delivery import note_reports,reports
        await run_in_threadpool(note_reports,store,reports(body))
        return JSONResponse({'code':'received'},200)

    return app
