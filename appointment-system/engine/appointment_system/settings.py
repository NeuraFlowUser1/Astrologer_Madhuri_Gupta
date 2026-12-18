"""Strict public installation facts and basic, immutable business settings."""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import site_catalogue
from .errors import Rejected, invalid
from .serialization import canonical, decode, integer, object_fields, record_id, text

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
DNS = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?\Z")
# A host's last label that browsers read as a number (the WHATWG URL standard's "ends in a number").
NUMERIC_LABEL = re.compile(r"(?:[0-9]+|0x[0-9a-f]*)\Z")
EMAIL = re.compile(r"[^\s@<>\x00-\x1f\x7f]+@[^\s@<>\x00-\x1f\x7f]+\.[^\s@<>\x00-\x1f\x7f]+\Z")
CONTACT_FIELDS = {"email", "phone"}
PREPARATION_FIELDS = {"birth_date", "birth_time", "birth_place", "notes"}
# Format 3 (session 3.4, plan 4.16): a pair service (Kundli Matching) also asks for a second person.
FORMAT_3_PREPARATION_FIELDS = PREPARATION_FIELDS | {"second_person"}
PROJECT_FIELDS = {"version", "installation_id", "project_id", "label", "environment",
                  "origin", "aliases", "database_targets", "owners", "sender",
                  "providers", "worker", "surfaces"}
FORMAT_3_FIELDS = {"version", "timezone", "languages", "provider_word", "offer_word",
                   "slot_step_minutes", "notice_minutes", "horizon_days",
                   "buffer_before_minutes", "buffer_after_minutes", "meeting", "location",
                   "display_duration", "booking_verification", "required_contacts",
                   "email_budget", "site", "messages", "providers", "services", "offers"}
# Chunk 04 (RD-95): Hinglish is its own language, `hi-Latn` (Hindi in Latin letters; BCP 47). SQL
# settings_languages_valid (076).
LANGUAGES = {"hi", "en", "hi-Latn"}
SITE_SWITCHES = {"online_payment", "offers", "enquiry", "booking_for_someone_else", "birth_details"}
MESSAGE_CHANNELS = {"whatsapp", "sms", "email"}
MESSAGE_KINDS = {"booking_confirmation", "booking_new", "booking_changed", "enquiry_new",
                 "enquiry_received"}
# Chunk 04 (B5, RD-91): the day-before reminder's row, optional (absent: no reminder). SQL validate_business_v3 (076).
OPTIONAL_MESSAGE_KINDS = {"booking_reminder"}
# The messages object (S4; session 3.4, plan 4.8): whether the technical team gets an email copy of her
# notices, the daily WhatsApp-and-SMS limit and the website's daily code limit. SQL validate_business_v3 (054).
MESSAGE_FIELDS = {"channels", "grid", "team_copy", "daily_limit", "code_daily_limit"}
MESSAGE_LIMITS = (("daily_limit", 1, 5000), ("code_daily_limit", 1, 5000))
# Chunk 04 (B5): how many hours before its start the reminder goes, 2-72 (absent: 24).
REMINDER_HOURS = ("reminder_hours_before", 2, 72)
SELF_SERVICE_SWITCHES = {"hours_and_leave", "contact_lines", "see_enquiries"}
PROVIDER_FIELDS = {"id", "status", "shown", "names", "booking", "payment", "cancellation",
                   "self_service", "message_language", "seller"}
# Her seller details (S5; session 3.4, plan 4.16, C14), frozen into each booking at checkout. One rule on
# both sides: SQL seller_valid (052). Her email is lower-case ASCII so neither side's case tables decide it.
SELLER_FIELDS = {"legal_name", "address", "phone", "email", "gstin", "receipt_prefix"}
PHONE = re.compile(r"\+[1-9][0-9]{6,14}\Z")
SELLER_EMAIL_CHARACTERS = re.compile(r"[!-~]+\Z")
SELLER_EMAIL_REFUSED = re.compile(r"[A-Z<>]")
SELLER_EMAIL = re.compile(r"[^@]+@[^@]+\.[^@]+\Z")
GSTIN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\Z")
RECEIPT_PREFIX = re.compile(r"[A-Z]{1,4}\Z")
# Her own notice, window and gap (D-100, D-103), each inside the website's own bounds (S1). The gap
# before a booking stays one value for the whole website. Must agree with SQL provider_timing_valid.
PROVIDER_TIMING = (("notice_minutes", 0, 10080), ("horizon_days", 1, 365),
                   ("buffer_after_minutes", 0, 120))
SERVICE_FIELDS = {"id", "provider_id", "enabled", "names", "duration_minutes", "pricing",
                  "required_preparation"}
# Chunk 02 (gains section 2, G1): a service may offer its own meeting kinds, in its order, and its own place.
MEETING_KINDS = ("google_meet", "phone", "in_person")
# Format 3's optional top-level members: G9's switches and reviews, judged by site_catalogue.validate_members (lane G3;
# SQL hook settings_catalogue_valid, 065/067); chunk 04's "My booking" rule (B3) and age question (B4). G3's
# `direct_per_phone` is gone (RD-89): a document carrying it is refused as an unknown member (SQL 076).
FORMAT_3_OPTIONAL = {"appointment_changes", "site_catalogue", "reviews", "lookup", "ages"}
LOOKUPS = ("name_phone", "code")
# B4: the youngest age booked without a guardian, 12-21.
ADULT_FROM = (12, 21)
# A person's payment (RD-88, RD-90): `direct` (absent: not online) and `account` (absent: own) are optional.
PAYMENT_ACCOUNTS = ("own", "website")
OFFER_FIELDS = {"id", "enabled", "names", "teachers"}
# The database's own rule for a map link, so neither side lets through what the other refuses.
MAP_ADDRESS = re.compile(r"https://[A-Za-z0-9][A-Za-z0-9.-]*(?::443)?(?:[/?#]\S*)?\Z")
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# S5, one rule on both sides: migration 041's direct_note_pattern() builds this same text, and the
# SQL fixtures compare the two. A digit is any Unicode decimal digit. Only a letter of the two
# languages a note can be in ends a run, so a dot, a bracket or a no-break space cannot hide a phone
# number. Written out, because a locale or either side's Unicode tables must not decide it.
DIGIT_ZEROS = (0x30, 0x660, 0x6f0, 0x7c0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6,
               0xd66, 0xde6, 0xe50, 0xed0, 0xf20, 0x1040, 0x1090, 0x17e0, 0x1810, 0x1946, 0x19d0,
               0x1a80, 0x1a90, 0x1b50, 0x1bb0, 0x1c40, 0x1c50, 0xa620, 0xa8d0, 0xa900, 0xa9d0,
               0xa9f0, 0xaa50, 0xabf0, 0xff10, 0x104a0, 0x10d30, 0x11066, 0x110f0, 0x11136,
               0x111d0, 0x112f0, 0x11450, 0x114d0, 0x11650, 0x116c0, 0x11730, 0x118e0, 0x11950,
               0x11c50, 0x11d50, 0x11da0, 0x11f50, 0x16a60, 0x16ac0, 0x16b50, 0x1d7ce, 0x1d7d8,
               0x1d7e2, 0x1d7ec, 0x1d7f6, 0x1e140, 0x1e2f0, 0x1e4f0, 0x1e950, 0x1fbf0)
NOTE_DIGIT = "".join(f"\\U{zero:08X}-\\U{zero + 9:08X}" for zero in DIGIT_ZEROS)
NOTE_LETTER = r"A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u0900-\u0963\u0971-\u097F"
DIRECT_NOTE_RULE = (r"[@\uFE6B\uFF20]|[Hh][Tt][Tt][Pp]|[Ww][Ww][Ww]\.|"
                    f"[{NOTE_DIGIT}](?:[^{NOTE_LETTER}{NOTE_DIGIT}]*[{NOTE_DIGIT}]){{6,}}")
FORBIDDEN_IN_DIRECT_NOTE = re.compile(DIRECT_NOTE_RULE)


def identifier(value, field="id"):
    if type(value) is not str or not IDENTIFIER.fullmatch(value):
        raise invalid(field)
    return value


def email(value, field="email"):
    text(value, 3, 254, field=field)
    if not EMAIL.fullmatch(value):
        raise invalid(field)
    return value.lower()


def boolean(value, field="settings"):
    if type(value) is not bool:
        raise invalid(field)
    return value


def origin(value, environment):
    text(value, 8, 512, field="origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise invalid("origin") from None
    host = parsed.hostname
    if (not host or not DNS.fullmatch(host) or host != host.lower()
            or parsed.username or parsed.password or parsed.path
            or parsed.query or parsed.fragment or parsed.netloc != parsed.netloc.lower()):
        raise invalid("origin")
    if environment == "production":
        # A dotted name whose last label is not a number as browsers read one (all digits, or `0x` and hex digits):
        # never an IP address or a single label (security review 04 N6; the database's twin is 084's
        # `address_origin_valid`).
        if (parsed.scheme != "https" or port is not None or host == "localhost"
                or "." not in host or NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[1])):
            raise invalid("origin")
    elif (parsed.scheme != "https" and not (
            parsed.scheme == "http" and host in ("localhost", "127.0.0.1"))):
        raise invalid("origin")
    return value


def _unique_list(value, maximum, allowed=None, field="settings"):
    if (type(value) is not list or len(value) > maximum
            or any(type(item) is not str for item in value)
            or len(set(value)) != len(value)
            or allowed is not None and set(value) - allowed):
        raise invalid(field)
    return value


def _time_zone(value):
    text(value, 1, 100)
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise invalid("timezone") from None


def _timing(value):
    _time_zone(value["timezone"])
    for name, lo, hi in (("slot_step_minutes", 5, 120), ("notice_minutes", 0, 10080),
                         ("horizon_days", 1, 365), ("buffer_before_minutes", 0, 120),
                         ("buffer_after_minutes", 0, 120)):
        integer(value[name], lo, hi, field=name)
    if value["slot_step_minutes"] % 5:
        raise invalid("slot_step_minutes")


def _verification(value):
    verification = object_fields(value["booking_verification"], {"email", "sms"})
    for item in verification.values():
        boolean(item, "booking_verification")
    # `sms` is the owner's switch "Check the visitor's phone with a code" (R17; session 3.4, plan 4.15 point 4);
    # versions 1 and 2 keep it off (`tools/format3/legacy.py`).
    _unique_list(value["required_contacts"], 2, CONTACT_FIELDS, "required_contacts")
    if ("email" in value["required_contacts"]) != verification["email"]:
        raise invalid("required_contacts")


def _service_terms(service, preparation=PREPARATION_FIELDS):
    boolean(service["enabled"])
    integer(service["duration_minutes"], 5, 480, field="duration_minutes")
    if service["duration_minutes"] % 5:
        raise invalid("duration_minutes")
    _unique_list(service["required_preparation"], len(preparation), preparation, "required_preparation")
    pricing = object_fields(service["pricing"], {"kind", "amount_paise", "maximum_questions"})
    integer(pricing["amount_paise"], 1, 2147483647, field="amount_paise")
    integer(pricing["maximum_questions"], 1, 10, field="maximum_questions")
    if pricing["kind"] not in ("fixed", "per_question") or (
            pricing["kind"] == "fixed" and pricing["maximum_questions"] != 1):
        raise invalid("pricing")
    if pricing["amount_paise"] * pricing["maximum_questions"] > 2147483647:
        raise invalid("pricing")


def _email_budget(value):
    budget = object_fields(value, {"daily", "rolling", "verification_daily", "verification_rolling"})
    for name in budget:
        integer(budget[name], 0, 100000, field="email_budget")
    if (budget["verification_daily"] > budget["daily"] or
            budget["verification_rolling"] > budget["rolling"] or budget["rolling"] < budget["daily"] or
            budget["verification_daily"] > budget["verification_rolling"]):
        raise invalid("email_budget")


def _appointment_changes(value):
    if "appointment_changes" in value and value["appointment_changes"] not in ("legacy_notice", "staff_discretion"):
        raise invalid("appointment_changes")


def _presentation(value):
    boolean(value["display_duration"], "display_duration")
    if value["meeting"] not in ("internal", "google_meet", "in_person"):
        raise invalid("meeting")


def _place(location):
    """A place: its name, address and an https map link (one rule for the website's and a service's place)."""
    location = object_fields(location, {"name", "address", "maps_url"})
    text(location["name"], 1, 150, field="location")
    text(location["address"], 1, 500, field="location")
    text(location["maps_url"], 8, 2048, field="location")
    try:
        parsed = urlsplit(location["maps_url"])
        if (not location["maps_url"].startswith("https://") or parsed.scheme != "https" or not parsed.hostname or not DNS.fullmatch(parsed.hostname.lower())
                or parsed.username or parsed.password or parsed.port not in (None,443)):
            raise invalid("location")
    except ValueError:
        raise invalid("location") from None
    return location


def _offers_visits(value):
    """Whether any service's own `meetings` lists in_person (read before the services are judged, as SQL does)."""
    services = value["services"]
    return type(services) is list and any(
        type(service) is dict and type(service.get("meetings")) is list and "in_person" in service["meetings"]
        for service in services)


def _format_3_location(value):
    """The website's place (gains section 2, [CR-S12]): required while its meeting is in_person, allowed while any
    service's `meetings` lists in_person, refused otherwise. SQL validate_business_v3 (065)."""
    if value["meeting"] == "in_person" or (_offers_visits(value) and value["location"] is not None):
        _place(value["location"])
    elif value["location"] is not None:
        raise invalid("location")


def service_meetings(service, document):
    """The kinds a service offers, in its order (G1): its own `meetings`, else the website's `meeting`.
    SQL service_meetings (065)."""
    return list(service["meetings"]) if "meetings" in service else [document["meeting"]]


def _service_meetings(service, document):
    """G1's per-service rules, judged as SQL validate_business_v3 and settings_service_valid (065) judge them."""
    if "meetings" in service:
        kinds = service["meetings"]
        if (type(kinds) is not list or not 1 <= len(kinds) <= 3
                or any(type(kind) is not str or kind not in MEETING_KINDS for kind in kinds)
                or len(set(kinds)) != len(kinds)):
            raise invalid("meetings")
    if "location" in service:
        _place(service["location"])
        if not MAP_ADDRESS.fullmatch(service["location"]["maps_url"]):
            raise invalid("location")
    kinds = service_meetings(service, document)
    if ("location" in service and "in_person" not in kinds
            or "in_person" in kinds and "location" not in service and document["location"] is None):
        raise invalid("location")
    # The provider calls the visitor's mobile at the booked time, so the mobile must be asked.
    if "phone" in kinds and "phone" not in document["required_contacts"]:
        raise invalid("required_contacts")


def _lookup(value):
    """B3 (RD-92): how "My booking" finds a booking, by name and phone (absent) or by a one-time code. SQL
    validate_business_v3 (076)."""
    if "lookup" in value and value["lookup"] not in LOOKUPS:
        raise invalid("lookup")


def _ages(value):
    """B4: whether the patient's age is asked, and the youngest age booked without a guardian. SQL validate_business_v3
    (076)."""
    if "ages" in value:
        ages = object_fields(value["ages"], {"asked", "adult_from"}, field="ages")
        boolean(ages["asked"], "ages")
        integer(ages["adult_from"], *ADULT_FROM, field="ages")


def _map_address(value):
    if value["location"] is not None and not MAP_ADDRESS.fullmatch(value["location"]["maps_url"]):
        raise invalid("location")


def _no_control_characters(value):
    """Reaches every string, keys included, so a field without its own text check cannot carry one."""
    pending = [value]
    while pending:
        item = pending.pop()
        if type(item) is dict:
            # Chunk 03 (row T2-2): a key is a string too, and a body's unknown key reaches the database's own check.
            pending.extend(item)
            pending.extend(item.values())
        elif type(item) is list:
            pending.extend(item)
        elif type(item) is str and CONTROL_CHARACTER.search(item):
            raise invalid("control_characters")


def _sized_list(value, maximum, field, minimum=1):
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise invalid(field)
    return value


def _switches(value, names, field):
    for item in object_fields(value, names, field=field).values():
        boolean(item, field)


def _words(value, languages, maximum, field):
    for item in object_fields(value, languages, field=field).values():
        text(item, 1, maximum, field=field)


def _languages(value):
    languages = _unique_list(value["languages"], 3, LANGUAGES, "languages")
    if not languages:
        raise invalid("languages")
    _words(value["provider_word"], languages, 40, "provider_word")
    _words(value["offer_word"], languages, 40, "offer_word")
    return languages


def _messages(value):
    object_fields(value, MESSAGE_FIELDS, {REMINDER_HOURS[0]}, field="messages")
    _switches(value["channels"], MESSAGE_CHANNELS, "messages")
    grid = object_fields(value["grid"], MESSAGE_KINDS, OPTIONAL_MESSAGE_KINDS, field="messages")
    for kind in grid.values():
        _switches(kind, MESSAGE_CHANNELS, "messages")
    boolean(value["team_copy"], "messages")
    for name, lo, hi in MESSAGE_LIMITS:
        integer(value[name], lo, hi, field="messages")
    name, lo, hi = REMINDER_HOURS
    if name in value:
        integer(value[name], lo, hi, field="messages")


def _cancellation(value):
    object_fields(value, {"rule", "hours"}, field="cancellation")
    if value["rule"] == "talk":
        allowed = value["hours"] is None
    else:
        allowed = (value["rule"] in ("free_until", "one_change")
                   and type(value["hours"]) is int and value["hours"] in (12, 24, 48))
    if not allowed:
        raise invalid("cancellation")


def _provider_payment(value, languages):
    object_fields(value, {"online", "direct_note"}, {"direct", "account"}, field="payment")
    boolean(value["online"], "payment")
    # Chunk 04 (RD-88): the visitor may also pay at the visit; absent means "not online", today's meaning. Direct is the
    # fallback whenever online is not offered, so a person offering neither route is meaningless and refused.
    if "direct" in value:
        boolean(value["direct"], "payment")
        if not value["online"] and not value["direct"]:
            raise invalid("payment")
    # RD-90: her own payment account (absent) or the website's.
    if "account" in value and value["account"] not in PAYMENT_ACCOUNTS:
        raise invalid("payment")
    _words(value["direct_note"], languages, 80, "direct_note")
    # Its own field, so the owner hears exactly this rule (review P1-R4); other note faults are "direct_note".
    if any(FORBIDDEN_IN_DIRECT_NOTE.search(note) for note in value["direct_note"].values()):
        raise invalid("direct_note_content")


def seller_email(value):
    return (type(value) is str and 3 <= len(value) <= 254 and bool(SELLER_EMAIL_CHARACTERS.fullmatch(value))
            and not SELLER_EMAIL_REFUSED.search(value) and bool(SELLER_EMAIL.fullmatch(value)))


def seller_details(value, languages):
    """Her seller details (S5, plan 4.16): her legal name in every listed language (1-150 characters),
    her address in every listed language (1-300) or null, her phone, her email, a GSTIN only when she
    has one, and her receipt prefix (1-4 capital letters)."""
    object_fields(value, SELLER_FIELDS, field="seller")
    _words(value["legal_name"], languages, 150, "seller")
    if value["address"] is not None:
        _words(value["address"], languages, 300, "seller")
    if (type(value["phone"]) is not str or not PHONE.fullmatch(value["phone"])
            or not seller_email(value["email"])
            or value["gstin"] is not None and (type(value["gstin"]) is not str or not GSTIN.fullmatch(value["gstin"]))
            or type(value["receipt_prefix"]) is not str or not RECEIPT_PREFIX.fullmatch(value["receipt_prefix"])):
        raise invalid("seller")
    return value


def _provider_timing(provider):
    """Absent means all three are the website's; present, exactly the three keys, each null
    ("same as the website") or a whole number inside the website's own bounds."""
    if "timing" not in provider:
        return
    timing = object_fields(provider["timing"], {name for name, _, _ in PROVIDER_TIMING}, field="timing")
    for name, lo, hi in PROVIDER_TIMING:
        if timing[name] is not None:
            integer(timing[name], lo, hi, field="timing")


def _provider(provider, languages, allow_default=False):
    object_fields(provider, PROVIDER_FIELDS, {"timing"}, field="providers")
    _provider_timing(provider)
    # G2 (gains section 4): the legacy id `default` only when the caller says the document may keep it
    # (settings_legacy.default_allowed); the database's settings_provider_valid judges every save.
    if identifier(provider["id"], "provider_id") == "default" and not allow_default:
        raise invalid("provider_id")
    if provider["status"] not in ("draft", "active", "archived"):
        raise invalid("status")
    if boolean(provider["shown"], "shown") and provider["status"] != "active":
        raise invalid("shown")
    _words(provider["names"], languages, 80, "names")
    boolean(provider["booking"], "providers")
    _provider_payment(provider["payment"], languages)
    _cancellation(provider["cancellation"])
    _switches(provider["self_service"], SELF_SERVICE_SWITCHES, "self_service")
    # The language of the messages that reach her (session 3.4, plan 4.16): one of the document's.
    if type(provider["message_language"]) is not str or provider["message_language"] not in languages:
        raise invalid("message_language")
    seller_details(provider["seller"], languages)


def _providers(value, languages, allow_default=False):
    ids = set()
    sellers = {}
    for provider in _sized_list(value, 50, "providers"):
        _provider(provider, languages, allow_default)
        if provider["id"] in ids:
            raise invalid("providers")
        ids.add(provider["id"])
    # Chunk 04 (RD-90): receipt numbers run per receipt prefix, so two people share a prefix only as one seller (GST
    # numbering: one seller, one series). SQL validate_business_v3 (076).
    for provider in value:
        seller = provider["seller"]
        if sellers.setdefault(seller["receipt_prefix"], seller) != seller:
            raise invalid("receipt_prefix")
    if not any(item["status"] == "active" and item["shown"] for item in value):
        raise invalid("no_provider_shown")
    return ids


def _services(value, provider_ids, languages, document):
    ids = set()
    for service in _sized_list(value, 200, "services"):
        object_fields(service, SERVICE_FIELDS, {"meetings", "location"}, field="services")
        if identifier(service["id"], "service_id") in ids:
            raise invalid("services")
        ids.add(service["id"])
        if type(service["provider_id"]) is not str or service["provider_id"] not in provider_ids:
            raise invalid("provider_id")
        _words(service["names"], languages, 80, "names")
        _service_terms(service, FORMAT_3_PREPARATION_FIELDS)
        _service_meetings(service, document)


def _teachers(value, provider_ids):
    ids = set()
    for teacher in _sized_list(value, 5, "teachers"):
        object_fields(teacher, {"provider_id", "enabled"}, field="teachers")
        name = teacher["provider_id"]
        if type(name) is not str or name not in provider_ids or name in ids:
            raise invalid("teachers")
        ids.add(name)
        boolean(teacher["enabled"], "teachers")


def _offers(value, provider_ids, languages):
    ids = set()
    for offer in _sized_list(value, 50, "offers", minimum=0):
        object_fields(offer, OFFER_FIELDS, field="offers")
        if identifier(offer["id"], "offer_id") in ids:
            raise invalid("offers")
        ids.add(offer["id"])
        boolean(offer["enabled"], "offers")
        _words(offer["names"], languages, 80, "names")
        _teachers(offer["teachers"], provider_ids)


def settings_version_not_supported():
    """Python's matching refusal to SQL's `P0422 settings version not supported here`."""
    return Rejected("settings_version_not_supported",
                    "This settings version is not supported here.", 422)


def provider_profile(document):
    """What a body must be before it reaches the database, which judges her row (S10)."""
    value = decode(canonical(document))
    _no_control_characters(value)
    return value


@dataclass(frozen=True)
class Installation:
    """Private connections cannot override these independently declared targets."""

    encoded: bytes

    @classmethod
    def parse(cls, document):
        value = decode(canonical(document))
        object_fields(value, PROJECT_FIELDS, {"resource_notifications", "resource_calendars", "schedule_management", "public_contacts"})
        if "public_contacts" in value:
            contacts = value["public_contacts"]
            if type(contacts) is not list or not 1 <= len(contacts) <= 10:
                raise invalid("public_contacts")
            labels = set()
            for contact in contacts:
                object_fields(contact, {"label", "phone"}, field="public_contacts")
                text(contact["label"], 1, 100, field="public_contacts")
                if contact["label"] in labels or type(contact["phone"]) is not str or not re.fullmatch(r"\+[1-9][0-9]{6,14}", contact["phone"]):
                    raise invalid("public_contacts")
                labels.add(contact["label"])
        destinations = value.get("resource_notifications", {})
        if type(destinations) is not dict or len(destinations)>100:
            raise invalid("resource_notifications")
        for resource, destination in destinations.items():
            identifier(resource, "resource_id")
            if destination != email(destination, "resource_notifications"):
                raise invalid("resource_notifications")
        calendars = value.get("resource_calendars", {})
        if type(calendars) is not dict or len(calendars) > 100:
            raise invalid("resource_calendars")
        for resource, owner in calendars.items():
            # G1b/G7: the legacy provider `default` never has a private calendar entry (its calendar is the
            # website's own `calendar`); SQL resource_calendar_map_valid (065).
            if identifier(resource, "resource_id") == "default":
                raise invalid("resource_calendars")
            if owner != email(owner, "resource_calendars") or destinations.get(resource) != owner:
                raise invalid("resource_calendars")
        if len(set(calendars.values())) != len(calendars):
            raise invalid("resource_calendars")
        if "schedule_management" in value:
            _unique_list(value["schedule_management"], 2, {"client", "agency"}, "schedule_management")
            if not value["schedule_management"]:
                raise invalid("schedule_management")
        integer(value["version"], 1, 1)
        record_id(value["installation_id"], field="installation_id")
        identifier(value["project_id"], "project_id")
        if len(value["project_id"])>75:
            raise invalid("project_id")
        text(value["label"], 1, 150)
        if value["environment"] not in ("development", "test", "production"):
            raise invalid("environment")
        origin(value["origin"], value["environment"])
        _unique_list(value["aliases"], 20, field="aliases")
        for alias in value["aliases"]:
            origin(alias, value["environment"])
            if alias == value["origin"]:
                raise invalid("aliases")
        targets = value["database_targets"]
        purposes = {"web", "staff", "company", "worker", "maintenance", "backup", "migration", "journal", "public_read",
                    "provider"}
        object_fields(targets, (), purposes)
        if "web" not in targets:
            raise invalid("database_targets")
        for target in targets.values():
            object_fields(target, {"host", "database", "role", "port", "pooling"})
            if type(target["host"]) is not str or not DNS.fullmatch(target["host"]):
                raise invalid("database_targets")
            for field in ("database", "role"):
                if type(target[field]) is not str or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", target[field]):
                    raise invalid("database_targets")
            integer(target["port"], 1, 65535)
            boolean(target["pooling"])
        owners = object_fields(value["owners"], {"client_email", "agency_email"})
        for name in owners:
            owners[name] = email(owners[name], "owners")
        if len(set(owners.values())) != 2:
            raise invalid("owners")
        sender = object_fields(value["sender"], {"name", "email", "reply_to"})
        text(sender["name"], 1, 150)
        sender["email"] = email(sender["email"])
        sender["reply_to"] = email(sender["reply_to"])
        providers = object_fields(value["providers"], {"payment", "calendar", "email", "sms"})
        if (providers["payment"] != "razorpay" or providers["email"] != "resend"
                or providers["calendar"] not in ("internal", "google") or providers["sms"] is not None):
            raise invalid("providers")
        worker = object_fields(value["worker"], {"name", "origin"})
        identifier(worker["name"], "worker")
        origin(worker["origin"], value["environment"])
        surfaces = value["surfaces"]
        if type(surfaces) is not list or not 1 <= len(surfaces) <= 1000:
            raise invalid("surfaces")
        paths = set()
        for surface in surfaces:
            object_fields(surface, {"path", "class"})
            path = text(surface["path"], 1, 512, field="surfaces")
            if (not path.startswith("/") or path.startswith("//") or "\\" in path
                    or "%" in path or "?" in path or "#" in path
                    or any(part in (".", "..") for part in path.split("/")) or path in paths):
                raise invalid("surfaces")
            if surface["class"] not in ("general", "enquiry", "booking", "company", "provider", "worker"):
                raise invalid("surfaces")
            paths.add(path)
        return cls(canonical(value))

    @property
    def document(self):
        return decode(self.encoded)

    @property
    def installation_id(self):
        return self.document["installation_id"]

    @property
    def project_id(self):
        return self.document["project_id"]

    @property
    def environment(self):
        return self.document["environment"]


def canonical_business_contacts(document):
    """The one verification switch owns email membership at write/bootstrap boundaries."""
    value=decode(canonical(document))
    if type(value) is not dict:raise invalid('settings')
    verification=object_fields(value.get('booking_verification'), {'email','sms'})
    enabled=boolean(verification['email'],'booking_verification')
    contacts=value.get('required_contacts')
    _unique_list(contacts,2,CONTACT_FIELDS,'required_contacts')
    value['required_contacts']=(['email'] if enabled else [])+[item for item in contacts if item!='email']
    return value


@dataclass(frozen=True)
class BusinessSettings:
    """Immutable data; neither a caller nor one client supplies executable rules."""

    encoded: bytes

    @classmethod
    def parse(cls, document, *, allow_default=False):
        """`allow_default` (G2, gains section 4): a format 3 document may list the legacy provider `default`; the
        loader of the saved document passes True, a save passes settings_legacy.default_allowed(saved, new)."""
        value = decode(canonical(document))
        if type(value) is not dict:
            raise invalid("version")
        if integer(value.get("version"), 1, 3, field="version") != 3:
            # Chunk 03 (plan section 8.1, J10): the engine serves format 3 only, as the database does (072); a version
            # 1 or 2 document is read only by the move's converter (`tools/format3/legacy.py`).
            raise settings_version_not_supported()
        return cls._parse_format_3(value, allow_default)

    @classmethod
    def _parse_format_3(cls, value, allow_default=False):
        """One document's rules. Status moves, ids never removed or reused, completeness
        from her own row and one-way versions need saved state, so the database judges them."""
        object_fields(value, FORMAT_3_FIELDS, FORMAT_3_OPTIONAL)
        _no_control_characters(value)
        _appointment_changes(value)
        _lookup(value)
        _ages(value)
        _timing(value)
        _presentation(value)
        _format_3_location(value)
        _map_address(value)
        _verification(value)
        _email_budget(value["email_budget"])
        languages = _languages(value)
        _switches(value["site"], SITE_SWITCHES, "site")
        _messages(value["messages"])
        provider_ids = _providers(value["providers"], languages, allow_default)
        _services(value["services"], provider_ids, languages, value)
        _offers(value["offers"], provider_ids, languages)
        site_catalogue.validate_members(value, languages)
        return cls(canonical(value))

    @property
    def document(self):
        return decode(self.encoded)

    @property
    def version(self):
        return self.document["version"]
