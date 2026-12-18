"""Settings and profile saves, checked member by member (contract `docs/room-plug.md` §7; room map §9.3).

Every member of the format 3 document and of a person's profile belongs to exactly one save action, and a client key
needs that member's feature (or may not change it at all: master only). `settings_changes(old, new)` compares a new
document with the saved one, `profile_changes(old, new)` a new profile with the saved one; each answers `Changes`, the
distinct (action, feature) pairs of the changed members: `feature` None is a member only the master may change,
`action` None a member no save may change (`version`). `require(changes, action, effective)` then allows a save only
when every changed member is the save's own (for every role: each button is one write and its Undo is exact) and, for
a client key, each needs a feature the key holds.

The same table runs inside the database (`plug_settings_sections`, last made in 081 with chunk 04's `lookup` and
`ages`, and `plug_profile_sections`, 062); both layers answer the same for every vector in `tests/fixtures/plug/sections.json` and
`tests/fixtures/format-3-gains/catalogue.json`. Members are compared as JSON values (a boolean is never equal to a
number), and a shape this comparison cannot read belongs to `website.save`, master only (the engine then refuses it
with its own code).

G9 (067; gains section 10.4): the website's switches (`site_catalogue`, matched by `key`) and reviews (`reviews`,
matched by `id`) are `website.save`'s. Each switch's `on` and each review's `shown` need `website.change`; entries
added, removed or reordered, and any other member of an entry (its words, group, name, stars...), are the master's.

Room session 06 (RD-121; 083): a profile save keeps every one of the four profile members it leaves out as saved, so
`website.save`'s profile part may send a person's contact lines without her hours. `plug.hello` announces it as the
plug feature `filled_profile` (`PLUG_FEATURES`).
"""
from dataclasses import dataclass

from . import site_catalogue

FEES, WEBSITE, HOURS = 'fees.save', 'website.save', 'hours.save'
SAVES = frozenset({FEES, WEBSITE, HOURS})
# Top-level members a `website.change` key may change through `website.save`.
WEBSITE_MEMBERS = frozenset({'slot_step_minutes', 'notice_minutes', 'horizon_days', 'buffer_before_minutes',
                             'buffer_after_minutes', 'location', 'booking_verification', 'required_contacts',
                             # Chunk 04 (076, 081; plan B3, B4): how a visitor finds a booking, and whether ages are asked.
                             'lookup', 'ages'})
SITE_SWITCHES = frozenset({'online_payment', 'offers', 'enquiry', 'booking_for_someone_else', 'birth_details'})
# A person's members: the client's own (`fees.change`), the master's through `fees.save`, ignored, and the rest
# (`website.save`, master only: timing, payment, seller, cancellation, message_language and anything else).
PERSON_FEES = frozenset({'shown'})
PERSON_MASTER_FEES = frozenset({'names', 'status', 'booking'})
PERSON_IGNORED = frozenset({'self_service'})
# A service's members: the client's own (`fees.change`) and the master's through `fees.save`; the rest is the
# catch-all's (`website.save`, master only).
SERVICE_FEES = frozenset({'enabled', 'duration_minutes', 'pricing'})
SERVICE_MASTER_FEES = frozenset({'names', 'provider_id', 'required_preparation', 'meetings', 'location'})
PROFILE_HOURS = frozenset({'hours', 'contact_hours'})
PROFILE_WEBSITE = frozenset({'contact', 'answering_phone'})
# The profile members a save may leave out, each then kept as saved (070 for the contact lines; 083, RD-121, the hours).
PROFILE_FILLED = PROFILE_HOURS | PROFILE_WEBSITE
# What this website's plug does beyond its actions, named in `plug.hello`'s `features` (contract §15.2): the room reads
# them before relying on a behaviour a website of an older build lacks.
PLUG_FEATURES = frozenset({'filled_profile'})
MISSING = object()


@dataclass(frozen=True)
class Changes:
    members: tuple


def same(left, right):
    """JSON equality: the same types all the way down (True is not 1), objects by members, arrays in order."""
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(same(left[name], right[name]) for name in left)
    if type(left) is list:
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    return left == right


def _key(member):
    return member[0] or '', member[1] or ''


class _Collector:
    def __init__(self):
        self.found = set()

    def add(self, action, feature=None):
        self.found.add((action, feature))

    def changes(self):
        return Changes(tuple(sorted(self.found, key=_key)))


def _members(old, new):
    for name in sorted(set(old) | set(new)):
        before, after = old.get(name, MISSING), new.get(name, MISSING)
        if not same(before, after):
            yield name, before, after


def _items(value, identity='id'):
    """A list of objects with unique string ids (the member `identity`), as (ids in order, {id: item}); None when it
    is not one."""
    if type(value) is not list or any(type(item) is not dict or type(item.get(identity)) is not str for item in value):
        return None
    ids = [item[identity] for item in value]
    if len(set(ids)) != len(ids):
        return None
    return ids, {item[identity]: item for item in value}


def _inner(found, before, after, own):
    """`site` and `messages`: the members in `own` are a `website.change` key's; any other, or a shape that is not an
    object, is the master's."""
    if type(before) is not dict or type(after) is not dict:
        return found.add(WEBSITE)
    for name, _, _ in _members(before, after):
        found.add(WEBSITE, 'website.change' if name in own else None)


def _list(found, before, after, own, master_fees, ignored=frozenset()):
    """`providers` and `services`, matched by id: adding, removing or reordering is the master's through `fees.save`;
    then each member of an item kept on both sides."""
    old, new = _items(before), _items(after)
    if old is None or new is None:
        return found.add(WEBSITE)
    if old[0] != new[0]:
        found.add(FEES)
    for identifier in set(old[1]) & set(new[1]):
        for name, _, _ in _members(old[1][identifier], new[1][identifier]):
            if name in own:
                found.add(FEES, 'fees.change')
            elif name in master_fees:
                found.add(FEES)
            elif name not in ignored:
                found.add(WEBSITE)


def _entries(found, before, after, identity, switch):
    """G9's `site_catalogue` and `reviews`, matched by `identity`: adding, removing or reordering entries is the
    master's through `website.save`; then each changed member of an entry kept on both sides: its `switch` a
    `website.change` key's, any other the master's."""
    old, new = _items(before, identity), _items(after, identity)
    if old is None or new is None:
        return found.add(WEBSITE)
    if old[0] != new[0]:
        found.add(WEBSITE)
    for identifier in set(old[1]) & set(new[1]):
        for name, _, _ in _members(old[1][identifier], new[1][identifier]):
            found.add(WEBSITE, 'website.change' if name == switch else None)


def settings_changes(old, new):
    """The changes a new format 3 document makes to the saved one (room map §9.3)."""
    found = _Collector()
    if type(old) is not dict or type(new) is not dict:
        found.add(WEBSITE)
        return found.changes()
    for name, before, after in _members(old, new):
        if name == 'version':
            found.add(None)
        elif name in WEBSITE_MEMBERS:
            found.add(WEBSITE, 'website.change')
        elif name == 'site':
            _inner(found, before, after, SITE_SWITCHES)
        elif name == 'messages':
            _inner(found, before, after, frozenset({'channels'}))
        elif name == 'providers':
            _list(found, before, after, PERSON_FEES, PERSON_MASTER_FEES, PERSON_IGNORED)
        elif name == 'services':
            _list(found, before, after, SERVICE_FEES, SERVICE_MASTER_FEES)
        elif name in site_catalogue.ENTRIES:
            _entries(found, before, after, *site_catalogue.ENTRIES[name])
        else:
            found.add(WEBSITE)
    return found.changes()


def filled_profile(saved, sent):
    """A profile save may leave out any of `hours`, `contact_hours`, `contact` and `answering_phone` (the contact lines
    since build map §7.4, review M1; the hours since 083, RD-121, so `website.save`'s profile part can send contact
    lines alone): each one left out is the saved value, so it is no change; one that is sent (null included) is compared
    as it is, and nothing else is filled. `saved` the saved profile, `sent` the body's; anything that is not two objects
    is answered as sent (the comparison then refuses it)."""
    if type(saved) is not dict or type(sent) is not dict:
        return sent
    return {name: saved[name] for name in sorted(PROFILE_FILLED) if name in saved and name not in sent} | sent


def profile_changes(old, new):
    """The changes a new profile makes to the saved one: `hours` and `contact_hours` are `hours.save`'s with
    `hours.change`; `contact` and `answering_phone` `website.save`'s with `website.change`; anything else
    `website.save`'s, master only."""
    found = _Collector()
    if type(old) is not dict or type(new) is not dict:
        found.add(WEBSITE)
        return found.changes()
    for name, _, _ in _members(old, new):
        if name in PROFILE_HOURS:
            found.add(HOURS, 'hours.change')
        elif name in PROFILE_WEBSITE:
            found.add(WEBSITE, 'website.change')
        else:
            found.add(WEBSITE)
    return found.changes()


def allowed(changes, action, effective):
    """Whether this save (`action`) may make these changes for a key with these effective features (None: the
    master): every changed member is the save's own, and a client key holds each member's feature."""
    if not all(member == action for member, _ in changes.members):
        return False
    return effective is None or all(feature is not None and feature in effective for _, feature in changes.members)


def require(changes, action, effective):
    """The saved-document check a save handler runs after the lease opens: PlugRefused('not_allowed', 403) unless
    `allowed`."""
    from .plug_token import PlugRefused
    if not allowed(changes, action, effective):
        raise PlugRefused('not_allowed', 403)


def as_json(changes):
    """The shape the SQL twins answer: `{members: [[action, feature], …]}`, ordered by action then feature, with
    null for none."""
    return {'members': [[action, feature] for action, feature in changes.members]}
