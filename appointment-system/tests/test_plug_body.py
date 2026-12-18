"""The plug's bodies (contract `docs/room-plug.md` §1): the engine's JSON rules within the action's limit."""
import json
import unittest

from appointment_system.plug_body import MAX_BODY, MAX_PACK_BODY, MAX_SETTINGS_BODY, body_limit, decode_body
from appointment_system.plug_token import PlugRefused


class Limits(unittest.TestCase):
    def test_limits(self):
        self.assertEqual((MAX_BODY, MAX_SETTINGS_BODY), (16384, 135168))
        self.assertEqual(body_limit('fees.save'), 135168)
        self.assertEqual(body_limit('website.save'), 135168)
        self.assertEqual(body_limit('settings.save'), 16384)
        for action in ('fees.read', 'hours.save', 'website.read', 'plug.hello', 'unknown', 'messages.state',
                       'messages.connect', 'messages.check', 'messages.disconnect'):
            self.assertEqual(body_limit(action), 16384)
        # Chunk 04 (plan C3, build map 11 section 7): the approved-ids rows and a message pack of up to 1 MiB.
        self.assertEqual(body_limit('messages.ids'), 135168)
        self.assertEqual((MAX_PACK_BODY, body_limit('messages.pack_load')), (1114112, 1114112))


class Decoding(unittest.TestCase):
    def refused(self, raw, limit=MAX_BODY):
        with self.assertRaises(PlugRefused) as raised:
            decode_body(raw, limit)
        self.assertEqual((raised.exception.code, raised.exception.status), ('plug_refused', 401))

    def test_valid_bodies_any_escape_and_raw_utf8(self):
        self.assertEqual(decode_body(b'{}', MAX_BODY), {})
        self.assertEqual(decode_body('{"a":"\\u0906\\u0936\\u093e","b":"आशा"}'.encode(), MAX_BODY),
                         {'a': 'आशा', 'b': 'आशा'})
        self.assertEqual(decode_body(b' { "n" : -0 , "big": 9223372036854775807 } ', MAX_BODY), {'n': 0, 'big': 2 ** 63 - 1})

    def test_the_limit_counts_bytes_received(self):
        document = {'x': 'आ' * 100}
        raw = json.dumps(document, ensure_ascii=False, separators=(',', ':')).encode()
        self.assertEqual(decode_body(raw, len(raw)), document)
        self.refused(raw, len(raw) - 1)

    def test_a_largest_allowed_hindi_settings_body(self):
        reason = 'आ' * ((MAX_SETTINGS_BODY - 40) // 3)
        raw = json.dumps({'reason': reason}, ensure_ascii=False, separators=(',', ':')).encode()
        self.assertLessEqual(len(raw), MAX_SETTINGS_BODY)
        self.assertGreater(len(raw), 131072)
        self.assertEqual(decode_body(raw, body_limit('website.save'))['reason'], reason)

    def test_refusals(self):
        # The engine's own depth rule (serialization._bounded): the object is depth 0, so 32 arrays inside it pass.
        deepest = b'{"a":' + b'[' * 32 + b']' * 32 + b'}'
        self.assertIsInstance(decode_body(deepest, MAX_BODY)['a'], list)
        nested = b'{"a":' + b'[' * 33 + b']' * 33 + b'}'
        for raw in (b'', b'[]', b'1', b'"x"', b'null', b'{"a":1,"a":2}', b'{"a":1.5}', b'{"a":1e3}', b'{"a":NaN}',
                    b'{"a":Infinity}', b'{"a":-Infinity}', b'\xef\xbb\xbf{}', b'{"a":"\xff"}', b'{a:1}',
                    b'{"a":9223372036854775808}', nested, b'[' * 100000):
            with self.subTest(raw=raw[:30]):
                self.refused(raw)

    def test_a_largest_allowed_pack_body(self):
        # Chunk 04 (plan C3): a pack body near 1 MiB decodes within the pack row's limit and not within any other.
        pack = {'words': ['आशा' * 30] * 3800}
        raw = json.dumps({'operation_id': 'x', 'pack': pack}, ensure_ascii=False, separators=(',', ':')).encode()
        self.assertLessEqual(len(raw), MAX_PACK_BODY)
        self.assertGreater(len(raw), 1000000)
        self.assertEqual(decode_body(raw, body_limit('messages.pack_load'))['pack'], pack)
        self.refused(raw, body_limit('messages.ids'))

    def test_wrong_arguments(self):
        self.refused('{}')
        self.refused(b'{}', 1)
        # Chunk 04 (plan C3): the largest limit is the pack row's; above it no body is decoded.
        self.refused(b'{}', MAX_PACK_BODY + 1)
        self.refused(b'{}', '16384')


if __name__ == '__main__':
    unittest.main()
