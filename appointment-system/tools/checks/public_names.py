"""The names search (RD-41, RD-62, RD-73): no file of the package names the team, a client or a full folder location.

One implementation for every caller: the move tool (`tools/install/move.py`, over the files it writes) and this
command, which searches the contents and the paths of every file in the package's inventory
(`tools/install/package.py`) plus `release.json`. It runs at the seal, in the commit script after the seal and before
every copy of the package goes to a website's public repository.

The names are never in this package. They come from the team's private list (`--names`, or the environment value
`BOOKING_NAMES_FILE`): one regular expression per line, matched without regard to case; blank lines and lines starting
with `#` are ignored. Its exceptions come from a second private file (`--allowed`): a tab-separated table with the
columns `path`, `string`, `count` and `ruling`, a header line first, `#` lines ignored. A hit is the stretch of one line
that the patterns match (overlapping matches join into one stretch); it passes only when its file and its exact text
are on the table with exactly the number of times found. A row whose count no longer matches fails too, so the table
never keeps a stale exception. The built-in patterns below catch a full folder location (rule 9.7) in any file.

    python -m tools.checks.public_names --names <file> --allowed <file> [--root <package folder>]

The answer is one JSON line: `{"status": "clean", "files": n}`, or `{"status": "names_found", ...}` with each hit's
path, text and count (exit status 1). The text is printed only to the terminal that asked.
"""
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

from ..install import package

# Rule 9.7: a full folder location on a person's computer (a home folder, a mounted drive, a Windows drive letter or
# the Windows view of a Linux system). A relative path inside the project never matches.
LOCATIONS = (
    r'(?<![\w.~$-])/(?:home|Users)/[^\s/\'"`)]+',
    r'(?<![\w.~$-])/mnt/[a-z](?:/|\b)',
    r'(?<![\w$.\\])[A-Za-z]:(?:\\\\?|/)(?=[\w .\'-])',
    r'\\\\wsl(?:\$|\.localhost)',
)
HEADER = ('path', 'string', 'count', 'ruling')


class NamesError(ValueError):
    """A names list or an exception table that cannot be read as described above."""


def _lines(path):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeError) as error:
        raise NamesError(f'{path}: cannot be read') from error
    return [(number, line.rstrip('\r')) for number, line in enumerate(text.split('\n'), 1)
            if line.strip() and not line.lstrip().startswith('#')]


def load_names(path):
    """The private list's patterns, compiled; each line one regular expression, case ignored."""
    patterns = []
    for number, line in _lines(path):
        try:
            patterns.append(re.compile(line.strip(), re.IGNORECASE))
        except re.error as error:
            raise NamesError(f'{path}:{number}: not a regular expression ({error})') from None
    if not patterns:
        raise NamesError(f'{path}: holds no name')
    return patterns


def load_allowed(path):
    """{(path, text): (count, ruling)} from the exception table."""
    rows = _lines(path)
    if not rows or tuple(rows[0][1].split('\t')) != HEADER:
        raise NamesError(f'{path}: the first line must be the header ' + '\\t'.join(HEADER))
    allowed = {}
    for number, line in rows[1:]:
        cells = line.split('\t')
        if len(cells) != 4 or not cells[0] or not cells[1] or not re.fullmatch(r'[1-9][0-9]*', cells[2]) or not cells[3]:
            raise NamesError(f'{path}:{number}: a row is path, string, count (1 or more) and ruling, tab-separated')
        key = (cells[0], cells[1])
        if key in allowed:
            raise NamesError(f'{path}:{number}: the same path and string twice')
        allowed[key] = (int(cells[2]), cells[3])
    return allowed


def _stretches(line, patterns):
    """The texts of one line that the patterns match, overlapping matches joined."""
    spans = sorted((match.start(), match.end()) for pattern in patterns for match in pattern.finditer(line)
                   if match.end() > match.start())
    joined = []
    for start, end in spans:
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([start, end])
    return [line[start:end] for start, end in joined]


def names_search(files, patterns):
    """{file: [line numbers with a hit]}; the hits' text is never kept (the move tool's report, RD-41)."""
    hits = {}
    for name, body in files.items():
        lines = [number for number, line in enumerate(body.decode('utf-8', 'replace').splitlines(), 1)
                 if any(p.search(line) for p in patterns)]
        if lines:
            hits[name] = lines
    return hits


def hits(files, patterns):
    """Counter{(file, text): times}: every stretch found in each file's path and in each line of its contents."""
    found = Counter()
    for name, body in files.items():
        for line in [name, *body.decode('utf-8', 'replace').splitlines()]:
            for text in _stretches(line, patterns):
                found[name, text] += 1
    return found


def package_files(root):
    """{path: bytes} for every file of the package's inventory, plus `release.json` when it is there."""
    root = Path(root)
    names = list(package.inventory(root))
    manifest = root / package.MANIFEST
    if manifest.is_file() and not manifest.is_symlink():
        names.append(package.MANIFEST)
    return {name: (root / name).read_bytes() for name in names}


def check(files, patterns, allowed):
    """Every hit not on the table with its exact count, and every table row whose count differs (a stale one too)."""
    found = hits(files, patterns)
    unexpected = [{'path': path, 'string': text, 'count': count, 'allowed': allowed.get((path, text), (0, ''))[0]}
                  for (path, text), count in sorted(found.items()) if allowed.get((path, text), (0, ''))[0] != count]
    stale = [{'path': path, 'string': text, 'count': 0, 'allowed': count}
             for (path, text), (count, _) in sorted(allowed.items()) if (path, text) not in found]
    return unexpected + stale


def main(arguments=None, environment=None):
    import argparse
    environment = os.environ if environment is None else environment
    parser = argparse.ArgumentParser(description='Search the package for names and full folder locations (RD-73).')
    parser.add_argument('--root', type=Path, default=Path(__file__).absolute().parents[2])
    parser.add_argument('--names', type=Path, default=environment.get('BOOKING_NAMES_FILE') or None,
                        help="the team's private names list (default: BOOKING_NAMES_FILE)")
    parser.add_argument('--allowed', type=Path, required=True, help='the exception table (path, string, count, ruling)')
    args = parser.parse_args(arguments)
    if args.names is None:
        parser.error('give --names or set BOOKING_NAMES_FILE')
    try:
        patterns = load_names(args.names) + [re.compile(item) for item in LOCATIONS]
        allowed = load_allowed(args.allowed)
        files = package_files(args.root)
    except (NamesError, package.PackageError) as error:
        print(json.dumps({'status': 'names_unreadable', 'reason': str(error)}))
        return 2
    problems = check(files, patterns, allowed)
    if problems:
        print(json.dumps({'status': 'names_found', 'files': len(files), 'problems': problems}, ensure_ascii=False))
        return 1
    print(json.dumps({'status': 'clean', 'files': len(files)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
