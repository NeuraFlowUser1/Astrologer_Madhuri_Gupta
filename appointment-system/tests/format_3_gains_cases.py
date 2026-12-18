"""Builds the shared vectors of chunk 02's format 3 gains G1, G3 and G7 (contract docs/format-3-gains.md section 15).

`python -m tests.format_3_gains_cases` (from the release folder, with PYTHONPATH=.:engine) rewrites `meetings.json`,
`direct-per-phone.json` and `calendar-resource.json` in `tests/fixtures/format-3-gains/` (other lanes add their own
files there). Each Python test and its SQL twin read the same file; `test_format_3_gains` proves the files still
match this builder. Invented data only.
"""
import json
from copy import deepcopy
from pathlib import Path

from .settings_v3_cases import base, service

FOLDER = Path(__file__).parent / "fixtures" / "format-3-gains"
PLACE = {"name": "Example rooms", "address": "1 Example road, Example town", "maps_url": "https://maps.example.test/rooms"}
ROOM = {"name": "Second room", "address": "2 Example road, Example town", "maps_url": "https://maps.example.test/second"}


def _document(*, services=None, **changes):
    document = base() | changes
    if services is not None:
        document["services"] = services
    return document


def _service(**changes):
    return service(**changes)


def _doc(name, document, valid, field=None, note=None):
    return {"name": name, "document": document, "valid": valid, "field": field, "note": note}


def documents():
    """Settings documents (gains section 2): `valid` is both layers' answer, `field` the one Python names."""
    meet_phone = _service(meetings=["google_meet", "phone"])
    every = _service(meetings=["phone", "google_meet", "in_person"], location=deepcopy(PLACE))
    no_phone = dict(required_contacts=[], booking_verification={"email": False, "sms": False})
    return [
        _doc("without-new-members", _document(), True, note="today's document, unchanged"),
        _doc("meetings-one-kind", _document(services=[_service(meetings=["google_meet"])]), True),
        _doc("meetings-two-kinds", _document(services=[meet_phone]), True),
        _doc("meetings-every-kind-own-place", _document(services=[every]), True),
        _doc("meetings-phone-only", _document(services=[_service(meetings=["phone"])]), True),
        _doc("visit-with-website-place", _document(location=deepcopy(PLACE), services=[_service(meetings=["in_person"])]), True,
             note="the website's meeting stays google_meet; its place serves the service's visits [CR-S12]"),
        _doc("visit-with-own-place", _document(services=[_service(meetings=["in_person", "google_meet"], location=deepcopy(ROOM))]),
             True),
        _doc("website-visits-service-own-place",
             _document(meeting="in_person", location=deepcopy(PLACE), services=[_service(location=deepcopy(ROOM))]), True,
             note="a service without meetings offers the website's in_person and may name its own place"),
        _doc("second-service-without-meetings", _document(services=[meet_phone, _service(identifier="asha-second")]), True),
        _doc("meetings-empty", _document(services=[_service(meetings=[])]), False, "meetings"),
        _doc("meetings-four", _document(services=[_service(meetings=["phone", "google_meet", "in_person", "phone"])]),
             False, "meetings"),
        _doc("meetings-repeated", _document(services=[_service(meetings=["phone", "phone"])]), False, "meetings"),
        _doc("meetings-internal", _document(services=[_service(meetings=["internal"])]), False, "meetings",
             note="internal is the website's value only"),
        _doc("meetings-unknown-kind", _document(services=[_service(meetings=["video"])]), False, "meetings"),
        _doc("meetings-not-a-list", _document(services=[_service(meetings="phone")]), False, "meetings"),
        _doc("meetings-number", _document(services=[_service(meetings=[1])]), False, "meetings"),
        _doc("meetings-null", _document(services=[_service(meetings=None)]), False, "meetings"),
        _doc("meetings-upper-case", _document(services=[_service(meetings=["Phone"])]), False, "meetings"),
        _doc("visit-without-place", _document(services=[_service(meetings=["in_person"])]), False, "location"),
        _doc("place-without-visit", _document(services=[_service(meetings=["phone"], location=deepcopy(PLACE))]), False,
             "location"),
        _doc("place-without-meetings-on-meet-website", _document(services=[_service(location=deepcopy(PLACE))]), False,
             "location"),
        _doc("website-place-without-visit", _document(location=deepcopy(PLACE), services=[meet_phone]), False, "location"),
        _doc("website-visits-without-place", _document(meeting="in_person"), False, "settings",
             note="today's rule: the website's in_person needs its place"),
        _doc("place-null", _document(services=[_service(meetings=["in_person"], location=None)]), False, "settings"),
        _doc("place-missing-map", _document(services=[_service(meetings=["in_person"],
                                                                location={"name": "Example rooms", "address": "1 Example road"})]),
             False, "settings"),
        _doc("place-http-map", _document(services=[_service(meetings=["in_person"],
                                                             location=PLACE | {"maps_url": "http://maps.example.test/rooms"})]),
             False, "location"),
        _doc("place-name-too-long", _document(services=[_service(meetings=["in_person"], location=PLACE | {"name": "n" * 151})]),
             False, "location"),
        _doc("place-map-with-a-space", _document(services=[_service(meetings=["in_person"],
                                                                    location=PLACE | {"maps_url": "https://maps.example.test/a b"})]),
             False, "location", note="the database's own map-link rule (map_address_valid)"),
        _doc("place-address-spaces", _document(services=[_service(meetings=["in_person"], location=PLACE | {"address": " 1 road"})]),
             False, "location"),
        _doc("place-extra-key", _document(services=[_service(meetings=["in_person"], location=PLACE | {"floor": "2"})]),
             False, "settings"),
        _doc("phone-without-mobile", _document(services=[_service(meetings=["phone"])], **no_phone), False, "required_contacts",
             note="the provider calls the visitor's mobile"),
        _doc("phone-second-service-without-mobile",
             _document(services=[_service(), _service(identifier="asha-call", meetings=["google_meet", "phone"])], **no_phone),
             False, "required_contacts"),
        _doc("meet-without-mobile-allowed", _document(services=[_service(meetings=["google_meet", "in_person"],
                                                                          location=deepcopy(PLACE))], **no_phone), True),
        _doc("catalogue-present", _document(site_catalogue=[]), False, "site_catalogue",
             note="an empty list is refused (G9, 067): leave the member out for none"),
        _doc("reviews-present", _document(reviews=[]), False, "reviews"),
    ]


def checkouts():
    """The checkout's chosen kind (gains section 2): the service's kinds, which kinds are bookable now (her calendar),
    the body's `meeting` (absent when the key is missing) and the answer. `model` is Python's request model answer."""
    return [
        {"name": "one-kind-no-choice", "meetings": None, "calendar": True, "body": {}, "code": "reserved",
         "chosen": "google_meet", "model": "accepted"},
        {"name": "one-kind-named", "meetings": None, "calendar": True, "body": {"meeting": "google_meet"},
         "code": "invalid_request", "model": "accepted"},
        {"name": "own-single-kind-named", "meetings": ["phone"], "calendar": False, "body": {"meeting": "phone"},
         "code": "invalid_request", "model": "accepted"},
        {"name": "own-single-kind", "meetings": ["phone"], "calendar": False, "body": {}, "code": "reserved",
         "chosen": "phone", "model": "accepted"},
        {"name": "several-kinds-none-chosen", "meetings": ["google_meet", "phone"], "calendar": True, "body": {},
         "code": "meeting_required", "model": "accepted"},
        {"name": "several-kinds-meet", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": "google_meet"},
         "code": "reserved", "chosen": "google_meet", "model": "accepted"},
        {"name": "several-kinds-phone", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": "phone"},
         "code": "reserved", "chosen": "phone", "model": "accepted"},
        {"name": "several-kinds-visit", "meetings": ["in_person", "phone"], "calendar": False, "body": {"meeting": "in_person"},
         "code": "reserved", "chosen": "in_person", "model": "accepted"},
        {"name": "kind-not-offered", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": "in_person"},
         "code": "invalid_request", "model": "accepted"},
        {"name": "meet-not-ready", "meetings": ["google_meet", "phone"], "calendar": False, "body": {"meeting": "google_meet"},
         "code": "meeting_unavailable", "model": "accepted"},
        {"name": "phone-while-meet-not-ready", "meetings": ["google_meet", "phone"], "calendar": False, "body": {"meeting": "phone"},
         "code": "reserved", "chosen": "phone", "model": "accepted"},
        {"name": "internal-named", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": "internal"},
         "code": "invalid_request", "model": "refused"},
        {"name": "unknown-kind", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": "video"},
         "code": "invalid_request", "model": "refused"},
        {"name": "kind-not-text", "meetings": ["google_meet", "phone"], "calendar": True, "body": {"meeting": 1},
         "code": "invalid_request", "model": "refused"},
    ]


def pack_words():
    """The pack lines of the kinds the services list (formats.<language>.forms.meetingMeet|Phone|Visit): the first
    line missing, kinds in the order google_meet, phone, in_person and languages in the pack's order, or null."""
    full = {"meetingMeet": "On Google Meet", "meetingPhone": "{astroShort} calls you on {mobile}",
            "meetingVisit": "At {venue}, {address}"}
    return [
        {"name": "no-meetings-member", "meetings": [None], "languages": ["hi", "en"], "forms": {"hi": {}, "en": {}},
         "missing": None, "note": "a document without `meetings` needs no new line"},
        {"name": "every-line", "meetings": [["google_meet", "phone", "in_person"]], "languages": ["hi", "en"],
         "forms": {"hi": full, "en": full}, "missing": None},
        {"name": "phone-missing-in-hindi", "meetings": [["google_meet", "phone"]], "languages": ["hi", "en"],
         "forms": {"hi": {"meetingMeet": "x"}, "en": full}, "missing": "formats.hi.forms.meetingPhone"},
        {"name": "first-kind-first", "meetings": [["in_person"], ["phone"]], "languages": ["en"],
         "forms": {"en": {}}, "missing": "formats.en.forms.meetingPhone"},
        {"name": "language-order", "meetings": [["in_person"]], "languages": ["en", "hi"],
         "forms": {"hi": {}, "en": {}}, "missing": "formats.en.forms.meetingVisit"},
        {"name": "empty-line", "meetings": [["google_meet"]], "languages": ["en"],
         "forms": {"en": {"meetingMeet": ""}}, "missing": "formats.en.forms.meetingMeet"},
        {"name": "disabled-service-counts", "meetings": [None, ["phone"]], "enabled": [True, False], "languages": ["en"],
         "forms": {"en": {}}, "missing": "formats.en.forms.meetingPhone"},
    ]


def meetings():
    return {"contract": "docs/format-3-gains.md section 2 (G1), section 15",
            "documents": documents(), "checkouts": checkouts(), "pack_words": pack_words()}


def direct_per_phone():
    """G3 removed (chunk 04 A2, RD-89 from the owner's RD-80): no limit on bookings paid at the visit per number, so the
    member itself is unknown and every document carrying it is refused by both layers, whatever its value (before
    076 a value of 1-10 was accepted and set the limit). Python names the unknown member as `settings`."""
    values = [("one", 1), ("two", 2), ("three", 3), ("ten", 10), ("zero", 0), ("eleven", 11), ("text", "2"),
              ("fraction", 2.5), ("boolean", True), ("null", None), ("negative", -1)]
    documents = []
    for name, value in values:
        document = base()
        document["direct_per_phone"] = value
        documents.append({"name": name, "document": document, "valid": False, "field": "settings"})
    return {"contract": "docs/format-3-gains.md section 5 (G3, removed by chunk 04: RD-89), section 15",
            "documents": documents}


def calendar_resource():
    """G7 (gains section 8): provider -> resource, and resource -> provider with and without `default` saved."""
    return {"contract": "docs/format-3-gains.md section 8 (G7), section 15",
            "provider_to_resource": [{"provider": "asha", "resource": "calendar_asha"},
                                     {"provider": "default", "resource": "calendar"},
                                     {"provider": "a-1", "resource": "calendar_a-1"}],
            "resource_to_provider": [
                {"resource": "calendar_asha", "default_saved": False, "provider": "asha"},
                {"resource": "calendar_asha", "default_saved": True, "provider": "asha"},
                {"resource": "calendar", "default_saved": True, "provider": "default"},
                {"resource": "calendar", "default_saved": False, "provider": None},
                {"resource": "client_sheet", "default_saved": True, "provider": None},
                {"resource": "agency_sheet", "default_saved": True, "provider": None},
                {"resource": "calendar_", "default_saved": True, "provider": None},
                {"resource": "calendar_Asha", "default_saved": True, "provider": None},
                {"resource": "calendars", "default_saved": True, "provider": None}]}


FILES = {"meetings.json": meetings, "direct-per-phone.json": direct_per_phone, "calendar-resource.json": calendar_resource}


def rendered(build):
    return json.dumps(build(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, build in FILES.items():
        (FOLDER / name).write_text(rendered(build), encoding="utf-8")


if __name__ == "__main__":
    main()
