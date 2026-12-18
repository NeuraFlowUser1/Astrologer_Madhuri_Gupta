"""The visitor's private link to one booking (chunk 04 B3, RD-92; migration 079).

Every confirmation, move and reminder to the visitor can carry `{link}`: the website's "My booking" page followed by
`#k=<token>`. The token is `l1.<key id>.<booking id, 16 bytes base64url>.<MAC>`, the MAC an HMAC (the key ring
`BOOKING_BOOKING_LINK_KEYS`, purpose `booking-link`, bound to this installation and environment like every ring) over the
booking's id and its `link_epoch`. Nothing secret is stored: a contact correction raises `link_epoch` (078), which ends
every earlier link; the booking's erasure ends it too; a key removed from the ring ends the links made with it, while a
rotated-out key that is still in the ring keeps them working (`keys.KeyRing`, the other rings' rotation). The ring shares
no key with the booking's own rings or the phone code's (`separate`, `keys.independent`, as each group of rings is
checked where it is loaded): the host loads it only beside them (`keys_from_environment`), else the link is off.

The page reads the token after `#` (a fragment never reaches a server or its logs) and posts it to `POST /api/booking/link`,
which answers the booking's receipt facts as the lookup does (never the note, the preparation, the age, the booker or the
phone). Every bad, foreign, rotated-out, raised-epoch or erased token answers the same `link_unavailable` (404); the MAC
is compared in constant time and checked before anything the database answered is used.
"""
import base64
from dataclasses import dataclass,field
import re
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field

from .connection import StorageUnavailable
from .keys import KeyRing,independent

LINK_KEYS='BOOKING_BOOKING_LINK_KEYS'
PURPOSE='booking-link'
PATH='/api/booking/link'
TOKEN=re.compile(r'l1\.([a-z0-9][a-z0-9_-]{0,31})\.([A-Za-z0-9_-]{22})\.([a-f0-9]{64})\Z')
FRAGMENT='{linkKey}'


def booking_part(booking):
    """The booking id as the token carries it: its 16 bytes, base64url, unpadded (22 characters)."""
    return base64.urlsafe_b64encode(UUID(str(booking)).bytes).decode('ascii').rstrip('=')


def parse(token):
    """(key id, booking id, MAC) of a well-formed token, else None. Says nothing about whether it is genuine."""
    matched=TOKEN.fullmatch(token) if type(token) is str else None
    if matched is None:
        return None
    # 22 characters of the URL-safe alphabet (the pattern) always decode to exactly 16 bytes.
    booking=UUID(bytes=base64.urlsafe_b64decode(matched.group(2)+'=='))
    # One spelling per booking: a token whose last character carries stray bits is not the one this installation made.
    if booking_part(booking)!=matched.group(2):
        return None
    return matched.group(1),booking,matched.group(3)


def epoch_text(epoch):
    if type(epoch) is not int or not 1<=epoch<=1000000:
        raise ValueError('A link epoch is 1 to 1,000,000.')
    return str(epoch).encode('ascii')


@dataclass(frozen=True)
class LinkKeys:
    """The link ring; holds the keys, shows nothing."""
    ring:KeyRing=field(repr=False)

    def __post_init__(self):
        if not isinstance(self.ring,KeyRing) or self.ring.purpose!=PURPOSE:
            raise ValueError('The private link requires its own key.')

    @classmethod
    def from_environment(cls,environment):
        from .secret_configuration import ring
        return cls(ring(environment,LINK_KEYS,PURPOSE))

    def mac(self,booking,epoch,*,key_id=None):
        return self.ring.digest('booking-link:'+str(UUID(str(booking))),epoch_text(epoch),key_id=key_id)

    def token(self,booking,epoch):
        """A link token made with the active key."""
        return '.'.join(('l1',self.ring.active,booking_part(booking),self.mac(booking,epoch)))

    def knows(self,key_id):
        return any(identifier==key_id for identifier,_ in self.ring.keys)

    def matches(self,key_id,booking,epoch,mac):
        """Whether `mac` is this ring's MAC for the booking at this epoch with `key_id` (constant-time compare)."""
        try:
            text=epoch_text(epoch)
        except ValueError:
            return False
        return self.knows(key_id) and self.ring.matches('booking-link:'+str(UUID(str(booking))),text,mac,key_id=key_id)


def separate(keys,settings,phone_code_keys=None):
    """`keys` if the link's ring stands apart from the booking's own rings (receipt, context, risk) and, when given, the
    phone code's (its digest ring and the message values' ring): one installation and environment, a purpose each, no key
    shared (security review 04 N2; `keys.independent`, as each other group of rings is checked). Raises otherwise."""
    rings=[settings.receipt_key.ring,settings.context_key.ring,settings.risk_key,keys.ring]
    if phone_code_keys is not None:
        rings+=[phone_code_keys.digest_key,phone_code_keys.cipher.ring]
    independent(tuple(rings))
    return keys


def keys_from_environment(environment,settings,phone_code_keys=None):
    """The host's link ring (hosting.py, optional like the code's): `BOOKING_BOOKING_LINK_KEYS`, kept apart (`separate`)."""
    return separate(LinkKeys.from_environment(environment),settings,phone_code_keys)


def message_values(keys,booking,epoch,template):
    """The pack's `link` and `linkKey` for one message (lane M renders them): `template` is the pack's
    `links.myBooking` for the message's language, ending in `{linkKey}`; without keys or a template there is no link."""
    if not isinstance(keys,LinkKeys) or type(template) is not str or not template.endswith(FRAGMENT):
        return {}
    token=keys.token(booking,epoch)
    return {'link':template[:-len(FRAGMENT)]+token,'linkKey':token}


class LinkRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    token:str=Field(min_length=1,max_length=200)


def unavailable():
    return JSONResponse({'code':'link_unavailable','message':'This link no longer opens a booking.'},404)


def add_link_route(app,store,settings,keys,verified_address):
    """`keys` a LinkKeys or None (then every token is unavailable). Admission as the lookup's (booking_lookup.guard)."""
    from .booking_lookup import detail_answer,guard
    admitted=guard(store,settings,verified_address)

    @app.post(PATH)
    def booking_link(request:Request,body:LinkRequest):
        refusal=admitted(request)
        if refusal is not None:
            return refusal
        parsed=parse(body.token)
        if parsed is None or keys is None or not keys.knows(parsed[0]):
            return unavailable()
        key_id,booking,mac=parsed
        value=store.booking_link(booking,request.state.booking_activation_epoch)
        if type(value) is not dict:
            raise StorageUnavailable()
        if value.get('code')=='link_unavailable':
            return unavailable()
        if value.get('code')!='ok' or type(value.get('link_epoch')) is not int or not isinstance(value.get('booking'),dict):
            raise StorageUnavailable()
        if not keys.matches(key_id,booking,value['link_epoch'],mac):
            return unavailable()
        return detail_answer(value,value['booking'].get('request_id'))
