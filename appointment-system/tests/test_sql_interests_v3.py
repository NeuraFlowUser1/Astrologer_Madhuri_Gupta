"""P2 on a real database: course interests under format 3 (plan chunk 03 part B, \u00a76), all invented.

Payloads are built here exactly as the website's model builds them (contact.interest_payload, B2):
14 keys, with `subject` and `message` from their one construction (D21). The two golden values G1
and G2 are the same strings the Python tests assert, written with escapes so every code point is
plain to see; the database must admit both and keep them byte for byte.
"""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
import hashlib
import json
import time
from appointment_system.contact_records import enquiry_values
from appointment_system.security import request_fingerprint
from tools.checks.sql_target import literal
from .settings_v3_cases import base,offer,provider,service
from .sql_settings_v3 import UNSUPPORTED,WEB,BookingV3Fixture
from .test_resource_booking import resource_business

SOURCE=Path(__file__).parents[1]/'engine/appointment_system/migrations/045_format_3_interests.sql'
# 045's fourteen keys and, since 053 (F4), the visitor's `language`.
KEYS={'format','teacher_id','offer_id','name','phone','email','topics','note','consent','subject','message','source','kind','service_interest',
      'language'}
COURSE='vedic-astrology-basics'
PHONE='+919876543212'
EMAIL='visitor@example.test'
MAIL={'account_id':'synthetic-team','active_key_id':'k2','retained_keys':['k2'],'legacy_identities':[]}
ROLES=('appointment_system_web','abs_staff','abs_worker','abs_backup','abs_maintenance','abs_journal','abs_company')
# G1: a course, a Hindi note and two Hindi topics; G2: "not decided yet", no note, no topics.
G1={'teacher_id':'sharda','offer_id':COURSE,
    'note':'\u092e\u0941\u091d\u0947 \u0936\u093e\u092e \u0915\u093e \u0938\u092e\u092f \u0920\u0940\u0915 \u0930\u0939\u0947\u0917\u093e\u0964',
    'topics':['\u0915\u0941\u0902\u0921\u0932\u0940','\u0926\u0936\u093e']}
G1_SUBJECT='Course interest: vedic-astrology-basics \u00b7 sharda'
G1_MESSAGE=G1['note']+'\nTopics: \u0915\u0941\u0902\u0921\u0932\u0940, \u0926\u0936\u093e'
G2={'teacher_id':'meera','offer_id':None,'note':'','topics':[]}
G2_SUBJECT='Course interest: not decided yet \u00b7 meera'
G2_MESSAGE=''
# Both Sheets rows always; since 053 (F5, D-131) no practice notice. The teacher's own notice needs her notification
# address, which this installation does not declare.
ALWAYS={'client_sheet','agency_sheet'}
ABSENT=object()


def names(marker):
    return {'hi':marker+' \u091c\u0940','en':marker+' ji'}


def interest_document():
    """base() (asha teaches intro-course) plus one course with five teachers in every state, and an
    astrologer who teaches no course. Valid format 3 (the owner-save test saves a copy of it)."""
    document=base()
    document['providers']+=[provider('sharda',names=names('Sharda')),provider('meera',names=names('Meera')),
                            provider('loner',names=names('Loner')),provider('hidden-one',names=names('Hidden'),shown=False),
                            provider('archived-one',names=names('Archived'),status='archived',shown=False),
                            provider('draft-one',names=names('Draft'),status='draft',shown=False)]
    document['services']+=[service(item+'-first',item) for item in ('sharda','meera','loner')]
    document['offers'].append(offer(COURSE,teachers=('sharda','meera','hidden-one','archived-one','draft-one')))
    return document


def construction(teacher_id,offer_id,note,topics):
    """D21, written out independently of the SQL: the subject and the message of an interest."""
    subject='Course interest: '+('not decided yet' if offer_id is None else offer_id)+' \u00b7 '+teacher_id
    message=note if not topics else note+('\n' if note else '')+'Topics: '+', '.join(topics)
    return subject,message


def interest(*,teacher_id='sharda',offer_id=COURSE,name='Synthetic Visitor',phone=PHONE,email=EMAIL,topics=ABSENT,
             note='Evenings suit me.',**changes):
    """The payload as the form's model sends it; ABSENT in `changes` leaves a key out."""
    topics=(['\u0915\u0941\u0902\u0921\u0932\u0940'] if offer_id is not None else []) if topics is ABSENT else list(topics)
    subject,message=construction(teacher_id,offer_id,note,topics)
    payload={'format':3,'teacher_id':teacher_id,'offer_id':offer_id,'name':name,'phone':phone,'email':email,'topics':topics,
             'note':note,'consent':True,'subject':subject,'message':message,'source':'course','kind':'interest',
             'service_interest':offer_id,'language':'hi'}|changes
    return {key:value for key,value in payload.items() if value is not ABSENT}


def altered(**changes):
    """A valid payload with raw changes made after its construction (for values the form never builds)."""
    payload=interest()|changes
    return {key:value for key,value in payload.items() if value is not ABSENT}


def key(kind,value):
    """A stand-in for the keyed digest Python makes ('phone-quota', 'email-quota')."""
    return hashlib.sha256((kind+':'+json.dumps(value,ensure_ascii=False)).encode()).hexdigest()


class InterestV3Fixture(BookingV3Fixture):
    """A saved format 3 document with course teachers in every state, and email ready to send."""

    def setUp(self):
        super().setUp()
        self.clear()
        self.addCleanup(self.clear)
        self.document=interest_document();self.use(self.document)
        self.mail()

    def clear(self):
        self.db.sql('TRUNCATE appointment_system.enquiries CASCADE;TRUNCATE appointment_system.request_limits;'
                    'DELETE FROM appointment_system.mail_connection;')

    def mail(self,daily=20,rolling=600):
        self.db.scalar('SELECT appointment_system.configure_mail_connection('+literal(MAIL)+'::jsonb,'+str(daily)+','+str(rolling)+');')

    def change(self,*path,value):
        target=self.document
        for step in path[:-1]:target=target[step]
        target[path[-1]]=value
        self.use(self.document)

    def set_provider(self,identifier,**changes):
        for entry in self.document['providers']:
            if entry['id']==identifier:entry.update(changes)
        self.use(self.document)

    def set_teacher(self,course,identifier,enabled):
        for item in self.document['offers']:
            if item['id']==course:
                for teacher in item['teachers']:
                    if teacher['provider_id']==identifier:teacher['enabled']=enabled
        self.use(self.document)

    # The request, as POST /api/interest/start hands it to the store (B2).
    def request(self,payload=None,*,email_key=ABSENT,phone_key=ABSENT,**values):
        payload=interest() if payload is None else payload
        email=payload.get('email') if isinstance(payload,dict) else None
        request={'id':str(uuid4()),'receipt':uuid4().hex*2,'fingerprint':request_fingerprint(payload),'payload':payload,
                 'phone_key':key('phone',payload.get('phone')) if phone_key is ABSENT else phone_key,
                 'email_key':(key('email',email.casefold()) if isinstance(email,str) and email else None) if email_key is ABSENT else email_key,
                 'receipt_key':'receipt-key'}
        return request|values

    def statement(self,request,*,turnstile='verified'):
        """053's 8-argument entry: `turnstile` is Python's verdict, 'verified' only after a passing check (F5)."""
        return ('SELECT appointment_system.api_start_interest('+','.join(literal(request[name]) for name in ('id','receipt','fingerprint'))+
                ','+literal(request['payload'])+'::jsonb,'+','.join(literal(request[name]) for name in ('phone_key','email_key','receipt_key'))+
                ','+literal(turnstile)+');')

    def send(self,request,*,role=WEB):
        return self.db.value(self.statement(request),role=role)

    def timed(self,request):
        started=time.monotonic()
        answer=self.send(request)
        return answer,time.monotonic()-started

    def received(self,request):
        answer=self.send(request)
        self.assertEqual((answer['code'],answer['state'],answer['request_id']),('ok','received',request['id']),answer)
        return answer

    def row(self,request):
        return self.db.value('SELECT to_jsonb(e) FROM appointment_system.enquiries e WHERE request_id='+literal(request['id'])+';')

    def jobs(self,request):
        return self.db.value("SELECT coalesce(jsonb_agg(jsonb_build_object('kind',kind,'generation',generation,'state',state,"
                             "'hours',round(extract(epoch FROM deadline_at-created_at)/3600)) ORDER BY kind),'[]'::jsonb) "
                             "FROM appointment_system.enquiry_delivery_jobs WHERE request_id="+literal(request['id'])+';')

    def kinds(self,request):
        return {job['kind'] for job in self.jobs(request)}

    def counts(self):
        """Rows, jobs and every quota count used so far."""
        return tuple(int(self.db.scalar(statement)) for statement in ('SELECT count(*) FROM appointment_system.enquiries;',
            'SELECT count(*) FROM appointment_system.enquiry_delivery_jobs;','SELECT coalesce(sum(attempts),0) FROM appointment_system.request_limits;'))

    def refused(self,code,request,*,counted=False):
        """A refusal answers only its code and leaves no row and no job; only a quota refusal has
        counted the attempt (`counted`), every earlier refusal leaves no count either."""
        before=self.counts()
        self.assertEqual(self.send(request),{'code':code})
        self.assertIsNone(self.row(request))
        after=self.counts()
        self.assertEqual(after[:2],before[:2])
        if not counted:self.assertEqual(after,before)


class AdmittedSQL(InterestV3Fixture):
    def test_a_course_interest_is_received_verified_and_kept_exactly(self):
        request=self.request(interest(**G1))
        self.received(request)
        row=self.row(request)
        self.assertEqual(row['payload'],request['payload'])
        self.assertEqual(set(row['payload']),KEYS)
        self.assertIsNotNone(row['verified_at'])
        self.assertEqual((row['email_key'],row['receipt_digest'],row['request_fingerprint'],row['receipt_key_id']),
                         (request['phone_key'],request['receipt'],request['fingerprint'],'receipt-key'))
        self.assertEqual((row['code_digest'],row['code_ciphertext'],row['generation'],row['attempts']),(None,None,1,0))
        self.assertEqual(row['payload']['teacher_id'],'sharda')
        self.assertEqual(self.jobs(request),[{'kind':kind,'generation':0,'state':'pending','hours':24}
                                             for kind in sorted(ALWAYS|{'acknowledgement'})])

    def test_not_decided_yet_naming_a_listed_teacher_is_received_without_an_email(self):
        request=self.request(interest(**G2,email=''))
        self.assertIsNone(request['email_key'])
        self.received(request)
        self.assertEqual(self.row(request)['payload'],request['payload'])
        self.assertEqual(self.kinds(request),ALWAYS)

    def test_the_answer_is_the_enquiry_view_and_reads_back_the_same(self):
        request=self.request()
        answer=self.received(request)
        self.assertEqual(answer['verification_delivery'],'unavailable')
        again=self.db.value('SELECT appointment_system.enquiry_view('+literal(request['id'])+','+literal(request['receipt'])+');',role=WEB)
        self.assertEqual((again['code'],again['state'],again['request_id']),('ok','received',request['id']))

    def test_every_teacher_the_read_lists_can_be_chosen_with_and_without_a_course(self):
        for teacher,course in (('sharda',COURSE),('meera',COURSE),('asha','intro-course'),('sharda',None),('meera',None),('asha',None)):
            with self.subTest(teacher=teacher,course=course):
                self.received(self.request(interest(teacher_id=teacher,offer_id=course,email='',
                                                    phone='+91987654'+str(3000+len(teacher)*10+(course is None)))))


class GoldenSQL(InterestV3Fixture):
    def stored_bytes(self,request,name):
        return self.db.scalar("SELECT encode(convert_to(payload->>"+literal(name)+",'UTF8'),'hex') FROM appointment_system.enquiries "
                              "WHERE request_id="+literal(request['id'])+';')

    def test_the_two_golden_values_are_admitted_and_kept_byte_for_byte(self):
        for golden,subject,message,phone in ((G1,G1_SUBJECT,G1_MESSAGE,'+919876543213'),(G2,G2_SUBJECT,G2_MESSAGE,'+919876543214')):
            with self.subTest(golden['teacher_id']):
                payload=interest(**golden,phone=phone)
                self.assertEqual((payload['subject'],payload['message']),(subject,message))
                request=self.request(payload)
                self.received(request)
                self.assertEqual(self.stored_bytes(request,'subject'),subject.encode().hex())
                self.assertEqual(self.stored_bytes(request,'message'),message.encode().hex())
                self.assertEqual(self.row(request)['payload'],payload)
        self.assertIn(b' \xc2\xb7 ',G1_SUBJECT.encode())
        self.assertEqual(G1_MESSAGE.count('\n'),1)

    def test_a_near_miss_of_the_construction_is_refused(self):
        misses={'bullet instead of the middle dot':{'subject':G1_SUBJECT.replace('\u00b7','\u2022')},
                'two spaces':{'subject':G1_SUBJECT.replace(' \u00b7 ','  \u00b7 ')},
                'other teacher':{'subject':'Course interest: vedic-astrology-basics \u00b7 meera'},
                'no line break':{'message':G1_MESSAGE.replace('\n','')},
                'a space after the line break':{'message':G1_MESSAGE.replace('\n','\n ')},
                'comma without a space':{'message':G1_MESSAGE.replace(', ',',')},
                'topics reordered':{'message':G1['note']+'\nTopics: \u0926\u0936\u093e, \u0915\u0941\u0902\u0921\u0932\u0940'},
                'line break with no note':{'message':'\nTopics: \u0915\u0941\u0902\u0921\u0932\u0940, \u0926\u0936\u093e','note':''},
                'not decided yet with a course':{'subject':'Course interest: not decided yet \u00b7 sharda'}}
        for label,changes in misses.items():
            with self.subTest(label):
                self.refused('invalid_request',self.request(interest(**G1)|changes))


class SwitchesSQL(InterestV3Fixture):
    """Status rule 5: each switch refuses on its own, with and without a course."""

    def both(self,code,teacher='sharda'):
        self.refused(code,self.request(interest(teacher_id=teacher)))
        self.refused(code,self.request(interest(teacher_id=teacher,offer_id=None)))

    def test_the_interest_form_switched_off(self):
        self.change('site','enquiry',value=False)
        self.both('enquiry_closed')

    def test_courses_switched_off_for_the_whole_site(self):
        self.change('site','offers',value=False)
        self.both('offer_unavailable')
        self.both('offer_unavailable',teacher='asha')

    def test_the_course_switched_off(self):
        self.document['offers'][1]['enabled']=False;self.use(self.document)
        self.refused('offer_unavailable',self.request(interest()))
        # Meera teaches only this course, so with no course chosen she is not listed either.
        self.refused('offer_unavailable',self.request(interest(teacher_id='meera',offer_id=None)))
        self.received(self.request(interest(teacher_id='asha',offer_id='intro-course')))

    def test_the_teacher_switched_off_for_the_course(self):
        self.set_teacher(COURSE,'sharda',False)
        self.both('offer_unavailable')
        self.received(self.request(interest(teacher_id='meera')))

    def test_the_teacher_hidden_archived_or_a_draft(self):
        for teacher in ('hidden-one','archived-one','draft-one'):
            with self.subTest(teacher):self.both('offer_unavailable',teacher=teacher)
        # The same teacher refuses once she leaves the site, and is chosen again once she is back.
        self.set_provider('sharda',shown=False)
        self.both('offer_unavailable')
        self.set_provider('sharda',shown=True)
        self.received(self.request(interest()))

    def test_an_unknown_course_or_a_teacher_who_does_not_teach_it(self):
        self.refused('offer_unavailable',self.request(interest(offer_id='no-such-course')))
        for teacher in ('asha','loner','nobody'):
            with self.subTest(teacher):self.refused('offer_unavailable',self.request(interest(teacher_id=teacher)))

    def test_no_course_and_a_teacher_who_teaches_no_listed_course(self):
        for teacher in ('loner','nobody'):
            with self.subTest(teacher):self.refused('offer_unavailable',self.request(interest(teacher_id=teacher,offer_id=None)))

    def test_a_teacher_of_two_courses_is_judged_course_by_course(self):
        self.document['offers'][0]['teachers'].append({'provider_id':'sharda','enabled':True});self.use(self.document)
        self.set_teacher(COURSE,'sharda',False)
        listed={item['id']:item['teachers'] for item in self.db.value('SELECT appointment_system.public_read_document();')['offers']}
        self.assertEqual(listed,{'intro-course':['asha','sharda'],COURSE:['meera']})
        # Listed for course A, switched off for course B: A is admitted, B is not.
        self.received(self.request(interest(offer_id='intro-course',email='',phone='+919876543250')))
        self.refused('offer_unavailable',self.request(interest(offer_id=COURSE,email='',phone='+919876543251')))
        # No course chosen: admitted, because the read lists her for at least one course.
        self.received(self.request(interest(offer_id=None,email='',phone='+919876543252')))
        # Switched off for A as well: listed for no course, so "not decided yet" is refused too.
        self.set_teacher('intro-course','sharda',False)
        self.refused('offer_unavailable',self.request(interest(offer_id=None,email='',phone='+919876543253')))
        self.refused('offer_unavailable',self.request(interest(offer_id='intro-course',email='',phone='+919876543254')))


class AcknowledgementSQL(InterestV3Fixture):
    """D22: the visitor's email only while the read itself lists email for enquiry_received."""

    def without_acknowledgement(self):
        request=self.request()
        self.received(request)
        self.assertEqual(self.kinds(request),ALWAYS)
        # D17: the email is kept with the interest, though nothing is sent to it.
        self.assertEqual(self.row(request)['payload']['email'],EMAIL)

    def test_with_every_part_on_the_acknowledgement_is_queued(self):
        request=self.request();self.received(request)
        self.assertEqual(self.kinds(request),ALWAYS|{'acknowledgement'})

    def test_the_email_channel_switched_off(self):
        self.change('messages','channels','email',value=False)
        self.without_acknowledgement()

    def test_the_grid_cell_switched_off(self):
        self.change('messages','grid','enquiry_received','email',value=False)
        self.without_acknowledgement()

    def test_another_kinds_cell_does_not_matter(self):
        self.change('messages','grid','enquiry_new','email',value=False)
        request=self.request();self.received(request)
        self.assertIn('acknowledgement',self.kinds(request))

    def test_no_mail_connection(self):
        self.db.sql('DELETE FROM appointment_system.mail_connection;')
        self.without_acknowledgement()

    def test_no_share_left_after_the_part_kept_for_codes(self):
        self.change('email_budget',value={'daily':200,'rolling':1000,'verification_daily':200,'verification_rolling':0})
        self.without_acknowledgement()


class IndependentOfBookingSQL(InterestV3Fixture):
    def test_the_big_booking_switch_off(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;')
        self.received(self.request())

    def test_her_own_booking_and_online_payment_off(self):
        self.set_provider('sharda',booking=False,payment={'online':False,'direct_note':names('Synthetic note')})
        self.received(self.request())

    def test_online_payment_off_for_the_site(self):
        self.change('site','online_payment',value=False)
        self.received(self.request())


class FieldsSQL(InterestV3Fixture):
    """B1c step 4: each malformed field alone is invalid_request, before any switch or quota."""

    # Values the form's model could build: the construction follows them, so only the rule named fails.
    BUILT={'teacher capitalised':{'teacher_id':'Sharda'},'teacher too long':{'teacher_id':'s'*81},
           'course capitalised':{'offer_id':'Vedic'},'course too long':{'offer_id':'v'*81},
           'phone empty':{'phone':''},'phone without country code':{'phone':'9876543212'},
           'phone with a leading zero':{'phone':'+0919876543212'},'phone too long':{'phone':'+9198765432123456'},
           'email not an address':{'email':'visitor'},'email without a dot':{'email':'visitor@example'},
           'email with a space':{'email':'a b@example.test'},'email too long':{'email':'v'*250+'@example.test'},
           'name one character':{'name':'A'},'name too long':{'name':'A'*101},'name not trimmed':{'name':' Synthetic Visitor'},
           'name only spaces':{'name':'   '},'name with a tab':{'name':'Synthetic\tVisitor'},
           'name with a line break':{'name':'Synthetic\nVisitor'},'name with delete':{'name':'Synthetic\x7fVisitor'},
           'name with an escape':{'name':'Synthetic\x1bVisitor'},'name with a C1 next line':{'name':'Synthetic\x85Visitor'},
           'name with U+009F':{'name':'Synthetic\x9fVisitor'},'a topic with a C1 next line':{'topics':['a\x85b']},
           'a topic with U+009F':{'topics':['a\x9fb']},'a note with a C1 next line':{'note':'a\x85b'},
           'a note with U+009F':{'note':'a\x9fb'},
           'no course with topics':{'offer_id':None,'topics':['\u0915\u0941\u0902\u0921\u0932\u0940']},
           'seven topics':{'topics':['t'+str(n) for n in range(7)]},'a topic of 41 characters':{'topics':['t'*41]},
           'an empty topic':{'topics':['']},'a topic with a tab':{'topics':['a\tb']},'a topic with a line break':{'topics':['a\nb']},
           'a note of 1001 characters':{'note':'n'*1001},'a note with a tab':{'note':'a\tb'},
           'a note with a carriage return':{'note':'a\r\nb'},'a note with delete':{'note':'a\x7fb'}}
    # Values only a direct call could send.
    RAW={'teacher missing':{'teacher_id':ABSENT},'teacher null':{'teacher_id':None},'course a number':{'offer_id':7},
         'course missing':{'offer_id':ABSENT},'phone missing':{'phone':ABSENT},'phone a number':{'phone':919876543212},
         'email null':{'email':None},'email missing':{'email':ABSENT},'name a list':{'name':['Synthetic Visitor']},
         'name missing':{'name':ABSENT},'consent false':{'consent':False},'consent text':{'consent':'true'},'consent one':{'consent':1},
         'consent missing':{'consent':ABSENT},'an extra key':{'dob':'1990-01-01'},'format 2':{'format':2},'format text':{'format':'3'},
         'format decimal':{'format':3.5},'format missing':{'format':ABSENT},'source':{'source':'contact'},'kind':{'kind':'contact'},
         'service interest':{'service_interest':None},'subject not built':{'subject':'Synthetic subject'},
         'message not built':{'message':'Synthetic message'},'subject missing':{'subject':ABSENT},'message a list':{'message':[]},
         'topics not a list':{'topics':'x'},'a topic not text':{'topics':[5]},'note not text':{'note':None},'note missing':{'note':ABSENT}}

    def payloads(self):
        yield from ((label,interest(**changes)) for label,changes in self.BUILT.items())
        yield from ((label,altered(**changes)) for label,changes in self.RAW.items())
        yield 'not an object',['format',3]
        yield 'too large',interest()|{'note':'n'*16001}

    def test_each_malformed_field_is_refused_and_leaves_nothing(self):
        for label,payload in self.payloads():
            with self.subTest(label):self.refused('invalid_request',self.request(payload,phone_key=key('phone',PHONE)))

    def test_the_request_values_are_checked_too(self):
        cases={'receipt':{'receipt':'x'*64},'receipt missing':{'receipt':None},'fingerprint':{'fingerprint':'F'*64},
               'phone key':{'phone_key':'z'},'phone key missing':{'phone_key':None},'receipt key':{'receipt_key':'Receipt Key'},
               'receipt key missing':{'receipt_key':None},'receipt key too long':{'receipt_key':'k'*33},
               'email key missing for an email':{'email_key':None},'email key malformed':{'email_key':'q'*64},
               'request id missing':{'id':None}}
        for label,values in cases.items():
            with self.subTest(label):self.refused('invalid_request',self.request()|values)
        self.refused('invalid_request',self.request(interest(email=''),email_key=key('email','')))

    def test_the_bounds_themselves_are_admitted(self):
        bounds={'name of two':{'name':'Al'},'name of 100':{'name':'A'*100},'six topics of 40':{'topics':['t'*39+str(n) for n in range(6)]},
                'a note of 1000 with line breaks':{'note':('n'*99+'\n')*10},'no note with topics':{'note':''},
                'Hindi name with a joiner':{'name':'\u0936\u094d\u200d\u0930\u0940 \u0935\u0930\u094d\u092e\u093e'},
                'a joiner in a topic and in the note':{'topics':['\u0915\u094d\u200d\u0937'],'note':'\u0936\u094d\u200d\u0930\u0940\nok'},
                'U+00A0, the first character after the C1 range':{'name':'Synthetic\xa0Visitor'},
                'a plus address':{'email':'visitor+course@example.test'},'the shortest mobile':{'phone':'+1234567'}}
        for number,(label,changes) in enumerate(bounds.items()):
            with self.subTest(label):
                self.received(self.request(interest(**{'phone':'+9198765432'+str(30+number),'email':''}|changes)))

    def test_shape_comes_before_the_switches(self):
        self.change('site','enquiry',value=False)
        self.refused('invalid_request',self.request(interest(consent=False)))
        self.change('site','enquiry',value=True);self.change('site','offers',value=False)
        self.refused('invalid_request',self.request(interest(teacher_id='Sharda')))


class QuotaSQL(InterestV3Fixture):
    """Fixed hour windows (001:2723): each test first makes sure at least 60 seconds of this hour remain."""

    def setUp(self):
        super().setUp()
        left=int(self.db.scalar('SELECT 3600-floor(extract(epoch FROM clock_timestamp()))::bigint%3600;'))
        if left<60:time.sleep(left+1)

    def test_the_fourth_interest_from_one_number_within_the_hour_waits(self):
        for index in range(3):self.received(self.request(interest(email='visitor'+str(index)+'@example.test')))
        self.refused('please_wait',self.request(interest(email='visitor9@example.test')),counted=True)
        self.assertEqual(self.db.scalar("SELECT attempts FROM appointment_system.request_limits WHERE scope='contact_phone';"),'4')
        # Another number is not held back by this one, and no email is needed to count it.
        self.received(self.request(interest(phone='+919876543299',email='')))

    def test_the_fourth_interest_for_one_email_address_within_the_hour_waits(self):
        for index in range(3):self.received(self.request(interest(phone='+91987654321'+str(index))))
        self.refused('please_wait',self.request(interest(phone='+919876543219')),counted=True)
        self.assertEqual(self.db.scalar("SELECT attempts FROM appointment_system.request_limits WHERE scope='contact_email';"),'4')

    def test_a_refused_request_and_a_replay_use_up_no_count(self):
        self.change('site','enquiry',value=False)
        for _ in range(4):self.refused('enquiry_closed',self.request())
        self.change('site','enquiry',value=True)
        first=self.request()
        for _ in range(5):self.received(first)
        for _ in range(2):self.received(self.request())
        self.assertEqual(self.db.scalar("SELECT attempts FROM appointment_system.request_limits WHERE scope='contact_phone';"),'3')

    def test_the_new_scope_counts_three_an_hour_for_the_website(self):
        # Since 064 (section 5) the studio's staff login reaches no function, this one included; the website's counts.
        self.db.scalar("SELECT appointment_system.provision_login('abs_staff','staff');")
        number=key('phone','+919800000000')
        answers=[self.db.value("SELECT appointment_system.consume_request_limit('contact_phone',"+literal(number)+');',role=WEB)
                 for _ in range(4)]
        self.assertEqual([answer['allowed'] for answer in answers],[True,True,True,False])
        result=self.db.sql("SELECT appointment_system.consume_request_limit('contact_phone',"+literal(number)+');',role='abs_staff',check=False)
        self.assertIn('permission denied for function consume_request_limit',result.stderr)
        self.assertTrue(1<=answers[-1]['retry_after']<=3600)
        self.refused_scope("SELECT appointment_system.consume_request_limit('contact_fax',"+literal(number)+');')
        result=self.db.sql("INSERT INTO appointment_system.request_limits(scope,key_digest,window_start,expires_at,attempts) VALUES"
                           "('contact_fax',"+literal(number)+",clock_timestamp(),clock_timestamp(),1);",check=False)
        self.assertIn('request_limits_scope_check',result.stderr)

    def refused_scope(self,statement):
        self.refused_message('P0503','unsupported request scope',statement)

    def refused_message(self,code,message,statement):
        result=self.db.sql('\\set VERBOSITY verbose\n'+statement,role=WEB,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(code+': '+message,result.stderr)


class ReplaySQL(InterestV3Fixture):
    def test_the_same_request_answers_the_same_view_once(self):
        request=self.request()
        first=self.received(request);second=self.received(request)
        self.assertEqual({key:first[key] for key in ('code','request_id','state','generation')},
                         {key:second[key] for key in ('code','request_id','state','generation')})
        # One row; its jobs: both Sheets rows and the thank-you (no practice notice since 053, D-131).
        self.assertEqual(self.counts()[:2],(1,len(ALWAYS|{'acknowledgement'})))

    def test_anything_else_under_the_same_id_is_a_conflict(self):
        request=self.request();self.received(request)
        changed=interest(note='Mornings suit me.')
        for label,values in (('payload',{'payload':changed,'fingerprint':request_fingerprint(changed)}),('payload only',{'payload':changed}),
                             ('receipt',{'receipt':uuid4().hex*2}),('fingerprint',{'fingerprint':uuid4().hex*2})):
            with self.subTest(label):self.assertEqual(self.send(request|values),{'code':'request_conflict'})
        self.assertEqual(self.row(request)['payload'],request['payload'])

    def test_a_saved_interest_replays_after_the_form_is_switched_off(self):
        request=self.request();self.received(request)
        self.change('site','enquiry',value=False);self.change('site','offers',value=False)
        self.received(request)
        self.forget_format_3()
        self.received(request)


class VersionSQL(InterestV3Fixture):
    def test_before_format_3_there_are_no_interests(self):
        # Chunk 03 (lane VR): `forget_format_3` now leaves the format 3 twin; version 1 is `forget_to_version_1`.
        for label,arrange in (('version 1',self.forget_to_version_1),('version 2',lambda:self.use(resource_business(),rows=False))):
            with self.subTest(label):
                arrange()
                self.refused('contact_unavailable',self.request())
                self.refused('contact_unavailable',self.request(['malformed'],phone_key=key('phone',PHONE)))

    def test_the_email_code_enquiry_refuses_format_3_while_the_switch_is_off(self):
        # Changed behaviour (G5, 066): admitted on format 3 while `site.enquiry` is on (tests/test_sql_converted_sites.py).
        self.use(self.document|{'site':self.document['site']|{'enquiry':False}},rows=False)
        statement=('SELECT appointment_system.api_start_enquiry('+literal(str(uuid4()))+",repeat('a',64),repeat('b',64),"+
                   literal({'email':EMAIL,'name':'Synthetic Visitor','message':'Synthetic question'})+
                   "::jsonb,repeat('c',64),repeat('d',120),repeat('e',64),'receipt-key','code-key');")
        self.refused_on_web('P0422',UNSUPPORTED,statement)

    def refused_on_web(self,code,message,statement):
        result=self.db.sql('\\set VERBOSITY verbose\n'+statement,role=WEB,check=False)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(code+': '+message,result.stderr)


class ReadersSQL(InterestV3Fixture):
    """The readers of today's enquiries take a format 3 interest unchanged (D13)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_staff','staff');")

    def setUp(self):
        super().setUp()
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;')
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                        'TRUNCATE appointment_system.studio_sessions CASCADE;')
        self.saved=self.request(interest(**G1));self.received(self.saved)

    def job(self,kind):
        return self.db.value("SELECT to_jsonb(j)||jsonb_build_object('payload',e.payload,'verified_at',e.verified_at) "
                             "FROM appointment_system.enquiry_delivery_jobs j JOIN appointment_system.enquiries e USING(request_id) "
                             "WHERE j.request_id="+literal(self.saved['id'])+' AND j.kind='+literal(kind)+';')

    def test_each_sheet_takes_its_row_in_both_current_layouts(self):
        for layout in (3,4):
            for role in ('client','agency'):
                with self.subTest(layout=layout,role=role):
                    self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
                                "INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,layout_version) "
                                'VALUES('+literal(role)+",'synthetic-subject','synthetic-client','synthetic_sheet','ready',1,"+str(layout)+');')
                    job=self.job(role+'_sheet')
                    values=enquiry_values(job,layout,project=self.declared['project_id'])
                    self.assertEqual(values[7:9],[G1_SUBJECT,G1_MESSAGE])
                    statement='SELECT appointment_system.entry_assign_enquiry_row('+literal(role)+','+literal(job['id'])+','+literal(values)+'::jsonb);'
                    assigned=self.db.value(statement)
                    self.assertIsNotNone(assigned)
                    self.assertEqual(self.db.value(statement),assigned)
                    changed=deepcopy(values);changed[7]='Synthetic subject'
                    self.assertIsNone(self.db.value('SELECT appointment_system.entry_assign_enquiry_row('+literal(role)+','+literal(job['id'])+','+literal(changed)+'::jsonb);'))

    def test_the_staff_inbox_lists_it(self):
        # The studio's inbox pages (studio_inbox_list and _detail) are gone: format 3 refuses every studio session (060,
        # critique I3) and 064 (section 5) revoked both from every login; the room's part B brings the inbox back.
        self.assertEqual(self.db.value("SELECT to_jsonb(i) FROM appointment_system.staff_items('client') i WHERE item_key="+literal('enquiry:'+self.saved['id'])+';'),
                         {'item_key':'enquiry:'+self.saved['id'],'category':'enquiry','state':'received','created_at':self.row(self.saved)['verified_at'],
                          'reference':self.saved['id'],'subject':G1_SUBJECT,'reason':None})


class ReadAgreementSQL(InterestV3Fixture):
    """D14: the read and the admission judge every teacher of every course by one predicate (B1a)."""

    def read(self):
        return self.db.value('SELECT appointment_system.public_read_document();')

    def listed(self):
        return {item['id']:item['teachers'] for item in self.read()['offers']}

    def test_the_read_lists_exactly_the_teachers_admission_accepts(self):
        arrangements=(('as saved',lambda:None),('sharda switched off for the course',lambda:self.set_teacher(COURSE,'sharda',False)),
                      ('meera hidden',lambda:self.set_provider('meera',shown=False)),
                      ('the course off',lambda:(self.document['offers'][1].update(enabled=False),self.use(self.document))),
                      ('courses off',lambda:self.change('site','offers',value=False)))
        number=0
        for label,arrange in arrangements:
            arrange()
            listed=self.listed()
            if label=='as saved':self.assertEqual(listed,{'intro-course':['asha'],COURSE:['sharda','meera']})
            for item in self.document['offers']:
                for teacher in item['teachers']:
                    with self.subTest(label=label,course=item['id'],teacher=teacher['provider_id']):
                        number+=1
                        request=self.request(interest(teacher_id=teacher['provider_id'],offer_id=item['id'],email='',phone='+9198765'+str(40000+number)))
                        admitted=self.send(request)
                        self.assertEqual(admitted['code']=='ok',teacher['provider_id'] in listed.get(item['id'],[]),admitted)
                        self.assertEqual(self.db.scalar('SELECT appointment_system.public_read_teacher_listed('+literal(self.document)+'::jsonb,'+
                                                        literal(item)+'::jsonb,'+literal(teacher)+'::jsonb);'),
                                         't' if teacher['provider_id'] in listed.get(item['id'],[]) else 'f')
            # With no course chosen, a teacher is admitted exactly while the read lists her for some course.
            anywhere={identifier for teachers in listed.values() for identifier in teachers}
            for entry in self.document['providers']:
                with self.subTest(label=label,course=None,teacher=entry['id']):
                    number+=1
                    admitted=self.send(self.request(interest(teacher_id=entry['id'],offer_id=None,email='',phone='+9198765'+str(40000+number))))
                    self.assertEqual(admitted['code']=='ok',entry['id'] in anywhere,admitted)


    def test_a_teacher_who_is_not_active_is_never_listed_even_if_marked_shown(self):
        # The document rule already forbids "shown" for any status but active (041 settings_provider_valid);
        # the one predicate still refuses such a teacher on its own, for the read and for admission alike.
        for status in ('archived','draft'):
            with self.subTest(status=status):
                document=deepcopy(self.document)
                for entry in document['providers']:
                    if entry['id']=='meera':entry.update(status=status,shown=True)
                self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business_v3('+literal(document)+'::jsonb);'),'f')
                course=document['offers'][1]
                teacher=next(entry for entry in course['teachers'] if entry['provider_id']=='meera')
                self.assertEqual(self.db.scalar('SELECT appointment_system.public_read_teacher_listed('+literal(document)+'::jsonb,'+
                                                literal(course)+'::jsonb,'+literal(teacher)+'::jsonb);'),'f')
                self.use(document)
                self.assertNotIn('meera',self.listed()[COURSE])
                self.refused('offer_unavailable',self.request(interest(teacher_id='meera',email='',phone='+919876543270')))
                self.refused('offer_unavailable',self.request(interest(teacher_id='meera',offer_id=None,email='',phone='+919876543271')))

    def test_the_longest_ids_the_settings_document_allows_are_listed_and_admitted(self):
        # R-1: the settings document's own id rule (041 settings_id) admits 80 characters.
        teacher=('sharda-'+'x'*80)[:80]
        course=('vedic-astrology-foundations-for-hindi-speaking-beginners-'+'y'*80)[:80]
        self.assertEqual((len(teacher),len(course)),(80,80))
        self.document['providers'].append(provider(teacher,names=names('Long')))
        self.document['offers'].append(offer(course,teachers=(teacher,'sharda')))
        self.assertEqual(self.db.scalar('SELECT appointment_system.validate_business_v3('+literal(self.document)+'::jsonb);'),'t')
        self.use(self.document)
        self.assertEqual(self.listed()[course],[teacher,'sharda'])
        for number,(chosen_teacher,chosen_course) in enumerate(((teacher,course),('sharda',course),(teacher,None))):
            with self.subTest(teacher=chosen_teacher,course=chosen_course):
                request=self.request(interest(teacher_id=chosen_teacher,offer_id=chosen_course,email='',phone='+91987654326'+str(number)))
                self.received(request)
                self.assertEqual(self.row(request)['payload'],request['payload'])
                self.assertEqual(request['payload']['subject'],'Course interest: '+(chosen_course or 'not decided yet')+' \u00b7 '+chosen_teacher)
        # One character more is the shape's refusal, before any switch is read.
        self.refused('invalid_request',self.request(interest(teacher_id=teacher+'x',offer_id=course,email='')))
        self.refused('invalid_request',self.request(interest(teacher_id=teacher,offer_id=course+'y',email='')))
        self.refused('invalid_request',self.request(interest(teacher_id=teacher+'x',offer_id=None,email='')))

class LockSQL(InterestV3Fixture):
    def test_an_owner_save_switching_the_form_off_is_waited_for_and_then_decides(self):
        closed=deepcopy(self.document);closed['site']['enquiry']=False
        self.held(self.save_statement(closed,reason='Synthetic pause of course interests'))
        request=self.request()
        answer,waited=self.timed(request)
        self.assertGreater(waited,1)
        self.assertEqual(answer,{'code':'enquiry_closed'})
        self.assertIsNone(self.row(request))

    def test_the_booking_lock_and_the_product_switch_never_delay_an_interest(self):
        self.held('SELECT pg_advisory_xact_lock(83124,4);SELECT 1 FROM appointment_system.control_product_state FOR UPDATE;',role='postgres')
        answer,waited=self.timed(self.request())
        self.assertLess(waited,2)
        self.assertEqual((answer['code'],answer['state']),('ok','received'))

    def test_a_settings_row_held_for_update_is_waited_for(self):
        self.held('SELECT 1 FROM appointment_system.intake_settings FOR UPDATE;',role='postgres')
        answer,waited=self.timed(self.request())
        self.assertGreater(waited,1)
        self.assertEqual(answer['state'],'received')

    def test_maintenance_fences_an_interest_until_it_ends(self):
        self.held('SELECT pg_advisory_xact_lock(83124,5);',role='postgres')
        answer,waited=self.timed(self.request())
        self.assertGreater(waited,1)
        self.assertEqual(answer['state'],'received')

    def test_the_lock_order_in_the_source(self):
        def body(name):
            return self.db.scalar("SELECT prosrc FROM pg_proc WHERE pronamespace='appointment_system'::regnamespace AND proname="+literal(name)+';')
        wrapper=body('api_start_interest')
        order=[wrapper.find(marker) for marker in ('pg_advisory_xact_lock_shared(83124,5)','require_registered_caller(ARRAY[\'web\'])',
                                                    'entry_start_interest_v3(')]
        self.assertTrue(0<=order[0]<order[1]<order[2],order)
        entry=body('entry_start_interest_v3')
        order=[entry.find(marker) for marker in ("'appointment-contact:'",'FROM appointment_system.enquiries WHERE request_id=p_id FOR UPDATE',
                                                  'FROM appointment_system.intake_settings WHERE singleton FOR SHARE',
                                                  'interest_payload_valid(p_payload)',"spec#>'{site,enquiry}'",
                                                  "consume_request_limit('contact_phone'",'INSERT INTO appointment_system.enquiries')]
        self.assertTrue(all(position>=0 for position in order),order)
        self.assertEqual(order,sorted(order))
        for text in (wrapper,entry):
            for forbidden in ('83124,4','locked_settings_version','control_product_state','control_admission','lock_contact_intake'):
                self.assertNotIn(forbidden,text)


class GrantsSQL(InterestV3Fixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for role,purpose in (('abs_staff','staff'),('abs_worker','worker'),('abs_backup','backup'),('abs_maintenance','maintenance'),('abs_journal','journal')):
            cls.db.scalar('SELECT appointment_system.provision_login('+literal(role)+','+literal(purpose)+');')

    def privilege(self,role,signature):
        return self.db.scalar('SELECT has_function_privilege('+literal(role)+','+literal('appointment_system.'+signature)+",'EXECUTE');")

    def test_only_web_may_start_an_interest_and_nobody_runs_the_inner_functions(self):
        # 053 adds the 8-argument forms (Turnstile, F5) beside 045's; since 064 (section 5) the studio's staff login
        # reaches no function, the request limit included.
        allowed={'api_start_interest(uuid,text,text,jsonb,text,text,text)':('appointment_system_web',),
                 'api_start_interest(uuid,text,text,jsonb,text,text,text,text)':('appointment_system_web',),
                 'consume_request_limit(text,text)':('appointment_system_web',)}
        inner=('entry_start_interest_v3(uuid,text,text,jsonb,text,text,text)','entry_start_interest_v3(uuid,text,text,jsonb,text,text,text,text)',
               'interest_payload_valid(jsonb)',
               'entry_consume_request_limit(text,text)','public_read_teacher_listed(jsonb,jsonb,jsonb)')
        for signature,roles in allowed.items():
            for role in ROLES:
                with self.subTest(signature=signature,role=role):self.assertEqual(self.privilege(role,signature),'t' if role in roles else 'f')
        for signature in inner:
            for role in ROLES:
                with self.subTest(signature=signature,role=role):self.assertEqual(self.privilege(role,signature),'f')
        request=self.request()
        for role in ROLES[1:]:
            with self.subTest(role=role):
                result=self.db.sql(self.statement(request),role=role,check=False)
                self.assertIn('permission denied for function api_start_interest',result.stderr)
        result=self.db.sql(self.statement(request).replace('api_start_interest','entry_start_interest_v3'),role=WEB,check=False)
        self.assertIn('permission denied for function entry_start_interest_v3',result.stderr)
        self.assertIsNone(self.row(request))

    def test_every_function_of_this_change_is_closed_to_public_and_definers_pin_their_lookup(self):
        lines=SOURCE.read_text().splitlines()
        created=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE FUNCTION')})
        replaced=sorted({line.split('appointment_system.')[1].split('(')[0] for line in lines if line.startswith('CREATE OR REPLACE FUNCTION')})
        self.assertEqual(created,['api_start_interest','entry_start_interest_v3','interest_payload_valid'])
        self.assertEqual(replaced,['entry_consume_request_limit'])
        listed='('+','.join(literal(name) for name in created+replaced+['public_read_teacher_listed'])+')'
        where="FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed
        # Five functions, two of them with 053's 8-argument form beside 045's.
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+';'),'7')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                                        "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN "+listed+" AND a.grantee=0;"),'0')
        self.assertEqual(self.db.value('SELECT jsonb_agg(p.proname ORDER BY p.proname) '+where+' AND p.prosecdef;'),
                         ['api_start_interest','api_start_interest','entry_consume_request_limit','entry_start_interest_v3',
                          'entry_start_interest_v3'])
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+" AND NOT 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(coalesce(p.proconfig,'{}'));"),'0')
        self.assertEqual(self.db.value("SELECT jsonb_object_agg(p.proname,p.provolatile) "+where+';'),
                         {'api_start_interest':'v','entry_consume_request_limit':'v','entry_start_interest_v3':'v',
                          'interest_payload_valid':'i','public_read_teacher_listed':'i'})
        self.assertEqual(self.db.scalar('SELECT count(*) '+where+" AND pg_get_userbyid(p.proowner)<>'appointment_system_owner';"),'0')
        self.assertNotIn('TO PUBLIC',SOURCE.read_text().upper())
        self.assertEqual([line for line in lines if line.upper().startswith(('GRANT','ALTER DEFAULT'))],
                         ['GRANT EXECUTE ON FUNCTION appointment_system.api_start_interest(uuid,text,text,jsonb,text,text,text) TO appointment_system_web_access;'])


class PassingTurnstile:
    """A synthetic Turnstile double: every token passes (the real check has its own tests)."""

    def verify(self,token,action,*,idempotency_key):
        from appointment_system.turnstile import VERIFIED
        return VERIFIED


class HttpSQL(InterestV3Fixture):
    """The Python half as built, over real HTTP, against 045 and 053: POST /api/interest/start with the real
    model (InterestRequest: the page's language and its Turnstile token), payload builder, receipt and quota keys and
    Store.start_interest."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")

    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient
        from appointment_system.application import create_application
        from appointment_system.configuration import installation as current_installation
        from appointment_system.secret_configuration import booking_settings
        from .sql_store import IsolatedStore
        from .test_application import Reader,environment
        from .test_contact_protection import keys
        self.keys=keys();self.origin=current_installation()['origin']
        app=create_application(IsolatedStore(self.db,WEB),booking_settings(environment()),verified_client_address=lambda request:'127.0.0.1',
            worker_store=IsolatedStore(self.db,'abs_worker'),contact_secrets=self.keys,contact_delivery_ready=True,projection_reader=Reader(False),
            turnstile=PassingTurnstile())
        self.client=TestClient(app,base_url=self.origin);self.addCleanup(self.client.close)
        # A 503 here records an operational incident; none may outlive the module (order-independence).
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.operational_incidents;')

    def body(self,**changes):
        return {'request_id':str(uuid4()),'teacher_id':'sharda','offer_id':COURSE,'name':'Synthetic Visitor','phone':PHONE,
                'email':'visitor@example.com','topics':G1['topics'],'note':G1['note'],'consent':True,'language':'hi',
                'turnstile_token':'synthetic-token'}|changes

    def post(self,body,credential=None):
        return self.client.post('/api/interest/start',json=body,
                                headers={'Origin':self.origin,'x-enquiry-receipt':credential or self.keys.receipt_keys.issue()})

    def test_the_two_golden_values_go_through_the_route_and_are_kept_byte_for_byte(self):
        cases=((G1,'visitor@example.com','+919876543215',G1_SUBJECT,G1_MESSAGE),(G2,'','+919876543216',G2_SUBJECT,G2_MESSAGE))
        for golden,email,phone,subject,message in cases:
            with self.subTest(golden['teacher_id']):
                body=self.body(**golden,email=email,phone=phone);credential=self.keys.receipt_keys.issue()
                for _ in range(2):
                    response=self.post(body,credential)
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertEqual(response.json(),{'code':'ok','request_id':body['request_id'],'state':'received'})
                saved={'id':body['request_id']};row=self.row(saved)
                self.assertEqual(set(row['payload']),KEYS)
                self.assertEqual((row['payload']['subject'],row['payload']['message'],row['payload']['email']),(subject,message,email))
                self.assertEqual(row['email_key'],self.keys.digest('phone-quota',phone))
                self.assertEqual(self.kinds(saved),ALWAYS|({'acknowledgement'} if email else set()))
        self.assertEqual(self.counts()[0],2)

    def test_a_hinglish_interest_goes_through_the_route_and_keeps_its_language(self):
        # Chunk 04 (B1, RD-95; request W-6): the page may be in Hinglish (`hi-Latn`); Python's model and 076's
        # interest_payload_valid both accept it, and the interest keeps it for its messages. As for `en` and `hi`, the
        # document's own languages decide (053): a document without Hinglish refuses it.
        refused=self.body(language='hi-Latn',phone='+919876543218')
        self.assertEqual((lambda r:(r.status_code,r.json()))(self.post(refused)),(422,{'code':'invalid_request'}))
        self.assertIsNone(self.row({'id':refused['request_id']}))
        document=interest_document();document['languages']=document['languages']+['hi-Latn'];self.use(document)
        body=self.body(language='hi-Latn',phone='+919876543218')
        response=self.post(body)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.row({'id':body['request_id']})['payload']['language'],'hi-Latn')

    def test_the_databases_answers_reach_the_visitor_with_their_status(self):
        self.set_teacher(COURSE,'sharda',False)
        self.assertEqual((lambda r:(r.status_code,r.json()))(self.post(self.body())),(409,{'code':'offer_unavailable'}))
        self.set_teacher(COURSE,'sharda',True);self.change('site','enquiry',value=False)
        self.assertEqual((lambda r:(r.status_code,r.json()))(self.post(self.body())),(409,{'code':'enquiry_closed'}))
        self.change('site','enquiry',value=True)
        for index in range(3):
            self.assertEqual(self.post(self.body(email='visitor'+str(index)+'@example.com')).status_code,200)
        waited=self.post(self.body(email='visitor9@example.com'))
        self.assertEqual((waited.status_code,waited.json(),waited.headers.get('retry-after')),(429,{'code':'please_wait'},'60'))
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.assertEqual((lambda r:(r.status_code,r.json()))(self.post(self.body(phone='+919876543217'))),(503,{'code':'contact_unavailable'}))
        self.assertEqual(self.counts()[0],3)
