"""The plug's request bodies (contract `docs/room-plug.md` §1): one JSON object, UTF-8 without a byte-order mark, no
duplicate member names, integers only (no fractions, exponents, NaN or Infinity), nesting at most 32 deep, within
the body limit counted on the bytes received. The rules are the engine's own (`serialization`), applied here because
`serialization.decode` refuses any limit above 131,072 bytes and `fees.save` and `website.save` carry a 131,072-byte
document in their envelope, `messages.ids` the approved-ids rows and `messages.pack_load` a message pack of up to 1 MiB
(chunk 04, plan C3). Any valid JSON is accepted, escapes included; the room sends raw UTF-8 with compact separators.
"""
import json

from .errors import Rejected
from .serialization import _bounded, _not_number, _pairs

MAX_BODY = 16384
MAX_SETTINGS_BODY = 135168
# A message pack of up to 1 MiB in its envelope (`messages.pack_load`, this row only; build map 11 section 7).
MAX_PACK_BODY = 1114112
LARGE_BODIES = frozenset({'fees.save', 'website.save', 'messages.ids'})
PACK_BODIES = frozenset({'messages.pack_load'})


def body_limit(action):
    """The byte limit of an action's body: 1,114,112 for `messages.pack_load`, 135,168 for `fees.save`,
    `website.save` and `messages.ids`, 16,384 for every other action."""
    if action in PACK_BODIES:
        return MAX_PACK_BODY
    return MAX_SETTINGS_BODY if action in LARGE_BODIES else MAX_BODY


def decode_body(raw, limit):
    """The body as a dict, or PlugRefused('plug_refused', 401)."""
    from .plug_token import PlugRefused
    if type(raw) is not bytes or type(limit) is not int or not 2 <= limit <= MAX_PACK_BODY or len(raw) > limit:
        raise PlugRefused('plug_refused', 401)
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_float=_not_number,
                           parse_constant=_not_number)
        _bounded(value)
    except (UnicodeError, ValueError, TypeError, RecursionError, Rejected):
        raise PlugRefused('plug_refused', 401) from None
    if type(value) is not dict:
        raise PlugRefused('plug_refused', 401)
    return value
