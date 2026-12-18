"""The legacy provider id `default` (contract `docs/format-3-gains.md` §4, G2), and the move's replacement of the stored
installation (§9, build map 09 row C-R).

A website moved from 1.x keeps its one provider's id `default`, so its upcoming bookings, claims and calendar keep
their resource. A new website can never choose it: a document may list `default` only when the saved document is
version 1 (the one-way version 1 → 3 save) or a format 3 document that already lists it. `BusinessSettings.parse`
refuses `default` unless it is told otherwise (`allow_default`); every save sets that flag from this rule, a loader of
the saved document sets it to `True` (the database accepted the document when it was saved). The database's twin is
`settings_default_allowed` (066), which `settings_provider_valid` asks with the saved document; both layers read the
shared vectors in `tests/fixtures/format-3-gains/default.json`.
"""
from collections.abc import Mapping

LEGACY_PROVIDER = "default"


def _version(document):
    value = document.get("version")
    return value if type(value) is int else None


def lists_default(document):
    """Whether a document's `providers` list holds the legacy id (a malformed list holds nothing)."""
    providers = document.get("providers") if isinstance(document, Mapping) else None
    return type(providers) is list and any(
        isinstance(provider, Mapping) and provider.get("id") == LEGACY_PROVIDER for provider in providers)


def default_allowed(saved: Mapping | None, new: Mapping) -> bool:
    """Whether `new` may list the provider `default`, given the saved document (`None` when there is none).

    Only a format 3 document lists providers, so any other `new` answers `False`. A saved version 1 document allows
    it (the conversion's first save); a saved format 3 document allows it only when it lists `default` already. No
    saved document, a version 2 document or anything else: `False`.
    """
    if not isinstance(new, Mapping) or _version(new) != 3 or not isinstance(saved, Mapping):
        return False
    version = _version(saved)
    return version == 1 or (version == 3 and lists_default(saved))


INSTALLATION_IDENTITY = ("installation_id", "origin", "environment")


def installation_replacement(stored: Mapping | None, old: Mapping, new: Mapping) -> str:
    """What the database's `operator_replace_installation` (066) answers when the move replaces the stored
    installation, booking being closed (the database alone judges that): `"replace"`, `"unchanged"` (the stored copy is
    already `new`), or the refusal's message, in the database's order: `new` must parse as an installation
    (`Installation.parse`, the twin of `configure_installation_checks`), the stored copy must exist and be exactly
    `old`, the identity (installation id, origin, environment) and the private calendar map must stay the same.
    The shared vectors are `tests/fixtures/format-3-gains/installation.json`.
    """
    from .errors import Rejected
    from .settings import Installation
    try:
        Installation.parse(new)
    except Rejected:
        return "invalid installation settings"
    if not isinstance(stored, Mapping):
        return "installation is missing"
    if stored == new:
        return "unchanged"
    if stored != old:
        return "installation changed"
    if any(stored.get(name) != new.get(name) for name in INSTALLATION_IDENTITY):
        return "installation identity cannot be replaced"
    if stored.get("resource_calendars") != new.get("resource_calendars"):
        return "calendar mappings must match existing resources and preserve saved owners"
    return "replace"
