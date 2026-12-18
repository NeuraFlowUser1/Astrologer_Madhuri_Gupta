"""Contained Vercel composition. Identity comes only from validated project data.

Import performs no database/provider calls or migrations. Optional provider
failures affect their own operations, not another component's credentials.
"""
import sys
from ipaddress import ip_address
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from dataclasses import replace
from .configuration import business,installation,origin,worker_origin
from .connection import StorageUnavailable
from .errors import Rejected
from .serialization import decode
from .storage import Store,UnavailableStore


def vercel_client_address(request):
    values=request.headers.getlist('x-vercel-forwarded-for')
    try:
        if len(values)!=1 or '%' in values[0]:raise ValueError()
        return str(ip_address(values[0]))
    except (ValueError,TypeError):return None


class CanonicalHost:
    def __init__(self,app):self.app=app;self.host=origin().split('://',1)[1].encode()
    async def __call__(self,scope,receive,send):
        if scope['type']=='http':
            hosts=[v for k,v in scope.get('headers',[]) if k.lower()==b'host']
            if hosts!=[self.host]:
                return await JSONResponse({'code':'website_address_required'},421,
                    headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})(scope,receive,send)
        return await self.app(scope,receive,send)


def optional(factory,*arguments):
    try:return factory(*arguments)
    except (KeyError,ValueError,TypeError,Rejected,StorageUnavailable):return None


def purpose_store(environment,purpose):
    facts=installation()
    name='BOOKING_DATABASE_URL' if purpose=='web' else 'BOOKING_'+purpose.upper()+'_DATABASE_URL'
    try:return Store(environment[name],expected_host=facts['database_targets'][purpose]['host'],purpose=purpose)
    except (KeyError,ValueError,TypeError,Rejected,StorageUnavailable):
        if purpose=='web':raise StorageUnavailable() from None
        return UnavailableStore()

def release_name():
    """This copy's release name from its own manifest (`plug.hello` answers it); '' when unreadable."""
    import json
    from pathlib import Path
    try:
        name=json.loads((Path(__file__).absolute().parents[2]/'release.json').read_text()).get('release')
    except (OSError,ValueError,TypeError,AttributeError,UnicodeError,RecursionError):return ''
    return name if type(name) is str else ''


def ingress_store(environment,web_store):
    facts=installation()
    if 'journal' not in facts['database_targets']:return web_store
    from .provider_ingress import JournalCipher,JournalStore
    from .secret_configuration import ring
    try:
        cipher=JournalCipher(ring(environment,'BOOKING_JOURNAL_KEYS','provider-journal'))
        return JournalStore(environment['BOOKING_JOURNAL_DATABASE_URL'],
            expected_host=facts['database_targets']['journal']['host'],cipher=cipher)
    except (KeyError,ValueError,TypeError,Rejected,StorageUnavailable):return UnavailableStore()


def unavailable_application():
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    @app.api_route('/{path:path}',methods=['GET','POST','PUT','PATCH','DELETE','OPTIONS','HEAD'])
    async def unavailable(path):
        return JSONResponse({'code':'temporarily_unavailable',
            'message':'We cannot complete this request right now. Please try again shortly.'},503,
            headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})
    app.add_middleware(CanonicalHost)
    return app


def create_hosted_application(environment,*,release_digest,development=None):
    from .application import create_application
    from .secret_configuration import booking_settings
    from .studio import StudioServices
    from .contact import ContactSecrets
    from .worker_access import WorkerKey
    from .resend_email import ResendSender
    from .email_events import EmailWebhook
    from .payment_configuration import host_payments
    from .message_mode import message_mode
    from .msg91 import host_msg91
    from .service_control import settings_from_environment as company_configuration,ControlDatabase,ControlError
    from .control_publication import Publisher,settings_from_environment as publication_configuration
    from .projection import ProjectionReader,key
    from .wake import WakePublisher
    from .recovery_contract import RecoveryRuntime
    # The stage reached, for the one log line of a start that falls back (review (b) finding 2).
    stage='release'
    try:
        runtime=RecoveryRuntime(release_digest)
        stage='host'
        facts=installation()
        if (environment.get('VERCEL')!='1' or environment.get('VERCEL_ENV')!='production'
                or facts['environment']!='production'):
            raise ValueError()
        # No optional provider name or account silently selects another project.
        stage='booking keys'
        settings=booking_settings(environment)
        stage='stores'
        # `provider`: the provider login, behind the plug's provider-scope actions only; without its manifest
        # target or host value it is an UnavailableStore and those actions are unavailable.
        stores={purpose:purpose_store(environment,purpose) for purpose in ('web','worker','provider')}
        ingress=ingress_store(environment,stores['web'])
        stage='providers'
        studio=optional(StudioServices.from_environment,environment)
        contact=optional(ContactSecrets.from_environment,environment)
        from .booking_verification import VerificationSecrets
        verification=optional(VerificationSecrets.from_environment,environment)
        sender=optional(ResendSender.from_environment,environment)
        stage='worker keys'
        worker_keys={name:optional(WorkerKey,environment.get('BOOKING_'+name+'_WORKER_KEY'))
                     for name in ('GOOGLE','EMAIL','RECOVERY')}
        usable=[value.value for value in worker_keys.values() if value is not None]
        wake=optional(WakePublisher,worker_origin()+'/wake',environment.get('BOOKING_WAKE_KEY',''))
        if wake is not None:usable.append(wake.key)
        if len(set(usable))!=len(usable):raise ValueError('Independent worker credentials required.')
        protected={material for value in (settings.receipt_key.ring,settings.context_key.ring,settings.risk_key)
                   for _,material in value.keys}
        if any(key(value) in protected for value in usable):raise ValueError('Independent worker credentials required.')
        # Version 1's two values exactly as before, plus each provider's own value and the declared
        # payment mode; a bad value closes only its own provider, never the application. The build
        # (development or sealed) comes from this copy's own verified manifest unless a caller says.
        stage='payments'
        payments=host_payments(environment,development=development)
        accounts,webhook=payments.accounts,payments.webhook
        # Messages (plan §4.3-§4.5): MSG91's value closes only WhatsApp and SMS when it is missing or
        # bad; the message mode is judged like the payment mode, from this copy's own build. Every
        # format 3 email follows the same mode through the sender's one check.
        stage='messages'
        mode=message_mode(environment,development=development)
        connector,message_webhook,msg91_evidence=host_msg91(environment)
        from .phone_code import MessageValues,PhoneCodeSecrets
        from .turnstile import Turnstile
        phone_code_keys=optional(PhoneCodeSecrets.from_environment,environment)
        # Chunk 04 B3 (request K-3): the private link's key ring (`BOOKING_BOOKING_LINK_KEYS`), optional like the code's,
        # and only beside the booking's rings and the code's with no key shared (security review 04 N2).
        from .booking_link import keys_from_environment as link_keys_from_environment
        booking_link_keys=optional(link_keys_from_environment,environment,settings,phone_code_keys)
        message_values=optional(MessageValues.from_environment,environment)
        turnstile=Turnstile.from_environment(environment)
        if sender is not None:
            # Every email follows the mode (review (a) A5): every installation 2.0 serves is format 3 (chunk 03,
            # plan section 8.1), the 1.x emails of a moved website's old bookings included.
            sender=replace(sender,mode=mode,every_email=True)
        def mail_events():
            from .email_configuration import webhook
            return webhook(environment['BOOKING_EMAIL_WEBHOOK_KEYS'],sender.declared if sender else None)
        email_webhook=optional(mail_events)
        stage='company'
        company=company_configuration(environment=environment)
        company_database=ControlDatabase(company) if company is not None else None
        publication=publication_configuration(environment)
        publisher=Publisher(stores['worker'],publication) if publication is not None else None
        try:reader=ProjectionReader(key(environment['BOOKING_CONTROL_READ_KEY']),worker_origin())
        except (KeyError,ControlError):reader=None
        # The plug (build map R2): its wiring when its three hosting values are there and usable, otherwise None
        # and every `/api/plug/*` address answers as an unknown one (contract §4 step 1, §21).
        stage='plug'
        from . import plug_config
        from .plug_routes import wiring_from_environment
        # Chunk 04 C3 (request G-2): the room's channel steps use this copy's own message mode, as the lanes above do.
        plug=wiring_from_environment(environment,company_settings=company,company=company_database,development=development,
            portal_store=stores['provider'],studio=studio,publisher=publisher,wake=wake,release=release_name())
        stage='application'
        app=create_application(stores['web'],settings,verified_client_address=vercel_client_address,
            worker_store=stores['worker'],
            studio_services=studio,worker_key=worker_keys['GOOGLE'],email_webhook=email_webhook,
            email_worker_key=worker_keys['EMAIL'],email_sender=sender,recovery_worker_key=worker_keys['RECOVERY'],
            wake_publisher=wake,payment_accounts=accounts,webhook_account=webhook,contact_secrets=contact,
            contact_delivery_ready=contact is not None and sender is not None and worker_keys['EMAIL'] is not None,
            company_settings=company,company_database=company_database,control_publisher=publisher,projection_reader=reader,
            booking_verification_keys=verification,recovery_release=runtime,provider_store=ingress,
            payment_mode_rule=payments.mode_rule,message_mode=mode,message_connector=connector,
            message_webhook=message_webhook,message_values_keys=message_values,phone_code_keys=phone_code_keys,
            turnstile=turnstile,plug=plug,booking_link_keys=booking_link_keys)
        from .configuration_evidence import add_configuration_route
        from .site_purge import evidence as site_purge_evidence
        add_configuration_route(app,worker_keys['RECOVERY'],{
            'worker_connection':not isinstance(stores['worker'],UnavailableStore),
            'company_connection':company is not None,'studio':studio is not None,
            'google_resources':studio is not None and studio.resources is not None,
            'contact_protection':contact is not None,'email_sender':sender is not None,
            'email_webhook':email_webhook is not None and not isinstance(ingress,UnavailableStore),'payment_accounts':accounts is not None,
            'payment_webhook':webhook is not None and not isinstance(ingress,UnavailableStore),'projection_reader':reader is not None,
            'recovery_contract':True,'wake_publisher':wake is not None},runtime.release_digest,payments=payments.evidence,
            plug=plug_config.evidence(plug.config if plug is not None else None),
            messages={'msg91':msg91_evidence,'message_mode':mode.evidence(),
                      'phone_code':{'keys':phone_code_keys is not None,'message_values':message_values is not None,
                                    'link_keys':booking_link_keys is not None,
                                    'turnstile':turnstile.evidence() if turnstile is not None else
                                    {'configured':False,'test_secret':False,'usable':False}}},
            # The first installation's session 2.3: whether the page-clearing call is declared and on (every
            # installation 2.0 serves is format 3). `development_hosting` stays in the evidence's shape and is always
            # false: D-116's relaxation, which once hosted a development build, was removed in 2.0.0-rc.2 (RD-72).
            development_hosting=False,site_purge=site_purge_evidence())
        app.add_middleware(CanonicalHost)
        return app
    except (KeyError,ValueError,TypeError,Rejected,ControlError,StorageUnavailable) as error:
        # One line in the host's log: the stage and the kind of failure, never its message or any value.
        print('appointment-system: the booking application is unavailable ('+stage+'): '+type(error).__name__,
              file=sys.stderr)
        return unavailable_application()
