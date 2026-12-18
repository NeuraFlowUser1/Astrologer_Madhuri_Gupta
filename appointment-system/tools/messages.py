"""The team's message steps for this installation, from the release folder; never prints a secret.

    python -m tools.messages connect    --channel whatsapp|sms
    python -m tools.messages check      --channel whatsapp|sms
    python -m tools.messages disconnect --channel whatsapp|sms
    python -m tools.messages load <pack.json> --reason "..."      (the message pack)
    python -m tools.messages ids <file.csv> --reason "..."        (approved template ids)
    python -m tools.messages build <words.json> --site <origin> [--out <folder>]   (a pack from a words file)

For local work and emergencies only (plan §4.3); the deployed app runs the same steps with the
deployed host values. The host values are read from this process's environment exactly as the app
reads them (`msg91.host_msg91`, `message_mode.message_mode`). Secrets are never command arguments:
the database owner's address comes from `BOOKING_MIGRATION_DATABASE_URL` or, when it is not set, from
a hidden prompt; `--hidden-value` asks for the protected MSG91 value at a hidden prompt instead of the
environment. Output is one JSON line of fixed words, the channel, the mode and the sender.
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
    raise SystemExit('Contained message links are forbidden.')
_root=_entry.parents[1]
sys.path[:0]=[str(_root),str(_root/'engine')]

CONNECTION_STEPS=('connect','check','disconnect')
PACK_STEPS=('load','ids')
BUILD_STEPS=('build',)  # chunk 04 (B2): no database, no host value; files only
DATABASE='BOOKING_MIGRATION_DATABASE_URL'
MSG91_VALUE='BOOKING_MSG91'
SHOWN=frozenset(('code','channel','state','mode','sender'))


class MessagesError(Exception):
    pass


def hidden(prompt):
    if not sys.stdin.isatty():raise MessagesError('messages_private_terminal_required')
    # A nominal terminal can still lack hidden input: never let getpass fall back to echoing.
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:return getpass.getpass(prompt)
        except getpass.GetPassWarning:raise MessagesError('messages_private_terminal_required') from None


def shown(answer):
    """Only fixed words, the channel, its state and mode and its sender leave this command."""
    if not isinstance(answer,dict):raise MessagesError('messages_answer_invalid')
    return {key:value for key,value in answer.items() if key in SHOWN}


def run(service,step,channel):
    """One connection step through a `message_connections.MessageConnections` (the walk-through calls this too)."""
    if step=='connect':return shown(service.connect(channel))
    if step=='check':return shown(service.check(channel))
    if step=='disconnect':return shown(service.disconnect(channel))
    raise MessagesError('messages_step_invalid')


def local_service(database,connector,mode,*,message_connections):
    """The team's steps from this terminal.

    The terminal may not hold the MSG91 value at all, unlike the deployed app. So here `check` first
    refuses (`msg91_missing`) when this environment holds no usable MSG91 value, rather than recording
    the live channel disconnected; the deployed app's check records it as before.
    """
    class Local(message_connections.MessageConnections):
        def check(self,channel):
            channel=self._channel(channel)
            if self.connector is None:
                raise message_connections.MessageConnectionRefused('msg91_missing')
            return super().check(channel)
    return Local(database,connector,mode)


@contextmanager
def owner_transaction(connection,installation):
    from tools.setup import installed,owner
    with owner(connection,installation):
        installed(connection,installation)
        yield


def connection_step(args,source):
    from appointment_system.runtime import contained_release
    from appointment_system.configuration import load
    from appointment_system import message_connections
    from appointment_system.message_connections import OwnerConnection,MessageConnectionRefused
    from appointment_system.message_mode import message_mode
    from appointment_system.msg91 import host_msg91
    from tools.install.connections import migration_connection
    root,_=contained_release();profile=load(root.parent/'appointment-settings/project.json')
    # S16: a connection's writer recomputes the read; the website clears its pages after each commit
    # (off unless BOOKING_SITE_PURGE_URL and BOOKING_SITE_PURGE_KEY are both set; tools/setup.py owner()).
    from appointment_system import site_purge
    site_purge.configure(source)
    if args.hidden_value:
        source[MSG91_VALUE]=hidden('The protected MSG91 value (input hidden): ')
    address=source.get(DATABASE) or hidden('Database owner address (input hidden): ')
    connector,_,_=host_msg91(source)
    mode=message_mode(source)
    source.clear()
    with migration_connection(address,profile.installation) as connection:
        database=OwnerConnection(connection,transaction=lambda:owner_transaction(connection,profile.installation))
        service=local_service(database,connector,mode,message_connections=message_connections)
        try:
            answer=run(service,args.step,args.channel)
        except MessageConnectionRefused as refusal:
            print(json.dumps({'status':'refused','step':args.step,'code':refusal.code,'message':refusal.message},
                             sort_keys=True,ensure_ascii=False),file=sys.stderr)
            return 1
    print(json.dumps({'project':profile.installation.document['project_id'],'step':args.step,**answer},
                     sort_keys=True,ensure_ascii=False,default=str))
    return 0


# --- S5: load and ids (the message pack's steps). Only lane S5 edits this section. ---
# `load(args, source)` and `ids(args, source)` return the exit status; `arguments(parser)` adds their
# own command-line arguments (the pack or csv path, `--reason`).
PACK_LIMIT=1048576
IDS_LIMIT=1048576


def arguments(parser):
    parser.add_argument('file',nargs='?',help='load: the message pack (message-pack.json); ids: the approved ids (.csv); '
                        'build: the words file (.json)')
    parser.add_argument('--reason',help='load, ids: why this revision is made (3–500 characters)')
    parser.add_argument('--site',help="build: the website's origin (https://…), as the installation records it")
    parser.add_argument('--out',help="build: the folder the files are written to (default: the words file's folder)")


def _unique(pairs):
    found={}
    for key,value in pairs:
        if key in found:raise MessagesError('messages_pack_duplicate_key')
        found[key]=value
    return found


def _no_constant(name):
    raise MessagesError('messages_pack_number_invalid')


def read_pack(path):
    """The pack file as exported: strict UTF-8 JSON (no BOM, no repeated key, integers only), at most 1 MiB."""
    raw=Path(path).read_bytes()
    if len(raw)>PACK_LIMIT or raw.startswith(b'\xef\xbb\xbf'):raise MessagesError('messages_pack_file_invalid')
    try:pack=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique,parse_float=_no_constant,parse_constant=_no_constant)
    except (UnicodeError,ValueError):raise MessagesError('messages_pack_file_invalid') from None
    return pack


def _reason(args):
    reason=(args.reason or '').strip()
    if not 3<=len(reason)<=500 or any(ord(c)<32 for c in reason):raise MessagesError('messages_reason_invalid')
    return reason


def checked(pack):
    """The whole pack checked in Python before the database sees it (the database checks it again); the room's
    `messages.pack_load` runs the same check (`message_registration`, chunk 04 C3)."""
    from appointment_system.message_registration import RegistrationRefused,parsed
    try:return parsed(pack)
    except RegistrationRefused as refusal:raise MessagesError('messages_pack_invalid:'+refusal.place) from None


def read_ids(path):
    """Approved template ids: one row per approved message, from the register's own lists plus the approval.

    Columns used: `pack_template_key` and `submit_digest` (as the register wrote them), then for a WhatsApp
    template `name` and `language` (as approved by Meta through MSG91), for an SMS `flow_id` (MSG91's flow).
    """
    import csv
    raw=Path(path).read_bytes()
    if len(raw)>IDS_LIMIT:raise MessagesError('messages_ids_file_invalid')
    try:text=raw.decode('utf-8-sig')
    except UnicodeError:raise MessagesError('messages_ids_file_invalid') from None
    rows=list(csv.DictReader(text.splitlines()))
    if not rows:raise MessagesError('messages_ids_empty')
    return rows


def with_ids(pack,rows):
    """A new pack revision's content with the approved ids (`message_registration.with_ids`, shared with the room's
    `messages.ids` since chunk 04 C3); its refusals keep their codes."""
    from appointment_system.message_registration import RegistrationRefused,with_ids as recorded
    try:return recorded(pack,rows)
    except RegistrationRefused as refusal:raise MessagesError(refusal.code) from None


def _pack_call(args,source,work):
    """One owner transaction against this installation's database, with the same guards as the connection steps."""
    from appointment_system.runtime import contained_release
    from appointment_system.configuration import load as load_profile
    from tools.install.connections import migration_connection
    from psycopg.types.json import Jsonb as Json
    root,_=contained_release();profile=load_profile(root.parent/'appointment-settings/project.json')
    # S16: the pack's writer recomputes the read; the website clears its pages after the commit (owner()).
    from appointment_system import site_purge
    site_purge.configure(source)
    address=source.get(DATABASE) or hidden('Database owner address (input hidden): ')
    source.clear()
    with migration_connection(address,profile.installation) as connection:
        with owner_transaction(connection,profile.installation):
            answer=work(connection,Json)
    print(json.dumps({'project':profile.installation.document['project_id'],'step':args.step,**answer},
                     sort_keys=True,ensure_ascii=False,default=str))
    return 0


def _configure(connection,Json,pack,reason):
    # Chunk 02 (G1; ruling on G1-5): the pack holds the words of every kind the saved document's services list; the
    # missing line is named here first (the database's trigger refuses it too, naming the same line).
    from appointment_system.message_registration import RegistrationRefused,meeting_words
    document=connection.execute('SELECT appointment_system.current_business()').fetchone()[0]
    try:meeting_words(pack,document)
    except RegistrationRefused as refusal:raise MessagesError('messages_pack_meeting_words_missing:'+refusal.place) from None
    answer=connection.execute('SELECT appointment_system.configure_message_pack(%s,%s)',(Json(pack),reason)).fetchone()[0]
    if not isinstance(answer,dict) or set(answer)<{'revision','digest'}:raise MessagesError('messages_answer_invalid')
    return {'revision':answer['revision'],'digest':answer['digest']}


def load(args,source):
    """python -m tools.messages load <message-pack.json> --reason "…": a new pack revision."""
    if not args.file:raise MessagesError('messages_file_required')
    reason=_reason(args);pack=read_pack(args.file);checked(pack)
    return _pack_call(args,source,lambda connection,Json:_configure(connection,Json,pack,reason))


def ids(args,source):
    """python -m tools.messages ids <approved.csv> --reason "…": the current pack with the approved ids."""
    if not args.file:raise MessagesError('messages_file_required')
    reason=_reason(args);rows=read_ids(args.file)

    def work(connection,Json):
        current=connection.execute('SELECT appointment_system.message_pack_current()').fetchone()[0]
        if not isinstance(current,dict) or not isinstance(current.get('pack'),dict):raise MessagesError('messages_pack_missing')
        pack=with_ids(current['pack'],rows);checked(pack)
        return dict(_configure(connection,Json,pack,reason),recorded=len(rows))
    return _pack_call(args,source,work)
# --- end of S5's section ---


# --- Chunk 04 (B2): build. A website's pack and its registration files from one words file. ---
WORDS_LIMIT=4194304


def build(args,source):
    """python -m tools.messages build <words.json> --site <origin> [--out <folder>]: the pack, Meta's WhatsApp
    submissions, the SMS registry's list and the approved-ids sheet, byte-identical on a re-run (pack_builder)."""
    from tools.format3 import pack_builder
    if not args.file:raise MessagesError('messages_file_required')
    if not args.site:raise MessagesError('messages_site_required')
    path=Path(args.file)
    raw=path.read_bytes()
    if len(raw)>WORDS_LIMIT:raise MessagesError('messages_words_file_invalid')
    try:
        built=pack_builder.build(pack_builder.read_words(raw),args.site)
    except pack_builder.WordsInvalid as error:
        raise MessagesError('messages_words_invalid:'+error.where[:120]) from None
    if len(built.files[pack_builder.PACK_FILE])>PACK_LIMIT:raise MessagesError('messages_pack_too_large')
    folder=Path(args.out) if args.out else path.parent
    folder.mkdir(parents=True,exist_ok=True)
    for name,data in sorted(built.files.items()):
        (folder/name).write_bytes(data)
    whatsapp=sum(1 for t in built.pack['templates'].values() if t['channel']=='whatsapp' and t['part']=='body')
    sms=sum(1 for t in built.pack['templates'].values() if t['channel']=='sms')
    print(json.dumps({'step':'build','digest':built.pack['digest'],'templates':len(built.pack['templates']),
                      'whatsapp':whatsapp,'sms':sms,'files':sorted(built.files)},sort_keys=True))
    return 0
# --- end of chunk 04's build ---


def main(argv=None,environment=None):
    parser=argparse.ArgumentParser(description="This installation's WhatsApp and SMS connection and its message pack; secrets are never arguments or printed.")
    parser.add_argument('step',choices=CONNECTION_STEPS+PACK_STEPS+BUILD_STEPS)
    parser.add_argument('--channel',choices=('whatsapp','sms'),help='connect, check, disconnect: the channel')
    parser.add_argument('--hidden-value',action='store_true',help='ask for the protected MSG91 value at a hidden prompt')
    extra=globals().get('arguments')
    if callable(extra):extra(parser)
    args=parser.parse_args(argv)
    source=dict(os.environ if environment is None else environment)
    try:
        if args.step in CONNECTION_STEPS:
            if args.channel is None:raise MessagesError('messages_channel_required')
            return connection_step(args,source)
        step=globals().get(args.step)
        if not callable(step):raise MessagesError('messages_step_unavailable')
        return step(args,source)
    except (KeyboardInterrupt,EOFError):
        print('Message step cancelled.',file=sys.stderr);return 1
    except Exception as error:
        code=str(error) if isinstance(error,MessagesError) else 'messages_failed'
        print(json.dumps({'status':'failed','step':args.step,'code':code}),file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
