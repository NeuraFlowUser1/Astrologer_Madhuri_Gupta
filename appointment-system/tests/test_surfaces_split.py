"""Chunk 04 D1: `contracts/surfaces.json` splits the booking addresses into the package's `/api` booking addresses
(closed while booking is off) and the page addresses, which only the guard of websites with prebuilt page variants
reads. A website that draws its own pages owns `/book`, `/my-booking` and every other address outside `/api`.

The cases are shared with the JavaScript classifier (`tests/surface-split.test.mjs`). No database.
"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from appointment_system import surfaces
from appointment_system.configuration import installation

RELEASE = Path(__file__).resolve().parents[1]
POLICY = json.loads((RELEASE / 'contracts/surfaces.json').read_text())
VECTORS = json.loads((RELEASE / 'tests/fixtures/surfaces/vectors.json').read_text())


class ThePolicyFile(unittest.TestCase):
    def test_two_lists_replace_the_one_and_admin_and_dashboard_leave_both(self):
        self.assertEqual(POLICY['version'], 2)
        self.assertNotIn('booking_prefixes', POLICY)
        api, pages = POLICY['booking_api_prefixes'], POLICY['page_prefixes']
        self.assertEqual(surfaces.BOOKING_API_PREFIXES, tuple(api))
        self.assertFalse(hasattr(surfaces, 'BOOKING_PREFIXES'))
        self.assertTrue(all(prefix.startswith('/api/') or prefix == '/assets/appointment-system' for prefix in api))
        self.assertFalse(any(prefix == '/api' or prefix.startswith('/api/') for prefix in pages))
        self.assertEqual(len(set(api + pages)), len(api) + len(pages))
        for gone in ('/admin', '/dashboard'):
            self.assertNotIn(gone, api + pages)
        # Still reserved: the old staff API addresses close with booking and are answered as unknown by the application.
        self.assertIn('/api/admin', api)
        self.assertIn('/api/auth', api)
        self.assertEqual(set(pages), {'/booking', '/book', '/checkout', '/receipt', '/reschedule', '/manage-booking',
                                      '/booking-help', '/booking-recovery'})


class SharedCases(unittest.TestCase):
    def test_the_python_classifier_answers_every_shared_case(self):
        declared = installation() | {'surfaces': VECTORS['surfaces']}
        with patch.object(surfaces, 'installation', return_value=declared):
            for path, expected, _ in VECTORS['cases']:
                with self.subTest(path=path):
                    self.assertEqual(surfaces.classify(path), expected)

    def test_without_the_api_list_a_booking_address_would_be_open(self):
        with patch.object(surfaces, 'BOOKING_API_PREFIXES', ()):
            self.assertEqual(surfaces.classify('/api/checkout'), 'general')
        self.assertEqual(surfaces.classify('/api/checkout'), 'booking')


if __name__ == '__main__':
    unittest.main()
