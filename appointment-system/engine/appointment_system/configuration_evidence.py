"""Private composition evidence, without secret values or provider calls."""
from copy import deepcopy
from fastapi import Request
from fastapi.responses import JSONResponse
from .configuration import project_id
from .worker_access import WakeRequest

COMPONENTS=frozenset(('worker_connection','company_connection','studio',
    'google_resources','contact_protection','email_sender','email_webhook','payment_accounts',
    'payment_webhook','projection_reader','recovery_contract','wake_publisher'))

PAYMENTS=frozenset(('provider_accounts','provider_accounts_refused','payment_mode'))
REFUSALS=frozenset(('invalid','shared_with_another_provider','shared_with_version_1','too_many_provider_values'))
MODE_FIELDS=frozenset(('declared','build','accepted','reason'))
MESSAGES=frozenset(('msg91','message_mode','phone_code'))
# Chunk 04 (B3, request K-4): `link_keys`, whether the private link's ring (`BOOKING_BOOKING_LINK_KEYS`) is set.
PHONE_CODE_FIELDS=frozenset(('keys','message_values','link_keys','turnstile'))
TURNSTILE_FIELDS=frozenset(('configured','test_secret','usable'))
MSG91_FIELDS=frozenset(('parsed','declared','channels'))
MESSAGE_MODE_FIELDS=frozenset(('declared','build','accepted','reason','practice_recipients','practice_recipients_declared'))
SITE_PURGE_FIELDS=frozenset(('declared','usable'))
PLUG_FIELDS=frozenset(('configured','keys'))


def _payments(value):
    """Settings format 3's host side: provider ids and fixed codes only, never a key, merchant or secret."""
    if value is None:return None
    if type(value) is not dict or set(value)!=PAYMENTS:raise ValueError('Configuration evidence invalid.')
    ids,refused,mode=value['provider_accounts'],value['provider_accounts_refused'],value['payment_mode']
    if (type(ids) is not list or any(type(i) is not str for i in ids)
            or type(refused) is not list or any(type(r) is not dict or set(r)!={'provider_id','reason'}
                or r['reason'] not in REFUSALS or (r['provider_id'] is not None and type(r['provider_id']) is not str)
                for r in refused)
            or type(mode) is not dict or set(mode)!=MODE_FIELDS or mode['declared'] not in (None,'test','live','invalid')
            or mode['build'] not in ('development','sealed') or type(mode['accepted']) is not list
            or any(m not in ('test','live') for m in mode['accepted']) or type(mode['reason']) is not str):
        raise ValueError('Configuration evidence invalid.')
    return {'provider_accounts':list(ids),'provider_accounts_refused':[dict(r) for r in refused],
            'payment_mode':dict(mode,accepted=list(mode['accepted']))}


def _messages(value):
    """Messages' host side (plan §4.3, §4.5, §4.13-§4.14): whether MSG91's value parsed, which channels
    it declares, the message mode with how many practice recipients it lists, and whether the phone
    code's keys, the private link's ring (chunk 04, K-4) and the Turnstile secret are set; never a key,
    number or address. Whether the phone code acts is the database's (chunk 04 C1: the switch, the SMS
    connection, the code template registered in every language; the room's `messages.state` and
    `site.state` say it), never a host value or a send's result."""
    if value is None:return None
    if type(value) is not dict or set(value)!=MESSAGES:raise ValueError('Configuration evidence invalid.')
    msg91,mode,code=value['msg91'],value['message_mode'],value['phone_code']
    counts=mode.get('practice_recipients') if type(mode) is dict else None
    if (type(msg91) is not dict or set(msg91)!=MSG91_FIELDS or type(msg91['parsed']) is not bool
            or type(msg91['declared']) is not bool or type(msg91['channels']) is not list
            or any(c not in ('whatsapp','sms') for c in msg91['channels']) or len(set(msg91['channels']))!=len(msg91['channels'])
            or (msg91['channels'] and not msg91['parsed'])
            or type(mode) is not dict or set(mode)!=MESSAGE_MODE_FIELDS
            or mode['declared'] not in (None,'practice','live','invalid') or mode['build'] not in ('development','sealed')
            or mode['accepted'] not in (None,'practice','live') or type(mode['reason']) is not str
            or type(mode['practice_recipients_declared']) is not bool
            or not (counts is None or (type(counts) is dict and set(counts)=={'phones','emails'}
                    and all(type(n) is int and 1<=n<=10 for n in counts.values())))
            or type(code) is not dict or set(code)!=PHONE_CODE_FIELDS
            or type(code['keys']) is not bool or type(code['message_values']) is not bool
            or type(code['link_keys']) is not bool
            or type(code['turnstile']) is not dict or set(code['turnstile'])!=TURNSTILE_FIELDS
            or any(type(v) is not bool for v in code['turnstile'].values())):
        raise ValueError('Configuration evidence invalid.')
    return {'msg91':dict(msg91,channels=sorted(msg91['channels'])),
            'message_mode':dict(mode,practice_recipients=dict(counts) if counts is not None else None),
            'phone_code':dict(code,turnstile=dict(code['turnstile']))}


def _hosting(development_hosting,site_purge):
    """Format 3's hosting side (the first installation's session 2.3): `development_hosting` (always false since
    2.0.0-rc.2, which removed D-116's relaxation, RD-72; kept so the evidence keeps its shape), and whether the
    page-clearing call's two values are declared and the call is on; never a value."""
    if development_hosting is None and site_purge is None:return None
    if (type(development_hosting) is not bool or type(site_purge) is not dict or set(site_purge)!=SITE_PURGE_FIELDS
            or any(type(v) is not bool for v in site_purge.values()) or (site_purge['usable'] and not site_purge['declared'])):
        raise ValueError('Configuration evidence invalid.')
    return {'development_hosting':development_hosting,'site_purge':dict(site_purge)}


def _plug(value):
    """The plug (contract §21): whether it is configured and usable, and how many room keys it holds; never a value."""
    if value is None:return None
    if (type(value) is not dict or set(value)!=PLUG_FIELDS or type(value['configured']) is not bool
            or type(value['keys']) is not int or type(value['keys']) is bool or not 0<=value['keys']<=2
            or value['configured']!=(value['keys']>0)):
        raise ValueError('Configuration evidence invalid.')
    return dict(value)


def add_configuration_route(app,key,evidence,release_digest,*,payments=None,messages=None,
                            development_hosting=None,site_purge=None,plug=None):
    if (type(evidence) is not dict or set(evidence)!=COMPONENTS
        or any(type(value) is not bool for value in evidence.values())):
        raise ValueError('Configuration evidence invalid.')
    fixed=dict(evidence)
    payment_side=_payments(payments)
    message_side=_messages(messages)
    hosting_side=_hosting(development_hosting,site_purge)
    plug_side=_plug(plug)
    @app.post('/api/internal/recovery/configuration',include_in_schema=False)
    def configuration(request:Request,body:WakeRequest):
        if key is None:return JSONResponse({'code':'worker_unavailable'},503)
        if not key.accepts(request.headers):return JSONResponse({'code':'unauthorized'},401)
        answer={'application':project_id(),'version':1,'release_digest':release_digest,
                'provider_acceptance':'not_checked','configured':dict(fixed)}
        if payment_side is not None:
            # Which providers' own values parsed and which mode the installation accepts (C3).
            answer['payments']=deepcopy(payment_side)
        if message_side is not None:
            # Whether MSG91's value parsed, its channels, and the message mode (C16).
            answer['messages']=deepcopy(message_side)
        if plug_side is not None:
            # Every format: whether the plug is configured and how many room keys it holds (contract §21).
            answer['plug']=dict(plug_side)
        if hosting_side is not None:
            # `development_hosting` is always false since 2.0.0-rc.2 (no release hosts a development build).
            answer.update(deepcopy(hosting_side))
        return answer
