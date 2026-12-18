"""The website's Google approval page and its browser steps (contract `docs/room-plug.md` §15.2, §15.5, §22).

The room issues a one-time link through the plug (`google.repair_link`, `google.connect_link`); the approver opens it
on this page, which starts Google's consent through `owner-start` (a repair link) or `connect-start` (a connect link).
Google answers at `callback`, which stages the permission and, when the lease that issued the link is still alive and
fresh, installs it at once with that lease's own session, made again from the lease's row (`plug_leases`); otherwise
the attempt waits for `connections.finish`. Every callback returns to the approval page. No route here issues or reads a
company or staff session; the company's other resource routes became plug actions (`owner_operations.py`).
"""
import secrets
from uuid import UUID, uuid4
import html
import re
from fastapi import APIRouter,Request
from fastapi.responses import JSONResponse,RedirectResponse,HTMLResponse,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator
from psycopg.types.json import Jsonb
from .company_control import ASSETS,PRIVATE_HEADERS
from .service_control import ControlError
from .configuration import origin,label
from .google_oauth import Attempt,GoogleFailure,resource_roles
from .receipt_view import timestamp

CORRELATION='__Host-appointment-resource-consent'
CALLBACK='/api/company/resources/callback'
APPROVAL_PAGE='/company/google-repair'


class Start(BaseModel):
    model_config=ConfigDict(extra='forbid')
    resource:str=Field(min_length=1,max_length=89)
    @field_validator('resource')
    @classmethod
    def declared_resource(cls, value):
        if value not in resource_roles():raise ValueError('Resource is not declared.')
        return value


class OwnerAccess(BaseModel):
    """What the approval page posts from a link's fragment: `#link=` (repair) or `#connect=` (connect)."""
    model_config=ConfigDict(extra='forbid')
    operation_id:UUID
    secret:str=Field(pattern=r'^[a-f0-9]{64}$',repr=False)


def router(studio,company_settings,company_database,limit,wake=None,plug=None):
    """`studio` the Google services (`StudioServices`), `company_database` the company login's database, `limit` the
    request limiter, `wake` the worker ring, `plug` the plug's wiring (`plug_routes.PlugWiring`; without it an answered
    attempt waits for `connections.finish`)."""
    routes=APIRouter();resources=getattr(studio,'resources',None)

    def configured():
        if resources is None or company_settings is None or company_database is None:
            raise ControlError('google_resource_setup_required',503)

    def call(sql,values=()):
        return company_database.call(sql,values)

    def digest(purpose,value):
        if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{43}',value):raise ControlError('google_consent_unavailable',401)
        return resources.cipher.ring.digest('google-consent:'+purpose,value.encode())

    @routes.get(APPROVAL_PAGE)
    def owner_page():
        return HTMLResponse((ASSETS/'google-repair.html').read_text().replace('CLIENT_NAME',html.escape(label())),headers=PRIVATE_HEADERS)

    @routes.get('/api/company/google-repair.js')
    def owner_script():
        return Response((ASSETS/'google-repair.js').read_bytes(),media_type='text/javascript',headers=PRIVATE_HEADERS)

    def begin(request,body,kind):
        """Starts Google's consent for an unused, unexpired link whose issuing session is still alive and fresh."""
        configured()
        if request.headers.getlist('origin')!=[origin()] or request.headers.get('content-type','').split(';')[0]!='application/json':
            raise ControlError('company_request_rejected',403)
        limit(request,'studio')
        access=resources.cipher.ring.digest('google-consent:'+kind+'-access',body.secret.encode())
        context=call('SELECT appointment_system.'+kind+'_resource_link_context(%s,%s)',(body.operation_id,access))
        if context is None:raise ControlError('google_consent_unavailable',401)
        provider=resources.provider(context['resource'],client_id=context['client_id'])
        attempt=Attempt.new(resource_roles()[context['resource']]);identifier=uuid4();browser=secrets.token_urlsafe(32)
        encrypted=resources.cipher.seal_attempt(identifier,context['resource'],context['client_id'],attempt)
        saved=call('SELECT appointment_system.start_'+kind+'_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)',
          (body.operation_id,access,identifier,digest('state',attempt.state),digest('browser',browser),encrypted,uuid4(),context['client_id']))
        if saved is None:raise ControlError('google_consent_unavailable',401)
        response=JSONResponse({'authorization_url':provider.authorization_url(attempt)},headers=PRIVATE_HEADERS)
        response.set_cookie(CORRELATION,browser,max_age=600,secure=True,httponly=True,samesite='lax',path='/')
        return response

    @routes.post('/api/company/resources/owner-start')
    def owner_start(body:OwnerAccess,request:Request):
        return begin(request,body,'owner')

    @routes.post('/api/company/resources/connect-start')
    def connect_start(body:OwnerAccess,request:Request):
        return begin(request,body,'connect')

    def install_at_once(attempt_id):
        """The permission installed with the issuing lease's own session, or False when that lease has ended, lost its
        freshness or its ring changed (the attempt then waits for `connections.finish`)."""
        if plug is None:return False
        from .owner_operations import finish_for
        from .plug_leases import lease_secrets_for
        from .plug_token import PlugRefused
        try:
            lease=call('SELECT appointment_system.plug_attempt_lease(%s)',(attempt_id,))
            if not isinstance(lease,dict):return False
            session,csrf=lease_secrets_for(plug,lease)
            result=finish_for(company_database,session,csrf,UUID(attempt_id),wake)
        except (ControlError,PlugRefused):
            return False
        return isinstance(result,dict) and result.get('code')=='saved'

    @routes.get(CALLBACK)
    def callback(request:Request):
        configured();q=request.query_params
        if (len(request.scope.get('query_string',b''))>8192 or set(q)-{'state','code','error','error_description','error_uri','scope','authuser','prompt','iss'}
            or any(len(q.getlist(k))>1 for k in q) or 'code' in q and 'error' in q or len(q.get('code',''))>4096):
            raise ControlError('google_consent_unavailable',401)
        state=q.get('state');state_digest=digest('state',state)
        saved=call('SELECT appointment_system.consume_resource_consent(%s,%s,%s)',
            ('company',state_digest,digest('browser',request.cookies.get(CORRELATION))))
        if saved is None:raise ControlError('google_consent_unavailable',401)
        outcome='failed'
        # An answer after the attempt stopped being current (063 records it as failed) shows the failure words.
        if saved.get('expired') is not True and q.get('code') and not q.get('error'):
            try:
                attempt=resources.cipher.open_attempt(saved,state)
                provider=resources.provider(saved['resource'],client_id=saved['client_id'],callback=request.url.path)
                access=provider.exchange(attempt,q['code'],now=timestamp(saved['server_now']),previous_subject=saved['previous_subject'])
                grant=access.grant
                encrypted=resources.cipher.seal(saved['grant_id'],saved['client_id'],grant)
                staged=call('SELECT appointment_system.stage_resource_consent(%s,%s,%s,%s,%s,%s,%s,%s)',
                    ('company',saved['id'],state_digest,grant.subject,grant.email,encrypted,Jsonb(sorted(grant.scopes)),grant.refresh_expires_at))
                if staged is True:outcome='installed' if install_at_once(saved['id']) else 'pending'
            except GoogleFailure:pass
        # Every company attempt comes from a link, so every answer returns to the approval page; no session is issued.
        response=RedirectResponse(APPROVAL_PAGE+'#approved='+outcome,303,headers=PRIVATE_HEADERS)
        response.delete_cookie(CORRELATION,secure=True,httponly=True,samesite='lax',path='/')
        return response

    return routes
