"""The public read's size limit (chunk 03 plan section 5.1; build map 09 ruling T-R) and Python's early refusal.

The database decides: migration 069's `public_read_size_guard` refuses every save of the settings document or of a
person's row (P0422 `read too large`, the plug's `read_too_large`) when the largest read those documents allow would pass
`LIMIT` bytes, so the read and the booking-policy answer always fit the browser's 131,072-byte transport. This module
refuses earlier, before any database call, only what is certainly too large (J14-J15): the parts of the document the read
copies whole (the names of the people shown and of their services, the services' prices, the reviews shown, the switches'
keys and the words shown when a switch is off) already pass the limit on their own. Anything else is left to the database,
which measures the read itself (build map section 7.1; the exact rule is the database's alone, contract section 17). The
profile saves have no Python pre-check: a profile alone cannot prove the read too large.
"""
import json

LIMIT = 120_000
# The database's refusal (069); `service_control.REFUSALS` turns it into the plug's 422 `read_too_large`.
REFUSAL = ('P0422', 'read too large')


def served_size(value):
    """The size the light read sends a value in (`public_read.py`): compact JSON in UTF-8. The database's
    `json_compact_bytes` (069) counts the same, byte for byte."""
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())


def _items(document, name):
    value = document.get(name) if type(document) is dict else None
    return [item for item in value if type(item) is dict] if type(value) is list else []


def lower_bound(document):
    """At most the size of the read: the parts of the document the read copies whole, each counted once."""
    shown = [item for item in _items(document, 'providers') if item.get('status') == 'active' and item.get('shown') is True]
    ids = {item.get('id') for item in shown}
    total = sum(served_size(item['names']) for item in shown if 'names' in item)
    for item in _items(document, 'services'):
        if item.get('enabled') is True and item.get('provider_id') in ids:
            total += sum(served_size(item[name]) for name in ('names', 'pricing') if name in item)
    for item in _items(document, 'reviews'):
        if item.get('shown') is True:
            total += served_size({name: value for name, value in item.items() if name != 'shown'})
    # The switches become one object keyed by `key` (067's public_catalogue_members): a repeated key is sent once, with
    # its last item; a key that is not text is left to the database.
    switches = {item['key']: item for item in _items(document, 'site_catalogue') if type(item.get('key')) is str}
    for key, item in switches.items():
        total += served_size(key)
        if item.get('on') is False and 'off_text' in item:
            total += served_size(item['off_text'])
    return total


def refuse_when_certainly_too_large(document):
    """Refuses, before the database, a document whose read is certainly over `LIMIT` (the plug's settings save and the
    move's step 6 call this)."""
    if lower_bound(document) > LIMIT:
        from .service_control import REFUSALS, ControlError
        raise ControlError(*REFUSALS[REFUSAL])
