from copy import deepcopy
from unittest import TestCase
from appointment_system.settings import Installation
from appointment_system.errors import Rejected
from .fixtures import installation

class PaymentReadiness(TestCase):
    # Chunk 03 (plan section 8.1): `expected_merchant` (the installation's one merchant) and `payment_availability`
    # (version 2's methods) left with versions 1 and 2; their four tests are listed in `removed-tests.md`. Format 3's
    # readiness (`ready_accounts`) keeps its tests where checkout uses it (`test_checkout_v3_routes`).
    def test_public_contacts_are_optional_exact_bounded_and_safe(self):
        spec=installation();self.assertNotIn('public_contacts',Installation.parse(spec).document)
        spec['public_contacts']=[{'label':'Doctor A','phone':'+919876543210'}]
        self.assertEqual(Installation.parse(spec).document['public_contacts'],spec['public_contacts'])
        for value in ([],None,{},[{'label':'Doctor A','phone':'javascript:bad'}],[{'label':'A\nB','phone':'+919876543210'}],spec['public_contacts']*2,[{'label':'A','phone':'+919876543210','extra':True}]):
            invalid=deepcopy(spec);invalid['public_contacts']=value
            with self.subTest(value=value),self.assertRaises(Rejected):Installation.parse(invalid)
