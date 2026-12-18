"""Chunk 04's "Needs a look" items in `site.state` (migration 081; build map 11 section 7; plan sections 11 C1 and 12 D4;
decision RD-91), in both layers. All invented.

- `channel_not_connected` (WhatsApp or SMS switched on, its connection not ready) and `phone_code_not_ready` (the
  phone-code switch on while `phone_code_effective` is false: `sms_not_connected`, else `code_not_registered`) are the
  database's (`studio_site_state`), the master's only; Python's `state_for` keeps them from every client key too.
- `direct_unguarded` is Python's alone (contract §17's one-layer list): the host's Turnstile value is out of the
  database's sight, so the master's answer carries `direct_guard` (the effective phone code and the listed people the read
  offers `direct`) and `plug_actions_b.guarded` turns it into items while no usable Turnstile value guards them, and removes
  it from every answer.
- The existing `payment_account` item may name the website's own account (`provider_id` null, RD-90), listed last.
"""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase, mock

from appointment_system import plug_actions_b as part_b
from appointment_system import plug_routes
from appointment_system.plug_catalogue import FEATURES, effective
from appointment_system.settings import BusinessSettings
from tools.checks.sql_target import literal
from . import owed_message_pack
from .plug_fixtures import install
from .test_plug_catalogue_b import Handlers
from .test_sql_plug_catalogue import CatalogueFixture, two_providers

NEW_KINDS = ('channel_not_connected', 'phone_code_not_ready', 'direct_unguarded')
ANSWER = {'code': 'ok', 'booking': {'enabled': True}, 'timezone': 'Asia/Kolkata', 'today': '2030-01-10',
          'providers': [{'id': 'asha'}, {'id': 'meera'}], 'counts': [], 'items': [{'kind': 'team_message'}],
          'figures': {'bookings_today': 0}}
GUARD = {'phone_code': False, 'providers': ['asha', 'meera']}
UNGUARDED = [{'kind': 'direct_unguarded', 'provider_id': 'asha'}, {'kind': 'direct_unguarded', 'provider_id': 'meera'}]


class Guarded(TestCase):
    def test_no_phone_code_and_no_turnstile_names_each_person_offering_direct(self):
        shown = part_b.guarded(ANSWER | {'direct_guard': GUARD}, None)
        self.assertNotIn('direct_guard', shown)
        self.assertEqual(shown['items'], ANSWER['items'] + UNGUARDED)
        self.assertEqual(ANSWER['items'], [{'kind': 'team_message'}])

    def test_a_usable_turnstile_or_an_effective_phone_code_guards_them(self):
        for guard, turnstile in ((GUARD, object()), (GUARD | {'phone_code': True}, None),
                                 (GUARD | {'providers': []}, None)):
            with self.subTest(guard=guard, turnstile=turnstile):
                shown = part_b.guarded(ANSWER | {'direct_guard': guard}, turnstile)
                self.assertEqual(shown, ANSWER)

    def test_an_answer_without_a_guard_or_with_one_it_cannot_read(self):
        self.assertIs(part_b.guarded(ANSWER, None), ANSWER)
        for guard in (None, [], {'phone_code': 0, 'providers': ['asha']}, {'phone_code': False, 'providers': 'asha'}):
            with self.subTest(guard=guard):
                self.assertEqual(part_b.guarded(ANSWER | {'direct_guard': guard}, None), ANSWER)
        without_items = {name: value for name, value in ANSWER.items() if name != 'items'}
        self.assertEqual(part_b.guarded(without_items | {'direct_guard': GUARD}, None)['items'], UNGUARDED)

    def test_the_new_items_are_the_master_s_only(self):
        items = [{'kind': 'channel_not_connected', 'channel': 'sms'},
                 {'kind': 'phone_code_not_ready', 'reason': 'sms_not_connected'}] + UNGUARDED
        answer = ANSWER | {'items': items}
        self.assertIs(part_b.state_for(answer, None), answer)
        for kind in NEW_KINDS:
            self.assertIsNone(part_b.ITEM_FEATURES[kind])
        for grants in (sorted(FEATURES), ['bookings.see'], []):
            with self.subTest(grants=grants):
                self.assertEqual(part_b.state_for(answer, effective(grants))['items'], [])


class Handler(Handlers):
    def test_the_master_s_answer_gains_the_items_and_never_carries_the_guard(self):
        self.company.answers = {'studio_site_state': ANSWER | {'direct_guard': GUARD},
                                'control_control_status': {'progress': 'effective'}}
        status, answer = self.run_action('site.state')
        self.assertEqual(status, 200)
        self.assertNotIn('direct_guard', answer)
        self.assertEqual(answer['items'], ANSWER['items'] + UNGUARDED)
        # The host's "are you a person" value guards them.
        self.wiring = SimpleNamespace(**{name: getattr(self.wiring, name) for name in self.wiring.__dataclass_fields__})
        self.wiring.turnstile = object()
        status, answer = self.run_action('site.state')
        self.assertEqual((status, answer['items']), (200, ANSWER['items']))
        self.assertNotIn('direct_guard', answer)

    def test_a_client_key_never_sees_the_guard_or_the_items(self):
        self.company.answers = {'studio_site_state': ANSWER | {'direct_guard': GUARD},
                                'control_control_status': {'progress': 'effective'}}
        status, answer = self.run_action('site.state', role='client_owner')
        self.assertEqual((status, answer['items']), (200, []))
        self.assertNotIn('direct_guard', answer)
        self.store.answers = {'studio_site_state': ANSWER | {'direct_guard': GUARD}}
        status, answer = self.run_action('site.state', role='client_staff')
        self.assertEqual((status, answer['items']), (200, []))
        self.assertNotIn('direct_guard', answer)


class HostValues(TestCase):
    """The plug's wiring builds the host's MSG91 connector and message mode (for lane M's channel actions) and its usable
    Turnstile check (for `direct_unguarded`), as `hosting.py` builds them."""

    def test_turnstile_only_when_usable(self):
        from appointment_system.turnstile import Turnstile
        usable = Turnstile('0x4AAAAAAA.synthetic-secret', 'practice.example.test', 'production')
        test_secret = Turnstile('1x' + '0' * 31 + 'AA', 'practice.example.test', 'production')
        for found, expected in ((usable, usable), (test_secret, None), (None, None)):
            with self.subTest(found=found), mock.patch.object(Turnstile, 'from_environment', return_value=found):
                self.assertIs(plug_routes.host_turnstile({}), expected)

    def test_messages_from_the_host_values_or_none_without_the_module(self):
        from appointment_system import plug_actions_messages
        with mock.patch('appointment_system.msg91.host_msg91', return_value=('connector', None, {})) as msg91, \
                mock.patch('appointment_system.message_mode.message_mode', return_value='mode') as mode:
            host = plug_routes.host_messages({'X': '1'}, development=True)
        self.assertIsInstance(host, plug_actions_messages.MessageHost)
        self.assertEqual((host.connector, host.mode), ('connector', 'mode'))
        msg91.assert_called_once_with({'X': '1'})
        mode.assert_called_once_with({'X': '1'}, development=True)
        with mock.patch.object(plug_routes, 'lane_module', return_value=None):
            self.assertIsNone(plug_routes.host_messages({}))


def with_routes(document, *, direct=('asha',)):
    """The document with each named person offering paying at the visit too (A1, `payment.direct`)."""
    document = deepcopy(document)
    for item in document['providers']:
        if item['id'] in direct:
            item['payment'] = dict(item['payment'], direct=True)
    return BusinessSettings.parse(document).document


class InTheDatabase(CatalogueFixture):
    FORGET = ('DELETE FROM appointment_system.message_connections;DELETE FROM appointment_system.message_packs;'
              "DELETE FROM appointment_system.provider_payment_accounts WHERE provider_id IS NULL;")

    def setUp(self):
        super().setUp()
        self.db.sql(self.FORGET)
        self.addCleanup(self.db.sql, self.FORGET)
        self.addCleanup(install, self.db, self.declared, two_providers())

    def use(self, document):
        install(self.db, self.declared, document)

    def state(self, holder=None):
        return self.call(holder or self.master, 'studio_site_state')

    def kinds(self, answer, *kinds):
        return [item for item in answer['items'] if item['kind'] in kinds]

    def connect(self, channel, state='ready'):
        self.db.value('SELECT appointment_system.configure_message_connection(' + literal(channel) + ',' + literal(state) +
                      ",'practice',NULL);")

    def document(self, *, channels=None, sms_code=False, direct=('asha',)):
        document = with_routes(two_providers(), direct=direct)
        if channels is not None:
            document['messages']['channels'] = dict(document['messages']['channels'], **channels)
        document['booking_verification'] = dict(document['booking_verification'], sms=sms_code)
        return document

    def test_a_channel_switched_on_whose_connection_is_not_ready(self):
        self.use(self.document(channels={'whatsapp': True, 'sms': True}))
        self.assertEqual(self.kinds(self.state(), 'channel_not_connected'),
                         [{'kind': 'channel_not_connected', 'channel': 'whatsapp'},
                          {'kind': 'channel_not_connected', 'channel': 'sms'}])
        self.connect('whatsapp')
        self.connect('sms', 'disconnected')
        self.assertEqual(self.kinds(self.state(), 'channel_not_connected'),
                         [{'kind': 'channel_not_connected', 'channel': 'sms'}])
        self.connect('sms')
        self.assertEqual(self.kinds(self.state(), 'channel_not_connected'), [])
        # Switched off: never an item, connected or not.
        self.db.sql(self.FORGET)
        self.use(self.document(channels={'whatsapp': False, 'sms': False}))
        self.assertEqual(self.kinds(self.state(), 'channel_not_connected'), [])

    def test_the_phone_code_switch_on_while_the_code_cannot_act(self):
        self.use(self.document(sms_code=True))
        self.assertEqual(self.kinds(self.state(), 'phone_code_not_ready'),
                         [{'kind': 'phone_code_not_ready', 'reason': 'sms_not_connected'}])
        self.connect('sms', 'disconnected')
        self.assertEqual(self.kinds(self.state(), 'phone_code_not_ready')[0]['reason'], 'sms_not_connected')
        self.connect('sms')
        self.assertEqual(self.kinds(self.state(), 'phone_code_not_ready'),
                         [{'kind': 'phone_code_not_ready', 'reason': 'code_not_registered'}])
        # The pack with the code template registered in every language: the code acts, nothing to look at.
        self.db.value('SELECT appointment_system.configure_message_pack(' + literal(owed_message_pack.build()) +
                      "::jsonb,'Synthetic pack');")
        self.assertEqual(self.db.scalar('SELECT appointment_system.phone_code_effective(appointment_system.current_business());'),
                         't')
        answer = self.state()
        self.assertEqual(self.kinds(answer, 'phone_code_not_ready'), [])
        self.assertIs(answer['direct_guard']['phone_code'], True)
        # The switch off: never an item.
        self.db.sql(self.FORGET)
        self.use(self.document(sms_code=False))
        self.assertEqual(self.kinds(self.state(), 'phone_code_not_ready'), [])

    def test_the_master_s_guard_names_the_listed_people_offering_direct(self):
        self.use(self.document(direct=('asha',)))
        self.assertEqual(self.state()['direct_guard'], {'phone_code': False, 'providers': ['asha']})
        self.use(self.document(direct=('asha', 'meera')))
        self.assertEqual(self.state()['direct_guard'], {'phone_code': False, 'providers': ['asha', 'meera']})
        hidden = self.document(direct=('asha', 'meera'))
        hidden['providers'][1]['shown'] = False
        self.use(hidden)
        self.assertEqual(self.state()['direct_guard']['providers'], ['asha'])

    def test_a_client_key_gets_none_of_it_from_the_database(self):
        self.use(self.document(channels={'whatsapp': True, 'sms': True}, sms_code=True))
        master = self.state()
        self.assertEqual({item['kind'] for item in master['items']} & set(NEW_KINDS),
                         {'channel_not_connected', 'phone_code_not_ready'})
        for holder in (self.owner, self.asha):
            with self.subTest(holder=holder is self.asha):
                answer = self.state(holder)
                self.assertNotIn('direct_guard', answer)
                self.assertEqual(self.kinds(answer, *NEW_KINDS), [])

    def test_the_website_s_payment_account_is_named_by_no_provider_and_listed_last(self):
        self.use(self.document())
        self.db.sql("INSERT INTO appointment_system.provider_payment_accounts(provider_id,merchant_id,mode,state) "
                    "VALUES(NULL,'SyntheticMerchantSite','test','waiting');")
        accounts = self.kinds(self.state(), 'payment_account')
        self.assertEqual(accounts[-1]['provider_id'], None)
        self.assertEqual(accounts[-1]['state'], 'waiting')
