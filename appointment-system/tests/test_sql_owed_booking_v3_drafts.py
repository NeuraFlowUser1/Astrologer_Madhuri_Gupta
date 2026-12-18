"""P4 A4 (chunk 03, lane T2): what a format 3 request must carry and what its booking's readers gain, through the real
checkout on a real database.

A format 3 request names one of the document's languages (missing or unknown: `invalid_details`, nothing booked); the
booking's snapshot carries `booking_number`, `language`, `receipt_number` and the pair service's `person2`; the
visitor's receipt carries the number, the receipt number once confirmed and her seller details, never the second
person's birth details; the name-and-phone lookup finds it by the second person's name with its number. The direct
request's code grant (switch on) and Turnstile mark (switch off) are `test_sql_owed_phone_code.Grant` and
`test_sql_owed_checkout_code.Checkout`; numbers, receipts and seller rules are `test_sql_owed_booking_facts`. All invented.
"""
import json

from tools.checks.sql_target import literal
from .sql_settings_v3 import ABSENT, WEB
from . import test_sql_owed_booking_facts as booking_facts

PERSON2 = {'name': 'Second Visitor', 'birth_date': '1991-05-03', 'birth_time': '07:15', 'birth_place': 'Nashik'}
PHONE = '+919876543212'


class Drafts(booking_facts.Facts):
    def test_a_format_3_request_names_one_of_the_document_s_languages(self):
        before = self.bookings()
        for language in (ABSENT, 'fr', None):
            with self.subTest(language=language):
                self.assertEqual(self.reserve(self.draft(start=self.at('10:00', self.local_day(3)), language=language)),
                                 {'code': 'invalid_details'})
        self.assertEqual(self.bookings(), before)
        booking = self.held(start=self.at('10:00', self.local_day(2)), language='en')
        self.assertEqual(self.row(booking)['language'], 'en')
        self.assertEqual(self.db.value('SELECT appointment_system.booking_snapshot(' + literal(booking) + ');')['language'], 'en')

    def test_a_pair_booking_s_number_receipt_and_second_person_reach_its_readers(self):
        self.document['services'][0]['required_preparation'] = ['birth_date', 'birth_time', 'second_person']
        self.use(self.document)
        draft = self.draft(start=self.at('11:00', self.local_day(4)), person2=PERSON2)
        answer = self.reserve(draft)
        self.assertEqual(answer['code'], 'reserved', answer)
        booking = answer['booking_id']
        number = self.row(booking)['number']
        self.assertTrue(booking_facts.NUMBER.fullmatch(number))

        snapshot = self.db.value('SELECT appointment_system.booking_snapshot(' + literal(booking) + ');')
        self.assertEqual((snapshot['booking_number'], snapshot['language'], snapshot['receipt_number'], snapshot['person2']),
                         (number, 'hi', None, PERSON2))
        receipt = self.db.value('SELECT appointment_system.api_receipt_snapshot(' + literal(draft['request']) + ');', role=WEB)['booking']
        self.assertEqual((receipt['booking_number'], receipt['receipt_number'], receipt['seller']),
                         (number, None, booking_facts.seller()))
        for detail in ('Nashik', '1991-05-03', '07:15'):
            self.assertNotIn(detail, json.dumps(receipt))

        # Confirmed: the receipt number is drawn and every reader carries it.
        self.confirm(booking)
        receipt_number = self.row(booking)['receipt']
        self.assertEqual(receipt_number, 'AS/' + self.year() + '/0001')
        self.assertEqual(self.db.value('SELECT appointment_system.booking_snapshot(' + literal(booking) + ');')['receipt_number'],
                         receipt_number)
        self.assertEqual(self.db.value('SELECT appointment_system.api_receipt_snapshot(' + literal(draft['request']) + ');',
                                       role=WEB)['booking']['receipt_number'], receipt_number)

        # The lookup by the second person's name lists it with its number and opens it.
        lookup = booking_facts.Lookup.lookup
        items = lookup(self, 'second visitor', PHONE)['items']
        self.assertEqual([(item['request_id'], item['booking_number']) for item in items], [(draft['request'], number)])
        opened = lookup(self, 'Second Visitor', PHONE, draft['request'])['booking']
        self.assertEqual((opened['booking_number'], opened['receipt_number']), (number, receipt_number))
        for detail in ('Nashik', '1991-05-03'):
            self.assertNotIn(detail, json.dumps(opened))
