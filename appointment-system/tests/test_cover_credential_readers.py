"""Historical credential readers and their key material are accepted only in their exact declared shapes.

Every refusal of a reader definition, of the historical key list and of the transported key materials is named
`legacy_readers`, `legacy_keys` or `legacy_materials`; a receipt reader may not read contexts and a context reader
only reads contexts with an HMAC key it was given. The enquiry receipt's contact reader (`contact-json-hmac-sha256`)
keeps its exact byte audience, and only an enquiry ring reading an inquiry may use it.
"""
import base64
import hashlib
import hmac
import unittest
from uuid import uuid4
from appointment_system.configuration import installation
from appointment_system.credentials import ReceiptKeys,ContextKeys,readers,historical_keys
from appointment_system.errors import Rejected
from appointment_system.secret_configuration import historical
from appointment_system.serialization import canonical
from .test_keys import ring

GOOD={'algorithm':'hmac-sha256','audience':'site-a:booking-receipt:v1:','purpose':'booking','key_id':'k1','encoding':'url43'}
CONTACT={'algorithm':'contact-json-hmac-sha256','audience':'site-a:enquiry-receipt','purpose':'inquiry','key_id':'old-q',
         'encoding':'url43'}


def material(value):
    return base64.urlsafe_b64encode(value).decode()


class CredentialReaders(unittest.TestCase):
    def refused(self,field,call,*args):
        with self.assertRaises(Rejected) as error:call(*args)
        self.assertEqual(error.exception.fields,(field,))

    def test_reader_definitions_outside_their_exact_shape_are_refused(self):
        self.refused('legacy_readers',readers,[('old',GOOD)])
        self.refused('legacy_readers',readers,{f'r{index}':GOOD for index in range(9)})
        for change in ({'algorithm':'sha1'},{'purpose':'admin'},{'encoding':'base32'},{'audience':None},
                       {'audience':'x'*201},{'audience':'tab\there'},{'audience':'é'}):
            with self.subTest(change=change):self.refused('legacy_readers',readers,{'old':GOOD|change})
        for key_id in (None,'Upper',5,'x'*33):
            for algorithm in ('hmac-sha256','contact-json-hmac-sha256'):
                with self.subTest(key_id=key_id,algorithm=algorithm):
                    self.refused('legacy_readers',readers,{'old':GOOD|{'algorithm':algorithm,'key_id':key_id}})
        self.refused('legacy_readers',readers,{'old':GOOD|{'algorithm':'json-sha256','key_id':'k1'}})
        self.assertEqual(dict(readers({'old':GOOD})['old']),GOOD)

    def test_historical_key_lists_are_a_short_tuple_of_unique_named_materials(self):
        self.refused('legacy_keys',historical_keys,[('k1',b'1'*32)])
        self.refused('legacy_keys',historical_keys,tuple((f'k{index}',bytes([index])*32) for index in range(9)))
        for entry in (('Bad',b'1'*32),('k1',b'1'*31),('k1',b'1'*1025),('k1','1'*32),(None,b'1'*32)):
            with self.subTest(entry=entry[0]):self.refused('legacy_keys',historical_keys,(entry,))
        self.refused('legacy_keys',historical_keys,(('k1',b'1'*32),('k1',b'2'*32)))
        self.assertEqual(historical_keys((('k1',b'1'*32),('k9',b'9'*40))),{'k1':b'1'*32,'k9':b'9'*40})

    def test_receipt_readers_read_receipts_only_with_a_key_they_were_given(self):
        for change in ({'purpose':'context'},{'encoding':'uuid-hex64'}):
            with self.subTest(change=change):self.refused('legacy_readers',ReceiptKeys,ring(),{'old':GOOD|change},(('k1',b'1'*32),))
        self.refused('legacy_keys',ReceiptKeys,ring(),{'old':GOOD},(('k2',b'1'*32),))
        self.refused('legacy_keys',ReceiptKeys,ring(),{'old':GOOD})

    def test_context_readers_read_contexts_only_by_hmac_with_a_key_they_were_given(self):
        context=GOOD|{'purpose':'context','encoding':'uuid-hex64'}
        for change in ({'purpose':'booking'},{'algorithm':'json-sha256','key_id':None},{'encoding':'hex64'}):
            with self.subTest(change=change):
                self.refused('legacy_readers',ContextKeys,ring(purpose='context'),{'old':context|change},(('k1',b'1'*32),))
        self.refused('legacy_keys',ContextKeys,ring(purpose='context'),{'old':context},(('k2',b'1'*32),))
        keys=ContextKeys(ring(purpose='context'),{'old':context},(('k1',b'1'*32),));identifier=str(uuid4())
        for token in (identifier+'.'+'A'*64,identifier+'.'+'a'*63,str(uuid4())+'.'+'a'*64+'.extra'):
            with self.subTest(token=token[-8:]),self.assertRaises(Rejected):keys.digest(token,format='old')
        with self.assertRaises(Rejected):keys.digest(identifier+'.'+'a'*64,format='old',key_id='k2')

    def test_the_enquiry_contact_reader_keeps_its_audience_and_needs_an_enquiry_ring(self):
        key=b'q'*32;request=uuid4();credential='z'*43
        keys=ReceiptKeys(ring(purpose='enquiry-digest'),{'contact':CONTACT},(('old-q',key),))
        expected=hmac.new(key,canonical([CONTACT['audience'],'contact-v1','receipt',str(request),credential]),hashlib.sha256).hexdigest()
        self.assertEqual(keys.digest(request,credential,format='contact',key_id='old-q'),expected)
        self.assertTrue(keys.matches(request,credential,expected,format='contact'))
        self.assertFalse(keys.matches(uuid4(),credential,expected,format='contact'))
        self.assertFalse(keys.matches(request,credential,expected,format='contact',key_id='other'))
        for name,reader in (('receipt ring',ReceiptKeys(ring(),{'contact':CONTACT},(('old-q',key),))),
                            ('booking purpose',ReceiptKeys(ring(purpose='enquiry-digest'),{'contact':CONTACT|{'purpose':'booking'}},(('old-q',key),)))):
            with self.subTest(name),self.assertRaises(Rejected):reader.digest(request,credential,format='contact')

    def test_transported_materials_are_named_canonical_base64_of_the_allowed_size(self):
        facts=installation()
        value={'version':1,'installation_id':facts['installation_id'],'environment':facts['environment'],
               'readers':{'receipt':{},'context':{}},'materials':{'old-context':material(b'o'*32)}}
        self.assertEqual(historical({'BOOKING_LEGACY_PROTECTION':canonical(value)})[1],(('old-context',b'o'*32),))
        self.assertEqual(historical({}),({'receipt':{},'context':{}},()))
        broken=[['not','a','map'],{f'k{index}':material(b'o'*32) for index in range(9)},{'Bad-Name':material(b'o'*32)},
                {'old':'x'*1401},{'old':material(b'o'*31)},{'old':material(b'o'*1025)},
                {'old':'A'*42+'B='},{'old':base64.b64encode(b'\xfb'*33).decode()}]
        for materials in broken:
            with self.subTest(materials=str(materials)[:40]):
                self.refused('legacy_materials',historical,{'BOOKING_LEGACY_PROTECTION':canonical(value|{'materials':materials})})


if __name__=='__main__':
    unittest.main()
