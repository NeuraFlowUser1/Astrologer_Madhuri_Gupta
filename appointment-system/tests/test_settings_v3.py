"""Format 3 through the Python parser; the same files later run through the SQL validator."""

import json
from pathlib import Path
import re
import unicodedata
import unittest
from unittest.mock import patch

from appointment_system import configuration
from appointment_system.errors import Rejected
from appointment_system.serialization import MAX_DOCUMENT_BYTES, canonical, decode
from appointment_system.settings import (BusinessSettings, DIGIT_ZEROS, FORBIDDEN_IN_DIRECT_NOTE,
                                         canonical_business_contacts, provider_profile)
from tools.format3 import legacy
from .fixtures import business, installation
from .settings_v3_cases import FOLDER, base, build, compact, jsonb_text_size, largest, over_ceiling

MANIFEST = json.loads((FOLDER / "manifest.json").read_text(encoding="utf-8"))
CASES = {entry["file"]: entry for entry in MANIFEST["cases"]}
HAND_WRITTEN = {"valid-spec-example.json"}


def version_2():
    document = business() | {"version": 2, "meeting": "in_person", "display_duration": True,
                             "payment_methods": ["at_clinic"],
                             "location": {"name": "Office", "address": "Road", "maps_url": "https://maps.example.test/a"},
                             "resources": [{"id": "room", "name": "Room", "weekly_windows": [
                                 {"weekday": 0, "start": "10:00", "end": "12:00", "start_grace_minutes": 0, "extra_starts": []}]}]}
    del document["weekly_windows"]
    document["services"][0]["resource_id"] = "room"
    return document


def answer(raw):
    try:
        BusinessSettings.parse(decode(raw))
    except Rejected as error:
        return "refuse", error.fields[0]
    return "accept", None


class SharedFixtures(unittest.TestCase):
    def test_every_file_gets_its_listed_answer_for_its_listed_reason(self):
        for name, entry in CASES.items():
            with self.subTest(name=name):
                expected = entry["python"], entry.get("python_field")
                self.assertEqual(answer((FOLDER / name).read_bytes()), expected)

    def test_folder_manifest_and_builder_agree(self):
        built = build()
        on_disk = {path.name for path in FOLDER.iterdir()}
        self.assertEqual(on_disk, set(built) | HAND_WRITTEN)
        self.assertEqual(set(CASES) | {"manifest.json"}, on_disk)
        for name, content in built.items():
            with self.subTest(name=name):
                self.assertEqual((FOLDER / name).read_bytes(), content)

    def test_names_follow_the_convention_and_carry_their_rule(self):
        for name, entry in CASES.items():
            with self.subTest(name=name):
                # Chunk 04 (build map 11 section 3.1): lane S's vectors carry the rule `c4`.
                match = re.fullmatch(r"(valid|invalid)-(s[1-9]|c4|spec)-[a-z0-9-]+\.json", name)
                self.assertIsNotNone(match)
                self.assertEqual(match[1] == "valid", entry["python"] == "accept")
                if match[2] != "spec":
                    self.assertEqual(entry["rule"], match[2].upper())

    def test_each_rule_has_valid_and_invalid_cases(self):
        rules = {f"S{number}" for number in range(1, 10)} | {"C4"}
        for prefix in ("valid", "invalid"):
            self.assertEqual({entry["rule"] for name, entry in CASES.items() if name.startswith(prefix + "-")} & rules, rules)

    def test_only_explained_cases_differ_between_the_two_sides(self):
        differing = {name: entry for name, entry in CASES.items() if entry["python"] != entry["sql"]}
        self.assertEqual(set(differing), {"invalid-s1-duplicate-key.json", "invalid-s1-exponent-number.json",
                                          "valid-s9-size-between-the-two-measures.json"})
        for entry in differing.values():
            self.assertIn("note", entry)
        stages = {name for name, entry in CASES.items() if entry["sql_stage"] == "cast"}
        self.assertEqual(stages, {"invalid-s2-control-nul.json", "invalid-s2-broken-text.json"})

    def test_the_c4_vectors_cover_every_new_member_both_ways(self):
        """Build map 11 section 3.1: each member chunk 04 adds or removes has accepted and refused files, under the field
        Python names (RD-88 to RD-95)."""
        c4 = {name: entry for name, entry in CASES.items() if entry["rule"] == "C4"}
        refused = {entry["python_field"] for entry in c4.values() if entry["python"] == "refuse"}
        self.assertLessEqual({"languages", "names", "provider_word", "direct_note", "seller", "message_language",
                              "site_catalogue", "payment", "receipt_prefix", "settings", "lookup", "ages", "messages"},
                             refused)
        accepted = {name for name, entry in c4.items() if entry["python"] == "accept"}
        for topic in ("three-languages", "hinglish-only", "payment-both-routes", "payment-direct-only",
                      "payment-website-account", "shared-prefix-one-seller", "lookup-code", "ages-asked",
                      "reminder-email-only", "reminder-hours-lowest", "every-new-member"):
            self.assertIn(f"valid-c4-{topic}.json", accepted)
        self.assertTrue(all(entry["sql"] == entry["python"] for entry in c4.values()))

    def test_a_document_carrying_direct_per_phone_is_refused_whatever_its_value(self):
        # Chunk 04 (RD-89, plan A2): the per-number limit is gone, so the member itself is unknown: before 076 a value
        # of 1-10 was accepted here.
        for value in (1, 2, 10, 0, None, "2", True):
            document = base() | {"direct_per_phone": value}
            with self.subTest(value=value), self.assertRaises(Rejected) as refused:
                BusinessSettings.parse(document)
            self.assertEqual(refused.exception.fields, ("settings",))

    def test_the_document_every_invalid_case_starts_from_is_valid(self):
        self.assertEqual(BusinessSettings.parse(base()).document, base())

    def test_realistic_largest_document_fits_every_measure(self):
        raw = (FOLDER / "valid-s9-largest-realistic.json").read_bytes()
        document = decode(raw)
        self.assertEqual((len(document["providers"]), len(document["services"]), len(document["offers"])), (50, 200, 50))
        self.assertEqual(document, largest())
        self.assertLess(len(raw), MAX_DOCUMENT_BYTES)
        self.assertLess(len(canonical(document)), MAX_DOCUMENT_BYTES)
        self.assertLess(jsonb_text_size(document), MAX_DOCUMENT_BYTES)
        entry = CASES["valid-s9-largest-realistic.json"]
        self.assertEqual((entry["canonical_bytes"], entry["jsonb_text_bytes"]), (len(raw), jsonb_text_size(document)))
        self.assertEqual({item["provider_id"] for item in document["services"]}, {item["id"] for item in document["providers"]})
        self.assertTrue(all(len(offer["teachers"]) == 5 for offer in document["offers"]))

    def test_over_the_ceiling_is_refused_for_its_size_alone(self):
        # The plain refusal: every caller measures first (canonical_business_contacts), so a named size
        # refusal here could never reach the owner (review P1-R4). The database names it (S9).
        document = over_ceiling()
        self.assertGreater(len(compact(document)), MAX_DOCUMENT_BYTES)
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse(document)
        self.assertEqual(refused.exception.fields, ("settings",))
        document["services"] = document["services"][:50]
        self.assertEqual(BusinessSettings.parse(document).version, 3)

    def test_the_gap_between_the_measures_is_what_the_manifest_says(self):
        document = decode((FOLDER / "valid-s9-size-between-the-two-measures.json").read_bytes())
        self.assertLessEqual(len(canonical(document)), MAX_DOCUMENT_BYTES)
        self.assertGreater(jsonb_text_size(document), MAX_DOCUMENT_BYTES)


class Refusals(unittest.TestCase):
    def rejected(self, document, field, parser=BusinessSettings.parse):
        with self.assertRaises(Rejected) as refused:
            parser(document)
        self.assertEqual(refused.exception.fields, (field,))

    def older_rejected(self, document, field):
        """Chunk 03 (J10): a version 1/2 rule is the move's reader's (`tools/format3/legacy.py`); the engine refuses
        the whole document first (`settings_version_not_supported`)."""
        self.rejected(document, field, legacy.parse)
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse(document)
        self.assertEqual((refused.exception.code, refused.exception.status), ("settings_version_not_supported", 422))


class Parser(Refusals):
    def test_saved_result_is_frozen_and_keeps_every_field(self):
        source = base()
        saved = BusinessSettings.parse(source)
        source["providers"][0]["shown"] = False
        read = saved.document
        read["services"].clear()
        self.assertEqual(saved.document, base())
        self.assertEqual(saved.version, 3)
        self.assertEqual(saved.encoded, canonical(base()))
        self.assertEqual(BusinessSettings.parse(saved.document).encoded, saved.encoded)

    def test_every_top_level_key_is_required_except_appointment_changes(self):
        for key in base():
            document = base()
            del document[key]
            if key == "appointment_changes":
                self.assertNotIn(key, BusinessSettings.parse(document).document)
            else:
                self.rejected(document, "version" if key == "version" else "settings")

    def test_documents_that_are_not_objects_are_refused_cleanly(self):
        for document in ([], "3", 3, None, True):
            self.rejected(document, "version")

    def test_size_refusal_is_the_plain_one_for_every_version(self):
        oversized = "x" * MAX_DOCUMENT_BYTES
        self.rejected({"version": 3, "note": oversized}, "settings")
        self.rejected({"version": 2, "note": oversized}, "settings")
        self.rejected({"note": oversized}, "settings")
        self.rejected(["x" * MAX_DOCUMENT_BYTES], "settings")

    def test_unserialisable_format_3_values_get_the_plain_refusal(self):
        self.rejected({"version": 3, "value": 1.5}, "settings")
        self.rejected({"version": 3, "value": object()}, "settings")
        self.rejected({"version": 3, 7: "not a text key"}, "settings")
        self.rejected({"version": 3, "value": "\ud800"}, "settings")
        nested = current = []
        for _ in range(100000):
            current.append([])
            current = current[0]
        self.rejected({"version": 3, "value": nested}, "settings")

    def test_direct_note_refusals_match_only_what_the_rule_names(self):
        for note in ("a@b", "HTTP", "hTtPs", "WWW.", "1234567", "1 2 3 4 5 6 7", "1-2-3-4-5-6-7", "12 --  34-567",
                     "१२३४५६७", "१२ ३४-५६७", "12३४५६7", "phone 98765 43210", "00000000", "1,2,3,4,5,6,7", "1.2.3.4.5.6.7",
                     "98765.43210", "(98765) 43210", "98765/43210", "98765\u00a043210", "98765\u201343210"):
            self.assertIsNotNone(FORBIDDEN_IN_DIRECT_NOTE.search(note), note)
        for note in ("www", "123456", "12 34 56", "१२३४५६", "ht tp", "12345 x 67890", "hours 10-12", "१२३४ से ५६७८"):
            self.assertIsNone(FORBIDDEN_IN_DIRECT_NOTE.search(note), note)

    def test_every_unicode_decimal_digit_counts_towards_a_run(self):
        digits = [code for code in range(0x110000) if unicodedata.category(chr(code)) == "Nd"]
        self.assertEqual(sorted(zero + step for zero in DIGIT_ZEROS for step in range(10)), digits)
        for zero in DIGIT_ZEROS:
            self.assertIsNotNone(FORBIDDEN_IN_DIRECT_NOTE.search(chr(zero) * 7), hex(zero))
            self.assertIsNone(FORBIDDEN_IN_DIRECT_NOTE.search(chr(zero) * 6), hex(zero))

    def test_a_fullwidth_or_small_at_sign_is_still_one(self):
        for note in ("sudha\uff20okhdfc", "sudha\ufe6bokhdfc"):
            self.assertIsNotNone(FORBIDDEN_IN_DIRECT_NOTE.search(note), note)

    def test_a_control_character_in_a_key_is_refused_at_the_top_and_nested(self):
        # Chunk 03 (row T2-2): the check walked only a dict's values, so `{'hours\x07': []}` passed unchanged.
        for document in ({"hours\x07": []}, {"hours": [{"days\x00": "mon"}]}, {"note": "Asha ji", "a": {"b\nc": 1}}):
            with self.subTest(document=document):
                with self.assertRaises(Rejected) as refused:
                    provider_profile(document)
                self.assertEqual(refused.exception.fields, ("control_characters",))
        document = base()
        document["services"][0]["questions\x07"] = []
        with self.assertRaises(Rejected) as refused:
            BusinessSettings.parse(document)
        self.assertEqual(refused.exception.fields, ("control_characters",))

    def test_a_note_never_depends_on_how_a_locale_folds_case(self):
        self.assertIsNone(FORBIDDEN_IN_DIRECT_NOTE.search("\u212a\u017f"))
        self.assertIsNotNone(FORBIDDEN_IN_DIRECT_NOTE.search("123\u212a4567"))

    def test_her_row_must_be_plain_json_with_no_control_character_before_the_database_sees_it(self):
        self.assertEqual(provider_profile({"hours": [], "note": "Asha ji"}), {"hours": [], "note": "Asha ji"})
        for document in ({"note": "Asha\u0000ji"}, {"note": "Asha\nji"}, {"value": 1.5}, {"note": "\ud800"}):
            with self.assertRaises(Rejected):
                provider_profile(document)

    def test_every_migration_after_the_frozen_ones_is_plain_ascii_and_needs_no_connection_encoding(self):
        # The one exemption: migrations 001-060 are frozen and can never be edited (decision RD-34), and some of them
        # already hold a non-ASCII character in a comment (041 line 325, a section sign). Every later migration is
        # checked, whole, as 041 itself was before RD-34 froze it.
        folder = Path(__file__).parents[1] / "engine/appointment_system/migrations"
        checked = sorted(path for path in folder.glob("*.sql") if int(path.name[:3]) > 60)
        self.assertLessEqual({61, 62, 63, 64}, {int(path.name[:3]) for path in checked})
        for migration in checked:
            with self.subTest(migration=migration.name):
                text = migration.read_bytes()
                self.assertTrue(text.isascii(), sorted({character for character in text.decode("utf-8")
                                                        if not character.isascii()}))

    def test_refused_list_fields_never_crash_on_unhashable_values(self):
        for path, value in ((("meeting",), {}), (("providers", 0, "cancellation", "rule"), []),
                            (("services", 0, "pricing", "kind"), {}), (("appointment_changes",), [])):
            document = base()
            target = document
            for step in path[:-1]:
                target = target[step]
            target[path[-1]] = value
            with self.assertRaises(Rejected):
                BusinessSettings.parse(document)

    def test_ids_need_only_be_unique_inside_their_own_list(self):
        document = base()
        document["services"][0]["id"] = "asha"
        document["offers"][0]["id"] = "asha"
        self.assertEqual(BusinessSettings.parse(document).version, 3)

    def test_earlier_versions_do_not_borrow_format_3_keys(self):
        for document in (business(), version_2()):
            self.assertEqual(legacy.parse(document)["version"], document["version"])
            self.older_rejected(document | {"languages": ["hi"]}, "settings")
        self.older_rejected(version_2() | {"appointment_changes": "free"}, "appointment_changes")
        # The move's reader reads versions 1 and 2 only (the engine reads format 3).
        self.rejected(base(), "version", legacy.parse)
        for value in (0, 4, "2", None):
            self.rejected(business() | {"version": value}, "version", legacy.parse)
        self.rejected([], "version", legacy.parse)


class EarlierFormats(Refusals):
    """The checks format 3 now shares still guard version 2 exactly as before."""

    def window(self, **changes):
        return {"weekday": 0, "start": "10:00", "end": "12:00", "start_grace_minutes": 0, "extra_starts": []} | changes

    def resource(self, **changes):
        return {"id": "room", "name": "Room", "weekly_windows": [self.window()]} | changes

    def test_version_2_refusals(self):
        online = {"meeting": "google_meet", "location": None, "payment_methods": ["online"]}
        for changes, field in (({"resources": []}, "resources"), ({"payment_methods": []}, "payment_methods"),
                               ({"display_duration": 1}, "display_duration"), ({"meeting": "phone"}, "meeting"),
                               ({"meeting": "google_meet", "location": None}, "payment_methods"),
                               (online | {"location": {"name": "Office"}}, "location"),
                               ({"location": {"name": "Office", "address": "Road", "maps_url": "http://maps.example.test/a"}}, "location"),
                               ({"location": {"name": "Office", "address": "Road", "maps_url": "https://maps.example.test:bad/a"}}, "location"),
                               ({"resources": [self.resource(id="default")]}, "resources"),
                               ({"resources": [self.resource(), self.resource()]}, "resources"),
                               ({"resources": [self.resource(weekly_windows=[])]}, "weekly_windows"),
                               ({"resources": [self.resource(weekly_windows=[self.window(start="12:00")])]}, "weekly_windows"),
                               ({"resources": [self.resource(weekly_windows=[self.window(extra_starts=["13:00"])])]}, "weekly_windows"),
                               ({"resources": [self.resource(weekly_windows=[self.window(), self.window()])]}, "weekly_windows"),
                               ({"services": {}}, "services")):
            with self.subTest(changes=changes):
                self.older_rejected(version_2() | changes, field)
        document = version_2()
        document["services"][0]["resource_id"] = "nobody"
        self.older_rejected(document, "resource_id")

    def test_version_2_stays_accepted_online_and_with_two_sorted_windows(self):
        document = version_2() | {"meeting": "google_meet", "location": None, "payment_methods": ["online"]}
        document["resources"][0]["weekly_windows"] = [self.window(start="14:00", end="15:00", extra_starts=["14:30"]), self.window()]
        saved = legacy.parse(document)
        self.assertEqual([item["start"] for item in saved["resources"][0]["weekly_windows"]], ["10:00", "14:00"])


class EarlierConsumers(unittest.TestCase):
    """Code written for versions 1 and 2 never reads a format 3 document as if it were one of those."""

    def test_contact_order_step_accepts_format_3(self):
        document = base() | {"booking_verification": {"email": True, "sms": False}, "required_contacts": ["phone", "email"]}
        ordered = canonical_business_contacts(document)
        self.assertEqual(ordered["required_contacts"], ["email", "phone"])
        self.assertEqual(BusinessSettings.parse(ordered).version, 3)

    def test_private_calendars_with_format_3_are_judged_by_form_and_address_only(self):
        """Chunk 04 (D17): the database alone judges provider membership, against the saved document."""
        with patch.object(configuration, "_profile", None):
            self.assertEqual(configuration.configure(installation(), base()).initial_business.version, 3)
        # "meera" is not in the install-time document: she was added later by a save.
        declared = {"asha": "asha@example.test", "meera": "meera@example.test"}
        calendars = installation() | {"resource_notifications": dict(declared), "resource_calendars": dict(declared)}
        with patch.object(configuration, "_profile", None):
            self.assertEqual(configuration.configure(calendars, base()).facts()["resource_calendars"], declared)
        for notifications, mapped in (({"meera": "meera@example.test"}, {"meera": "other@example.test"}),
                                      ({"asha": "same@example.test", "meera": "same@example.test"},
                                       {"asha": "same@example.test", "meera": "same@example.test"}),
                                      ({"meera": "meera@example.test"}, {"meera": "MEERA@example.test"})):
            refused = installation() | {"resource_notifications": notifications, "resource_calendars": mapped}
            with self.subTest(mapped=mapped), patch.object(configuration, "_profile", None), \
                    self.assertRaises((ValueError, Rejected)):
                configuration.configure(refused, base())

