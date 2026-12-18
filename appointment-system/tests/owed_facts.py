"""Frozen message facts as 053 freezes them (`message_booking_snapshot`, `message_interest_snapshot`), invented only
(chunk 03, lane T2). Used by the P4 tests that render from a pack without a database."""
from copy import deepcopy

START, END = '2026-12-17T04:00:00+00:00', '2026-12-17T04:45:00+00:00'  # Thursday 09:30 in India
EARLIER, EARLIER_END = '2026-12-16T08:30:00+00:00', '2026-12-16T09:15:00+00:00'  # Wednesday 14:00 in India
NUMBER = '48271953'
MEET = 'https://meet.google.com/abc-defg-hij'
REQUEST = '6f1c2b9e-4a7d-4e3b-9c21-8d5f0a7b3e64'


def seller(**changes):
    return {'legal_name': {'hi': 'आशा शर्मा', 'en': 'Asha Sharma'}, 'address': None, 'phone': '+919800000001',
            'email': 'asha@example.test', 'gstin': None, 'receipt_prefix': 'AS'} | changes


def contact(**changes):
    lines = {'whatsapp': {'shown': True, 'value': '+919876543210'},
             'phone': {'shown': True, 'value': '+919876543211', 'second': None},
             'email': {'shown': True, 'value': 'asha@example.test'},
             'map': {'shown': False, 'kind': None, 'label': None, 'url': None}}
    lines.update(changes)
    return lines


def booking(**changes):
    value = {'service_snapshot': {'settings_version': 3, 'provider_id': 'asha', 'resource_id': 'asha',
                                  'names': {'en': 'First consultation', 'hi': 'पहली सलाह'}, 'duration_minutes': 45,
                                  'meeting': 'google_meet', 'location': None, 'seller': seller(),
                                  'provider_names': {'en': 'Asha ji', 'hi': 'आशा जी'},
                                  'direct_note': {'en': 'Pay before the call.', 'hi': 'बातचीत से पहले।'},
                                  'pricing': {'kind': 'fixed', 'amount_paise': 60000, 'maximum_questions': 1},
                                  'message_language': 'hi'},
             'starts_at': START, 'ends_at': END, 'practice_timezone': 'Asia/Kolkata',
             'full_name': 'Synthetic Visitor', 'phone': '+919876543212', 'email': 'visitor@example.test',
             'amount_paise': 60000, 'currency': 'INR', 'booking_number': NUMBER, 'payment_method': 'online',
             'preparation': {'birth_date': '1990-04-12', 'birth_time': '06:30', 'birth_place': 'Synthetic town',
                             'notes': ''},
             'resource_id': 'asha', 'meet_url': None, 'receipt_number': None, 'payment_reference': None,
             'language': 'en'}
    value.update(changes)
    return value


def facts(**changes):
    value = {'format': 3, 'booking': booking(), 'contact': contact(), 'paid_at': None, 'previous': None,
             'ical_uid': None, 'change_kind': None, 'reply_to': 'asha@example.test'}
    value.update(changes)
    return deepcopy(value)


def interest_facts(**changes):
    value = {'format': 3, 'interest': {'name': 'Synthetic Learner', 'phone': '+919876543213', 'email': 'learner@example.test',
                                       'topics': ['Basics', 'Charts'], 'note': 'Evenings suit me.', 'teacher_id': 'asha',
                                       'offer_id': 'intro-course', 'language': 'en'},
             'request_id': REQUEST, 'received_at': START,
             'teacher': {'id': 'asha', 'names': {'en': 'Asha ji', 'hi': 'आशा जी'}, 'contact': contact(), 'seller': seller()},
             'course': {'id': 'intro-course', 'names': {'en': 'Introduction course', 'hi': 'परिचय कोर्स'}},
             'message_language': 'hi', 'reply_to': 'asha@example.test'}
    value.update(changes)
    return deepcopy(value)


def job(kind, channel, language, state, *, subject='booking', snapshot=None, **changes):
    value = {'id': 'f3c1d2e4-5a6b-4c7d-8e9f-0a1b2c3d4e5f', 'subject': subject, 'kind': kind, 'channel': channel,
             'language': language, 'state': state, 'template_keys': None, 'pack_revision': None,
             'snapshot': facts() if snapshot is None else snapshot, 'values': None}
    value.update(changes)
    return value
