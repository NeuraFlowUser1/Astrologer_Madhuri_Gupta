"""Chunk 04 lane K (plan chunk-04 §7 B3, §19.2; build map 11 §6; RD-92): the private link (`booking_link.py`).

The token `l1.<key id>.<booking id>.<MAC>`: its one spelling; the ring of its own purpose, bound to this installation and
environment; a valid token opens the booking's receipt facts (never the note, the preparation, the age, the booker or
the phone); a wrong MAC (one changed character: the deliberate break of plan §19.2), another key id, a key removed
from the ring, a raised `link_epoch`, an erased or unknown booking, another installation's token and every malformed
token answer the same `link_unavailable` (404); a key rotated out but kept in the ring still opens; the request is
admitted like the lookup's; the pack's `link` and `linkKey` for messages; the ring shares no key with the booking's rings
or the phone code's, or the host leaves the link off (security review 04 N2). The database side is in
`test_sql_booking_link`.
"""
import unittest
from unittest import mock
from uuid import UUID, uuid4

from appointment_system import booking_link as bl
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.errors import Rejected
from appointment_system.hosting import create_hosted_application, optional
from appointment_system.keys import KeyRing, encode
from appointment_system.secret_configuration import booking_settings
from appointment_system.serialization import canonical
from .test_application import environment
from .test_lookup_routes import EPOCH, NOW, PRIVATE, FakeStore, Harness, receipt_row
from .test_owed_p4_message_delivery import code_keys

BOOKING = '0f9e8d7c-6b5a-4c3d-8e2f-1a0b9c8d7e6f'


def ring_value(keys, active, *, installation_id=None, purpose=bl.PURPOSE):
    facts = installation()
    return canonical({'version': 1, 'installation_id': installation_id or facts['installation_id'],
                      'environment': facts['environment'], 'purpose': purpose, 'active': active,
                      'keys': {key_id: encode(bytes([byte]) * 32) for key_id, byte in keys.items()}})


def link_keys(keys=None, active='k1', *, installation_id=None, **options):
    if installation_id is not None:
        # Another installation's ring (its host value would never load here: the audience is checked).
        return bl.LinkKeys(KeyRing(installation_id, installation()['environment'], bl.PURPOSE, active,
                                   tuple((key_id, bytes([byte]) * 32) for key_id, byte in (keys or {'k1': 41}).items())))
    return bl.LinkKeys.from_environment({bl.LINK_KEYS: ring_value(keys or {'k1': 41}, active, **options)})


def changed(token, place=-1):
    """The token with one character of its MAC changed."""
    character = token[place]
    return token[:place] + ('0' if character != '0' else '1') + (token[place + 1:] if place != -1 else '')


class Token(unittest.TestCase):
    def test_one_spelling_per_booking(self):
        keys = link_keys()
        token = keys.token(BOOKING, 1)
        self.assertRegex(token, r'\Al1\.k1\.[A-Za-z0-9_-]{22}\.[a-f0-9]{64}\Z')
        self.assertEqual(bl.parse(token)[:2], ('k1', UUID(BOOKING)))
        self.assertEqual(bl.booking_part(BOOKING), token.split('.')[2])
        part = token.split('.')[2]
        # The same 16 bytes with stray bits in the last character, or any other shape, is not a token.
        stray = part[:-1] + chr(ord(part[-1]) + 1)
        for value in (token.replace(part, stray), token + '.', 'l2' + token[2:], token.upper(), token[:-1],
                      'l1.K1.' + part + '.' + 'a' * 64, 'l1.k1.' + part[:-1] + '=.' + 'a' * 64, None, 7, ''):
            with self.subTest(value=value):
                self.assertIsNone(bl.parse(value))
        with self.assertRaises(ValueError):
            bl.epoch_text(0)
        with self.assertRaises(ValueError):
            bl.epoch_text(True)

    def test_the_ring_is_its_own_purpose_and_installation(self):
        with self.assertRaises((Rejected, ValueError, KeyError)):
            bl.LinkKeys.from_environment({})
        with self.assertRaises(Rejected):
            link_keys(purpose='phone-code-digest')
        with self.assertRaises(ValueError):
            bl.LinkKeys(KeyRing(installation()['installation_id'], installation()['environment'], 'risk', 'k1',
                                (('k1', bytes([1]) * 32),)))
        with self.assertRaises(Rejected):
            bl.LinkKeys.from_environment({bl.LINK_KEYS: ring_value({'k1': 41}, 'k1', installation_id=str(uuid4()))})
        self.assertNotIn('k1', repr(link_keys()))

    def test_what_opens_and_what_does_not(self):
        keys = link_keys()
        token = keys.token(BOOKING, 3)
        key_id, booking, mac = bl.parse(token)
        self.assertTrue(keys.matches(key_id, booking, 3, mac))
        self.assertFalse(keys.matches(key_id, booking, 4, mac))                       # the epoch raised
        self.assertFalse(keys.matches(key_id, uuid4(), 3, mac))                        # another booking
        self.assertFalse(keys.matches(key_id, booking, 3, changed(token).split('.')[3]))  # one character changed
        self.assertFalse(keys.matches('k2', booking, 3, mac))                          # a key id the ring lacks
        self.assertFalse(keys.matches(key_id, booking, 0, mac))
        self.assertFalse(keys.matches(key_id, booking, 3, 'A' * 64))
        # Rotation: k2 active, k1 kept -> the old link still opens and new links name k2; k1 removed -> it does not.
        rotated = link_keys({'k1': 41, 'k2': 42}, 'k2')
        self.assertTrue(rotated.matches(key_id, booking, 3, mac))
        self.assertTrue(rotated.token(BOOKING, 3).startswith('l1.k2.'))
        self.assertFalse(link_keys({'k2': 42}, 'k2').matches(key_id, booking, 3, mac))
        # Another installation's ring (the same key bytes) never matches this one's token.
        other = link_keys(installation_id=str(uuid4()))
        self.assertFalse(other.matches(key_id, booking, 3, mac))

    def test_the_pack_link_for_messages(self):
        keys = link_keys()
        values = bl.message_values(keys, BOOKING, 2, 'https://clinic.example.test/my-booking#k={linkKey}')
        self.assertEqual(values['link'], 'https://clinic.example.test/my-booking#k=' + values['linkKey'])
        self.assertEqual(values['linkKey'], keys.token(BOOKING, 2))
        for arguments in ((None, BOOKING, 2, 'https://clinic.example.test/#k={linkKey}'),
                          (keys, BOOKING, 2, None), (keys, BOOKING, 2, 'https://clinic.example.test/my-booking')):
            self.assertEqual(bl.message_values(*arguments), {})


class Route(Harness):
    def post(self, client, token, headers=None):
        return client.post(bl.PATH, json={'token': token}, headers=headers or self.headers)

    def opened(self, epoch=1, **row):
        return {'code': 'ok', 'link_epoch': epoch, 'server_now': NOW.isoformat(), 'booking': receipt_row(uuid4(), **row)}

    def test_a_valid_link_opens_the_booking_s_receipt_facts_only(self):
        keys = link_keys()
        store = FakeStore(booking_link=self.opened(5))
        client = self.build(store, link_keys=keys)
        answer = self.post(client, keys.token(BOOKING, 5))
        body = answer.json()
        self.assertEqual((answer.status_code, body['kind'], body['receipt']['service_name']), (200, 'detail', 'First visit'))
        self.assertFalse(any(key in body['receipt'] for key in PRIVATE))
        (_, booking, epoch), = store.named('booking_link')
        self.assertEqual((str(booking), epoch), (BOOKING, EPOCH))
        self.assertEqual(store.named('limits')[0][2], EPOCH)

    def test_every_bad_token_answers_the_same(self):
        keys = link_keys()
        token = keys.token(BOOKING, 1)
        unavailable = (404, {'code': 'link_unavailable', 'message': 'This link no longer opens a booking.'})
        cases = [(changed(token), self.opened(1), True),                           # wrong MAC (deliberate break)
                 (token, self.opened(2), True),                                    # epoch raised by a correction
                 (token, {'code': 'link_unavailable'}, True),                      # erased or unknown booking
                 (link_keys({'k9': 49}, 'k9').token(BOOKING, 1), self.opened(1), False),  # a key id the ring lacks
                 (link_keys(installation_id=str(uuid4())).token(BOOKING, 1), self.opened(1), True),  # another installation
                 ('not a token', self.opened(1), False),
                 (token[:-1], self.opened(1), False)]
        for value, stored, asked in cases:
            with self.subTest(value=value[:30], stored=stored.get('link_epoch')):
                store = FakeStore(booking_link=stored)
                client = self.build(store, link_keys=keys)
                answer = self.post(client, value)
                self.assertEqual((answer.status_code, answer.json()), unavailable)
                self.assertEqual(bool(store.named('booking_link')), asked)
        store = FakeStore(booking_link=self.opened(1))
        client = self.build(store, link_keys=None)
        self.assertEqual(self.post(client, token).status_code, 404)
        self.assertEqual(store.named('booking_link'), [])

    def test_admission_and_shapes(self):
        keys = link_keys()
        store = FakeStore(booking_link=self.opened(1))
        client = self.build(store, link_keys=keys)
        answer = self.post(client, keys.token(BOOKING, 1), headers={'Origin': 'https://other.example.test'})
        self.assertEqual((answer.status_code, answer.json()['code']), (403, 'access_unavailable'))
        self.assertEqual(store.named('booking_link'), [])
        for body in ({}, {'token': keys.token(BOOKING, 1), 'extra': 1}, {'token': 7}, {'token': 'x' * 201}):
            self.assertEqual(client.post(bl.PATH, json=body, headers=self.headers).status_code, 422, body)
        for stored in (None, {'code': 'ok'}, {'code': 'ok', 'link_epoch': '1', 'booking': {}}, {'code': 'other'},
                       {'code': 'ok', 'link_epoch': 1, 'booking': None}):
            store.answers['booking_link'] = stored
            with self.subTest(stored=stored), self.assertRaises(StorageUnavailable):
                self.post(client, keys.token(BOOKING, 1))


class Separation(unittest.TestCase):
    """Security review 04 N2: the link's ring stands apart from the booking's rings (receipt 1, context 2, risk 3 in
    test_application's environment) and the phone code's (digest 7, message values 8 in code_keys)."""

    def setUp(self):
        self.settings = booking_settings(environment())

    def test_a_ring_apart_is_kept_and_one_sharing_a_key_is_refused(self):
        keys = link_keys()
        self.assertIs(bl.separate(keys, self.settings), keys)
        self.assertIs(bl.separate(keys, self.settings, code_keys()), keys)
        for byte, code in ((1, None), (2, None), (3, None), (7, code_keys()), (8, code_keys())):
            with self.subTest(byte=byte):
                with self.assertRaises(Rejected):
                    bl.separate(link_keys({'k1': byte}), self.settings, code)
        # A key kept only for old links counts too; so does another installation's ring.
        with self.assertRaises(Rejected):
            bl.separate(link_keys({'k1': 41, 'k0': 1}), self.settings)
        with self.assertRaises(Rejected):
            bl.separate(link_keys(installation_id=str(uuid4())), self.settings)

    def test_the_host_value_loads_only_apart(self):
        self.assertIsInstance(bl.keys_from_environment({bl.LINK_KEYS: ring_value({'k1': 41}, 'k1')}, self.settings, code_keys()),
                              bl.LinkKeys)
        for value in ({bl.LINK_KEYS: ring_value({'k1': 7}, 'k1')}, {}):
            self.assertIsNone(optional(bl.keys_from_environment, value, self.settings, code_keys()))


class Hosted(unittest.TestCase):
    """hosting.py loads the ring beside the others (test_hosting's harness, as test_owed_p4b_evidence uses it)."""

    def setUp(self):
        from . import test_hosting as hosting_tests
        self.base = hosting_tests.Hosting('test_configuration_evidence_shows_whether_saved_work_can_ring_the_worker')
        self.base.setUp()
        for item in self.base.patches:
            self.addCleanup(item.stop)
        self.base.patches[:] = []

    def test_a_ring_sharing_a_key_leaves_the_link_off(self):
        for keys, built in (({'k1': 41}, True), ({'k1': 1}, False), ({'k1': 41, 'k0': 3}, False)):
            with self.subTest(keys=keys):
                calls = []
                with mock.patch('appointment_system.booking_lookup.add_my_booking_routes',
                                lambda *arguments, **options: calls.append(options['link_keys'])):
                    create_hosted_application(self.base.env | {bl.LINK_KEYS: ring_value(keys, 'k1')}, release_digest='a' * 64)
                [given] = calls
                self.assertEqual(isinstance(given, bl.LinkKeys), built)


if __name__ == '__main__':
    unittest.main()
