"""Versions 1 and 2 → settings format 3: the conversion of one website's settings (contract docs/settings-conversion.md).

A pure function: it reads nothing and writes nothing. The move tool (`tools/install/move.py`) reads the saved document
from the database, the installation document, the conversion facts and the counts, calls `convert`, then saves the result
in one transaction through the operator saves (066). Nothing here is imported by anything that serves requests.

Every refusal is a plain list (`ConversionRefused.problems`), raised before anything is made, so the move stops before it
writes anything. Facts are never invented: every business fact comes from the conversion facts file, and each one names
where it was read (`sources`). The same inputs give byte-identical outputs (no clock, no randomness, sorted keys).
"""
from collections.abc import Mapping
from dataclasses import dataclass
import copy
import hashlib
import json
import re

FACTS = 'conversion-facts/1'
REPORT = 'settings-conversion-report/1'
LEGACY_PROVIDER = 'default'
PROVIDER_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
LOGIN = re.compile(r'[a-z][a-z0-9_]{0,62}\Z')
PHONE = re.compile(r'\+[1-9][0-9]{6,14}\Z')
RECEIPT_PREFIX = re.compile(r'[A-Z]{1,4}\Z')

# What a saved document may hold (settings.py, versions 1 and 2): anything else refuses the conversion with its path.
V1_MEMBERS = frozenset({'version', 'timezone', 'services', 'weekly_windows', 'slot_step_minutes', 'notice_minutes',
                        'horizon_days', 'buffer_before_minutes', 'buffer_after_minutes', 'booking_verification',
                        'required_contacts', 'meeting', 'email_budget'})
V2_MEMBERS = (V1_MEMBERS - {'weekly_windows'}) | {'resources', 'payment_methods', 'location', 'display_duration',
                                                   'appointment_changes'}
SERVICE_MEMBERS = {1: frozenset({'id', 'name', 'enabled', 'duration_minutes', 'pricing', 'required_preparation'}),
                   2: frozenset({'id', 'name', 'enabled', 'duration_minutes', 'pricing', 'required_preparation',
                                 'resource_id'})}
WINDOW_MEMBERS = {1: frozenset({'weekday', 'start', 'end'}),
                  2: frozenset({'weekday', 'start', 'end', 'start_grace_minutes', 'extra_starts'})}
RESOURCE_MEMBERS = frozenset({'id', 'name', 'weekly_windows'})
KEPT = ('timezone', 'slot_step_minutes', 'notice_minutes', 'buffer_before_minutes', 'buffer_after_minutes',
        'booking_verification', 'required_contacts', 'meeting', 'email_budget')
# The members format 3 keeps from version 2 as they are (contract §4.2).
KEPT_V2 = ('location', 'display_duration')

FACT_MEMBERS = frozenset({'facts', 'provider_word', 'offer_word', 'providers', 'sources'})
# Chunk 04 A1 (RD-78, RD-88): a version 2 website offering both routes keeps both for every provider, so the former fact
# `payment_route` (which route to keep) is no longer asked; a facts file still carrying it refuses with its own sentence.
RETIRED_FACTS = {'payment_route': 'facts.payment_route is no longer a conversion fact: both payment routes are kept.'}
PROVIDER_FACTS = frozenset({'names', 'seller', 'direct_note'})
PROVIDER_FACTS_OPTIONAL = frozenset({'contact'})
SELLER_FACTS = frozenset({'legal_name', 'phone', 'email', 'address', 'gstin', 'receipt_prefix'})
CONTACT_LINES = frozenset({'whatsapp', 'phone', 'email', 'map'})
HIDDEN_CONTACT = {'whatsapp': {'shown': False, 'value': None}, 'phone': {'shown': False, 'value': None},
                  'email': {'shown': False, 'value': None},
                  'map': {'shown': False, 'kind': None, 'label': None, 'url': None}}
COUNT_MEMBERS = frozenset({'upcoming_bookings', 'open_reviews', 'google_resources', 'payment_account'})
# 2.0's addresses that are gone (contracts/surfaces.json): a declared surface under one of them is dropped.
RETIRED = ('/studio', '/enquiries-studio', '/company', '/api/company', '/api/provider', '/api/studio',
           '/api/enquiry-studio')
RETIRED_KEPT = ('/company/google-repair', '/api/company/google-repair.js', '/api/company/resources/owner-start',
                '/api/company/resources/connect-start', '/api/company/resources/callback')
# The WhatsApp and SMS limits format 3 requires; both channels stay off, so they have no effect (contract §4).
MESSAGE_LIMITS = {'daily_limit': 200, 'code_daily_limit': 50}
# Chunk 04 B5 (RD-79): the day-before reminder starts on by email for every moved website; WhatsApp and SMS follow only
# once the owner switches a channel on (RD-81).
REMINDER_CELL = {'whatsapp': False, 'sms': False, 'email': True}


class ConversionRefused(ValueError):
    """The conversion cannot be made; `problems` is the plain list of what is missing or wrong (no value is shown)."""

    def __init__(self, problems):
        self.problems = tuple(problems)
        super().__init__('conversion_refused')


@dataclass(frozen=True)
class Conversion:
    document: dict
    profiles: dict
    pack: dict
    installation_changes: dict
    report: dict


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _copy(value):
    return copy.deepcopy(value)


def _text(value, low, high):
    return (type(value) is str and low <= len(value) <= high and value.strip() == value
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _minutes(value):
    hour, minute = value.split(':')
    return int(hour) * 60 + int(minute)


def _clock(minutes):
    return '%02d:%02d' % divmod(minutes, 60)


class _Record:
    """The report's field list, in the order the mapping met them."""

    def __init__(self):
        self.fields = []

    def add(self, path, action, source, target, reason):
        self.fields.append({'path': path, 'action': action, 'from': source, 'to': target, 'reason': reason})


# ---------- the inputs ----------
def _members(saved, version, problems):
    """Contract §4.3: a member the tables do not name refuses the conversion with its path; nothing is dropped silently."""
    allowed = V1_MEMBERS if version == 1 else V2_MEMBERS
    for name in sorted(set(saved) - allowed):
        problems.append('saved.' + name + ' is a member the conversion does not know.')
    for index, service in enumerate(saved.get('services') or []):
        if isinstance(service, Mapping):
            for name in sorted(set(service) - SERVICE_MEMBERS[version]):
                problems.append('saved.services[%d].%s is a member the conversion does not know.' % (index, name))
    places = ([('weekly_windows', saved.get('weekly_windows'))] if version == 1 else
              [('resources[%d].weekly_windows' % i, r.get('weekly_windows'))
               for i, r in enumerate(saved.get('resources') or []) if isinstance(r, Mapping)])
    if version == 2:
        for index, resource in enumerate(saved.get('resources') or []):
            if isinstance(resource, Mapping):
                for name in sorted(set(resource) - RESOURCE_MEMBERS):
                    problems.append('saved.resources[%d].%s is a member the conversion does not know.' % (index, name))
    for path, windows in places:
        for index, window in enumerate(windows or []):
            if isinstance(window, Mapping):
                for name in sorted(set(window) - WINDOW_MEMBERS[version]):
                    problems.append('saved.%s[%d].%s is a member the conversion does not know.' % (path, index, name))


def _saved(saved):
    from appointment_system.errors import Rejected
    from . import legacy
    if not isinstance(saved, Mapping) or type(saved.get('version')) is not int or saved['version'] not in (1, 2):
        raise ConversionRefused(['The saved document is not a version 1 or version 2 document.'])
    problems = []
    _members(saved, saved['version'], problems)
    if problems:
        raise ConversionRefused(problems)
    try:
        # Chunk 03 (J10): the version 1/2 reader moved here from the engine, which serves format 3 alone.
        return legacy.parse(_copy(dict(saved)))
    except (Rejected, ValueError, TypeError):
        raise ConversionRefused(['The saved document is not a valid version %d document.' % saved['version']]) from None


def _installation(installation):
    from appointment_system.errors import Rejected
    from appointment_system.settings import Installation
    try:
        return Installation.parse(_copy(dict(installation))).document
    except (Rejected, ValueError, TypeError, AttributeError):
        raise ConversionRefused(['The installation document is not valid.']) from None


def _provider_ids(saved):
    return [LEGACY_PROVIDER] if saved['version'] == 1 else [r['id'] for r in saved['resources']]


def _routes(saved):
    """The routes the saved document offers, in format 3's words: `online`, `direct` (version 2's `at_clinic`), or both."""
    return ('online',) if saved['version'] == 1 else tuple(
        route for route, method in (('online', 'online'), ('direct', 'at_clinic')) if method in saved['payment_methods'])


def _website_account(saved):
    """Chunk 04 A3: the website's one payment account, only where the version 2 settings already pay every provider
    into it: a version 2 document with the online route and more than one provider (1.x keeps one account per
    installation). A single provider keeps it as her own, as before."""
    return saved['version'] == 2 and 'online' in _routes(saved) and len(saved['resources']) > 1


def _facts(facts, saved, problems):
    """Contract §3: required facts present, nothing extra, every fact's source written."""
    if not isinstance(facts, Mapping):
        problems.append('The conversion facts are not a JSON object.')
        return None
    for name in sorted(FACT_MEMBERS - set(facts)):
        problems.append('facts.' + name + ' is missing.')
    for name in sorted(set(facts) - FACT_MEMBERS):
        problems.append(RETIRED_FACTS.get(name, 'facts.' + str(name)[:80] + ' is not a conversion fact.'))
    if facts.get('facts') != FACTS:
        problems.append('facts.facts must be "' + FACTS + '".')
    paths = []
    for word in ('provider_word', 'offer_word'):
        value = facts.get(word)
        if word in facts:
            if not isinstance(value, Mapping) or set(value) != {'en'} or not _text(value.get('en'), 1, 40):
                problems.append('facts.%s must be {"en": 1 to 40 characters}.' % word)
            paths.append(word + '.en')
    expected = _provider_ids(saved)
    providers = facts.get('providers')
    if 'providers' in facts and not isinstance(providers, Mapping):
        problems.append('facts.providers must be an object keyed by provider id.')
        providers = {}
    providers = providers or {}
    for provider in expected:
        if provider not in providers:
            problems.append('facts.providers.' + provider + ' is missing (the document lists that provider).')
    for provider in sorted(set(providers) - set(expected)):
        problems.append('facts.providers.' + str(provider)[:80] + ' is not a provider of the document.')
    prefixes = {}
    for provider in [p for p in expected if p in providers]:
        _provider_facts(provider, providers[provider], problems, paths, prefixes)
    sources = facts.get('sources')
    if 'sources' in facts:
        if not isinstance(sources, Mapping):
            problems.append('facts.sources must be an object: fact path → where it was read.')
        else:
            for path in paths:
                if not _text(sources.get(path), 1, 300):
                    problems.append('facts.sources.' + path + ' is missing: every fact names where it was read.')
            for path in sorted(set(sources) - set(paths)):
                problems.append('facts.sources.' + str(path)[:120] + ' names no fact.')
    return facts


def _provider_facts(provider, value, problems, paths, prefixes):
    where = 'facts.providers.' + provider
    if not isinstance(value, Mapping):
        problems.append(where + ' must be an object.')
        return
    for name in sorted(PROVIDER_FACTS - set(value)):
        problems.append(where + '.' + name + ' is missing.')
    for name in sorted(set(value) - PROVIDER_FACTS - PROVIDER_FACTS_OPTIONAL):
        problems.append(where + '.' + name + ' is not a conversion fact.')
    names = value.get('names')
    if 'names' in value:
        if not isinstance(names, Mapping) or set(names) != {'en'} or not _text(names.get('en'), 1, 80):
            problems.append(where + '.names must be {"en": 1 to 80 characters}.')
        paths.append('providers.' + provider + '.names.en')
    note = value.get('direct_note')
    if 'direct_note' in value:
        from appointment_system.settings import FORBIDDEN_IN_DIRECT_NOTE
        if not isinstance(note, Mapping) or set(note) != {'en'} or not _text(note.get('en'), 1, 80):
            problems.append(where + '.direct_note must be {"en": 1 to 80 characters}.')
        elif FORBIDDEN_IN_DIRECT_NOTE.search(note['en']):
            problems.append(where + '.direct_note may not hold a phone number, an email address or a link.')
        paths.append('providers.' + provider + '.direct_note.en')
    seller = value.get('seller')
    if 'seller' in value:
        _seller_facts(provider, seller, problems, paths, prefixes)
    if 'contact' in value:
        contact = value['contact']
        if not isinstance(contact, Mapping) or set(contact) != CONTACT_LINES:
            problems.append(where + '.contact must hold exactly the profile\'s four lines '
                                    '(whatsapp, phone, email, map), each in the profile\'s own shape.')
        paths.append('providers.' + provider + '.contact')


def _seller_facts(provider, seller, problems, paths, prefixes):
    from appointment_system.settings import GSTIN, seller_email
    where = 'facts.providers.' + provider + '.seller'
    if not isinstance(seller, Mapping) or set(seller) != SELLER_FACTS:
        problems.append(where + ' must hold exactly legal_name, phone, email, address, gstin and receipt_prefix.')
        return
    for name in sorted(SELLER_FACTS):
        paths.append('providers.' + provider + '.seller.' + name)
    if not _text(seller['legal_name'], 1, 150):
        problems.append(where + '.legal_name must be 1 to 150 characters.')
    if type(seller['phone']) is not str or not PHONE.fullmatch(seller['phone']):
        problems.append(where + '.phone must be a phone number in +<country><number> form.')
    if not seller_email(seller['email']):
        problems.append(where + '.email must be a lower-case email address.')
    if seller['address'] is not None and not _text(seller['address'], 1, 300):
        problems.append(where + '.address must be 1 to 300 characters, or null.')
    if seller['gstin'] is not None and (type(seller['gstin']) is not str or not GSTIN.fullmatch(seller['gstin'])):
        problems.append(where + '.gstin must be a GSTIN, or null.')
    prefix = seller['receipt_prefix']
    if type(prefix) is not str or not RECEIPT_PREFIX.fullmatch(prefix):
        problems.append(where + '.receipt_prefix must be 1 to 4 capital letters.')
    elif prefix in prefixes:
        problems.append(where + '.receipt_prefix is already used by provider ' + prefixes[prefix] + '.')
    else:
        prefixes[prefix] = provider


def _counts(counts, providers, problems):
    if not isinstance(counts, Mapping) or set(counts) != COUNT_MEMBERS:
        problems.append('The counts must hold exactly upcoming_bookings, open_reviews, google_resources and '
                        'payment_account.')
        return
    upcoming = counts['upcoming_bookings']
    if not isinstance(upcoming, Mapping) or any(type(v) is not int or v < 0 for v in upcoming.values()):
        problems.append('counts.upcoming_bookings must map each provider to a whole number.')
    else:
        for provider in sorted(set(upcoming) - set(providers)):
            problems.append('The database holds upcoming bookings for ' + str(provider)[:80] +
                            ', which the document does not list.')
    if type(counts['open_reviews']) is not int or counts['open_reviews'] < 0:
        problems.append('counts.open_reviews must be a whole number.')
    resources = counts['google_resources']
    if not isinstance(resources, Mapping) or any(type(v) is not str or not re.fullmatch(r'[a-z_]{1,60}', v)
                                                 for v in resources.values()):
        problems.append('counts.google_resources must map each resource to its state.')
    account = counts['payment_account']
    if account is not None and (type(account) is not str or not re.fullmatch(r'[a-z_]{1,60}', account)):
        problems.append('counts.payment_account must be a state, or null.')


# ---------- the hours ----------
def _hours_v1(saved, problems):
    """Version 1's windows already mean "works from start, stops at end", as format 3's hours do (043:142)."""
    hours, days = [], {}
    for window in saved['weekly_windows']:
        start, end = _minutes(window['start']), _minutes(window['end'])
        if end >= 1440:
            problems.append('weekly_windows: a window ending at 24:00 (weekday %d) has no format 3 form; '
                            'end it at 23:55 or earlier first.' % window['weekday'])
        days.setdefault(window['weekday'], []).append((start, end))
        hours.append({'weekday': window['weekday'], 'start': window['start'], 'end': window['end'],
                      'start_grace_minutes': 0, 'extra_starts': []})
    for day, spans in sorted(days.items()):
        spans.sort()
        for (_, end), (start, _) in zip(spans, spans[1:]):
            if start <= end:
                problems.append('weekly_windows: two windows touch on weekday %d (%s); format 3 needs a gap '
                                'between them, and joining them would offer starts version 1 does not.'
                                % (day, _clock(start)))
    return hours


def _hours_v2(resource, durations, problems):
    """Version 2's end is the last start (038); format 3's end is when she stops (043:142). With one length per
    provider, the end moves later by that length, so the same starts are offered (the equality proof)."""
    where = 'resources.' + resource['id']
    if len(durations) != 1:
        problems.append(where + (' has no service' if not durations else
                                 ' has services of different lengths (%s minutes)' % ', '.join(map(str, sorted(durations))))
                        + '; format 3\'s hours can keep version 2\'s last starts only for one length per provider.')
        return []
    length = next(iter(durations))
    hours, days = [], {}
    for window in resource['weekly_windows']:
        start, end, grace = _minutes(window['start']), _minutes(window['end']), window['start_grace_minutes']
        closing = end + length
        if closing > 1435 or closing + grace >= 1440:
            problems.append(where + ': the window from %s on weekday %d would end after midnight in format 3.'
                            % (window['start'], window['weekday']))
            continue
        days.setdefault(window['weekday'], []).append((start, closing + grace))
        hours.append({'weekday': window['weekday'], 'start': window['start'], 'end': _clock(closing),
                      'start_grace_minutes': grace, 'extra_starts': list(window['extra_starts'])})
    for day, spans in sorted(days.items()):
        spans.sort()
        for (_, last), (start, _) in zip(spans, spans[1:]):
            if start <= last:
                problems.append(where + ': two windows on weekday %d come closer than the %d-minute service; '
                                'format 3 refuses windows that touch.' % (day, length))
    return hours


# ---------- the document ----------
def _payment(routes, website, fact):
    """Her `payment`: one route as before (absent `direct` means "not online"); both routes `online` and `direct`
    (chunk 04 A1); `account: "website"` where the website's one account pays every provider (A3)."""
    payment = {'online': 'online' in routes, 'direct_note': {'en': fact['direct_note']['en']}}
    if len(routes) > 1:
        payment['direct'] = True
    if website:
        payment['account'] = 'website'
    return payment


def _provider(provider_id, fact, routes, website, record):
    seller = fact['seller']
    entry = {'id': provider_id, 'status': 'active', 'shown': True, 'names': {'en': fact['names']['en']},
             'booking': True, 'payment': _payment(routes, website, fact),
             'cancellation': {'rule': 'talk', 'hours': None},
             'self_service': {'hours_and_leave': False, 'contact_lines': False, 'see_enquiries': False},
             'message_language': 'en',
             'seller': {'legal_name': {'en': seller['legal_name']},
                        'address': None if seller['address'] is None else {'en': seller['address']},
                        'phone': seller['phone'], 'email': seller['email'], 'gstin': seller['gstin'],
                        'receipt_prefix': seller['receipt_prefix']}}
    base = 'providers.' + provider_id
    record.add(base + '.status', 'added', None, 'active', 'every provider of a moved website is active and shown')
    record.add(base + '.names', 'added', 'facts.providers.' + provider_id + '.names', base + '.names',
               'the display name, from the conversion facts')
    record.add(base + '.seller', 'added', 'facts.providers.' + provider_id + '.seller', base + '.seller',
               'numbered receipts need the seller details, from the conversion facts')
    record.add(base + '.payment', 'added', None, base + '.payment',
               ('paid online or directly, as the visitor chooses' if len(routes) > 1 else
                'paid ' + ('online' if routes == ('online',) else 'directly')) +
               '; the note is shown only while she is paid directly (from the conversion facts)')
    if website:
        record.add(base + '.payment.account', 'added', None, 'website',
                   'version 2 pays every provider into the website\'s one payment account')
    record.add(base + '.cancellation', 'added', None, 'talk',
               'visitors change or cancel by contacting the website, as on 1.x; the staff side keeps 1.x\'s rule')
    record.add(base + '.self_service', 'added', None, 'off', 'she has no self-service on 1.x')
    record.add(base + '.message_language', 'added', None, 'en', 'a moved website is in English')
    return entry


def _services(saved, record):
    services = []
    for index, service in enumerate(saved['services']):
        provider = LEGACY_PROVIDER if saved['version'] == 1 else service['resource_id']
        services.append({'id': service['id'], 'provider_id': provider, 'enabled': service['enabled'],
                         'names': {'en': service['name']}, 'duration_minutes': service['duration_minutes'],
                         'pricing': _copy(service['pricing']),
                         'required_preparation': list(service['required_preparation'])})
    record.add('services', 'mapped', 'services', 'services',
               'each keeps its id, state, length, price and preparation; gains provider_id and names.en')
    return services


def _site(saved, installation, routes, record):
    enquiry = any(item['class'] == 'enquiry' for item in installation['surfaces'])
    online = 'online' in routes
    record.add('site.online_payment', 'added', None, online,
               ('the online route kept' if online else 'version 2 offers no online route') if saved['version'] == 2
               else 'version 1 is paid online')
    record.add('site.enquiry', 'added', None, enquiry,
               'on: the installation declares the contact form' if enquiry else
               'off: the installation declares no contact form')
    record.add('site.offers', 'added', None, False, 'a moved website has no offers')
    record.add('site.booking_for_someone_else', 'added', None, False, 'not on 1.x')
    record.add('site.birth_details', 'added', None, False, 'not on 1.x')
    return {'online_payment': online, 'offers': False, 'enquiry': enquiry,
            'booking_for_someone_else': False, 'birth_details': False}


def _messages(saved, enquiry, record):
    clinic = saved['version'] == 2
    cell = lambda on: {'whatsapp': False, 'sms': False, 'email': on}  # noqa: E731
    grid = {'booking_confirmation': cell(True), 'booking_changed': cell(True), 'booking_new': cell(True),
            'enquiry_new': cell(enquiry), 'enquiry_received': cell(enquiry), 'booking_reminder': dict(REMINDER_CELL)}
    record.add('messages.channels', 'added', None, 'email only',
               'G6: a moved website sends email only; WhatsApp and SMS stay off until switched on (RD-81)')
    record.add('messages.grid', 'added', None, 'the cells 1.x sends',
               'the visitor\'s confirmation and changes; her notices (1.x sends them to the ' +
               ('doctor' if clinic else 'website owner') + ')' + ('; the contact form\'s notice and thank-you'
                                                                  if enquiry else ''))
    record.add('messages.grid.booking_reminder', 'added', None, 'email',
               'the day-before reminder starts on by email, WhatsApp and SMS off (chunk 04 B5); '
               'reminder_hours_before absent: 24 hours')
    record.add('messages.team_copy', 'added', None, clinic,
               '1.x copies every doctor\'s notice to the team' if clinic else '1.x sends the team no copy')
    record.add('messages.daily_limit', 'added', None, MESSAGE_LIMITS['daily_limit'],
               'WhatsApp and SMS are off, so the limit has no effect')
    record.add('messages.code_daily_limit', 'added', None, MESSAGE_LIMITS['code_daily_limit'],
               'WhatsApp and SMS are off, so the limit has no effect')
    return {'channels': {'whatsapp': False, 'sms': False, 'email': True}, 'grid': grid, 'team_copy': clinic,
            **MESSAGE_LIMITS}


def _document(saved, installation, facts, record, problems):
    version = saved['version']
    routes, website = _routes(saved), _website_account(saved)
    record.add('version', 'mapped', 1 if version == 1 else 2, 3, 'the one-way save to format 3')
    for name in KEPT:
        record.add(name, 'kept', name, name, 'the same member in format 3')
    if saved['horizon_days'] >= 365:
        problems.append('horizon_days is 365; format 3 counts today as the first day and allows at most 365, so '
                        'version %d\'s last day cannot be kept.' % version)
    record.add('horizon_days', 'mapped', 'horizon_days', 'horizon_days + 1',
               'format 3 counts today as the first day (043:93); version %d counts the days after today' % version)
    document = {name: _copy(saved[name]) for name in KEPT}
    document.update(version=3, languages=['en'], horizon_days=min(saved['horizon_days'] + 1, 365),
                    provider_word={'en': facts['provider_word']['en']}, offer_word={'en': facts['offer_word']['en']},
                    offers=[])
    record.add('languages', 'added', None, ['en'], 'G6: a moved website is in English')
    record.add('provider_word', 'added', 'facts.provider_word', 'provider_word', 'from the conversion facts')
    record.add('offer_word', 'added', 'facts.offer_word', 'offer_word',
               'format 3 requires it even with no offers; from the conversion facts')
    record.add('offers', 'added', None, [], 'a moved website has no offers')
    if version == 1:
        document.update(location=None, display_duration=True)
        record.add('location', 'added', None, None, 'the website\'s meeting is not in person')
        record.add('display_duration', 'added', None, True,
                   'the 1.x booking page shows every length (browser/booking/experience-contract.mjs showDuration)')
        record.add('appointment_changes', 'kept', None, None,
                   'absent, so the staff side keeps 1.x\'s rule (legacy_notice) and its late-change limits')
    else:
        for name in KEPT_V2:
            document[name] = _copy(saved[name])
            record.add(name, 'kept', name, name, 'the same member in format 3')
        if 'appointment_changes' in saved:
            document['appointment_changes'] = saved['appointment_changes']
            record.add('appointment_changes', 'kept', 'appointment_changes', 'appointment_changes',
                       'the staff side\'s change rule')
        else:
            record.add('appointment_changes', 'kept', None, None,
                       'absent, so the staff side keeps 1.x\'s rule (legacy_notice) and its late-change limits')
        record.add('payment_methods', 'mapped', 'payment_methods', 'providers[].payment',
                   'at_clinic is the direct route' + ('; both routes are kept for every provider, and the visitor '
                                                      'chooses (chunk 04 A1)' if len(routes) > 1 else ''))
        for method in saved['payment_methods']:
            record.add('payment_methods.' + method, 'kept', method, 'online' if method == 'online' else 'direct',
                       'the route kept' if len(routes) == 1 else 'both routes kept')
    record.add('lookup', 'kept', None, None,
               'absent: visitors find a booking by their name and phone, as on 1.x (chunk 04 B3)')
    document['site'] = _site(saved, installation, routes, record)
    document['messages'] = _messages(saved, document['site']['enquiry'], record)
    providers = facts['providers']
    document['providers'] = [_provider(p, providers[p], routes, website, record) for p in _provider_ids(saved)]
    if version == 1:
        record.add('providers.' + LEGACY_PROVIDER, 'added', None, LEGACY_PROVIDER,
                   'G2: one provider "default", so upcoming bookings, claims and the calendar keep their resource')
    else:
        record.add('resources', 'mapped', 'resources', 'providers', 'one provider each, with its own id')
    document['services'] = _services(saved, record)
    return document


def _profiles(saved, facts, record, problems):
    profiles = {}
    if saved['version'] == 1:
        hours = {LEGACY_PROVIDER: _hours_v1(saved, problems)}
        record.add('weekly_windows', 'mapped', 'weekly_windows', 'profiles.default.hours',
                   'her hours; version 1\'s windows already end when she stops')
    else:
        hours = {}
        for resource in saved['resources']:
            durations = {s['duration_minutes'] for s in saved['services'] if s['resource_id'] == resource['id']}
            hours[resource['id']] = _hours_v2(resource, durations, problems)
        record.add('resources[].weekly_windows', 'mapped', 'resources[].weekly_windows', 'profiles.<id>.hours',
                   'grace minutes and extra starts kept; each end moves later by the provider\'s service length, '
                   'because version 2\'s end is the last start and format 3\'s is when she stops')
    for provider in _provider_ids(saved):
        fact = facts['providers'][provider]
        profiles[provider] = {'hours': hours[provider], 'contact_hours': [],
                              'contact': _copy(fact['contact']) if 'contact' in fact else _copy(HIDDEN_CONTACT),
                              'answering_phone': False}
        record.add('profiles.' + provider + '.contact', 'added',
                   'facts.providers.' + provider + '.contact' if 'contact' in fact else None, 'contact',
                   'the lines the website shows for her today' if 'contact' in fact else
                   'no lines; her notices use her seller email')
        record.add('profiles.' + provider + '.contact_hours', 'added', None, [], 'not on 1.x')
        record.add('profiles.' + provider + '.answering_phone', 'added', None, False, 'not on 1.x')
    return profiles


# ---------- the installation document (contract §5) ----------
def _installation_changes(saved, installation, provider_login, record, problems):
    if type(provider_login) is not str or not LOGIN.fullmatch(provider_login):
        problems.append('The provider login name must be a database login name (lower case, digits, underscores).')
    targets = installation['database_targets']
    logins = {target['role'] for target in targets.values()}
    if provider_login in logins and targets.get('provider', {}).get('role') != provider_login:
        problems.append('The provider login name is already another purpose\'s login.')
    web = targets['web']
    provider = targets.get('provider') or {'host': web['host'], 'database': web['database'], 'role': provider_login,
                                           'port': web['port'], 'pooling': web['pooling']}
    record.add('installation.database_targets.provider', 'kept' if 'provider' in targets else 'added', None,
               'provider', 'the plug\'s provider-scope actions connect as their own login (web\'s host and database)')
    surfaces, dropped = [], []
    for item in installation['surfaces']:
        path = item['path'].lower()
        retired = (any(path == p or path.startswith(p + '/') for p in RETIRED)
                   and not any(path == p or path.startswith(p + '/') for p in RETIRED_KEPT))
        (dropped if retired else surfaces).append(item)
    for item in dropped:
        record.add('installation.surfaces', 'dropped', item['class'], None,
                   'the address is retired in 2.0 (contracts/surfaces.json); it answers as one the website never had')
    record.add('installation.surfaces', 'kept', 'surfaces', 'surfaces', 'every other declared address')
    owners = {'client_email': installation['owners']['client_email']}
    record.add('installation.owners.agency_email', 'dropped', 'owners.agency_email', None,
               'RD-41: it leaves the committed file; the loader takes it from the hosting value BOOKING_TEAM_EMAIL')
    notifications = _copy(installation.get('resource_notifications', {}))
    if saved['version'] == 1:
        notifications[LEGACY_PROVIDER] = installation['sender']['reply_to']
        record.add('installation.resource_notifications.default', 'added', 'sender.reply_to', 'default',
                   'her notices go where 1.x sends the owner\'s copies (the reply address); format 3 sends them '
                   'to her notification address')
    elif notifications:
        record.add('installation.resource_notifications', 'kept', 'resource_notifications', 'resource_notifications',
                   '2.0 still reads them for bookings made before the move')
    if 'resource_calendars' in installation:
        record.add('installation.resource_calendars', 'kept', 'resource_calendars', 'resource_calendars',
                   'G7: it never lists "default"')
    if 'public_contacts' in installation:
        record.add('installation.public_contacts', 'kept', 'public_contacts', 'public_contacts',
                   '2.0 still reads them for bookings made before the move')
    if 'schedule_management' in installation:
        record.add('installation.schedule_management', 'dropped', 'schedule_management', None,
                   'the room\'s keys replace it')
    document = {key: _copy(value) for key, value in installation.items()
                if key not in ('schedule_management', 'resource_notifications', 'owners', 'surfaces')}
    document.update(owners=owners, surfaces=surfaces)
    document['database_targets'] = dict(_copy(targets), provider=provider)
    if notifications:
        document['resource_notifications'] = notifications
    return {'committed': document,
            'removed_from_committed': ['owners.agency_email'],
            'added': sorted(['database_targets.provider'] * ('provider' not in targets) +
                            ['resource_notifications.' + LEGACY_PROVIDER] * (saved['version'] == 1)),
            'dropped': sorted(['schedule_management'] * ('schedule_management' in installation) +
                              ['surfaces:' + item['path'] for item in dropped]),
            'kept': sorted(k for k in ('resource_calendars', 'public_contacts', 'resource_notifications')
                           if k in installation)}


def stored_installation(changes, team_email):
    """The installation document as the database stores it after the move: the committed file plus the team's address,
    which only the protected hosting value and the database hold (RD-41)."""
    document = _copy(changes['committed'])
    document['owners'] = dict(document['owners'], agency_email=team_email)
    return document


# ---------- the whole conversion ----------
def convert(saved: Mapping, installation: Mapping, facts: Mapping, *, counts: Mapping[str, int],
            provider_login: str) -> Conversion:
    """The format 3 document, each provider's profile row, the message pack, the installation changes and the report.

    `provider_login` is the database login the `provider` purpose will use (created by chunk 10's runbook); every other
    input is described in the contract. Raises `ConversionRefused` with the plain list of problems.
    """
    from appointment_system import settings_legacy
    from appointment_system.errors import Rejected
    from appointment_system.settings import BusinessSettings, provider_profile
    from appointment_system import message_pack
    from . import words
    saved = _saved(saved)
    installation = _installation(installation)
    problems = []
    _facts(facts, saved, problems)
    _counts(counts, _provider_ids(saved), problems)
    if problems:
        raise ConversionRefused(problems)
    record = _Record()
    document = _document(saved, installation, facts, record, problems)
    profiles = _profiles(saved, facts, record, problems)
    changes = _installation_changes(saved, installation, provider_login, record, problems)
    if problems:
        raise ConversionRefused(problems)
    try:
        document = BusinessSettings.parse(document, allow_default=settings_legacy.default_allowed(saved, document)).document
        profiles = {provider: provider_profile(row) for provider, row in profiles.items()}
    except Rejected as error:
        raise ConversionRefused(['The converted document breaks format 3\'s rule for ' +
                                 ', '.join(error.fields or ('settings',)) + '.']) from None
    made = words.pack(saved, document, installation)
    try:
        message_pack.parse(made.pack)
    except message_pack.PackInvalid as error:
        raise ConversionRefused(['The message pack breaks its format at ' + error.where + '.']) from None
    record.add('messages.pack', 'added', 'the 1.x email words', 'message pack',
               'G6: every line the pack controls says what 1.x says (the report\'s words table)')
    report = {'report': REPORT, 'source_version': saved['version'], 'document_digest': digest(document),
              'fields': record.fields, 'words': made.words, 'kinds': made.kinds,
              'counts': {'upcoming_bookings': dict(sorted(counts['upcoming_bookings'].items())),
                         'open_reviews': counts['open_reviews'],
                         'google_resources': dict(sorted(counts['google_resources'].items())),
                         'payment_account': counts['payment_account']}}
    return Conversion(document, profiles, made.pack, changes, json.loads(canonical(report)))


def report_markdown(report: Mapping) -> str:
    """`conversion-report.md`: the same content as the JSON report, as tables."""
    def cell(value):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
        return text.replace('|', '\\|').replace('\n', ' ')
    lines = ['# Settings conversion report', '',
             'Source: version %d. Converted document digest: `%s`.' % (report['source_version'],
                                                                        report['document_digest']),
             '', '## Fields', '', '| Path | Action | From | To | Reason |', '| --- | --- | --- | --- | --- |']
    lines += ['| %s | %s | %s | %s | %s |' % tuple(cell(f[k]) for k in ('path', 'action', 'from', 'to', 'reason'))
              for f in report['fields']]
    lines += ['', '## The email words (G6)', '', '| Line | 1.x | Format 3 | Kind |', '| --- | --- | --- | --- |']
    lines += ['| %s | %s | %s | %s |' % tuple(cell(w[k]) for k in ('line', 'before', 'after', 'kind'))
              for w in report['words']]
    lines += ['', '## Message kinds', '', '| 1.x | Format 3 |', '| --- | --- |']
    lines += ['| %s | %s |' % (cell(k['before']), cell(k['after'])) for k in report['kinds']]
    counts = report['counts']
    lines += ['', '## Counts', '', '| What | Count or state |', '| --- | --- |']
    lines += ['| upcoming bookings, %s | %d |' % (cell(p), n) for p, n in counts['upcoming_bookings'].items()]
    lines += ['| open payment reviews | %d |' % counts['open_reviews']]
    lines += ['| Google resource %s | %s |' % (cell(r), cell(s)) for r, s in counts['google_resources'].items()]
    lines += ['| payment account | %s |' % cell(counts['payment_account']), '']
    return '\n'.join(lines)
