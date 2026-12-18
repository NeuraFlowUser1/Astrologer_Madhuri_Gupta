"""Format-3 course interests: the model, the exact stored payload and its golden construction (chunk 03 Part B).

The database (045, entry_start_interest_v3) applies the same field rules and checks the same fixed
construction of `subject` and `message` byte for byte (D21). The golden values G1 and G2 are asserted
here and accepted by the SQL tests, so the two sides cannot drift apart. All values are invented.
"""
import hashlib
import json
import unittest
from uuid import uuid4
from pydantic import ValidationError
from appointment_system import settings
from appointment_system.contact import (IDENTIFIER,InterestInput,interest_message,interest_payload,interest_subject,
    public_interest,without_controls)
from appointment_system.security import request_fingerprint
from .test_contact_protection import keys

KEYS=('format','teacher_id','offer_id','name','phone','email','topics','note','consent',
      'subject','message','source','kind','service_interest')
G1=dict(teacher_id='sharda',offer_id='vedic-astrology-basics',note='मुझे शाम का समय ठीक रहेगा।',topics=['कुंडली','दशा'])
G1_SUBJECT='Course interest: vedic-astrology-basics · sharda'
G1_MESSAGE='मुझे शाम का समय ठीक रहेगा।\nTopics: कुंडली, दशा'
G2=dict(teacher_id='meera',offer_id=None,note='',topics=[])
G2_SUBJECT='Course interest: not decided yet · meera'
REQUEST='3f2b7c1e-5a4d-4e8f-9b6a-2c1d0e9f8a7b'


def body(**changes):
    value=dict(request_id=REQUEST,teacher_id='sharda',offer_id='vedic-astrology-basics',name='Asha Verma',
               phone='+919876543210',email='asha.verma@example.in',topics=['कुंडली','दशा'],
               note='मुझे शाम का समय ठीक रहेगा।',consent=True)
    value.update(changes)
    return {key:item for key,item in value.items() if item is not ...}


class InterestConstruction(unittest.TestCase):
    def test_golden_subject_and_message(self):
        self.assertEqual(interest_subject(G1['teacher_id'],G1['offer_id']),G1_SUBJECT)
        self.assertEqual(interest_message(G1['note'],G1['topics']),G1_MESSAGE)
        self.assertEqual(interest_subject(G2['teacher_id'],G2['offer_id']),G2_SUBJECT)
        self.assertEqual(interest_message(G2['note'],G2['topics']),'')
        # The separator is a space, U+00B7 MIDDLE DOT, a space: exactly these bytes.
        self.assertIn(b' \xc2\xb7 ',G1_SUBJECT.encode())

    def test_message_line_break_only_between_a_note_and_topics(self):
        self.assertEqual(interest_message('Evening is better.',[]),'Evening is better.')
        self.assertEqual(interest_message('',['Dasha']),'Topics: Dasha')
        self.assertEqual(interest_message('Line one\nline two',['A','B','C']),'Line one\nline two\nTopics: A, B, C')

    def test_golden_payloads_through_the_model(self):
        first,_=interest_payload(InterestInput(**body(**G1)))
        self.assertEqual((first['subject'],first['message']),(G1_SUBJECT,G1_MESSAGE))
        second,_=interest_payload(InterestInput(**body(**G2,email=...)))
        self.assertEqual((second['subject'],second['message']),(G2_SUBJECT,''))

    def test_payload_has_exactly_the_fourteen_keys_and_their_values(self):
        value,fingerprint=interest_payload(InterestInput(**body()))
        self.assertEqual(tuple(value),KEYS)
        self.assertEqual(value,{'format':3,'teacher_id':'sharda','offer_id':'vedic-astrology-basics','name':'Asha Verma',
            'phone':'+919876543210','email':'asha.verma@example.in','topics':['कुंडली','दशा'],
            'note':'मुझे शाम का समय ठीक रहेगा।','consent':True,'subject':G1_SUBJECT,'message':G1_MESSAGE,
            'source':'course','kind':'interest','service_interest':'vedic-astrology-basics'})
        self.assertIs(type(value['format']),int);self.assertIs(value['consent'],True)
        self.assertNotIn('request_id',value)
        canonical=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
        self.assertEqual(fingerprint,hashlib.sha256(canonical.encode()).hexdigest())
        self.assertEqual(fingerprint,request_fingerprint(value))
        # A fixed regression value: a changed construction or key set changes every saved replay.
        self.assertEqual(fingerprint,'e22803b60762ff659f6a4cc5e564f2e97cd2066c40b601cff52f3b4899e691dd')

    def test_not_decided_yet_payload_keeps_the_teacher_and_has_no_course(self):
        value,_=interest_payload(InterestInput(**body(**G2,email='')))
        self.assertEqual(value['teacher_id'],'meera')
        self.assertIsNone(value['offer_id']);self.assertIsNone(value['service_interest'])
        self.assertEqual((value['email'],value['topics'],value['note']),('',[],''))
        self.assertEqual(tuple(value),KEYS)
        absent,_=interest_payload(InterestInput(**body(offer_id=...,topics=...,note=...,email=...)))
        self.assertEqual((absent['offer_id'],absent['topics'],absent['note'],absent['email']),(None,[],'',''))

    def test_fingerprint_follows_every_stored_field(self):
        _,base=interest_payload(InterestInput(**body()))
        for changes in ({'teacher_id':'meera'},{'offer_id':'tarot-foundations'},{'name':'Asha V.'},
                        {'phone':'+919812345678'},{'email':...},{'topics':['दशा']},{'note':'Morning.'}):
            with self.subTest(changes=changes):
                self.assertNotEqual(interest_payload(InterestInput(**body(**changes)))[1],base)
        other=interest_payload(InterestInput(**body(request_id=str(uuid4()))))[1]
        self.assertEqual(other,base)

    def test_mobile_is_stored_in_the_engine_form(self):
        value,_=interest_payload(InterestInput(**body(phone=' +91 98765 43210 ')))
        self.assertEqual(value['phone'],'+919876543210')

    def test_email_is_optional_and_trimmed(self):
        for absent in (...,None,'','   '):
            with self.subTest(email=absent):
                self.assertEqual(interest_payload(InterestInput(**body(email=absent)))[0]['email'],'')
        self.assertEqual(interest_payload(InterestInput(**body(email='  asha.verma@example.in ')))[0]['email'],'asha.verma@example.in')

    def test_text_fields_are_trimmed(self):
        model=InterestInput(**body(name='  Asha Verma ',teacher_id=' sharda ',topics=[' दशा '],note='  note  '))
        self.assertEqual((model.name,model.teacher_id,model.topics,model.note),('Asha Verma','sharda',['दशा'],'note'))

    def test_largest_accepted_interest_stays_well_inside_the_database_size_bound(self):
        model=InterestInput(**body(name='न'*100,note='न'*1000,topics=['न'*40]*6,teacher_id='a'*80,offer_id='b'*80,
                                   email='a'*64+'@'+'b'*60+'.example.in'))
        value,_=interest_payload(model)
        self.assertLess(len(json.dumps(value,ensure_ascii=False).encode()),16000)


class InterestFieldRules(unittest.TestCase):
    def refused(self,**changes):
        with self.assertRaises(ValidationError):InterestInput(**body(**changes))

    def test_the_teacher_is_always_required_and_ids_follow_the_pattern(self):
        for teacher in (...,None,'','Sharda','-sharda','sharda_1','a'*81,'शारदा','sha\nrda',7):
            with self.subTest(teacher=teacher):self.refused(teacher_id=teacher)
        for offer in ('','Vedic','-vedic','a'*81,'vedic astrology',3):
            with self.subTest(offer=offer):self.refused(offer_id=offer)
        # The settings document's own id rule (settings.IDENTIFIER, 041 settings_id): up to 80 characters.
        model=InterestInput(**body(teacher_id='t'*80,offer_id='0'+'-'*79))
        self.assertEqual((model.teacher_id,model.offer_id),('t'*80,'0'+'-'*79))
        self.assertEqual(interest_payload(model)[0]['subject'],'Course interest: 0'+'-'*79+' \u00b7 '+'t'*80)

    def test_the_id_rule_is_the_settings_documents_own(self):
        # The model admits an id exactly when settings.IDENTIFIER does (outer whitespace is trimmed first, tested above).
        for identifier in ('a','0','a-','a'*50,'a'*51,'a'*80,'a'*81,'-a','A','a_b','a b','a\nb','','a'*79+'-','a'*80+'-'):
            with self.subTest(identifier=identifier):
                try:admitted=InterestInput(**body(teacher_id=identifier,offer_id=identifier)).teacher_id==identifier
                except ValidationError:admitted=False
                self.assertEqual(admitted,settings.IDENTIFIER.fullmatch(identifier) is not None)
        self.assertEqual(IDENTIFIER,'^'+settings.IDENTIFIER.pattern.removesuffix('\\Z')+'$')

    def test_name_bounds_and_no_control_characters(self):
        for name in (...,'','A',' A ','a'*101,'Asha\tVerma','Asha\nVerma','Asha\x7fVerma','Asha\x00','Asha\x85Verma',
                     'Asha\x9fVerma','Asha\x80Verma',5):
            with self.subTest(name=name):self.refused(name=name)
        # Hindi needs the joiners (U+200D, U+200C), which the engine's rule allows.
        joined='\u0936\u094d\u200d\u0930\u0940 \u0935\u0930\u094d\u200c\u092e\u093e'
        self.assertEqual(InterestInput(**body(name=joined)).name,joined)
        self.assertEqual(InterestInput(**body(name='As')).name,'As')
        self.assertEqual(InterestInput(**body(name='a'*100)).name,'a'*100)

    def test_mobile_is_required_and_must_be_a_mobile_number(self):
        for phone in (...,None,'','   ','9876543210','+91 12345','not a number','+919876543210 ext. 5','+'+'9'*40):
            with self.subTest(phone=phone):self.refused(phone=phone)

    def test_email_must_be_an_address_when_given(self):
        for email in ('not-an-address','a@','@example.in','a'*250+'@example.in',3):
            with self.subTest(email=email):self.refused(email=email)

    def test_topics_bounds_and_no_control_characters(self):
        for topics in (['t']*7,['t'*41],[''],['  '],['Da\tsha'],['Da\nsha'],['Da\x7fsha'],['Da\x85sha'],['Da\x9fsha'],'दशा',[3],None):
            with self.subTest(topics=topics):self.refused(topics=topics)
        self.assertEqual(InterestInput(**body(topics=['\u0915\u094d\u200d\u0937'])).topics,['\u0915\u094d\u200d\u0937'])
        self.assertEqual(InterestInput(**body(topics=['t'*40]*6)).topics,['t'*40]*6)
        self.assertEqual(InterestInput(**body(topics=[])).topics,[])

    def test_no_topics_without_a_course(self):
        self.refused(offer_id=None,topics=['दशा'])
        self.refused(offer_id=...,topics=['दशा'])
        self.assertEqual(InterestInput(**body(offer_id=None,topics=[])).topics,[])

    def test_note_bounds_and_only_the_line_break_allowed(self):
        for note in ('n'*1001,'a\tb','a\rb','a\x00b','a\x7fb','a\x85b','a\x9fb','a\n\x85b',None,5):
            with self.subTest(note=repr(note)):self.refused(note=note)
        self.assertEqual(InterestInput(**body(note='one\n\u0936\u094d\u200d\u0930\u0940')).note,'one\n\u0936\u094d\u200d\u0930\u0940')
        self.assertEqual(InterestInput(**body(note='n'*1000)).note,'n'*1000)
        self.assertEqual(InterestInput(**body(note='one\ntwo')).note,'one\ntwo')

    def test_consent_is_only_the_json_true(self):
        for consent in (...,False,None,1,1.0,'true','yes',[True]):
            with self.subTest(consent=consent):self.refused(consent=consent)
        model=InterestInput.model_validate_json(json.dumps(body()))
        self.assertIs(model.consent,True)
        with self.assertRaises(ValidationError):InterestInput.model_validate_json(json.dumps(body(consent=1)))

    def test_extra_and_legacy_keys_are_refused(self):
        for extra in ({'subject':G1_SUBJECT},{'message':'x'},{'source':'course'},{'kind':'interest'},
                      {'service_interest':'vedic-astrology-basics'},{'format':3},{'dob':''},{'unknown':1}):
            with self.subTest(extra=extra),self.assertRaises(ValidationError):InterestInput(**body(),**extra)
        for request in ('not-a-uuid',None,...):
            with self.subTest(request=request):self.refused(request_id=request)

    def test_control_character_rule(self):
        self.assertTrue(without_controls('नमस्ते Asha'))
        for character in ('\x00','\t','\n','\r','\x1f','\x7f','\x80','\x85','\x9f'):
            with self.subTest(character=hex(ord(character))):self.assertFalse(without_controls('a'+character+'b'))
        for character in ('\xa0','\u200c','\u200d'):
            with self.subTest(character=hex(ord(character))):self.assertTrue(without_controls('a'+character+'b'))
        self.assertTrue(without_controls('a\nb','\n'));self.assertFalse(without_controls('a\tb','\n'))
        self.assertFalse(without_controls('a\n\x85b','\n'))

    def test_the_control_character_rule_is_the_engines_own(self):
        # settings.CONTROL_CHARACTER (041 no_control_characters), code point by code point.
        for point in range(0x3000):
            character=chr(point)
            self.assertEqual(without_controls(character),settings.CONTROL_CHARACTER.search(character) is None,hex(point))


class InterestSecretsAndAnswer(unittest.TestCase):
    def test_phone_quota_is_its_own_purpose(self):
        protection=keys()
        phone=protection.digest('phone-quota','+919876543210')
        self.assertRegex(phone,r'^[a-f0-9]{64}$')
        self.assertEqual(phone,protection.digest('phone-quota','+919876543210'))
        self.assertNotEqual(phone,protection.digest('email-quota','+919876543210'))
        self.assertNotEqual(phone,protection.digest('phone-quota','+919812345678'))
        with self.assertRaises(ValueError):protection.digest('mobile-quota','+919876543210')

    def test_public_answer_carries_only_code_reference_and_state(self):
        reference=str(uuid4())
        saved=dict(code='ok',request_id=reference,state='received',generation=0,server_now='2026-11-15T10:00:00Z',
                   code_expires_at='2026-11-15T10:00:00Z',resend_after='2026-11-15T10:00:00Z',sends_remaining=3,
                   verification_delivery='unavailable',payload={'phone':'+919876543210'})
        self.assertEqual(public_interest(saved),{'code':'ok','request_id':reference,'state':'received'})
        for changed in ({'state':'awaiting_verification'},{'state':None},{'request_id':'invalid'},{'request_id':None}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):public_interest(saved|changed)
        for broken in ({'code':'ok'},{'code':'ok','request_id':reference},None,[],'ok'):
            with self.subTest(broken=broken),self.assertRaises(ValueError):public_interest(broken)
        self.assertEqual(public_interest({'code':'offer_unavailable','payload':{'name':'x'}}),{'code':'offer_unavailable'})
