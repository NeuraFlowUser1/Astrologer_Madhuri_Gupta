"""Each provider's own Razorpay account: the account check, the payment lane's provider part and the team's steps.

The host values hold her keys; the database records which account is hers and judges her readiness
(plan C1, C2). Nothing here holds, prints or stores a key: answers carry ids, the key id's last four
characters and outcomes only. A Razorpay outage never marks an account (C8); the re-check of a marked
account and the team's "check again" share `check_account` (C18).

The team's steps (`ProviderPayments`) run over a database-owner connection inside the deployed app
or, for local work and emergencies, from `python -m tools.payments`. The real control room session
wraps them for the company area (C9).

Chunk 04 (A3, RD-90): the website's own account, which several people of one website may share, is held by `*`
everywhere a provider id names an account here (its host value is `BOOKING_RAZORPAY_WEBSITE`, the database's row has
no provider and `holder` '*'); each step, the re-check and the payment lane's scan treat it as one more holder.

Session 07 (plan chunk 07 §6.1, runbook §9 step 0): the move to real money refuses while practice payment work is open.
`ready_for_live` (the team's step before the one-restart switch) and `connect` of a `live` record (the step that makes a
real account the one in use) both read the open practice work and refuse, naming it, until none is left. Her practice and
real keys are one Razorpay account, so once her real record replaces her practice one nothing can read a practice
payment any more. The website itself never checks this: a refusal there could only stop it answering.
"""
import re

from .connection import StorageUnavailable
from .payment_accounts import note_refused,requesting_credentials
from .razorpay import RazorpayFailure,merchant_identity

PROVIDER=re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
WEBSITE='*'
VERSION=re.compile(r'[A-Za-z0-9_-]{1,80}\Z')
OUTCOMES=('passed','refused','missing','unavailable')
RECHECKED=('credentials_refused','host_keys_missing')
# Runbook §9 step 0: the practice (test-mode) work that would be left unreadable once the real records replace the
# practice ones, each with its words for one and for several.
PRACTICE_WORK={'payment_orders':('unfinished practice payment','unfinished practice payments'),
               'payment_cases':('open practice payment case','open practice payment cases'),
               'provider_inbox':('unread practice notice from Razorpay','unread practice notices from Razorpay')}
__all__=('OUTCOMES','PRACTICE_WORK','PracticeWorkOpen','ProviderPaymentRefused','ProviderPayments','OwnerConnection',
         'check_account','note_refused','practice_sentence','requesting_credentials','run_provider_check_once',
         'scan_host_keys','usable')


class ProviderPaymentRefused(Exception):
    """A team step that changed nothing; `code` is one fixed word, `message` plain words for the team."""
    MESSAGES={
        'provider_invalid':'That astrologer id is not valid.',
        'provider_unknown':'No astrologer with that id is in the saved settings.',
        'version_invalid':'That key version label is not valid.',
        'merchant_invalid':'That Razorpay account number is not valid.',
        'record_missing':'Her host value here holds no such key. Add it (and redeploy the website), then try again.',
        'record_retired':'That key is marked retired in her host value. Connect her active key.',
        'webhook_missing':'Her host value has no webhook secret for this Razorpay account.',
        'mode_not_allowed':'This installation does not accept keys of that mode.',
        'mode_not_declared':'This installation has no payment mode it accepts yet.',
        'credentials_refused':'Razorpay refused this key. Check the key in her dashboard and her host value.',
        'provider_unavailable':'Razorpay could not be reached. Nothing was changed; try again shortly.',
        'merchant_taken':'This Razorpay account is already connected for another astrologer or for the website.',
        'version_retired':'That key version was connected before and retired. Give the key a new version label.',
        'invalid_account':'These account details were refused.',
        'no_account':'She has no connected Razorpay account.',
        'owner_required':'This step needs the database owner connection.',
        'practice_work_open':'Practice payment work is still open: let the payment lane finish it, or reset the database, before moving to real money.',
        'practice_work_unknown':'The database did not say whether practice payment work is open. Nothing was changed; try again shortly.',
    }
    def __init__(self,code):
        if code not in self.MESSAGES:code='invalid_account'
        super().__init__(code)
        self.code,self.message=code,self.MESSAGES[code]


def practice_sentence(counts):
    """One plain sentence naming the open practice work, for example "… still open (1 unfinished practice payment, 1
    unread practice notice from Razorpay): …"."""
    named=[str(counts[name])+' '+words[counts[name]!=1] for name,words in PRACTICE_WORK.items() if counts[name]]
    return ('Practice payment work is still open ('+', '.join(named)+'): let the payment lane finish it, or reset the '
            'database, before moving to real money.')


class PracticeWorkOpen(ProviderPaymentRefused):
    """The move to real money while practice work is open; `counts` names it, `message` says it in one sentence."""
    def __init__(self,counts):
        super().__init__('practice_work_open')
        self.counts=dict(counts)
        self.message=practice_sentence(self.counts)


def usable(accounts,webhook,provider,merchant,mode,version,*,mode_rule):
    """Her host record may take payments: active, fitting the mode rule, her merchant's webhook secret."""
    if accounts is None or mode_rule is None:
        return False
    from .payment_readiness import usable_record
    return usable_record(accounts,webhook,provider,merchant,mode,version,mode_rule=mode_rule) is True


def _row(row):
    if (not isinstance(row,dict) or any(type(row.get(name)) is not str for name in ('provider_id','merchant_id','mode','credential_version'))
            or row['mode'] not in ('test','live')):
        raise ValueError('provider_payment_row_invalid')
    return row['provider_id'],row['merchant_id'],row['mode'],row['credential_version']


def check_account(accounts,webhook,row,*,mode_rule):
    """One account check with the deployed keys: 'passed', 'refused', 'missing' or 'unavailable'.

    'missing': no usable host record for her (provider, merchant, mode, version). Otherwise one
    bounded authenticated read with that key (`Razorpay.check()`); 401/403 is 'refused', any other
    provider fault 'unavailable' (never a reason to mark).
    """
    provider,merchant,mode,version=_row(row)
    if not usable(accounts,webhook,provider,merchant,mode,version,mode_rule=mode_rule):
        return 'missing'
    # `usable` has just read this same record through `accounts.pinned` (the accounts never change once made).
    adapter=accounts.pinned(merchant,mode,version)
    try:
        # Fail closed: only the check's exact True passes; any other answer from an adapter is never a pass.
        if adapter.check() is not True:
            return 'unavailable'
    except RazorpayFailure as failure:
        return 'refused' if failure.code=='payment_credentials_rejected' else 'unavailable'
    return 'passed'


def scan_host_keys(store,accounts,webhook,*,mode_rule):
    """The payment lane's host_keys_missing scan (C17): runs only on turns that happen anyway.

    Every active account without a problem whose provider has no usable host record is marked
    `host_keys_missing`. Not a unit of work (the turn's `processed` does not count it). With no
    host accounts at all (`accounts is None`) every active account is missing.
    """
    rows=store.active_provider_payment_accounts()
    if not isinstance(rows,list):
        raise ValueError('provider_payment_rows_invalid')
    marked=0
    for row in rows:
        provider,merchant,mode,version=_row(row)
        if row.get('problem') is not None or usable(accounts,webhook,provider,merchant,mode,version,mode_rule=mode_rule):
            continue
        if store.note_provider_payment_problem(provider,merchant,mode,version,'host_keys_missing') is True:
            marked+=1
    return marked


def run_provider_check_once(store,accounts,webhook,*,mode_rule):
    """One claimed re-check of a marked account (C18); `processed` 0 or 1.

    The database leases the due row (`next_check_at` moves on 10 minutes), the check runs with the
    deployed keys, and the finish either clears the mark (her booking opens; the read refreshes) or
    moves the next check on (15 minutes, 1 hour, 6 hours, then daily). `account_mismatch` is never
    claimed here.
    """
    row=store.claim_provider_payment_check()
    if row is None:
        return {'processed':0}
    provider,merchant,mode,version=_row(row)
    if row.get('problem') not in RECHECKED:
        raise ValueError('provider_payment_row_invalid')
    outcome=check_account(accounts,webhook,row,mode_rule=mode_rule)
    saved=store.finish_provider_payment_check(provider,merchant,mode,version,outcome=='passed')
    return {'processed':int(saved is True),'retry':saved is not True or outcome!='passed'}


def _key_last_four(adapter):
    key=requesting_credentials(adapter).key_id
    return key[-4:] if isinstance(key,str) and len(key)>=4 else None


class OwnerConnection:
    """The team's owner-only SQL steps over one psycopg connection, each call its own transaction.

    `transaction` may be replaced by a caller that adds its own owner checks and locks (the local
    command uses the set-up tool's owner guard); refusals `P0422` become `ProviderPaymentRefused`.
    """
    def __init__(self,connection,*,transaction=None):
        self.connection=connection
        self._transaction=transaction

    def transaction(self):
        if self._transaction is not None:
            return self._transaction()
        return self.connection.transaction()

    def _value(self,statement,parameters):
        import psycopg
        try:
            with self.transaction():
                self.connection.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
                if self.connection.execute("SELECT pg_has_role(session_user,'appointment_system_owner','MEMBER')").fetchone()!=(True,):
                    raise ProviderPaymentRefused('owner_required')
                return self.connection.execute(statement,parameters).fetchone()[0]
        except psycopg.Error as error:
            if error.sqlstate=='P0422':
                raise ProviderPaymentRefused((getattr(error.diag,'message_primary',None) or '').strip()) from None
            raise StorageUnavailable('Payment account storage is temporarily unavailable.') from None

    def configure(self,provider,merchant,mode,version):
        return self._value('SELECT appointment_system.configure_provider_payment_account(%s,%s,%s,%s)',(provider,merchant,mode,version))

    def retire(self,provider):
        return self._value('SELECT appointment_system.retire_provider_payment_account(%s)',(provider,))

    def state(self,provider):
        return self._value('SELECT appointment_system.provider_payment_account_state(%s)',(provider,))

    def note_problem(self,provider,merchant,mode,version,problem):
        return self._value('SELECT appointment_system.entry_note_provider_payment_problem(%s,%s,%s,%s,%s)',
                           (provider,merchant,mode,version,problem))

    def finish_check(self,provider,merchant,mode,version,passed):
        return self._value('SELECT appointment_system.entry_finish_provider_payment_check(%s,%s,%s,%s,%s)',
                           (provider,merchant,mode,version,passed))

    def practice_work(self):
        """Runbook §9 step 0's three counts: unresolved test-mode payment orders, unresolved payment cases of a test-mode
        order, and Razorpay notices received in test mode and not yet processed."""
        return self._value(
            "SELECT jsonb_build_object("
            "'payment_orders',(SELECT count(*) FROM appointment_system.payment_orders "
            "WHERE mode='test' AND resolved_at IS NULL),"
            "'payment_cases',(SELECT count(*) FROM appointment_system.payment_cases c WHERE c.resolved_at IS NULL AND "
            "EXISTS(SELECT 1 FROM appointment_system.payment_orders o WHERE o.booking_id=c.booking_id AND o.mode='test')),"
            "'provider_inbox',(SELECT count(*) FROM appointment_system.provider_inbox "
            "WHERE provider='razorpay' AND environment='test' AND processed_at IS NULL))",())


class ProviderPayments:
    """The team's steps (plan §4.7): connect, waiting, check (again) and retire, plus her state.

    `database` offers configure/retire/state/note_problem/finish_check/practice_work (an `OwnerConnection`, or the
    real control room's company-area wrapper later). `accounts`, `webhook` and `mode_rule` are the
    deployed host's own (`payment_configuration.host_payments`), so a check proves what the website has.
    Provider calls happen before, never inside, a database transaction.
    """
    def __init__(self,database,accounts,webhook,*,mode_rule):
        self.database,self.accounts,self.webhook,self.mode_rule=database,accounts,webhook,mode_rule

    @staticmethod
    def _provider(provider):
        if type(provider) is not str or (provider!=WEBSITE and not PROVIDER.fullmatch(provider)):
            raise ProviderPaymentRefused('provider_invalid')
        return provider

    def _record(self,provider,version):
        if self.accounts is None:
            raise ProviderPaymentRefused('record_missing')
        found=[r for r in self.accounts.records() if r[0]==provider and r[3]==version]
        if len(found)!=1:
            raise ProviderPaymentRefused('record_missing')
        return found[0]

    def _has_webhook(self,merchant,mode):
        from .webhook import WebhookRegistry
        return isinstance(self.webhook,WebhookRegistry) and self.webhook.holds(merchant,mode) is True

    def connect(self,provider,account_version):
        """Bind her active host record after one authenticated read with its key.

        A refusal stops with a plain message and changes nothing. The answer shows the key id's
        last four characters, for the team to match with her own Razorpay screen (runbook step 5).
        """
        provider=self._provider(provider)
        if type(account_version) is not str or not VERSION.fullmatch(account_version):
            raise ProviderPaymentRefused('version_invalid')
        _,merchant,mode,version,state=self._record(provider,account_version)
        if state!='active':
            raise ProviderPaymentRefused('record_retired')
        if not self._has_webhook(merchant,mode):
            raise ProviderPaymentRefused('webhook_missing')
        if not usable(self.accounts,self.webhook,provider,merchant,mode,version,mode_rule=self.mode_rule):
            raise ProviderPaymentRefused('mode_not_allowed')
        if mode=='live':
            # Runbook §9 step 0: a real record is never connected over open practice work (before Razorpay is asked).
            self.ready_for_live()
        adapter=self.accounts.pinned(merchant,mode,version)
        try:
            # Fail closed: only the check's exact True binds her record; any other answer is never a pass.
            if adapter.check() is not True:
                raise ProviderPaymentRefused('provider_unavailable')
        except RazorpayFailure as failure:
            raise ProviderPaymentRefused('credentials_refused' if failure.code=='payment_credentials_rejected'
                                         else 'provider_unavailable') from None
        result=self.database.configure(provider,merchant,mode,version)
        if not isinstance(result,dict) or result.get('code') not in ('active','rechecked'):
            raise ProviderPaymentRefused('invalid_account')
        return {'code':result['code'],'provider_id':provider,'merchant_id':merchant,'mode':mode,
                'credential_version':version,'key_last_four':_key_last_four(adapter)}

    def ready_for_live(self):
        """Runbook §9 step 0, before the one-restart switch: `ready` only when no practice payment work is open;
        otherwise `PracticeWorkOpen`, naming it. An answer that is not three whole counts is never `ready`."""
        counts=self.database.practice_work()
        if (not isinstance(counts,dict) or set(counts)!=set(PRACTICE_WORK)
                or any(type(counts[name]) is not int or counts[name]<0 for name in PRACTICE_WORK)):
            raise ProviderPaymentRefused('practice_work_unknown')
        if any(counts.values()):
            raise PracticeWorkOpen(counts)
        return {'code':'ready','practice_work':counts}

    def waiting(self,provider,merchant_id):
        """Record her account as 'Under review' (C10), in the one mode this installation accepts."""
        provider=self._provider(provider)
        merchant=merchant_identity(merchant_id)
        if merchant is None:
            raise ProviderPaymentRefused('merchant_invalid')
        allowed=[mode for mode in ('test','live') if self.mode_rule is not None and self.mode_rule.allows(mode) is True]
        if len(allowed)!=1:
            raise ProviderPaymentRefused('mode_not_declared')
        result=self.database.configure(provider,merchant,allowed[0],None)
        if not isinstance(result,dict) or result.get('code')!='waiting':
            raise ProviderPaymentRefused('invalid_account')
        return {'code':'waiting','provider_id':provider,'merchant_id':merchant,'mode':allowed[0]}

    def state(self,provider):
        """Her account rows, newest first (never a key; there is none)."""
        rows=self.database.state(self._provider(provider))
        if not isinstance(rows,list):
            raise ProviderPaymentRefused('invalid_account')
        return {'code':'state','provider_id':provider,'accounts':rows}

    def check(self,provider):
        """"Check again": the re-check now, with the deployed keys.

        passed → a refused-key or missing-key mark is cleared (her booking opens); refused or missing
        on an unmarked account → it is marked (she closes; runbook step 9's "check every astrologer");
        unavailable → nothing changes. `account_mismatch` is cleared only by `connect`.
        """
        provider=self._provider(provider)
        rows=self.database.state(provider)
        active=[row for row in rows if isinstance(row,dict) and row.get('state')=='active'] if isinstance(rows,list) else []
        if not active:
            waiting=isinstance(rows,list) and any(isinstance(row,dict) and row.get('state')=='waiting' for row in rows)
            return {'code':'waiting' if waiting else 'none','provider_id':provider}
        row=dict(active[0],provider_id=provider)
        _,merchant,mode,version=_row(row)
        outcome=check_account(self.accounts,self.webhook,row,mode_rule=self.mode_rule)
        problem=row.get('problem')
        if outcome=='passed' and problem in RECHECKED:
            self.database.finish_check(provider,merchant,mode,version,True)
            problem=None
        elif outcome in ('refused','missing') and problem is None:
            problem='credentials_refused' if outcome=='refused' else 'host_keys_missing'
            self.database.note_problem(provider,merchant,mode,version,problem)
        answer={'code':outcome,'provider_id':provider,'merchant_id':merchant,'mode':mode,
                'credential_version':version,'problem':problem}
        if outcome=='passed':
            answer['key_last_four']=_key_last_four(self.accounts.pinned(merchant,mode,version))
        return answer

    def retire(self,provider):
        """Her waiting or active account becomes retired (runbook steps 7–8); she closes while online."""
        result=self.database.retire(self._provider(provider))
        if not isinstance(result,dict) or result.get('code') not in ('retired','none'):
            raise ProviderPaymentRefused('invalid_account')
        return {'code':result['code'],'provider_id':provider}
