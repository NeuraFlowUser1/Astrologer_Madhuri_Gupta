"""Builds the shared vectors of the move's installation replacement (066 `operator_replace_installation`, build map 09
row C-R); invented data only.

`python -m tests.format_3_gains_installation` (from the release folder, with PYTHONPATH=.:engine) rewrites
`tests/fixtures/format-3-gains/installation.json`. Every case starts from the stored installation `stored` (the
test installation the SQL fixtures declare) with booking closed. Python answers
`settings_legacy.installation_replacement(stored, old, new)`; SQL calls `operator_replace_installation(old, new)` as
the maintenance login. `python` and `sql` are each side's answer: `replace`, `unchanged` or the refusal's message.
They differ only where the database names a refusal more exactly than Python's parser (`note`).
"""
import json
from copy import deepcopy
from pathlib import Path

from .fixtures import installation

FILE = Path(__file__).parent / "fixtures" / "format-3-gains" / "installation.json"
OTHER_ID = "7d1b6c55-2f0e-4c6b-9a3d-5e8f1a2b3c4d"


def stored():
    """The installation the SQL fixtures declare (test_sql_company.CompanyFixture)."""
    value = installation()
    value["database_targets"]["web"]["role"] = "appointment_system_web"
    return value


def changed(**members):
    value = deepcopy(stored())
    for name, item in members.items():
        if item is None:
            value.pop(name, None)
        else:
            value[name] = item
    return value


def cases():
    base = stored()
    contacts = [{"label": "Front desk", "phone": "+919800000010"}]
    replace = {"python": "replace", "sql": "replace"}
    return [
        {"name": "label-changed", "old": base, "new": changed(label="Example practice, moved")} | replace,
        {"name": "public-contacts-added", "old": base, "new": changed(public_contacts=contacts)} | replace,
        {"name": "sender-changed", "old": base,
         "new": changed(sender=base["sender"] | {"name": "Example practice"})} | replace,
        {"name": "already-replaced", "old": changed(label="An older copy"), "new": base,
         "python": "unchanged", "sql": "unchanged"},
        {"name": "old-differs", "old": changed(label="An older copy"), "new": changed(label="Example practice, moved"),
         "python": "installation changed", "sql": "installation changed"},
        {"name": "installation-id-changed", "old": base, "new": changed(installation_id=OTHER_ID),
         "python": "installation identity cannot be replaced", "sql": "installation identity cannot be replaced"},
        {"name": "origin-changed", "old": base, "new": changed(origin="https://moved.example.test"),
         "python": "installation identity cannot be replaced", "sql": "installation identity cannot be replaced"},
        {"name": "environment-changed", "old": base, "new": changed(environment="development"),
         "python": "installation identity cannot be replaced", "sql": "installation identity cannot be replaced"},
        {"name": "version-2", "old": base, "new": changed(version=2),
         "python": "invalid installation settings", "sql": "invalid installation settings"},
        {"name": "unknown-member", "old": base, "new": changed(theme="dark"),
         "python": "invalid installation settings", "sql": "invalid installation settings"},
        {"name": "bad-public-contact", "old": base, "new": changed(public_contacts=[{"label": "Desk", "phone": "12345"}]),
         "python": "invalid installation settings", "sql": "invalid public contacts",
         "note": "the database names which member"},
        {"name": "bad-schedule-management", "old": base, "new": changed(schedule_management=["owner"]),
         "python": "invalid installation settings", "sql": "invalid schedule management",
         "note": "the database names which member"},
    ]


def build():
    value = {
        "contract": 1,
        "how_to_run": "Booking closed and `stored` stored. Python: settings_legacy.installation_replacement(stored, old, "
                      "new). SQL: operator_replace_installation(old, new) as the maintenance login; `replace` and "
                      "`unchanged` are the answer's `replaced` true and false, a refusal is the error's message.",
        "stored": stored(),
        "cases": cases(),
    }
    return (json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def main():
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_bytes(build())


if __name__ == "__main__":
    main()
