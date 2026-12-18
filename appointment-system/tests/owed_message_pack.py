"""A synthetic format 3 message pack for the tests owed by P4 (chunk 03, lane T2); invented words only.

The pack is built the way the website's export tool builds one (P4 register C6): every template key is made from its
words (`<kind>.<channel>.<language>.<12 hex>`), every gap list and submit form is recomputed, every WhatsApp body's
`submit_digest` covers its header, body, footer and buttons (review (a) M2), and the digest covers the whole pack. It
holds both languages, WhatsApp, SMS and email for the booking kinds and the course interest, the team's notice (email,
English) and the code SMS, with every index entry the queueing rule (053 `queue_message_row`, 065 `message_state`)
asks for. `registered` holds every WhatsApp and SMS body unless a test leaves one out.

`build()` answers the pack as a plain dict (the shape `configure_message_pack` and `message_pack.parse` take);
`redigest()` makes the digest again after a test changes something on purpose.
"""
from copy import deepcopy
import hashlib
import json

from appointment_system import message_pack

SITE = 'https://practice.example.test'
LANGUAGES = ('en', 'hi')
LINKS = {'meet': {'en': 'https://meet.google.com/{meetCode}', 'hi': 'https://meet.google.com/{meetCode}'},
         'site': {'en': SITE, 'hi': SITE},
         'look': {'en': SITE + '/booking/{bookingNo}', 'hi': SITE + '/hi/booking/{bookingNo}'}}
LIMITS = {'waHead': 60, 'waHeadGaps': 1, 'waFoot': 60, 'waBtn': 25, 'waBtns': 2, 'waVisitor': 700, 'waHer': 1024,
          'smsGaps': 6, 'smsValue': 30, 'smsPartsEn': 3, 'smsPartsHi': 3, 'mailPre': 120,
          'smsPartsHiLatn': 3}
# Each value's length (`len`), WhatsApp cut (`waCut`) and one conditional length (`alt`), as the control room writes
# them; `name` is cut short on purpose so a test can see the cut.
VARS = [('name', 12, None, {}), ('astro', 60, None, {}), ('astroShort', 40, None, {}), ('when', 80, None, {}),
        ('newWhen', 80, None, {}), ('short', 40, None, {}), ('newShort', 40, None, {}), ('fee', 60, None, {}),
        ('total', 40, None, {}), ('number', 12, None, {}), ('bookingNo', 8, None, {}), ('meetCode', 12, None, {}),
        ('mobile', 20, None, {}), ('birth', 120, None, {}), ('herContact', 200, None, {}), ('ref', 70, None, {}),
        ('service', 80, 30, {'direct': 40}), ('question', 300, 50, {}), ('learnerFull', 60, None, {}),
        ('course', 80, None, {}), ('courseS', 40, None, {}), ('interestId', 8, None, {}), ('sentOn', 80, None, {}),
        ('markedAt', 80, None, {}), ('limit', 6, None, {}), ('code', 6, None, {}), ('seller', 300, None, {}),
        ('receipt', 17, None, {}), ('paidOn', 80, None, {}), ('meeting', 120, None, {}), ('officer', 60, None, {})]
FORMATS = {
    'en': {'dayFull': ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
           'dayShort': ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
           'monthFull': ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
                         'October', 'November', 'December'],
           'monthShort': ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
           'time': {'morning': '{t} am', 'afternoon': '{t} pm', 'evening': '{t} pm', 'night': '{t} pm'},
           'timeBounds': [12, 16, 20],
           'forms': {'day': '{dayFull} {d} {month}', 'when': '{dayFull} {d} {month}, {time}', 'short': '{dayShort} {d} {mon}, {time}',
                     'amount': '₹{n}', 'smsAmount': 'Rs {n}', 'feeOnline': '{amount}, paid', 'feeLineOnline': '{amount} paid online',
                     'feeHerOnline': '{amount} paid', 'feeDirect': '{amount} to {astroShort}', 'feeLineDirect': '{amount}. {directNote}',
                     'feeHerDirect': '{amount}, she collects', 'number': '{a} {b}', 'phone': '+91 {a} {b}',
                     'stamp': '{d} {month} {y}, {time}', 'stampAt': '{d} {month} {y} at {time}',
                     'seller': '{name}, {address}, {phone}, {email}', 'sellerNoAddress': '{name}, {phone}, {email}',
                     'birthDay': '{d} {month} {y}', 'birth': '{date}, {time}, {place}', 'birthNoTime': '{date}, {place}',
                     'meetingMeet': 'A video call: {meetCode}', 'meetingPhone': 'A phone call',
                     'meetingVisit': 'At {venue}, {address}'},
           'reach': {'waCall': 'WhatsApp or call {phone}', 'wa': 'WhatsApp {phone}', 'call': 'call {phone}',
                     'email': 'email {email}'},
           'list': {'or': '{a} or {b}', 'and': '{a} and {b}', 'sep': ', '}},
    'hi': {'dayFull': ['रविवार', 'सोमवार', 'मंगलवार', 'बुधवार', 'गुरुवार', 'शुक्रवार', 'शनिवार'],
           'dayShort': ['रवि', 'सोम', 'मंगल', 'बुध', 'गुरु', 'शुक्र', 'शनि'],
           'monthFull': ['जनवरी', 'फ़रवरी', 'मार्च', 'अप्रैल', 'मई', 'जून', 'जुलाई', 'अगस्त', 'सितंबर', 'अक्टूबर',
                         'नवंबर', 'दिसंबर'],
           'monthShort': ['जन', 'फ़र', 'मार्च', 'अप्रै', 'मई', 'जून', 'जुला', 'अग', 'सितं', 'अक्टू', 'नवं', 'दिसं'],
           'time': {'morning': 'सुबह {t}', 'afternoon': 'दोपहर {t}', 'evening': 'शाम {t}', 'night': 'रात {t}'},
           'timeBounds': [12, 16, 20],
           'forms': {'day': '{dayFull}, {d} {month}', 'when': '{dayFull}, {d} {month}, {time}', 'short': '{dayShort} {d} {mon}, {time}',
                     'amount': '₹{n}', 'smsAmount': 'Rs {n}', 'feeOnline': '{amount}, भुगतान हो गया',
                     'feeLineOnline': '{amount} ऑनलाइन', 'feeHerOnline': '{amount} भुगतान',
                     'feeDirect': '{amount} {astroShort} को', 'feeLineDirect': '{amount}। {directNote}',
                     'feeHerDirect': '{amount}, वे लेंगी', 'number': '{a} {b}', 'phone': '+91 {a} {b}',
                     'stamp': '{d} {month} {y}, {time}', 'stampAt': '{d} {month} {y}, {time}',
                     'seller': '{name}, {address}, {phone}, {email}', 'sellerNoAddress': '{name}, {phone}, {email}',
                     'birthDay': '{d} {month} {y}', 'birth': '{date}, {time}, {place}', 'birthNoTime': '{date}, {place}',
                     'meetingMeet': 'वीडियो कॉल: {meetCode}', 'meetingPhone': 'फ़ोन कॉल', 'meetingVisit': '{venue}, {address}'},
           'reach': {'waCall': 'व्हाट्सऐप या कॉल {phone}', 'wa': 'व्हाट्सऐप {phone}', 'call': 'कॉल {phone}',
                     'email': 'ईमेल {email}'},
           'list': {'or': '{a} या {b}', 'and': '{a} और {b}', 'sep': ', '}}}
BRAND = {'en': 'Example Practice', 'hi': 'उदाहरण प्रैक्टिस'}
CAL = {'en': {'gTitle': 'Consultation · {service}', 'gDesc': 'Booking {number}', 'iTitle': '{service}, {astroShort}',
              'iDesc': 'Booking {number}. {herContact}', 'iAlarm': 'Your consultation starts in 30 minutes.'},
       'hi': {'gTitle': 'परामर्श · {service}', 'gDesc': 'बुकिंग {number}', 'iTitle': '{service}, {astroShort}',
              'iDesc': 'बुकिंग {number}। {herContact}', 'iAlarm': 'आपका परामर्श 30 मिनट में शुरू होगा।'}}
# The kinds 053 queues (`queue_format3_booking`, `queue_format3_interest`, `queue_team_notice`,
# `queue_phone_code_sms`) and the email kinds 053's `message_email_payload` freezes for format 3.
KINDS = [('booking', 'visitor', 'booking_confirmation', ['whatsapp', 'sms', 'email'], ['pay']),
         ('bookingTeacher', 'her', 'booking_new', ['whatsapp', 'sms', 'email'], ['pay', 'birth']),
         ('moved', 'visitor', 'booking_changed', ['whatsapp', 'sms', 'email'], ['pay']),
         ('movedTeacher', 'her', 'booking_new', ['whatsapp', 'sms', 'email'], ['pay']),
         ('cancelled', 'visitor', 'booking_changed', ['whatsapp', 'sms', 'email'], ['pay']),
         ('cancelledTeacher', 'her', 'booking_new', ['whatsapp', 'sms', 'email'], ['pay']),
         ('paymentReview', 'her', 'booking_new', ['whatsapp', 'sms', 'email'], []),
         ('enqTeacher', 'her', 'enquiry_new', ['whatsapp', 'sms', 'email'], ['course']),
         ('enqAck', 'visitor', 'enquiry_received', ['whatsapp', 'sms', 'email'], ['course']),
         ('teamNotice', 'team', 'team', ['email'], ['form']),
         ('code', 'visitor', 'security', ['sms'], [])]
STATES = {'pay': ('online', 'direct'), 'birth': ('birth', 'nobirth'), 'course': ('course', 'nocourse'),
          'form': ('account+refused', 'account+nokeys', 'account+mismatch', 'meetwait', 'daylimit')}
# One line per state of a kind: the words that state adds to the body.
LINES = {
    'en': {'booking': 'Dear {name}, your consultation with {astro} is confirmed for {when}.',
           'bookingTeacher': 'New consultation: {when}. Mobile {mobile}.',
           'moved': 'Dear {name}, your consultation is now on {newWhen} (it was {when}).',
           'movedTeacher': 'A consultation moved to {newWhen}.',
           'cancelled': 'Dear {name}, your consultation on {when} is cancelled.',
           'cancelledTeacher': 'The consultation on {when} is cancelled.',
           'paymentReview': 'Payment {ref} for booking {number} needs a look.',
           'enqTeacher': '{learnerFull} asked about a course.', 'enqAck': 'Thank you, {learnerFull}.',
           'code': '{code} is your code. Never share {code}.',
           'online': 'Fee: {fee}.', 'direct': 'Fee: {fee}, paid to her directly.', 'birth': 'Birth: {birth}.',
           'nobirth': 'No birth details.', 'course': 'Course: {course}.', 'nocourse': 'No course chosen yet.'},
    'hi': {'booking': '{name} जी, {astro} के साथ आपका परामर्श {when} को पक्का है।',
           'bookingTeacher': 'नया परामर्श: {when}। मोबाइल {mobile}।',
           'moved': '{name} जी, आपका परामर्श अब {newWhen} को है (पहले {when})।',
           'movedTeacher': 'परामर्श {newWhen} पर गया।',
           'cancelled': '{name} जी, {when} का परामर्श रद्द है।',
           'cancelledTeacher': '{when} का परामर्श रद्द है।',
           'paymentReview': 'बुकिंग {number} का भुगतान {ref} देखना है।',
           'enqTeacher': '{learnerFull} ने कोर्स के बारे में पूछा।', 'enqAck': 'धन्यवाद, {learnerFull}।',
           'code': '{code} आपका कोड है। {code} किसी को न बताएँ।',
           'online': 'शुल्क: {fee}।', 'direct': 'शुल्क: {fee}, सीधे उन्हें।', 'birth': 'जन्म: {birth}।',
           'nobirth': 'जन्म विवरण नहीं।', 'course': 'कोर्स: {course}।', 'nocourse': 'अभी कोई कोर्स नहीं चुना।'}}
TEAM = {'account+refused': 'Razorpay refused the account keys of {astro}.',
        'account+nokeys': 'The host has no keys for the account of {astro}.',
        'account+mismatch': 'The account of {astro} is not the one connected.',
        'meetwait': 'Booking {number} on {when} ({service}) still waits for its Meet.',
        'daylimit': 'The day\'s limit of {limit} messages is reached.'}
# The visitor's booking kinds have a button that opens her Meet, so a WhatsApp message waits for the Meet (053 C7).
MEET_BUTTON = ('booking', 'moved')


def _short(part, text, digest=None):
    seed = part + '\n' + text + ('\n' + str(digest) if digest is not None else '')
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]


def template(kind, channel, part, language, text, *, items=None, reply=None, digest=None, links=None):
    """One template as the export tool writes it: key, gaps, submit form and digest recomputed from its words."""
    links = LINKS if links is None else links
    item = {'kind': kind, 'channel': channel, 'part': part, 'language': language, 'text': text, 'gaps': None,
            'items': items, 'submit': None, 'submit_digest': None, 'reply': reply}
    item['gaps'] = message_pack._expected_gaps(item, links)
    if channel == 'sms':
        item['submit'] = message_pack.submit_form(text, 'sms')
        item['submit_digest'] = hashlib.sha256(item['submit'].encode('utf-8')).hexdigest()
    elif channel == 'whatsapp':
        item['submit'] = message_pack.submit_form(text, 'wa')
        item['submit_digest'] = digest
    key = '.'.join((kind, channel, language, _short(part, text, digest if channel == 'whatsapp' and part == 'body' else None)))
    return key, item


def _whatsapp(kind, language, body_text, *, button):
    if kind in ('enqTeacher', 'enqAck'):
        heading = 'Course' if language == 'en' else 'कोर्स'
    else:
        heading = 'Booking {number}' if language == 'en' else 'बुकिंग {number}'
    header_key, header = template(kind, 'whatsapp', 'header', language, heading)
    footer_key, footer = template(kind, 'whatsapp', 'footer', language, BRAND[language])
    chosen = [header, footer]
    keys = [header_key]
    if button:
        buttons_key, buttons = template(kind, 'whatsapp', 'buttons', language, 'Join', items=[{'t': 'Join', 'u': 'meet'}])
        chosen.append(buttons)
    parts = {t['part']: t for t in chosen}
    body = {'submit': message_pack.submit_form(body_text, 'wa')}
    unit = {'body': body['submit'],
            'buttons': [[x['t'], message_pack.submit_form(LINKS[x['u']][language], 'wa')] for x in (parts['buttons']['items'] if button else [])],
            'footer': footer['submit'], 'header': header['submit']}
    digest = hashlib.sha256(message_pack.canonical(unit)).hexdigest()
    body_key, body_item = template(kind, 'whatsapp', 'body', language, body_text, digest=digest)
    keys += [body_key, footer_key] + ([buttons_key] if button else [])
    found = {header_key: header, body_key: body_item, footer_key: footer}
    if button:
        found[buttons_key] = buttons
    return keys, found, body_key


def _email(kind, language, lead, *, reply):
    subject = ('{number}: ' if kind not in ('enqTeacher', 'enqAck', 'teamNotice') else '') + BRAND[language]
    parts = [('subject', subject, None), ('preview', lead.split('\n')[0][:100] or BRAND[language], None),
             ('heading', BRAND[language], None), ('lead', lead, None)]
    if kind in ('booking', 'moved', 'cancelled', 'bookingTeacher'):
        parts.append(('facts', '-', [{'k': 'Booking' if language == 'en' else 'बुकिंग', 'v': '{number}', 'num': True},
                                     {'k': 'Fee' if language == 'en' else 'शुल्क', 'v': '{total}', 'num': True}]))
    if kind in ('booking', 'moved'):
        parts.append(('button', '-', [{'t': 'Your booking' if language == 'en' else 'आपकी बुकिंग', 'u': 'look'}]))
    parts.append(('foot', '-', ['{herContact}' if kind in ('booking', 'moved', 'cancelled', 'enqAck') else BRAND[language]]))
    keys, found = [], {}
    for part, text, items in parts:
        key, item = template(kind, 'email', part, language, text, items=items, reply=reply)
        keys.append(key)
        found[key] = item
    return keys, found


def build(*, languages=LANGUAGES, unregistered=(), kinds=None):
    """The whole pack: every kind of `KINDS` (or only `kinds`), both languages, digest made last.

    `unregistered` names bodies left out of `registered` as `<kind>|<channel>|<language>|<state>`.
    """
    templates, index, registered = {}, {}, {}
    for kind, to, grid, channels, states in KINDS:
        if kinds is not None and kind not in kinds:
            continue
        options = [STATES[s] for s in states] or [('-',)]
        combos = [('+'.join(sorted('+'.join(p for p in choice if p != '-').split('+'))) or '-')
                  for choice in _product(options)]
        for language in languages:
            if kind == 'teamNotice' and language != 'en':
                continue
            for state in combos:
                names = [] if state == '-' else state.split('+')
                if kind == 'teamNotice':
                    lead = TEAM[state]
                else:
                    lead = '\n'.join([LINES[language][kind]] + [LINES[language][n] for n in names if n in LINES[language]])
                for channel in channels:
                    entry = '|'.join((kind, channel, language, state))
                    if channel == 'whatsapp':
                        keys, found, body = _whatsapp(kind, language, lead, button=kind in MEET_BUTTON)
                    elif channel == 'sms':
                        key, item = template(kind, 'sms', 'body', language, lead.replace('\n', ' '))
                        keys, found, body = [key], {key: item}, key
                    else:
                        keys, found = _email(kind, language, lead, reply='her' if to == 'visitor' else 'none')
                        body = None
                    templates.update(found)
                    index[entry] = keys
                    if body is not None and entry not in unregistered:
                        if channel == 'whatsapp':
                            registered[body] = {'whatsapp': {'name': kind.lower() + '_' + language + '_' + body[-6:],
                                                             'language': language, 'digest': found[body]['submit_digest']},
                                                'sms': None}
                        else:
                            registered[body] = {'whatsapp': None,
                                                'sms': {'flow_id': 'flow' + body[-10:], 'digest': found[body]['submit_digest']}}
    for language in languages:
        keys = []
        for part in message_pack.PARTS['calendar']:
            key, item = template('cal', 'calendar', part, language, CAL[language][part])
            templates[key] = item
            keys.append(key)
        index['cal|calendar|' + language + '|-'] = keys
    pack = {'format': 1, 'digest': '', 'site': SITE, 'brand': {lang: BRAND[lang] for lang in languages},
            'languages': list(languages),
            'kinds': [{'id': k, 'to': to, 'channels': ch, 'grid': g, 'states': st} for k, to, g, ch, st in KINDS
                      if kinds is None or k in kinds],
            'templates': templates, 'index': index,
            'vars': [{'name': n, 'len': size, 'waCut': cut, 'alt': alt} for n, size, cut, alt in VARS],
            'formats': {lang: deepcopy(FORMATS[lang]) for lang in languages},
            'people': {'asha': {'name': {lang: {'en': 'Asha ji', 'hi': 'आशा जी'}[lang] for lang in languages},
                                'short': {lang: {'en': 'Asha', 'hi': 'आशा'}[lang] for lang in languages}}},
            'facts': {'officer': {lang: {'en': 'Grievance officer', 'hi': 'शिकायत अधिकारी'}[lang] for lang in languages},
                      'officerEmail': 'officer@example.test'},
            'courses': {'intro-course': {'name': {lang: {'en': 'Introduction course', 'hi': 'परिचय कोर्स'}[lang] for lang in languages},
                                         'short': {lang: {'en': 'Intro', 'hi': 'परिचय'}[lang] for lang in languages}}},
            'links': deepcopy(LINKS) if set(languages) == set(LANGUAGES) else
            {k: {lang: v[lang] for lang in languages} for k, v in LINKS.items()},
            'smsLinks': [], 'limits': dict(LIMITS),
            'cal': {lang: dict(CAL[lang]) for lang in languages},
            'foot': {lang: BRAND[lang] for lang in languages},
            'mailFoot': {lang: {'seller': 'Seller', 'site': SITE, 'comp': 'Complaints', 'whyV': 'You booked.',
                                'whyQ': 'You asked.', 'whyH': 'You hold a booking.'} for lang in languages},
            'registered': registered}
    return redigest(pack)


def _product(options):
    out = [()]
    for choices in options:
        out = [done + (choice,) for done in out for choice in choices]
    return out


def redigest(pack):
    pack['digest'] = message_pack.pack_digest(pack)
    return pack


def sql_literal(pack):
    return json.dumps(pack, ensure_ascii=False, sort_keys=True)


__all__ = ['build', 'redigest', 'template', 'SITE', 'LINKS', 'KINDS', 'STATES']
