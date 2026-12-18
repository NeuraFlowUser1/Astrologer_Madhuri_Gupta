"""First installation: each provider's own row from the installation's settings folder; never invoked by the web host.

After `tools/setup.py initialize` every format 3 provider row is empty (no hours, no contact line). This step
fills each row that was never saved, once, from `appointment-settings/provider-profiles.json` beside
`project.json`, through `appointment_system.initialize_provider_profiles` (migration 057) as the set-up login.
A repeat answers `existing`; a row the company area has already saved with other content refuses the whole
call and nothing is written. Docs: docs/format-3-initial-profiles.md.

Run it exactly as the set-up tool, from the project folder, with the same environment
(`BOOKING_MIGRATION_DATABASE_URL`; `BOOKING_DEVELOPMENT_HOSTING` is refused, as by tools/setup.py):
  python appointment-system/tools/initialize_profiles.py
or from `appointment-system/`: python -m tools.initialize_profiles
"""
import json
import os
import re
import sys
from pathlib import Path

# Direct invocation is supported on Windows and Linux without global imports, as tools/setup.py.
_entry=Path(__file__).absolute()
if any(path.is_symlink() for path in (_entry,*_entry.parents)):
    raise SystemExit('Contained setup links are forbidden.')
_root=_entry.parents[1]
sys.path[:0]=[str(_root),str(_root/'engine')]

FILE='provider-profiles.json'
PROVIDER=re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
# The database's refusals (migrations 057 and 069), as set-up codes; nothing else of an error is printed.
REFUSALS={('42501','owner setup required'):'setup_owner_required',
          ('P0422','invalid provider profile'):'profiles_invalid',
          ('P0422','settings version not supported here'):'settings_version_not_supported',
          ('P0409','provider profile changed'):'profiles_already_saved',
          # 069: the first rows would make the website's read too large (build map section 7.1).
          ('P0422','read too large'):'read_too_large'}


def profiles(folder):
    """The settings folder's rows, checked as the company save checks a body (settings.provider_profile)."""
    from appointment_system.serialization import decode
    from appointment_system.settings import provider_profile
    from tools.setup import SetupError
    path=Path(folder)/FILE
    if path.is_symlink() or not path.is_file():raise SetupError('profiles_file_missing')
    try:
        document=decode(path.read_bytes())
        if type(document) is not dict or not 1<=len(document)<=50:raise ValueError()
        result={}
        for provider,row in document.items():
            if not PROVIDER.fullmatch(provider) or provider=='default' or type(row) is not dict:raise ValueError()
            result[provider]=provider_profile(row)
        return result
    except (OSError,ValueError):raise SetupError('profiles_invalid') from None


def fill(connection,installation,document):
    """Inside set-up's own owner transaction: its locks, its owner check, its page-clearing call after commit."""
    import psycopg
    from psycopg.types.json import Jsonb
    from tools.setup import SetupError,installed,owner
    try:
        with owner(connection,installation):
            installed(connection,installation)
            return connection.execute('SELECT appointment_system.initialize_provider_profiles(%s)',(Jsonb(document),)).fetchone()[0]
    except psycopg.Error as error:
        diagnostic=getattr(error,'diag',None)
        key=(getattr(error,'sqlstate',None),getattr(diagnostic,'message_primary',None))
        raise SetupError(REFUSALS.get(key,'setup_failed')) from None


def main(argv=None,environment=None):
    import argparse
    parser=argparse.ArgumentParser(description='Fill each provider row once from appointment-settings/'+FILE+
        '; secrets are never command arguments or printed.')
    parser.parse_args(argv)
    source=dict(os.environ if environment is None else environment)
    try:
        from tools.setup import SetupError
        from appointment_system.runtime import operator_release
        from appointment_system.configuration import load
        from tools.install.package import DevelopmentHostingRefused
        # Exactly as tools/setup.py: the strict check; D-116's value refused wherever it is present.
        try:
            root,_=operator_release(source);profile=load(root.parent/'appointment-settings/project.json')
        except DevelopmentHostingRefused:raise SetupError('setup_development_hosting_refused') from None
        document=profiles(root.parent/'appointment-settings')
        # The page-clearing call (S16) after the committed change of the read; off unless both values are set.
        from appointment_system import site_purge
        site_purge.configure(source)
        from tools.install.connections import migration_connection
        with migration_connection(source.get('BOOKING_MIGRATION_DATABASE_URL',''),profile.installation) as connection:
            result=fill(connection,profile.installation,document)
        if (type(result) is not dict or set(result)!={'status','providers'}
                or result['status'] not in ('initialized','existing') or type(result['providers']) is not int):
            raise SetupError('setup_failed')
        print(json.dumps({'project':profile.installation.document['project_id'],'action':'initialize-profiles',**result},sort_keys=True))
        return 0
    except (KeyboardInterrupt,EOFError):
        print('Setup cancelled.',file=sys.stderr);return 1
    except Exception as error:
        code=str(error) if type(error).__name__=='SetupError' else 'setup_failed'
        print(json.dumps({'status':'failed','code':code}),file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
