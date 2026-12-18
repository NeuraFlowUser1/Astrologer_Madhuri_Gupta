"""The message pack (format 1): every word a format-3 message carries, kept as settings.

The website makes the pack from its one message source (`message-content.js`, through
`tools/messages/export-pack.mjs`); the database keeps its revisions (`message_packs`,
053); this module checks a pack whole (`parse`) and makes the messages from it
(`render`). The pack holds every template already resolved by the website's own
register (C2): the engine never evaluates the content's conditions on words, it picks
the template of the message's state from the pack's index and fills its gaps. The
filling is a port of the website's `HV_MSG` toolbox (`flat`, `prep`, `fill`, `text`),
checked character by character against it by the parity run (plan §8.1 point 3).

Strings are measured as JavaScript measures them (UTF-16 code units), so a value is cut
at exactly the place the control room's screen cuts it.

Nothing here sends anything. A message that cannot be made raises `NotSendable` with
one of the outbox's `not_sent_reason` values; nothing falls back to other words.
"""
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

# ---------- the frozen names (message-content.js HV_MSG.CONDS; w.md §1.2, §1.4) ----------
CONDS = {'online': 'pay', 'direct': 'pay', 'self': 'other', 'other': 'other', 'birth': 'birth', 'nobirth': 'birth',
         'wa': 'wa', 'pair': 'pair', 'ask': 'ask', 'email': 'email', 'q': 'q', 'topics': 'topics', 'note': 'note',
         'account': 'form', 'refused': 'form', 'nokeys': 'form', 'mismatch': 'form', 'meetwait': 'form',
         'daylimit': 'form', 'course': 'course', 'nocourse': 'course',
         # Chunk 02 (G1): a booking's meeting kind; a pack kind listing the state key `meeting` picks its words by it.
         'meet': 'meeting', 'phone': 'meeting', 'visit': 'meeting',
         # Chunk 04 (B4, build map §3.5): `booker` holds when the booker's name is kept, `minor` when the guardian's
         # agreement is (SQL message_state, 080).
         'booker': 'booker', 'minor': 'minor'}
STATE_KEYS = ('pay', 'other', 'birth', 'wa', 'pair', 'ask', 'email', 'q', 'topics', 'note', 'form', 'course', 'meeting',
              'booker', 'minor')
# G1: each condition of `meeting` and the kind it names (SQL message_state, 065); `internal` holds none.
MEETING_NAMES = {'meet': 'google_meet', 'phone': 'phone', 'visit': 'in_person'}
# G1: the pack line that holds a kind's words, per language (formats.<language>.forms.<line>; SQL meeting_words_line).
MEETING_LINES = {'google_meet': 'meetingMeet', 'phone': 'meetingPhone', 'in_person': 'meetingVisit'}
# Chunk 04 (B2): the optional line of a booking whose kind is the website's own `internal` arrangement. No service
# lists `internal` in its `meetings`, so no pack is refused for lacking it; a pack without it gives such a booking
# no `{meeting}`, as before.
INTERNAL_LINE = 'meetingInternal'
# Chunk 04 (B4, build map §3.2): the booker's relation codes; `formats.<language>.relations` holds their words.
RELATIONS = ('parent', 'child', 'spouse', 'sibling', 'other_family', 'friend', 'ward')
FORMS = ('refused', 'nokeys', 'mismatch', 'meetwait', 'daylimit')
ACCOUNT_FORMS = ('refused', 'nokeys', 'mismatch')
LANGUAGES = ('en', 'hi', 'hi-Latn')  # chunk 04 (B1): Hinglish, Hindi in Latin letters (BCP 47)
CHANNELS = ('whatsapp', 'sms', 'email')
GRIDS = ('booking_confirmation', 'booking_new', 'booking_changed', 'enquiry_new', 'enquiry_received', 'security', 'team',
         'booking_reminder')
PARTS = {'whatsapp': ('header', 'body', 'footer', 'buttons'), 'sms': ('body',),
         'email': ('subject', 'preview', 'heading', 'lead', 'facts', 'button', 'after', 'links', 'attach', 'sections',
                   'foot', 'plain'),
         'calendar': ('gTitle', 'gDesc', 'iTitle', 'iDesc', 'iAlarm')}
LIMIT_KEYS = ('waHead', 'waHeadGaps', 'waFoot', 'waBtn', 'waBtns', 'waVisitor', 'waHer', 'smsGaps', 'smsValue',
              'smsPartsEn', 'smsPartsHi', 'mailPre', 'smsPartsHiLatn')
# Each language's SMS part limit (chunk 04, B1): Hinglish is Latin text, so its parts are counted as GSM-7 parts.
SMS_PART_LIMITS = {'en': 'smsPartsEn', 'hi': 'smsPartsHi', 'hi-Latn': 'smsPartsHiLatn'}
# The value names a private link needs (B3): the pack must hold `links.myBooking` to carry them.
LINK_GAPS = ('link', 'linkKey')
# Security review 04, L2: the private link's token travels only in the fragment of the website's own address.
MY_BOOKING_FRAGMENT = '#k={linkKey}'
TOP_KEYS = frozenset(('format', 'digest', 'site', 'brand', 'languages', 'kinds', 'templates', 'index', 'vars',
                      'formats', 'people', 'facts', 'courses', 'links', 'smsLinks', 'limits', 'cal', 'foot', 'mailFoot',
                      'registered'))
MAX_PACK = 1048576
REASONS = ('channel_off', 'cell_off', 'not_connected', 'message_pack_missing', 'template_unregistered',
           'no_destination', 'daily_limit', 'message_mode_missing', 'practice_recipients_missing')

GAP = re.compile(r'\{([A-Za-z0-9_]+)\}')
COND = re.compile(r'\?([a-z!,]+)\|')
MARKER = re.compile(r'\?[a-z!,]+\|')
NB = re.compile('[   ]')
# JavaScript's \s and String.prototype.trim (WhiteSpace and LineTerminator), not Python's.
JS_SPACE = '\t\n\v\f\r    -     　﻿'
TRIM = re.compile(r'\A[' + JS_SPACE + ']+|[' + JS_SPACE + r']+\Z')
TAIL_SPACE = re.compile('[' + JS_SPACE + r']+\Z')
TAIL_WORD = re.compile('[' + JS_SPACE + ']+[^' + JS_SPACE + r']*\Z')
BREAKS = re.compile('[\r\n\t\f\v]+')
RUNS = re.compile('[    ]{2,}')
ELLIPSIS = '…'
GSM = ('@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩ'
       'ΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMN'
       'OPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà')
GSMX = '^{}\\[~]|€'


class NotSendable(Exception):
    """The message cannot be made; `reason` is a `message_jobs.not_sent_reason` value."""

    def __init__(self, reason):
        if reason not in REASONS:
            reason = 'message_pack_missing'
        super().__init__(reason)
        self.reason = reason


class PackInvalid(ValueError):
    """The pack breaks its format; `where` names the first place found (never a value)."""

    def __init__(self, where):
        super().__init__('message_pack_invalid')
        self.where = where


# ---------- JavaScript string measures ----------
def js_len(text: str) -> int:
    """`String.prototype.length`: UTF-16 code units."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def js_head(text: str, units: int) -> str:
    """`text.slice(0, units)`, never ending inside a surrogate pair (the one place it differs from JS)."""
    if units <= 0:
        return ''
    out, used = [], 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > units:
            break
        out.append(char)
        used += width
    return ''.join(out)


# ---------- the toolbox (message-content.js) ----------
def holds(name: str, state: Mapping) -> bool:
    negated = name.startswith('!')
    bare = name[1:] if negated else name
    if bare == 'online':
        value = state.get('pay') != 'direct'
    elif bare == 'direct':
        value = state.get('pay') == 'direct'
    elif bare == 'self':
        value = not state.get('other')
    elif bare == 'nobirth':
        value = not state.get('birth')
    elif bare == 'nocourse':
        value = not state.get('course')
    elif bare == 'account':
        value = state.get('form') in ACCOUNT_FORMS
    elif bare in MEETING_NAMES:
        value = state.get('meeting') == MEETING_NAMES[bare]
    elif bare in FORMS:
        value = state.get('form') == bare
    else:
        value = bool(state.get(bare))
    return not value if negated else value


def all_hold(names: str, state: Mapping) -> bool:
    return all(holds(name, state) for name in str(names).split(','))


def cond(text, state):
    if text is None:
        return None
    match = COND.match(text)
    if not match:
        return text
    return text[match.end():] if all_hold(match.group(1), state) else None


def keep_lines(text: str, state: Mapping) -> str:
    kept = [cond(line, state) for line in str(text).split('\n') if not MARKER.fullmatch(line)]
    joined = '\n'.join(line for line in kept if line is not None)
    joined = re.sub(r'\n{3,}', '\n\n', joined)
    return re.sub(r'\A\n+|\n+\Z', '', joined)


def flat(value) -> str:
    """`HV_MSG.flat`: no line breaks, tabs or runs of spaces (Meta refuses them)."""
    if value is None:
        return ''
    if not isinstance(value, str):
        raise TypeError('message value must be text')
    return TRIM.sub('', RUNS.sub(' ', BREAKS.sub(' ', value)))


def fill(text: str, values: Mapping, state: Mapping) -> str:
    """`HV_MSG.fill` on a resolved template string: an unknown gap stays as written."""
    template = keep_lines('' if text is None else text, state)

    def value(match):
        name = match.group(1)
        if name in values and values[name] is not None:
            return flat(values[name])
        return match.group(0)
    return GAP.sub(value, template)


def gaps_of(text: str) -> list[str]:
    seen: list[str] = []
    for name in GAP.findall(str(text)):
        if name not in seen:
            seen.append(name)
    return seen


def submit_form(text: str, channel: str) -> str:
    """`HV_MSG.submitForm`: Meta's `{{1}}` (one number per distinct gap) or the registry's `{#var#}`."""
    order: list[str] = []

    def number(match):
        if channel == 'sms':
            return '{#var#}'
        name = match.group(1)
        if name not in order:
            order.append(name)
        return '{{' + str(order.index(name) + 1) + '}}'
    return GAP.sub(number, str(text))


def gsm(text: str) -> bool:
    return all(char in GSM or char in GSMX for char in text)


def sms_count(text: str) -> dict:
    """An SMS's size by its encoding: GSM-7 (an escape counts two) 160 in one part, else 153 a part; otherwise
    UCS-2 (UTF-16 units) 70 in one part, else 67 a part."""
    plain = gsm(text)
    count = sum(2 if char in GSMX else 1 for char in text) if plain else js_len(text)
    parts = (1 if count <= 160 else -(-count // 153)) if plain else (1 if count <= 70 else -(-count // 67))
    return {'n': count, 'gsm': plain, 'parts': parts}


def sms_parts_limit(limits: Mapping, language: str) -> int:
    """The pack's part limit for an SMS in this language (`smsPartsEn`, `smsPartsHi`, `smsPartsHiLatn`)."""
    return limits[SMS_PART_LIMITS[language]]


def sms_fits(limits: Mapping, language: str, text: str) -> bool:
    """Whether a finished SMS keeps within its language's part limit, its parts counted by its encoding."""
    return sms_count(text)['parts'] <= sms_parts_limit(limits, language)


# ---------- the pack ----------
@dataclass(frozen=True)
class Var:
    name: str
    len: int
    wa_cut: int | None
    alt: tuple  # ((condition list, len), ...) — at most one entry (w.md §1.5)

    def length(self, state: Mapping) -> int:
        for names, size in self.alt:
            if all_hold(names, state):
                return size
        return self.len


@dataclass(frozen=True)
class Template:
    key: str
    kind: str
    channel: str
    part: str
    language: str
    text: str
    gaps: tuple
    items: object
    submit: str | None
    submit_digest: str | None
    reply: str | None


@dataclass(frozen=True)
class Kind:
    id: str
    to: str
    channels: tuple
    grid: str
    states: tuple


@dataclass(frozen=True)
class Pack:
    digest: str
    site: str
    brand: Mapping
    languages: tuple
    kinds: Mapping
    templates: Mapping
    index: Mapping
    vars: Mapping
    formats: Mapping
    people: Mapping
    links: Mapping
    sms_links: tuple
    limits: Mapping
    cal: Mapping
    foot: Mapping
    mail_foot: Mapping
    registered: Mapping
    facts: Mapping = field(default_factory=dict)
    courses: Mapping = field(default_factory=dict)
    revision: int | None = None

    def kind(self, kind_id: str) -> Kind:
        found = self.kinds.get(kind_id)
        if found is None:
            raise NotSendable('message_pack_missing')
        return found

    def message(self, kind_id: str, channel: str, language: str, state: Mapping) -> list[Template]:
        """The templates of one message in part order, for the state's index key."""
        key = '|'.join((kind_id, channel, language, state_key(self.kind(kind_id), state)))
        keys = self.index.get(key)
        if keys is None:
            raise NotSendable('message_pack_missing')
        return [self.templates[name] for name in keys]

    def registration(self, body: Template) -> Mapping | None:
        """The approved id of a WhatsApp or SMS body, only while its digest equals the current wording's (C3)."""
        entry = self.registered.get(body.key)
        record = entry.get(body.channel) if entry else None
        if record is None or body.submit_digest is None or record.get('digest') != body.submit_digest:
            return None
        return record


def state_key(kind: Kind, state: Mapping) -> str:
    """The index's `<state>` (w.md §1.4): the holding names whose state key the kind lists, sorted."""
    names = sorted(name for name, key in CONDS.items() if key in kind.states and holds(name, state))
    return '+'.join(names) or '-'


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def pack_digest(pack: Mapping) -> str:
    return hashlib.sha256(canonical({k: v for k, v in pack.items() if k != 'digest'})).hexdigest()


def _need(ok: bool, where: str) -> None:
    if not ok:
        raise PackInvalid(where)


def _int(value, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _text(value, high: int = 8000, *, empty: bool = False) -> bool:
    return (isinstance(value, str) and (empty or value != '') and js_len(value) <= high
            and not any(ord(c) < 32 and c not in '\n\t' for c in value))


def _pair(value, high: int = 400, *, languages=LANGUAGES, empty: bool = False) -> bool:
    return (isinstance(value, Mapping) and set(value) == set(languages)
            and all(_text(value[lang], high, empty=empty) for lang in languages))


def _strings(value, size: int | None = None) -> bool:
    return (isinstance(value, list) and (size is None or len(value) == size)
            and all(_text(item, 400) for item in value))


def _parse_kinds(raw) -> dict:
    _need(isinstance(raw, list) and 1 <= len(raw) <= 60, 'kinds')
    kinds = {}
    for item in raw:
        _need(isinstance(item, Mapping) and set(item) == {'id', 'to', 'channels', 'grid', 'states'}, 'kinds[]')
        _need(isinstance(item['id'], str) and re.fullmatch(r'[a-z][A-Za-z]{0,39}', item['id'])
              and item['id'] not in kinds and item['id'] != 'cal', 'kinds[].id')
        _need(item['to'] in ('visitor', 'her', 'team') and item['grid'] in GRIDS, 'kinds[].to')
        channels, states = item['channels'], item['states']
        _need(isinstance(channels, list) and channels and list(channels) == [c for c in CHANNELS if c in channels]
              and len(set(channels)) == len(channels), 'kinds[].channels')
        _need(isinstance(states, list) and all(s in STATE_KEYS for s in states) and len(set(states)) == len(states),
              'kinds[].states')
        kinds[item['id']] = Kind(item['id'], item['to'], tuple(channels), item['grid'], tuple(states))
    return kinds


def _parse_vars(raw) -> dict:
    _need(isinstance(raw, list) and 1 <= len(raw) <= 200, 'vars')
    found = {}
    for item in raw:
        _need(isinstance(item, Mapping) and set(item) == {'name', 'len', 'waCut', 'alt'}, 'vars[]')
        name = item['name']
        _need(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_]{1,40}', name) and name not in found, 'vars[].name')
        _need(_int(item['len'], 1, 2000) and (item['waCut'] is None or _int(item['waCut'], 1, 2000)), 'vars[].len')
        alt = item['alt']
        _need(isinstance(alt, Mapping) and len(alt) <= 1, 'vars[].alt')
        for names, size in alt.items():
            _need(isinstance(names, str) and _int(size, 1, 2000)
                  and all(re.sub('^!', '', n) in CONDS for n in names.split(',')), 'vars[].alt')
        found[name] = Var(name, item['len'], item['waCut'], tuple(alt.items()))
    return found


def _items_valid(part: str, items, links: Mapping) -> bool:
    if part in ('buttons', 'button', 'links'):
        return (isinstance(items, list) and 1 <= len(items) <= 6
                and all(isinstance(x, Mapping) and set(x) == {'t', 'u'} and _text(x['t'], 200) and x['u'] in links
                        for x in items))
    if part == 'facts':
        return (isinstance(items, list) and 1 <= len(items) <= 40
                and all(isinstance(x, Mapping) and set(x) == {'k', 'v', 'num'} and _text(x['k'], 400)
                        and _text(x['v'], 400, empty=True) and type(x['num']) is bool for x in items))
    if part == 'sections':
        return (isinstance(items, list) and 1 <= len(items) <= 20
                and all(isinstance(x, Mapping) and set(x) == {'h', 't', 'l'} and _text(x['h'], 400)
                        and isinstance(x['t'], list) and isinstance(x['l'], list)
                        and all(_text(p, 2000) for p in x['t'] + x['l']) for x in items))
    if part == 'foot':
        return isinstance(items, list) and 1 <= len(items) <= 6 and all(_text(x, 2000) for x in items)
    return items is None


def _expected_gaps(template: Mapping, links: Mapping) -> list[str]:
    part, channel, text = template['part'], template['channel'], template['text']
    if channel == 'sms':
        return GAP.findall(text)
    if part in ('buttons', 'button', 'links'):
        seen: list[str] = []
        for item in template['items']:
            for name in gaps_of(links[item['u']][template['language']]):
                if name not in seen:
                    seen.append(name)
        return seen
    return gaps_of(text)


def _parse_templates(raw, kinds: Mapping, links: Mapping, variables: Mapping, languages) -> dict:
    _need(isinstance(raw, Mapping) and 1 <= len(raw) <= 5000, 'templates')
    found = {}
    fields = {'kind', 'channel', 'part', 'language', 'text', 'gaps', 'items', 'submit', 'submit_digest', 'reply'}
    for key, item in raw.items():
        where = 'templates.' + str(key)[:80]
        _need(isinstance(item, Mapping) and set(item) == fields, where)
        channel, part, language = item['channel'], item['part'], item['language']
        _need(channel in PARTS and part in PARTS[channel] and language in languages, where + '.part')
        _need((item['kind'] == 'cal') == (channel == 'calendar') and (item['kind'] == 'cal' or item['kind'] in kinds),
              where + '.kind')
        _need(_text(item['text'], 8000, empty=part in ('attach',)), where + '.text')
        # A WhatsApp body's key also covers its whole message (header, footer, buttons: its submit_digest).
        seed = part + '\n' + item['text'] + ('\n' + str(item['submit_digest']) if channel == 'whatsapp' and part == 'body' else '')
        short = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]
        _need(key == '.'.join((item['kind'], channel, language, short)), where + '.key')
        _need(_items_valid(part, item['items'], links)
              if part in ('buttons', 'button', 'links', 'facts', 'sections', 'foot') else item['items'] is None,
              where + '.items')
        gaps = item['gaps']
        _need(isinstance(gaps, list) and gaps == _expected_gaps(item, links)
              and all(name in variables for name in gaps), where + '.gaps')
        submit, digest = item['submit'], item['submit_digest']
        if channel == 'sms':
            _need(submit == submit_form(item['text'], 'sms')
                  and digest == hashlib.sha256(submit.encode('utf-8')).hexdigest(), where + '.submit')
        elif channel == 'whatsapp':
            _need(isinstance(submit, str) and (digest is None if part != 'body'
                                               else isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)),
                  where + '.submit')
            if part != 'buttons':
                _need(submit == submit_form(item['text'], 'wa'), where + '.submit')
        else:
            _need(submit is None and digest is None, where + '.submit')
        _need(item['reply'] in ('her', 'none') if channel == 'email' else item['reply'] is None, where + '.reply')
        found[key] = Template(key, item['kind'], channel, part, language, item['text'], tuple(gaps), item['items'],
                              submit, digest, item['reply'])
    return found


def _whatsapp_digest(chosen, links: Mapping, language: str) -> str:
    """C3's whole-message digest, recomputed (review (a) M2): header, body, footer and buttons as Meta sees them."""
    part = {t.part: t for t in chosen}
    buttons = [[item['t'], submit_form(links[item['u']][language], 'wa')]
               for item in (part['buttons'].items if 'buttons' in part else [])]
    unit = {'body': part['body'].submit, 'buttons': buttons, 'footer': part['footer'].submit,
            'header': part['header'].submit}
    return hashlib.sha256(canonical(unit)).hexdigest()


def _parse_index(raw, kinds: Mapping, templates: Mapping, languages, links: Mapping) -> dict:
    _need(isinstance(raw, Mapping) and 1 <= len(raw) <= 20000, 'index')
    found = {}
    for key, keys in raw.items():
        where = 'index.' + str(key)[:80]
        pieces = key.split('|') if isinstance(key, str) else []
        _need(len(pieces) == 4, where)
        kind_id, channel, language, state = pieces
        _need(language in languages, where)
        if kind_id == 'cal':
            # G1: the calendar's words may differ by the booking's kind (`meet`, `phone`, `visit`); `-` is required.
            _need(channel == 'calendar' and (state == '-' or state in MEETING_NAMES), where)
        else:
            _need(kind_id in kinds and channel in kinds[kind_id].channels, where)
            names = [] if state == '-' else state.split('+')
            _need(names == sorted(set(names)) and all(n in CONDS and CONDS[n] in kinds[kind_id].states for n in names),
                  where + '.state')
        _need(isinstance(keys, list) and keys and all(k in templates for k in keys), where + '.templates')
        chosen = [templates[k] for k in keys]
        order = PARTS[channel]
        parts = [t.part for t in chosen]
        _need(all(t.kind == kind_id and t.channel == channel and t.language == language for t in chosen)
              and parts == sorted(set(parts), key=order.index), where + '.parts')
        required = {'whatsapp': {'header', 'body', 'footer'}, 'sms': {'body'}, 'calendar': set(order),
                    'email': {'subject', 'preview', 'heading', 'foot'}}[channel]
        _need(required <= set(parts), where + '.parts')
        if channel == 'whatsapp':
            _need(_whatsapp_digest(chosen, links, language) == next(t for t in chosen if t.part == 'body').submit_digest,
                  where + '.submit_digest')
        found[key] = tuple(keys)
    return found


def _parse_formats(raw, languages) -> dict:
    _need(isinstance(raw, Mapping) and set(raw) == set(languages), 'formats')
    keys = {'dayFull', 'dayShort', 'monthFull', 'monthShort', 'time', 'timeBounds', 'forms', 'reach', 'list'}
    for language in languages:
        item = raw[language]
        where = 'formats.' + language
        # Chunk 04 (B4): `relations` (the booker's relation words) is optional and, when present, names every code.
        _need(isinstance(item, Mapping) and set(item) - {'relations'} == keys, where)
        _need('relations' not in item or (isinstance(item['relations'], Mapping) and set(item['relations']) == set(RELATIONS)
                                         and all(_text(v, 60) for v in item['relations'].values())), where + '.relations')
        _need(_strings(item['dayFull'], 7) and _strings(item['dayShort'], 7) and _strings(item['monthFull'], 12)
              and _strings(item['monthShort'], 12), where + '.names')
        _need(isinstance(item['time'], Mapping) and set(item['time']) == {'morning', 'afternoon', 'evening', 'night'}
              and all(_text(v, 60) and '{t}' in v for v in item['time'].values()), where + '.time')
        _need(item['timeBounds'] == [12, 16, 20], where + '.timeBounds')
        _need(isinstance(item['forms'], Mapping) and all(isinstance(k, str) and _text(v, 400)
                                                         for k, v in item['forms'].items()), where + '.forms')
        _need(isinstance(item['reach'], Mapping) and set(item['reach']) == {'waCall', 'wa', 'call', 'email'}
              and all(_text(v, 120) for v in item['reach'].values()), where + '.reach')
        _need(isinstance(item['list'], Mapping) and set(item['list']) == {'or', 'and', 'sep'}
              and all(_text(v, 40) for v in item['list'].values()), where + '.list')
    return raw


def _parse_registered(raw, templates: Mapping) -> dict:
    _need(isinstance(raw, Mapping), 'registered')
    for key, entry in raw.items():
        where = 'registered.' + str(key)[:80]
        body = templates.get(key)
        _need(body is not None and body.part == 'body' and body.channel in ('whatsapp', 'sms'), where)
        _need(isinstance(entry, Mapping) and set(entry) == {'whatsapp', 'sms'}, where)
        other = 'sms' if body.channel == 'whatsapp' else 'whatsapp'
        _need(entry[other] is None, where)
        record = entry[body.channel]
        if body.channel == 'whatsapp' and record is not None:
            _need(isinstance(record, Mapping) and set(record) == {'name', 'language', 'digest'}
                  and isinstance(record['name'], str) and re.fullmatch(r'[a-z0-9_]{1,512}', record['name'])
                  and isinstance(record['language'], str) and re.fullmatch(r'[a-z]{2}(?:_[A-Z]{2})?', record['language'])
                  and isinstance(record['digest'], str) and re.fullmatch('[0-9a-f]{64}', record['digest']), where)
        if body.channel == 'sms' and record is not None:
            _need(isinstance(record, Mapping) and set(record) == {'flow_id', 'digest'}
                  and isinstance(record['flow_id'], str) and re.fullmatch(r'[A-Za-z0-9]{1,64}', record['flow_id'])
                  and isinstance(record['digest'], str) and re.fullmatch('[0-9a-f]{64}', record['digest']), where)
    return raw


def my_booking_address(address, site: str) -> bool:
    """Security review 04, L2: `links.myBooking` is `<site>/<path>#k={linkKey}`: the pack's own origin, a path with no
    query, no other fragment and no other gap, the token only as the fragment, which no server, log, `Referer` header
    or analytics tool receives."""
    if not (isinstance(address, str) and address.startswith(site + '/') and address.endswith(MY_BOOKING_FRAGMENT)):
        return False
    path = address[len(site):-len(MY_BOOKING_FRAGMENT)]
    return not any(c in path for c in '?#{}')


def parse(pack: Mapping, *, revision: int | None = None) -> Pack:
    """The whole pack checked (exact key sets, every index entry, every gap known); raises PackInvalid."""
    try:
        _need(isinstance(pack, Mapping) and set(pack) == TOP_KEYS, 'keys')
        _need(len(canonical(dict(pack))) <= MAX_PACK, 'size')
        _need(type(pack['format']) is int and pack['format'] == 1, 'format')
        _need(isinstance(pack['digest'], str) and re.fullmatch('[0-9a-f]{64}', pack['digest'])
              and pack['digest'] == pack_digest(pack), 'digest')
        site = pack['site']
        _need(isinstance(site, str) and re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?', site), 'site')
        languages = pack['languages']
        _need(isinstance(languages, list) and languages and len(set(languages)) == len(languages)
              and all(lang in LANGUAGES for lang in languages), 'languages')
        languages = tuple(languages)
        _need(_pair(pack['brand'], 60, languages=languages), 'brand')
        links = pack['links']
        _need(isinstance(links, Mapping) and links and all(
            isinstance(k, str) and _pair(v, 400, languages=languages)
            and all(re.fullmatch(r'https://[^\s{}]+(?:\{[A-Za-z0-9_]+\})?', v[lang]) for lang in languages)
            for k, v in links.items()), 'links')
        # Security review 04, L2: the private link only on the website and only in the fragment.
        _need('myBooking' not in links or all(my_booking_address(links['myBooking'][lang], site) for lang in languages),
              'links.myBooking')
        _need(_strings(pack['smsLinks']), 'smsLinks')
        limits = pack['limits']
        _need(isinstance(limits, Mapping) and set(limits) == set(LIMIT_KEYS)
              and all(_int(v, 1, 10000) for v in limits.values()), 'limits')
        kinds = _parse_kinds(pack['kinds'])
        variables = _parse_vars(pack['vars'])
        templates = _parse_templates(pack['templates'], kinds, links, variables, languages)
        index = _parse_index(pack['index'], kinds, templates, languages, links)
        # B3 (build map §3.5): a template using the private link needs the link's address.
        _need('myBooking' in links or not any(name in LINK_GAPS for t in templates.values() for name in t.gaps),
              'links.myBooking')
        for language in languages:
            _need('cal|calendar|' + language + '|-' in index, 'index.cal')
        formats = _parse_formats(pack['formats'], languages)
        people = pack['people']
        _need(isinstance(people, Mapping) and all(
            isinstance(k, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', k) and isinstance(v, Mapping)
            and set(v) == {'name', 'short'} and _pair(v['name'], 120, languages=languages)
            and _pair(v['short'], 120, languages=languages) for k, v in people.items()), 'people')
        cal = pack['cal']
        _need(isinstance(cal, Mapping) and set(cal) == set(languages) and all(
            isinstance(cal[lang], Mapping) and set(cal[lang]) == set(PARTS['calendar'])
            and all(_text(v) for v in cal[lang].values()) for lang in languages), 'cal')
        _need(_pair(pack['foot'], 60, languages=languages), 'foot')
        mail_foot = pack['mailFoot']
        _need(isinstance(mail_foot, Mapping) and set(mail_foot) == set(languages) and all(
            isinstance(mail_foot[lang], Mapping)
            and set(mail_foot[lang]) == {'seller', 'site', 'comp', 'whyV', 'whyQ', 'whyH'}
            and all(_text(v, 2000) for v in mail_foot[lang].values()) for lang in languages), 'mailFoot')
        registered = _parse_registered(pack['registered'], templates)
        facts = pack['facts']
        _need(isinstance(facts, Mapping) and set(facts) == {'officer', 'officerEmail'}
              and _pair(facts['officer'], 60, languages=languages) and _text(facts['officerEmail'], 254)
              and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', facts['officerEmail']), 'facts')
        courses = pack['courses']
        _need(isinstance(courses, Mapping) and all(
            isinstance(k, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', k) and isinstance(v, Mapping)
            and set(v) == {'name', 'short'} and _pair(v['name'], 200, languages=languages)
            and _pair(v['short'], 200, languages=languages) for k, v in courses.items()), 'courses')
        _need(revision is None or _int(revision, 1, 2147483647), 'revision')
        return Pack(pack['digest'], site, pack['brand'], languages, kinds, templates, index, variables, formats,
                    people, links, tuple(pack['smsLinks']), limits, cal, pack['foot'], mail_foot, registered,
                    facts, courses, revision)
    except PackInvalid:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        raise PackInvalid('shape') from None


_parsed: dict = {}


def pack_row(store, payload: Mapping):
    """The pack an email was judged with: the payload's `pack_revision` (053, review (a) M1), else the current one."""
    revision = payload.get('pack_revision') if isinstance(payload, Mapping) else None
    if type(revision) is int:
        return store.message_pack_at(revision)
    return store.message_pack_current()


def from_store(row) -> Pack | None:
    """The answer of `message_pack_current()` (`{revision, digest, pack}` or null) as a checked Pack.

    One parsed pack is kept per process, keyed by revision and digest, so a busy lane does not check
    the whole pack again for every message; a new revision replaces it.
    """
    if row is None:
        return None
    if not isinstance(row, Mapping) or set(row) != {'revision', 'digest', 'pack'}:
        raise PackInvalid('store')
    key = (row['revision'], row['digest'])
    found = _parsed.get(key)
    if found is None:
        found = parse(row['pack'], revision=row['revision'])
        _need(found.digest == row['digest'], 'store')
        if len(_parsed) >= 4:
            _parsed.pop(next(iter(_parsed)))
        _parsed[key] = found
    return found


# ---------- making values fit to send (HV_MSG.prep) and the finished text (HV_MSG.text) ----------
def prep(pack: Pack, values: Mapping, channel: str, language: str, state: Mapping) -> dict:
    """Each value cut to its `len` with "…"; WhatsApp free text at `waCut`; SMS plain spaces, at most `smsValue`."""
    out = {}
    small = pack.limits['smsValue']
    for name, raw in values.items():
        value = flat(raw)
        variable = pack.vars.get(name)
        size = variable.length(state) if variable else None
        if size and js_len(value) > size:
            value = TAIL_SPACE.sub('', js_head(value, size - 1)) + ELLIPSIS
        if channel == 'wa' and variable and variable.wa_cut and js_len(value) > variable.wa_cut:
            value = TAIL_WORD.sub('', js_head(value, variable.wa_cut - 1)) + ELLIPSIS
        if channel == 'sms':
            value = NB.sub(' ', value)
            if js_len(value) > small:
                value = js_head(value, small - 1) + ELLIPSIS
            if language in ('en', 'hi-Latn'):  # Latin text keeps GSM-7: the ellipsis is not a GSM-7 letter (B1)
                value = value.replace(ELLIPSIS, '...')
        out[name] = value
    return out


def text(pack: Pack, template: str, channel: str, language: str, values: Mapping, state: Mapping) -> str:
    """`HV_MSG.text` for a resolved template: prep (wa, sms, or any other part), then fill."""
    kind = channel if channel in ('wa', 'sms') else 'other'
    out = fill(template, prep(pack, values, kind, language, state), state)
    return NB.sub(' ', out) if kind == 'sms' else out


# ---------- the state of a message, read back from its index key ----------
def state_from_key(kind: Kind, key: str) -> dict:
    """The booleans of a recorded index state (SQL's `message_state`, the one source): only the kind's keys."""
    names = set() if key == '-' else set(key.split('+'))
    _need(all(name in CONDS and CONDS[name] in kind.states for name in names), 'state')
    state: dict = {}
    for item in kind.states:
        if item == 'pay':
            _need(len(names & {'online', 'direct'}) == 1, 'state')
            state['pay'] = 'direct' if 'direct' in names else 'online'
        elif item == 'other':
            _need(len(names & {'self', 'other'}) == 1, 'state')
            state['other'] = 'other' in names
        elif item == 'birth':
            _need(len(names & {'birth', 'nobirth'}) == 1, 'state')
            state['birth'] = 'birth' in names
        elif item == 'course':
            # w.md §4: `nocourse` = an interest with "Not decided yet" (offer_id null); its words use no {course}
            _need(len(names & {'course', 'nocourse'}) == 1, 'state')
            state['course'] = 'course' in names
        elif item == 'form':
            chosen = names & set(FORMS)
            _need(len(chosen) == 1 and (('account' in names) == (next(iter(chosen)) in ACCOUNT_FORMS)), 'state')
            state['form'] = next(iter(chosen))
        elif item == 'meeting':
            # G1: at most one kind; none for an `internal` booking.
            chosen = names & set(MEETING_NAMES)
            _need(len(chosen) <= 1, 'state')
            state['meeting'] = MEETING_NAMES[next(iter(chosen))] if chosen else None
        else:
            state[item] = item in names
    _need(state_key(kind, state) == key, 'state')
    return state


# ---------- values, written as the control room writes them (formats.<lang>) ----------
def form(pack: Pack, language: str, form_name: str, **gaps) -> str:
    pattern = pack.formats[language]['forms'].get(form_name)
    if pattern is None:
        raise NotSendable('message_pack_missing')
    if 'place' in gaps and not gaps['place']:
        pattern = re.sub(r'[,\s]*\{place\}', '', pattern)  # a birth line without a place
    return GAP.sub(lambda m: str(gaps[m.group(1)]) if m.group(1) in gaps else m.group(0), pattern)


def grouped_rupees(rupees: int) -> str:
    """Indian grouping: 2,100 · 50,000 · 1,00,000."""
    digits = str(rupees)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while len(head) > 2:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return ','.join([head] + pairs + [tail]) if head else ','.join(pairs + [tail])


def amount(pack: Pack, language: str, paise: int, channel: str) -> str:
    if type(paise) is not int or paise < 0:
        raise ValueError('amount')
    rupees = grouped_rupees(paise // 100) + ('' if paise % 100 == 0 else '.%02d' % (paise % 100))
    return form(pack, language, 'smsAmount' if channel == 'sms' else 'amount', n=rupees)


def _zone(name):
    from zoneinfo import ZoneInfo
    return ZoneInfo(name or 'Asia/Kolkata')


def _moment(value, zone):
    from .receipt_view import timestamp
    moment = timestamp(value) if not hasattr(value, 'astimezone') else value
    if moment is None:
        raise ValueError('time')
    return moment.astimezone(zone)


def time_words(pack: Pack, language: str, hour: int, minute: int) -> str:
    words = pack.formats[language]['time']
    period = 'morning' if hour < 12 else 'afternoon' if hour < 16 else 'evening' if hour < 20 else 'night'
    return words[period].replace('{t}', str(hour % 12 or 12) + ':' + '%02d' % minute)


def moment_gaps(pack: Pack, language: str, moment) -> dict:
    names = pack.formats[language]
    weekday = (moment.weekday() + 1) % 7  # 0 = Sunday, as dates.dayfull
    return {'dayFull': names['dayFull'][weekday], 'dayShort': names['dayShort'][weekday], 'd': moment.day,
            'month': names['monthFull'][moment.month - 1], 'mon': names['monthShort'][moment.month - 1],
            'y': moment.year, 'time': time_words(pack, language, moment.hour, moment.minute)}


def phone_words(pack: Pack, language: str, phone: str) -> str:
    digits = re.sub(r'\D', '', phone or '')
    if len(digits) == 12 and digits.startswith('91'):
        return form(pack, language, 'phone', a=digits[2:7], b=digits[7:])
    return '+' + digits if digits else ''


def grouped(phone: str) -> str:
    """sample-content.js grouped(): +91 98765 43210, else + and the digits."""
    digits = re.sub(r'\D', '', phone or '')
    return '+91 ' + digits[2:7] + ' ' + digits[7:] if len(digits) == 12 and digits.startswith('91') else '+' + digits


def word_list(pack: Pack, language: str, items: list, joiner: str) -> str:
    words = [str(x) for x in items]
    if len(words) < 2:
        return ''.join(words)
    shape = pack.formats[language]['list']
    head = shape['sep'].join(words[:-1])
    return shape[joiner].replace('{a}', head).replace('{b}', words[-1])


def _line(contact: Mapping, name: str):
    line = contact.get(name) if isinstance(contact, Mapping) else None
    if isinstance(line, Mapping) and line.get('shown') is True and isinstance(line.get('value'), str) and line['value']:
        return line
    return None


def her_contact(pack: Pack, language: str, contact: Mapping, seller: Mapping) -> str:
    """sample-content.js reach(): her contact lines that are on, joined with "or"; else her seller phone and email."""
    reach = pack.formats[language]['reach']

    def nb(text):
        return text.replace(' ', ' ')

    def say(key, **gaps):
        return GAP.sub(lambda m: gaps.get(m.group(1), m.group(0)), reach[key])
    wa, tel, mail = _line(contact, 'whatsapp'), _line(contact, 'phone'), _line(contact, 'email')
    digits = lambda x: re.sub(r'\D', '', x or '')  # noqa: E731
    items = []
    same = wa and tel and digits(tel['value']) == digits(wa['value'])
    second = tel.get('second') if tel else None
    wa_is_second = wa and tel and not same and isinstance(second, str) and digits(second) == digits(wa['value'])
    if same:
        items.append(say('waCall', phone=nb(grouped(tel['value']))))
    elif wa_is_second:
        items.append(say('waCall', phone=nb(grouped(wa['value']))))
        items.append(say('call', phone=nb(grouped(tel['value']))))
    else:
        if wa:
            items.append(say('wa', phone=nb(grouped(wa['value']))))
        if tel:
            items.append(say('call', phone=nb(grouped(tel['value']))))
    if mail:
        items.append(say('email', email=mail['value']))
    if not items and isinstance(seller, Mapping):
        if seller.get('phone'):
            items.append(say('call', phone=nb(grouped(seller['phone']))))
        if seller.get('email'):
            items.append(say('email', email=seller['email']))
    return word_list(pack, language, items, 'or')


def _first(name: str) -> str:
    parts = flat(name).split(' ')
    return parts[0] if parts else ''


def _localised(value, language: str):
    if isinstance(value, Mapping):
        return value.get(language) if value.get(language) is not None else next(
            (v for v in value.values() if isinstance(v, str)), None)
    return value if isinstance(value, str) else None


def _short_name(pack: Pack, provider: str, names: Mapping, language: str) -> str | None:
    person = pack.people.get(provider)
    if person:
        return person['short'][language]
    full = _localised(names, language)
    if not full:
        return None
    words = flat(full).split(' ')
    return words[0] + ' ' + words[-1] if len(words) > 2 else full  # "Nalini Verma ji" -> "Nalini ji"


def _astro(pack: Pack, provider: str, names: Mapping, language: str) -> str | None:
    person = pack.people.get(provider)
    return person['name'][language] if person else _localised(names, language)


def _birth(pack: Pack, language: str, person: Mapping, zone) -> str | None:
    day = person.get('birth_date') if isinstance(person, Mapping) else None
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        return None
    year, month, date = (int(x) for x in day.split('-'))
    names = pack.formats[language]
    written = form(pack, language, 'birthDay', d=date, month=names['monthFull'][month - 1], y=year,
                   mon=names['monthShort'][month - 1])
    place = flat(person.get('birth_place') or '')
    clock = person.get('birth_time') or ''
    if isinstance(clock, str) and re.fullmatch(r'[0-9]{2}:[0-9]{2}', clock):
        return form(pack, language, 'birth', date=written, time=time_words(pack, language, int(clock[:2]),
                                                                           int(clock[3:])), place=place)
    return form(pack, language, 'birthNoTime', date=written, place=place)


def _common(pack: Pack, language: str) -> dict:
    facts = pack.facts.get('officer') if isinstance(pack.facts, Mapping) else None
    out = {}
    if isinstance(facts, Mapping) and isinstance(facts.get(language), str):
        out['officer'] = facts[language]
    if isinstance(pack.facts, Mapping) and isinstance(pack.facts.get('officerEmail'), str):
        out['officerEmail'] = pack.facts['officerEmail']
    return out


def _seller(pack: Pack, language: str, seller: Mapping) -> dict:
    """{seller}: her frozen seller details (the receipt's), in the forms `seller` / `sellerNoAddress`."""
    if not isinstance(seller, Mapping) or not seller.get('legal_name'):
        return {}
    address = _localised(seller.get('address'), language) if seller.get('address') else ''
    gaps = {'name': _localised(seller['legal_name'], language) or '', 'phone': phone_words(pack, language, seller.get('phone') or ''),
            'email': seller.get('email') or ''}
    if address:
        return {'seller': form(pack, language, 'seller', address=address, **gaps)}
    return {'seller': form(pack, language, 'sellerNoAddress', **gaps)}


def booking_values(pack: Pack, facts: Mapping, language: str, channel: str, state: Mapping,
                   kind_id: str | None = None) -> dict:
    """Every gap of a booking message, from the frozen facts (S2's subject `booking`).

    `previous` gives the old time only to a move's words (`kind_id` moved/movedTeacher, or None for the
    parity run's example); a cancellation or a contact correction carries it for its calendar file only.
    """
    booking = facts['booking']
    service = booking['service_snapshot']
    zone = _zone(booking.get('practice_timezone'))
    provider = service.get('provider_id') or service.get('resource_id') or booking.get('resource_id')
    contact = facts.get('contact') or {}
    seller = service.get('seller') or {}
    preparation = booking.get('preparation') or {}
    second = preparation.get('person2') if isinstance(preparation, Mapping) else None
    second = second if isinstance(second, Mapping) else booking.get('person2')
    values: dict = {}
    full = flat(booking.get('full_name') or '')
    values['person1'] = full
    values['fullName'] = full
    values['name'] = _first(full)
    if isinstance(second, Mapping) and second.get('name'):
        values['person2'] = flat(second['name'])
        values['fullName'] = word_list(pack, language, [full, values['person2']], 'and')
        if state.get('pair') and state.get('other'):
            values['name'] = word_list(pack, language, [_first(full), _first(values['person2'])], 'and')
    astro = _astro(pack, provider, service.get('provider_names') or {}, language)
    short = _short_name(pack, provider, service.get('provider_names') or {}, language)
    if astro:
        values['astro'] = astro
    if short:
        values['astroShort'] = short
    values['astroPage'] = provider
    names = service.get('names')
    values['service'] = _localised(names, language) or service.get('name') or ''
    values['min'] = str(service.get('duration_minutes') or '')
    start = _moment(booking['starts_at'], zone)
    here = moment_gaps(pack, language, start)
    current = {'day': form(pack, language, 'day', **here), 'time': here['time'],
               'when': form(pack, language, 'when', **here), 'short': form(pack, language, 'short', **here)}
    previous = facts.get('previous') if kind_id in (None, 'moved', 'movedTeacher') else None
    if isinstance(previous, Mapping) and previous.get('starts_at'):
        earlier = moment_gaps(pack, language, _moment(previous['starts_at'], zone))
        values.update({'day': form(pack, language, 'day', **earlier), 'time': earlier['time'],
                       'when': form(pack, language, 'when', **earlier)})
        values.update({'newDay': current['day'], 'newTime': current['time'], 'newWhen': current['when'],
                       'newShort': current['short']})
    else:
        values.update({'day': current['day'], 'time': current['time'], 'when': current['when'],
                       'newDay': current['day'], 'newTime': current['time'], 'newWhen': current['when'],
                       'newShort': current['short']})
    paise = booking.get('amount_paise')
    fee = amount(pack, language, paise, channel)
    note = _localised(service.get('direct_note'), language) or ''
    direct = state.get('pay') == 'direct' if 'pay' in state else booking.get('payment_method') == 'direct'
    values['total'] = fee
    values['directNote'] = note
    if direct:
        values['fee'] = form(pack, language, 'feeDirect', amount=fee, astroShort=short or '')
        values['feeLine'] = form(pack, language, 'feeLineDirect', amount=fee, directNote=note)
        values['feeHer'] = form(pack, language, 'feeHerDirect', amount=fee)
    else:
        values['fee'] = form(pack, language, 'feeOnline', amount=fee)
        values['feeLine'] = form(pack, language, 'feeLineOnline', amount=fee)
        values['feeHer'] = form(pack, language, 'feeHerOnline', amount=fee)
    number = booking.get('booking_number')
    if isinstance(number, str) and re.fullmatch(r'[1-9][0-9]{7}', number):
        values['number'] = form(pack, language, 'number', a=number[:4], b=number[4:])
        values['bookingNo'] = number
    values['herContact'] = her_contact(pack, language, contact, seller)
    wa = _line(contact, 'whatsapp')
    if wa:
        values['herWaNum'] = re.sub(r'\D', '', wa['value'])
    link = booking.get('meet_url')
    if isinstance(link, str) and re.fullmatch(r'https://meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})', link):
        values['meetCode'] = link.rsplit('/', 1)[1]
    if booking.get('receipt_number'):
        values['receipt'] = booking['receipt_number']
    if booking.get('payment_reference'):
        values['ref'] = booking['payment_reference']
    review = facts.get('review')
    if isinstance(review, Mapping) and isinstance(review.get('payment_id'), str) \
            and re.fullmatch(r'pay_[A-Za-z0-9]{1,64}', review['payment_id']):
        # paymentReview: the payment under review (not yet accepted), frozen by 053 (S2's `review`)
        values['ref'] = review['payment_id']
    if facts.get('paid_at'):
        values['paidOn'] = form(pack, language, 'stampAt', **moment_gaps(pack, language, _moment(facts['paid_at'], zone)))
    if booking.get('phone'):
        values['mobile'] = phone_words(pack, language, booking['phone'])
    if booking.get('email'):
        values['email'] = booking['email']
    if isinstance(preparation, Mapping):
        birth = _birth(pack, language, preparation, zone)
        if birth:
            values['birth'] = birth
        if isinstance(second, Mapping):
            other = _birth(pack, language, second, zone)
            if other:
                values['birth2'] = other
        if isinstance(preparation.get('notes'), str) and preparation['notes'].strip():
            values['question'] = preparation['notes']
    values.update(_seller(pack, language, seller))
    values.update(_common(pack, language))
    values.update(meeting_values(pack, language, service, values))
    values.update(people_values(pack, language, booking, values, zone))
    phone = her_phone(contact, seller)
    if phone:
        values['herPhone'] = phone
    return values


def her_phone(contact: Mapping, seller: Mapping) -> str | None:
    """Chunk 04 (B2): one number to reach her, short enough for an SMS value: her phone line while shown, else her
    WhatsApp line, else her seller phone (always kept), written `+91 98765 43210`."""
    for name in ('phone', 'whatsapp'):
        line = _line(contact, name)
        if line:
            return grouped(line['value']).replace(' ', '\u00a0')
    if isinstance(seller, Mapping) and isinstance(seller.get('phone'), str) and seller['phone']:
        return grouped(seller['phone']).replace(' ', '\u00a0')
    return None


def people_values(pack: Pack, language: str, booking: Mapping, values: Mapping, zone) -> dict:
    """Chunk 04 (B4, build map §3.5): the booker, the relation, the age and the guardian's agreement, from the
    booking's frozen `booker_name`, `relation`, `age_years` and `guardian_at` (080's snapshot). `bookerName`,
    `relationWord`, `ageYears`, `guardianAgreed` as named; `bookedBy` is the booker with the relation when one was
    given (`forms.bookedBy`), and `nameAge` the person's name with the age when one was given (`forms.nameAge`), so
    one line carries what is known and no line waits on a fact that is optional. In the same way `visitorContact` is
    the mobile and the email given (`forms.contactBoth` when both), and `births` both people's birth lines for a pair
    (`forms.birthsPair`), else the one."""
    out: dict = {}
    forms = pack.formats[language]['forms']
    relations = pack.formats[language].get('relations') or {}
    booker = flat(booking.get('booker_name') or '')
    relation = booking.get('relation')
    if booker:
        out['bookerName'] = booker
        out['bookedBy'] = booker
    if isinstance(relation, str) and relation in relations:
        out['relationWord'] = relations[relation]
        if booker and forms.get('bookedBy'):
            out['bookedBy'] = form(pack, language, 'bookedBy', name=booker, relation=relations[relation])
    age = booking.get('age_years')
    name = values.get('fullName') or ''
    out['nameAge'] = name
    if type(age) is int and 0 <= age <= 120:
        out['ageYears'] = str(age)
        if name and forms.get('nameAge'):
            out['nameAge'] = form(pack, language, 'nameAge', name=name, age=age)
    if booking.get('guardian_at'):
        out['guardianAgreed'] = form(pack, language, 'stampAt', **moment_gaps(pack, language,
                                                                               _moment(booking['guardian_at'], zone)))
    if not out['nameAge']:
        del out['nameAge']
    mobile, email = values.get('mobile'), values.get('email')
    if mobile and email and forms.get('contactBoth'):
        out['visitorContact'] = form(pack, language, 'contactBoth', mobile=mobile, email=email)
    elif mobile or email:
        out['visitorContact'] = mobile or email
    if values.get('birth'):
        out['births'] = values['birth']
        if values.get('birth2') and values.get('person2') and forms.get('birthsPair'):
            out['births'] = form(pack, language, 'birthsPair', name=values.get('person1') or '', birth=values['birth'],
                                 name2=values['person2'], birth2=values['birth2'])
    return out


def link_values(pack: Pack, language: str, values: Mapping) -> dict:
    """B3 (build map §3.5): `link` is the whole private link, the pack's `links.myBooking` with the token
    (`linkKey`, made by the booking link module from the booking's `link_epoch`) put in. No token, no link."""
    key = values.get('linkKey')
    address = (pack.links.get('myBooking') or {}).get(language)
    if not (isinstance(key, str) and key and isinstance(address, str)) or 'link' in values:
        return {}
    return {'link': GAP.sub(lambda m: key if m.group(1) == 'linkKey' else m.group(0), address)}


def interest_values(pack: Pack, facts: Mapping, language: str, channel: str) -> dict:
    """Every gap of a course-interest message (S2's subject `interest`)."""
    interest = facts['interest']
    teacher = facts.get('teacher') or {}
    course = facts.get('course') or None
    provider = teacher.get('id') or interest.get('teacher_id')
    values: dict = {}
    name = flat(interest.get('name') or '')
    values.update({'learner': _first(name), 'learnerFull': name})
    if interest.get('phone'):
        values['lMobile'] = phone_words(pack, language, interest['phone'])
        values['lWaNum'] = re.sub(r'\D', '', interest['phone'])
    if interest.get('email'):
        values['lEmail'] = interest['email']
    topics = interest.get('topics') or []
    if topics:
        values['topics'] = ', '.join(flat(t) for t in topics)
    if isinstance(interest.get('note'), str) and interest['note'].strip():
        values['note'] = interest['note']
    astro = _astro(pack, provider, teacher.get('names') or {}, language)
    short = _short_name(pack, provider, teacher.get('names') or {}, language)
    if astro:
        values['astro'] = astro
    if short:
        values['astroShort'] = short
    values['astroPage'] = provider
    if isinstance(course, Mapping):
        listed = pack.courses.get(course.get('id')) if isinstance(pack.courses, Mapping) else None
        values['course'] = listed['name'][language] if listed else (_localised(course.get('names'), language) or '')
        values['courseS'] = listed['short'][language] if listed else values['course']
    contact = teacher.get('contact') or {}
    values['herContact'] = her_contact(pack, language, contact, teacher.get('seller') or {})
    phone = her_phone(contact, teacher.get('seller') or {})
    if phone:
        values['herPhone'] = phone
    wa = _line(contact, 'whatsapp')
    if wa:
        values['herWaNum'] = re.sub(r'\D', '', wa['value'])
    if facts.get('received_at'):
        values['sentOn'] = form(pack, language, 'stamp',
                                **moment_gaps(pack, language, _moment(facts['received_at'], _zone(None))))
    request = str(facts.get('request_id') or '')
    if re.fullmatch(r'[0-9a-f-]{36}', request):
        values['interestId'] = request.replace('-', '')[:8]
    values.update(_common(pack, language))
    return values


def team_values(pack: Pack, facts: Mapping, language: str) -> dict:
    """The team's notice (S2's subject `team`): names, the time, the booking, the limit; never a key or a visitor's detail."""
    values: dict = {}
    provider = facts.get('provider') or None
    if isinstance(provider, Mapping):
        astro = _astro(pack, provider.get('id'), provider.get('names') or {}, language)
        if astro:
            values['astro'] = astro
    elif facts.get('notice') == 'account' and pack.formats[language]['forms'].get('siteAccount'):
        # Chunk 04 (A3): the website's own payment account names no person; `{astro}` is its words (`forms.siteAccount`).
        values['astro'] = pack.formats[language]['forms']['siteAccount']
    zone = _zone(None)
    if facts.get('at'):
        values['markedAt'] = form(pack, language, 'stamp', **moment_gaps(pack, language, _moment(facts['at'], zone)))
    number = facts.get('booking_number')
    if isinstance(number, str) and re.fullmatch(r'[1-9][0-9]{7}', number):
        values['number'] = form(pack, language, 'number', a=number[:4], b=number[4:])
    if facts.get('starts_at'):
        values['when'] = form(pack, language, 'when', **moment_gaps(pack, language, _moment(facts['starts_at'], zone)))
    names = facts.get('service_names')
    if names:
        values['service'] = _localised(names, language) or ''
    if type(facts.get('limit')) is int:
        values['limit'] = str(facts['limit'])
    values.update(_common(pack, language))
    return values


def account_values(pack: Pack, facts: Mapping, language: str, opened: Mapping | None = None) -> dict:
    """Her account messages (subject `account`; today only `invite`, plan session 3.5 §4.2; interfaces §8, §9):
    `astroShort` from her entry in the pack's `people` (the snapshot names only her id), the officer lines, and the
    values opened from the row's sealed text (`inviteId`, `user`, `herMobile`, sealed in E.164 and written here as
    the pack's phone form). The snapshot never carries her username or number."""
    values: dict = {}
    provider = facts.get('provider_id')
    if isinstance(provider, str):
        short = _short_name(pack, provider, {}, language)
        if short:
            values['astroShort'] = short
    values.update(_common(pack, language))
    for name in ('inviteId', 'user', 'herMobile'):
        value = (opened or {}).get(name)
        if isinstance(value, str) and value:
            values[name] = phone_words(pack, language, value) if name == 'herMobile' else value
    return values


# ---------- making one message (S4 calls this; the email lanes call render_email) ----------
def meeting_values(pack: Pack, language: str, service: Mapping, values: Mapping) -> dict:
    """G1: how the booking's chosen kind happens, in the pack's words (`{meeting}`, from the kind's line) and, for a
    visit, its place (`{venue}`, `{address}`, `{mapUrl}`). A pack without the kind's line gives no `{meeting}`: a
    template naming it is then not made (`_need_values`), never sent with a bare gap."""
    out: dict = {}
    kind = service.get('meeting')
    place = service.get('location')
    if kind == 'in_person' and isinstance(place, Mapping):
        for name, key in (('venue', 'name'), ('address', 'address'), ('mapUrl', 'maps_url')):
            if isinstance(place.get(key), str) and place[key]:
                out[name] = place[key]
    line = pack.formats[language]['forms'].get(MEETING_LINES.get(kind, INTERNAL_LINE if kind == 'internal' else ''))
    if isinstance(line, str) and line:
        known = dict(values, **out)
        if all(known.get(name) not in (None, '') for name in gaps_of(line)):
            out['meeting'] = GAP.sub(lambda m: str(known[m.group(1)]), line)
    return out


def meeting_words_missing(pack: Mapping, document: Mapping) -> str | None:
    """G1 (gains section 2): the first pack line missing for the kinds the document's services list (every service,
    enabled or not), named `formats.<language>.forms.<line>`, kinds in the order google_meet, phone, in_person and
    languages in the pack's order; None when every line is there. SQL message_pack_meeting_words (065), which refuses
    the pack save; shared vectors `tests/fixtures/format-3-gains/meetings.json` (`pack_words`)."""
    services = document.get('services') if isinstance(document, Mapping) else None
    offered = {kind for service in (services if type(services) is list else [])
               if isinstance(service, Mapping) and type(service.get('meetings')) is list
               for kind in service['meetings'] if isinstance(kind, str)}
    languages = pack.get('languages') if isinstance(pack, Mapping) else None
    formats = pack.get('formats') if isinstance(pack, Mapping) else None
    for kind, line_name in MEETING_LINES.items():
        if kind not in offered:
            continue
        for language in (languages if type(languages) is list else []):
            entry = formats.get(language) if isinstance(formats, Mapping) and isinstance(language, str) else None
            forms = entry.get('forms') if isinstance(entry, Mapping) else None
            line = forms.get(line_name) if isinstance(forms, Mapping) else None
            if not (isinstance(line, str) and line):
                return 'formats.' + str(language) + '.forms.' + line_name
    return None


def calendar_key(pack: Pack, language: str, meeting) -> str:
    """The calendar words' index entry: the one for the booking's kind when the pack has it (G1), else `-`."""
    names = {kind: name for name, kind in MEETING_NAMES.items()}
    specific = 'cal|calendar|' + language + '|' + names[meeting] if meeting in names else None
    return specific if specific in pack.index else 'cal|calendar|' + language + '|-'


VISITOR_FILES = {'booking': 'confirmation', 'moved': 'moved', 'cancelled': 'cancelled'}


def _values_for(pack: Pack, subject: str, facts: Mapping, language: str, channel: str, state: Mapping,
                extra: Mapping | None, kind_id: str | None = None) -> dict:
    if subject == 'booking':
        values = booking_values(pack, facts, language, channel, state, kind_id)
    elif subject == 'interest':
        values = interest_values(pack, facts, language, channel)
    elif subject == 'team':
        values = team_values(pack, facts, language)
    elif subject == 'code':
        values = {}
    elif subject == 'account':
        # Her values are opened from the sealed text and written by account_values alone (never merged raw).
        values, extra = account_values(pack, facts, language, extra), None
    else:
        raise NotSendable('message_pack_missing')
    if extra:
        values.update({k: v for k, v in extra.items() if isinstance(k, str) and isinstance(v, str)})
    if subject == 'booking':
        values.update(link_values(pack, language, values))
    return values


def _need_values(templates, values: Mapping, links: Mapping) -> None:
    """Every gap of every chosen part must have a value: a missing fact is never sent as a bare {gap}."""
    for template in templates:
        for name in template.gaps:
            if values.get(name) in (None, ''):
                raise NotSendable('message_pack_missing')


def _part(templates, part: str):
    return next((t for t in templates if t.part == part), None)


def _templates(pack: Pack, kind: Kind, channel: str, language: str, key: str, recorded) -> list:
    chosen = pack.message(kind.id, channel, language, state_from_key(kind, key))
    if recorded is not None and list(recorded) != [t.key for t in chosen]:
        raise NotSendable('message_pack_missing')  # the recorded keys are not this pack's for that state
    return chosen


def render_whatsapp(pack: Pack, templates: list, language: str, values: Mapping, state: Mapping, kind: Kind) -> dict:
    body = _part(templates, 'body')
    record = pack.registration(body)
    if record is None:
        raise NotSendable('template_unregistered')
    fit = prep(pack, values, 'wa', language, state)
    header, buttons = _part(templates, 'header'), _part(templates, 'buttons')
    button_values = []
    for item in (buttons.items if buttons else []):
        names = gaps_of(pack.links[item['u']][language])
        button_values.append(fit[names[0]] if names else None)
    return {'template_name': record['name'], 'language': record['language'],
            'header': [fit[name] for name in header.gaps] if header else [],
            'body': [fit[name] for name in body.gaps], 'buttons': button_values,
            'text': text(pack, body.text, 'wa', language, values, state)}


def render_sms(pack: Pack, templates: list, language: str, values: Mapping, state: Mapping) -> dict:
    body = _part(templates, 'body')
    record = pack.registration(body)
    if record is None:
        raise NotSendable('template_unregistered')
    fit = prep(pack, values, 'sms', language, state)
    return {'flow_id': record['flow_id'], 'values': [fit[name] for name in body.gaps],
            'text': text(pack, body.text, 'sms', language, values, state)}


def _calendar_files(pack: Pack, kind_id: str, facts: Mapping, language: str, values: Mapping, state: Mapping,
                    organizer: tuple) -> list:
    """The visitor's calendar files (§4.9): the confirmation one, the moved two, the cancelled one."""
    from . import calendar_file
    if kind_id not in VISITOR_FILES or not isinstance(facts.get('booking'), Mapping):
        return []
    booking = facts['booking']
    host = pack.site.split('://', 1)[1].split(':', 1)[0]
    number = values.get('bookingNo')
    words = {}
    snapshot = booking.get('service_snapshot') if isinstance(booking.get('service_snapshot'), Mapping) else {}
    for key in pack.index[calendar_key(pack, language, snapshot.get('meeting'))]:
        template = pack.templates[key]
        words[template.part] = text(pack, template.text, 'other', language, values, state)
    # G1: a visit's file names its place (the business's own, never a visitor's detail).
    place = snapshot.get('location') if snapshot.get('meeting') == 'in_person' else None
    where = (place['name'] + ', ' + place['address'] if isinstance(place, Mapping) and isinstance(place.get('name'), str)
             and isinstance(place.get('address'), str) else None)

    visitor = booking.get('email') if isinstance(booking.get('email'), str) and booking['email'] else None

    def event(method, uid, starts, ends, sequence, alarm=True):
        # A whole-event CANCEL lists its attendee (RFC 5546 §3.2.5; review (a) M8): the visitor.
        return calendar_file.CalendarEvent(method, uid, organizer[0], organizer[1], _moment(starts, _zone('UTC')),
                                           _moment(ends, _zone('UTC')), calendar_file.now(), words['iTitle'],
                                           words['iDesc'], words['iAlarm'] if alarm else None, sequence, host,
                                           visitor if method == 'CANCEL' else None,
                                           where if method == 'PUBLISH' else None)

    def uid(ical):
        return ical if isinstance(ical, str) and calendar_file.UID.fullmatch(ical) else calendar_file.default_uid(number, host)

    def earlier(previous, suffix):
        if not (isinstance(previous, Mapping) and previous.get('starts_at') and previous.get('ends_at')):
            return []
        return [calendar_file.attachment('booking-' + str(number) + suffix + '.ics',
                                         event('CANCEL', uid(previous.get('ical_uid')), previous['starts_at'],
                                               previous['ends_at'], 1, alarm=False))]
    current_uid = uid(facts.get('ical_uid'))
    name = 'booking-' + str(number) + '.ics'
    previous = facts.get('previous')
    if kind_id == 'cancelled':
        # 053: `ical_uid` and `previous` = the latest meeting made (the event her calendar holds), with its
        # times; the `<number>@<host>` UID only when no Meet was ever made.
        made = previous if isinstance(previous, Mapping) and previous.get('starts_at') and previous.get('ends_at') else booking
        return [calendar_file.attachment(name, event('CANCEL', current_uid, made['starts_at'], made['ends_at'], 1,
                                                     alarm=False))]
    files = [calendar_file.attachment(name, event('PUBLISH', current_uid, booking['starts_at'], booking['ends_at'], 0))]
    if kind_id == 'moved':
        return files + earlier(previous, '-earlier-time')
    if facts.get('change_kind') == 'contact_corrected' and isinstance(previous, Mapping) \
            and previous.get('email', booking.get('email')) == booking.get('email'):
        # The correction made a new event (D-101): the earlier one cancelled, while the email is unchanged
        # (review (a) M6); a changed address never held the earlier event.
        return files + earlier(previous, '-earlier-event')
    return files


def email_parts(templates: list) -> dict:
    parts: dict = {}
    for template in templates:
        if template.part in ('facts', 'links', 'sections', 'foot'):
            parts[template.part] = template.items
        elif template.part == 'button':
            parts['button'] = template.items[0]
        else:
            parts[template.part] = template.text
    return parts


def plain_template(parts: Mapping, language: str, links: Mapping) -> str:
    """`HV_MSG.pick(kind, 'mail')` from the parts, when the pack carries no `plain` part."""
    blocks = [[parts.get('heading') or ''], [parts.get('lead') or '']]
    if parts.get('facts'):
        blocks.append([x['k'] + ': ' + x['v'] for x in parts['facts']])
    if parts.get('button'):
        blocks.append([parts['button']['t'] + ': ' + links[parts['button']['u']][language]])
    if parts.get('after'):
        blocks.append([parts['after']])
    for x in parts.get('links') or []:
        blocks.append([x['t'] + ': ' + links[x['u']][language]])
    if parts.get('attach'):
        blocks.append([parts['attach']])
    for x in parts.get('sections') or []:
        blocks.append([x['h']] + list(x['t']) + ['- ' + y for y in x['l']])
    blocks.append(list(parts.get('foot') or []))
    out = []
    for block in blocks:
        kept = [line for line in block if line]
        if kept:
            out.append('\n'.join(kept))
    return '\n\n'.join(out)


def render_email(pack: Pack, templates: list, language: str, values: Mapping, state: Mapping, *, kind_id: str,
                 facts: Mapping, organizer: tuple | None = None) -> dict:
    """{subject, text, html, reply_to, attachments}: plain text and the HTML frame from the same parts."""
    from .message_layout import email_html
    parts = email_parts(templates)
    fit = prep(pack, values, 'mail', language, state)
    html = email_html(language=language, brand=pack.brand[language], site=pack.site, parts=parts, values=fit,
                      state=state, links=pack.links, fill=fill)
    subject = text(pack, parts['subject'], 'other', language, values, state)
    if not subject or len(subject) > 200 or any(c in subject for c in '\r\n'):
        raise NotSendable('message_pack_missing')
    reply = _part(templates, 'subject').reply
    reply_to = facts.get('reply_to') if reply == 'her' else None
    if reply == 'her' and not (isinstance(reply_to, str) and reply_to):
        reply_to = None
    attachments = _calendar_files(pack, kind_id, facts, language, values, state, organizer) if organizer else []
    plain = parts['plain'] if 'plain' in parts else plain_template(parts, language, pack.links)
    return {'subject': subject, 'text': text(pack, plain, 'other', language, values, state), 'html': html,
            'reply_to': reply_to, 'attachments': attachments}


def _organizer(pack: Pack, language: str) -> tuple:
    from .email_events import SENDER_ADDRESS
    return SENDER_ADDRESS, pack.brand[language]


def render(pack: Pack, job: Mapping) -> dict:
    """One claimed `message_jobs` row as its channel needs it (interfaces §7). Raises NotSendable(reason)."""
    if not isinstance(pack, Pack):
        raise NotSendable('message_pack_missing')
    try:
        # Template keys are made from their words, so a later revision that still holds every recorded key
        # makes exactly the queued words; one that changed them cannot, and the message is not sent (C3).
        recorded = job.get('template_keys')
        if (job.get('pack_revision') is not None and pack.revision is not None and job['pack_revision'] != pack.revision
                and (not recorded or any(key not in pack.templates for key in recorded))):
            raise NotSendable('message_pack_missing')
        kind = pack.kind(job['kind'])
        channel, language = job['channel'], job['language']
        if channel not in kind.channels or language not in pack.languages:
            raise NotSendable('message_pack_missing')
        state = state_from_key(kind, job['state'])
        templates = _templates(pack, kind, channel, language, job['state'], job.get('template_keys'))
        facts = job.get('snapshot') or {}
        values = _values_for(pack, job['subject'], facts, language, 'sms' if channel == 'sms' else channel, state,
                             job.get('values'), kind.id)
        _need_values(templates, values, pack.links)
        if channel == 'whatsapp':
            return render_whatsapp(pack, templates, language, values, state, kind)
        if channel == 'sms':
            return render_sms(pack, templates, language, values, state)
        organizer = _organizer(pack, language) if job['subject'] == 'booking' and kind.id in VISITOR_FILES else None
        return render_email(pack, templates, language, values, state, kind_id=kind.id, facts=facts, organizer=organizer)
    except NotSendable:
        raise
    except (PackInvalid, KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise NotSendable('message_pack_missing') from None


__all__ = ['calendar_key', 'meeting_values', 'people_values', 'link_values', 'my_booking_address', 'MY_BOOKING_FRAGMENT', 'her_phone', 'sms_parts_limit', 'sms_fits',
           'LANGUAGES', 'GRIDS', 'LIMIT_KEYS', 'STATE_KEYS', 'RELATIONS', 'INTERNAL_LINE', 'meeting_words_missing', 'MEETING_LINES', 'MEETING_NAMES',
           'from_store', 'render', 'render_email', 'render_sms', 'render_whatsapp', 'email_parts', 'booking_values', 'interest_values', 'team_values', 'account_values', 'state_from_key', 'her_contact', 'grouped_rupees',
           'time_words', 'moment_gaps', 'form', 'amount',
           'CONDS', 'NotSendable', 'Pack', 'PackInvalid', 'Template', 'all_hold', 'cond', 'fill', 'flat', 'gaps_of',
           'gsm', 'holds', 'js_head', 'js_len', 'keep_lines', 'pack_digest', 'parse', 'prep', 'sms_count',
           'state_key', 'submit_form', 'text']
