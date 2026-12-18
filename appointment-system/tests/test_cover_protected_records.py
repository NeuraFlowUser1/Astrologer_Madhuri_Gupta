"""Protected records: one key ring, named old readers in an exact shape, and one refusal for anything unreadable.

The envelope needs a real key ring; old readers are a short map of named Fernet definitions with a printable purpose
and distinct keys; only a mapping is sealed. Anything that cannot be opened (not text, an unknown reader name, the wrong
purpose) gives the same `encrypted_record_unavailable` refusal, never the record's words.
"""
import unittest
from cryptography.fernet import Fernet
from appointment_system.errors import Rejected
from appointment_system.protected_records import ProtectedRecords
from .test_keys import ring


def reader(**change):
    return {'algorithm':'fernet-json','keys':[Fernet.generate_key().decode()],'purpose':'site-a-message-v1'}|change


class ProtectedRecordEdges(unittest.TestCase):
    def refused(self,field,*args):
        with self.assertRaises(Rejected) as error:ProtectedRecords(*args)
        self.assertEqual(error.exception.fields,(field,))

    def test_the_envelope_needs_a_key_ring_and_exactly_shaped_old_readers(self):
        self.refused('encryption_keys',None);self.refused('encryption_keys',{'keys':[]})
        self.refused('legacy_cipher_readers',ring(),[('old',reader())])
        self.refused('legacy_cipher_readers',ring(),{f'old-{index}':reader() for index in range(9)})
        key=Fernet.generate_key().decode()
        for name,value in (('v1',reader()),('Upper',reader()),(5,reader()),('old',reader(algorithm='fernet-raw')),
                           ('old',reader(purpose='')),('old',reader(purpose='x'*201)),('old',reader(purpose='two words')),
                           ('old',reader(purpose=7)),('old',reader(keys=[])),('old',reader(keys=key)),
                           ('old',reader(keys=[key]*9)),('old',reader(keys=[key,key]))):
            with self.subTest(name=name,value={k:v for k,v in value.items() if k!='keys'}):
                self.refused('legacy_cipher_readers',ring(),{name:value})
        self.assertEqual(sorted(ProtectedRecords(ring(),{'old':reader()}).readers),['old'])

    def test_only_a_mapping_is_sealed_and_only_its_own_purpose_reads_it(self):
        records=ProtectedRecords(ring())
        for value in ('private words',['private words'],None):
            with self.subTest(value=type(value).__name__),self.assertRaises(Rejected) as error:records.seal('record-1',value)
            self.assertEqual(error.exception.fields,('protected_record',))
        sealed=records.seal('record-1',{'purpose':'note','text':'private words'})
        self.assertEqual(records.open('record-1',sealed,purpose='note'),{'purpose':'note','text':'private words'})
        for encrypted,format,purpose in ((b'e1.'+sealed[3:].encode(),'v1','note'),(None,'v1','note'),('',"v1",'note'),
                                         (sealed,'old','note'),(sealed,'v1','other'),('x'+sealed,'v1','note')):
            with self.subTest(format=format,purpose=purpose),self.assertRaises(Rejected) as error:
                records.read('record-1',encrypted,format=format,purpose=purpose)
            self.assertEqual((error.exception.code,error.exception.status),('encrypted_record_unavailable',503))
            self.assertNotIn('private words',str(error.exception))

    def test_a_named_old_reader_opens_only_its_own_purpose(self):
        definition=reader();old=Fernet(definition['keys'][0]);records=ProtectedRecords(ring(),{'old':definition})
        token=old.encrypt(b'{"purpose":"site-a-message-v1","text":"private words"}').decode()
        self.assertEqual(records.open('record-1',token,format='old',purpose='ignored')['text'],'private words')
        wrong=old.encrypt(b'{"purpose":"site-b-message-v1","text":"private words"}').decode()
        with self.assertRaises(Rejected):records.open('record-1',wrong,format='old',purpose='site-b-message-v1')


if __name__=='__main__':
    unittest.main()
