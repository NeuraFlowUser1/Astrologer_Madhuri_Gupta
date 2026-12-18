"""The shaped copies' conversions (plan chunk 02 section 11; build map 09 request C-T1), all invented.

The three shaped copies of `tests/fixtures/conversion/` (the one-provider Meet shape with six and with five services,
and the clinic shape) are converted with `tools.format3.convert.convert` and their outputs compared key for key:

- `shape(value)`: a value's shape (an object's members with their shapes, a list's elements' shapes merged, a scalar's
  type), with no value in it. `shapes.json` holds the expected shape of every input and output; the real-shapes check
  (outside the package) compares the websites' own files with the same function.
- The two one-provider copies differ only in their number of services; every service, price, length and window of the
  saved document comes through on the converted document and the provider's profile.
- With `BOOKING_SQL_TEST_TARGET`: the database layer accepts each converted document and each profile as the Python
  layer does (`validate_business_v3`, `settings_service_valid` through the document check) over the copy's own saved
  document, refuses the same document once a member the shape requires is taken away, and, like Python, refuses the
  legacy provider `default` over a format 3 document that does not list it.
"""
import json
import os
from pathlib import Path
import re
import unittest

from appointment_system.settings import BusinessSettings
from appointment_system.settings_legacy import default_allowed
from tools.format3.convert import convert

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'conversion'
SHAPES = ('one-provider-meet-six', 'one-provider-meet-five', 'clinic')
EXPECTED = FIXTURES / 'shapes.json'
DIGEST = re.compile(r'\.[0-9a-f]{12}$')


def shape(value):
    """The value's shape: members and types, never values. A list's elements are merged into one shape, and so are
    the members a pack names by their text's digest (`<template>.<channel>.<language>.<12 hex>`)."""
    if isinstance(value, dict):
        found, variants = {}, {}
        for key, item in sorted(value.items()):
            if DIGEST.search(key):
                # Several texts of one template part: every distinct shape among them, in a stable order.
                variants.setdefault(DIGEST.sub('.<digest>', key), set()).add(json.dumps(shape(item), sort_keys=True))
            else:
                found[key] = shape(item)
        for key, kinds in variants.items():
            found[key] = {'<variants>': [json.loads(kind) for kind in sorted(kinds)]}
        return dict(sorted(found.items()))
    if isinstance(value, list):
        merged = {}
        kinds = set()
        for item in value:
            found = shape(item)
            if isinstance(found, dict):
                for key, part in found.items():
                    merged.setdefault(key, part)
            else:
                kinds.add(json.dumps(found, sort_keys=True))
        return [merged] if merged else [json.loads(kind) for kind in sorted(kinds)]
    return 'null' if value is None else type(value).__name__


def compatible(first, second):
    """Two shapes agree member for member, where an optional fact one copy leaves out (`null`) matches any shape and
    an empty list matches any list."""
    if 'null' in (first, second) or ([] in (first, second) and isinstance(first, list) and isinstance(second, list)):
        return True
    if isinstance(first, dict) and isinstance(second, dict):
        return sorted(first) == sorted(second) and all(compatible(first[key], second[key]) for key in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(compatible(a, b) for a, b in zip(first, second))
    return first == second


def converted(name):
    fixture = json.loads((FIXTURES / (name + '.json')).read_text())
    result = convert(fixture['saved'], fixture['installation'], fixture['facts'], counts=fixture['counts'],
                     provider_login=fixture['provider_login'])
    return fixture, result


def shapes(name):
    fixture, result = converted(name)
    return {'saved': shape(fixture['saved']), 'installation': shape(fixture['installation']),
            'document': shape(result.document), 'profiles': shape(result.profiles), 'pack': shape(result.pack),
            'installation_changes': shape(result.installation_changes)}


class Shapes(unittest.TestCase):
    def test_every_copy_converts_to_its_recorded_shape_key_for_key(self):
        expected = json.loads(EXPECTED.read_text())
        self.assertEqual(sorted(expected), sorted(SHAPES))
        for name in SHAPES:
            with self.subTest(copy=name):
                found = shapes(name)
                for part in sorted(expected[name]):
                    self.assertEqual(found[part], expected[name][part], part)

    def test_the_two_one_provider_copies_have_one_shape(self):
        """They differ in their services' number and in the seller facts one copy leaves out (address, GSTIN)."""
        six, five = shapes('one-provider-meet-six'), shapes('one-provider-meet-five')
        for part in ('saved', 'document', 'profiles', 'pack', 'installation_changes'):
            self.assertTrue(compatible(six[part], five[part]), part)
        self.assertFalse(compatible(six['document'], shapes('clinic')['document']))

    def test_every_service_comes_through_with_its_price_and_length(self):
        for name in SHAPES:
            with self.subTest(copy=name):
                fixture, result = converted(name)
                saved = {s['id']: s for s in fixture['saved']['services']}
                document = {s['id']: s for s in result.document['services']}
                self.assertEqual(sorted(document), sorted(saved))
                for identifier, service in saved.items():
                    self.assertEqual(document[identifier]['pricing'], service['pricing'], identifier)
                    self.assertEqual(document[identifier]['duration_minutes'], service['duration_minutes'], identifier)
                    owner = service.get('resource_id', 'default')
                    self.assertEqual(document[identifier]['provider_id'], owner, identifier)
                providers = [p['id'] for p in result.document['providers']]
                self.assertEqual(sorted(result.profiles), sorted(providers))
                self.assertEqual(BusinessSettings.parse(result.document, allow_default=True).version, 3)

    def test_the_one_provider_copies_keep_one_provider_paid_online_meeting_on_meet(self):
        for name in SHAPES[:2]:
            with self.subTest(copy=name):
                _, result = converted(name)
                document = result.document
                self.assertEqual([p['id'] for p in document['providers']], ['default'])
                # One route keeps today's payment (chunk 04 A1: no `direct`; A3: her own account).
                self.assertEqual(sorted(document['providers'][0]['payment']), ['direct_note', 'online'])
                self.assertTrue(document['providers'][0]['payment']['online'])
                self.assertEqual(document['meeting'], 'google_meet')
                self.assertNotIn('direct_per_phone', document)

    def test_the_clinic_keeps_a_provider_per_doctor_with_both_routes_in_person(self):
        # Chunk 04 A1 (RD-78, RD-88): was "paid directly" (the route the facts kept); both routes are kept, on the
        # website's one account (A3). A2 (RD-80, RD-89): was `direct_per_phone: 10`; the member is gone.
        fixture, result = converted('clinic')
        document = result.document
        self.assertEqual([p['id'] for p in document['providers']], [r['id'] for r in fixture['saved']['resources']])
        self.assertEqual({(p['payment']['online'], p['payment']['direct'], p['payment']['account'])
                          for p in document['providers']}, {(True, True, 'website')})
        self.assertEqual((document['meeting'], document['location']), ('in_person', fixture['saved']['location']))
        self.assertNotIn('direct_per_phone', document)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class BothLayers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.checks.sql_target import SQLTarget
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()

    def valid(self, document, saved):
        """The database's check of `document` while `saved` is the website's saved document. Both layers let the
        legacy provider `default` through only while the saved document allows it (066's `settings_default_allowed`,
        Python's `settings_legacy.default_allowed`, G2), so the check is asked under a named saved document, never under
        whatever an earlier module left on the target (since chunk 03's lane VR that is a format 3 document without
        `default`, which turned the one-provider copies red). Arranged in one transaction and rolled back."""
        from appointment_system.serialization import fingerprint
        from tools.checks.sql_target import literal
        version = fingerprint(saved)
        return self.db.scalar(
            'BEGIN;INSERT INTO appointment_system.booking_policies(version,specification) VALUES(' + literal(version) + ',' +
            literal(saved) + '::jsonb) ON CONFLICT DO NOTHING;INSERT INTO appointment_system.intake_settings(policy_version) '
            'VALUES(' + literal(version) + ') ON CONFLICT(singleton) DO UPDATE SET policy_version=excluded.policy_version;'
            'SELECT appointment_system.validate_business_v3(' + literal(document) + '::jsonb);ROLLBACK;')

    def test_the_database_accepts_what_python_accepts_and_refuses_a_missing_member(self):
        # Over its own saved document, as the move's step 6 meets it (the one-provider copies are version 1, so their
        # `default` is allowed; the clinic is version 2 and has none).
        for name in SHAPES:
            with self.subTest(copy=name):
                fixture, result = converted(name)
                saved = fixture['saved']
                allowed = default_allowed(saved, result.document)
                self.assertEqual(BusinessSettings.parse(result.document, allow_default=allowed).version, 3)
                self.assertEqual(self.valid(result.document, saved), 't')
                for member in ('providers', 'services', 'site', 'messages'):
                    broken = {key: item for key, item in result.document.items() if key != member}
                    with self.assertRaises(ValueError):
                        BusinessSettings.parse(broken, allow_default=True)
                    self.assertEqual(self.valid(broken, saved), 'f', member)
                # Chunk 04 A2 (RD-80, RD-89): both layers refuse the converter's former `direct_per_phone`.
                broken = dict(result.document, direct_per_phone=10)
                with self.assertRaises(ValueError):
                    BusinessSettings.parse(broken, allow_default=True)
                self.assertEqual(self.valid(broken, saved), 'f', 'direct_per_phone')

    def test_both_layers_refuse_default_over_a_format_3_document_without_it(self):
        # A website already on format 3 without `default` (the test bases' twin) may not take it: both layers refuse
        # the one-provider copies and accept the clinic.
        from .format_3_twin import business_3
        saved = business_3()
        for name in SHAPES:
            with self.subTest(copy=name):
                _, result = converted(name)
                listed = any(provider['id'] == 'default' for provider in result.document['providers'])
                self.assertEqual(default_allowed(saved, result.document), False)
                if listed:
                    with self.assertRaises(ValueError):
                        BusinessSettings.parse(result.document, allow_default=False)
                else:
                    BusinessSettings.parse(result.document, allow_default=False)
                self.assertEqual(self.valid(result.document, saved), 'f' if listed else 't')
                self.assertEqual(listed, name != 'clinic')


if __name__ == '__main__':
    unittest.main()
