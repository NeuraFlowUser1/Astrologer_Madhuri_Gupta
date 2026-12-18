"""Chunk 04 lane K (plan chunk-04 §7 B3, §19.2; build map 11 §6; RD-92): the private link on a real database.

`api_booking_link` answers a booking's receipt facts and its current `link_epoch` (never the note, the preparation, the
age, the booker, the phone or the email), and `link_unavailable` for an unknown or erased booking; a contact correction
raises the epoch (078), so the link made before it stops. End to end through the Python route and the web login: a
valid token opens; a raised epoch, an erased record and one changed character of the MAC (the deliberate break) answer
`link_unavailable`. All invented.
"""
import json
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from appointment_system import booking_link as bl
from appointment_system.configuration import installation
from appointment_system.secret_configuration import booking_settings
from tools.checks.sql_target import literal
from .sql_settings_v3 import WEB
from .sql_store import IsolatedStore
from .test_application import environment
from .test_booking_link import BOOKING, changed, link_keys
from .test_sql_booker_erasure import erased
from .test_sql_booking_lookup import NOTE_WORDS, LookupFixture
from .test_sql_owed_phone_code import PHONE


class LinkSQL(LookupFixture):
    def link(self, booking):
        return self.db.value('SELECT appointment_system.api_booking_link(' + literal(booking) + '::uuid,' + literal(self.epoch) +
                             '::uuid);', role=WEB)

    def test_a_booking_answers_its_facts_and_epoch_and_nothing_private(self):
        self.first = self.copy(self.first, booking_for='other', booker_name='Ravi Menon', relation='spouse', age_years=34)
        answer = self.link(self.first)
        self.assertEqual((answer['code'], answer['link_epoch']), ('ok', 1))
        self.assertEqual(answer['booking']['request_id'], self.db.scalar(
            'SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(self.first) + ';'))
        text = json.dumps(answer)
        for private in (NOTE_WORDS, 'Ravi Menon', 'spouse', PHONE, 'meera@example.test', '"age_years"', '"preparation"'):
            self.assertNotIn(private, text)

    def test_an_unknown_or_erased_booking_is_unavailable(self):
        self.assertEqual(self.link(str(uuid4())), {'code': 'link_unavailable'})
        erased(self.db, self.first)
        self.assertEqual(self.link(self.first), {'code': 'link_unavailable'})

    def test_a_contact_correction_raises_the_epoch(self):
        correction = self.staff('studio_support_change', str(uuid4()), self.request_of(self.first), 1, 'contact_correction',
                                'Synthetic correction', None, 'meera.new@example.test', '+919876543266')
        self.assertEqual((correction['code'], correction['revision']), ('contact_corrected', 2), correction)
        self.assertEqual(self.link(self.first)['link_epoch'], 2)

    def test_no_epoch_is_refused(self):
        result = self.db.sql('SELECT appointment_system.api_booking_link(' + literal(self.first) + '::uuid,NULL);', role=WEB, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('lookup admission unavailable', result.stderr)

    def request_of(self, booking):
        return self.db.scalar('SELECT request_id FROM appointment_system.bookings WHERE id=' + literal(booking) + ';')


class LinkEndToEnd(LookupFixture):
    """The Python route on the web login, as a visitor's page posts the token after `#k=`."""

    def client(self, keys):
        app = FastAPI()

        @app.middleware('http')
        async def activation(request: Request, call_next):
            request.state.booking_activation_epoch = self.epoch
            return await call_next(request)
        bl.add_link_route(app, IsolatedStore(self.db, WEB), booking_settings(environment()), keys, lambda request: '203.0.113.9')
        return TestClient(app, base_url=installation()['origin'])

    def post(self, client, token):
        return client.post(bl.PATH, json={'token': token}, headers={'Origin': installation()['origin']})

    def test_valid_raised_erased_and_broken(self):
        keys = link_keys()
        client = self.client(keys)
        token = keys.token(self.first, 1)
        answer = self.post(client, token)
        self.assertEqual((answer.status_code, answer.json()['kind']), (200, 'detail'), answer.text)
        self.assertNotIn(NOTE_WORDS, answer.text)
        self.assertEqual(self.post(client, changed(token)).status_code, 404)
        self.assertEqual(self.post(client, keys.token(BOOKING, 1)).status_code, 404)
        self.db.sql('UPDATE appointment_system.bookings SET link_epoch=2 WHERE id=' + literal(self.first) + ';')
        self.assertEqual(self.post(client, token).json()['code'], 'link_unavailable')
        fresh = keys.token(self.first, 2)
        self.assertEqual(self.post(client, fresh).status_code, 200)
        erased(self.db, self.first)
        self.assertEqual(self.post(client, fresh).status_code, 404)
