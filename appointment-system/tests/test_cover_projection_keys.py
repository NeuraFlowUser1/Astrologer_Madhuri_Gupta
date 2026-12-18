"""A display-state key is accepted only in its one canonical spelling.

The key is 32 bytes written as unpadded-alphabet base64 with its single `=`; a spelling that decodes to the same
length but is not the canonical one (non-zero spare bits in the last character) is refused like any other key, so two
different strings never name the same secret.
"""
import base64
import unittest
from appointment_system.projection import key
from appointment_system.service_control import ControlError


class ProjectionKeys(unittest.TestCase):
    def test_only_the_canonical_spelling_of_a_32_byte_key_is_accepted(self):
        canonical=base64.urlsafe_b64encode(b'\x07'*32).decode()
        self.assertEqual(key(canonical),b'\x07'*32)
        for spelling in (canonical[:42]+'B=','A'*42+'B=','A'*42+'_='):
            with self.subTest(spelling=spelling[-3:]):
                self.assertEqual(len(base64.b64decode(spelling,altchars=b'-_',validate=True)),32)
                with self.assertRaisesRegex(ControlError,'projection_configuration'):key(spelling)


if __name__=='__main__':
    unittest.main()
