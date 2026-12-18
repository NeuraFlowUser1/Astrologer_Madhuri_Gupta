"""One explicitly bound installation per process; no account discovery or fallback."""

from dataclasses import dataclass
import os
from pathlib import Path
from threading import Lock

from .errors import unavailable
from .serialization import decode
from .settings import BusinessSettings, Installation, canonical_business_contacts


@dataclass(frozen=True)
class Profile:
    installation: Installation
    initial_business: BusinessSettings

    def facts(self):
        return self.installation.document


_profile = None
_lock = Lock()
# RD-41 (chunk 02 plan section 9.1): the team's address leaves a website's committed project file; the protected
# hosting value carries it (on the team's computer, the operator store). The database keeps its own stored copy.
TEAM_EMAIL = "BOOKING_TEAM_EMAIL"


def with_team_email(document, environment=None):
    """The project document as the installation declares it: a file without `owners.agency_email` gets it from
    BOOKING_TEAM_EMAIL, before parsing (`Installation.parse` is unchanged). A file that still names the address (one
    not moved yet) is used as it is, and a hosting value that differs from it refuses. Every tool that connects then
    compares the whole document with the database's stored copy (`tools/setup.py` `installed`, the migration
    login's connection in `tools/install/connections.py`, `tools/install/move.py`), so a wrong value stops there."""
    source = os.environ if environment is None else environment
    value = source.get(TEAM_EMAIL)
    if type(document) is not dict or type(document.get("owners")) is not dict:
        return document
    owners = document["owners"]
    if "agency_email" in owners:
        if value and (type(owners["agency_email"]) is not str or value.lower() != owners["agency_email"].lower()):
            raise ValueError("The team address differs from the project file.")
        return document
    if not value:
        raise ValueError("The team address (BOOKING_TEAM_EMAIL) is required.")
    return dict(document, owners=dict(owners, agency_email=value))


def configure(installation, initial_business):
    """Called by the contained host wrapper before importing provider composition.

    A process never switches installations. Business changes are read from the
    database, not by modifying this bootstrap snapshot or hot-reloading files.
    """
    # G2 (gains section 4, CR-M9): a loader; the database's settings_provider_valid still judges every save. Chunk 03
    # (plan section 8.1): the hosted application serves format 3 alone, so a version 1 or 2 document is refused here
    # (`BusinessSettings.parse`'s `settings_version_not_supported`); the move reads a 1.x website's document only
    # through its converter (`tools/format3/legacy.py`, MR-10). The installation parser has already checked the
    # calendar map's form and that each address is her notification address; who may have a calendar is judged only
    # by the database, against the saved document, so a provider added after installation never stops the process (D17).
    incoming = Profile(Installation.parse(installation),
                       BusinessSettings.parse(canonical_business_contacts(initial_business), allow_default=True))
    global _profile
    with _lock:
        if _profile is not None and _profile != incoming:
            raise ValueError("An installation change requires a fresh process.")
        _profile = incoming
    return incoming


def load(project_file, environment=None):
    path = Path(project_file)
    business = path.with_name("business-settings.json")
    if (path.is_symlink() or business.is_symlink() or not path.is_file()
            or not business.is_file() or path.stat().st_size > 131072
            or business.stat().st_size > 131072):
        raise ValueError("Explicit project settings are required.")
    return configure(with_team_email(decode(path.read_bytes()), environment), decode(business.read_bytes()))


def profile():
    if _profile is None:
        raise unavailable()
    return _profile


def installation():
    return profile().facts()


def business():
    """Bootstrap/migration facts only. Scheduling always reads current SQL policy."""
    return profile().initial_business.document


def origin():
    return installation()["origin"]


def label():
    return installation()["label"]


def project_id():
    return installation()["project_id"]


def owners():
    declared = installation()["owners"]
    return {"client": declared["client_email"], "agency": declared["agency_email"]}


def sender():
    return installation()["sender"]


def worker_origin():
    return installation()["worker"]["origin"]
