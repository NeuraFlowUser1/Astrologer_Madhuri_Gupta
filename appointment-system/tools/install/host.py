"""Create the small project-owned entry points; never import a factory checkout."""
import json
import os
from pathlib import Path
import re
from .package import NotGitRoot,PackageError,git_root,refuse_development_hosting,verify

# The booking application (the first installation's session 2.3, C21): guarded like the light read below. A copy that
# cannot load (a preview, a development build, a missing file or
# dependency) answers 503 `temporarily_unavailable` with no-store on every path, never the host's own
# error page. The fall-back is a plain ASGI callable that needs nothing but the standard library, and it
# completes the server's lifespan start and stop. `app` is bound by one plain top-level statement (P1-R6).
# A load failure writes one line to standard error (the host's log): a fixed stage (links, import, start) and
# the exception's class name only, never its message, a value or the environment (review (b) finding 2).
ENTRY = '''"""Project-contained appointment application; no account work runs on import."""
import os
import sys
from pathlib import Path

UNAVAILABLE = b'{"code": "temporarily_unavailable", "message": "We cannot complete this request right now. Please try again shortly."}'
HEADERS = [(b"content-type", b"application/json"), (b"content-length", str(len(UNAVAILABLE)).encode()),
    (b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer"), (b"x-content-type-options", b"nosniff")]


async def unavailable(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] == "http":
        await send({"type": "http.response.start", "status": 503, "headers": HEADERS})
        await send({"type": "http.response.body", "body": UNAVAILABLE})


def _load():
    stage = "links"
    try:
        entry = Path(__file__).absolute()
        if any(path.is_symlink() for path in (entry, *entry.parents)):
            raise RuntimeError("Project entry point links are forbidden.")
        project = entry.parents[1]
        package = project / "appointment-system"
        sys.path[:0] = [str(package), str(package / "engine")]
        stage = "import"
        from appointment_system.runtime import create_application

        stage = "start"
        return create_application(project / "appointment-settings/project.json", dict(os.environ))
    except Exception as error:
        # One line in the host's log: the stage and the kind of failure, never its message or any value.
        print("appointment-system: the booking application is unavailable (" + stage + "): " + type(error).__name__, file=sys.stderr)
        return unavailable


app = _load()
'''

# The light public read (S19): a second function that never loads the booking application. Even a
# copy that cannot load answers 503 with no-store, never the host's uncached error page. `app` is bound by one
# plain top-level statement: Vercel finds a Python function only by such a binding, and an `app` assigned
# inside try/except left the file unserved (404) and unconfigurable on a preview (finding P1-R6). A load failure
# writes the same one log line as `ENTRY` (stage and class name only); `create_public_read` logs its own stages.
PUBLIC_READ_ENTRY = '''"""Project-contained public read; it never imports the booking application."""
import os
import sys
from pathlib import Path

UNAVAILABLE = b'{"code": "temporarily_unavailable", "message": "We cannot complete this request right now. Please try again shortly."}'


def unavailable(environ, start_response):
    start_response("503 Service Unavailable", [("Content-Type", "application/json"), ("Content-Length", str(len(UNAVAILABLE))),
        ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff")])
    return [UNAVAILABLE]


def _load():
    stage = "links"
    try:
        entry = Path(__file__).absolute()
        if any(path.is_symlink() for path in (entry, *entry.parents)):
            raise RuntimeError("Project entry point links are forbidden.")
        project = entry.parents[1]
        package = project / "appointment-system"
        sys.path[:0] = [str(package), str(package / "engine")]
        stage = "import"
        from appointment_system.public_read import create_public_read

        stage = "start"
        return create_public_read(project / "appointment-settings/project.json", dict(os.environ))
    except Exception as error:
        # One line in the host's log: the stage and the kind of failure, never its message or any value.
        print("appointment-system: the public read is unavailable (" + stage + "): " + type(error).__name__, file=sys.stderr)
        return unavailable


app = _load()
'''

# `api/openings.py` is the same light entry, byte for byte (the first installation's session 2.3, C4): Vercel gives each
# file its own address, and the module answers by the request's own path, so no rewrite is needed.
ENTRIES = {'index.py':ENTRY,'public-read.py':PUBLIC_READ_ENTRY,'openings.py':PUBLIC_READ_ENTRY}


# The website's `vercel.json` (chunk 04 D1, D2). `/admin` and `/admin/:path*` go to the booking application, which
# answers the one redirect to the room for this website (a documented line, added per website at wiring); nothing
# sends them, a package booking address or a protected address anywhere else. The page addresses (`page_prefixes`) are
# the website's own and are not checked.
ADMIN_ROUTES=('/admin','/admin/:path*')
# 2.0.0-rc.2 (RD-177): the calendar-approval page (`resource_consent.APPROVAL_PAGE`), where a staff member's Google
# approval comes back, is kept by the websites as its own line; it is reported beside `/admin`, and a rule that sends it
# anywhere but the application, or redirects it, is refused (the `/company` probes do not reach an exact-route rule).
GOOGLE_REPAIR='/company/google-repair'
# This package's own address contract (the same file the application and the website guard read).
CONTRACT=Path(__file__).resolve().parents[2]/'contracts/surfaces.json'
APPLICATION='/api/index.py'
# Session 07 (security review 04 N5 and the outsider's L-2; RD-143): a rule reaches a package address when its source,
# read as Vercel reads it, matches the address or one beneath it, in any spelling (anchors, groups, alternations,
# character classes, optional letters, named parameters with a pattern, a parameter inside a word). A source that also
# matches an ordinary page address (`ORDINARY`) is the website's own fall-back: it is not refused, and once it is met,
# later `/admin` lines no longer count as forwarding (Vercel takes the first rule that matches).
BENEATH='/x'
ORDINARY='/q9'
UNREADABLE_RULE='A routing rule in the website hosting file cannot be read.'


def _group(source,start,opening,closing):
    """(the text inside the bracket opened at `start`, the index after its closing one), escapes, character classes
    and nested brackets respected."""
    depth,index,inside=0,start,False
    while index<len(source):
        character=source[index]
        if character=='\\':
            index+=2;continue
        if inside:
            inside=character!=']'
        elif character=='[':
            inside=True
        elif character==opening:
            depth+=1
        elif character==closing:
            depth-=1
            if not depth:return source[start+1:index],index+1
        index+=1
    raise ValueError('Unbalanced source.')


def _path_pattern(source):
    """A `rewrites` or `redirects` source (path-to-regexp) as a regular expression, read generously: a parameter with
    `*` or `+` may span slashes, so everything Vercel matches is matched here too."""
    parts,index=[],0
    while index<len(source):
        character=source[index]
        if character=='\\':
            if index+1>=len(source):raise ValueError('Dangling escape.')
            parts.append(re.escape(source[index+1]));index+=2;continue
        if character==':':
            name=re.compile(r'[A-Za-z0-9_]+').match(source,index+1)
            if name is None:raise ValueError('Unnamed parameter.')
            index=name.end()
            if index<len(source) and source[index]=='(':
                body,index=_group(source,index,'(',')');unit='(?:'+body+')'
            else:
                unit='[^/]+'
        elif character=='(':
            body,index=_group(source,index,'(',')');unit='(?:'+body+')'
        elif character=='{':
            body,index=_group(source,index,'{','}');unit='(?:'+_path_pattern(body)+')'
        elif character=='*':
            parts.append('.*');index+=1;continue
        else:
            parts.append(re.escape(character));index+=1;continue
        modifier=source[index] if index<len(source) and source[index] in '?*+' else ''
        index+=len(modifier)
        if modifier:
            unit={'?':'(?:'+unit+')?','*':'.*','+':'.+'}[modifier]
            # path-to-regexp's prefix: the slash before an optional or repeated part goes with it.
            if modifier in '?*' and parts and parts[-1]=='/':
                parts.pop();unit='(?:/'+unit+')?'
        parts.append(unit)
    return ''.join(parts)


def _matcher(group,source):
    """A function telling whether the rule's source matches a path: `routes` sources are regular expressions matched
    from the start (Vercel anchors them), the others are path-to-regexp patterns matched whole; letter case ignored."""
    try:
        if group=='routes':
            pattern=re.compile(re.sub(r'\(\?<(?![=!])','(?P<',source),re.IGNORECASE)
            return lambda path:pattern.match(path) is not None
        pattern=re.compile(_path_pattern(source),re.IGNORECASE)
    except (ValueError,re.error,RecursionError):
        raise PackageError(UNREADABLE_RULE) from None
    return lambda path:pattern.fullmatch(path) is not None


def _probes(prefixes):
    return tuple(path for prefix in prefixes for path in (prefix,prefix.rstrip('/')+BENEATH))


def routing_checks(root):
    """Whether the website's `vercel.json` forwards `/admin` (both lines, unconditionally, before any catch-all rule)
    and `/company/google-repair` (an unconditional rule to `api/index.py` that reaches it, before any catch-all rule);
    refused when any rule that reaches `/admin`, the calendar-approval page, a package booking address or a protected
    address sends it anywhere but `api/index.py`, or redirects it. Without the file there is no forwarding yet. The
    addresses come from this package's own contract."""
    path=root/'vercel.json'
    if path.is_symlink():raise PackageError('Project hosting file links are forbidden.')
    if not path.exists():return {'admin_forwarding':False,'google_repair_forwarding':False}
    unreadable='The website hosting file is not readable JSON.'
    try:
        document=json.loads(path.read_text(encoding='utf-8'))
        contract=json.loads(CONTRACT.read_text(encoding='utf-8'))
        prefixes=(contract['booking_api_prefixes'],contract['protected_prefixes'])
        if not all(type(group) is list and all(type(item) is str for item in group) for group in prefixes):raise TypeError()
    except (OSError,UnicodeError,ValueError,KeyError,TypeError):raise PackageError(unreadable) from None
    if type(document) is not dict:raise PackageError(unreadable)
    addresses=((_probes(['/admin']),'Send /admin and /admin/:path* to /api/index.py and nowhere else.'),
               (_probes([GOOGLE_REPAIR]),'Send /company/google-repair to /api/index.py and nowhere else.'),
               (_probes(prefixes[0]),'Package booking addresses must reach /api/index.py.'),
               (_probes(prefixes[1]),'Package protected addresses must reach /api/index.py.'))
    forwarded,caught,repair=set(),False,False
    for group,target in (('rewrites','destination'),('redirects','destination'),('routes','dest')):
        rules=document.get(group,[])
        if type(rules) is not list or not all(type(rule) is dict for rule in rules):raise PackageError(unreadable)
        for rule in rules:
            source=rule.get('src' if group=='routes' else 'source')
            if type(source) is not str:continue
            matches=_matcher(group,source)
            elsewhere=group=='redirects' or rule.get(target)!=APPLICATION
            conditional=bool(rule.get('has') or rule.get('missing'))
            if matches(ORDINARY):
                caught=caught or not conditional
                continue
            for probes,refusal in addresses:
                if elsewhere and any(matches(probe) for probe in probes):raise PackageError(refusal)
            spelled=source.lower().removeprefix('^').removesuffix('$')
            if not elsewhere and not conditional and not caught and spelled in ADMIN_ROUTES:forwarded.add(spelled)
            if not elsewhere and not conditional and not caught and matches(GOOGLE_REPAIR):repair=True
    return {'admin_forwarding':set(ADMIN_ROUTES)<=forwarded,'google_repair_forwarding':repair}


def prepare(target, *, expected_root, environment=None):
    root=git_root(target,expected_root)
    # D-116's value is refused wherever it is present (its relaxation ended with 2.0.0-rc.2, RD-72).
    refuse_development_hosting(os.environ if environment is None else environment)
    release=verify(root/'appointment-system')
    checks=routing_checks(root)
    directory=root/'api'
    if directory.is_symlink():raise PackageError('Project entry directory links are forbidden.')
    directory.mkdir(exist_ok=True)
    missing=[]
    # Every existing entry is checked before anything is written, so a refusal changes nothing.
    for name,body in ENTRIES.items():
        path=directory/name
        if path.is_symlink():raise PackageError('Project entry point links are forbidden.')
        if path.exists():
            if not path.is_file() or path.read_bytes()!=body.encode():
                raise PackageError('Review and replace the existing host entry point explicitly.')
        else:missing.append(name)
    for name in missing:
        with (directory/name).open('xb') as handle:handle.write(ENTRIES[name].encode())
    return {'status':'created' if missing else 'existing','entry':'api/index.py','public_read_entry':'api/public-read.py',
            'openings_entry':'api/openings.py','release_digest':release['content_digest'],**checks}


if __name__=='__main__':
    import argparse,json
    parser=argparse.ArgumentParser(description='Prepare contained project entry points; no deployment or account change.')
    parser.add_argument('target',type=Path);parser.add_argument('--expected-root',required=True,type=Path)
    args=parser.parse_args()
    try:result=prepare(args.target,expected_root=args.expected_root)
    except NotGitRoot as error:raise SystemExit('Host preparation refused. '+str(error)) from None
    except (PackageError,OSError):raise SystemExit('Host preparation refused. Verify the project and review any existing entry point.') from None
    print(json.dumps(result,sort_keys=True))
