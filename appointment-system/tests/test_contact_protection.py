"""Enquiry credentials and frozen mail retain their original record authority."""
import hashlib,hmac,json,unittest
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from cryptography.fernet import Fernet
from appointment_system.contact import ContactSecrets
from appointment_system.credentials import ReceiptKeys
from appointment_system.protected_records import ProtectedRecords
from appointment_system.contact_messages import seal_message,open_message,REPLY_TO
from appointment_system.email_delivery import EmailFailure
from appointment_system.serialization import canonical
from appointment_system.keys import encode
from .test_keys import ring,document

def keys(*,active='k2',legacy=None):
    digest=document(purpose='enquiry-digest');digest['active']=active
    encryption=document(purpose='enquiry-encryption');encryption['active']=active
    encryption['keys']={'k1':encode(b'3'*32),'k2':encode(b'4'*32)}
    return ContactSecrets(ring(digest,purpose='enquiry-digest'),
        ProtectedRecords(ring(encryption,purpose='enquiry-encryption'),legacy))

class ContactProtectionTests(unittest.TestCase):
    def test_new_challenge_is_bound_to_reference_email_generation_and_expiry(self):
        protection=keys();reference=uuid4();email='customer@example.test';now=datetime.now(timezone.utc)
        digest,encrypted=protection.challenge(reference,email,1)
        code=protection.open_code(encrypted,reference,email,1,now+timedelta(minutes=5),now=now)
        self.assertRegex(code,r'^[0-9]{6}$');self.assertEqual(digest,protection.digest('code',reference,1,email,code))
        self.assertNotIn(code,encrypted)
        for changed in [(uuid4(),email,1,now+timedelta(minutes=5)),(reference,'other@example.test',1,now+timedelta(minutes=5)),
                        (reference,email,2,now+timedelta(minutes=5)),(reference,email,1,now)]:
            with self.subTest(changed=changed),self.assertRaises(ValueError):protection.open_code(encrypted,*changed,now=now)
        for generation in (True,0,4):
            with self.assertRaises(ValueError):protection.challenge(reference,email,generation)

    def test_key_rotation_does_not_change_saved_code_or_frozen_message_digest(self):
        first=keys(active='k1');current=keys();reference=uuid4();now=datetime.now(timezone.utc)
        digest,encrypted=first.challenge(reference,'customer@example.test',1)
        code=current.open_code(encrypted,reference,'customer@example.test',1,now+timedelta(minutes=5))
        self.assertEqual(current.digest('code',reference,1,'customer@example.test',code,key_id='k1'),digest)
        # Every saved enquiry job carries its frozen enquiry (`payload`): `open_message` reads it to tell a format 3
        # course interest from an enquiry (`format_3_interest`, 053), so a job without it is refused as a conflict.
        job={'id':str(uuid4()),'kind':'acknowledgement','destination':'customer@example.test','payload':{'email':'customer@example.test'}}
        payload={'to':['customer@example.test'],'reply_to':REPLY_TO,'subject':'Saved subject','text':'Unicode: नमस्ते'}
        encrypted,digest=seal_message(first,job,payload)
        self.assertEqual(open_message(current,job|{'message_ciphertext':encrypted,'message_digest':digest,'message_format':'v1'}),payload)
        with self.assertRaises(EmailFailure):open_message(current,job|{'id':str(uuid4()),
            'message_ciphertext':encrypted,'message_digest':digest,'message_format':'v1'})
        with self.assertRaises(EmailFailure):open_message(current,job|{'destination':'another@example.test',
            'message_ciphertext':encrypted,'message_digest':digest,'message_format':'v1'})

    def test_enquiry_receipt_cannot_be_used_as_a_booking_receipt(self):
        protection=keys();reference=uuid4();token=protection.receipt_keys.issue()
        self.assertTrue(token.startswith('q1.k2.'))
        self.assertTrue(protection.receipt_keys.matches(reference,token,protection.receipt(reference,token)))
        with self.assertRaises(ValueError):ReceiptKeys(ring()).digest(reference,token)
        self.assertNotEqual(protection.digest('email-quota','customer@example.test'),protection.digest('code','customer@example.test'))
        with self.assertRaises(ValueError):protection.digest('booking','customer@example.test')

    def test_explicit_old_code_reader_rejects_other_purpose_and_never_guesses(self):
        legacy_key=encode(b'L'*32)
        legacy={'old-code':{'algorithm':'fernet-json','keys':[legacy_key],'purpose':'site-b-contact-code-v1'}}
        protection=keys(legacy=legacy);reference=str(uuid4());email='customer@example.test';now=datetime.now(timezone.utc)
        data={'purpose':'site-b-contact-code-v1','request_id':reference,'email':email,'generation':1,'code':'123456'}
        encrypted=Fernet(legacy_key).encrypt(canonical(data)).decode()
        self.assertEqual(protection.open_code(encrypted,reference,email,1,now+timedelta(minutes=5),format='old-code'),'123456')
        with self.assertRaises(ValueError):protection.open_code(encrypted,reference,email,1,now+timedelta(minutes=5))
        data['purpose']='other-project'
        with self.assertRaises(ValueError):protection.open_code(Fernet(legacy_key).encrypt(canonical(data)).decode(),
            reference,email,1,now+timedelta(minutes=5),format='old-code')

    def test_old_message_hash_uses_the_exact_saved_bytes_including_unicode_escaping(self):
        legacy_key=encode(b'L'*32);raw_key=b'D'*32
        legacy={'old-message':{'algorithm':'fernet-json','keys':[legacy_key],'purpose':'site-b-contact-message-v1'}}
        base=keys(legacy=legacy)
        protection=ContactSecrets(base.digest_key,base.cipher,legacy_digests=(('old-digest',raw_key,'site-b'),))
        # Every saved enquiry job carries its frozen enquiry (`payload`): `open_message` reads it to tell a format 3
        # course interest from an enquiry (`format_3_interest`, 053), so a job without it is refused as a conflict.
        job={'id':str(uuid4()),'kind':'acknowledgement','destination':'customer@example.test','message_format':'old-message',
             'message_digest_format':'old-digest','payload':{'email':'customer@example.test'}}
        payload={'to':['customer@example.test'],'reply_to':REPLY_TO,'text':'नमस्ते'}
        raw=json.dumps({'purpose':'site-b-contact-message-v1','job_id':job['id'],'payload':payload},sort_keys=True,separators=(',',':'))
        digest=hmac.new(raw_key,canonical(['site-b','contact-v1','message',raw]),hashlib.sha256).hexdigest()
        job|={'message_ciphertext':Fernet(legacy_key).encrypt(raw.encode()).decode(),'message_digest':digest}
        self.assertEqual(open_message(protection,job),payload)
        with self.assertRaises(EmailFailure):open_message(protection,job|{'message_digest_format':'missing'})

    def test_envelope_limits_duplicates_and_unrelated_key_material_are_rejected(self):
        protection=keys();reference=uuid4();digest,encrypted=protection.challenge(reference,'customer@example.test',1)
        for value in ('e1.{}',encrypted[:-1]+',"version":1}',encrypted+'x'):
            with self.assertRaises(ValueError):protection.open_code(value,reference,'customer@example.test',1,datetime.now(timezone.utc)+timedelta(minutes=5))
        with self.assertRaises(ValueError):ContactSecrets(protection.digest_key,ProtectedRecords(ring(purpose='enquiry-encryption')))
        with self.assertRaises(ValueError):ProtectedRecords(protection.cipher.ring,{'v1':{}})
        with self.assertRaises(ValueError):ContactSecrets(protection.digest_key,protection.cipher,legacy_digests=(('short',),))


class CourseInterestMessages(unittest.TestCase):
    """Format-3 course interests (chunk 03 Part B): own wording, no reply invitation, reply-to only to a given email."""
    def job(self,kind,payload,**changes):
        from appointment_system.contact_messages import REPLY_TO as inbox
        destination=inbox if kind=='practice_notice' else payload['email']
        return {'id':str(uuid4()),'request_id':'3f2b7c1e-5a4d-4e8f-9b6a-2c1d0e9f8a7b','kind':kind,'payload':payload,
                'destination':destination,'template_version':2}|changes

    def interest(self,email='asha.verma@example.in'):
        return {'format':3,'teacher_id':'sharda','offer_id':None,'name':'Asha Verma','phone':'+919876543210','email':email,
                'topics':[],'note':'','consent':True,'subject':'Course interest: not decided yet · sharda','message':'',
                'source':'course','kind':'interest','service_interest':None}

    def enquiry(self):
        return {'name':'Synthetic Person','email':'person@example.com','phone':'','subject':'General question',
                'message':'Please share consultation details.'}

    def render(self,job):
        from appointment_system.contact_messages import render_contact_message
        return render_contact_message(job,keys())

    def test_version_1_and_2_enquiry_messages_are_unchanged(self):
        from appointment_system.configuration import label,origin
        reference='3f2b7c1e-5a4d-4e8f-9b6a-2c1d0e9f8a7b'
        ack=self.render(self.job('acknowledgement',self.enquiry()))
        self.assertEqual(ack['text'],'\n\n'.join(['Your enquiry has been saved. This is not an appointment confirmation.',
            'Enquiry reference: '+reference,'For information, visit '+origin(),'For help, reply to this email.']))
        self.assertEqual((ack['to'],ack['reply_to'],ack['subject']),(['person@example.com'],REPLY_TO,'We received your enquiry — '+label()))
        for version,reply in ((1,REPLY_TO),(2,'person@example.com')):
            notice=self.render(self.job('practice_notice',self.enquiry(),template_version=version))
            self.assertEqual(notice['text'],'\n\n'.join(['A verified enquiry has been saved. This is not an appointment booking.',
                'Enquiry reference: '+reference,'Its record is queued for your enquiry records.']))
            self.assertEqual((notice['to'],notice['reply_to']),([REPLY_TO],reply))

    def test_interest_notice_names_a_course_interest(self):
        notice=self.render(self.job('practice_notice',self.interest()))
        self.assertEqual(notice['text'].split('\n\n')[0],'A new course interest has been saved. This is not an appointment booking.')
        self.assertIn('<p>A new course interest has been saved. This is not an appointment booking.</p>',notice['html'])
        self.assertNotIn('verified enquiry',notice['text'])
        self.assertEqual(notice['to'],[REPLY_TO])
        self.assertEqual(notice['reply_to'],'asha.verma@example.in')
        self.assertNotIn('Asha',notice['text']);self.assertNotIn('+919876543210',notice['text'])

    def test_interest_notice_without_an_email_replies_to_the_practice_inbox(self):
        for version in (1,2,3):
            with self.subTest(version=version):
                notice=self.render(self.job('practice_notice',self.interest(''),template_version=version))
                self.assertEqual(notice['reply_to'],REPLY_TO)

    def test_interest_acknowledgement_drops_the_reply_invitation(self):
        ack=self.render(self.job('acknowledgement',self.interest()))
        self.assertNotIn('reply to this email',ack['text']);self.assertNotIn('reply to this email',ack['html'])
        self.assertEqual(len(ack['text'].split('\n\n')),3)
        self.assertEqual(ack['text'].split('\n\n')[0],'Your enquiry has been saved. This is not an appointment confirmation.')
        self.assertEqual((ack['to'],ack['reply_to']),(['asha.verma@example.in'],REPLY_TO))

    def test_only_the_integer_format_3_counts_as_an_interest(self):
        for value in (True,'3',3.0,2,None):
            with self.subTest(value=value):
                payload=self.enquiry()|{'format':value}
                self.assertIn('For help, reply to this email.',self.render(self.job('acknowledgement',payload))['text'])
        empty=self.enquiry()|{'email':'','format':'3'}
        self.assertEqual(self.render(self.job('practice_notice',empty))['reply_to'],'')

    def test_a_mismatched_destination_is_still_refused(self):
        with self.assertRaises(EmailFailure):self.render(self.job('acknowledgement',self.interest(),destination='other@example.test'))
        with self.assertRaises(EmailFailure):self.render(self.job('practice_notice',self.interest(''),destination=''))

    def reopen(self,job,message):
        protection=keys();encrypted,digest=seal_message(protection,job,message)
        return open_message(protection,job|{'message_ciphertext':encrypted,'message_digest':digest,'message_format':'v1'})

    def test_a_sealed_interest_notice_reopens_with_the_same_reply_rule(self):
        for email,reply in (('',REPLY_TO),('asha.verma@example.in','asha.verma@example.in')):
            with self.subTest(email=email):
                job=self.job('practice_notice',self.interest(email))
                message=self.render(job)
                self.assertEqual(message['reply_to'],reply)
                self.assertEqual(self.reopen(job,message),message)
                with self.assertRaises(EmailFailure):
                    self.reopen(job,message|{'reply_to':'' if reply==REPLY_TO else REPLY_TO})
        job=self.job('practice_notice',self.interest(''),template_version=1)
        self.assertEqual(self.reopen(job,self.render(job))['reply_to'],REPLY_TO)
        ack=self.job('acknowledgement',self.interest())
        self.assertEqual(self.reopen(ack,self.render(ack))['reply_to'],REPLY_TO)

    def test_a_sealed_enquiry_notice_keeps_its_saved_reply(self):
        job=self.job('practice_notice',self.enquiry())
        message=self.render(job)
        self.assertEqual(self.reopen(job,message)['reply_to'],'person@example.com')
        empty=self.job('practice_notice',self.enquiry()|{'email':''})
        with self.assertRaises(EmailFailure):self.reopen(empty,self.render(job)|{'reply_to':REPLY_TO})


class EnquiryMessageBoundaries(unittest.TestCase):
    """Existing branches of the enquiry messages, pinned while the interest wording was added."""
    def test_verification_message_opens_only_its_own_code(self):
        from appointment_system.contact_messages import render_contact_message
        protection=keys();reference=str(uuid4());email='customer@example.test'
        expires=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()
        digest,encrypted=protection.challenge(reference,email,1)
        job={'id':str(uuid4()),'request_id':reference,'kind':'verification','payload':{'email':email},'destination':email,
             'code_ciphertext':encrypted,'generation':1,'code_expires_at':expires,'code_format':'v1'}
        message=render_contact_message(job,protection)
        code=protection.open_code(encrypted,reference,email,1,datetime.now(timezone.utc)+timedelta(minutes=5))
        self.assertIn('Your enquiry verification code is: '+code,message['text'])
        self.assertEqual(message['reply_to'],REPLY_TO)
        for changes in ({'kind':'unknown'},{'generation':2},{'id':'invalid'}):
            with self.subTest(changes=changes),self.assertRaises(EmailFailure):render_contact_message(job|changes,protection)

    def test_a_sealed_message_with_a_changed_envelope_is_refused(self):
        # Every saved enquiry job carries its frozen enquiry (`payload`): `open_message` reads it to tell a format 3
        # course interest from an enquiry (`format_3_interest`, 053), so a job without it is refused as a conflict.
        protection=keys();job={'id':str(uuid4()),'kind':'acknowledgement','destination':'customer@example.test',
                               'payload':{'email':'customer@example.test'}}
        payload={'to':['customer@example.test'],'reply_to':REPLY_TO,'text':'saved'}
        encrypted,digest=seal_message(protection,job,payload)
        saved=job|{'message_ciphertext':encrypted,'message_digest':digest,'message_format':'v1'}
        self.assertEqual(open_message(protection,saved),payload)
        for changes in ({'message_ciphertext':None},{'message_ciphertext':'x'*32769},{'message_digest':'0'*64},
                        {'destination':'other@example.test'}):
            with self.subTest(changes=list(changes)),self.assertRaises(EmailFailure):open_message(protection,saved|changes)
