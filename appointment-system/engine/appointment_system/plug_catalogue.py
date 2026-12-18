"""What the room may ask, and of whom (contract `docs/room-plug.md` §7, §8 and §15.2).

The twelve features are the room key editor's seven rows (RD-56, RD-57): `see` values that open a screen's reads and
`change` values that allow its writes. A change value counts only with its see value (`PAIRS`); `booking.change` stands
alone (the booking state is shown to every key) and `payments.see` has no change value. A client key's `grt` holding a
change value without its see value is refused, so the Python layer and `plug_effective` (062) compute the same
effective features. The master carries no `grt` and may do everything.

A row's master-only status lives in its roles (CR-M1): features are checked only for a client role on a row that names
some, so every master-only row has the roles `master` alone, and every row a client role reaches names at least one
feature, except `plug.hello`, `plug.sign_out` and `site.state`. `CATALOGUE` holds the twenty rows lane P builds
(migration 062 inserts them into `plug_actions`) and part B's six (068 inserts them, room map §9.2); a test proves the
two layers equal and proves both rules. Since 070 a team member's key (`client_staff`) reaches four rows more in its own
provider scope: `bookings.correct_contact`, `hours.read`, `hours.save` and `connections.link` (contract §15.4). Chunk 04
(081, contract §15.7; plan C3, RD-91) adds six master-only rows for the channels the room runs (`messages.*`, handlers in
`plug_actions_messages`, lane M); no feature name and no key-editor row is added.
"""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .plug_body import body_limit

# Each change value, with the see value it needs.
PAIRS: Mapping[str, str] = MappingProxyType({
    'bookings.change': 'bookings.see', 'hours.change': 'hours.see', 'fees.change': 'fees.see',
    'inquiries.answer': 'inquiries.see', 'website.change': 'website.see'})
FEATURES = frozenset({'bookings.see', 'bookings.change', 'hours.see', 'hours.change', 'fees.see', 'fees.change',
                      'inquiries.see', 'inquiries.answer', 'payments.see', 'booking.change', 'website.see',
                      'website.change'})
ROLES = frozenset({'master', 'client_owner', 'client_staff'})
CLIENT_ROLES = frozenset({'client_owner', 'client_staff'})
KINDS = frozenset({'read', 'write'})
SCOPES = frozenset({'none', 'owner', 'any'})
# The rows a client role may reach without naming a feature (rule 1 of room map §9.6).
FEATURELESS = frozenset({'plug.hello', 'plug.sign_out', 'site.state'})


def effective(grt):
    """The key's effective features: None for the master (no `grt`), else the given features once every change value
    is checked to come with its see value. Unknown names, repeats or a lone change value: PlugRefused('plug_refused')."""
    from .plug_token import PlugRefused
    if grt is None:
        return None
    if (type(grt) not in (list, tuple) or any(type(name) is not str or name not in FEATURES for name in grt)
            or len(set(grt)) != len(grt)):
        raise PlugRefused('plug_refused', 401)
    granted = frozenset(grt)
    if any(PAIRS[name] not in granted for name in granted if name in PAIRS):
        raise PlugRefused('plug_refused', 401)
    return granted


@dataclass(frozen=True)
class ActionRule:
    """One catalogue row (§15.1's columns)."""
    name: str
    kind: str
    scope: str
    roles: frozenset
    features: frozenset
    old_format: bool
    body_limit: int

    def __post_init__(self):
        if (self.kind not in KINDS or self.scope not in SCOPES or not self.roles or not self.roles <= ROLES
                or not self.features <= FEATURES or type(self.old_format) is not bool
                or self.body_limit != body_limit(self.name)
                or (self.roles & CLIENT_ROLES and not self.features and self.name not in FEATURELESS)
                or (not self.roles & CLIENT_ROLES and self.features)):
            raise ValueError('catalogue row')


ALL = ('master', 'client_owner', 'client_staff')
OWNERS = ('master', 'client_owner')
MASTER = ('master',)


def _row(name, kind, scope, roles, features, old_format=False):
    return name, ActionRule(name, kind, scope, frozenset(roles), frozenset(features), old_format, body_limit(name))


CATALOGUE: Mapping[str, ActionRule] = MappingProxyType(dict((
    # The plug itself.
    _row('plug.hello', 'read', 'none', ALL, (), True),
    _row('plug.sign_out', 'write', 'none', ALL, (), True),
    # The website's head.
    _row('site.booking', 'write', 'owner', OWNERS, ('booking.change',)),
    # Bookings.
    _row('bookings.range', 'read', 'any', ALL, ('bookings.see',)),
    _row('bookings.find', 'read', 'any', ALL, ('bookings.see',)),
    _row('bookings.detail', 'read', 'any', ALL, ('bookings.see',)),
    _row('bookings.move', 'write', 'any', ALL, ('bookings.change',)),
    _row('bookings.cancel', 'write', 'any', ALL, ('bookings.change',)),
    _row('bookings.correct_contact', 'write', 'any', ALL, ('bookings.change',)),
    _row('bookings.close_time', 'write', 'any', ALL, ('bookings.change',)),
    _row('bookings.open_time', 'write', 'any', ALL, ('bookings.change',)),
    # Hours.
    _row('hours.read', 'read', 'any', ALL, ('hours.see',)),
    _row('hours.save', 'write', 'any', ALL, ('hours.change',)),
    # Services and fees.
    _row('fees.read', 'read', 'owner', OWNERS, ('fees.see',)),
    _row('fees.save', 'write', 'owner', OWNERS, ('fees.change',)),
    # Payments.
    _row('payments.done', 'write', 'owner', MASTER, ()),
    # Website.
    _row('website.read', 'read', 'owner', OWNERS, ('website.see',)),
    _row('website.save', 'write', 'owner', OWNERS, ('website.change',)),
    _row('connections.link', 'write', 'any', ALL, ('bookings.change',)),
    _row('connections.finish', 'write', 'owner', MASTER, ()),
    # Part B (068; room map §9.2, contract §15.3).
    _row('site.state', 'read', 'any', ALL, ()),
    _row('site.retry', 'write', 'any', ALL, ('bookings.change', 'inquiries.answer')),
    _row('bookings.free_times', 'read', 'any', ALL, ('bookings.change',)),
    _row('inquiries.list', 'read', 'owner', OWNERS, ('inquiries.see',)),
    _row('inquiries.answered', 'write', 'owner', OWNERS, ('inquiries.answer',)),
    _row('payments.list', 'read', 'owner', OWNERS, ('payments.see',)),
    # Chunk 04 (081; contract §15.7): the channels, the master's only.
    _row('messages.state', 'read', 'owner', MASTER, ()),
    _row('messages.connect', 'write', 'owner', MASTER, ()),
    _row('messages.check', 'write', 'owner', MASTER, ()),
    _row('messages.disconnect', 'write', 'owner', MASTER, ()),
    _row('messages.pack_load', 'write', 'owner', MASTER, ()),
    _row('messages.ids', 'write', 'owner', MASTER, ()),
)))


def check_allowed(rule, claims):
    """The action is in the catalogue for this role and the key's effective features include one it needs (§7):
    otherwise PlugRefused('not_allowed', 403)."""
    from .plug_token import PlugRefused
    if claims.rol not in rule.roles:
        raise PlugRefused('not_allowed', 403)
    if claims.rol in CLIENT_ROLES and rule.features:
        granted = effective(claims.grt)
        if not granted & rule.features:
            raise PlugRefused('not_allowed', 403)


def scope_for(rule, role):
    """The engine scope a request runs in: None (no lease), 'owner' or 'provider' (client staff on an `any` row)."""
    if rule.scope == 'none':
        return None
    return 'provider' if role == 'client_staff' else 'owner'
