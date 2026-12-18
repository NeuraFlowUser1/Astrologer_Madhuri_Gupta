"""Checks over the migration files themselves (chunk 02 build map 09 section 11; gains contract `docs/format-3-gains.md`
sections 12 and 13), shared by `test_migration_ownership` and the upgrade proofs.

- `functions(text)`: every function a migration file creates, by name, with its whole statement (`CREATE [OR REPLACE]
  FUNCTION appointment_system.<name>(...)` up to the end of its dollar-quoted body).
- `dropped(numbers)`: every table, view, function or type the named files drop.
- `prosrc_findings(value)`: on a database migrated to the last file, the function bodies that name an object 061 to the
  last file dropped (and nothing re-made under that name), or call a schema function (or name a table) that does not
  exist. `value` runs
  one statement and answers its JSON. Comments and string literals are left out of the search: an answer code such as
  `plug_shut` is a word in a string, not a call.
"""
from pathlib import Path
import re

MIGRATIONS = Path(__file__).resolve().parents[1] / 'engine' / 'appointment_system' / 'migrations'
CREATE = re.compile(r'CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+appointment_system\.(\w+)\s*\(', re.IGNORECASE)
DOLLAR = re.compile(r'\$(\w*)\$')
DROP = re.compile(r'DROP\s+(?:FUNCTION|TABLE|VIEW|TYPE|SEQUENCE|MATERIALIZED\s+VIEW)\s+(?:IF\s+EXISTS\s+)?([^;]*);',
                  re.IGNORECASE)
NAME = re.compile(r'appointment_system\.(\w+)')
COMMENT = re.compile(r'--[^\n]*')
LITERAL = re.compile(r"'(?:[^']|'')*'")
# 064 section 6a's one written exception: `journal_provider_event` (049) reads a JSON member named `provider_accounts`
# (the payment provider's accounts), which is not the dropped table.
EXCEPTIONS = frozenset({('journal_provider_event', 'provider_accounts')})
CALL = re.compile(r'(?<![A-Za-z0-9_$.])appointment_system\.(\w+)\s*\(')


def path(number):
    """The one migration file numbered `number` (three digits)."""
    found = sorted(MIGRATIONS.glob(number + '_*.sql'))
    if len(found) != 1:
        raise AssertionError('Exactly one migration numbered ' + number + ' was expected.')
    return found[0]


def functions(text):
    """{name: [statement, ...]} for every function the text creates, in order."""
    found = {}
    for match in CREATE.finditer(text):
        opening = DOLLAR.search(text, match.end())
        if opening is None:
            raise AssertionError('A function without a dollar-quoted body: ' + match.group(1))
        closing = text.find(opening.group(0), opening.end())
        if closing < 0:
            raise AssertionError('An unclosed function body: ' + match.group(1))
        found.setdefault(match.group(1), []).append(text[match.start():closing + len(opening.group(0))])
    return found


def created(number):
    return functions(path(number).read_text())


def dropped(numbers):
    names = set()
    for number in numbers:
        for statement in DROP.finditer(COMMENT.sub('', path(number).read_text())):
            names.update(NAME.findall(statement.group(1)))
    return names


def code(source):
    """A function body without its comments and string literals."""
    return LITERAL.sub("''", COMMENT.sub('', source))


DOLLAR_TAG = re.compile(r'\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$')


def strip_comments(text):
    """A migration file's text without its top-level comments (`-- ...` to the end of the line, `/* ... */` nested),
    each line ending kept. String literals (`'...'`, `E'...'`), quoted names (`"..."`) and dollar-quoted bodies are kept
    whole, comments inside a body included: they are stored with the function. RD-73: from session 07, migrations 069
    onwards may change in these comments only."""
    out, i, size = [], 0, len(text)
    while i < size:
        char = text[i]
        if text.startswith('--', i):
            end = text.find('\n', i)
            i = size if end < 0 else end
        elif text.startswith('/*', i):
            depth, i = 1, i + 2
            while depth:
                if i >= size:
                    raise AssertionError('An unclosed block comment.')
                if text.startswith('/*', i):
                    depth, i = depth + 1, i + 2
                elif text.startswith('*/', i):
                    depth, i = depth - 1, i + 2
                else:
                    if text[i] == '\n':
                        out.append('\n')
                    i += 1
        elif char in '\'"':
            backslash = char == "'" and i > 0 and text[i - 1] in 'Ee' and (i < 2 or not (text[i - 2].isalnum() or text[i - 2] in '_$'))
            j = i + 1
            while True:
                if j >= size:
                    raise AssertionError('An unclosed quote.')
                if backslash and text[j] == '\\':
                    j += 2
                elif text[j] == char:
                    if text.startswith(char * 2, j):
                        j += 2
                    else:
                        break
                else:
                    j += 1
            out.append(text[i:j + 1])
            i = j + 1
        elif char == '$' and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in '_$')) and DOLLAR_TAG.match(text, i):
            tag = DOLLAR_TAG.match(text, i).group(0)
            end = text.find(tag, i + len(tag))
            if end < 0:
                raise AssertionError('An unclosed dollar-quoted body.')
            out.append(text[i:end + len(tag)])
            i = end + len(tag)
        else:
            out.append(char)
            i += 1
    return ''.join(out)


def prosrc_findings(value, first='061'):
    """Every function body of the schema that names a dropped object or calls a missing schema function."""
    last = max(p.name[:3] for p in MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
    numbers = ['%03d' % n for n in range(int(first), int(last) + 1)]
    bodies = value("SELECT coalesce(jsonb_agg(jsonb_build_array(p.oid::regprocedure::text,p.prosrc) ORDER BY 1),'[]') "
                   "FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.prolang IN "
                   "(SELECT oid FROM pg_language WHERE lanname IN ('plpgsql','sql'));")
    existing = set(value("SELECT coalesce(jsonb_agg(DISTINCT n),'[]') FROM (SELECT proname n FROM pg_proc WHERE "
                         "pronamespace='appointment_system'::regnamespace UNION SELECT relname FROM pg_class WHERE "
                         "relnamespace='appointment_system'::regnamespace UNION SELECT typname FROM pg_type WHERE "
                         "typnamespace='appointment_system'::regnamespace) x;"))
    gone = sorted(dropped(numbers) - existing)
    findings = []
    for name, source in bodies:
        body = code(source)
        for word in gone:
            if (name.split('(')[0].rsplit('.', 1)[-1], word) in EXCEPTIONS:
                continue
            if re.search(r'(?<![A-Za-z0-9_$])' + word + r'(?![A-Za-z0-9_$])', body):
                findings.append(name + ' names the dropped ' + word)
        # A table's column list (`INSERT INTO appointment_system.t(...)`) looks like a call: every name must exist.
        for called in sorted(set(CALL.findall(body)) - existing):
            findings.append(name + ' calls the missing appointment_system.' + called)
    return findings
