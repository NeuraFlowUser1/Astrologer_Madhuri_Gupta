"""Validate frozen resource, visit and payment facts; never infer them from labels."""
import re
from datetime import datetime
from urllib.parse import urlsplit

from .errors import Rejected
from .settings import FORBIDDEN_IN_DIRECT_NOTE, LANGUAGES, seller_details

FIELDS = ('facts_version', 'resource_id', 'resource_name', 'payment_method',
          'amount_due_paise', 'location', 'display_duration')
# Paid outside the website, with no order: at the clinic (version 2) or to her directly (format 3, S12).
PAID_OUTSIDE = {'at_clinic': 'due_at_clinic', 'direct': 'due_to_provider'}
# A format 3 booking's own facts (session 3.4, plan 4.16): all three or none (versions 1 and 2).
BOOKING_FIELDS = ('booking_number', 'receipt_number', 'seller')
BOOKING_NUMBER = re.compile(r'[1-9][0-9]{7}\Z')
# The number padded to 4 digits, wider past 9999 (review (b) M4); the same rule as 052's bookings check.
RECEIPT_NUMBER = re.compile(r'([A-Z]{1,4})/[0-9]{2}-[0-9]{2}/(?:[0-9]{4}|[1-9][0-9]{4,5})\Z')
# The booking panel's facts (056, plan session-2-3 §4.2): with the three above, all four or none (versions 1/2).
PANEL_FIELDS = ('service_id', 'paid_at', 'payment_reference', 'cancelled_at')
SERVICE_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
PAYMENT_REFERENCE = re.compile(r'pay_[A-Za-z0-9]{1,64}\Z')


def location_facts(value):
    if value is None:
        return None
    if type(value) is not dict or set(value) != {'name', 'address', 'maps_url'}:
        raise ValueError('Invalid saved visit location.')
    for key, maximum in (('name', 150), ('address', 500), ('maps_url', 2048)):
        field = value[key]
        if (type(field) is not str or not 1 <= len(field) <= maximum
                or not field.strip() or any(ord(c) < 32 or ord(c) == 127 for c in field)):
            raise ValueError('Invalid saved visit location.')
    try:
        parsed = urlsplit(value['maps_url'])
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username
                or parsed.password or parsed.port not in (None, 443)):
            raise ValueError()
    except ValueError:
        raise ValueError('Invalid saved visit location.') from None
    return dict(value)


def direct_note(value):
    """Her note as frozen into a direct booking at checkout (spec S5, plan 4.15): her listed languages,
    1-80 characters each, and never what her note's own validators refuse (D-96)."""
    if (type(value) is not dict or not value or not set(value) <= LANGUAGES
            or any(type(note) is not str or not 1 <= len(note) <= 80 or note.strip() != note
                   or any(ord(c) < 32 or ord(c) == 127 for c in note)
                   or FORBIDDEN_IN_DIRECT_NOTE.search(note) for note in value.values())):
        raise ValueError('Invalid saved payment note.')
    return dict(value)


def seller_facts(value):
    """Her seller details as frozen at checkout (spec S5, plan 4.16), by the settings document's own rules."""
    if type(value) is not dict or type(value.get('legal_name')) is not dict:
        raise ValueError('Invalid saved seller details.')
    languages = sorted(value['legal_name'])
    if not languages or not set(languages) <= LANGUAGES:
        raise ValueError('Invalid saved seller details.')
    try:
        seller_details(value, languages)
    except Rejected:
        raise ValueError('Invalid saved seller details.') from None
    return {key: dict(item) if type(item) is dict else item for key, item in value.items()}


def moment(value):
    """A saved instant (a JSON timestamp with its offset) in ISO form, or None; anything else is refused."""
    if value is None:
        return None
    try:
        result = datetime.fromisoformat(value) if type(value) is str else value
    except ValueError:
        raise ValueError('Invalid saved booking time.') from None
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('Invalid saved booking time.')
    return result.isoformat()


def panel_facts(row):
    """The service a format 3 booking is for; when and under which Razorpay payment id its online payment was
    accepted (both or neither, never for a booking paid at the consultation); when it was cancelled (exactly
    when it is cancelled). Refused unless complete and consistent, never completed (056)."""
    if any(key not in row for key in PANEL_FIELDS):
        raise ValueError('Partial booking facts.')
    if type(row['service_id']) is not str or not SERVICE_ID.fullmatch(row['service_id']):
        raise ValueError('Invalid saved service.')
    paid_at, reference = moment(row['paid_at']), row['payment_reference']
    if (paid_at is None) != (reference is None) or (
            reference is not None and (type(reference) is not str or not PAYMENT_REFERENCE.fullmatch(reference))):
        raise ValueError('Invalid saved payment reference.')
    if reference is not None and (row.get('payment_method') != 'online' or row.get('payment_state') in PAID_OUTSIDE.values()):
        raise ValueError('Contradictory direct payment facts.')
    cancelled_at = moment(row['cancelled_at'])
    if (cancelled_at is not None) != (row.get('state') == 'cancelled'):
        raise ValueError('Contradictory cancellation facts.')
    return {'service_id': row['service_id'], 'paid_at': paid_at, 'payment_reference': reference, 'cancelled_at': cancelled_at}


def booking_facts(row):
    """A format 3 booking's number, its receipt number (an online booking's, once its payment is
    accepted, with her own prefix; never a direct booking's) and her seller details, with the panel's four
    facts (056). Versions 1 and 2 carry none of the seven; a partial set is refused, never completed."""
    present = [key for key in BOOKING_FIELDS if key in row]
    if not present:
        if any(key in row for key in PANEL_FIELDS):
            raise ValueError('Partial booking facts.')
        return {}
    if len(present) != len(BOOKING_FIELDS):
        raise ValueError('Partial booking facts.')
    if type(row['booking_number']) is not str or not BOOKING_NUMBER.fullmatch(row['booking_number']):
        raise ValueError('Invalid saved booking number.')
    seller = seller_facts(row['seller'])
    receipt = row['receipt_number']
    if receipt is not None:
        matched = RECEIPT_NUMBER.fullmatch(receipt) if type(receipt) is str else None
        if (matched is None or row.get('payment_method') != 'online'
                or matched.group(1) != seller['receipt_prefix']):
            raise ValueError('Invalid saved receipt number.')
    return {'booking_number': row['booking_number'], 'receipt_number': receipt, 'seller': seller} | panel_facts(row)


def appointment_facts(row):
    """V1 emits no new fields. V2 is complete or rejected, never partly guessed."""
    if 'facts_version' not in row:
        if any(key in row for key in FIELDS[1:]) or 'direct_note' in row:
            raise ValueError('Unversioned appointment facts.')
        if row.get('meeting_mode') == 'in_person' or row.get('payment_state') in PAID_OUTSIDE.values():
            raise ValueError('Missing appointment facts version.')
        return {}
    if (type(row['facts_version']) is not int or row['facts_version'] != 2
            or any(key not in row for key in FIELDS)
            or type(row['resource_id']) is not str
            or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', row['resource_id'])
            or type(row['resource_name']) is not str or not 1 <= len(row['resource_name']) <= 150
            or not row['resource_name'].strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in row['resource_name'])
            or row['payment_method'] not in ('online', 'at_clinic', 'direct')
            or type(row['display_duration']) is not bool
            or type(row['amount_due_paise']) is not int
            or type(row.get('amount_paise')) is not int
            or not 0 <= row['amount_due_paise'] <= row['amount_paise']):
        raise ValueError('Invalid saved appointment facts.')
    location = location_facts(row['location'])
    if (row.get('meeting_mode') == 'in_person') != (location is not None):
        raise ValueError('Contradictory visit location.')
    if (row['payment_method'] == 'direct') != ('direct_note' in row):
        raise ValueError('Contradictory payment note.')
    if row['payment_method'] in PAID_OUTSIDE:
        # The same rules for both, for any meeting kind: no order, nothing captured or refunded.
        if (row.get('order_state') != 'not_required' or row.get('payment_state') != PAID_OUTSIDE[row['payment_method']]
                or row.get('captured_paise') != 0 or row.get('refunded_paise') != 0
                or row.get('state') not in ('confirmed', 'cancelled')
                or row['amount_due_paise'] != (0 if row['state'] == 'cancelled' else row['amount_paise'])
                or row.get('provider_order_id') is not None or row.get('attempted_at') is not None):
            raise ValueError('Contradictory at-clinic payment facts.' if row['payment_method'] == 'at_clinic'
                             else 'Contradictory direct payment facts.')
    elif row.get('order_state') == 'not_required' or row.get('payment_state') in PAID_OUTSIDE.values():
        raise ValueError('Contradictory online payment facts.')
    facts = {key: location if key == 'location' else row[key] for key in FIELDS}
    if row['payment_method'] == 'direct':
        facts['direct_note'] = direct_note(row['direct_note'])
    return facts
