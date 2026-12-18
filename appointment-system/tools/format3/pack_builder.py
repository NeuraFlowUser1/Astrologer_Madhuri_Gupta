"""B2: a website's message pack (format 1) made from one plain words file, and the files its templates are registered with.

    python -m tools.messages build <words.json> --site <origin> [--out <folder>]

The words file (`words-1`, the shape `default-words.json` shows) holds, per kind, its recipient, grid row, channels and
the state keys its words depend on, and for each channel and language the words of each part. A line that starts with
conditions (`?booker|`, `?!meet,!phone,!visit|`, the pack's own line marks) is kept only in the states where they all
hold; a fact row, a button or a link may carry the same conditions in `if`. `[brand]` is the website's name in that
language. The builder makes every state of every kind (the product of its state keys, less the states the booking's
own rules never allow), resolves the words of each, and writes each distinct part once as a template keyed by its words,
exactly as `message_pack.parse` recomputes them; the email's plain text keeps the words file's blocks. A words file
without `links.myBooking` gets no line, fact or button that uses the private link.

Then it checks every message against the pack's limits (WhatsApp 700 characters to a visitor and 1,024 to her, its
header, footer and buttons; SMS parts by encoding, at most `smsGaps` values; the email preview), and that no WhatsApp or
SMS body starts or ends with a value, then the whole pack with `message_pack.parse`. The same words and origin give
byte-identical files: the pack in canonical JSON, Meta's WhatsApp submissions with a sample for every `{{n}}`, the SMS
registry's list with `{#var#}`, and the approved-ids sheet that `python -m tools.messages ids` reads once filled in.

Shared with `words.py` (the converter's English email pack for moved websites): the template key, the gap list and the
pack digest, so both make templates the same way.
"""
from collections.abc import Mapping
import csv
from dataclasses import dataclass
import hashlib
import io
import json
import re

from appointment_system import message_pack as mp

FORMAT = 'words-1'
WORDS_KEYS = frozenset(('format', 'notes', 'languages', 'brand', 'officer', 'people', 'courses', 'links', 'smsLinks',
                        'limits', 'vars', 'samples', 'formats', 'cal', 'foot', 'mailFoot', 'kinds'))
KIND_KEYS = frozenset(('to', 'grid', 'channels', 'states', 'languages', 'whatsapp', 'sms', 'email'))
EMAIL_PARTS = ('subject', 'preview', 'heading', 'lead', 'facts', 'button', 'after', 'links', 'attach', 'foot')
WHATSAPP_PARTS = ('header', 'body', 'footer', 'buttons')
# The names each state key can take; `meeting` also has none (the website's own arrangement).
CHOICES = {'pay': ('online', 'direct'), 'other': ('self', 'other'), 'birth': ('birth', 'nobirth'),
           'course': ('course', 'nocourse'), 'meeting': ('meet', 'phone', 'visit', ''),
           'form': ('account+refused', 'account+nokeys', 'account+mismatch', 'meetwait', 'daylimit')}
# States the booking's and the interest's own rules never make (build map §3.2: the booker and the guardian only when
# the booking is for someone else; topics only with a course): (name, the name it needs), when both keys are listed.
IMPLIES = (('booker', 'other'), ('minor', 'other'), ('topics', 'course'))
# Meta's template language per pack language. Meta has no Hinglish code; Hinglish is Hindi written in Latin letters,
# so its templates are submitted as Hindi (`hi`), Meta's one Hindi code (supported-languages page, read 15 Dec 2026).
META_LANGUAGE = {'en': 'en', 'hi': 'hi', 'hi-Latn': 'hi'}
FILLER = {'en': 'a', 'hi': 'क', 'hi-Latn': 'a'}
GAP = mp.GAP
PACK_FILE = 'message-pack.json'
WHATSAPP_FILE = 'whatsapp-templates.json'
SMS_FILE = 'sms-templates.csv'
IDS_FILE = 'approved-ids.csv'


class WordsInvalid(ValueError):
    """The words file cannot make a pack; `where` names the first place found."""

    def __init__(self, where):
        super().__init__('words_invalid')
        self.where = where


@dataclass(frozen=True)
class Built:
    pack: dict
    files: dict  # file name -> bytes


# ---------- shared with words.py ----------
def template_key(kind: str, channel: str, language: str, part: str, text: str, digest: str | None = None) -> str:
    """`<kind>.<channel>.<language>.<12 hex>`: sha256 of the part and its words (a WhatsApp body: and its digest)."""
    seed = part + '\n' + text + ('\n' + str(digest) if digest is not None else '')
    return '.'.join((kind, channel, language, hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]))


def gap_list(text: str) -> list:
    """Each value name once, in order of first use."""
    return mp.gaps_of(text)


def finished(body: Mapping) -> dict:
    """The pack with its digest (sha256 of its canonical JSON without the digest)."""
    pack = dict(body)
    pack.pop('digest', None)
    pack['digest'] = mp.pack_digest(pack)
    return pack


def template(kind, channel, part, language, text, links, *, items=None, reply=None, digest=None):
    """One template: key, gaps, submit form and submit digest, recomputed from its words as `parse` does."""
    item = {'kind': kind, 'channel': channel, 'part': part, 'language': language, 'text': text, 'gaps': None,
            'items': items, 'submit': None, 'submit_digest': None, 'reply': reply if channel == 'email' else None}
    item['gaps'] = mp._expected_gaps(item, links)
    if channel == 'sms':
        item['submit'] = mp.submit_form(text, 'sms')
        item['submit_digest'] = hashlib.sha256(item['submit'].encode('utf-8')).hexdigest()
    elif channel == 'whatsapp':
        item['submit'] = mp.submit_form(text, 'wa')
        item['submit_digest'] = digest if part == 'body' else None
    key = template_key(kind, channel, language, part, text, digest if channel == 'whatsapp' and part == 'body' else None)
    return key, item


# ---------- reading the words file ----------
def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise WordsInvalid('duplicate key')
        found[key] = value
    return found


def _no_number(name):
    raise WordsInvalid('number')


def read_words(raw: bytes) -> dict:
    """A words file: strict UTF-8 JSON (no BOM, no repeated key, integers only)."""
    if raw.startswith(b'\xef\xbb\xbf'):
        raise WordsInvalid('file')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique, parse_float=_no_number,
                          parse_constant=_no_number)
    except (UnicodeError, ValueError) as error:
        if isinstance(error, WordsInvalid):
            raise
        raise WordsInvalid('file') from None


def _need(ok, where):
    if not ok:
        raise WordsInvalid(where)


def _per_language(value, languages, where):
    """A words value: one text for every language, or a map with exactly the file's languages."""
    if isinstance(value, str):
        return {lang: value for lang in languages}
    _need(isinstance(value, Mapping) and set(value) >= set(languages)
          and all(isinstance(value[lang], str) for lang in languages), where)
    return {lang: value[lang] for lang in languages}


def site_origin(site: str) -> str:
    _need(isinstance(site, str) and re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?', site), 'site')
    return site


def _links(raw, languages, origin):
    """Each link per language; a value starting with `/` is a page of the website (`/` alone: the website itself)."""
    _need(isinstance(raw, Mapping) and raw, 'links')
    out = {}
    for name, value in raw.items():
        _need(isinstance(name, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9]{0,39}', name), 'links')
        per = _per_language(value, languages, 'links.' + name)
        out[name] = {lang: (origin if text == '/' else origin + text if text.startswith('/') else text)
                     for lang, text in per.items()}
    return out


# ---------- states ----------
def states_of(kind_states) -> list:
    """Every state a kind's messages can be in, as the booleans `message_pack.holds` reads."""
    combos = [{}]
    for key in kind_states:
        options = CHOICES.get(key, (key, ''))
        combos = [dict(done, **{key: option}) for done in combos for option in options]
    out = []
    for combo in combos:
        state = {}
        for key, option in combo.items():
            if key == 'pay':
                state['pay'] = option
            elif key == 'meeting':
                state['meeting'] = mp.MEETING_NAMES.get(option)
            elif key == 'form':
                state['form'] = option.split('+')[-1]
            elif key in ('other', 'birth', 'course'):
                state[key] = option == CHOICES[key][0]
            else:
                state[key] = option == key
        if all(not (name in kind_states and needed in kind_states and state.get(name) and not state.get(needed))
               for name, needed in IMPLIES):
            out.append(state)
    return out


def _holds(condition, state) -> bool:
    return condition is None or mp.all_hold(condition, state)


def _uses_link(text) -> bool:
    return any(name in mp.LINK_GAPS for name in GAP.findall(text or ''))


def _resolve(text, state, brand, linked):
    """A part's words in one state: lines whose conditions fail dropped, `[brand]` written in; '' when nothing is left.
    Without `links.myBooking`, a line using the private link is dropped."""
    lines = [] if text is None else str(text).split('\n')
    if not linked:
        lines = [line for line in lines if not _uses_link(line)]
    return mp.keep_lines('\n'.join(lines), state).replace('[brand]', brand)


def _items(raw, state, brand, links, linked, where):
    """Conditional items (facts, buttons, links): those whose `if` holds, `[brand]` written in."""
    _need(isinstance(raw, list), where)
    kept = []
    for item in raw:
        _need(isinstance(item, Mapping) and isinstance(item.get('if', ''), str), where)
        if not _holds(item.get('if'), state):
            continue
        if 'u' in item:
            _need(item['u'] in links or (item['u'] == 'myBooking' and not linked), where)
            if item['u'] == 'myBooking' and not linked:
                continue
            kept.append({'t': item['t'].replace('[brand]', brand), 'u': item['u']})
        else:
            if not linked and _uses_link(item.get('v')):
                continue
            kept.append({'k': item['k'].replace('[brand]', brand), 'v': item['v'].replace('[brand]', brand),
                         'num': item.get('num', False) is True})
    return kept


# ---------- making the messages ----------
class _Maker:
    def __init__(self, words, origin):
        self.languages = tuple(words['languages'])
        self.links = _links(words['links'], self.languages, origin)
        self.linked = 'myBooking' in self.links
        self.brand = _per_language(words['brand'], self.languages, 'brand')
        self.templates, self.index = {}, {}

    def add(self, key, item):
        self.templates[key] = item
        return key

    def whatsapp(self, kind, language, words, state):
        brand = self.brand[language]
        _need(isinstance(words, Mapping) and set(words) <= set(WHATSAPP_PARTS), kind + '.whatsapp.' + language)
        header = _resolve(words.get('header'), state, brand, self.linked)
        body = _resolve(words.get('body'), state, brand, self.linked)
        footer = _resolve(words.get('footer'), state, brand, self.linked)
        _need(header and body and footer, kind + '.whatsapp.' + language)
        buttons = _items(words.get('buttons', []), state, brand, self.links, self.linked,
                         kind + '.whatsapp.' + language + '.buttons')
        unit = {'body': mp.submit_form(body, 'wa'),
                'buttons': [[x['t'], mp.submit_form(self.links[x['u']][language], 'wa')] for x in buttons],
                'footer': mp.submit_form(footer, 'wa'), 'header': mp.submit_form(header, 'wa')}
        digest = hashlib.sha256(mp.canonical(unit)).hexdigest()
        keys = [self.add(*template(kind, 'whatsapp', 'header', language, header, self.links)),
                self.add(*template(kind, 'whatsapp', 'body', language, body, self.links, digest=digest)),
                self.add(*template(kind, 'whatsapp', 'footer', language, footer, self.links))]
        if buttons:
            keys.append(self.add(*template(kind, 'whatsapp', 'buttons', language, '\n'.join(x['t'] for x in buttons),
                                           self.links, items=buttons)))
        return keys

    def sms(self, kind, language, words, state):
        _need(isinstance(words, str), kind + '.sms.' + language)
        body = _resolve(words, state, self.brand[language], self.linked)
        _need(body and '\n' not in body, kind + '.sms.' + language)
        return [self.add(*template(kind, 'sms', 'body', language, body, self.links))]

    def email(self, kind, language, words, state, reply):
        where = kind + '.email.' + language
        brand = self.brand[language]
        _need(isinstance(words, Mapping) and set(words) <= set(EMAIL_PARTS)
              and {'subject', 'heading', 'foot'} <= set(words), where)
        texts = {part: _resolve(words.get(part), state, brand, self.linked)
                 for part in ('subject', 'preview', 'heading', 'lead', 'after', 'attach')}
        texts['preview'] = texts['preview'] or texts['heading'].split('\n')[0]
        _need(texts['subject'] and texts['heading'], where)
        groups = words.get('facts', [])
        _need(isinstance(groups, list) and all(isinstance(g, list) for g in groups), where + '.facts')
        facts = [kept for kept in (_items(g, state, brand, self.links, self.linked, where + '.facts') for g in groups)
                 if kept]
        button = _items([words['button']] if 'button' in words else [], state, brand, self.links, self.linked,
                        where + '.button')
        anchors = _items(words.get('links', []), state, brand, self.links, self.linked, where + '.links')
        _need(isinstance(words['foot'], list) and words['foot'], where + '.foot')
        foot = [line for line in (_resolve(x, state, brand, self.linked) for x in words['foot']) if line]
        _need(foot, where + '.foot')
        keys = []

        def put(part, text, items=None):
            keys.append(self.add(*template(kind, 'email', part, language, text, self.links, items=items, reply=reply)))
        for part in ('subject', 'preview', 'heading', 'lead'):
            if texts[part]:
                put(part, texts[part])
        rows = [item for group in facts for item in group]
        if rows:
            put('facts', '\n'.join(x['k'] + ': ' + x['v'] for x in rows), rows)
        if button:
            put('button', button[0]['t'], button)
        for part in ('after',):
            if texts[part]:
                put(part, texts[part])
        if anchors:
            put('links', '\n'.join(x['t'] for x in anchors), anchors)
        if texts['attach']:
            put('attach', texts['attach'])
        put('foot', '\n'.join(foot), foot)
        if len(facts) > 1:
            # The plain text keeps the blocks: one blank line between each kind of fact (more than one group).
            blocks = [texts['heading'], texts['lead']] + ['\n'.join(x['k'] + ': ' + x['v'] for x in group)
                                                          for group in facts]
            blocks += [x['t'] + ': ' + self.links[x['u']][language] for x in button]
            blocks += [texts['after']] + [x['t'] + ': ' + self.links[x['u']][language] for x in anchors]
            blocks += [texts['attach'], '\n'.join(foot)]
            put('plain', '\n\n'.join(block for block in blocks if block))
        return keys

    def kind(self, kind_id, entry):
        where = 'kinds.' + kind_id
        _need(isinstance(entry, Mapping) and set(entry) <= KIND_KEYS
              and {'to', 'grid', 'channels', 'states'} <= set(entry), where)
        _need(entry['to'] in ('visitor', 'her', 'team') and entry['grid'] in mp.GRIDS, where + '.to')
        channels, states = entry['channels'], entry['states']
        _need(isinstance(channels, list) and channels and channels == [c for c in mp.CHANNELS if c in channels]
              and len(set(channels)) == len(channels), where + '.channels')
        _need(isinstance(states, list) and len(set(states)) == len(states) and all(s in mp.STATE_KEYS for s in states),
              where + '.states')
        languages = entry.get('languages', list(self.languages))
        _need(isinstance(languages, list) and languages and all(lang in self.languages for lang in languages),
              where + '.languages')
        spec = mp.Kind(kind_id, entry['to'], tuple(channels), entry['grid'], tuple(states))
        reply = 'her' if entry['to'] == 'visitor' and kind_id not in ('code', 'lookupCode') else 'none'
        for channel in channels:
            words = entry.get(channel)
            _need(isinstance(words, Mapping), where + '.' + channel)
            for language in [lang for lang in self.languages if lang in languages]:
                _need(language in words, where + '.' + channel + '.' + language)
                for state in states_of(states):
                    key = '|'.join((kind_id, channel, language, mp.state_key(spec, state)))
                    if channel == 'whatsapp':
                        self.index[key] = self.whatsapp(kind_id, language, words[language], state)
                    elif channel == 'sms':
                        self.index[key] = self.sms(kind_id, language, words[language], state)
                    else:
                        self.index[key] = self.email(kind_id, language, words[language], state, reply)
        return {'id': kind_id, 'to': entry['to'], 'channels': list(channels), 'grid': entry['grid'],
                'states': list(states)}


def _vars(raw):
    _need(isinstance(raw, Mapping) and raw, 'vars')
    out = []
    for name in sorted(raw):
        entry = raw[name]
        _need(isinstance(entry, Mapping) and set(entry) <= {'len', 'waCut', 'alt'} and 'len' in entry, 'vars.' + name)
        out.append({'name': name, 'len': entry['len'], 'waCut': entry.get('waCut'), 'alt': entry.get('alt', {})})
    return out


def make_pack(words: Mapping, site: str) -> dict:
    """The pack (format 1) for one website, from its words file and its origin."""
    origin = site_origin(site)
    _need(isinstance(words, Mapping) and set(words) == WORDS_KEYS and words['format'] == FORMAT, 'keys')
    languages = words['languages']
    _need(isinstance(languages, list) and languages and len(set(languages)) == len(languages)
          and all(lang in mp.LANGUAGES for lang in languages) and 'en' in languages, 'languages')
    maker = _Maker(words, origin)
    kinds = words['kinds']
    _need(isinstance(kinds, Mapping) and kinds, 'kinds')
    made = [maker.kind(kind_id, entry) for kind_id, entry in kinds.items()]
    cal = words['cal']
    _need(isinstance(cal, Mapping) and all(lang in cal for lang in languages), 'cal')
    for language in languages:
        parts = cal[language]
        _need(isinstance(parts, Mapping) and set(parts) == set(mp.PARTS['calendar']), 'cal.' + language)
        resolved = {part: parts[part].replace('[brand]', maker.brand[language]) for part in mp.PARTS['calendar']}
        maker.index['cal|calendar|' + language + '|-'] = [
            maker.add(*template('cal', 'calendar', part, language, resolved[part], maker.links))
            for part in mp.PARTS['calendar']]
    officer = words['officer']
    _need(isinstance(officer, Mapping) and set(officer) == {'name', 'email'}, 'officer')
    mail_foot = words['mailFoot']
    _need(isinstance(mail_foot, Mapping) and all(lang in mail_foot for lang in languages), 'mailFoot')
    formats = words['formats']
    _need(isinstance(formats, Mapping) and all(lang in formats for lang in languages), 'formats')
    body = {'format': 1, 'site': origin, 'brand': maker.brand, 'languages': list(languages), 'kinds': made,
            'templates': dict(sorted(maker.templates.items())), 'index': dict(sorted(maker.index.items())),
            'vars': _vars(words['vars']), 'formats': {lang: formats[lang] for lang in languages},
            'people': words['people'], 'facts': {'officer': _per_language(officer['name'], languages, 'officer'),
                                                 'officerEmail': officer['email']},
            'courses': words['courses'], 'links': maker.links, 'smsLinks': words['smsLinks'],
            'limits': words['limits'],
            'cal': {lang: {part: cal[lang][part].replace('[brand]', maker.brand[lang]) for part in mp.PARTS['calendar']}
                    for lang in languages},
            'foot': {lang: text.replace('[brand]', maker.brand[lang])
                     for lang, text in _per_language(words['foot'], languages, 'foot').items()},
            'mailFoot': {lang: {k: v.replace('[brand]', maker.brand[lang]) for k, v in mail_foot[lang].items()}
                         for lang in languages},
            'registered': {}}
    known = {item['name'] for item in body['vars']}
    for key, item in body['templates'].items():
        for name in item['gaps']:
            _need(name in known, 'vars.' + name)
    return finished(body)


# ---------- limits ----------
def _longest(pack, kind, template_text, channel, language, state, *, cut_wa=False):
    """The message at its longest: every value at the length the renderer allows it in this state and channel."""
    fill = FILLER[language]
    small = pack['limits']['smsValue']
    variables = {v['name']: v for v in pack['vars']}

    def size(name):
        var = variables[name]
        length = var['len']
        for names, alt in var['alt'].items():
            if mp.all_hold(names, state):
                length = alt
        if cut_wa and var['waCut']:
            length = min(length, var['waCut'])
        if channel == 'sms':
            length = min(length, small)
        return length
    return GAP.sub(lambda m: fill * size(m.group(1)), template_text)


def _edge_gap(text) -> bool:
    stripped = text.strip()
    return bool(re.match(r'\{[A-Za-z0-9_]+\}', stripped) or re.search(r'\{[A-Za-z0-9_]+\}\Z', stripped))


def limit_problems(pack: Mapping) -> list:
    """Every message of the pack checked against its limits; each problem names the index entry and the limit."""
    limits = pack['limits']
    kinds = {k['id']: mp.Kind(k['id'], k['to'], tuple(k['channels']), k['grid'], tuple(k['states']))
             for k in pack['kinds']}
    problems = []
    for entry, keys in pack['index'].items():
        kind_id, channel, language, key = entry.split('|')
        if kind_id == 'cal':
            continue
        kind = kinds[kind_id]
        state = mp.state_from_key(kind, key)
        parts = {pack['templates'][k]['part']: pack['templates'][k] for k in keys}

        def problem(what):
            problems.append(entry + ': ' + what)
        if channel == 'whatsapp':
            head, body, foot = parts['header'], parts['body'], parts['footer']
            buttons = parts['buttons']['items'] if 'buttons' in parts else []
            if mp.js_len(_longest(pack, kind, head['text'], 'wa', language, state, cut_wa=True)) > limits['waHead']:
                problem('waHead')
            if len(head['gaps']) > limits['waHeadGaps']:
                problem('waHeadGaps')
            if foot['gaps'] or mp.js_len(foot['text']) > limits['waFoot']:
                problem('waFoot')
            if len(buttons) > limits['waBtns'] or any(mp.js_len(x['t']) > limits['waBtn'] for x in buttons):
                problem('waBtn')
            most = limits['waVisitor'] if kind.to == 'visitor' else limits['waHer']
            if mp.js_len(_longest(pack, kind, body['text'], 'wa', language, state, cut_wa=True)) > min(most, 1024):
                problem('waVisitor' if kind.to == 'visitor' else 'waHer')
            if _edge_gap(body['text']) or re.search(r'\}[ \t]*\{', body['text']):
                problem('body value at an edge')
        elif channel == 'sms':
            body = parts['body']
            longest = mp.NB.sub(' ', _longest(pack, kind, body['text'], 'sms', language, state))
            if len(body['gaps']) > limits['smsGaps']:
                problem('smsGaps')
            if not mp.sms_fits(limits, language, longest):
                problem(mp.SMS_PART_LIMITS[language])
            if _edge_gap(body['text']):
                problem('body value at an edge')
        else:
            if mp.js_len(_longest(pack, kind, parts['preview']['text'], 'email', language, state)) > limits['mailPre']:
                problem('mailPre')
            if mp.js_len(_longest(pack, kind, parts['subject']['text'], 'email', language, state)) > 200:
                problem('subject')
    return problems


# ---------- the registration files ----------
def _sample(words, language, name):
    samples = words['samples'].get(language, {})
    value = samples.get(name) if isinstance(samples, Mapping) else None
    _need(isinstance(value, str) and value, 'samples.' + language + '.' + name)
    return value


def _meta_name(key):
    kind, _, language, short = key.split('.')
    snake = re.sub(r'([A-Z])', lambda m: '_' + m.group(1).lower(), kind)
    return snake + '_' + language.replace('-', '').lower() + '_' + short[:8]


def registration_files(pack: Mapping, words: Mapping) -> dict:
    """Meta's WhatsApp submissions (through MSG91), the SMS registry's list, and the approved-ids sheet."""
    templates, index = pack['templates'], pack['index']
    submissions, sms_rows, ids_rows, seen = [], [], [], set()
    for entry in sorted(index):
        keys = index[entry]
        parts = {templates[k]['part']: (k, templates[k]) for k in keys}
        if 'body' not in parts or entry.split('|')[1] not in ('whatsapp', 'sms'):
            continue
        key, body = parts['body']
        if key in seen:
            continue
        seen.add(key)
        language = body['language']
        if body['channel'] == 'whatsapp':
            head, foot = parts['header'][1], parts['footer'][1]
            buttons = parts['buttons'][1]['items'] if 'buttons' in parts else []
            meta_buttons = []
            for item in buttons:
                address = pack['links'][item['u']][language]
                names = gap_list(address)
                meta_buttons.append({'type': 'URL', 'text': item['t'], 'url': mp.submit_form(address, 'wa'),
                                     'example': [address.replace('{' + names[0] + '}', _sample(words, language, names[0]))]
                                     if names else []})
            submissions.append({'pack_template_key': key, 'name': _meta_name(key), 'language': META_LANGUAGE[language],
                                'category': 'UTILITY', 'submit_digest': body['submit_digest'],
                                'header': {'text': head['submit'], 'example': [_sample(words, language, n)
                                                                               for n in head['gaps']]},
                                'body': {'text': body['submit'], 'example': [_sample(words, language, n)
                                                                             for n in body['gaps']]},
                                'footer': foot['submit'], 'buttons': meta_buttons})
            ids_rows.append([key, body['submit_digest'], _meta_name(key), META_LANGUAGE[language], ''])
        else:
            sms_rows.append([key, language, body['submit_digest'], body['submit'],
                             ' | '.join(_sample(words, language, n) for n in body['gaps'])])
            ids_rows.append([key, body['submit_digest'], '', '', ''])

    def sheet(header, rows):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator='\n')
        writer.writerow(header)
        writer.writerows(rows)
        return out.getvalue().encode('utf-8')
    return {WHATSAPP_FILE: (json.dumps(submissions, ensure_ascii=False, indent=1, sort_keys=True) + '\n').encode('utf-8'),
            SMS_FILE: sheet(['pack_template_key', 'language', 'submit_digest', 'content', 'sample_values'], sms_rows),
            IDS_FILE: sheet(['pack_template_key', 'submit_digest', 'name', 'language', 'flow_id'], ids_rows)}


def build(words: Mapping, site: str) -> Built:
    """The pack and its registration files; raises WordsInvalid naming the first problem."""
    pack = make_pack(words, site)
    problems = limit_problems(pack)
    if problems:
        raise WordsInvalid('limits: ' + problems[0])
    try:
        mp.parse(pack)
    except mp.PackInvalid as error:
        raise WordsInvalid('pack: ' + error.where) from None
    files = {PACK_FILE: mp.canonical(pack) + b'\n'}
    files.update(registration_files(pack, words))
    return Built(pack, files)


__all__ = ['build', 'make_pack', 'limit_problems', 'registration_files', 'read_words', 'states_of', 'template',
           'template_key', 'gap_list', 'finished', 'site_origin', 'Built', 'WordsInvalid', 'META_LANGUAGE']
