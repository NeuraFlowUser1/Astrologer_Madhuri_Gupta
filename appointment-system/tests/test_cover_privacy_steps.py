"""`approve-all` through the privacy tool's one step function: every policy, the standing reference, no policy name.

The step approves the five retention policies in their fixed order with the standing reference (chunk 04 D7) unless
the team gives its own reference, answers the saved approvals, and is refused before any statement when a single
policy is named with it.
"""
import unittest
from tools import privacy
from . import test_owed_p4_privacy_tools as base


class ApproveAll(unittest.TestCase):
    def test_every_policy_is_approved_in_order_with_the_standing_reference(self):
        connection=base.Connection({'configure_privacy_approval':({'saved':True},)})
        self.assertEqual(privacy.run(connection,'approve-all'),{'approvals':[{'saved':True}]*5})
        self.assertEqual([values for _,values in connection.calls],
                         [(policy,privacy.STANDING_REFERENCE) for policy in privacy.POLICIES])
        self.assertEqual(len(privacy.POLICIES),5)

    def test_the_team_may_give_its_own_reference(self):
        connection=base.Connection({'configure_privacy_approval':({'saved':True},)})
        privacy.run(connection,'approve-all',reference='  CASE-2027-0050 retention review ')
        self.assertEqual({values[1] for _,values in connection.calls},{'CASE-2027-0050 retention review'})

    def test_a_named_policy_is_refused_before_any_statement(self):
        for options in ({'policy':'erasure-request-v1'},{'policy':'erasure-request-v1','reference':'CASE-2027-0051'}):
            with self.subTest(options=options):
                connection=base.Connection({})
                with self.assertRaises(privacy.PrivacyStepError) as caught:privacy.run(connection,'approve-all',**options)
                self.assertEqual((str(caught.exception),connection.calls),('privacy_arguments_invalid',[]))


if __name__=='__main__':
    unittest.main()
