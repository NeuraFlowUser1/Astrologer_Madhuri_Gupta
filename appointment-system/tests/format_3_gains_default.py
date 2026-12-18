"""Builds the shared vectors of the legacy provider id `default` (G2); invented data only.

`python -m tests.format_3_gains_default` (from the release folder, with PYTHONPATH=.:engine) rewrites
`tests/fixtures/format-3-gains/default.json`. Each case pairs a saved document (or none) with a new format 3
document. Python answers `settings_legacy.default_allowed(saved, new)` and then
`BusinessSettings.parse(new, allow_default=that)`; SQL answers `validate_business(new)` with `saved` as the saved
document (`settings_provider_valid` reads it through `settings_default_allowed`). `allowed`, `python` and `sql` are each
side's expected answer; the two layers never differ here. test_settings_legacy.py proves the file still matches this
builder.
"""
import json
from copy import deepcopy
from pathlib import Path

from .fixtures import business
from .settings_v3_cases import base, provider

FILE = Path(__file__).parent / "fixtures" / "format-3-gains" / "default.json"


def renamed(document, old, new):
    """The document with provider `old` named `new` everywhere it is named (its services and offers' teachers)."""
    result = deepcopy(document)
    for item in result["providers"]:
        if item["id"] == old:
            item["id"] = new
    for service in result["services"]:
        if service["provider_id"] == old:
            service["provider_id"] = new
    for offer in result["offers"]:
        for teacher in offer["teachers"]:
            if teacher["provider_id"] == old:
                teacher["provider_id"] = new
    return result


def version_2():
    """A version 2 document: resources, never a provider `default` (settings.py's resources check)."""
    spec = business()
    spec.update(version=2, meeting="in_person", payment_methods=["online"], display_duration=False,
                location={"name": "Example Clinic", "address": "Example address",
                          "maps_url": "https://maps.example.test/clinic"})
    windows = spec.pop("weekly_windows")
    spec["resources"] = [{"id": "first", "name": "First room",
                          "weekly_windows": [dict(window, start_grace_minutes=0, extra_starts=[]) for window in windows]}]
    spec["services"] = [dict(service, resource_id="first") for service in spec["services"]]
    return spec


def documents():
    """The new format 3 documents: without `default`, with only `default` (a converted one-provider website), and
    with `default` beside a second provider (a converted website that has added one)."""
    only = renamed(base(), "asha", "default")
    beside = deepcopy(only)
    beside["providers"].append(provider("bina", status="draft", shown=False))
    return {"without-default": base(), "only-default": only, "default-and-another": beside}


def saved_documents():
    """What may be saved before the save: nothing, a version 1 or 2 document, a format 3 document with or without
    `default`, and shapes a damaged saved document could have (a version that is not a whole number, providers that
    are not a list)."""
    one = business()
    only = documents()["only-default"]
    return {"none": None, "version-1": one, "version-1-as-decimal": dict(one, version=1.0),
            "version-1-as-text": dict(one, version="1"), "version-2": version_2(), "format-3-without-default": base(),
            "format-3-with-default": only, "format-3-providers-not-a-list": dict(only, providers={"id": "default"})}


ALLOWED = {"version-1", "format-3-with-default"}


def cases():
    news = documents()
    result = []
    for saved in saved_documents():
        for new in news:
            allowed = saved in ALLOWED
            accepted = new == "without-default" or allowed
            result.append({"saved": saved, "new": new, "allowed": allowed,
                           "python": "accept" if accepted else "refuse", "sql": "accept" if accepted else "refuse"})
    return result


def build():
    value = {
        "contract": 1,
        "how_to_run": "Python: allowed = settings_legacy.default_allowed(saved, new), then "
                      "BusinessSettings.parse(new, allow_default=allowed). SQL: with `saved` as the saved document "
                      "(`none`: no saved document), validate_business(new). Each side must give the answer named.",
        "rule": "A document may list the provider `default` only when the saved document is version 1 or a format 3 "
                "document that already lists it (format-3-gains.md section 4).",
        "saved": saved_documents(),
        "new": documents(),
        "cases": cases(),
    }
    return (json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def main():
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_bytes(build())


if __name__ == "__main__":
    main()
