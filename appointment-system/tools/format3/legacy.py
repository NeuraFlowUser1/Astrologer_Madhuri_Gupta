"""The version 1 and 2 settings documents' reader, for the move from 1.x only (chunk 03, decision J10).

2.0's engine serves format 3 alone (`appointment_system.settings.BusinessSettings.parse` refuses a version 1 or 2
document, as the database does from 072); the converter (`convert._saved`) still reads the 1.x website's saved
document once, at the move, with exactly the rules the 1.x engines saved it under. Moved here unchanged from the
engine's parser (its version 1 and 2 branches, `_parse_resources`, `_location`, `_minute`, `BUSINESS_FIELDS`); the
rules both formats share stay in the engine and are used from there.
"""

import re

from appointment_system.errors import invalid
from appointment_system.serialization import canonical, decode, integer, object_fields, text
from appointment_system.settings import (_appointment_changes, _email_budget, _place, _presentation, _service_terms,
                                         _timing, _unique_list, _verification, identifier)

BUSINESS_FIELDS = {"version", "timezone", "services", "weekly_windows",
                   "slot_step_minutes", "notice_minutes", "horizon_days",
                   "buffer_before_minutes", "buffer_after_minutes",
                   "booking_verification", "required_contacts", "meeting",
                   "email_budget"}


def _minute(value, *, end=False):
    if type(value) is not str or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise invalid("weekly_windows")
    hour, minute = map(int, value.split(":"))
    if not (0 <= hour <= 23 and 0 <= minute <= 59 or end and hour == 24 and minute == 0):
        raise invalid("weekly_windows")
    return hour * 60 + minute


def _location(value):
    if value["meeting"] == "in_person":
        _place(value["location"])
    elif value["location"] is not None:
        raise invalid("location")


def _version_1_verification(value):
    _verification(value)
    # Versions 1 and 2 never check the visitor's phone with a code (format 3's switch, R17).
    if value["booking_verification"]["sms"]:
        raise invalid("booking_verification")


def parse(document):
    """A version 1 or 2 document, checked as the 1.x engines checked it; answers its canonical form (a dict).
    Raises `Rejected` (a ValueError) for anything else, a format 3 document included."""
    value = decode(canonical(document))
    if type(value) is not dict:
        raise invalid("version")
    version = integer(value.get("version"), 1, 2, field="version")
    if version == 2:
        object_fields(value, (BUSINESS_FIELDS - {"weekly_windows"}) | {"resources", "payment_methods", "location", "display_duration"}, {"appointment_changes"})
        _appointment_changes(value)
        return _parse_resources(value)
    object_fields(value, BUSINESS_FIELDS)
    _timing(value)
    _version_1_verification(value)
    if value["meeting"] not in ("internal", "google_meet"):
        raise invalid("meeting")
    services = value["services"]
    if type(services) is not list or not 1 <= len(services) <= 100:
        raise invalid("services")
    ids = set()
    for service in services:
        object_fields(service, {"id", "name", "enabled", "duration_minutes", "pricing", "required_preparation"})
        identifier(service["id"], "service_id")
        if service["id"] in ids:
            raise invalid("services")
        ids.add(service["id"])
        text(service["name"], 1, 150)
        _service_terms(service)
    windows = value["weekly_windows"]
    if type(windows) is not list or not 1 <= len(windows) <= 28:
        raise invalid("weekly_windows")
    prior = {}
    for window in windows:
        object_fields(window, {"weekday", "start", "end"})
        day = integer(window["weekday"], 0, 6, field="weekly_windows")
        start, end = _minute(window["start"]), _minute(window["end"], end=True)
        if start >= end or any(start < old_end and end > old_start for old_start, old_end in prior.get(day, [])):
            raise invalid("weekly_windows")
        prior.setdefault(day, []).append((start, end))
    windows.sort(key=lambda w: (w["weekday"], w["start"]))
    _email_budget(value["email_budget"])
    return decode(canonical(value))


def _parse_resources(value):
    resources = value["resources"]
    if type(resources) is not list or not 1 <= len(resources) <= 100:
        raise invalid("resources")
    _unique_list(value["payment_methods"], 2, {"online", "at_clinic"}, "payment_methods")
    if not value["payment_methods"]:
        raise invalid("payment_methods")
    _presentation(value)
    if "at_clinic" in value["payment_methods"] and value["meeting"] != "in_person":
        raise invalid("payment_methods")
    _location(value)
    ids = set()
    for resource in resources:
        object_fields(resource, {"id", "name", "weekly_windows"})
        identifier(resource["id"], "resource_id")
        if resource["id"] in ids or resource["id"] == "default":
            raise invalid("resources")
        ids.add(resource["id"])
        text(resource["name"], 1, 150, field="resources")
        windows = resource["weekly_windows"]
        if type(windows) is not list or not 1 <= len(windows) <= 28:
            raise invalid("weekly_windows")
        prior = {}
        for window in windows:
            object_fields(window, {"weekday", "start", "end", "start_grace_minutes", "extra_starts"})
            day = integer(window["weekday"], 0, 6, field="weekly_windows")
            start, end = _minute(window["start"]), _minute(window["end"], end=True)
            grace = integer(window["start_grace_minutes"], 0, 120, field="weekly_windows")
            if start >= end or end + grace >= 1440:
                raise invalid("weekly_windows")
            _unique_list(window["extra_starts"], 24, field="weekly_windows")
            for extra in window["extra_starts"]:
                if not start <= _minute(extra) <= end + grace:
                    raise invalid("weekly_windows")
            if any(start <= old_end and end + grace >= old_start for old_start, old_end in prior.get(day, [])):
                raise invalid("weekly_windows")
            prior.setdefault(day, []).append((start, end + grace))
        windows.sort(key=lambda w: (w["weekday"], w["start"]))
    services = value["services"]
    if type(services) is not list:
        raise invalid("services")
    projected = decode(canonical(value))
    for service in projected["services"]:
        if type(service) is not dict or service.get("resource_id") not in ids:
            raise invalid("resource_id")
        del service["resource_id"]
    # Reuse the established strict v1 checks for unchanged settings and services.
    for key in ("resources", "payment_methods", "location", "display_duration"):
        del projected[key]
    projected.pop("appointment_changes", None)
    projected.update(version=1, meeting="internal", weekly_windows=[{"weekday": 0, "start": "00:00", "end": "24:00"}])
    parse(projected)
    return decode(canonical(value))
