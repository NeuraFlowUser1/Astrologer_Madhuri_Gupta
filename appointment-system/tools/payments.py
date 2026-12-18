"""The team's payment-account steps for this installation, from the release folder; never prints a key.

    python -m tools.payments connect --provider <id> --version <account version>
    python -m tools.payments waiting --provider <id> --merchant <acc_… number>
    python -m tools.payments check   --provider <id>
    python -m tools.payments retire  --provider <id>
    python -m tools.payments state   --provider <id>
    python -m tools.payments ready-for-live

`ready-for-live` is runbook §9 step 0, run before the one-restart switch to real money: it answers `ready` only when
the installation's database holds no open practice payment work, and otherwise refuses, naming it in one sentence;
`connect` of a real (`live`) record refuses the same way. It names no holder.

`--website` in place of `--provider <id>` runs the same step on the website's own account (chunk 04 A3: the one
several people of the website may share, in `BOOKING_RAZORPAY_WEBSITE`; a person uses it when her settings say
`payment.account: "website"`).

For local work and emergencies only (plan §4.7); the deployed app runs the same service with the
deployed host values. The host values are read from this process's environment exactly as the app
reads them (`payment_configuration.host_payments`). Secrets are never command arguments: the database
owner's address comes from `BOOKING_MIGRATION_DATABASE_URL` or, when it is not set, from a hidden
prompt; `--hidden-value` asks for her own protected host value at a hidden prompt instead of the
environment. Output is one JSON line of ids, the key id's last four characters and outcomes.
"""
import argparse
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import sys
import warnings

_entry=Path(__file__).absolute()
if any(path.is_symlink() for path in (_entry,*_entry.parents)):
    raise SystemExit('Contained payment links are forbidden.')
_root=_entry.parents[1]
sys.path[:0]=[str(_root),str(_root/'engine')]

STEPS=('connect','waiting','check','retire','state','ready-for-live')
WHOLE='ready-for-live'
PROVIDER_PREFIX='BOOKING_RAZORPAY_PROVIDER_'
WEBSITE_VALUE='BOOKING_RAZORPAY_WEBSITE'
WEBSITE='*'
DATABASE='BOOKING_MIGRATION_DATABASE_URL'
SHOWN=frozenset(('code','provider_id','merchant_id','mode','credential_version','key_last_four','problem','accounts',
                 'practice_work'))
ROW_SHOWN=frozenset(('merchant_id','mode','credential_version','state','problem','problem_at','next_check_at',
                     'check_attempts','connected_at','checked_at','retired_at'))


class PaymentsError(Exception):
    pass


def value_name(provider):
    """Her protected host value's name: BOOKING_RAZORPAY_PROVIDER_ + her id upper-cased, '-' as '_'; the website's own
    account (`*`): BOOKING_RAZORPAY_WEBSITE."""
    if provider==WEBSITE:return WEBSITE_VALUE
    return PROVIDER_PREFIX+provider.upper().replace('-','_')


def hidden(prompt):
    if not sys.stdin.isatty():raise PaymentsError('payments_private_terminal_required')
    # A nominal terminal can still lack hidden input: never let getpass fall back to echoing.
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:return getpass.getpass(prompt)
        except getpass.GetPassWarning:raise PaymentsError('payments_private_terminal_required') from None


def shown(answer):
    """Only ids, the key id's last four characters and outcomes leave this command."""
    if not isinstance(answer,dict):raise PaymentsError('payments_answer_invalid')
    result={key:value for key,value in answer.items() if key in SHOWN}
    if 'accounts' in result:
        if not isinstance(result['accounts'],list) or any(not isinstance(r,dict) for r in result['accounts']):
            raise PaymentsError('payments_answer_invalid')
        result['accounts']=[{key:value for key,value in row.items() if key in ROW_SHOWN} for row in result['accounts']]
    return result


def run(service,step,provider,*,version=None,merchant=None):
    """One team step through a `provider_payments.ProviderPayments` (the walk-through calls this too)."""
    if step==WHOLE:
        if provider is not None or version is not None or merchant is not None:raise PaymentsError('payments_arguments_invalid')
        return shown(service.ready_for_live())
    if step=='connect':
        if version is None:raise PaymentsError('payments_version_required')
        return shown(service.connect(provider,version))
    if step=='waiting':
        if merchant is None:raise PaymentsError('payments_merchant_required')
        return shown(service.waiting(provider,merchant))
    if version is not None or merchant is not None:raise PaymentsError('payments_arguments_invalid')
    if step=='check':return shown(service.check(provider))
    if step=='retire':return shown(service.retire(provider))
    if step=='state':return shown(service.state(provider))
    raise PaymentsError('payments_step_invalid')


def local_service(database,host,*,provider_payments):
    """The team's steps from this terminal (review A, finding 9).

    The terminal may not hold her host value at all, unlike the deployed app. So here `check` first
    refuses (`record_missing`) when the host values in this environment hold no record of hers, rather
    than marking her live account `host_keys_missing`; the deployed app's check and the payment lane's
    scan keep marking as before.
    """
    class Local(provider_payments.ProviderPayments):
        def check(self,provider):
            provider=self._provider(provider)
            if self.accounts is None or not any(record[0]==provider for record in self.accounts.records()):
                raise provider_payments.ProviderPaymentRefused('record_missing')
            return super().check(provider)
    return Local(database,host.accounts,host.webhook,mode_rule=host.mode_rule)


@contextmanager
def owner_transaction(connection,installation):
    from tools.setup import installed,owner
    with owner(connection,installation):
        installed(connection,installation)
        yield


def main(argv=None,environment=None):
    parser=argparse.ArgumentParser(description="An astrologer's own Razorpay account in this installation; keys are never arguments or printed.")
    parser.add_argument('step',choices=STEPS)
    holder=parser.add_mutually_exclusive_group()
    holder.add_argument('--provider')
    holder.add_argument('--website',action='store_true',help="the website's own account, which several people may share")
    parser.add_argument('--version',help='connect: the account_version of her active record in her host value')
    parser.add_argument('--merchant',help='waiting: her Razorpay account number (acc_…)')
    parser.add_argument('--hidden-value',action='store_true',help='ask for her protected host value at a hidden prompt')
    args=parser.parse_args(argv)
    if args.step==WHOLE:
        if args.provider is not None or args.website or args.version is not None or args.merchant is not None or args.hidden_value:
            parser.error('ready-for-live takes no holder, --version, --merchant or --hidden-value')
    elif args.provider is None and not args.website:
        parser.error('one of the arguments --provider --website is required')
    if args.website:args.provider=WEBSITE
    source=dict(os.environ if environment is None else environment)
    try:
        from appointment_system.runtime import contained_release
        from appointment_system.configuration import load
        from appointment_system.payment_configuration import host_payments
        from appointment_system import provider_payments
        from appointment_system.provider_payments import OwnerConnection,ProviderPaymentRefused
        from tools.install.connections import migration_connection
        root,_=contained_release();profile=load(root.parent/'appointment-settings/project.json')
        # S16: her account's writers recompute the read; after each commit the website clears its pages
        # (off unless BOOKING_SITE_PURGE_URL and BOOKING_SITE_PURGE_KEY are both set; tools/setup.py owner()).
        from appointment_system import site_purge
        site_purge.configure(source)
        if args.hidden_value:
            source[value_name(args.provider)]=hidden('Her protected host value (input hidden): ')
        address=source.get(DATABASE) or hidden('Database owner address (input hidden): ')
        host=host_payments(source)
        source.clear()
        with migration_connection(address,profile.installation) as connection:
            database=OwnerConnection(connection,transaction=lambda:owner_transaction(connection,profile.installation))
            service=local_service(database,host,provider_payments=provider_payments)
            try:
                answer=run(service,args.step,args.provider,version=args.version,merchant=args.merchant)
            except ProviderPaymentRefused as refusal:
                refused={'status':'refused','step':args.step,'code':refusal.code,'message':refusal.message}
                if isinstance(refusal,provider_payments.PracticeWorkOpen):refused['practice_work']=refusal.counts
                print(json.dumps(refused,sort_keys=True,ensure_ascii=False),file=sys.stderr)
                return 1
        print(json.dumps({'project':profile.installation.document['project_id'],'step':args.step,**answer},
                         sort_keys=True,ensure_ascii=False,default=str))
        return 0
    except (KeyboardInterrupt,EOFError):
        print('Payment step cancelled.',file=sys.stderr);return 1
    except Exception as error:
        code=str(error) if isinstance(error,PaymentsError) else 'payments_failed'
        print(json.dumps({'status':'failed','step':args.step,'code':code}),file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
