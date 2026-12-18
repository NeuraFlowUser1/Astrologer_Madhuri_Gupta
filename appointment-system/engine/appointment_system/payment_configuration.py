"""Installation-bound payment writers and retained historical readers; no requests.

Version 1 (`BOOKING_RAZORPAY_ACCOUNTS`, `BOOKING_RAZORPAY_WEBHOOK_KEYS`) is parsed exactly as before.
Settings format 3 adds one protected value per provider (`BOOKING_RAZORPAY_PROVIDER_<ID>`), one for the website's
own account (`BOOKING_RAZORPAY_WEBSITE`, chunk 04 A3: the account several people of the website may share, named `*`)
and the installation's declared payment mode (`BOOKING_PAYMENT_MODE`); `host_payments` builds one account set
and one webhook registry from every kind. A bad provider value closes only that provider (the website's value, only
the people it serves).
"""
import json
import re
from pathlib import Path
from typing import NamedTuple
from dataclasses import dataclass
from types import MappingProxyType
from .configuration import installation
from .serialization import decode,object_fields,text
from .razorpay import Credentials,Razorpay,RazorpayFailure,merchant_identity
from .payment_accounts import Accounts
from .webhook import WebhookAccount,WebhookRegistry

IDENTIFIER=re.compile(r'[A-Za-z0-9_-]{1,80}\Z')

def scoped(value,fields):
    if type(value) is not str or not 0<len(value.encode('utf8'))<=65536:
        raise ValueError('Payment configuration is missing or oversized.')
    config=object_fields(decode(value),fields)
    facts=installation()
    if (type(config['version']) is not int or config['version']!=1
        or config['installation_id']!=facts['installation_id']
        or config['environment']!=facts['environment'] or config['provider']!='razorpay'):
        raise ValueError('Payment configuration belongs to a different installation.')
    return config

def identifier(value,maximum=80):
    if type(value) is not str or not IDENTIFIER.fullmatch(value) or len(value)>maximum:
        raise ValueError('Invalid payment credential identifier.')
    return value

def payment_accounts(value):
    config=scoped(value,{'version','installation_id','environment','provider','active_account_version','accounts'})
    if type(config['accounts']) is not list or not 1<=len(config['accounts'])<=8:
        raise ValueError('Invalid number of retained payment accounts.')
    adapters=[];versions={};key_ids=set();active=[]
    for record in config['accounts']:
        object_fields(record,{'account_version','merchant_id','mode','key_id','key_secret','state'})
        version=identifier(record['account_version']);merchant=merchant_identity(record['merchant_id'])
        if type(record['key_id']) is not str:raise ValueError('Invalid payment key identity.')
        text(record['key_secret'],16,8192)
        if (merchant is None or record['merchant_id']!=merchant or record['mode'] not in ('test','live')
            or record['state'] not in ('active','retired') or version in versions or record['key_id'] in key_ids
            or any(ord(char)<33 or ord(char)>126 for char in record['key_secret'])):
            raise ValueError('Invalid or repeated payment account identity.')
        adapter=Razorpay(Credentials(merchant,record['mode'],version,record['key_id'],record['key_secret']))
        adapter.creation_allowed=record['state']=='active'
        versions[version]=adapter;key_ids.add(record['key_id']);adapters.append(adapter)
        if adapter.creation_allowed:active.append(version)
    selected=identifier(config['active_account_version'])
    if active!=[selected] or selected not in versions:
        raise ValueError('Exactly one payment account must have create authority.')
    writer=versions[selected].credentials
    if installation()['environment']=='production' and writer.mode!='live':
        raise ValueError('Production requires a live payment account.')
    accounts=Accounts(adapters,current_versions={(writer.merchant_id,writer.mode):selected})
    accounts.versions=MappingProxyType(versions)
    return accounts

def payment_webhook(value,accounts):
    config=scoped(value,{'version','installation_id','environment','provider','purpose','key_map'})
    if config['purpose']!='razorpay-webhook' or accounts is None or type(config['key_map']) is not dict:
        raise ValueError('Payment webhook configuration is invalid.')
    if not 1<=len(config['key_map'])<=8:
        raise ValueError('Invalid number of webhook identities.')
    retained=[];key_ids=set();secrets=set()
    for version,record in config['key_map'].items():
        identifier(version);object_fields(record,{'merchant_id','keys'})
        adapter=accounts.versions.get(version)
        if (adapter is None or record['merchant_id']!=adapter.credentials.merchant_id
            or type(record['keys']) is not list or not 1<=len(record['keys'])<=2):
            raise ValueError('Webhook account does not match its retained payment account.')
        keys=[]
        for key in record['keys']:
            object_fields(key,{'key_id','secret'});key_id=identifier(key['key_id'],64);text(key['secret'],16,8192)
            if key_id in key_ids or key['secret'] in secrets or any(ord(c)<33 or ord(c)>126 for c in key['secret']):
                raise ValueError('Webhook keys must have distinct bounded identities and secrets.')
            keys.append(key['secret']);key_ids.add(key_id);secrets.add(key['secret'])
        retained.append(WebhookAccount(record['merchant_id'],adapter.credentials.mode,tuple(keys)))
    return WebhookRegistry(tuple(retained))


# --- Settings format 3: each provider's own value and the installation's declared payment mode ---

PROVIDER_PREFIX='BOOKING_RAZORPAY_PROVIDER_'
# Chunk 04 (A3, RD-90): the website's own account, held by `*` (the database's `holder`), in a value of the provider
# values' shape without `provider_id`.
WEBSITE_VALUE='BOOKING_RAZORPAY_WEBSITE'
WEBSITE='*'
MODE_VALUE='BOOKING_PAYMENT_MODE'
PROVIDER_ID=re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
VALUE_SUFFIX=re.compile(r'[A-Z0-9][A-Z0-9_]{0,79}\Z')
MAX_PROVIDER_VALUES=50
MAX_PROVIDER_RECORDS=4
PROVIDER_FIELDS={'version','installation_id','environment','provider','provider_id','accounts','webhooks'}
WEBSITE_FIELDS=PROVIDER_FIELDS-{'provider_id'}
RECORD_FIELDS={'account_version','merchant_id','mode','key_id','key_secret','state'}
HOOK_FIELDS={'merchant_id','mode','secrets'}
PARSE_FAILURES=(RazorpayFailure,ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError)


def provider_value_name(provider_id):
    """BOOKING_RAZORPAY_PROVIDER_ + her provider id upper-cased, hyphens as underscores."""
    if type(provider_id) is not str or not PROVIDER_ID.fullmatch(provider_id):
        raise ValueError('Invalid provider identity.')
    return PROVIDER_PREFIX+provider_id.upper().replace('-','_')


def value_name(holder):
    """The host value of an account's holder: the website's (`*`) or a provider's."""
    return WEBSITE_VALUE if holder==WEBSITE else provider_value_name(holder)


def _named_provider(name):
    if name==WEBSITE_VALUE:return WEBSITE
    suffix=name[len(PROVIDER_PREFIX):]
    if not VALUE_SUFFIX.fullmatch(suffix):return None
    candidate=suffix.lower().replace('_','-')
    return candidate if PROVIDER_ID.fullmatch(candidate) else None


def development_build(root=None):
    """True unless this contained copy's own manifest names a sealed release.

    The runtime binds its copy through `runtime.contained_release()` or `runtime.hosted_release()`, whose strict
    `verify()` refuses a development build (`2.0.0-dev.N`, `tools/install/package.py`); the manifest it verified sits
    at the copy's root. Anything unreadable counts as a development build, which accepts practice keys only.
    """
    path=(Path(__file__).absolute().parents[2] if root is None else Path(root))/'release.json'
    try:
        from tools.install.package import DEVELOPMENT,SEALED
        if path.is_symlink() or not path.is_file() or path.stat().st_size>1024*1024:return True
        name=json.loads(path.read_text()).get('release')
    except (ImportError,OSError,ValueError,TypeError,AttributeError,UnicodeError,RecursionError):
        return True
    return not (type(name) is str and re.fullmatch(SEALED,name) is not None and re.fullmatch(DEVELOPMENT,name) is None)


@dataclass(frozen=True)
class ModeRule:
    """C3: practice (`test`) and real (`live`) keys never mix in one installation.

    A development build and a test or development installation accept `test` only (the declared value
    may be missing or `test`); a sealed release in production accepts only the declared mode, and
    nothing while it is missing. `live` where it is not allowed, or a malformed value, accepts nothing.
    """
    environment: str
    development: bool
    declared: str | None

    @property
    def accepted(self):
        if self.declared not in (None,'test','live') or self.environment not in ('production','test','development'):
            return frozenset()
        if self.development or self.environment!='production':
            return frozenset(('test',)) if self.declared in (None,'test') else frozenset()
        return frozenset((self.declared,)) if self.declared is not None else frozenset()

    def allows(self,mode):
        return mode in self.accepted

    @property
    def reason(self):
        if self.declared not in (None,'test','live'):return 'payment_mode_invalid'
        if self.development:
            return 'live_refused_on_development_build' if self.declared=='live' else 'development_build_test_only'
        if self.environment!='production':
            return 'live_refused_outside_production' if self.declared=='live' else 'installation_test_only'
        return 'payment_mode_missing' if self.declared is None else 'payment_mode_declared'


def mode_rule(environment,*,development):
    value=environment.get(MODE_VALUE)
    declared=None if value is None else value if value in ('test','live') else 'invalid'
    return ModeRule(installation()['environment'],development is not False,declared)


class ProviderValue:
    """One provider's parsed value. Holds adapters and secrets; shows only her provider id."""
    __slots__=('provider_id','adapters','states','webhooks','merchants','key_ids','secrets')

    def __init__(self,provider_id,adapters,states,webhooks,merchants,key_ids,secrets):
        self.provider_id,self.adapters,self.states,self.webhooks=provider_id,tuple(adapters),dict(states),tuple(webhooks)
        self.merchants,self.key_ids,self.secrets=frozenset(merchants),frozenset(key_ids),frozenset(secrets)

    def __repr__(self):
        return 'ProviderValue(%r)'%self.provider_id


def provider_value(name,value,rule):
    """Parse BOOKING_RAZORPAY_PROVIDER_<ID>, or BOOKING_RAZORPAY_WEBSITE (the website's account, chunk 04 A3: the same
    shape without `provider_id`, held by `*`); any fault refuses this value only (raises)."""
    if type(value) is not str or not 0<len(value.encode('utf8'))<=65536:
        raise ValueError('Provider payment value is missing or oversized.')
    website=name==WEBSITE_VALUE
    config=object_fields(decode(value),WEBSITE_FIELDS if website else PROVIDER_FIELDS)
    facts=installation()
    if (type(config['version']) is not int or config['version']!=2
        or config['installation_id']!=facts['installation_id']
        or config['environment']!=facts['environment'] or config['provider']!='razorpay'
        or (not website and provider_value_name(config['provider_id'])!=name)):
        raise ValueError('Provider payment value belongs to a different installation or provider.')
    records=config['accounts']
    if type(records) is not list or not 1<=len(records)<=MAX_PROVIDER_RECORDS:
        raise ValueError('Invalid number of provider payment accounts.')
    adapters=[];states={};key_ids=set();identities=set();active=[]
    for record in records:
        object_fields(record,RECORD_FIELDS)
        version=identifier(record['account_version']);merchant=merchant_identity(record['merchant_id'])
        identifier(record['key_id']);text(record['key_secret'],16,8192)
        if (merchant is None or record['merchant_id']!=merchant or record['mode'] not in ('test','live')
            or record['state'] not in ('active','retired') or version in states or record['key_id'] in key_ids
            or (merchant,record['mode']) in identities
            or any(ord(char)<33 or ord(char)>126 for char in record['key_secret'])):
            raise ValueError('Invalid or repeated payment account identity.')
        adapter=Razorpay(Credentials(merchant,record['mode'],version,record['key_id'],record['key_secret']))
        # Creation needs her active record AND a mode the installation accepts; reads need neither.
        adapter.creation_allowed=record['state']=='active' and rule.allows(record['mode'])
        adapters.append(adapter);states[version]=record['state'];key_ids.add(record['key_id'])
        identities.add((merchant,record['mode']))
        if record['state']=='active':active.append(merchant)
    if len(active)>1:
        raise ValueError('At most one payment account is active.')
    if active and any(states[a.credentials.version]=='retired' and a.credentials.merchant_id==active[0] for a in adapters):
        raise ValueError('A retired account is kept only for another merchant.')
    hooks=config['webhooks']
    if type(hooks) is not list or len(hooks)!=len(identities):
        raise ValueError('One webhook entry is required for each merchant and mode.')
    webhooks=[];seen=set();secrets=set()
    for entry in hooks:
        object_fields(entry,HOOK_FIELDS)
        identity=(entry['merchant_id'],entry['mode'])
        if (identity not in identities or identity in seen or type(entry['secrets']) is not list
                or not 1<=len(entry['secrets'])<=2):
            raise ValueError('Webhook entry does not match her payment accounts.')
        for secret in entry['secrets']:
            text(secret,16,8192)
            if secret in secrets or any(ord(c)<33 or ord(c)>126 for c in secret):
                raise ValueError('Webhook secrets must be distinct and bounded.')
            secrets.add(secret)
        seen.add(identity)
        webhooks.append(WebhookAccount(entry['merchant_id'],entry['mode'],tuple(entry['secrets'])))
    return ProviderValue(WEBSITE if website else config['provider_id'],adapters,states,webhooks,{m for m,_ in identities},key_ids,secrets)


class HostPayments(NamedTuple):
    accounts: object
    webhook: object
    mode_rule: ModeRule
    evidence: dict


def host_payments(environment,*,development=None):
    """The one payment side of a host: what `hosting.py` and `tools.payments` both build. Never raises.

    `accounts` holds the version 1 records (when that value parses) and every provider value that
    parses; it is None only when neither kind does. Conflicts refuse every value involved; a merchant,
    key id or webhook secret also in version 1 refuses the provider value (version 1 stays as it is).
    """
    from .errors import Rejected
    failures=PARSE_FAILURES+(Rejected,)
    rule=mode_rule(environment,development=development_build() if development is None else development)
    try:legacy=payment_accounts(environment.get('BOOKING_RAZORPAY_ACCOUNTS',''))
    except failures:legacy=None
    try:legacy_webhook=payment_webhook(environment.get('BOOKING_RAZORPAY_WEBHOOK_KEYS',''),legacy)
    except failures:legacy_webhook=None
    names=sorted(name for name in environment if type(name) is str and name.startswith(PROVIDER_PREFIX))
    refused={};parsed=[]
    if len(names)>MAX_PROVIDER_VALUES:
        refused={name:'too_many_provider_values' for name in names}
        names=[]
    # The website's own account (chunk 04 A3) is parsed beside the providers' values, under the same rules.
    for name in names+([WEBSITE_VALUE] if WEBSITE_VALUE in environment else []):
        try:parsed.append(provider_value(name,environment[name],rule))
        except failures:refused[name]='invalid'
    owners={}
    for value in parsed:
        for item in ({('merchant',m) for m in value.merchants}|{('key',k) for k in value.key_ids}
                     |{('secret',s) for s in value.secrets}):
            owners.setdefault(item,set()).add(value.provider_id)
    shared={p for holders in owners.values() if len(holders)>1 for p in holders}
    legacy_items=set()
    if legacy is not None:
        legacy_items={('merchant',merchant_identity(a.credentials.merchant_id)) for a in legacy.adapters()}
        legacy_items|={('key',a.credentials.key_id) for a in legacy.adapters()}
        if legacy_webhook is not None:
            legacy_items|={('secret',s) for h in legacy_webhook.accounts for s in h.signing_secrets}
    accepted=[]
    for value in parsed:
        items={('merchant',m) for m in value.merchants}|{('key',k) for k in value.key_ids}|{('secret',s) for s in value.secrets}
        if value.provider_id in shared:refused[value_name(value.provider_id)]='shared_with_another_provider'
        elif items&legacy_items:refused[value_name(value.provider_id)]='shared_with_version_1'
        else:accepted.append(value)
    accounts=legacy;webhook=legacy_webhook
    if accepted:
        try:
            adapters=list(legacy.adapters()) if legacy is not None else []
            current=dict(legacy._current) if legacy is not None else {}
            providers={};states={}
            for value in accepted:
                for adapter in value.adapters:
                    c=adapter.credentials
                    adapters.append(adapter);current[(c.merchant_id,c.mode)]=c.version
                    providers[c.merchant_id]=value.provider_id;states[(c.merchant_id,c.mode,c.version)]=value.states[c.version]
            combined=Accounts(adapters,current_versions=current,providers=providers,states=states)
            combined.versions=legacy.versions if legacy is not None else MappingProxyType({})
            hooks=(legacy_webhook.accounts if legacy_webhook is not None else ())+tuple(h for v in accepted for h in v.webhooks)
            accounts,webhook=combined,WebhookRegistry(hooks)
        except failures:
            # Cannot happen after the checks above; if it did, no provider value is trusted.
            for value in accepted:refused[value_name(value.provider_id)]='invalid'
            accepted=[]
    evidence={'provider_accounts':sorted(v.provider_id for v in accepted),
              'provider_accounts_refused':sorted(({'provider_id':_named_provider(name),'reason':reason}
                  for name,reason in refused.items()),key=lambda r:(r['provider_id'] or '',r['reason'])),
              'payment_mode':{'declared':rule.declared,'build':'development' if rule.development else 'sealed',
                              'accepted':sorted(rule.accepted),'reason':rule.reason}}
    return HostPayments(accounts,webhook,rule,evidence)
