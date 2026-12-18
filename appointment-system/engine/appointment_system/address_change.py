"""Changing a website's address after installation (chunk 04 item D3; migration 082 `operator_change_address`).

The database replaces the stored installation with the copy `old` whose `origin` and `aliases` alone are the new
ones, as the maintenance login, in one transaction. This module is its Python twin, read by `tools/setup.py
change-address` before the database is called, with the shared vectors `tests/fixtures/change-of-address/cases.json`.
The runbook is `docs/change-of-address.md`.
"""
from collections.abc import Mapping

# The database's refusals (082), word for word.
INVALID = "invalid installation settings"
MISSING = "installation is missing"
OTHER = "installation identity cannot be replaced"
STALE = "installation changed"


def changed(old, origin, aliases):
    """The installation copy `old` with only its address and aliases changed (a new dict; `old` is not touched)."""
    return dict(old, origin=origin, aliases=aliases)


def address_change(stored, old, origin, aliases):
    """What 082's `operator_change_address(old, origin, aliases)` answers: `"change"`, `"unchanged"` (the stored copy
    is already the new one) or the refusal's message, in the database's order: the new copy must parse as an
    installation (`Installation.parse`, the installer's own check: the address and every alias by `settings.origin`,
    at most 20 different aliases, none the address); the stored copy must exist, belong to the same installation and
    environment as `old`, and be exactly `old`. `stored` is the database's copy, or None when there is none."""
    from .errors import Rejected
    from .settings import Installation
    if not isinstance(old, Mapping) or type(aliases) is not list:
        return INVALID
    new = changed(old, origin, aliases)
    try:
        Installation.parse(new)
    except Rejected:
        return INVALID
    if not isinstance(stored, Mapping):
        return MISSING
    if any(stored.get(name) != old.get(name) for name in ("installation_id", "environment")):
        return OTHER
    if stored == new:
        return "unchanged"
    if stored != old:
        return STALE
    return "change"
