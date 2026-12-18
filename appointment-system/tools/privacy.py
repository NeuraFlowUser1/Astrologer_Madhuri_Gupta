"""The team's retention approvals for this installation, from the release folder.

    python -m tools.privacy approve --policy <policy id> --reference "<the decision it records>"
    python -m tools.privacy approve-all [--reference "<the decision it records>"]
    python -m tools.privacy state
    python -m tools.privacy request --booking <8-digit booking number> --reference "<the request's reference>"
    python -m tools.privacy request --interest <interest id> --reference "<the request's reference>"

`approve` records, once, that the owner approved a retention policy (migration 055's four format 3
policies, plus erasure-request-v1 for removals on request); until a
policy is approved nothing is removed under it. The reference names the decision the approval rests
on (for this website: the owner's D-84 and the published privacy notice), 3-180 characters. An
approval is permanent; recording it again changes nothing and answers the saved one. `state` lists
every policy with its approval. `request` records a visitor's request to remove her details now
(the reference is the team's case reference, for example CASE-2027-0042, never the visitor's words);
the next maintenance pass removes them through the journal, so a restore repeats it. A booking
still to come is refused (`booking_still_open`): cancel it first. All three run as the database owner: its address comes from
`BOOKING_MIGRATION_DATABASE_URL` or, when that is not set, from a hidden prompt; it is never an
argument and never printed. Output is one JSON line.
"""
import argparse
from contextlib import contextmanager
import getpass
import json
import os
import re
from pathlib import Path
import sys
from uuid import UUID
import warnings

_entry=Path(__file__).absolute()
if any(path.is_symlink() for path in (_entry,*_entry.parents)):
    raise SystemExit('Contained privacy links are forbidden.')
_root=_entry.parents[1]
sys.path[:0]=[str(_root),str(_root/'engine')]

STEPS=('approve','approve-all','state','request')
DATABASE='BOOKING_MIGRATION_DATABASE_URL'
POLICIES=('erasure-request-v1','consultation-record-v1','course-interest-v1','message-traces-v1','change-record-v1')
BOOKING_NUMBER=re.compile(r'[1-9][0-9]{7}')
# Chunk 04 D7: the installer and the move tool approve all five policies (`approve-all`), so the daily removal after
# the backup works from the first day; each policy keeps its records at least 366 days (DPDP Rules r.8(3)).
STANDING_REFERENCE='Daily removal after the backup; every record kept at least 366 days'


class PrivacyStepError(Exception):
    pass


def hidden(prompt):
    if not sys.stdin.isatty():raise PrivacyStepError('privacy_private_terminal_required')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:return getpass.getpass(prompt)
        except getpass.GetPassWarning:raise PrivacyStepError('privacy_private_terminal_required') from None


def checked_reference(reference):
    if (type(reference) is not str or not 3<=len(reference.strip())<=180
            or any(ord(character)<32 or ord(character)==127 for character in reference)):
        raise PrivacyStepError('privacy_reference_invalid')
    return reference.strip()


def run(connection,step,*,policy=None,reference=None,booking=None,interest=None):
    """One step on an owner connection inside its owner transaction (the walk-through calls this too)."""
    if step=='request':
        if policy is not None or (booking is None)==(interest is None):raise PrivacyStepError('privacy_arguments_invalid')
        if booking is not None:
            if type(booking) is not str or not BOOKING_NUMBER.fullmatch(booking):raise PrivacyStepError('privacy_booking_invalid')
            row=connection.execute('SELECT id FROM appointment_system.bookings WHERE booking_number=%s',(booking,)).fetchone()
            if row is None:return {'request':{'code':'record_unknown'}}
            subject,identity='booking',row[0]
        else:
            try:subject,identity='interest',str(UUID(interest))
            except (ValueError,TypeError,AttributeError):raise PrivacyStepError('privacy_interest_invalid') from None
        row=connection.execute('SELECT appointment_system.request_personal_erasure(%s,%s,%s)',
                               (subject,identity,checked_reference(reference))).fetchone()
        return {'request':{key:value for key,value in row[0].items() if key in ('code','subject')}}
    if booking is not None or interest is not None:raise PrivacyStepError('privacy_arguments_invalid')
    if step=='approve-all':
        if policy is not None:raise PrivacyStepError('privacy_arguments_invalid')
        return approve_all(connection,STANDING_REFERENCE if reference is None else reference)
    if step=='approve':
        if policy not in POLICIES:raise PrivacyStepError('privacy_policy_unknown')
        row=connection.execute('SELECT appointment_system.configure_privacy_approval(%s,%s)',
                               (policy,checked_reference(reference))).fetchone()
        return {'approval':row[0]}
    if step=='state':
        if policy is not None or reference is not None:raise PrivacyStepError('privacy_arguments_invalid')
        return {'policies':connection.execute('SELECT appointment_system.privacy_policy_state()').fetchone()[0]}
    raise PrivacyStepError('privacy_step_invalid')


def approve_all(connection,reference=STANDING_REFERENCE):
    """Every policy approved once (an approval already saved is kept as it is); answers the saved approvals."""
    return {'approvals':[run(connection,'approve',policy=policy,reference=reference)['approval'] for policy in POLICIES]}


@contextmanager
def owner_transaction(connection,installation):
    from tools.setup import installed,owner
    with owner(connection,installation):
        installed(connection,installation)
        yield


def main(argv=None,environment=None):
    parser=argparse.ArgumentParser(description='Approve the retention policies of this installation; the database address is never an argument or printed.')
    parser.add_argument('step',choices=STEPS)
    parser.add_argument('--policy',choices=POLICIES)
    parser.add_argument('--reference',help='approve: the decision this approval records, e.g. "D-84 and the privacy notice"; request: the case reference')
    parser.add_argument('--booking',help='request: the 8-digit booking number')
    parser.add_argument('--interest',help='request: the course interest id')
    args=parser.parse_args(argv)
    source=dict(os.environ if environment is None else environment)
    try:
        from appointment_system.runtime import contained_release
        from appointment_system.configuration import load
        from tools.install.connections import migration_connection
        root,_=contained_release();profile=load(root.parent/'appointment-settings/project.json')
        # S16: none of these steps writes the read today; if one ever does, owner() clears the pages after it.
        from appointment_system import site_purge
        site_purge.configure(source)
        address=source.get(DATABASE) or hidden('Database owner address (input hidden): ')
        source.clear()
        with migration_connection(address,profile.installation) as connection:
            with owner_transaction(connection,profile.installation):
                answer=run(connection,args.step,policy=args.policy,reference=args.reference,booking=args.booking,interest=args.interest)
        print(json.dumps({'project':profile.installation.document['project_id'],'step':args.step,**answer},
                         sort_keys=True,ensure_ascii=False,default=str))
        return 0
    except (KeyboardInterrupt,EOFError):
        print('Privacy step cancelled.',file=sys.stderr);return 1
    except Exception as error:
        code=str(error) if isinstance(error,PrivacyStepError) else 'privacy_step_failed'
        print(json.dumps({'status':'failed','step':args.step,'code':code}),file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
