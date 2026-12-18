"""Owed by P4 F2, F5 and I8 (chunk 03, lane T2): golden tests for the Python readers kept for old rows. No database.

Versions 1 and 2 of the settings left the engine (migrations 072 and 073), but a moved website still holds jobs and
requests made under them, which may be retried after the move. Each reader kept for them is pinned here: the old input
is built, the real code runs, and its exact output is compared with literal values recorded from today's code (the
kept code), never values the code under test computes.

- F2: an old email job (its payload has no `format: 3`) is sent by `resend_email`'s 1.x path, with the one reply-to,
  the request's exact headers and body, and no attachments; a `format: 3` job takes the per-message path.
- F5: `email_messages.render_message` (and the installation's `public_contacts` it lists) renders version 1 and
  version 2 jobs byte-identically: subject, text and HTML of every kind it handles. These replace the builder's
  648-job check, which can no longer run.
- I8: `models.BookingRequest` and `Store.reserve` keep a version 1 or 2 request's fingerprint and payload, so a request
  made before the move and retried after it still finds its booking. They extend
  `test_booking_request_v3.Fingerprints`, `test_checkout_v3_routes.FormatThreeRoutes` and
  `test_sql_v12_retired.Unconverted.test_a_booked_request_still_finds_its_booking`.

All data is invented: `example.test` addresses and +91 test numbers.
"""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx

from appointment_system import configuration, email_delivery
from appointment_system.configuration import Profile
from appointment_system.email_configuration import connection
from appointment_system.email_messages import format_3, message_hash, render_message
from appointment_system.models import BookingRequest
from appointment_system.resend_email import ENDPOINT, REPLY_TO, EmailFailure, ResendSender
from appointment_system.secret_configuration import booking_settings
from appointment_system.security import request_fingerprint
from appointment_system.serialization import fingerprint
from appointment_system.settings import BusinessSettings, Installation
from appointment_system.storage import Store
from .fixtures import installation
from .settings_v3_cases import base
from . import test_application as application_tests
from . import test_mail_contracts as mail_tests

SENDER = 'Example Practice <booking@example.test>'
INSTALLATION = '891d05ec-8ab2-4a87-b537-1c30f2b694b6'
# The version 2 clinic's declared contacts and notification map (`fixtures/conversion/clinic.json`).
PUBLIC_CONTACTS = [{'label': 'Reception', 'phone': '+919800000020'}]
NOTIFICATIONS = {'doctor-one': 'one@clinic.example.test', 'doctor-two': 'two@clinic.example.test'}
LOCATION = {'name': 'Example Clinic', 'address': '4 Sample Street, Example Town 400001',
            'maps_url': 'https://maps.example.test/clinic'}
MEET = 'https://meet.google.com/abc-defg-hij'


def job_id(index):
    return '4f0e2d1c-0000-4000-8000-%012d' % index


def reference(index):
    return '9b1a7c3e-0000-4000-8000-%012d' % index


def clinic_profile():
    """This process's installation with the version 2 clinic's contacts and notification map declared."""
    return Profile(Installation.parse(installation() | {'public_contacts': deepcopy(PUBLIC_CONTACTS),
                                                        'resource_notifications': dict(NOTIFICATIONS)}),
                   BusinessSettings.parse(base()))


def v1_payload(index, **changes):
    """A version 1 email job's payload as 1.x froze it (`one-provider-meet-six.json`'s 'Full consultation')."""
    return {'booking_id': '2d4c6e8a-0000-4000-8000-%012d' % index, 'reference': reference(index),
            'service': 'Full consultation', 'starts_at': '2026-12-17T06:00:00+00:00',
            'ends_at': '2026-12-17T07:00:00+00:00', 'amount_paise': 310000, 'currency': 'INR',
            'practice_timezone': 'Asia/Kolkata', 'meeting': 'google_meet', 'meet_url': None} | changes


def v2_payload(index, **changes):
    """A version 2 (clinic) job's payload: 1.x's fields and the facts_version 2 block (`clinic.json`'s Doctor One)."""
    return v1_payload(index, service='Doctor One visit', amount_paise=80000, meeting='in_person') | {
        'facts_version': 2, 'resource_id': 'doctor-one', 'resource_name': 'Doctor One', 'payment_method': 'at_clinic',
        'amount_due_paise': 80000, 'location': dict(LOCATION), 'display_duration': False} | changes


def job(index, kind, role, destination, payload):
    return {'id': job_id(index), 'kind': kind, 'recipient_role': role, 'destination': destination, 'payload': payload}


ONLINE = {'payment_method': 'online', 'amount_due_paise': 0, 'location': None}


def cases():
    """One version 1 and one version 2 job of each kind the old renderer handles, and each branch inside a kind."""
    return {
        'v1_ack_customer_meet': job(1, 'booking_ack', 'customer', 'visitor.one@example.test', v1_payload(1)),
        'v1_ack_client_internal': job(2, 'booking_ack', 'client', REPLY_TO, v1_payload(2, meeting='internal')),
        'v1_ack_customer_rescheduled': job(3, 'booking_ack', 'customer', 'visitor.one@example.test',
                                           v1_payload(3, change_kind='rescheduled')),
        'v1_ack_client_contact_corrected': job(4, 'booking_ack', 'client', REPLY_TO,
                                               v1_payload(4, change_kind='contact_corrected')),
        'v1_details_customer_meet': job(5, 'booking_details', 'customer', 'visitor.one@example.test',
                                        v1_payload(5, meet_url=MEET)),
        'v1_receipt_customer_internal_london': job(6, 'booking_receipt', 'customer', 'visitor.two@example.test',
                                                   v1_payload(6, meeting='internal', practice_timezone='Europe/London',
                                                              service='Consultation & review', amount_paise=12345)),
        'v1_cancelled_customer': job(7, 'booking_cancelled', 'customer', 'visitor.one@example.test', v1_payload(7)),
        'v1_payment_review_client': job(8, 'payment_review', 'client', REPLY_TO, v1_payload(8)),
        'v2_ack_customer_at_clinic': job(11, 'booking_ack', 'customer', 'visitor.three@example.test', v2_payload(11)),
        'v2_ack_resource_at_clinic': job(12, 'booking_ack', 'resource', 'one@clinic.example.test', v2_payload(12)),
        'v2_ack_agency_online_meet': job(13, 'booking_ack', 'agency', 'agency@example.test',
                                         v2_payload(13, meeting='google_meet', **ONLINE)),
        'v2_ack_customer_rescheduled': job(14, 'booking_ack', 'customer', 'visitor.three@example.test',
                                           v2_payload(14, change_kind='rescheduled')),
        'v2_details_customer_meet': job(15, 'booking_details', 'customer', 'visitor.three@example.test',
                                        v2_payload(15, meeting='google_meet', meet_url=MEET, **ONLINE)),
        'v2_receipt_customer_meet': job(16, 'booking_receipt', 'customer', 'visitor.three@example.test',
                                        v2_payload(16, meeting='google_meet', meet_url=MEET, **ONLINE)),
        'v2_cancelled_customer_at_clinic': job(17, 'booking_cancelled', 'customer', 'visitor.three@example.test',
                                               v2_payload(17, amount_due_paise=0)),
        'v2_cancelled_client_online': job(18, 'booking_cancelled', 'client', REPLY_TO,
                                          v2_payload(18, meeting='internal', **ONLINE)),
        'v2_payment_review_resource': job(19, 'payment_review', 'resource', 'two@clinic.example.test',
                                          v2_payload(19, resource_id='doctor-two', resource_name='Doctor Two',
                                                     meeting='internal', **ONLINE)),
    }


# ---------- P4 F5: version 1 and 2 email jobs render byte-identically ----------

# name: (subject, text, sha256 of the HTML, message_hash of the whole payload), recorded from today's code.
RENDERED = {
    'v1_ack_customer_meet': (
        'Appointment confirmed — Example Practice',
        'Your appointment is confirmed.\n\nFull consultation\n\n17 December 2026 at 11:30 AM (India time)\n\n'
        'Amount: INR 3,100.00\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000001\n\n'
        'Your meeting details will follow in a separate email.\n\nFor help, reply to this email.\n\nExample Practice',
        'f77667b27c2779def627c99f228522367bd58ef2250765dc54f2101de6c22404',
        '097ec20f0249382273c73078d686c3af721ab43fe61edbfd89b7608cc07b2d6a'),
    'v1_ack_client_internal': (
        'Appointment confirmed — Example Practice',
        'A paid appointment is confirmed.\n\nFull consultation\n\n17 December 2026 at 11:30 AM (India time)\n\n'
        'Amount: INR 3,100.00\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000002\n\n'
        'Arrange this meeting directly with the customer. Open the private studio for the record.\n\n'
        'For help, reply to this email.\n\nExample Practice',
        'aff543e97ca5af249f7d493cc23eebc4f007a1845ffbfe489d136b112d3f193b',
        '4390146824421dd6c5c6c8b21e6a1543a994cd895022fb4465e9ad5b4e1ce8f0'),
    'v1_ack_customer_rescheduled': (
        'Appointment on Thu 17 Dec, 11:30 am — Example Practice',
        'Your appointment is now on Thu 17 Dec, 11:30 am.\n\nFull consultation\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 3,100.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000003\n\nNo further payment is needed.\n\n'
        'Your meeting details will follow in a separate email.\n\nFor help, reply to this email.\n\nExample Practice',
        '9b0a3422b2fd734220e360b04aa3e271778ada494a03388b3812cebe0e685c28',
        '72d4d417666ec70eeec1de83f367e5307f5c38edbc7f983b56bad72a28a2b29a'),
    'v1_ack_client_contact_corrected': (
        'Appointment contact details — Example Practice',
        "This appointment's contact details are now up to date.\n\nFull consultation\n\n"
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 3,100.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000004\n\nYour appointment time and fee are the same.\n\n'
        'Open the private studio for the appointment record.\n\nFor help, reply to this email.\n\nExample Practice',
        '4b2b70e32be5711270a04f3df1c458163a7013e19629f5f819735f8151ea95ae',
        'e655b51ec84629b4a29aa1855579c7041d7bb0d354c40baa2fea112095c10fce'),
    'v1_details_customer_meet': (
        'Your appointment details — Example Practice',
        'Your appointment is confirmed.\n\nFull consultation\n\n17 December 2026 at 11:30 AM (India time)\n\n'
        'Amount: INR 3,100.00\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000005\n\n'
        'Join your online appointment: https://meet.google.com/abc-defg-hij\n\nFor help, reply to this email.\n\n'
        'Example Practice',
        'f322fefb414b109e1bdc1ccf6d6fc4a90730434923ba7af979ae6ec362a58216',
        'de45b2d5e88fdaeca7d0a7087262722df9d156cca5686835307c241e43de1a75'),
    'v1_receipt_customer_internal_london': (
        'Your appointment details — Example Practice',
        'Your appointment is confirmed.\n\nConsultation & review\n\n17 December 2026 at 06:00 AM (London time (GMT))\n\n'
        'Amount: INR 123.45\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000006\n\n'
        'For meeting arrangements, reply to this email.\n\nFor help, reply to this email.\n\nExample Practice',
        'f1d21fd54d702ec5e7ae4a8ff48791b663bc6531ef911bf1f9bc7d6fd1db42c7',
        '590f0762a7615e708bd14de1eb59b0868056a668747cf8f5c94fb9234aca8ecc'),
    'v1_cancelled_customer': (
        'Appointment cancelled — Example Practice',
        'This appointment has been cancelled.\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000007\n\n'
        'Cancellation does not confirm a refund. Please contact us about any refund due.\n\n'
        'For help, reply to this email.\n\nExample Practice',
        'a7e6606d1c60bce55585f32c02027ca4fff1bdbe800635648db9960f23961aae',
        'd65b3c0ced64d9fcbd78793de140d7debbca7a19c865b38a17937c7f7c372cdc'),
    'v1_payment_review_client': (
        'A payment needs review — Example Practice',
        'A payment needs your attention. This is not an appointment confirmation.\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000008\n\nOpen the private studio to review the payment.\n\n'
        'For help, reply to this email.\n\nExample Practice',
        '7bdf8bf34ad14810811c51f7c7f288c221817a61fb9522f36c3381dc33ff60b4',
        '3800db4189ef12319d2fce368ee55a67d2e5baed5286072fe9a69fc1b159a635'),
    'v2_ack_customer_at_clinic': (
        'Appointment confirmed — Example Practice',
        'Your appointment is confirmed.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000011\n\nPay at the clinic. No online payment has been taken.\n\n'
        'Visit the clinic: Example Clinic\n\n4 Sample Street, Example Town 400001\n\n'
        'Directions: https://maps.example.test/clinic\n\nFor cancellations or changes, contact the clinic.\n\n'
        'Reception: +919800000020\n\nFor help, reply to this email.\n\nExample Practice',
        '5f1165b3b8c46f6c7b2550f2cb3ec710ff1e4451ab6c606b3f64da9bb5b8831b',
        'a2f1b80130ac882318bae4ae60f73646bfed97045342e7c758b5a5a15555d2c5'),
    'v2_ack_resource_at_clinic': (
        'Appointment confirmed — Example Practice',
        'An appointment with payment due at the clinic is confirmed.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000012\n\nPay at the clinic. No online payment has been taken.\n\n'
        'Visit the clinic: Example Clinic\n\n4 Sample Street, Example Town 400001\n\n'
        'Directions: https://maps.example.test/clinic\n\nFor help, reply to this email.\n\nExample Practice',
        'b04d51a66ce2d2a85cb05a6a9c51d3a17dbb855891c42ac9821966a9591635db',
        'da5ecfeb9a0db63f65070b3f53e99f3c0969aa74505dce995233a5cc032a98fe'),
    'v2_ack_agency_online_meet': (
        'Appointment confirmed — Example Practice',
        'A paid appointment is confirmed.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000013\n\n'
        'Open the private studio for the appointment record.\n\nFor help, reply to this email.\n\nExample Practice',
        'ce65f1f428b6a3b5ae09a25d2d2130d0aecdf561dda150faef5719249bcb06c6',
        '33446e8cbc59e87932a93170867770cbf6cdc69976e1aed1ef169abb21e0c676'),
    'v2_ack_customer_rescheduled': (
        'Appointment on Thu 17 Dec, 11:30 am — Example Practice',
        'Your appointment is now on Thu 17 Dec, 11:30 am.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000014\n\nPay at the clinic. No online payment has been taken.\n\n'
        'No further payment is needed.\n\nVisit the clinic: Example Clinic\n\n4 Sample Street, Example Town 400001\n\n'
        'Directions: https://maps.example.test/clinic\n\nFor cancellations or changes, contact the clinic.\n\n'
        'Reception: +919800000020\n\nFor help, reply to this email.\n\nExample Practice',
        'd264ad049ddfa585703d0c927c3cfe045da60c383dae6922a06dc986cc09cd01',
        '37989e57f666b1c273bb8ec0c08d61af028ccccb6b042f96c1961dba41d9e713'),
    'v2_details_customer_meet': (
        'Your appointment details — Example Practice',
        'Your appointment is confirmed.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000015\n\n'
        'Join your online appointment: https://meet.google.com/abc-defg-hij\n\n'
        'For cancellations or changes, contact the clinic.\n\nReception: +919800000020\n\n'
        'For help, reply to this email.\n\nExample Practice',
        '10b5356aea15142bb35fb10e4fde599c3eb6d071ac9b0e5249ca2b3b6ee19856',
        '25f6cc33b67fab9e3b4b24c83652e363b400b8e35943c3f2ec4ad15e76640bab'),
    'v2_receipt_customer_meet': (
        'Your appointment details — Example Practice',
        'Your appointment is confirmed.\n\nDoctor One visit\n\nDoctor: Doctor One\n\n'
        '17 December 2026 at 11:30 AM (India time)\n\nAmount: INR 800.00\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000016\n\n'
        'Join your online appointment: https://meet.google.com/abc-defg-hij\n\n'
        'For cancellations or changes, contact the clinic.\n\nReception: +919800000020\n\n'
        'For help, reply to this email.\n\nExample Practice',
        '663297629a353c66382f15cb9de594a4b40a19a2b4aa061978ef6ea69ec93865',
        '187191fbaa45ccbf9ade68e73c693882236cb73dd59464f5dc80855110d5c795'),
    'v2_cancelled_customer_at_clinic': (
        'Appointment cancelled — Example Practice',
        'This appointment has been cancelled.\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000017\n\n'
        'No online payment was taken for this appointment.\n\nFor cancellations or changes, contact the clinic.\n\n'
        'Reception: +919800000020\n\nFor help, reply to this email.\n\nExample Practice',
        '4abdd31ec47fe3304f6eec65b63af7fc1ef574a4d90294b33923639576e7216e',
        '694f54dcd7b8bb6b807c4e35a7a04e90f9da9ef0eeb0a56a233d738dafab0ea0'),
    'v2_cancelled_client_online': (
        'Appointment cancelled — Example Practice',
        'This appointment has been cancelled.\n\nBooking reference: 9b1a7c3e-0000-4000-8000-000000000018\n\n'
        'For cancellations or changes, contact the clinic.\n\nFor help, reply to this email.\n\nExample Practice',
        '1057e7cfd70e9c6b53cce92fc0cb21b472fe0eae5396b443607c60979c01c796',
        'ff91c83d231c97ebc9d8039f103a182a5efd3c5c9d4dc2f50be1edb864a4354e'),
    'v2_payment_review_resource': (
        'A payment needs review — Example Practice',
        'A payment needs your attention. This is not an appointment confirmation.\n\n'
        'Booking reference: 9b1a7c3e-0000-4000-8000-000000000019\n\nOpen the private studio to review the payment.\n\n'
        'For help, reply to this email.\n\nExample Practice',
        '3d31c8423bf0c9e5c169ac5fddf4637757b77943bbabb1b441bda9b776baa346',
        'c5c31a0f3f79cd9b17e798aac3b532044f1b65cba9a0629824ada92aa6c27c0f'),
}
HTML_HEAD = '<!doctype html><html lang="en"><body><p>'
HTML_TAIL = '<p>For help, reply to this email.</p><p>Example Practice</p></body></html>'
# Literal fragments of the HTML beside its hash: the escaping and the clinic's own lines.
FRAGMENTS = {
    'v1_ack_client_contact_corrected': ('<p>This appointment&#x27;s contact details are now up to date.</p>',),
    'v1_receipt_customer_internal_london': ('<p>Consultation &amp; review</p>',
                                            '<p>17 December 2026 at 06:00 AM (London time (GMT))</p>'),
    'v1_details_customer_meet': ('<p>Join your online appointment: https://meet.google.com/abc-defg-hij</p>',),
    'v2_ack_customer_at_clinic': ('<p>Doctor: Doctor One</p>', '<p>Directions: https://maps.example.test/clinic</p>',
                                  '<p>For cancellations or changes, contact the clinic.</p><p>Reception: +919800000020</p>'),
    'v2_payment_review_resource': ('<p>Booking reference: 9b1a7c3e-0000-4000-8000-000000000019</p>',),
}


def tags(index):
    return [{'name': 'project', 'value': 'example-practice'}, {'name': 'installation', 'value': INSTALLATION},
            {'name': 'environment', 'value': 'test'}, {'name': 'job_id', 'value': job_id(index)},
            {'name': 'message_version', 'value': '1'}]


class OldEmailJobsRenderByteIdentically(TestCase):
    """P4 F5: `render_message`, the 1.x words, for old jobs still queued or retried after the move."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', clinic_profile())
        bound.start()
        self.addCleanup(bound.stop)

    def assert_rendered(self, name, made):
        subject, text, html_digest, digest = RENDERED[name]
        claimed = cases()[name]
        self.assertEqual(set(made), {'from', 'to', 'reply_to', 'subject', 'text', 'html', 'tags'})
        self.assertEqual(made['from'], SENDER)
        self.assertEqual(made['to'], [claimed['destination']])
        self.assertEqual(made['reply_to'], 'practice@example.test')
        self.assertEqual(made['tags'], tags(int(claimed['id'][-12:])))
        self.assertEqual(made['subject'], subject)
        self.assertEqual(made['text'], text)
        self.assertTrue(made['html'].startswith(HTML_HEAD) and made['html'].endswith(HTML_TAIL), made['html'])
        for fragment in FRAGMENTS.get(name, ()):
            self.assertIn(fragment, made['html'])
        self.assertEqual(hashlib.sha256(made['html'].encode()).hexdigest(), html_digest)
        self.assertEqual(message_hash(made), digest)

    def test_every_kind_of_version_1_and_2_job_renders_its_golden_message(self):
        made = cases()
        self.assertEqual(set(made), set(RENDERED))
        kinds = {(name[:2], claimed['kind']) for name, claimed in made.items()}
        for version in ('v1', 'v2'):
            for kind in ('booking_ack', 'booking_details', 'booking_receipt', 'booking_cancelled', 'payment_review'):
                self.assertIn((version, kind), kinds)
        for name, claimed in made.items():
            with self.subTest(name=name):
                self.assertFalse(format_3(claimed))
                self.assertEqual('facts_version' in claimed['payload'], name.startswith('v2'))
                self.assert_rendered(name, render_message(claimed))
                # The same job rendered again (a retry) is the same message.
                self.assertEqual(message_hash(render_message(deepcopy(claimed))), RENDERED[name][3])

    def test_public_contacts_reach_only_a_version_2_visitor(self):
        declared = [line for line in RENDERED.values() if 'Reception: +919800000020' in line[1]]
        self.assertEqual(len(declared), 5)
        for name, claimed in cases().items():
            with self.subTest(name=name):
                listed = 'Reception: +919800000020' in render_message(claimed)['text']
                self.assertEqual(listed, name.startswith('v2') and claimed['recipient_role'] == 'customer')

    def test_a_version_2_visitor_with_no_declared_contacts_gets_only_the_instruction(self):
        # The installation's contacts are read when the job renders: none declared, no contact lines.
        bare = Profile(Installation.parse(installation() | {'resource_notifications': dict(NOTIFICATIONS)}),
                       BusinessSettings.parse(base()))
        with patch.object(configuration, '_profile', bare):
            made = render_message(cases()['v2_cancelled_customer_at_clinic'])
        self.assertEqual(made['text'], RENDERED['v2_cancelled_customer_at_clinic'][1].replace(
            'Reception: +919800000020\n\n', ''))
        self.assertEqual(message_hash(made), 'f25d7939ab2cf8e6ce3904d6bc72c13c7cadb7d2be508931cd48b48e36a6c383')

    def test_old_jobs_outside_the_kept_shapes_are_refused(self):
        made = cases()
        refused = (
            ('a version 1 job to a doctor', job(21, 'booking_ack', 'resource', 'one@clinic.example.test', v1_payload(21))),
            ('a version 2 job to an undeclared address', made['v2_ack_resource_at_clinic'] | {'destination': 'other@example.test'}),
            ('a client copy not to the reply-to', made['v1_ack_client_internal'] | {'destination': 'other@example.test'}),
            ('facts_version 3', job(22, 'booking_ack', 'customer', 'a@example.test', v2_payload(22, facts_version=3))),
            ('a version 1 visit in person', job(23, 'booking_ack', 'customer', 'a@example.test', v1_payload(23, meeting='in_person'))),
            ('a version 2 note to pay directly', job(24, 'booking_ack', 'customer', 'a@example.test', v2_payload(24, direct_note='x'))),
            ('a details email with no link', job(25, 'booking_details', 'customer', 'a@example.test', v1_payload(25))),
            ('an unknown kind', job(26, 'booking_reminder', 'customer', 'a@example.test', v1_payload(26))),
        )
        for name, claimed in refused:
            with self.subTest(name=name), self.assertRaises(EmailFailure) as failure:
                render_message(claimed)
            self.assertEqual((failure.exception.code, failure.exception.definitely_rejected), ('email_message_invalid', True))

    def test_a_changed_render_fails_its_golden(self):
        # Proof that the goldens bite: one changed character in a copy of real output fails each pinned part.
        real = render_message(cases()['v2_ack_customer_at_clinic'])
        self.assert_rendered('v2_ack_customer_at_clinic', real)
        for part, changed in (('subject', real['subject'] + ' '), ('text', real['text'].replace('INR 800.00', 'INR 800.01')),
                              ('html', real['html'].replace('Doctor One</p>', 'Doctor 1</p>')),
                              ('reply_to', 'one@clinic.example.test'), ('tags', tags(12))):
            with self.subTest(part=part), self.assertRaises(AssertionError):
                self.assert_rendered('v2_ack_customer_at_clinic', dict(deepcopy(real), **{part: changed}))


# ---------- P4 F2: an old job is sent by resend_email's 1.x path ----------

PROVIDER_ID = '0d1e2f3a-0000-4000-8000-000000000001'
KEY = 'abs/' + INSTALLATION + '/' + job_id(1) + '/v1'
BINDING = {'account_id': 'synthetic-team', 'event_account_id': 'synthetic-team', 'credential_version': 'k2',
           'format': 'resend-v1', 'idempotency_key': KEY}
# The 1.x request for `v1_ack_customer_meet`: its body is the payload's compact, sorted JSON, so its sha256 is the
# job's message_hash (RENDERED), and it is 1126 bytes long.
OLD_BODY_SHA256 = '097ec20f0249382273c73078d686c3af721ab43fe61edbfd89b7608cc07b2d6a'
CALENDAR = ('BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:PUBLISH\r\nPRODID:-//Example Practice//EN\r\n'
            'END:VCALENDAR\r\n').encode()
ATTACHMENT = {'filename': 'booking-12345678.ics', 'content': base64.b64encode(CALENDAR).decode(),
              'content_type': 'text/calendar; charset=utf-8; method=PUBLISH'}
HER_REPLY_TO = 'one@clinic.example.test'


class Outbox:
    """The worker's database port for one claimed job, recording what the dispatcher saves."""

    def __init__(self, claimed):
        self.claimed, self.begun, self.finished = claimed, [], []

    def claim_email_delivery(self):
        return self.claimed

    def mail_acceptance(self, lane, claimed):
        return None

    def begin_email_send(self, claimed, payload, digest, *, binding):
        now = datetime.now(timezone.utc)
        self.begun.append((payload, digest, binding))
        return {'message_snapshot': payload, 'message_hash': digest, 'first_attempt_at': now.isoformat(),
                'send_deadline_at': (now + timedelta(hours=1)).isoformat()}

    def finish_email_delivery(self, claimed, provider, error, attention, delay, *, rejected=False):
        self.finished.append((provider, error, attention, rejected))
        return True


def claimed_old(index=1, **changes):
    """`v1_ack_customer_meet` as the worker claims it: never attempted, nothing frozen yet."""
    return cases()['v1_ack_customer_meet'] | {'attempts': 0, 'message_snapshot': None, 'message_hash': None,
                                               'booking_id': v1_payload(index)['booking_id']} | changes


def per_message_job():
    """A format 3 job (`payload.format == 3`) whose message the claim already froze, with her reply-to."""
    frozen = {'from': SENDER, 'to': ['visitor.three@example.test'], 'reply_to': HER_REPLY_TO,
              'subject': 'Your booking', 'text': 'Your booking is confirmed.',
              'html': '<!doctype html><html lang="en"><body><p>Your booking is confirmed.</p></body></html>',
              'tags': tags(31), 'attachments': [dict(ATTACHMENT)]}
    return {'id': job_id(31), 'kind': 'booking_ack', 'recipient_role': 'customer',
            'destination': 'visitor.three@example.test', 'attempts': 0, 'message_hash': None,
            'booking_id': v1_payload(31)['booking_id'], 'payload': {'format': 3, 'reply_to': HER_REPLY_TO},
            'message_snapshot': frozen}


class PassThrough:
    """A message mode that sends to the address as frozen."""

    def email(self, to):
        return SimpleNamespace(to=to)


class OldJobOnTheOneReplyToPath(TestCase):
    """P4 F2: `email_delivery` sends a job without `format: 3` by `resend_email`'s 1.x path (no `per_message`)."""

    def setUp(self):
        bound = patch.object(configuration, '_profile', clinic_profile())
        bound.start()
        self.addCleanup(bound.stop)
        self.requests = []

    def handler(self, request):
        self.requests.append(request)
        return httpx.Response(200, json={'id': PROVIDER_ID})

    def sender(self, **options):
        declared = connection(json.dumps(mail_tests.document()))
        return ResendSender(declared.pinned('k2'), transport=httpx.MockTransport(self.handler), declared=declared,
                            **options)

    def dispatch(self, claimed, sender):
        store, original = Outbox(claimed), ResendSender.send
        with patch.object(ResendSender, 'send', autospec=True, side_effect=original) as sent:
            result = email_delivery.run_email_delivery_once(store, sender)
        return result, store, sent

    def assert_old_request(self, request):
        self.assertEqual((request.method, str(request.url)), ('POST', 'https://api.resend.com/emails'))
        self.assertEqual(ENDPOINT, 'https://api.resend.com/emails')
        self.assertEqual(request.headers['authorization'], 'Bearer re_' + 'b' * 24)
        self.assertEqual(request.headers['content-type'], 'application/json')
        self.assertEqual(request.headers['accept'], 'application/json')
        self.assertEqual(request.headers['idempotency-key'], KEY)
        self.assertEqual(request.headers['content-length'], '1126')
        self.assertEqual(hashlib.sha256(request.content).hexdigest(), OLD_BODY_SHA256)
        body = json.loads(request.content)
        self.assertEqual(set(body), {'from', 'to', 'reply_to', 'subject', 'text', 'html', 'tags'})
        self.assertEqual(request.content.count(b'"reply_to"'), 1)
        self.assertEqual(body['reply_to'], 'practice@example.test')
        self.assertEqual((body['from'], body['to'], body['subject']),
                         (SENDER, ['visitor.one@example.test'], RENDERED['v1_ack_customer_meet'][0]))
        self.assertEqual(body['text'], RENDERED['v1_ack_customer_meet'][1])
        self.assertEqual(body['tags'], tags(1))
        self.assertNotIn(b'attachments', request.content)

    def test_an_old_job_is_rendered_and_sent_with_the_one_reply_to(self):
        claimed = claimed_old()
        self.assertFalse(format_3(claimed))
        self.assertEqual(REPLY_TO, 'practice@example.test')
        result, store, sent = self.dispatch(claimed, self.sender())
        self.assertEqual(result, {'processed': 1, 'retry': False})
        # The 1.x call: no `per_message`, the one reply-to as the expected reply-to.
        self.assertEqual(sent.call_count, 1)
        self.assertEqual(sent.call_args.kwargs, {'binding': BINDING, 'expected_reply_to': 'practice@example.test'})
        self.assertEqual(sent.call_args.args[2], job_id(1))
        payload, digest, binding = store.begun[0]
        self.assertEqual((digest, binding), (OLD_BODY_SHA256, BINDING))
        self.assertEqual(sent.call_args.args[1], payload)
        self.assertEqual(len(self.requests), 1)
        self.assert_old_request(self.requests[0])
        self.assertEqual(store.finished, [(PROVIDER_ID, None, False, False)])

    def test_the_one_reply_to_path_refuses_attachments_and_any_other_reply_to(self):
        sender, payload = self.sender(), render_message(cases()['v1_ack_customer_meet'])
        now = datetime.now(timezone.utc)
        for name, changed, expected in (
                ('attachments', payload | {'attachments': [dict(ATTACHMENT)]}, REPLY_TO),
                ('her reply-to', payload | {'reply_to': HER_REPLY_TO}, HER_REPLY_TO),
                ('her reply-to expected only', payload, HER_REPLY_TO),
                ('no reply-to', {key: value for key, value in payload.items() if key != 'reply_to'}, None)):
            with self.subTest(name=name), self.assertRaises(EmailFailure) as failure:
                sender.send(changed, job_id(1), now, binding=dict(BINDING), expected_reply_to=expected)
            self.assertEqual((failure.exception.code, failure.exception.definitely_rejected), ('email_payload_invalid', True))
        self.assertEqual(self.requests, [])

    def test_an_old_job_with_frozen_attachments_is_refused_before_the_provider(self):
        frozen = render_message(cases()['v1_ack_customer_meet']) | {'attachments': [dict(ATTACHMENT)]}
        result, store, sent = self.dispatch(claimed_old(message_snapshot=frozen), self.sender())
        self.assertEqual(result, {'processed': 1, 'retry': False})
        self.assertNotIn('per_message', sent.call_args.kwargs)
        self.assertEqual(store.finished, [(None, 'email_payload_invalid', True, True)])
        self.assertEqual(self.requests, [])

    def test_control_a_format_3_job_takes_the_per_message_path(self):
        claimed = per_message_job()
        self.assertTrue(format_3(claimed))
        # Without a message mode the per-message path refuses (fail closed); the 1.x path never asks for one.
        result, store, sent = self.dispatch(claimed, self.sender())
        self.assertEqual(sent.call_args.kwargs, {'binding': store.begun[0][2], 'expected_reply_to': HER_REPLY_TO,
                                                 'per_message': True})
        self.assertEqual(store.finished, [(None, 'message_mode_missing', False, True)])
        self.assertEqual(self.requests, [])
        # With one, her reply-to and the calendar file reach the provider.
        result, store, sent = self.dispatch(per_message_job(), self.sender(mode=PassThrough()))
        self.assertEqual(result, {'processed': 1, 'retry': False})
        self.assertIs(sent.call_args.kwargs['per_message'], True)
        body = json.loads(self.requests[0].content)
        self.assertEqual((body['reply_to'], body['attachments']), (HER_REPLY_TO, [ATTACHMENT]))
        self.assertEqual(self.requests[0].headers['idempotency-key'], 'abs/' + INSTALLATION + '/' + job_id(31) + '/v1')
        self.assertEqual(store.finished, [(PROVIDER_ID, None, False, False)])

    def test_a_changed_request_fails_its_golden(self):
        # Proof that the golden bites: copies of the real request, each changed in one way, fail it.
        self.dispatch(claimed_old(), self.sender())
        real = self.requests[0]
        self.assert_old_request(real)
        body = json.loads(real.content)
        for name, content, headers in (
                ('a second reply-to field', real.content.replace(b'"reply_to":', b'"reply_to":"x@example.test","reply_to":'),
                 {}),
                ('an attachment', json.dumps(body | {'attachments': [ATTACHMENT]}, sort_keys=True,
                                                separators=(',', ':')).encode(), {}),
                ('another idempotency key', real.content, {'idempotency-key': KEY.replace('/v1', '/v2')}),
                ('one changed character', real.content.replace(b'INR 3,100.00', b'INR 3,100.01'), {})):
            changed = httpx.Request('POST', real.url, content=content,
                                    headers={**dict(real.headers), 'content-length': str(len(content)), **headers})
            with self.subTest(name=name), self.assertRaises(AssertionError):
                self.assert_old_request(changed)


# ---------- P4 I8: an older request's fingerprint and reserved payload ----------

CONTEXT = '5b0f6a9e-1111-4222-8333-944455556666'
RECEIPT_SECRET = 'r1.current.' + 'A' * 43
QUOTE = 'd' * 64
ADMIT = 'SELECT appointment_system.admit_checkout(%s,%s,%s,%s)'
RESERVE = 'SELECT appointment_system.reserve_configured_checkout(%s,%s,%s,%s,%s,%s)'


def request_id(index):
    return '3c5e7a9b-0000-4000-8000-%012d' % index


# Request bodies as 1.x booking pages sent them. A request's email domain is a reserved example domain the address
# check accepts (`example.com`); `.test` is refused there as a special-use name.
REQUESTS = {
    'v1_minimal': {'request_id': request_id(1), 'full_name': 'Synthetic Visitor', 'email': 'Visitor.One@Example.COM',
                   'service_id': 'full-consultation', 'quote_version': QUOTE, 'starts_at': '2026-12-17T11:30:00+05:30',
                   'normalization_version': 1},
    'v1_per_question': {'request_id': request_id(2), 'full_name': 'Synthetic Visitor', 'email': 'Visitor.Two@example.com',
                        'phone': '+919800000031', 'service_id': 'one-question', 'quote_version': QUOTE,
                        'starts_at': '2026-12-17T06:00:00Z', 'questions': 3, 'birth_date': '1991-02-03',
                        'birth_time': '07:05', 'birth_place': 'Example Town', 'notes': 'पहली बार\nSecond line.',
                        'normalization_version': 1},
    'v2_at_clinic': {'request_id': request_id(3), 'full_name': 'Synthetic Patient', 'email': 'Visitor.Three@Example.COM',
                     'phone': '+919800000032', 'service_id': 'doctor-one-visit', 'quote_version': QUOTE,
                     'starts_at': '2026-12-17T11:30:00+05:30', 'normalization_version': 2, 'payment_method': 'at_clinic'},
    # A 1.x page that named no version: the model's default, version 2.
    'v2_unversioned': {'request_id': request_id(4), 'full_name': 'Synthetic Patient', 'email': 'visitor.four@example.com',
                       'service_id': 'doctor-one-visit', 'quote_version': QUOTE, 'starts_at': '2026-12-17T11:30:00+05:30'},
}
EMPTY = {'phone': '', 'birth_date': None, 'birth_time': '', 'birth_place': '', 'notes': ''}
RECEIPT = {'_receipt': {'format': 'v1', 'key_id': 'current'}}
# name: (receipt digest, fingerprint, the exact payload `Store.reserve` sends), recorded from today's code.
RESERVED = {
    'v1_minimal': (
        '207831d3d61d2b6737bf26ecdd4aa889dbfcc23e406afe12dd749bb2939b2587',
        '8c68a1c5fb6544a323a15d77d0175a70fd7846ed9849595bdc5e5688443784de',
        {'request_id': request_id(1), 'full_name': 'Synthetic Visitor', 'email': 'visitor.one@example.com',
         'service_id': 'full-consultation', 'quote_version': QUOTE, 'starts_at': '2026-12-17T06:00:00Z', 'questions': 1,
         'verification_grant': None} | EMPTY | RECEIPT),
    'v1_per_question': (
        'a1ff738f7e71093fcbd455632e64381da6f9c9ba35a962238de8c318b373e2fe',
        '9bc5105eba3635d74d74ab637fd689d55c68be5df8f3f3cf9149c304f7bbfc40',
        {'request_id': request_id(2), 'full_name': 'Synthetic Visitor', 'email': 'visitor.two@example.com',
         'phone': '+919800000031', 'service_id': 'one-question', 'quote_version': QUOTE,
         'starts_at': '2026-12-17T06:00:00Z', 'questions': 3, 'verification_grant': None, 'birth_date': '1991-02-03',
         'birth_time': '07:05', 'birth_place': 'Example Town', 'notes': 'पहली बार\nSecond line.'} | RECEIPT),
    'v2_at_clinic': (
        'f08e15d4e970f11cee43bcef49d4ee00f2d0ffda665c6987a537ae745439abfe',
        'dce8b8824fcee2ae1852e56917115fc893d7d1ec46d7312217071d8cf5f15c7f',
        {'request_id': request_id(3), 'full_name': 'Synthetic Patient', 'email': 'Visitor.Three@example.com',
         'service_id': 'doctor-one-visit', 'quote_version': QUOTE, 'starts_at': '2026-12-17T06:00:00Z', 'questions': 1,
         'verification_grant': None, 'normalization_version': 2, 'payment_method': 'at_clinic'}
        | EMPTY | {'phone': '+919800000032'} | RECEIPT),
    'v2_unversioned': (
        'e01ab6eda80b1b02415e8e51d11a6019f78bae4482819a02cbb6b8cf3fd06593',
        '821aef62a854e113e1e68ee81e6c40dbf81cbde42e91d9f0f523de3f9e5e6b64',
        {'request_id': request_id(4), 'full_name': 'Synthetic Patient', 'email': 'visitor.four@example.com',
         'service_id': 'doctor-one-visit', 'quote_version': QUOTE, 'starts_at': '2026-12-17T06:00:00Z', 'questions': 1,
         'verification_grant': None, 'normalization_version': 2} | EMPTY | RECEIPT),
}


def reserve(body, merchant=None):
    """The real `Store.reserve` over a recording database port (as `test_owed_p4_reserve_code.reserve`), with the
    merchant checkout now passes for a version 1 or 2 request: none."""
    store, seen = Store.__new__(Store), []

    def call(statement, parameters=(), **_):
        seen.append((statement, parameters))
        return 'pending' if 'admit_checkout' in statement else {'code': 'existing', 'booking_id': 'synthetic'}
    store._call = call
    receipt = booking_settings(application_tests.environment()).receipt_key
    return store.reserve(CONTEXT, body, RECEIPT_SECRET, receipt, expected_merchant=merchant), seen


class OlderRequestShapesAfterTheMove(TestCase):
    """P4 I8: a request made on a 1.x page before the move and retried after it binds to its original fingerprint,
    which its committed admission holds, so the database answers it `existing` with its booking."""

    def assert_reserved(self, name, seen):
        receipt, golden, payload = RESERVED[name]
        (admit, admitted), (statement, parameters) = seen
        self.assertEqual(admit, ADMIT)
        self.assertEqual(statement, RESERVE)
        self.assertEqual(len(admitted), 4)
        self.assertEqual(len(parameters), 6)
        self.assertEqual((admitted[0], str(admitted[1]), admitted[2], admitted[3]),
                         (CONTEXT, REQUESTS[name]['request_id'], receipt, golden))
        self.assertEqual(tuple(parameters[:4]), tuple(admitted))
        self.assertEqual(parameters[4].obj, payload)
        self.assertEqual(request_fingerprint(parameters[4].obj), golden)
        # The helper `test_sql_v12_retired` plants a committed admission's fingerprint with is the same hash.
        self.assertEqual(fingerprint(parameters[4].obj), golden)

    def test_each_older_shape_sends_its_golden_fingerprint_and_payload(self):
        for name, body in REQUESTS.items():
            with self.subTest(name=name):
                answer, seen = reserve(deepcopy(body))
                self.assertEqual(answer, {'code': 'existing', 'booking_id': 'synthetic'})
                self.assert_reserved(name, seen)
                # Checkout reserves an older shape against no merchant: SQL NULL, never an object.
                self.assertIsNone(seen[1][1][5])
                payload = seen[1][1][4].obj
                for absent in ('promise', 'booking_for', 'declaration', 'language', 'person2', 'phone_grant', 'meeting',
                               'turnstile', 'turnstile_token'):
                    self.assertNotIn(absent, payload)
                self.assertEqual('normalization_version' in payload, name.startswith('v2'))

    def test_a_merchant_changes_neither_the_fingerprint_nor_the_payload(self):
        for name, body in REQUESTS.items():
            with self.subTest(name=name):
                _, seen = reserve(deepcopy(body), {'merchant_id': 'SyntheticMerchant'})
                self.assert_reserved(name, seen)
                self.assertEqual(seen[1][1][5].obj, {'merchant_id': 'SyntheticMerchant'})

    def test_a_retry_as_the_page_sends_it_again_keeps_its_fingerprint(self):
        same = (
            ('v1_minimal', {'email': '  VISITOR.ONE@EXAMPLE.COM  '}),
            ('v1_minimal', {'full_name': ' Synthetic Visitor ', 'starts_at': '2026-12-17T06:00:00+00:00'}),
            ('v1_per_question', {'email': 'visitor.two@EXAMPLE.com', 'questions': 3}),
            ('v2_at_clinic', {'email': 'Visitor.Three@example.com'}),
            ('v2_unversioned', {'normalization_version': 2}),
        )
        for name, changes in same:
            with self.subTest(name=name, changes=changes):
                body = dict(reversed(list((REQUESTS[name] | changes).items())))
                self.assert_reserved(name, reserve(body)[1])
        # A version 2 request keeps its email's local part as sent; version 1 lowercases it.
        _, seen = reserve(REQUESTS['v2_at_clinic'] | {'email': 'visitor.three@example.com'})
        self.assertEqual(seen[0][1][3], 'da840f2c48aa05bc5a92611196380ad03e72262ffd018be3ddf08cd21a437444')
        self.assertNotEqual(seen[0][1][3], RESERVED['v2_at_clinic'][1])
        # The version is part of a version 2 hash and absent from a version 1 hash.
        _, seen = reserve(REQUESTS['v1_minimal'] | {'normalization_version': 2})
        self.assertNotEqual(seen[0][1][3], RESERVED['v1_minimal'][1])

    def test_an_older_shape_without_its_email_never_reaches_the_database(self):
        for name, body in REQUESTS.items():
            for email in (None, '', '  '):
                with self.subTest(name=name, email=email):
                    with self.assertRaisesRegex(ValueError, 'Email is required for this request version'):
                        BookingRequest.model_validate(body | {'email': email})
                    store = Store.__new__(Store)
                    store._call = lambda *_, **__: self.fail('nothing may reach the database')
                    with self.assertRaises(ValueError):
                        store.reserve(CONTEXT, body | {'email': email}, RECEIPT_SECRET,
                                      booking_settings(application_tests.environment()).receipt_key)

    def test_a_changed_payload_fails_its_golden(self):
        # Proof that the golden bites: a copy of the real recording with one changed value fails it.
        _, seen = reserve(deepcopy(REQUESTS['v1_per_question']))
        self.assert_reserved('v1_per_question', seen)
        (admit, admitted), (statement, parameters) = seen
        payload = parameters[4].obj
        for name, changed in (('email case', payload | {'email': 'Visitor.Two@example.com'}),
                              ('the version kept', payload | {'normalization_version': 1}),
                              ('one note character', payload | {'notes': 'पहली बार\nSecond line'})):
            mutated = [(admit, admitted), (statement, (*parameters[:4], type(parameters[4])(changed), parameters[5]))]
            with self.subTest(name=name), self.assertRaises(AssertionError):
                self.assert_reserved('v1_per_question', mutated)
        other = [(admit, (*admitted[:3], 'e' * 64)), (statement, parameters)]
        with self.assertRaises(AssertionError):
            self.assert_reserved('v1_per_question', other)
