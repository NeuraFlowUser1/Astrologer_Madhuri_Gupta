"""The contact correction's request model: verified, single-action, valid contact lines only.

The studio's correction route is gone (2.0, chunk 01); the model stays for the plug's `bookings.correct_contact`, and
its refusals are the ones that route made before any storage call.
"""
from unittest import TestCase
from uuid import uuid4
from pydantic import ValidationError
from appointment_system.contact_correction import SupportChange


class ReceiptSupportBoundaries(TestCase):
    def setUp(self):
        self.body={'operation_id':str(uuid4()),'reference':str(uuid4()),'expected_revision':1,'action':'contact_correction',
            'phone':'+919999999999','verified_payment_id':'pay_Synthetic','verification_confirmed':True,'reason':'Synthetic approved verification'}

    def test_a_verified_correction_keeps_its_values(self):
        change=SupportChange.model_validate(self.body)
        self.assertEqual((change.action,change.phone,change.verified_payment_id,change.email),
                         ('contact_correction','+919999999999','pay_Synthetic',None))
        self.assertIsNone(SupportChange.model_validate(self.body|{'verified_payment_id':None}).verified_payment_id)
        self.assertEqual(str(SupportChange.model_validate(self.body|{'email':'person@gmail.com'}).email),'person@gmail.com')

    def test_unverified_or_invalid_corrections_are_refused(self):
        for changes in ({'verification_confirmed':False},{'verification_confirmed':1},{'verification_confirmed':'true'},
                        {'expected_revision':True},{'expected_revision':0},{'expected_revision':'1'},{'action':'receipt_recovery'},
                        {'phone':None},{'phone':'+not-a-number'},{'email':'invalid'},{'verified_payment_id':'order_1'},
                        {'reason':'x'},{'reason':'two\nlines'},{'secret':'x'}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValidationError):SupportChange.model_validate(self.body|changes)
        body=dict(self.body);del body['verification_confirmed']
        with self.assertRaises(ValidationError):SupportChange.model_validate(body)
