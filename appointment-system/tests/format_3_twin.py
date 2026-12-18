"""The format 3 twin of `tests/fixtures.business()`; synthetic settings only (chunk 03, lane VR).

`business()` is a version 1 document. Versions 1 and 2 leave the running engine at 072/073 (chunk 03 plan §8), so the
tests whose behaviour does not depend on the settings format move onto this twin, which keeps the same meaning as far
as format 3 can say it: one bookable person (`asha`) with one service `consultation` (30 minutes, 2,100 rupees, fixed
or per question up to three), Monday to Saturday 10:00-12:00 and 15:00-18:00 (in format 3 her own hours, a profile
member, not a document member), 30-minute steps, 30 minutes' notice, ten days ahead, no buffers, Google Meet, the same
mail budget and the same code and contact choices. Format 3 adds members version 1 has no word for (languages, names,
the site switches, messages, her payment and cancellation, her seller details); they take `settings_v3_cases.base()`'s
values. No offers: version 1 has none.
"""
from copy import deepcopy

from .settings_v3_cases import base, provider

PROVIDER = 'asha'
SERVICE = 'consultation'
# `business()`'s weekly windows: Monday (0) to Saturday (5), two windows a day, no grace and no extra starts.
HOURS = [{'weekday': day, 'start': start, 'end': end, 'start_grace_minutes': 0, 'extra_starts': []}
         for day in range(6) for start, end in (('10:00', '12:00'), ('15:00', '18:00'))]


def business_3(*, booking_otp=False, per_question=False):
    """`fixtures.business(booking_otp=..., per_question=...)` in format 3."""
    document = base()
    document.update({
        'slot_step_minutes': 30, 'notice_minutes': 30, 'horizon_days': 10,
        'buffer_before_minutes': 0, 'buffer_after_minutes': 0, 'meeting': 'google_meet',
        'booking_verification': {'email': booking_otp, 'sms': False},
        'required_contacts': ['email', 'phone'] if booking_otp else ['phone'],
        'email_budget': {'daily': 20, 'rolling': 600, 'verification_daily': 8, 'verification_rolling': 240},
        'site': dict(document['site'], offers=False), 'offers': [],
        'providers': [provider(PROVIDER)],
        'services': [{'id': SERVICE, 'provider_id': PROVIDER, 'enabled': True,
                      'names': {'hi': 'परामर्श', 'en': 'Consultation'}, 'duration_minutes': 30,
                      'pricing': {'kind': 'per_question' if per_question else 'fixed', 'amount_paise': 210000,
                                  'maximum_questions': 3 if per_question else 1},
                      'required_preparation': []}],
    })
    return document


def hours_3():
    """Her hours: `business()`'s weekly windows."""
    return deepcopy(HOURS)


def english(document):
    """`document` in English only, as version 1's words were: every `{'hi', 'en'}` text keeps its English, and her
    messages are English. The pack the move makes for a version 1 website (`pack_3`) fits this document."""
    def only_english(value):
        if isinstance(value, dict):
            if set(value) == {'hi', 'en'}:
                return {'en': value['en']}
            return {key: only_english(item) for key, item in value.items()}
        if isinstance(value, list):
            return [only_english(item) for item in value]
        return value
    changed = only_english(deepcopy(document))
    changed['languages'] = ['en']
    for person in changed['providers']:
        person['message_language'] = 'en'
    return changed


def pack_3(document):
    """The message pack (format 1) the move makes for `fixtures.business()` converted to `document`: the converter's own
    words (`tools.format3.words.pack`, kept by plan §8.2 item 1), every line saying what version 1 said."""
    from tools.format3.words import pack
    from .fixtures import business, installation
    # `business()` is already its version 1 canonical form, so it is passed as saved without the parser (VP-2).
    return pack(business(), document, installation()).pack
