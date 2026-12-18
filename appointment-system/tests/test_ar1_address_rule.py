"""AR-1 (session 07 attack, 04's N6 with the browser's own reading of numbers): a production website address may be
an IP address or a single label, in both twins.

The installer's address rule (`settings.origin`, Python) and its database twin (082 `address_origin_valid`, used by
`operator_change_address`) accept, in production, addresses that browsers open as IP addresses or that no public
name can be. Plan chunk 07 §6.5 (N6): production addresses must be a dotted name with a non-numeric last label. The
last label counts as numeric the way browsers count it (the WHATWG URL standard's "ends in a number": all digits, or
`0x`/`0X` followed by hex digits), so `https://1.0x1` (opened as 1.0.0.1) and `https://example.0x10` (refused by
browsers) are numeric too. Outside production the rule is unchanged. All invented.
"""
import os
import unittest

from appointment_system.errors import Rejected
from appointment_system.settings import origin

# Browsers open each of these as an IP address, or they are a single label no public name can be.
NOT_PUBLIC = ('https://127.0.0.1', 'https://10.0.0.5', 'https://169.254.169.254', 'https://intranet',
              'https://2130706433', 'https://0x7f000001', 'https://1.0x1', 'https://example.0x10', 'https://a.b.0')
PUBLIC = ('https://www.example.com', 'https://bookings.example.co.in', 'https://a1.example.com')


class PythonTwin(unittest.TestCase):
    def test_production_refuses_addresses_that_are_not_public_names(self):
        accepted = []
        for value in NOT_PUBLIC:
            try:
                origin(value, 'production')
            except Rejected:
                continue
            accepted.append(value)
        self.assertEqual(accepted, [], 'production accepts these addresses')

    def test_public_names_stay_accepted(self):
        for value in PUBLIC:
            self.assertEqual(origin(value, 'production'), value)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class DatabaseTwin(unittest.TestCase):
    """082's rule, read directly as the database's owner (it is an owner-only helper)."""

    @classmethod
    def setUpClass(cls):
        from tools.checks.sql_target import SQLTarget
        cls.db = SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET'])
        cls.db.check_owned()

    def valid(self, value):
        from tools.checks.sql_target import literal
        return self.db.scalar('SET ROLE appointment_system_owner;SELECT appointment_system.address_origin_valid(' +
                              literal(value) + ",'production');")

    def test_production_refuses_addresses_that_are_not_public_names(self):
        self.assertEqual([value for value in NOT_PUBLIC if self.valid(value) == 't'], [],
                         'production accepts these addresses')

    def test_public_names_stay_accepted(self):
        self.assertEqual([value for value in PUBLIC if self.valid(value) != 't'], [])
