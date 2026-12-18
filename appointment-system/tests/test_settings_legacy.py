"""G2 in Python: the legacy provider id `default` (contract `docs/format-3-gains.md` §4), read from the shared vectors
`tests/fixtures/format-3-gains/default.json` that the database's tests read too (test_sql_converted_sites.py)."""
import json
import unittest
from copy import deepcopy

from appointment_system.errors import Rejected
from appointment_system.settings import BusinessSettings
from appointment_system.settings_legacy import LEGACY_PROVIDER, default_allowed, installation_replacement, lists_default

from tools.format3 import legacy
from .fixtures import business
from .format_3_gains_default import FILE, build, documents, version_2
from . import format_3_gains_installation as installations

VECTORS = json.loads(FILE.read_text(encoding="utf-8"))


def accepts(document, **flags):
    try:
        BusinessSettings.parse(document, **flags)
    except Rejected as refusal:
        # The field a refusal names (settings.py's `invalid(field)`), or its code when it names none.
        return refusal.fields[0] if refusal.fields else refusal.code
    return "accept"


class SharedVectors(unittest.TestCase):
    def test_the_file_is_the_builder_s_output(self):
        self.assertEqual(FILE.read_bytes(), build())

    def test_every_case_gets_its_answer_from_the_rule_and_the_parser(self):
        self.assertEqual(len(VECTORS["cases"]), len(VECTORS["saved"]) * len(VECTORS["new"]))
        for case in VECTORS["cases"]:
            saved, new = VECTORS["saved"][case["saved"]], VECTORS["new"][case["new"]]
            with self.subTest(saved=case["saved"], new=case["new"]):
                allowed = default_allowed(saved, new)
                self.assertEqual(allowed, case["allowed"])
                answer = accepts(new, allow_default=allowed)
                self.assertEqual("accept" if answer == "accept" else "refuse", case["python"])
                if case["python"] == "refuse":
                    self.assertEqual(answer, "provider_id")

    def test_both_layers_are_expected_to_agree_on_every_case(self):
        self.assertTrue(all(case["python"] == case["sql"] for case in VECTORS["cases"]))
        # Both answers occur, for each new document that lists `default`.
        for new in ("only-default", "default-and-another"):
            self.assertEqual({case["python"] for case in VECTORS["cases"] if case["new"] == new}, {"accept", "refuse"})


class TheRule(unittest.TestCase):
    def test_only_a_saved_version_1_document_or_a_format_3_one_listing_default_allows_it(self):
        new = documents()["only-default"]
        self.assertTrue(default_allowed(business(), new))
        self.assertTrue(default_allowed(new, new))
        for saved in (None, version_2(), documents()["without-default"], [], "1", 1):
            with self.subTest(saved=str(saved)[:40]):
                self.assertFalse(default_allowed(saved, new))

    def test_the_version_must_be_a_whole_number(self):
        new = documents()["only-default"]
        for version in (True, 1.0, "1", None):
            with self.subTest(version=version):
                self.assertFalse(default_allowed(dict(business(), version=version), new))
        self.assertFalse(default_allowed(dict(new, version=3.0), new))

    def test_only_a_format_3_new_document_can_be_allowed(self):
        saved = business()
        for new in (business(), version_2(), dict(documents()["only-default"], version=True), [], None):
            with self.subTest(new=str(new)[:40]):
                self.assertFalse(default_allowed(saved, new))

    def test_a_saved_list_names_default_only_as_a_provider_object_s_id(self):
        self.assertEqual(LEGACY_PROVIDER, "default")
        self.assertTrue(lists_default({"providers": [{"id": "x"}, {"id": "default"}]}))
        for document in ({"providers": ["default"]}, {"providers": {"id": "default"}}, {"providers": [{"name": "default"}]},
                         {}, [], None, {"providers": [{"id": "Default"}]}):
            with self.subTest(document=document):
                self.assertFalse(lists_default(document))


class TheParser(unittest.TestCase):
    def test_parsing_refuses_default_unless_told_otherwise(self):
        for name in ("only-default", "default-and-another"):
            with self.subTest(name):
                document = documents()[name]
                self.assertEqual(accepts(document), "provider_id")
                self.assertEqual(accepts(document, allow_default=False), "provider_id")
                # A loader of the saved document (the database accepted it): `allow_default=True`.
                self.assertEqual(accepts(document, allow_default=True), "accept")
                self.assertEqual(BusinessSettings.parse(document, allow_default=True).document, document)

    def test_the_flag_changes_nothing_else(self):
        self.assertEqual(accepts(documents()["without-default"], allow_default=True), "accept")
        # Chunk 03 (plan section 8.1, J10): the flag opens nothing for versions 1 and 2, which the engine refuses
        # whole; version 2's own rule (a resource `default` stays refused) is the move's reader's.
        self.assertEqual(accepts(business(), allow_default=True), "settings_version_not_supported")
        spec = version_2()
        spec["resources"][0]["id"] = "default"
        spec["services"] = [dict(service, resource_id="default") for service in spec["services"]]
        self.assertEqual(accepts(spec, allow_default=True), "settings_version_not_supported")
        with self.assertRaises(Rejected) as refused:
            legacy.parse(spec)
        self.assertEqual(refused.exception.fields, ("resources",))
        # Every other provider rule still holds for `default`.
        broken = deepcopy(documents()["only-default"])
        broken["providers"][0]["status"] = "paused"
        self.assertEqual(accepts(broken, allow_default=True), "status")


class InstallationReplacement(unittest.TestCase):
    """The move's replacement of the stored installation (066 operator_replace_installation), from the shared vectors
    the database's tests read too."""

    def setUp(self):
        self.vectors = json.loads(installations.FILE.read_text(encoding="utf-8"))

    def test_the_file_is_the_builder_s_output(self):
        self.assertEqual(installations.FILE.read_bytes(), installations.build())

    def test_every_case_gets_its_answer(self):
        for case in self.vectors["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(installation_replacement(self.vectors["stored"], case["old"], case["new"]), case["python"])
                # The two sides differ only in how exactly a refusal is named, and only where the case says so.
                if case["python"] != case["sql"]:
                    self.assertEqual((case["python"], "note" in case), ("invalid installation settings", True))

    def test_what_only_the_stored_copy_decides(self):
        stored = installations.stored()
        self.assertEqual(installation_replacement(None, stored, installations.changed(label="Moved")), "installation is missing")
        mapped = installations.changed(resource_notifications={"first": "first@example.test"},
                                       resource_calendars={"first": "first@example.test"})
        self.assertEqual(installation_replacement(mapped, mapped, stored),
                         "calendar mappings must match existing resources and preserve saved owners")
        self.assertEqual(installation_replacement(stored, stored, mapped),
                         "calendar mappings must match existing resources and preserve saved owners")


if __name__ == "__main__":
    unittest.main()
