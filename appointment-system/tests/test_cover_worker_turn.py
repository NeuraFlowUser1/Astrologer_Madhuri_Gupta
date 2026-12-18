"""A worker turn carries exactly one admitted identity: a lane, a release digest and three real UUIDs, never nested.

A malformed lane or digest, any identity value that is not a canonical non-zero UUID string, a turn that is not a
`Turn`, or a second turn inside the first, is refused with `worker_identity_invalid`; the admitted turn is visible only
inside its block.
"""
import unittest
from uuid import uuid4
from appointment_system.recovery_contract import LANES
from appointment_system.worker_authority import Turn,admitted,current


def good():
    return dict(run_id=str(uuid4()),lane=sorted(LANES)[0],generation=str(uuid4()),release_digest='a'*64,lease_token=str(uuid4()))


class WorkerTurn(unittest.TestCase):
    def test_lane_and_release_digest_must_be_the_declared_ones(self):
        for change in ({'lane':'unknown-lane'},{'release_digest':'A'*64},{'release_digest':'a'*63},{'release_digest':'g'*64}):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'worker_identity_invalid'):Turn(**good()|change)

    def test_every_identity_value_is_a_canonical_non_zero_uuid_string(self):
        identifier=str(uuid4())
        for name in ('run_id','generation','lease_token'):
            for value in (uuid4(),identifier.upper(),identifier.replace('-',''),'00000000-0000-0000-0000-000000000000',None):
                with self.subTest(name=name,value=value),self.assertRaises(ValueError):Turn(**good()|{name:value})
        turn=Turn(**good());self.assertEqual(turn.parameters()[1:4:2],(turn.lane,turn.release_digest))

    def test_only_one_real_turn_is_admitted_at_a_time(self):
        turn=Turn(**good());self.assertIsNone(current())
        for value in (None,good(),'turn'):
            with self.subTest(value=type(value).__name__),self.assertRaisesRegex(ValueError,'worker_identity_invalid'):
                with admitted(value):self.fail('a non-turn was admitted')
        with admitted(turn):
            self.assertIs(current(),turn)
            with self.assertRaisesRegex(ValueError,'worker_identity_invalid'):
                with admitted(Turn(**good())):self.fail('a nested turn was admitted')
            self.assertIs(current(),turn)
        self.assertIsNone(current())


if __name__=='__main__':
    unittest.main()
