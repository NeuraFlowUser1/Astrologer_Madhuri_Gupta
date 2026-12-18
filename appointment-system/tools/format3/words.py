"""G6: the message pack of a moved website — email only, in English, in the words 1.x sends today.

Format 3 keeps one renderer and its structure (the email frame, the facts table, the calendar files); the pack controls
the words. On every line the pack controls, the English words equal the words 1.x renders today for the same message
(`email_messages.render_message` of 1.0.1-rc.5 and 1.2.0-rc.4); each email's plain text is exactly 1.x's text, line for
line, with format 3's values. Lines 1.x lacks get the shortest wording that states the fact (marked `added`). Lines that
named who changed something, or pointed to the private studio that 2.0 no longer has, are told as their outcome (RD-48,
RD-49; marked `changed`). The words table and the kinds table go into the conversion report.

The pack is made for one website: its name, its time zone, its meeting kind, its place and its public phone lines are
written into the words, as 1.x writes them into every email. A later change of any of these needs a new pack.

Chunk 04 (B2): the templates, their keys and the pack's digest are made by the same builder as every website's pack
(`pack_builder.template`, `pack_builder.finished`), so a moved website's pack is made the way a new website's is.
"""
from collections.abc import Mapping
from dataclasses import dataclass

from .convert import ConversionRefused
from . import pack_builder

ZONE_WORDS = {'Asia/Kolkata': 'India time'}
DAYS_FULL = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
MONTHS_FULL = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
               'November', 'December']
MEET = 'https://meet.google.com/{meetCode}'
HELP = 'For help, reply to this email.'
# What the frame needs but a moved website's emails never show (format 3's WhatsApp and SMS limits; channels are off).
LIMITS = {'waHead': 60, 'waHeadGaps': 1, 'waFoot': 60, 'waBtn': 25, 'waBtns': 2, 'waVisitor': 700, 'waHer': 1024,
          'smsGaps': 6, 'smsValue': 30, 'smsPartsEn': 3, 'smsPartsHi': 3, 'mailPre': 120,
          'smsPartsHiLatn': 3}
# 1.x's message (kind, role) → the format 3 pack kind (email_messages.FORMAT_3_KINDS, 053's message_email_payload).
KINDS = (('booking_ack (visitor)', 'booking'), ('booking_ack, moved (visitor)', 'moved'),
         ('booking_ack, contact corrected (visitor)', 'booking (the confirmation again, with its calendar file)'),
         ('booking_details (visitor, the Meet link)', 'booking (one confirmation carries the link, C8)'),
         ('booking_receipt (visitor, "email me the details")', 'none: the confirmation carries the receipt (C8)'),
         ('booking_cancelled (visitor)', 'cancelled'),
         ('none', 'reminder: the day-before reminder by email (chunk 04 B5)'),
         ('booking_ack (owner or doctor, and the team\'s copy)', 'bookingTeacher'),
         ('booking_ack, moved (owner or doctor)', 'movedTeacher'),
         ('booking_cancelled (owner or doctor)', 'cancelledTeacher'),
         ('payment_review (owner or doctor)', 'paymentReview'),
         ('none', 'teamNotice: a payment account marked, a Meet still waiting, the daily message limit (email to the team)'))


@dataclass(frozen=True)
class Made:
    pack: dict
    words: list
    kinds: list


@dataclass(frozen=True)
class Line:
    """One line of one email: its format 3 words, its place in the frame, and 1.x's words for the words table."""
    text: str
    slot: str  # heading, fact, after, button, foot
    before: str | None  # 1.x's words; None when 1.x has no such line
    kind: str  # same, added, changed
    label: str | None = None  # a fact row's label shown in the table only (format 3's frame); None for "k: v" lines


def _fact(label, value, before='same'):
    """A 1.x line `label: value` that the frame shows as one row of its facts table."""
    text = label + ': ' + value
    return Line(text, 'fact', text if before == 'same' else before, 'same' if before == 'same' else 'changed')


class _Site:
    def __init__(self, saved, document, installation):
        self.clinic = saved['version'] == 2
        self.brand = installation['label']
        self.meeting = document['meeting']
        self.location = document.get('location')
        self.contacts = list(installation.get('public_contacts') or [])
        self.phone = 'phone' in document['required_contacts']
        zone = document['timezone']
        self.zone = ZONE_WORDS.get(zone, zone.rsplit('/', 1)[-1].replace('_', ' ') + ' time')
        self.routes = ('online',) if not self.clinic else ('online', 'direct')
        # The report shows these as placeholders: it carries no phone, address or name of the website (contract §7).
        literals = [(self.brand, '{brand}')]
        if self.location:
            literals += [(self.location['maps_url'], '{directions}'), (self.location['address'], '{address}'),
                         (self.location['name'], '{place}')]
        literals += [(c['phone'], '{publicPhone}') for c in self.contacts]
        literals += [(c['label'], '{publicLabel}') for c in self.contacts]
        self.literals = sorted(literals, key=lambda item: -len(item[0]))

    def mask(self, text):
        if text is None:
            return None
        for value, placeholder in self.literals:
            text = text.replace(value, placeholder)
        return text


def _visit(site):
    place = site.location
    return [Line('Visit the clinic: ' + place['name'], 'fact', 'Visit the clinic: ' + place['name'], 'same'),
            Line(place['address'], 'fact', place['address'], 'same', 'Address'),
            Line('Directions: ' + place['maps_url'], 'fact', 'Directions: ' + place['maps_url'], 'same')]


def _booking_lines(site, *, visitor, pay, moved, email=False):
    """1.x's `booking_ack` lines (email_messages.render_message), in its order, for one format 3 message."""
    when = '{newWhen}' if moved else '{when}'
    direct = pay == 'direct'
    if visitor:
        first = Line('Your appointment is now on {newShort}.', 'heading', 'Your appointment has been moved to the time below.',
                     'changed') if moved else Line('Your appointment is confirmed.', 'heading',
                                                   'Your appointment is confirmed.', 'same')
    elif moved:
        first = Line('This appointment is now on {newShort}.', 'heading', 'An appointment has been rescheduled.', 'changed')
    else:
        text = 'An appointment with payment due at the clinic is confirmed.' if direct else 'A paid appointment is confirmed.'
        first = Line(text, 'heading', text, 'same')
    lines = [first, Line('{service}', 'fact', '{service}', 'same', 'Service')]
    if site.clinic:
        lines.append(_fact('Doctor', '{astro}'))
    lines += [Line(when, 'fact', '{when}', 'same', 'Time'),
              _fact('Amount', '{total}'), _fact('Booking reference', '{number}')]
    if not visitor:
        lines += [Line('Name: {fullName}', 'fact', None, 'added')]
        if site.phone:
            lines.append(Line('Mobile: {mobile}', 'fact', None, 'added'))
        if email:
            lines.append(Line('Email: {email}', 'fact', None, 'added'))
    if direct:
        text = 'Pay at the clinic. No online payment has been taken.'
        lines.append(Line(text, 'after', text, 'same'))
    if moved:
        lines.append(Line('No further payment is needed.', 'after', 'This change does not request another payment.',
                          'changed'))
    if site.meeting == 'google_meet':
        if visitor:
            # 1.x's confirmation says the link follows (booking_details carries it); a 1.x move says the same. Format 3
            # sends one email once the Meet is ready, with its link (C7, C8).
            lines.append(Line('Join your online appointment: ' + MEET, 'button',
                              'Your meeting details will follow in a separate email.' if moved else
                              'Join your online appointment: ' + MEET, 'changed' if moved else 'same'))
        else:
            lines.append(Line('Join the online appointment: ' + MEET, 'button',
                              'Open the private studio for the appointment record.', 'changed'))
    elif site.meeting == 'in_person':
        lines += _visit(site)
    elif visitor:
        text = 'For meeting arrangements, reply to this email.'
        lines.append(Line(text, 'after', text, 'same'))
    else:
        lines.append(Line('Arrange this meeting directly with the customer.', 'after',
                          'Arrange this meeting directly with the customer. Open the private studio for the record.',
                          'changed'))
    return _closing(site, visitor, lines)


def _closing(site, visitor, lines):
    """1.x's last lines: a clinic visitor's instruction (once) and the public phone lines, then help and the name."""
    lines = list(lines)
    if site.clinic and visitor:
        text = 'For cancellations or changes, contact the clinic.'
        if all(line.text != text for line in lines):
            lines.append(Line(text, 'after', text, 'same'))
        lines += [_fact(contact['label'], contact['phone']) for contact in site.contacts]
    return lines + [Line(HELP, 'foot', HELP, 'same'), Line(site.brand, 'foot', site.brand, 'same')]


def _reminder_lines(site, *, pay):
    """Chunk 04 B5: the visitor's day-before reminder, which 1.x never sent: the confirmation's lines (her booking's
    facts, how to pay at the clinic, how to meet, the closing) under a reminder's heading; every line is `added`."""
    lines = _booking_lines(site, visitor=True, pay=pay, moved=False)
    heading = Line('A reminder of your appointment on {newShort}.', 'heading', None, 'added')
    return [heading] + [Line(line.text, line.slot, None, 'added', line.label) for line in lines[1:]]


def _cancelled_lines(site, *, visitor, pay, email=False):
    lines = [Line('This appointment has been cancelled.', 'heading', 'This appointment has been cancelled.', 'same'),
             _fact('Booking reference', '{number}')]
    if not visitor:
        lines += [Line('{service}', 'fact', None, 'added', 'Service'), Line('{when}', 'fact', None, 'added', 'Time'),
                  Line('Name: {fullName}', 'fact', None, 'added')]
        if site.phone:
            lines.append(Line('Mobile: {mobile}', 'fact', None, 'added'))
        if email:
            lines.append(Line('Email: {email}', 'fact', None, 'added'))
    if pay == 'direct':
        text = 'No online payment was taken for this appointment.'
    elif site.clinic:
        text = 'For cancellations or changes, contact the clinic.'
    else:
        text = 'Cancellation does not confirm a refund. Please contact us about any refund due.'
    lines.append(Line(text, 'after', text, 'same'))
    return _closing(site, visitor, lines)


def _review_lines(site):
    text = 'A payment needs your attention. This is not an appointment confirmation.'
    return [Line(text, 'heading', text, 'same'), _fact('Booking reference', '{number}'),
            Line('Check this payment in the Razorpay account.', 'after',
                 'Open the private studio to review the payment.', 'changed'),
            Line(HELP, 'foot', HELP, 'same'), Line(site.brand, 'foot', site.brand, 'same')]


TEAM = {'account+refused': ('A payment account needs attention', 'Razorpay refused the payment account\'s keys.'),
        'account+nokeys': ('A payment account needs attention', 'The payment account\'s keys are missing on the host.'),
        'account+mismatch': ('A payment account needs attention',
                             'The payment account\'s keys belong to another Razorpay account.'),
        'meetwait': ('A confirmation is waiting for its Meet', 'A confirmation is still waiting for its Google Meet.'),
        'daylimit': ('The daily message limit was reached', 'Today\'s limit of {limit} messages was reached.')}


def _team_lines(site, state):
    title, sentence = TEAM[state]
    lines = [Line(sentence, 'heading', None, 'added')]
    if state.startswith('account'):
        lines += [Line('Provider: {astro}', 'fact', None, 'added'), Line('Marked: {markedAt}', 'fact', None, 'added')]
    elif state == 'meetwait':
        lines += [Line('Booking reference: {number}', 'fact', None, 'added'),
                  Line('{service}', 'fact', None, 'added', 'Service'), Line('{when}', 'fact', None, 'added', 'Time')]
    return lines + [Line(site.brand, 'foot', None, 'added')]


SUBJECTS = {'booking': ('Appointment confirmed', 'same'), 'bookingTeacher': ('Appointment confirmed', 'same'),
            'moved': ('Appointment on {newShort}', 'changed'), 'movedTeacher': ('Appointment on {newShort}', 'changed'),
            'cancelled': ('Appointment cancelled', 'same'), 'cancelledTeacher': ('Appointment cancelled', 'same'),
            'reminder': ('Reminder: appointment on {newShort}', 'added'),
            'paymentReview': ('A payment needs review', 'same')}
SUBJECTS_BEFORE = {'moved': 'Appointment rescheduled', 'movedTeacher': 'Appointment rescheduled'}


# ---------- templates (made by the shared builder, B2) ----------
class _Pack:
    def __init__(self, site, links):
        self.site, self.links, self.templates, self.index, self.gaps = site, links, {}, {}, set()

    def template(self, kind, part, text, items=None, reply='none', channel='email'):
        key, item = pack_builder.template(kind, channel, part, 'en', text, self.links, items=items, reply=reply)
        self.gaps.update(item['gaps'])
        self.templates[key] = item
        return key

    def email(self, kind, state, subject, lines, reply):
        """One message: its parts in the frame's order, and its plain text exactly as 1.x lays it out."""
        keys = [self.template(kind, 'subject', subject + ' — ' + self.site.brand, reply=reply)]
        heading = next(line.text for line in lines if line.slot == 'heading')
        keys.append(self.template(kind, 'preview', heading, reply=reply))
        keys.append(self.template(kind, 'heading', heading, reply=reply))
        facts = [{'k': line.label if line.label else line.text.split(': ', 1)[0],
                  'v': line.text if line.label else line.text.split(': ', 1)[1],
                  'num': line.text.startswith('Booking reference')} for line in lines if line.slot == 'fact']
        if facts:
            keys.append(self.template(kind, 'facts', '\n'.join(x['k'] + ': ' + x['v'] for x in facts), items=facts,
                                      reply=reply))
        buttons = [line for line in lines if line.slot == 'button']
        if buttons:
            label = buttons[0].text.split(': ', 1)[0]
            keys.append(self.template(kind, 'button', label, items=[{'t': label, 'u': 'meet'}], reply=reply))
        after = [line.text for line in lines if line.slot == 'after']
        if after:
            keys.append(self.template(kind, 'after', ' '.join(after), reply=reply))
        foot = [line.text for line in lines if line.slot == 'foot']
        keys.append(self.template(kind, 'foot', '\n'.join(foot), items=foot, reply=reply))
        keys.append(self.template(kind, 'plain', '\n\n'.join(line.text for line in lines), reply=reply))
        self.index['|'.join((kind, 'email', 'en', state))] = keys


def _state(names):
    return '+'.join(sorted(names)) or '-'


def _messages(site):
    """Every message of the pack: (kind, state, subject, its lines, reply)."""
    out = []
    for pay in site.routes:
        out.append(('booking', _state([pay]), _booking_lines(site, visitor=True, pay=pay, moved=False), 'her'))
        out.append(('moved', _state([pay]), _booking_lines(site, visitor=True, pay=pay, moved=True), 'her'))
        out.append(('cancelled', _state([pay]), _cancelled_lines(site, visitor=True, pay=pay), 'her'))
        out.append(('reminder', _state([pay]), _reminder_lines(site, pay=pay), 'her'))
        for email in (False, True):
            names = [pay] + ['email'] * email
            out.append(('bookingTeacher', _state(names),
                        _booking_lines(site, visitor=False, pay=pay, moved=False, email=email), 'none'))
            out.append(('movedTeacher', _state(names),
                        _booking_lines(site, visitor=False, pay=pay, moved=True, email=email), 'none'))
            out.append(('cancelledTeacher', _state(names),
                        _cancelled_lines(site, visitor=False, pay=pay, email=email), 'none'))
    out.append(('paymentReview', '-', _review_lines(site), 'none'))
    for state in TEAM:
        out.append(('teamNotice', state, _team_lines(site, state), 'none'))
    return out


def _formats(site):
    zone = ' (' + site.zone + ')'
    forms = {'day': '{dayFull} {d} {month} {y}', 'when': '{d} {month} {y} at {time}' + zone,
             'short': '{dayShort} {d} {mon}, {time}', 'amount': 'INR {n}', 'smsAmount': 'Rs {n}',
             'feeOnline': '{amount}', 'feeLineOnline': '{amount}', 'feeHerOnline': '{amount}',
             'feeDirect': '{amount}', 'feeLineDirect': '{amount}', 'feeHerDirect': '{amount}',
             'number': '{a} {b}', 'phone': '+91 {a} {b}', 'stamp': '{d} {month} {y} at {time}' + zone,
             'stampAt': '{d} {month} {y} at {time}' + zone, 'seller': '{name}, {address}, {phone}, {email}',
             'sellerNoAddress': '{name}, {phone}, {email}', 'birthDay': '{d} {month} {y}',
             'birth': '{date}, {time}, {place}', 'birthNoTime': '{date}, {place}'}
    return {'en': {'dayFull': DAYS_FULL, 'dayShort': [d[:3] for d in DAYS_FULL], 'monthFull': MONTHS_FULL,
                   'monthShort': [m[:3] for m in MONTHS_FULL],
                   'time': {'morning': '{t} AM', 'afternoon': '{t} PM', 'evening': '{t} PM', 'night': '{t} PM'},
                   'timeBounds': [12, 16, 20], 'forms': forms,
                   'reach': {'waCall': 'WhatsApp or call {phone}', 'wa': 'WhatsApp {phone}', 'call': 'call {phone}',
                             'email': 'email {email}'},
                   'list': {'or': '{a} or {b}', 'and': '{a} and {b}', 'sep': ', '}}}


def _cal(site):
    return {'gTitle': site.brand + ' consultation · {service}',
            'gDesc': site.brand + ' booking {number}\nPersonal consultation details remain in the practice’s private '
                                  'record.',
            'iTitle': '{service} — ' + site.brand, 'iDesc': 'Booking reference: {number}',
            'iAlarm': 'Your appointment starts in 30 minutes.'}


def _words_table(site, messages):
    rows, seen = [], set()
    for kind, state, lines in messages:
        for number, line in enumerate(lines):
            row = {'line': kind + ' ' + state + ' ' + str(number + 1), 'before': site.mask(line.before),
                   'after': site.mask(line.text), 'kind': line.kind}
            identity = (kind, line.text, line.before, line.kind)
            if identity not in seen:
                seen.add(identity)
                rows.append(row)
    for kind, (subject, how) in SUBJECTS.items():
        before = None if how == 'added' else SUBJECTS_BEFORE.get(kind, subject) + ' — {brand}'
        rows.append({'line': kind + ' subject', 'before': before, 'after': subject + ' — {brand}', 'kind': how})
    for part, text in sorted(CAL_ROWS.items()):
        rows.append({'line': 'calendar ' + part, 'before': None, 'after': text, 'kind': 'added'})
    rows += [{'line': 'value: amount', 'before': 'INR 2,100.00', 'after': 'INR 2,100', 'kind': 'changed'},
             {'line': 'value: time', 'before': '07 December 2026 at 09:30 AM', 'after': '7 December 2026 at 9:30 AM',
              'kind': 'changed'},
             {'line': 'value: booking reference', 'before': 'the booking id (a UUID)', 'after': 'the booking number (4827 1953)',
              'kind': 'changed'}]
    return rows


CAL_ROWS = {'gTitle': 'her Google event\'s title: {brand} consultation · {service} (1.x: the same, from google_workspace.py)',
            'gDesc': 'her Google event\'s description, with the booking number',
            'iTitle': 'the visitor\'s calendar file: {service} — {brand}', 'iDesc': 'Booking reference: {number}',
            'iAlarm': 'Your appointment starts in 30 minutes.'}


def pack(saved: Mapping, document: Mapping, installation: Mapping) -> Made:
    """The pack (format 1) for one moved website, with its words table and kinds table."""
    site = _Site(saved, document, installation)
    if len(site.brand) > 60:
        raise ConversionRefused(['The installation\'s label is longer than the 60 characters a message pack\'s name '
                                 'allows.'])
    origin = installation['origin']
    links = {'meet': {'en': MEET}, 'site': {'en': origin}}
    made = _Pack(site, links)
    messages = _messages(site)
    for kind, state, lines, reply in messages:
        subject = SUBJECTS[kind][0] if kind in SUBJECTS else TEAM[state][0]
        made.email(kind, state, subject, lines, reply)
    cal = _cal(site)
    made.index['cal|calendar|en|-'] = [made.template('cal', part, cal[part], channel='calendar')
                                       for part in ('gTitle', 'gDesc', 'iTitle', 'iDesc', 'iAlarm')]
    first = document['providers'][0]
    seller = first['seller']
    kinds = [{'id': 'booking', 'to': 'visitor', 'grid': 'booking_confirmation', 'states': ['pay']},
             {'id': 'bookingTeacher', 'to': 'her', 'grid': 'booking_new', 'states': ['pay', 'email']},
             {'id': 'moved', 'to': 'visitor', 'grid': 'booking_changed', 'states': ['pay']},
             {'id': 'movedTeacher', 'to': 'her', 'grid': 'booking_new', 'states': ['pay', 'email']},
             {'id': 'cancelled', 'to': 'visitor', 'grid': 'booking_changed', 'states': ['pay']},
             {'id': 'reminder', 'to': 'visitor', 'grid': 'booking_reminder', 'states': ['pay']},
             {'id': 'cancelledTeacher', 'to': 'her', 'grid': 'booking_new', 'states': ['pay', 'email']},
             {'id': 'paymentReview', 'to': 'her', 'grid': 'booking_new', 'states': []},
             {'id': 'teamNotice', 'to': 'team', 'grid': 'team', 'states': ['form']}]
    for item in kinds:
        item['channels'] = ['email']
    body = {'format': 1, 'site': origin, 'brand': {'en': site.brand}, 'languages': ['en'], 'kinds': kinds,
            'templates': made.templates, 'index': made.index,
            'vars': [{'name': name, 'len': 2000, 'waCut': None, 'alt': {}} for name in sorted(made.gaps)],
            'formats': _formats(site),
            'people': {p['id']: {'name': {'en': p['names']['en']}, 'short': {'en': p['names']['en']}}
                       for p in document['providers']},
            # The pack's complaints-officer line: no converted word names it; it holds the first provider's seller.
            'facts': {'officer': {'en': seller['legal_name']['en'][:60]}, 'officerEmail': seller['email']},
            'courses': {}, 'links': links, 'smsLinks': [], 'limits': dict(LIMITS), 'cal': {'en': cal},
            'foot': {'en': site.brand},
            'mailFoot': {'en': {'seller': site.brand, 'site': origin, 'comp': HELP, 'whyV': HELP, 'whyQ': HELP,
                                'whyH': HELP}},
            'registered': {}}
    body = pack_builder.finished(body)
    words = _words_table(site, [(kind, state, lines) for kind, state, lines, _ in messages])
    return Made(body, words, [{'before': before, 'after': after} for before, after in KINDS])
