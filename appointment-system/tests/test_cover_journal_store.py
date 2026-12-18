"""The journal's own login, its body check before sealing, and envelopes whose pieces do not add up.

The journal store is made only for the declared journal database and with a journal cipher; a body whose hash is not
the one the provider's notice was verified with is refused before anything is sealed or saved; an envelope whose
chunks open but are not whole 64 KiB pieces, or add up to another length, is refused like any other damaged record.
"""
import hashlib
import unittest
from unittest.mock import patch
from appointment_system.errors import Rejected
from appointment_system.connection import StorageUnavailable
from appointment_system.provider_ingress import JournalCipher,JournalStore,MAXIMUM,reference
from appointment_system.configuration import installation
from .test_keys import ring

DSN='host=localhost port=5432 dbname=postgres user=abs_journal password=synthetic.password sslmode=verify-full'


class JournalStoreEdges(unittest.TestCase):
    def setUp(self):
        self.cipher=JournalCipher(ring(purpose='provider-journal'))

    def test_the_store_needs_the_declared_journal_login_and_a_journal_cipher(self):
        host=installation()['database_targets']['journal']['host']
        store=JournalStore(DSN,expected_host=host,cipher=self.cipher)
        self.assertIs(store.cipher,self.cipher);self.assertTrue(store.buffers_original_events)
        for cipher in (None,ring(purpose='provider-journal'),object()):
            with self.subTest(cipher=type(cipher).__name__),self.assertRaises(Rejected) as error:
                JournalStore(DSN,expected_host=host,cipher=cipher)
            self.assertEqual(error.exception.fields,('journal_keys',))
        with self.assertRaises(StorageUnavailable):
            JournalStore(DSN.replace('abs_journal','appointment_system_web'),expected_host=host,cipher=self.cipher)

    def test_a_body_that_is_not_the_verified_one_is_refused_before_sealing_or_saving(self):
        store=JournalStore(DSN,expected_host=installation()['database_targets']['journal']['host'],cipher=self.cipher)
        body=b'{"event":"payment.captured"}';verified=hashlib.sha256(body).hexdigest()
        with patch.object(JournalStore,'_call',return_value={'saved':True}) as call:
            with self.assertRaises(Rejected) as error:
                store.save_verified_provider_event('razorpay','merchant','test','event-1',verified,{'id':'event-1'},body+b' ')
            self.assertEqual(error.exception.fields,('journal_body',));call.assert_not_called()
            self.assertEqual(store.save_verified_provider_event('razorpay','merchant','test','event-1',verified,{'id':'event-1'},body),
                             {'saved':True})
        statement,parameters=call.call_args.args
        self.assertIn('appointment_system.journal_provider_event',statement)
        self.assertEqual(parameters[:5],('razorpay','merchant','test','event-1',verified))
        self.assertEqual(parameters[5].obj,{'id':'event-1'})
        envelope=parameters[6].obj;self.assertNotIn(body.decode(),repr(envelope))
        self.assertEqual(self.cipher.open('razorpay','merchant','test','event-1',envelope,verified),body)

    def test_chunks_that_open_but_are_not_whole_pieces_or_the_declared_length_are_refused(self):
        body=b'y'*(MAXIMUM-10);hashed=hashlib.sha256(body).hexdigest()
        envelope=self.cipher.seal('razorpay','merchant','test','event-2',body)
        record=reference('razorpay','merchant','test','event-2')
        # The first piece re-sealed one byte short: every chunk still opens, the pieces no longer line up.
        short=dict(envelope,chunks=[self.cipher.ring.seal(record+':0',body[:65535]),envelope['chunks'][1]])
        # A declared length one byte longer than the pieces (the hash is the real body's): the joined body is refused.
        longer=dict(envelope,bytes=len(body)+1)
        for name,broken in (('short first piece',short),('declared length',longer)):
            with self.subTest(name),self.assertRaises(Rejected) as error:
                self.cipher.open('razorpay','merchant','test','event-2',broken,hashed)
            self.assertEqual(error.exception.code,'journal_unavailable')
            self.assertNotIn('yyyy',str(error.exception))
        self.assertEqual(self.cipher.open('razorpay','merchant','test','event-2',envelope,hashed),body)


if __name__=='__main__':
    unittest.main()
