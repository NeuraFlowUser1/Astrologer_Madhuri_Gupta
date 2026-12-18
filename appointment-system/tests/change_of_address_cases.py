"""Builds the shared vectors of the change of a website's address (chunk 04 item D3: migration 082's
`operator_change_address` and its Python twin `appointment_system.address_change.address_change`); invented data only.

`python -m tests.change_of_address_cases` (from the release folder, with PYTHONPATH=.:engine) rewrites
`tests/fixtures/change-of-address/cases.json`. Every case starts from the stored installation `stored` (the test
installation the SQL fixtures declare). Python answers `address_change(stored, old, origin, aliases)`; SQL calls
`operator_change_address(old, origin, aliases)` as the maintenance login. `python` and `sql` are each side's answer:
`change`, `unchanged` or the refusal's message. They differ only where Python's parser lets through an address the
database's rule refuses (`note`).
"""
import json
from copy import deepcopy
from pathlib import Path

from .fixtures import installation

FILE = Path(__file__).parent / "fixtures" / "change-of-address" / "cases.json"
OTHER_ID = "5c2e9a71-4b3d-4f8e-a6c1-2d7b9e0f3a48"
MOVED = "https://moved.example.test"
INVALID = "invalid installation settings"


def stored():
    """The installation the SQL fixtures declare (test_sql_company.CompanyFixture)."""
    value = installation()
    value["database_targets"]["web"]["role"] = "appointment_system_web"
    return value


def changed(**members):
    return deepcopy(stored()) | members


def case(name, origin, aliases=(), *, old=None, python="change", sql=None, note=None):
    value = {"name": name, "old": old or stored(), "origin": origin,
             "aliases": list(aliases) if isinstance(aliases, tuple) else aliases, "python": python,
             "sql": python if sql is None else sql}
    return value | ({"note": note} if note else {})


def cases():
    production = changed(environment="production")
    return [
        case("new-address", MOVED),
        case("new-address-with-an-alias", MOVED, ["https://www.moved.example.test"]),
        case("new-address-with-a-port", "https://moved.example.test:8443"),
        case("local-address-outside-production", "http://localhost:4321"),
        case("same-address", stored()["origin"], python="unchanged"),
        case("already-changed", stored()["origin"], old=changed(origin="https://older.example.test"), python="unchanged"),
        case("old-copy-is-stale", MOVED, old=changed(label="An older copy"), python="installation changed"),
        case("another-installation", MOVED, old=changed(installation_id=OTHER_ID),
             python="installation identity cannot be replaced"),
        case("another-environment", MOVED, old=changed(environment="development"),
             python="installation identity cannot be replaced"),
        case("production-copy-of-a-test-installation", MOVED, old=production,
             python="installation identity cannot be replaced"),
        case("plain-http", "http://moved.example.test", python=INVALID),
        case("a-path", "https://moved.example.test/book", python=INVALID),
        case("capital-letters", "https://Moved.example.test", python=INVALID),
        case("credentials", "https://visitor@moved.example.test", python=INVALID),
        case("a-trailing-dot", "https://moved.example.test.", python=INVALID),
        case("port-too-large", "https://moved.example.test:65536", python=INVALID),
        case("no-address", None, python=INVALID),
        case("production-with-a-port", "https://moved.example.test:8443", old=production, python=INVALID),
        case("production-plain-http-on-localhost", "http://localhost", old=production, python=INVALID),
        case("production-localhost", "https://localhost", old=production, python=INVALID),
        # Session 07 (security review 04 N6, RD-143; 084): in production a dotted name whose last label is not numeric.
        case("production-ip-address", "https://10.0.0.5", old=production, python=INVALID),
        case("production-single-label", "https://intranet", old=production, python=INVALID),
        case("production-hex-last-label", "https://example.0x10", old=production, python=INVALID),
        case("alias-is-the-address", MOVED, [MOVED], python=INVALID),
        case("alias-twice", MOVED, ["https://www.moved.example.test"] * 2, python=INVALID),
        case("alias-invalid", MOVED, ["ftp://www.moved.example.test"], python=INVALID),
        case("alias-not-a-text", MOVED, [7], python=INVALID),
        case("twenty-one-aliases", MOVED, ["https://a%d.moved.example.test" % n for n in range(21)], python=INVALID),
        case("twenty-aliases", MOVED, ["https://a%d.moved.example.test" % n for n in range(20)]),
        case("aliases-not-a-list", MOVED, {"www": "https://www.moved.example.test"}, python=INVALID),
        case("empty-port", "https://moved.example.test:", python="change", sql=INVALID,
             note="Python's parser reads an empty port as no port; the database's rule refuses it"),
    ]


def build():
    return {"stored": stored(), "cases": cases()}


def write(path=FILE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build(), indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
