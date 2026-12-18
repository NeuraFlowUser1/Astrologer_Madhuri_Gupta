"""Builds the shared format 3 fixture list; invented data only.

`python -m tests.settings_v3_cases` (from the release folder, with PYTHONPATH=.:engine) rewrites
`tests/fixtures/settings-v3/`. The files and their manifest are the contract that the Python parser
and the SQL validator both run; test_settings_v3.py proves the files still match this builder.
"""

import json
from copy import deepcopy
from pathlib import Path

from appointment_system.serialization import MAX_DOCUMENT_BYTES

FOLDER = Path(__file__).parent / "fixtures" / "settings-v3"
MISSING = object()
LONG_HINDI = "स" * 80
LONG_ENGLISH = "n" * 80


def _kinds():
    return {kind: {"whatsapp": True, "sms": True, "email": True}
            for kind in ("booking_confirmation", "booking_new", "booking_changed",
                         "enquiry_new", "enquiry_received")}


def seller(**changes):
    """Her seller details (S5; 052 seller_valid, settings.seller_details): invented, no GSTIN, no address."""
    return {"legal_name": {"hi": "आशा शर्मा", "en": "Asha Sharma"}, "address": None, "phone": "+919800000001",
            "email": "asha@example.test", "gstin": None, "receipt_prefix": "AS", **changes}


def provider(identifier="asha", **changes):
    return {"id": identifier, "status": "active", "shown": True,
            "names": {"hi": "आशा जी", "en": "Asha ji"}, "booking": True,
            "payment": {"online": True,
                        "direct_note": {"hi": "बातचीत से पहले, बुकिंग के बाद बताए तरीके से",
                                        "en": "Before the conversation, as shown after booking"}},
            "cancellation": {"rule": "talk", "hours": None},
            "self_service": {"hours_and_leave": True, "contact_lines": True, "see_enquiries": True},
            "message_language": "hi", "seller": seller(), **changes}


def service(identifier="asha-first", owner="asha", **changes):
    return {"id": identifier, "provider_id": owner, "enabled": True,
            "names": {"hi": "पहली सलाह", "en": "First consultation"}, "duration_minutes": 45,
            "pricing": {"kind": "fixed", "amount_paise": 60000, "maximum_questions": 1},
            "required_preparation": ["birth_date", "birth_time"], **changes}


def offer(identifier="intro-course", teachers=("asha",), **changes):
    return {"id": identifier, "enabled": True, "names": {"hi": "परिचय कोर्स", "en": "Introduction course"},
            "teachers": [{"provider_id": item, "enabled": True} for item in teachers], **changes}


def base():
    """The smallest document that uses every section; each invalid case changes one thing in it."""
    return {
        "version": 3, "timezone": "Asia/Kolkata", "languages": ["hi", "en"],
        "provider_word": {"hi": "सलाहकार", "en": "Advisor"}, "offer_word": {"hi": "कोर्स", "en": "Course"},
        "slot_step_minutes": 30, "notice_minutes": 120, "horizon_days": 21,
        "buffer_before_minutes": 0, "buffer_after_minutes": 10,
        "meeting": "google_meet", "location": None, "display_duration": True,
        "appointment_changes": "staff_discretion",
        "booking_verification": {"email": False, "sms": False}, "required_contacts": ["phone"],
        "email_budget": {"daily": 200, "rolling": 1000, "verification_daily": 0, "verification_rolling": 0},
        "site": {"online_payment": True, "offers": True, "enquiry": True,
                 "booking_for_someone_else": True, "birth_details": True},
        "messages": {"channels": {"whatsapp": True, "sms": True, "email": True}, "grid": _kinds(),
                     "team_copy": False, "daily_limit": 200, "code_daily_limit": 50},
        "providers": [provider()], "services": [service()], "offers": [offer()],
    }


def _keep_language(value, language):
    if type(value) is list:
        return [_keep_language(item, language) for item in value]
    if type(value) is not dict:
        return value
    if set(value) == {"hi", "en"}:
        return {language: value[language]}
    return {name: _keep_language(item, language) for name, item in value.items()}


def _set(document, path, value):
    target = document
    for step in path[:-1]:
        target = target[step]
    if value is MISSING:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return document


def _changed(*changes):
    document = base()
    for path, value in changes:
        _set(document, path, value)
    return document


def _single_language(language):
    document = _keep_language(base(), language)
    document["languages"] = [language]
    for item in document["providers"]:
        item["message_language"] = language
    return document


def _copies(section, count):
    document = base()
    if section == "providers":
        document["providers"] = [provider(f"person-{i}") for i in range(count)]
        document["services"][0]["provider_id"] = "person-0"
        document["offers"][0]["teachers"][0]["provider_id"] = "person-0"
    elif section == "services":
        document["services"] = [service(f"item-{i}") for i in range(count)]
    else:
        document["offers"] = [offer(f"course-{i}") for i in range(count)]
    return document


def _teachers(count):
    document = base()
    names = [f"person-{i}" for i in range(count)]
    document["providers"] += [provider(name) for name in names]
    document["offers"] = [offer(teachers=names)]
    return document


def _states():
    document = base()
    document["providers"] += [provider("draft-one", status="draft", shown=False),
                              provider("archived-one", status="archived", shown=False),
                              provider("hidden-one", shown=False)]
    return document


def _service_on_archived():
    document = _states()
    document["services"].append(service("old-item", "archived-one", enabled=False))
    return document


def _cancellation_rules():
    document = base()
    rules = (("free_until", 12), ("free_until", 24), ("free_until", 48),
             ("one_change", 12), ("one_change", 24), ("one_change", 48))
    document["providers"] += [provider(f"person-{i}", cancellation={"rule": rule, "hours": hours})
                              for i, (rule, hours) in enumerate(rules)]
    return document


def _teacher_states():
    document = _states()
    document["offers"] = [offer(teachers=("draft-one", "archived-one", "hidden-one"))]
    document["offers"][0]["teachers"][0]["enabled"] = False
    return document


def _longest_words():
    document = base()
    document["provider_word"] = {"hi": "स" * 40, "en": "n" * 40}
    document["offer_word"] = {"hi": "स" * 40, "en": "n" * 40}
    for item in (document["providers"][0], document["services"][0], document["offers"][0]):
        item["names"] = {"hi": LONG_HINDI, "en": LONG_ENGLISH}
    document["providers"][0]["payment"]["direct_note"] = {"hi": LONG_HINDI, "en": LONG_ENGLISH}
    return document


def _bounds(low):
    values = ({"slot_step_minutes": 5, "notice_minutes": 0, "horizon_days": 1,
               "buffer_before_minutes": 0, "buffer_after_minutes": 0} if low else
              {"slot_step_minutes": 120, "notice_minutes": 10080, "horizon_days": 365,
               "buffer_before_minutes": 120, "buffer_after_minutes": 120})
    return base() | values


IN_PERSON = {"name": "Main office", "address": "12 Example Road, Example City",
             "maps_url": "https://maps.example.test:443/place?id=1"}
PEOPLE = (("meera", "मीरा"), ("sunita", "सुनीता"), ("kavita", "कविता"), ("rekha", "रेखा"),
          ("anita", "अनीता"), ("pooja", "पूजा"), ("nisha", "निशा"), ("radha", "राधा"),
          ("lata", "लता"), ("usha", "उषा"))
FAMILIES = (("sharma", "शर्मा"), ("verma", "वर्मा"), ("gupta", "गुप्ता"), ("joshi", "जोशी"), ("mishra", "मिश्रा"))
TOPICS = (("first", "पहली सलाह", "First consultation"),
          ("detailed", "विस्तृत परामर्श", "Detailed consultation"),
          ("family", "पारिवारिक मामलों पर सलाह", "Family matters consultation"),
          ("career", "करियर और नौकरी पर मार्गदर्शन", "Career and work guidance"))
SUBJECTS = (("basics", "बुनियादी ज्ञान", "Basics"), ("family", "परिवार और रिश्ते", "Family and relationships"),
            ("work", "काम और व्यापार", "Work and business"), ("health", "सेहत और दिनचर्या", "Health and routine"),
            ("time", "समय की समझ", "Understanding time"), ("home", "घर और वातावरण", "Home and surroundings"),
            ("names", "नाम और पहचान", "Names and identity"), ("habits", "आदतें और अनुशासन", "Habits and discipline"),
            ("guidance", "सलाह देने की कला", "The art of giving advice"), ("practice", "अभ्यास और प्रश्न", "Practice and questions"))
LEVELS = (("one", "परिचय", "Introduction"), ("two", "आरंभिक स्तर", "Beginner level"),
          ("three", "मध्य स्तर", "Middle level"), ("four", "उच्च स्तर", "Advanced level"),
          ("five", "गहन अध्ययन", "In-depth study"))


def largest():
    """Most of every list, with the name lengths a real site would use."""
    document = base()
    ids = []
    document["providers"], document["services"] = [], []
    for first, first_hi in PEOPLE:
        for family, family_hi in FAMILIES:
            identifier = f"{first}-{family}"
            ids.append(identifier)
            document["providers"].append(provider(identifier, names={
                "hi": f"{first_hi} {family_hi} जी", "en": f"{first.title()} {family.title()} ji"}))
            for slug, hindi, english in TOPICS:
                document["services"].append(service(f"{identifier}-{slug}", identifier, names={"hi": hindi, "en": english},
                    required_preparation=["birth_date", "birth_time", "birth_place"]))
    document["offers"] = [
        offer(f"{subject}-{level}", [ids[(5 * i + 3 * j + k) % 50] for k in range(5)],
              names={"hi": f"{subject_hi}: {level_hi}", "en": f"{subject_en}: {level_en}"})
        for i, (subject, subject_hi, subject_en) in enumerate(SUBJECTS)
        for j, (level, level_hi, level_en) in enumerate(LEVELS)]
    return document


def over_ceiling():
    """Valid in every other way: only its size is wrong."""
    document = largest()
    for item in document["providers"] + document["services"] + document["offers"]:
        item["names"] = {"hi": LONG_HINDI, "en": LONG_ENGLISH}
    return document


def compact(document):
    """The bytes `canonical` makes, without its ceiling, so an oversized document can be stored."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def jsonb_text_size(document):
    """`octet_length(p_spec::text)`: jsonb text spaces out both separators."""
    return len(json.dumps(document, ensure_ascii=False).encode("utf-8"))


def between_measures():
    """Under the ceiling as Python measures it, over the ceiling as SQL measures it."""
    document = largest()
    for item in document["services"]:
        if jsonb_text_size(document) > MAX_DOCUMENT_BYTES:
            break
        item["names"]["hi"] = LONG_HINDI
    return document


VALID = (
    ("s1-minimal-no-offers", _changed((("offers",), []), (("appointment_changes",), MISSING)), None),
    ("s1-email-verification", _changed((("booking_verification", "email"), True), (("required_contacts",), ["email", "phone"]),
                                       (("email_budget", "verification_daily"), 10), (("email_budget", "verification_rolling"), 50)), None),
    ("s1-no-required-contacts", _changed((("required_contacts",), [])), None),
    ("s1-in-person", _changed((("meeting",), "in_person"), (("location",), IN_PERSON), (("appointment_changes",), "legacy_notice")), None),
    ("s1-internal-meeting", _changed((("meeting",), "internal"), (("display_duration",), False)), None),
    ("s1-lowest-bounds", _bounds(True), None),
    ("s1-highest-bounds", _bounds(False), None),
    ("s2-one-language-hi", _single_language("hi"), None),
    ("s2-one-language-en", _single_language("en"), None),
    ("s2-english-first", _changed((("languages",), ["en", "hi"])), None),
    ("s2-longest-words", _longest_words(), None),
    ("s2-joiner-inside-hindi-name", _changed((("providers", 0, "names", "hi"), "आशा जी‍क")),
     "U+200D (a format character Hindi text needs) is not a control character. SQL must not use a test that catches it."),
    ("s1-verification-sms-on", _changed((("booking_verification", "sms"), True)),
     "Under format 3 `sms` is the owner's switch for the visitor's phone code (054, R17); versions 1 and 2 keep it off."),
    ("s3-switches-off", _changed((("site",), dict.fromkeys(base()["site"], False))), None),
    ("s4-messages-off", _changed((("messages", "channels"), dict.fromkeys(("whatsapp", "sms", "email"), False)),
                                 (("messages", "grid", "enquiry_new", "sms"), False)), None),
    ("s4-limits-lowest-and-team-copy", _changed((("messages", "team_copy"), True), (("messages", "daily_limit"), 1),
                                                (("messages", "code_daily_limit"), 1)), None),
    ("s4-limits-highest", _changed((("messages", "daily_limit"), 5000), (("messages", "code_daily_limit"), 5000)), None),
    ("s5-provider-states", _states(), None),
    ("s5-cancellation-rules", _cancellation_rules(), None),
    ("s5-message-language-en", _changed((("providers", 0, "message_language"), "en")), None),
    ("s5-seller-every-field", _changed((("providers", 0, "seller"), seller(
        address={"hi": "12, उदाहरण मार्ग, उदाहरण नगर", "en": "12 Example Road, Example City"},
        gstin="27ABCDE1234F1Z5", receipt_prefix="ASHA", email="accounts.asha+receipts@example.test"))), None),
    ("s5-direct-note-six-digits", _changed((("providers", 0, "payment", "direct_note", "en"), "Pay 100 000 or 12-34-56 first")), None),
    ("s5-direct-note-digit-groups-apart", _changed((("providers", 0, "payment", "direct_note", "en"), "10 to 12 am, 4 to 6 pm, 7 to 9 pm")), None),
    ("s5-direct-note-long-number-is-split-by-words", _changed((("providers", 0, "payment", "direct_note", "en"), "Fees 12345 and 67890 apply")), None),
    ("s5-direct-note-hindi-words-split-the-digits", _changed((("providers", 0, "payment", "direct_note", "hi"), "१० से १२ बजे, ४ से ६ बजे, ७ से ९ बजे")),
     "Only a letter ends a run. A Devanagari letter is one, and so is a word's vowel sign."),
    ("s6-per-question-pricing", _changed((("services", 0, "pricing"), {"kind": "per_question", "amount_paise": 214748364, "maximum_questions": 10})), None),
    ("s6-every-preparation-field", _changed((("services", 0, "required_preparation"), ["birth_date", "birth_time", "birth_place", "notes"])), None),
    ("s6-second-person", _changed((("services", 0, "required_preparation"), ["birth_date", "birth_time", "birth_place", "second_person"])),
     "A pair service asks for a second person (format 3 only; 052 settings_service_valid)."),
    ("s6-switched-off-service-of-archived-provider", _service_on_archived(), None),
    ("s7-shown-without-enabled-service", _changed((("services", 0, "enabled"), False)),
     "S7's other half needs her own row, so the save judges it, not the validator."),
    ("s8-five-teachers", _teachers(5), None),
    ("s8-teachers-not-active-or-not-shown", _teacher_states(), None),
    ("s9-largest-realistic", largest(), None),
)

# (name, Python's refusal field, path, new value); each changes one thing in base().
REFUSED = [
    ("s1-unknown-key", "settings", ("extra",), True),
    ("s1-v2-payment-methods-key", "settings", ("payment_methods",), ["online"]),
    ("s1-v2-resources-key", "settings", ("resources",), []),
    ("s1-v2-weekly-windows-key", "settings", ("weekly_windows",), []),
    ("s1-version-as-text", "version", ("version",), "3"),
    ("s1-version-true", "version", ("version",), True),
    ("s1-version-four", "version", ("version",), 4),
    ("s1-timezone-unknown", "timezone", ("timezone",), "Example/Nowhere"),
    ("s1-timezone-not-text", "settings", ("timezone",), 5),
    ("s1-slot-step-not-multiple-of-five", "slot_step_minutes", ("slot_step_minutes",), 7),
    ("s1-slot-step-too-low", "slot_step_minutes", ("slot_step_minutes",), 4),
    ("s1-slot-step-too-high", "slot_step_minutes", ("slot_step_minutes",), 125),
    ("s1-notice-negative", "notice_minutes", ("notice_minutes",), -1),
    ("s1-notice-too-high", "notice_minutes", ("notice_minutes",), 10081),
    ("s1-horizon-zero", "horizon_days", ("horizon_days",), 0),
    ("s1-horizon-too-high", "horizon_days", ("horizon_days",), 366),
    ("s1-buffer-before-too-high", "buffer_before_minutes", ("buffer_before_minutes",), 121),
    ("s1-buffer-after-too-high", "buffer_after_minutes", ("buffer_after_minutes",), 121),
    ("s1-buffer-after-boolean", "buffer_after_minutes", ("buffer_after_minutes",), True),
    ("s1-meeting-unknown", "meeting", ("meeting",), "phone"),
    ("s1-display-duration-not-boolean", "display_duration", ("display_duration",), 1),
    ("s1-appointment-changes-unknown", "appointment_changes", ("appointment_changes",), "free"),
    ("s1-location-object-without-in-person", "location", ("location",), IN_PERSON),
    ("s1-verification-sms-not-boolean", "booking_verification", ("booking_verification", "sms"), 1),
    ("s1-verification-email-not-boolean", "booking_verification", ("booking_verification", "email"), 1),
    ("s1-verification-missing-sms", "settings", ("booking_verification", "sms"), MISSING),
    ("s1-required-contacts-unknown", "required_contacts", ("required_contacts",), ["fax"]),
    ("s1-required-contacts-duplicate", "required_contacts", ("required_contacts",), ["phone", "phone"]),
    ("s1-email-required-without-verification", "required_contacts", ("required_contacts",), ["email"]),
    ("s1-email-budget-missing-key", "settings", ("email_budget", "rolling"), MISSING),
    ("s1-email-budget-too-high", "email_budget", ("email_budget", "rolling"), 100001),
    ("s1-email-budget-verification-over-daily", "email_budget", ("email_budget", "verification_daily"), 201),
    ("s1-email-budget-verification-over-rolling", "email_budget", ("email_budget", "verification_rolling"), 1001),
    ("s1-email-budget-rolling-under-daily", "email_budget", ("email_budget", "rolling"), 199),
    ("s1-email-budget-verification-daily-over-its-rolling", "email_budget", ("email_budget", "verification_daily"), 1),
    ("s2-languages-empty", "languages", ("languages",), []),
    ("s2-languages-duplicate", "languages", ("languages",), ["hi", "hi"]),
    ("s2-languages-unknown", "languages", ("languages",), ["hi", "ta"]),
    ("s2-languages-not-a-list", "languages", ("languages",), "hi"),
    ("s2-provider-word-missing-language", "provider_word", ("provider_word", "en"), MISSING),
    ("s2-provider-word-extra-language", "provider_word", ("provider_word", "ta"), "Advisor"),
    ("s2-provider-word-empty", "provider_word", ("provider_word", "hi"), ""),
    ("s2-provider-word-too-long", "provider_word", ("provider_word", "en"), "n" * 41),
    ("s2-offer-word-missing-language", "offer_word", ("offer_word", "hi"), MISSING),
    ("s2-offer-word-extra-language", "offer_word", ("offer_word", "ta"), "Course"),
    ("s2-offer-word-too-long", "offer_word", ("offer_word", "hi"), "स" * 41),
    ("s2-provider-name-missing-language", "names", ("providers", 0, "names", "en"), MISSING),
    ("s2-provider-name-extra-language", "names", ("providers", 0, "names", "ta"), "Asha"),
    ("s2-provider-name-empty", "names", ("providers", 0, "names", "hi"), ""),
    ("s2-provider-name-too-long", "names", ("providers", 0, "names", "hi"), "स" * 81),
    ("s2-provider-name-not-text", "names", ("providers", 0, "names", "en"), 1),
    ("s2-provider-name-leading-space", "names", ("providers", 0, "names", "en"), " Asha"),
    ("s2-provider-name-trailing-no-break-space", "names", ("providers", 0, "names", "en"), "Asha "),
    ("s2-service-name-missing-language", "names", ("services", 0, "names", "hi"), MISSING),
    ("s2-service-name-too-long", "names", ("services", 0, "names", "en"), "n" * 81),
    ("s2-offer-name-missing-language", "names", ("offers", 0, "names", "en"), MISSING),
    ("s2-offer-name-too-long", "names", ("offers", 0, "names", "hi"), "स" * 81),
    ("s2-direct-note-missing-language", "direct_note", ("providers", 0, "payment", "direct_note", "en"), MISSING),
    ("s2-direct-note-extra-language", "direct_note", ("providers", 0, "payment", "direct_note", "ta"), "Later"),
    ("s2-direct-note-empty", "direct_note", ("providers", 0, "payment", "direct_note", "hi"), ""),
    ("s2-direct-note-too-long", "direct_note", ("providers", 0, "payment", "direct_note", "en"), "n" * 81),
    ("s2-control-newline-in-name", "control_characters", ("providers", 0, "names", "en"), "Asha\nji"),
    ("s2-control-tab-in-word", "control_characters", ("provider_word", "en"), "Ad\tvisor"),
    ("s2-control-delete-in-name", "control_characters", ("services", 0, "names", "en"), "First\u007fconsultation"),
    ("s2-control-c1-in-note", "control_characters", ("providers", 0, "payment", "direct_note", "en"), "Before\u0085booking"),
    ("s2-control-in-offer-name", "control_characters", ("offers", 0, "names", "hi"), "परिचय\u009fकोर्स"),
    ("s3-site-missing-switch", "site", ("site", "enquiry"), MISSING),
    ("s3-site-unknown-switch", "site", ("site", "extra"), True),
    ("s3-site-switch-not-boolean", "site", ("site", "offers"), "yes"),
    ("s4-messages-unknown-key", "messages", ("messages", "extra"), {}),
    ("s4-channels-missing-channel", "messages", ("messages", "channels", "sms"), MISSING),
    ("s4-channels-unknown-channel", "messages", ("messages", "channels", "fax"), True),
    ("s4-channel-not-boolean", "messages", ("messages", "channels", "email"), 1),
    ("s4-grid-missing-kind", "messages", ("messages", "grid", "enquiry_new"), MISSING),
    ("s4-grid-unknown-kind", "messages", ("messages", "grid", "reminder"), {"whatsapp": True, "sms": True, "email": True}),
    ("s4-grid-missing-channel", "messages", ("messages", "grid", "booking_new", "email"), MISSING),
    ("s4-grid-unknown-channel", "messages", ("messages", "grid", "booking_new", "fax"), True),
    ("s4-grid-cell-not-boolean", "messages", ("messages", "grid", "booking_changed", "sms"), None),
    ("s4-team-copy-missing", "messages", ("messages", "team_copy"), MISSING),
    ("s4-team-copy-not-boolean", "messages", ("messages", "team_copy"), 1),
    ("s4-daily-limit-missing", "messages", ("messages", "daily_limit"), MISSING),
    ("s4-daily-limit-zero", "messages", ("messages", "daily_limit"), 0),
    ("s4-daily-limit-too-high", "messages", ("messages", "daily_limit"), 5001),
    ("s4-daily-limit-text", "messages", ("messages", "daily_limit"), "200"),
    ("s4-code-daily-limit-missing", "messages", ("messages", "code_daily_limit"), MISSING),
    ("s4-code-daily-limit-zero", "messages", ("messages", "code_daily_limit"), 0),
    ("s4-code-daily-limit-too-high", "messages", ("messages", "code_daily_limit"), 5001),
    ("s4-code-daily-limit-fraction", "settings", ("messages", "code_daily_limit"), 50.5),
    ("s5-providers-not-a-list", "providers", ("providers",), {}),
    ("s5-providers-empty", "providers", ("providers",), []),
    ("s5-provider-not-an-object", "providers", ("providers", 0), "asha"),
    ("s5-provider-missing-key", "providers", ("providers", 0, "booking"), MISSING),
    ("s5-provider-unknown-key", "providers", ("providers", 0, "photo"), "x"),
    ("s5-id-capitals", "provider_id", ("providers", 0, "id"), "Asha"),
    ("s5-id-starts-with-hyphen", "provider_id", ("providers", 0, "id"), "-asha"),
    ("s5-id-too-long", "provider_id", ("providers", 0, "id"), "a" * 81),
    ("s5-id-default", "provider_id", ("providers", 0, "id"), "default"),
    ("s5-status-unknown", "status", ("providers", 0, "status"), "paused"),
    ("s5-status-not-text", "status", ("providers", 0, "status"), ["active"]),
    ("s5-shown-not-boolean", "shown", ("providers", 0, "shown"), 1),
    ("s5-booking-not-boolean", "providers", ("providers", 0, "booking"), 1),
    ("s5-payment-missing-note", "payment", ("providers", 0, "payment", "direct_note"), MISSING),
    ("s5-payment-unknown-key", "payment", ("providers", 0, "payment", "upi"), "x"),
    ("s5-payment-online-not-boolean", "payment", ("providers", 0, "payment", "online"), "yes"),
    ("s5-direct-note-at-sign", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Pay asha@bank directly"),
    ("s5-direct-note-at-sign-hindi", "direct_note_content", ("providers", 0, "payment", "direct_note", "hi"), "भुगतान asha@bank पर"),
    ("s5-direct-note-http", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "See http pay page"),
    ("s5-direct-note-http-capitals", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "See HttP://pay.example.test"),
    ("s5-direct-note-www", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "See www.pay.example.test"),
    ("s5-direct-note-www-capitals", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "See WwW.pay.example.test"),
    ("s5-direct-note-digit-run", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 1234567 first"),
    ("s5-direct-note-digit-run-with-spaces", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 12 34 56 7 first"),
    ("s5-direct-note-digit-run-with-hyphens", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 123-456-7 first"),
    ("s5-direct-note-digit-run-with-mixed-gaps", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 12 - 34  56-7 first"),
    ("s5-direct-note-digit-run-devanagari", "direct_note_content", ("providers", 0, "payment", "direct_note", "hi"), "फ़ोन ९८७६५४३ पर"),
    ("s5-direct-note-digit-run-mixed-scripts", "direct_note_content", ("providers", 0, "payment", "direct_note", "hi"), "फ़ोन 98७६ 543 पर"),
    ("s5-direct-note-digit-run-with-dots", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 98765.43210 first"),
    ("s5-direct-note-digit-run-with-brackets", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call (98765) 43210 first"),
    ("s5-direct-note-digit-run-with-slashes", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 98765/43210 first"),
    ("s5-direct-note-digit-run-with-no-break-space", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 98765\u00a043210 first"),
    ("s5-direct-note-digit-run-with-en-dash", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call 98765\u201343210 first"),
    ("s5-direct-note-digit-run-arabic", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call \u0661\u0662\u0663\u0664\u0665\u0666\u0667 first"),
    ("s5-direct-note-digit-run-bengali", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call \u09e7\u09e8\u09e9\u09ea\u09eb\u09ec\u09ed first"),
    ("s5-direct-note-digit-run-full-width", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Call \uff11\uff12\uff13\uff14\uff15\uff16\uff17 first"),
    ("s5-direct-note-at-sign-full-width", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Pay sudha\uff20okhdfc directly"),
    ("s5-direct-note-at-sign-small", "direct_note_content", ("providers", 0, "payment", "direct_note", "en"), "Pay sudha\ufe6bokhdfc directly"),
    ("s5-cancellation-rule-unknown", "cancellation", ("providers", 0, "cancellation", "rule"), "never"),
    ("s5-cancellation-missing-hours", "cancellation", ("providers", 0, "cancellation", "hours"), MISSING),
    ("s5-cancellation-unknown-key", "cancellation", ("providers", 0, "cancellation", "extra"), 1),
    ("s5-cancellation-talk-with-hours", "cancellation", ("providers", 0, "cancellation", "hours"), 24),
    ("s5-self-service-missing-switch", "self_service", ("providers", 0, "self_service", "see_enquiries"), MISSING),
    ("s5-self-service-unknown-switch", "self_service", ("providers", 0, "self_service", "refunds"), True),
    ("s5-self-service-not-boolean", "self_service", ("providers", 0, "self_service", "contact_lines"), None),
    ("s5-message-language-missing", "providers", ("providers", 0, "message_language"), MISSING),
    ("s5-message-language-unknown", "message_language", ("providers", 0, "message_language"), "ta"),
    ("s5-message-language-not-text", "message_language", ("providers", 0, "message_language"), ["hi"]),
    ("s5-seller-missing", "providers", ("providers", 0, "seller"), MISSING),
    ("s5-seller-not-an-object", "seller", ("providers", 0, "seller"), "Asha Sharma"),
    ("s5-seller-unknown-key", "seller", ("providers", 0, "seller", "pan"), "ABCDE1234F"),
    ("s5-seller-missing-gstin", "seller", ("providers", 0, "seller", "gstin"), MISSING),
    ("s5-seller-missing-address", "seller", ("providers", 0, "seller", "address"), MISSING),
    ("s5-seller-legal-name-missing-language", "seller", ("providers", 0, "seller", "legal_name", "en"), MISSING),
    ("s5-seller-legal-name-empty", "seller", ("providers", 0, "seller", "legal_name", "hi"), ""),
    ("s5-seller-legal-name-too-long", "seller", ("providers", 0, "seller", "legal_name", "en"), "n" * 151),
    ("s5-seller-legal-name-trailing-space", "seller", ("providers", 0, "seller", "legal_name", "en"), "Asha Sharma "),
    ("s5-seller-address-one-language", "seller", ("providers", 0, "seller", "address"), {"en": "12 Example Road"}),
    ("s5-seller-address-too-long", "seller", ("providers", 0, "seller", "address"), {"hi": "स" * 301, "en": "12 Example Road"}),
    ("s5-seller-phone-with-spaces", "seller", ("providers", 0, "seller", "phone"), "+91 98000 00001"),
    ("s5-seller-phone-without-plus", "seller", ("providers", 0, "seller", "phone"), "919800000001"),
    ("s5-seller-phone-null", "seller", ("providers", 0, "seller", "phone"), None),
    ("s5-seller-email-capitals", "seller", ("providers", 0, "seller", "email"), "Asha@example.test"),
    ("s5-seller-email-without-dot", "seller", ("providers", 0, "seller", "email"), "asha@example"),
    ("s5-seller-email-not-ascii", "seller", ("providers", 0, "seller", "email"), "आशा@example.test"),
    ("s5-seller-email-null", "seller", ("providers", 0, "seller", "email"), None),
    ("s5-seller-gstin-malformed", "seller", ("providers", 0, "seller", "gstin"), "27ABCDE1234F1X5"),
    ("s5-seller-gstin-lower-case", "seller", ("providers", 0, "seller", "gstin"), "27abcde1234f1z5"),
    ("s5-seller-receipt-prefix-too-long", "seller", ("providers", 0, "seller", "receipt_prefix"), "ASHAS"),
    ("s5-seller-receipt-prefix-lower-case", "seller", ("providers", 0, "seller", "receipt_prefix"), "as"),
    ("s5-seller-receipt-prefix-empty", "seller", ("providers", 0, "seller", "receipt_prefix"), ""),
    ("s6-services-not-a-list", "services", ("services",), {}),
    ("s6-services-empty", "services", ("services",), []),
    ("s6-service-not-an-object", "services", ("services", 0), "item"),
    ("s6-service-missing-provider", "services", ("services", 0, "provider_id"), MISSING),
    ("s6-service-unknown-provider", "provider_id", ("services", 0, "provider_id"), "nobody"),
    ("s6-service-provider-not-text", "provider_id", ("services", 0, "provider_id"), ["asha"]),
    ("s6-service-v2-name-key", "services", ("services", 0, "name"), "First"),
    ("s6-service-v2-resource-key", "services", ("services", 0, "resource_id"), "asha"),
    ("s6-service-bad-id", "service_id", ("services", 0, "id"), "bad/id"),
    ("s6-service-enabled-not-boolean", "settings", ("services", 0, "enabled"), 1),
    ("s6-duration-too-short", "duration_minutes", ("services", 0, "duration_minutes"), 0),
    ("s6-duration-too-long", "duration_minutes", ("services", 0, "duration_minutes"), 485),
    ("s6-duration-not-multiple-of-five", "duration_minutes", ("services", 0, "duration_minutes"), 33),
    ("s6-preparation-unknown", "required_preparation", ("services", 0, "required_preparation"), ["shoe_size"]),
    ("s6-preparation-duplicate", "required_preparation", ("services", 0, "required_preparation"), ["notes", "notes"]),
    ("s6-pricing-missing-key", "settings", ("services", 0, "pricing", "kind"), MISSING),
    ("s6-pricing-kind-unknown", "pricing", ("services", 0, "pricing", "kind"), "free"),
    ("s6-pricing-amount-zero", "amount_paise", ("services", 0, "pricing", "amount_paise"), 0),
    ("s6-pricing-amount-too-high", "amount_paise", ("services", 0, "pricing", "amount_paise"), 2147483648),
    ("s6-pricing-questions-too-high", "maximum_questions", ("services", 0, "pricing", "maximum_questions"), 11),
    ("s6-pricing-fixed-with-questions", "pricing", ("services", 0, "pricing", "maximum_questions"), 2),
    ("s7-only-provider-hidden", "no_provider_shown", ("providers", 0, "shown"), False),
    ("s8-offers-not-a-list", "offers", ("offers",), {}),
    ("s8-offer-not-an-object", "offers", ("offers", 0), "course"),
    ("s8-offer-missing-key", "offers", ("offers", 0, "enabled"), MISSING),
    ("s8-offer-unknown-key", "offers", ("offers", 0, "price"), 1),
    ("s8-offer-bad-id", "offer_id", ("offers", 0, "id"), "Bad Id"),
    ("s8-offer-enabled-not-boolean", "offers", ("offers", 0, "enabled"), "on"),
    ("s8-teachers-not-a-list", "teachers", ("offers", 0, "teachers"), {}),
    ("s8-teachers-empty", "teachers", ("offers", 0, "teachers"), []),
    ("s8-teacher-not-an-object", "teachers", ("offers", 0, "teachers", 0), "asha"),
    ("s8-teacher-unknown-key", "teachers", ("offers", 0, "teachers", 0, "lead"), True),
    ("s8-teacher-unknown-provider", "teachers", ("offers", 0, "teachers", 0, "provider_id"), "nobody"),
    ("s8-teacher-provider-not-text", "teachers", ("offers", 0, "teachers", 0, "provider_id"), 1),
    ("s8-teacher-enabled-not-boolean", "teachers", ("offers", 0, "teachers", 0, "enabled"), 1),
]

LOCATION = {"meeting": "in_person", "location": IN_PERSON}
# Cases that need more than one change to base(), still breaking exactly one rule.
BUILT = (
    ("s1-location-missing-for-in-person", "settings", base() | {"meeting": "in_person"}),
    ("s1-location-missing-key", "settings", base() | {"meeting": "in_person", "location": {"name": "Office", "address": "Road"}}),
    ("s1-location-unknown-key", "settings", base() | {"meeting": "in_person", "location": IN_PERSON | {"floor": "2"}}),
    ("s1-location-name-too-long", "location", base() | LOCATION | {"location": IN_PERSON | {"name": "n" * 151}}),
    ("s1-location-address-too-long", "location", base() | LOCATION | {"location": IN_PERSON | {"address": "n" * 501}}),
    ("s1-location-name-leading-space", "location", base() | LOCATION | {"location": IN_PERSON | {"name": " Office"}}),
    ("s1-location-url-plain-http", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "http://maps.example.test/a"}}),
    ("s1-location-url-with-user", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "https://me@maps.example.test/a"}}),
    ("s1-location-url-other-port", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "https://maps.example.test:8443/a"}}),
    ("s1-location-url-bad-port", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "https://maps.example.test:port/a"}}),
    ("s1-location-url-inner-space", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "https://maps.example.test/a b"}}),
    ("s1-location-url-host-ends-with-hyphen", "location", base() | LOCATION | {"location": IN_PERSON | {"maps_url": "https://maps.example.test-/a"}}),
    ("s1-location-control-character", "control_characters", base() | LOCATION | {"location": IN_PERSON | {"address": "12 Road\nCity"}}),
    ("s1-verification-email-without-email-contact", "required_contacts", base() | {"booking_verification": {"email": True, "sms": False}}),
    ("s5-message-language-not-listed", "message_language", _single_language("en") | {"providers": [
        _keep_language(provider(), "en") | {"message_language": "hi"}]}),
    ("s5-too-many-providers", "providers", _copies("providers", 51)),
    ("s5-id-duplicate", "providers", base() | {"providers": [provider(), provider()]}),
    ("s5-shown-while-draft", "shown", base() | {"providers": [provider(), provider("draft-one", status="draft")]}),
    ("s5-shown-while-archived", "shown", base() | {"providers": [provider(), provider("archived-one", status="archived")]}),
    ("s5-cancellation-free-until-without-hours", "cancellation", base() | {"providers": [provider(cancellation={"rule": "free_until", "hours": None})]}),
    ("s5-cancellation-one-change-other-hours", "cancellation", base() | {"providers": [provider(cancellation={"rule": "one_change", "hours": 36})]}),
    ("s5-cancellation-hours-boolean", "cancellation", base() | {"providers": [provider(cancellation={"rule": "free_until", "hours": True})]}),
    ("s6-too-many-services", "services", _copies("services", 201)),
    ("s6-service-id-duplicate", "services", base() | {"services": [service(), service()]}),
    ("s6-pricing-total-too-high", "pricing", base() | {"services": [service(pricing={"kind": "per_question", "amount_paise": 2147483647, "maximum_questions": 2})]}),
    ("s7-no-provider-active-and-shown", "no_provider_shown", base() | {"providers": [provider(status="draft", shown=False), provider("other", status="archived", shown=False)]}),
    ("s8-too-many-offers", "offers", _copies("offers", 51)),
    ("s8-offer-id-duplicate", "offers", base() | {"offers": [offer(), offer()]}),
    ("s8-too-many-teachers", "teachers", _teachers(6)),
    ("s8-teacher-duplicate", "teachers", base() | {"offers": [offer(teachers=("asha", "asha"))]}),
)
# (name, text to find in the base document's file, its replacement, note).
RAW = (
    ("s1-not-an-object", None, "[]\n", None),
    ("s1-version-fractional", '"version": 3', '"version": 3.0',
     "jsonb keeps 3.0, and 3.0 = 3 as jsonb: SQL must compare with bounded_integer, not with =."),
    ("s1-fractional-number", '"horizon_days": 21', '"horizon_days": 21.0', None),
    ("s2-control-nul", '"Asha ji"', '"Asha\\u0000ji"', "SQL refuses at the jsonb cast, before the validator."),
    ("s2-broken-text", '"Asha ji"', '"Asha\\ud800ji"', "SQL refuses at the jsonb cast, before the validator."),
)
CAST_REFUSED = {"s2-control-nul", "s2-broken-text"}
PYTHON_ONLY = (
    ("s1-duplicate-key", '"horizon_days": 21', '"horizon_days": 21,\n "horizon_days": 22',
     "SQL cannot judge this: jsonb keeps the last value before any validator runs. Python refuses it only "
     "when it reads raw text (a settings file); an HTTP body has already become a dict."),
    ("s1-exponent-number", '"horizon_days": 21', '"horizon_days": 2.1e1',
     "SQL cannot judge this: jsonb turns 2.1e1 into 21 before any validator runs, so it sees a valid number. "
     "The value stored is the same."),
)


# Chunk 04, lane S (build map 11 section 3.1; RD-88 to RD-95): the format's new members, as `valid-c4-*` and
# `invalid-c4-*` files read by both harnesses. Hinglish words are invented and written in Latin letters.
HINGLISH = {"Advisor": "Salahkaar", "Course": "Course", "Asha ji": "Asha ji", "Bina ji": "Bina ji",
            "First consultation": "Pehli salah", "Introduction course": "Parichay course", "Asha Sharma": "Asha Sharma",
            "Before the conversation, as shown after booking": "Baatcheet se pehle, booking ke baad bataaye tareeke se",
            "Online classes": "Online classes", "Clear and kind advice, thank you.": "Saaf aur achhi salah mili, dhanyavaad."}
THREE = ("hi", "en", "hi-Latn")


def _with_hinglish(value):
    """Every `{hi, en}` words map gains its `hi-Latn` words."""
    if type(value) is list:
        return [_with_hinglish(item) for item in value]
    if type(value) is not dict:
        return value
    if set(value) == {"hi", "en"}:
        return value | {"hi-Latn": HINGLISH[value["en"]]}
    return {name: _with_hinglish(item) for name, item in value.items()}


def _only(value, languages):
    if type(value) is list:
        return [_only(item, languages) for item in value]
    if type(value) is not dict:
        return value
    if set(value) == set(THREE):
        return {language: value[language] for language in languages}
    return {name: _only(item, languages) for name, item in value.items()}


def in_languages(*languages, document=None):
    """base() (or `document`) with its words in exactly these of `hi`, `en` and `hi-Latn`, in this order."""
    result = _only(_with_hinglish(base() if document is None else document), languages)
    result["languages"] = list(languages)
    for item in result["providers"]:
        item["message_language"] = languages[-1]
    return result


def bina(**changes):
    """A second person with Asha's seller details (one seller, one receipt series)."""
    return provider("bina", names={"hi": "बीना जी", "en": "Bina ji"}, **changes)


def _payment(**changes):
    return _changed((("providers", 0, "payment"), provider()["payment"] | changes))


def _two(*people):
    document = base()
    document["providers"] = list(people)
    return document


REMINDER = {"whatsapp": False, "sms": False, "email": True}


def every_new_member():
    """One document with every member chunk 04 adds, so each single change to it is judged alike by both sides."""
    document = in_languages(*THREE, document=_two(provider(payment=provider()["payment"] | {"direct": True,
                                                                                               "account": "website"}),
                                                  bina(payment=provider()["payment"] | {"online": False, "direct": True,
                                                                                          "account": "own"})))
    document |= {"lookup": "code", "ages": {"asked": True, "adult_from": 18}}
    document["messages"] |= {"reminder_hours_before": 24}
    document["messages"]["grid"]["booking_reminder"] = dict(REMINDER)
    return document


CATALOGUE_THREE = in_languages(*THREE, document=base() | {
    "site_catalogue": [{"key": "online-classes", "group": "booking", "on": True, "off_text": None,
                        "label": {"hi": "ऑनलाइन कक्षाएँ", "en": "Online classes"}}],
    "reviews": [{"id": "first-visit", "name": "Ritu S.", "place": "Example town", "stars": 5, "shown": True,
                 "text": {"hi": "बहुत अच्छी और साफ़ सलाह मिली।", "en": "Clear and kind advice, thank you."}}]})
C4_VALID = (
    ("c4-three-languages", in_languages(*THREE), "Hinglish is `hi-Latn` (RD-95): every words map carries it."),
    ("c4-hinglish-only", in_languages("hi-Latn"), None),
    ("c4-english-and-hinglish", in_languages("en", "hi-Latn"), None),
    ("c4-three-languages-catalogue-and-reviews", CATALOGUE_THREE, None),
    ("c4-payment-both-routes", _payment(direct=True), "RD-88: the visitor may pay online now or at the visit."),
    ("c4-payment-direct-only", _payment(online=False, direct=True), None),
    ("c4-payment-online-only", _payment(direct=False), None),
    ("c4-payment-own-account", _payment(account="own"), None),
    ("c4-payment-website-account", _two(provider(payment=provider()["payment"] | {"account": "website"}),
                                        bina(payment=provider()["payment"] | {"account": "website"})),
     "RD-90: two people paid into the website's one account."),
    ("c4-shared-prefix-one-seller", _two(provider(), bina()),
     "RD-90: one receipt prefix for two people is one seller's one series, allowed while the seller details are equal."),
    ("c4-lookup-code", base() | {"lookup": "code"}, None),
    ("c4-lookup-name-phone", base() | {"lookup": "name_phone"}, None),
    ("c4-ages-asked", base() | {"ages": {"asked": True, "adult_from": 18}}, None),
    ("c4-ages-lowest", base() | {"ages": {"asked": False, "adult_from": 12}}, None),
    ("c4-ages-highest", base() | {"ages": {"asked": True, "adult_from": 21}}, None),
    ("c4-reminder-email-only", _changed((("messages", "grid", "booking_reminder"), dict(REMINDER))), None),
    ("c4-reminder-hours-lowest", _changed((("messages", "reminder_hours_before"), 2)), None),
    ("c4-reminder-hours-highest", _changed((("messages", "reminder_hours_before"), 72)), None),
    ("c4-every-new-member", every_new_member(), None),
)
C4_REFUSED = [
    ("c4-direct-per-phone-removed", "settings", ("direct_per_phone",), 2),
    ("c4-languages-hinglish-lower-case", "languages", ("languages",), ["hi", "hi-latn"]),
    ("c4-languages-hinglish-duplicate", "languages", ("languages",), ["hi-Latn", "hi-Latn"]),
    ("c4-languages-four", "languages", ("languages",), ["hi", "en", "hi-Latn", "ta"]),
    ("c4-message-language-hinglish-not-listed", "message_language", ("providers", 0, "message_language"), "hi-Latn"),
    ("c4-payment-direct-not-boolean", "payment", ("providers", 0, "payment", "direct"), "yes"),
    ("c4-payment-direct-null", "payment", ("providers", 0, "payment", "direct"), None),
    ("c4-payment-account-unknown", "payment", ("providers", 0, "payment", "account"), "shared"),
    ("c4-payment-account-not-text", "payment", ("providers", 0, "payment", "account"), True),
    ("c4-payment-account-null", "payment", ("providers", 0, "payment", "account"), None),
    ("c4-lookup-unknown", "lookup", ("lookup",), "email"),
    ("c4-lookup-not-text", "lookup", ("lookup",), ["code"]),
    ("c4-lookup-null", "lookup", ("lookup",), None),
    ("c4-ages-not-an-object", "ages", ("ages",), True),
    ("c4-ages-adult-from-eleven", "ages", ("ages",), {"asked": True, "adult_from": 11}),
    ("c4-ages-adult-from-twenty-two", "ages", ("ages",), {"asked": True, "adult_from": 22}),
    ("c4-ages-adult-from-text", "ages", ("ages",), {"asked": True, "adult_from": "18"}),
    ("c4-ages-asked-not-boolean", "ages", ("ages",), {"asked": 1, "adult_from": 18}),
    ("c4-ages-missing-asked", "ages", ("ages",), {"adult_from": 18}),
    ("c4-ages-unknown-key", "ages", ("ages",), {"asked": True, "adult_from": 18, "guardian": True}),
    ("c4-reminder-row-missing-channel", "messages", ("messages", "grid", "booking_reminder"), {"sms": False, "email": True}),
    ("c4-reminder-row-unknown-channel", "messages", ("messages", "grid", "booking_reminder"), REMINDER | {"fax": True}),
    ("c4-reminder-row-not-boolean", "messages", ("messages", "grid", "booking_reminder"), REMINDER | {"email": "on"}),
    ("c4-grid-unknown-row", "messages", ("messages", "grid", "booking_reminders"), dict(REMINDER)),
    ("c4-reminder-hours-one", "messages", ("messages", "reminder_hours_before"), 1),
    ("c4-reminder-hours-seventy-three", "messages", ("messages", "reminder_hours_before"), 73),
    ("c4-reminder-hours-text", "messages", ("messages", "reminder_hours_before"), "24"),
    ("c4-reminder-hours-null", "messages", ("messages", "reminder_hours_before"), None),
    ("c4-reminder-hours-fraction", "settings", ("messages", "reminder_hours_before"), 24.5),
]


def _without(document, path):
    return _set(deepcopy(document), path, MISSING)


C4_BUILT = (
    ("c4-payment-neither-route", "payment", _payment(online=False, direct=False)),
    ("c4-names-missing-hinglish", "names", _without(in_languages(*THREE), ("providers", 0, "names", "hi-Latn"))),
    ("c4-provider-word-missing-hinglish", "provider_word", _without(in_languages(*THREE), ("provider_word", "hi-Latn"))),
    ("c4-direct-note-missing-hinglish", "direct_note",
     _without(in_languages(*THREE), ("providers", 0, "payment", "direct_note", "hi-Latn"))),
    ("c4-seller-legal-name-missing-hinglish", "seller",
     _without(in_languages(*THREE), ("providers", 0, "seller", "legal_name", "hi-Latn"))),
    ("c4-hinglish-only-with-hindi-names", "names",
     _set(in_languages("hi-Latn"), ("providers", 0, "names"), {"hi": "आशा जी"})),
    ("c4-catalogue-label-missing-hinglish", "site_catalogue",
     _without(CATALOGUE_THREE, ("site_catalogue", 0, "label", "hi-Latn"))),
    ("c4-shared-prefix-different-seller", "receipt_prefix",
     _two(provider(), bina(seller=seller(legal_name={"hi": "बीना शर्मा", "en": "Bina Sharma"})))),
    ("c4-shared-prefix-different-gstin", "receipt_prefix", _two(provider(), bina(seller=seller(gstin="27ABCDE1234F1Z5")))),
    ("c4-shared-prefix-archived-person", "receipt_prefix",
     _two(provider(), bina(status="archived", shown=False, seller=seller(email="bina@example.test")))),
)


def _rendered(document):
    return (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def _entry(name, kind, field=None, sql=None, stage="validator", note=None):
    rule = name.split("-", 1)[0].upper()
    accepted = field is None
    entry = {"file": f"{kind}-{name}.json", "rule": rule, "python": "accept" if accepted else "refuse",
             "sql": sql or ("accept" if accepted else "refuse"), "sql_stage": stage}
    if not accepted:
        entry["python_field"] = field
    if note:
        entry["note"] = note
    return entry


def _measured(entry, document):
    return entry | {"canonical_bytes": len(compact(document)), "jsonb_text_bytes": jsonb_text_size(document)}


def _raw_case(name, old, new):
    if old is None:
        return new.encode("utf-8")
    text = _rendered(base()).decode("utf-8")
    if text.count(old) != 1:
        raise ValueError(name)
    return text.replace(old, new).encode("utf-8")


def _valid_cases():
    for name, document, note in VALID:
        if name == "s9-largest-realistic":
            yield _measured(_entry(name, "valid"), document), compact(document)
        else:
            yield _entry(name, "valid", note=note), _rendered(document)
    for name, document, note in C4_VALID:
        yield _entry(name, "valid", note=note), _rendered(document)
    gap = between_measures()
    note = ("Python accepts and SQL refuses: each side keeps today's measure (S9). Python counts compact canonical "
            "bytes; SQL counts jsonb text, which adds a space after every comma and colon. The database is the judge.")
    yield _measured(_entry("s9-size-between-the-two-measures", "valid", sql="refuse", note=note), gap), compact(gap)


def _invalid_cases():
    for key in base():
        if key != "appointment_changes":
            field = "version" if key == "version" else "settings"
            yield _entry(f"s1-missing-{key.replace('_', '-')}", "invalid", field), _rendered(_changed(((key,), MISSING)))
    for name, field, path, value in REFUSED:
        yield _entry(name, "invalid", field), _rendered(_changed((path, value)))
    for name, field, document in BUILT:
        yield _entry(name, "invalid", field), _rendered(document)
    for name, old, new, note in RAW:
        field = "version" if name == "s1-not-an-object" else "control_characters" if name == "s2-control-nul" else "settings"
        stage = "cast" if name in CAST_REFUSED else "validator"
        yield _entry(name, "invalid", field, stage=stage, note=note), _raw_case(name, old, new)
    for name, old, new, note in PYTHON_ONLY:
        yield _entry(name, "invalid", "settings", sql="accept", note=note), _raw_case(name, old, new)
    for name, field, path, value in C4_REFUSED:
        yield _entry(name, "invalid", field), _rendered(_changed((path, value)))
    for name, field, document in C4_BUILT:
        yield _entry(name, "invalid", field), _rendered(document)
    big = over_ceiling()
    yield _measured(_entry("s9-over-the-ceiling", "invalid", "settings"), big), compact(big)


STATIC = _entry("spec-example", "valid") | {"rule": "S1-S8", "note": "The example of the specification, section 2, word for word, "
                                           "with the members S4 and S5 have required since 052 and 054: the three `messages` "
                                           "keys, her `message_language` and her `seller`."}


def build():
    """Every generated file and the manifest, as {file name: bytes}."""
    cases = [STATIC]
    files = {}
    for entry, content in (*_valid_cases(), *_invalid_cases()):
        cases.append(entry)
        files[entry["file"]] = content
    manifest = {
        "contract": 1,
        "ceiling_bytes": MAX_DOCUMENT_BYTES,
        "how_to_run": "Each file is one whole settings document. Read the raw text: Python runs "
                      "BusinessSettings.parse(decode(bytes)); SQL runs validate_business(text::jsonb). `python` and "
                      "`sql` give each side's expected answer, and they differ only where `note` says why.",
        "naming": "valid-<rule>-<what>.json and invalid-<rule>-<what>.json; each invalid file breaks exactly one rule.",
        "sql_stage": "validator: validate_business must answer. cast: the text cannot become jsonb, so the cast "
                     "error is the refusal and the harness must count it as one.",
        "not_judged_here": "Status moves, ids never removed or reused, completeness from her own row and one-way "
                           "versions need a previous document or database rows, so the save judges them (S5, S6, S7, S12).",
        "shared_rules_for_sql": {
            "edge_whitespace": "A word with whitespace at either end is refused, as Python's str.strip() sees it, "
                               "which includes U+00A0. btrim alone does not.",
            "control_characters": "U+0000-U+001F and U+007F-U+009F in every string. U+200C and U+200D stay allowed.",
            "direct_note": "One pattern on both sides, settings.py DIRECT_NOTE_RULE and direct_note_pattern(): refuse @ "
                           "(also U+FE6B and U+FF20), http and www. in any case, and a run of 7 or more Unicode decimal "
                           "digits. Only a Latin or Devanagari letter ends a run; anything else may sit between digits.",
            "map_address": "Python's host rule (DNS in settings.py) and SQL's regular expression both apply in format 3.",
        },
        "cases": sorted(cases, key=lambda entry: entry["file"]),
    }
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    return files


def main():
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, content in build().items():
        (FOLDER / name).write_bytes(content)


if __name__ == "__main__":
    main()
