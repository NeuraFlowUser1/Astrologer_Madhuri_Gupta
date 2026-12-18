"""Chunk 04 C1 in the public read (migration 077; build map 11 section 4.4; plan section 11 C1, J2; decision RD-91):
`site.phone_code` and a direct promise's `phone_code` are the effective phone code (076's `phone_code_effective`): the
owner's switch, the SMS connection row `ready` and the code template registered in every language of the website. It
follows the configuration only, never a send result (never a fallback picked from a send result). This replaces chunk
03's C11 rule (the switch alone). On a real database; all invented."""
from uuid import uuid4

from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal

from . import owed_message_pack
from .owed_outbox import OutboxFixture
from .sql_public_read import PublicReadFixture


class PhoneCodeRead(OutboxFixture, PublicReadFixture):
    """Asha paid at the visit, the owner's code switch on, SMS connected and the pack (code template registered) loaded."""

    def setUp(self):
        super().setUp()
        self.everything()
        self.document['providers'][0]['payment'] = dict(self.document['providers'][0]['payment'], online=False)
        self.document['booking_verification'] = dict(self.document['booking_verification'], sms=True)
        self.use(self.document)
        self.db.sql('SELECT appointment_system.refresh_public_read();')

    def code(self):
        """The site's `phone_code`, the direct promise's, and the promise digest the read shows for her service."""
        answer = self.answer()
        her = [item for item in answer['providers'] if item['id'] == 'asha'][0]
        promise = self.promised()
        self.assertEqual(her['services'][0]['promise'], fingerprint(promise))
        self.assertEqual(promise['payment'], 'direct')
        self.assertEqual(self.stored(), answer['revision'])
        return answer['site']['phone_code'], promise['phone_code'], her['services'][0]['promise']

    def effective(self):
        return self.db.scalar('SELECT appointment_system.phone_code_effective(appointment_system.current_business());') == 't'


class Effective(PhoneCodeRead):
    def test_switch_connection_and_template_all_there_ask_for_the_code(self):
        on = self.code()
        self.assertEqual(on[:2], (True, True))
        self.assertTrue(self.effective())

    def test_the_switch_off_never_asks(self):
        self.document['booking_verification']['sms'] = False;self.use(self.document)
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.code()[:2], (False, False))

    def test_sms_not_connected_gives_the_person_check_and_moves_the_promise(self):
        """J2: the switch on while SMS is disconnected or was never connected: the read asks for Turnstile instead, and the
        direct promise changes, so a booking page holding the old one gets `promise_changed` at checkout."""
        on = self.code()
        self.connect('sms', state='disconnected')
        off = self.code()
        self.assertEqual(off[:2], (False, False))
        self.assertNotEqual(off[2], on[2])
        self.db.sql("DELETE FROM appointment_system.message_connections WHERE channel='sms';SELECT appointment_system.refresh_public_read();")
        self.assertEqual(self.code(), off)
        # Connected again (configure_message_connection refreshes the read itself): the code is back, the promise too.
        self.connect('sms')
        self.assertEqual(self.code(), on)

    def test_a_whatsapp_connection_does_not_stand_in_for_sms(self):
        self.db.sql("DELETE FROM appointment_system.message_connections WHERE channel='sms';SELECT appointment_system.refresh_public_read();")
        self.connect('whatsapp')
        self.assertEqual(self.code()[:2], (False, False))

    def test_the_code_template_missing_or_unregistered_in_one_language_gives_the_person_check(self):
        on = self.code()
        for name, pack in (('hi unregistered', owed_message_pack.build(unregistered=('code|sms|hi|-',))),
                           ('en unregistered', owed_message_pack.build(unregistered=('code|sms|en|-',))),
                           ('no code kind', owed_message_pack.build(kinds=[kind[0] for kind in owed_message_pack.KINDS if kind[0] != 'code']))):
            with self.subTest(name):
                self.load(pack)
                self.assertEqual(self.code()[:2], (False, False))
                self.load()
                self.assertEqual(self.code(), on)

    def test_without_any_pack_it_gives_the_person_check(self):
        self.db.sql('DELETE FROM appointment_system.message_packs;SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.code()[:2], (False, False))

    def test_a_language_of_the_website_the_pack_does_not_cover_gives_the_person_check(self):
        """Every language of the website must have the template: an English-only website with the same pack still asks."""
        self.document['languages'] = ['en']
        self.use(self.document)
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertTrue(self.effective())
        self.load(owed_message_pack.build(unregistered=('code|sms|hi|-',)))
        # Hindi's template does not matter to an English-only website.
        self.assertTrue(self.effective())
        self.load(owed_message_pack.build(unregistered=('code|sms|en|-',)))
        self.assertFalse(self.effective())

    def test_a_failed_send_or_a_failed_report_never_switches_it_off(self):
        """Configuration only (never a fallback picked from a send result): a code SMS that failed, and one MSG91 reported failed, change nothing."""
        on = self.code()
        challenge = str(uuid4())
        self.insert(subject='code', kind='code', recipient='visitor', channel='sms', lane='verification_sms', language='hi',
                    event_key='challenge:' + challenge + ':1', state='failed', not_sent_reason=None, last_error_code='provider_refused',
                    template_keys=['x'], pack_revision=1, attempts=3)
        self.insert(subject='code', kind='code', recipient='visitor', channel='sms', lane='verification_sms', language='hi',
                    event_key='challenge:' + challenge + ':2', state='delivery_unknown', not_sent_reason=None, template_keys=['x'],
                    pack_revision=1, attempts=1)
        self.db.sql('SELECT appointment_system.refresh_public_read();')
        self.assertEqual(self.code(), on)

    def test_the_online_promise_never_carries_it(self):
        self.document['providers'][0]['payment']['online'] = True;self.use(self.document)
        self.connect_account('asha')
        for state in ('ready', 'disconnected'):
            with self.subTest(sms=state):
                self.connect('sms', state=state)
                promise = self.promised()
                self.assertEqual(promise['payment'], 'online')
                self.assertNotIn('phone_code', promise)

    def test_both_routes_carry_it_on_the_direct_promise_only(self):
        self.document['providers'][0]['payment'] = dict(self.document['providers'][0]['payment'], online=True, direct=True)
        self.use(self.document);self.connect_account('asha')
        for state, expected in (('ready', True), ('disconnected', False)):
            with self.subTest(sms=state):
                self.connect('sms', state=state)
                direct = self.db.value("SELECT appointment_system.booking_promise_route('asha','asha-first','direct');")
                online = self.db.value("SELECT appointment_system.booking_promise_route('asha','asha-first','online');")
                self.assertEqual((direct['phone_code'], 'phone_code' in online), (expected, False))
                self.assertEqual(self.answer()['site']['phone_code'], expected)
                self.assertEqual([item for item in self.answer()['providers'] if item['id'] == 'asha'][0]['services'][0]['promises'],
                                 {'online': fingerprint(online), 'direct': fingerprint(direct)})

    def test_the_bound_counts_the_code_turning_off(self):
        """`public_read_largest_bytes`: `site.phone_code` true may still turn false (one byte more), so the guard counts it."""
        on = int(self.db.scalar('SELECT appointment_system.public_read_size();'))
        self.connect('sms', state='disconnected')
        off = int(self.db.scalar('SELECT appointment_system.public_read_size();'))
        # The bound does not move with readiness: with the code on it already held the one byte `false` adds.
        self.assertEqual(on, off)
