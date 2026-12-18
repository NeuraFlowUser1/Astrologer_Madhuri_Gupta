"""Booking numbers for the open 1.x bookings at the move (chunk 03 plan section 5.2; build map 09 ruling T-R; J14), on a
real database with Python bypassed: `operator_number_open_bookings` (069), the re-made `bookings_format_3_facts` and
`booking_facts_guard`. All invented.

A booking whose frozen terms are not settings version 3 is a 1.x booking (the 1.x snapshots carry no `settings_version`);
`place_booking` writes one as the 1.x engines left it. The move itself (`tools/install/move.py` step 6) on databases made by
1.0.1-rc.5 and 1.2.0-rc.4 is proven in `test_move_from_1x` and `test_move_end_to_end`."""
import re
from tools.checks.sql_target import literal
from .sql_settings_v3 import BookingV3Fixture

MAINTENANCE = 'abs_maintenance'
NUMBER = re.compile('[1-9][0-9]{7}')
FIXED = 'immutable booking number, language and receipt number'
MARK = "SELECT set_config('appointment_system.numbering_open_bookings','on',true);"


class Numbers(BookingV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_maintenance','maintenance');")

    def number(self, booking):
        return self.db.scalar('SELECT booking_number FROM appointment_system.bookings WHERE id=' + literal(booking) + ';') or None

    def facts(self, booking):
        return self.db.value("SELECT jsonb_build_object('number',booking_number,'language',language,'receipt',receipt_number,"
                             "'revision',revision,'state',state) FROM appointment_system.bookings WHERE id=" + literal(booking) + ';')

    def numbering(self, role=MAINTENANCE):
        return self.db.value('SELECT appointment_system.operator_number_open_bookings();', role=role)

    def old(self, **changes):
        """A 1.x booking (no `settings_version` in its frozen terms) on Asha's calendar."""
        return self.place_booking('asha', **changes)

    def test_every_open_1x_booking_is_numbered_once_and_nothing_else_is(self):
        current = self.confirmed()['booking']
        before = self.number(current)
        opened = [self.old(), self.old(state='held', starts="interval '3 days'"),
                  self.old(state='payment_review', starts="interval '4 days'")]
        # Cancelled, expired, past, and begun but not ended (build map 7.2: only appointments still to start).
        closed = [self.old(state='cancelled', starts="interval '5 days'"), self.old(state='expired', starts="interval '6 days'"),
                  self.old(starts="-interval '3 days'", hold="-interval '3 days 1 hour'"),
                  self.old(starts="-interval '10 minutes'", hold="-interval '20 minutes'")]
        self.assertEqual(self.numbering(), {'numbered': 3})
        numbers = [self.number(item) for item in opened]
        self.assertTrue(all(NUMBER.fullmatch(value) for value in numbers), numbers)
        self.assertEqual(len(set(numbers + [before])), 4)
        for item in opened:
            facts = self.facts(item)
            self.assertEqual((facts['language'], facts['receipt'], facts['revision']), (None, None, 1))
        self.assertEqual([self.number(item) for item in closed], [None] * 4)
        self.assertEqual(self.number(current), before)
        # A repeat (a move resumed after step 6) numbers nothing twice.
        self.assertEqual(self.numbering(), {'numbered': 0})
        self.assertEqual([self.number(item) for item in opened], numbers)

    def test_numbering_sends_nothing_and_queues_nothing(self):
        for _ in range(3):
            self.old()
        counts = ('SELECT jsonb_build_object(' + ','.join(
            literal(table) + ',(SELECT count(*) FROM appointment_system.' + table + ')'
            for table in ('delivery_jobs', 'message_jobs', 'booking_verification_mail', 'enquiry_delivery_jobs')) +
            ",'sheets',(SELECT coalesce(sum(sequence),0) FROM appointment_system.sheet_current_records)"
            ",'revisions',(SELECT sum(revision) FROM appointment_system.bookings));")
        before = self.db.value(counts)
        self.assertEqual(self.numbering(), {'numbered': 3})
        self.assertEqual(self.db.value(counts), before)

    def test_only_the_operator_numbers(self):
        for role, allowed in [('appointment_system_maintenance_access', 't')] + [
                ('appointment_system_' + group + '_access', 'f')
                for group in ('web', 'company', 'provider', 'staff', 'worker', 'public_read', 'backup', 'journal')]:
            with self.subTest(role=role):
                self.assertEqual(self.db.scalar('SELECT has_function_privilege(' + literal(role) +
                                                ",'appointment_system.operator_number_open_bookings()','EXECUTE');"), allowed)
        booking = self.old()
        self.refused('42501', 'permission denied for function operator_number_open_bookings',
                     'SELECT appointment_system.operator_number_open_bookings();', role='abs_company')
        self.assertIsNone(self.number(booking))

    def test_the_numbering_waits_for_the_converted_document(self):
        booking = self.old()
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.refused('P0409', 'settings not converted', 'SELECT appointment_system.operator_number_open_bookings();',
                     role=MAINTENANCE)
        self.assertIsNone(self.number(booking))

    def test_a_number_is_given_only_by_the_numbering_and_never_changes(self):
        booking, current = self.old(), self.confirmed()['booking']
        set_number = 'UPDATE appointment_system.bookings SET booking_number={} WHERE id=' + literal(booking) + ';'
        # Without the numbering's mark: refused, as every change of the fixed facts.
        self.refused('23514', FIXED, set_number.format("'12345678'"), role='postgres')
        # The mark does not move another login's change: only the maintenance login (the operator) may number.
        result = self.db.sql('\\set VERBOSITY verbose\nBEGIN;CREATE FUNCTION pg_temp.number_it() RETURNS void LANGUAGE plpgsql '
                             'SECURITY DEFINER AS $f$ BEGIN PERFORM set_config(\'appointment_system.numbering_open_bookings\',\'on\',true);'
                             + set_number.format("'12345678'") + ' END $f$;SET SESSION AUTHORIZATION abs_company;'
                             'SELECT pg_temp.number_it();COMMIT;', check=False)
        self.assertIn('42501: registered caller required', result.stderr)
        self.assertIsNone(self.number(booking))
        self.assertEqual(self.numbering(), {'numbered': 1})
        given = self.number(booking)
        for statement in (set_number.format("'12345678'"), set_number.format('NULL'),
                          "UPDATE appointment_system.bookings SET language='hi' WHERE id=" + literal(booking) + ';',
                          "UPDATE appointment_system.bookings SET booking_number='12345678' WHERE id=" + literal(current) + ';'):
            with self.subTest(statement=statement):
                self.refused('23514', FIXED, 'BEGIN;' + MARK + statement + 'COMMIT;', role='postgres')
        self.assertEqual(self.number(booking), given)
        # The mark lives only inside the numbering: after it, in the same transaction, nothing more may change.
        other = self.old(starts="interval '3 days'")
        self.refused('23514', FIXED, 'BEGIN;SELECT appointment_system.operator_number_open_bookings();' +
                     "UPDATE appointment_system.bookings SET booking_number='12345679' WHERE id=" + literal(other) + ';COMMIT;',
                     role='postgres')

    def test_the_facts_rule_allows_a_number_alone_on_a_1x_booking(self):
        """bookings_format_3_facts alone (the guard set aside inside a rolled-back transaction): a 1.x booking may hold a
        number, never a language or a receipt number; a format 3 booking still needs its number and language."""
        booking, current = self.old(), self.confirmed()['booking']
        alone = 'BEGIN;ALTER TABLE appointment_system.bookings DISABLE TRIGGER zz_booking_facts;{}ROLLBACK;'
        self.db.sql(alone.format("UPDATE appointment_system.bookings SET booking_number='12345678' WHERE id=" + literal(booking) + ';'))
        for statement in ("UPDATE appointment_system.bookings SET language='hi' WHERE id=" + literal(booking) + ';',
                          "UPDATE appointment_system.bookings SET booking_number='12345678',receipt_number='AS/26-27/0001' WHERE id=" + literal(booking) + ';',
                          'UPDATE appointment_system.bookings SET booking_number=NULL WHERE id=' + literal(current) + ';',
                          'UPDATE appointment_system.bookings SET language=NULL WHERE id=' + literal(current) + ';'):
            with self.subTest(statement=statement):
                self.refused('23514', 'new row for relation "bookings" violates check constraint "bookings_format_3_facts"',
                             alone.format(statement), role='postgres')
