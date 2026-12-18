"""S13-S15, S18-S19: what the public read says, what it leaves out, its promise and its login."""
import itertools
import json
from copy import deepcopy
from pathlib import Path
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .settings_v3_cases import FOLDER,IN_PERSON,base,offer,provider,service
from .sql_public_read import READER,PublicReadFixture
from .sql_settings_v3 import UNSUPPORTED,empty_profile,full_profile

PROMISE={'provider_id':'asha','service_id':'asha-first','payment':'online','amount_paise':60000,'maximum_questions':1,
         'pricing_kind':'fixed','duration_minutes':45,'cancellation':{'rule':'talk','hours':None}}
# Since 042 was written: `phone_code` (054, the owner's code switch), `message_channels` (056, C5); her `timing` and
# `hours` (session 3.1, P2's end); `contact.phone_2` (the same session). Specification 04 §7, S13.
SITE_KEYS={'booking','online_payment','offers','enquiry','booking_for_someone_else','birth_details','languages','provider_word',
           'offer_word','timezone','horizon_days','notice_minutes','meeting','location','display_duration','channels',
           'phone_code','message_channels'}
PROVIDER_KEYS={'id','names','booking','timing','hours','payment','direct_note','cancellation','services','contact','contact_hours',
               'answering_phone','offers'}
SERVICE_KEYS={'id','names','duration_minutes','pricing','preparation','promise'}
VISITOR_KINDS={'booking_confirmation','booking_changed','enquiry_received'}
# Chunk 04 (077; RD-88 and plan B6): members present only when they say something, so a person offering one route and no
# closure reads exactly as before (J3): `site.closed`, her `payments` and `away`, a service's `promises`. Since chunk 04's
# end (the read tells a page the room's lookup and age switches): `site.lookup` and `site.ages`, present only while the
# settings carry them (a changed rule: the read used to carry neither).
SITE_OPTIONAL={'closed','lookup','ages'}
PROVIDER_OPTIONAL={'payments','away'}
SERVICE_OPTIONAL={'promises'}


def names(marker):
    return {'hi':marker+' जी','en':marker+' ji'}


class ContentSQL(PublicReadFixture):
    def test_the_saved_example_reads_exactly_as_the_contract_says(self):
        expected={'contract':1,
            'site':{'booking':True,'online_payment':True,'offers':True,'enquiry':True,'booking_for_someone_else':True,'birth_details':True,
                    'languages':['hi','en'],'provider_word':{'hi':'सलाहकार','en':'Advisor'},'offer_word':{'hi':'कोर्स','en':'Course'},
                    'timezone':'Asia/Kolkata','horizon_days':21,'notice_minutes':120,'meeting':'google_meet','location':None,'display_duration':True,
                    'phone_code':False,'channels':{'booking_confirmation':[],'booking_changed':[],'enquiry_received':[]},
                    'message_channels':dict.fromkeys(('booking_confirmation','booking_changed','enquiry_received'),['whatsapp','sms','email'])},
            'providers':[{'id':'asha','names':{'hi':'आशा जी','en':'Asha ji'},'booking':True,
                'timing':{'notice_minutes':120,'horizon_days':21},'hours':[{'weekday':0,'start':'10:00','end':'12:00'}],
                'payment':'online','direct_note':None,
                'cancellation':{'rule':'talk','hours':None},
                'services':[{'id':'asha-first','names':{'hi':'पहली सलाह','en':'First consultation'},'duration_minutes':45,
                             'pricing':{'kind':'fixed','amount_paise':60000,'maximum_questions':1},
                             'preparation':['birth_date','birth_time'],'promise':fingerprint(PROMISE)}],
                'contact':{'whatsapp':'+919876543210','phone':None,'phone_2':None,'email':None,
                           'map':{'kind':'area','label':'Example area','url':'https://maps.example.test/area'}},
                'contact_hours':[{'weekday':0,'start':'09:00','end':'17:00'}],'answering_phone':True,'offers':['intro-course']}],
            'offers':[{'id':'intro-course','names':{'hi':'परिचय कोर्स','en':'Introduction course'},'teachers':['asha']}]}
        answer=self.answer()
        self.assertEqual({key:value for key,value in answer.items() if key!='revision'},expected)
        # Python's canonical JSON and the database's agree, Hindi included: the revision is its hash.
        self.assertEqual(answer['revision'],fingerprint(expected))

    def test_the_promise_in_the_read_is_the_hash_of_booking_promise(self):
        self.assertEqual(self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');"),PROMISE)
        self.assertEqual(self.db.scalar("SELECT appointment_system.settings_digest(appointment_system.booking_promise('asha','asha-first'));"),
                         fingerprint(PROMISE))

    def test_lists_keep_document_order(self):
        self.document['providers'].insert(0,provider('zara',names=names('Zara')))
        self.document['services'][:0]=[service('zara-second','zara'),service('zara-first','zara')]
        self.document['offers'][:0]=[offer('zz-course',teachers=('zara','asha')),offer('aa-course',teachers=('asha','zara'))]
        self.use(self.document);self.fill('zara',full_profile())
        answer=self.answer()
        self.assertEqual([item['id'] for item in answer['providers']],['zara','asha'])
        self.assertEqual([item['id'] for item in answer['providers'][0]['services']],['zara-second','zara-first'])
        self.assertEqual([item['id'] for item in answer['offers']],['zz-course','aa-course','intro-course'])
        self.assertEqual([item['teachers'] for item in answer['offers']],[['zara','asha'],['asha','zara'],['asha']])
        self.assertEqual(answer['providers'][0]['offers'],['zz-course','aa-course'])

    def test_every_valid_shared_fixture_reads_with_the_invariant_and_python_agrees_on_its_revision(self):
        valid=sorted(FOLDER.glob('valid-*.json'))
        self.assertGreater(len(valid),20)
        profile=full_profile()
        for path in valid:
            with self.subTest(path.name):
                document=json.loads(path.read_text())
                self.use(document)
                self.db.sql('UPDATE appointment_system.provider_profiles SET hours='+literal(profile['hours'])+'::jsonb,contact_hours='+
                            literal(profile['contact_hours'])+'::jsonb,contact='+literal(profile['contact'])+'::jsonb,answering_phone=true;')
                answer=self.answer()
                # The website's switches and reviews (067's public_catalogue_members) come only with a document that has them.
                self.assertTrue({'contract','revision','site','providers','offers'}<=set(answer)<=
                                {'contract','revision','site','providers','offers','site_catalogue','reviews'})
                # 077 (RD-88, B6): the optional members appear only when they say something.
                self.assertTrue(SITE_KEYS<=set(answer['site'])<=SITE_KEYS|SITE_OPTIONAL)
                for member in ('lookup','ages'):
                    self.assertEqual(answer['site'].get(member),document.get(member))
                    self.assertEqual(member in answer['site'],member in document)
                listed=[item['id'] for item in document['providers'] if item['status']=='active' and item['shown']]
                self.assertEqual([item['id'] for item in answer['providers']],listed)
                for item in answer['providers']:
                    self.assertTrue(PROVIDER_KEYS<=set(item)<=PROVIDER_KEYS|PROVIDER_OPTIONAL)
                    for terms in item['services']:self.assertTrue(SERVICE_KEYS<=set(terms)<=SERVICE_KEYS|SERVICE_OPTIONAL)
                    # Both routes listed exactly when offered, the default first; each promised service then has both.
                    if 'payments' in item:
                        self.assertEqual((item['booking'],item['payment'],item['payments']),(True,'online',['online','direct']))
                    for terms in item['services']:
                        self.assertEqual('promises' in terms,'payments' in item and terms['promise'] is not None)
                    if item['booking']:
                        self.assertTrue(item['services']);self.assertIsNotNone(item['payment'])
                        self.assertTrue(all(terms['promise'] for terms in item['services']))
                    else:
                        self.assertTrue(all(terms['promise'] is None for terms in item['services']))
                        self.assertEqual((item['payment'],item['direct_note'],item['cancellation']),(None,None,{'rule':'talk','hours':None}))
                        self.assertNotIn('payments',item)


class EffectiveBookingSQL(PublicReadFixture):
    """S13: her booking is on only while everything it needs is there, and it says so honestly."""

    def bodies(self,cases):
        statement=("SELECT jsonb_agg(appointment_system.public_read_body(x->'spec',(x->>'switch')::boolean,x->'profiles',false) ORDER BY n) "
                   "FROM jsonb_array_elements("+literal(cases)+"::jsonb) WITH ORDINALITY a(x,n);")
        return self.db.value(statement)

    def test_every_combination_keeps_the_read_invariant(self):
        # Since 051 every provider has a route (online while the site and she take online payment, else direct, paid at
        # the consultation), and since 054 the direct route is ready once the code lane exists (specification 04 §7).
        cases,expected=[],[]
        for switch,booking,site_online,her_online,enabled,hours in itertools.product((True,False),repeat=6):
            document=base();document['site']['online_payment']=site_online
            document['providers'][0].update(booking=booking,payment=document['providers'][0]['payment']|{'online':her_online})
            document['services'][0]['enabled']=enabled
            profile=full_profile() if hours else full_profile()|{'hours':[]}
            cases.append({'spec':document,'switch':switch,'profiles':{'asha':profile}})
            expected.append((switch and booking and enabled and hours,'online' if site_online and her_online else 'direct'))
        for case,body,(bookable,route) in zip(cases,self.bodies(cases),expected):
            with self.subTest(switch=case['switch'],provider=case['spec']['providers'][0],service=case['spec']['services'][0]['enabled']):
                her=body['providers'][0]
                self.assertIs(her['booking'],bookable)
                self.assertIs(body['site']['booking'],case['switch'])
                if her['booking']:self.assertTrue(her['services']);self.assertIsNotNone(her['payment'])
                self.assertEqual([terms['promise'] is not None for terms in her['services']],[bookable]*len(her['services']))
                # Closed for any reason: no payment route shown and the rule reads "talk" (S13); her note only on the direct route.
                self.assertEqual(her['payment'],route if bookable else None)
                self.assertEqual(her['direct_note'],case['spec']['providers'][0]['payment']['direct_note'] if bookable and route=='direct' else None)
                self.assertEqual(her['cancellation'],{'rule':'talk','hours':None})

    def test_the_big_switch_off_closes_every_booking_at_once(self):
        self.db.sql('UPDATE appointment_system.control_product_state SET enabled=false;')
        answer=self.answer()
        self.assertIs(answer['site']['booking'],False);self.assertIs(answer['providers'][0]['booking'],False)
        self.assertEqual((answer['providers'][0]['payment'],answer['providers'][0]['cancellation']),(None,{'rule':'talk','hours':None}))
        self.assertIsNone(answer['providers'][0]['services'][0]['promise'])
        self.assertIsNone(self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');"))

    def test_without_her_conversation_hours_she_is_listed_but_not_bookable(self):
        self.fill('asha',empty_profile()|{'contact':full_profile()['contact'],'contact_hours':full_profile()['contact_hours']})
        her=self.provider()
        self.assertEqual((her['booking'],her['payment']),(False,None))
        self.assertEqual(her['contact']['whatsapp'],'+919876543210')

    def test_a_shown_provider_without_an_enabled_service_shows_her_contact_route(self):
        self.document['services'][0]['enabled']=False;self.use(self.document)
        her=self.provider()
        self.assertEqual((her['booking'],her['payment'],her['services']),(False,None,[]))
        self.assertEqual(her['contact']['map']['kind'],'area')

    def test_online_payment_off_routes_her_to_direct_payment_and_her_rule_reads_talk(self):
        # Since 054 the direct route is ready (the code lane exists), so she stays bookable, paid at the consultation,
        # her note shown (S5) and her rule read as "talk" (D-65); the promise names the route and the code switch.
        for change in ({'site':'off'},{'provider':'off'}):
            with self.subTest(change):
                document=deepcopy(self.document)
                document['providers'][0]['cancellation']={'rule':'free_until','hours':24}
                if 'site' in change:document['site']['online_payment']=False
                else:document['providers'][0]['payment']['online']=False
                self.use(document)
                her=self.provider()
                self.assertEqual((her['booking'],her['payment'],her['direct_note']),(True,'direct',document['providers'][0]['payment']['direct_note']))
                self.assertEqual(her['cancellation'],{'rule':'talk','hours':None})
                promise=self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');")
                self.assertEqual(promise,PROMISE|{'payment':'direct','phone_code':False})
                self.assertEqual(her['services'][0]['promise'],fingerprint(promise))

    def test_the_code_switch_without_the_code_sms_asks_for_no_code(self):
        """C1 (RD-91; plan J2) replaces chunk 03's C11, under which `phone_code` was the owner's switch alone: with the switch
        on while SMS is not connected and no pack is loaded, the site's `phone_code` and the direct promise's are false (the
        page uses the "are you a person" check). The whole rule is `test_sql_read_phone_code`."""
        document=deepcopy(self.document)
        document['providers'][0]['payment']['online']=False
        document['booking_verification']['sms']=True
        self.use(document)
        self.assertIs(self.answer()['site']['phone_code'],False)
        promise=self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');")
        self.assertEqual(promise,PROMISE|{'payment':'direct','phone_code':False})
        self.assertEqual(self.provider()['services'][0]['promise'],fingerprint(promise))

    def test_her_saved_rule_reads_while_she_is_paid_online_and_enters_the_promise(self):
        self.document['providers'][0]['cancellation']={'rule':'one_change','hours':48};self.use(self.document)
        her=self.provider()
        self.assertEqual(her['cancellation'],{'rule':'one_change','hours':48})
        self.fill('asha',full_profile()|{'hours':[]})
        self.assertEqual(self.provider()['cancellation'],{'rule':'talk','hours':None})
        self.fill('asha',full_profile())
        promise=PROMISE|{'cancellation':{'rule':'one_change','hours':48}}
        self.assertEqual(self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');"),promise)
        self.assertEqual(her['services'][0]['promise'],fingerprint(promise))

    def test_her_own_booking_switch_off_closes_only_her(self):
        self.document['providers'].append(provider('bina',names=names('Bina')))
        self.document['services'].append(service('bina-first','bina'))
        self.document['providers'][0]['booking']=False
        self.use(self.document);self.fill('bina',full_profile());self.bookable('bina')
        answer=self.answer()
        self.assertEqual([(item['id'],item['booking'],item['payment']) for item in answer['providers']],[('asha',False,None),('bina',True,'online')])

    def test_per_question_pricing_promises_its_own_terms(self):
        self.document['services'][0]['pricing']={'kind':'per_question','amount_paise':25000,'maximum_questions':3}
        self.use(self.document)
        promise=PROMISE|{'pricing_kind':'per_question','amount_paise':25000,'maximum_questions':3}
        self.assertEqual(self.db.value("SELECT appointment_system.booking_promise('asha','asha-first');"),promise)
        self.assertEqual(self.provider()['services'][0]['promise'],fingerprint(promise))

    def test_booking_promise_is_null_for_anything_not_on_offer(self):
        self.document['providers'].append(provider('bina',names=names('Bina'),shown=False))
        self.document['services']+=[service('bina-first','bina'),service('asha-off','asha',enabled=False)]
        self.use(self.document);self.fill('bina',full_profile())
        for provider_id,service_id in (('asha','asha-off'),('asha','bina-first'),('bina','bina-first'),('asha','unknown'),('nobody','asha-first')):
            with self.subTest(provider=provider_id,service=service_id):
                self.assertIsNone(self.db.value('SELECT appointment_system.booking_promise('+literal(provider_id)+','+literal(service_id)+');'))
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.assertIsNone(self.db.value("SELECT appointment_system.booking_promise('asha','consultation');"))


class SiteSwitchesSQL(PublicReadFixture):
    def test_birth_details_off_removes_only_the_birth_fields(self):
        self.document['services'][0]['required_preparation']=['notes','birth_place','birth_date','birth_time']
        self.document['site']['birth_details']=False;self.use(self.document)
        answer=self.answer()
        self.assertIs(answer['site']['birth_details'],False)
        self.assertEqual(answer['providers'][0]['services'][0]['preparation'],['notes'])

    def test_the_site_switches_are_read_as_saved(self):
        for key in ('online_payment','offers','enquiry','booking_for_someone_else','birth_details'):
            with self.subTest(key):
                document=deepcopy(self.document);document['site'][key]=False;self.use(document)
                # `phone_code` is the owner's code switch (054), off in base().
                self.assertEqual({name for name,value in self.answer()['site'].items() if value is False},{key,'phone_code'})

    def test_offers_off_empties_every_offer_list(self):
        self.document['site']['offers']=False;self.use(self.document)
        answer=self.answer()
        self.assertEqual((answer['offers'],answer['providers'][0]['offers']),([],[]))

    def test_the_place_is_read_only_for_in_person_meetings_and_the_revision_follows_it(self):
        online=self.answer()
        self.assertIsNone(online['site']['location'])
        self.document|={'meeting':'in_person','location':IN_PERSON,'appointment_changes':'legacy_notice'};self.use(self.document)
        in_person=self.answer()
        self.assertEqual((in_person['site']['meeting'],in_person['site']['location']),('in_person',IN_PERSON))
        self.assertNotEqual(in_person['revision'],online['revision'])
        moved=deepcopy(self.document);moved['location']=IN_PERSON|{'address':'14 Example Road, Example City'};self.use(moved)
        self.assertEqual(self.answer()['site']['location']['address'],'14 Example Road, Example City')
        self.assertNotEqual(self.answer()['revision'],in_person['revision'])

    def test_the_preparation_shown_is_the_one_shared_rule_in_both_positions(self):
        # Checkout (043) requires exactly public_read_preparation(), so the read must show exactly it.
        self.document['services'][0]['required_preparation']=['notes','birth_place','birth_date','birth_time']
        for birth,expected in ((True,['notes','birth_place','birth_date','birth_time']),(False,['notes'])):
            with self.subTest(birth_details=birth):
                document=deepcopy(self.document);document['site']['birth_details']=birth;self.use(document)
                shown=self.answer()['providers'][0]['services'][0]['preparation']
                rule=self.db.value('SELECT appointment_system.public_read_preparation('+literal(document)+'::jsonb,'+
                                   literal(document['services'][0])+'::jsonb);')
                self.assertEqual((shown,rule),(expected,expected))


class ChannelsSQL(PublicReadFixture):
    """S13: a visitor-facing kind lists a channel only while it will really be used."""

    def channels(self):
        return self.answer()['site']['channels']

    def test_without_a_ready_connector_no_channel_is_listed(self):
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,[]))

    def test_email_is_listed_for_the_visitor_kinds_once_sending_is_set_up(self):
        self.mail()
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,['email']))

    def test_the_channel_switch_the_grid_cell_and_both_allowances_each_take_it_away(self):
        self.mail()
        document=deepcopy(self.document);document['messages']['channels']['email']=False;self.use(document)
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,[]))
        document=deepcopy(self.document);document['messages']['grid']['booking_changed']['email']=False;self.use(document)
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,['email'])|{'booking_changed':[]})
        for daily,rolling in ((0,1000),(200,0)):
            with self.subTest(daily=daily,rolling=rolling):
                document=deepcopy(self.document);document['email_budget']|={'daily':daily,'rolling':rolling};self.use(document)
                self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,[]))
        self.use(self.document);self.mail(daily=0)
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,[]))
        self.mail(rolling=0)
        self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,[]))

    def reserved(self):
        """What reserve_delivery_budget answers a visitor message with nothing sent yet (all rolled back)."""
        output=self.db.sql("BEGIN;DELETE FROM appointment_system.email_reservations;DELETE FROM appointment_system.email_allowance_baselines;"
            "CREATE TEMP TABLE probe(answer text);DO $probe$ DECLARE answer text; BEGIN BEGIN "
            "answer:=coalesce(appointment_system.reserve_delivery_budget('booking_notification',gen_random_uuid()),'reserved'); "
            "EXCEPTION WHEN foreign_key_violation THEN answer:='reserved'; END; INSERT INTO probe VALUES(answer); END $probe$;"
            "SELECT 'probe:'||answer FROM probe;ROLLBACK;").stdout.splitlines()
        return [line for line in output if line.startswith('probe:')][0][len('probe:'):]

    def test_email_is_listed_exactly_when_the_sending_allowance_would_let_a_visitor_message_through(self):
        cases=[((200,1000,50,300),(20,600),False),((200,1000,19,300),(20,600),True),((200,1000,0,0),(20,600),True),
               ((200,1000,50,1000),(20,600),False),((200,1000,0,0),(0,600),False),((20,20,20,20),(100,3000),False),
               ((200,1000,50,300),(100,3000),True)]
        for (daily,rolling,codes_daily,codes_rolling),(allowed_daily,allowed_rolling),ready in cases:
            with self.subTest(budget=(daily,rolling,codes_daily,codes_rolling),allowance=(allowed_daily,allowed_rolling)):
                document=deepcopy(self.document)
                document['email_budget']={'daily':daily,'rolling':rolling,'verification_daily':codes_daily,'verification_rolling':codes_rolling}
                self.use(document);self.mail(daily=allowed_daily,rolling=allowed_rolling)
                self.assertEqual(self.channels(),dict.fromkeys(VISITOR_KINDS,['email'] if ready else []))
                self.assertEqual(self.reserved()=='reserved',ready)

    def test_whatsapp_and_sms_are_never_named_before_their_connector_exists(self):
        # `channels` only: `message_channels` names what the owner's switches turn on, connected or not (056, C5).
        self.mail()
        self.assertNotIn('whatsapp',json.dumps(self.channels()));self.assertNotIn('sms',json.dumps(self.channels()))
        self.assertEqual(self.answer()['site']['message_channels'],dict.fromkeys(VISITOR_KINDS,['whatsapp','sms','email']))


class LeaveOutSQL(PublicReadFixture):
    """S14, line by line. Every check reads the whole answer as text, so nothing can hide in it."""

    def setUp(self):
        super().setUp()
        document=self.document
        document['providers']+=[provider('bina',status='draft',shown=False,names=names('Binamark')),
                                provider('chitra',status='archived',shown=False,names=names('Chitramark')),
                                provider('devi',shown=False,names=names('Devimark'))]
        document['services']+=[service('bina-service','bina',names=names('Binaservice')),
                               service('chitra-service','chitra',names=names('Chitraservice')),
                               service('devi-service','devi',names=names('Deviservice')),
                               service('asha-off','asha',enabled=False,names=names('Offservice'))]
        document['offers']=[offer('intro-course',teachers=('asha','devi')),
                            offer('off-course',enabled=False,names=names('Offcourse')),
                            offer('devi-course',teachers=('devi',),names=names('Devicourse')),
                            offer('quiet-course',names=names('Quietcourse'))|{'teachers':[{'provider_id':'asha','enabled':False}]}]
        self.use(document)
        for number,identifier in enumerate(('bina','chitra','devi'),1):
            profile=full_profile();profile['contact']={'whatsapp':{'shown':True,'value':'+91980000000'+str(number)},
                'phone':{'shown':True,'value':'+91970000000'+str(number)},'email':{'shown':True,'value':identifier+'@hidden.example.test'},
                'map':{'shown':True,'kind':'pin','label':identifier.title()+' lane','url':'https://maps.example.test/'+identifier}}
            self.fill(identifier,profile|{'contact_hours':[{'weekday':number,'start':'0'+str(number)+':30','end':'1'+str(number)+':45'}]})

    def test_draft_archived_and_hidden_providers_and_everything_about_them(self):
        text=self.text()
        for mark in ('bina','Binamark','Binaservice','chitra','Chitramark','Chitraservice','devi','Devimark','Deviservice',
                     'hidden.example.test','+9198000000','+9197000000','lane','01:30','02:30','03:30','11:45','12:45','13:45'):
            self.assertNotIn(mark,text)
        self.assertEqual([item['id'] for item in self.answer()['providers']],['asha'])

    def test_switched_off_services(self):
        text=self.text()
        self.assertNotIn('asha-off',text);self.assertNotIn('Offservice',text)

    def test_offers_that_are_off_or_have_no_listed_teacher(self):
        answer=self.answer();text=json.dumps(answer,ensure_ascii=False)
        for mark in ('off-course','Offcourse','devi-course','Devicourse','quiet-course','Quietcourse'):self.assertNotIn(mark,text)
        self.assertEqual([item['id'] for item in answer['offers']],['intro-course'])

    def test_hidden_teachers(self):
        self.assertEqual(self.answer()['offers'][0]['teachers'],['asha'])

    def test_contact_lines_that_are_not_shown_are_null_never_the_value(self):
        profile=full_profile();profile['contact']['map']|={'shown':False,'label':'Hidden lane','url':'https://maps.example.test/hidden'}
        self.fill('asha',profile)
        answer=self.answer();text=json.dumps(answer,ensure_ascii=False)
        self.assertEqual(answer['providers'][0]['contact'],{'whatsapp':'+919876543210','phone':None,'phone_2':None,'email':None,'map':None})
        for value in ('+919876543211','asha@example.test','Hidden lane','https://maps.example.test/hidden'):self.assertNotIn(value,text)

    def test_her_upi_id_and_every_payment_detail(self):
        # Her note is public only while she is paid directly (S5; specification 04 §5 `payment.direct_note`); her payment
        # switches never are.
        for online in (True,False):
            with self.subTest(online=online):
                document=deepcopy(self.document);document['providers'][0]['payment']['online']=online;self.use(document)
                text=self.text()
                self.assertNotIn('"online":',text)
                if online:
                    for value in ('बातचीत से पहले','Before the conversation'):self.assertNotIn(value,text)
                self.assertEqual(self.provider()['direct_note'],None if online else document['providers'][0]['payment']['direct_note'])

    def test_self_service(self):
        text=self.text()
        for key in ('self_service','hours_and_leave','contact_lines','see_enquiries'):self.assertNotIn(key,text)

    def test_budgets_verification_and_buffers(self):
        text=self.text()
        for key in ('email_budget','verification','buffer','required_contacts','slot_step_minutes','appointment_changes'):
            self.assertNotIn(key,text)
        self.assertEqual(set(self.answer()['site']),SITE_KEYS)

    def test_the_change_record(self):
        self.document['providers'][3]['status']='archived'
        self.save(self.document,reason='Owner archived Devi today')
        self.save_profile(full_profile(),reason='Owner fixed Asha hours')
        text=self.text()
        for value in ('Owner archived','Owner fixed','reason','actor','company.owner'):self.assertNotIn(value,text)

    def test_any_installation_id(self):
        text=self.text()
        for value in (self.declared['installation_id'],self.declared['project_id'],self.declared['origin'],self.declared['label']):
            self.assertNotIn(value,text)

    def test_private_calendars_owners_and_accounts(self):
        self.mail()
        text=self.text()
        owners=self.declared['owners'];sender=self.declared['sender']
        for value in (owners['client_email'],owners['agency_email'],sender['email'],'synthetic-team','k2',
                      self.declared['worker']['origin'],'localhost','abs_company',READER):
            self.assertNotIn(value,text)

    def test_her_free_times_grace_and_extra_starts(self):
        # Free times come from the live availability call, never from the read. Her consultation hours themselves are
        # read since session 3.1 (P2's end, S13 `hours`), without grace or extra starts.
        text=self.text()
        for value in ('11:15','start_grace_minutes','extra_starts'):self.assertNotIn(value,text)
        self.assertEqual(self.provider()['hours'],[{'weekday':0,'start':'10:00','end':'12:00'}])


class ReaderLoginSQL(PublicReadFixture):
    """S19: one function for one login, and that function only for it."""

    def test_the_login_can_run_the_read_and_nothing_else(self):
        self.assertEqual(self.answer()['contract'],1)
        # And the next openings (048, S13a), the read's one sibling.
        self.assertEqual(self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace "
                                       "AND has_function_privilege("+literal(READER)+",p.oid,'EXECUTE');"),['public_openings','public_read'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_class c WHERE c.relnamespace='appointment_system'::regnamespace AND c.relkind IN ('r','p','v','m','S') "
                                        "AND (has_table_privilege("+literal(READER)+",c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')"
                                        " OR (c.relkind='S' AND has_sequence_privilege("+literal(READER)+",c.oid,'USAGE,SELECT,UPDATE')));"),'0')
        for statement in ('SELECT * FROM appointment_system.public_read_state;','SELECT appointment_system.public_read_document();',
                          "SELECT appointment_system.booking_promise('asha','asha-first');",'SELECT appointment_system.refresh_public_read();',
                          "SELECT appointment_system.validate_caller("+literal(self.declared['installation_id'])+",'test','public_read',1);",
                          'SELECT appointment_system.public_policy();','CREATE TABLE appointment_system.intrusion(id integer);'):
            with self.subTest(statement):self.refused('42501','permission denied',statement,role=READER)

    def test_its_only_membership_holds_only_that_grant(self):
        self.assertEqual(self.db.value("SELECT jsonb_agg(r.rolname) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid "
                                       "JOIN pg_roles l ON l.oid=m.member WHERE l.rolname="+literal(READER)+";"),['appointment_system_public_read_access'])
        self.assertEqual(self.db.scalar("SELECT rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles "
                                        "WHERE rolname='appointment_system_public_read_access';"),'f')
        grants=self.db.value("SELECT jsonb_agg(p.proname ORDER BY p.proname) FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a "
                             "WHERE a.grantee='appointment_system_public_read_access'::regrole;")
        self.assertEqual(grants,['public_openings','public_read'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a "
                                        "WHERE a.grantee='appointment_system_public_read_access'::regrole;"),'0')
        self.assertEqual(self.db.value("SELECT jsonb_agg(a.privilege_type) FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) a "
                                       "WHERE n.nspname='appointment_system' AND a.grantee='appointment_system_public_read_access'::regrole;"),['USAGE'])

    def test_no_other_role_can_run_the_read(self):
        for purpose,role in (('web','appointment_system_web'),('staff','abs_staff'),('worker','abs_worker'),('backup','abs_backup'),
                             ('maintenance','abs_maintenance'),('journal','abs_journal'),('company','abs_company')):
            self.db.scalar("SELECT appointment_system.provision_login("+literal(role)+","+literal(purpose)+");")
            with self.subTest(role):self.refused('42501','permission denied for function public_read','SELECT appointment_system.public_read();',role=role)

    def test_a_disabled_or_widened_login_is_refused(self):
        self.db.sql("UPDATE appointment_system.caller_logins SET enabled=false WHERE login_role="+literal(READER)+";")
        self.refused('42501','registered caller required','SELECT appointment_system.public_read();',role=READER)
        self.db.sql("UPDATE appointment_system.caller_logins SET enabled=true WHERE login_role="+literal(READER)+";")
        self.db.sql('GRANT appointment_system_web_access TO '+READER+';')
        try:self.refused('42501','registered caller required','SELECT appointment_system.public_read();',role=READER)
        finally:self.db.sql('REVOKE appointment_system_web_access FROM '+READER+';')
        self.assertEqual(self.answer()['contract'],1)

    def test_a_login_not_declared_by_the_installation_cannot_register(self):
        self.refused('23514','declared login required',"SELECT appointment_system.provision_login('abs_company','public_read');",role='postgres')
        self.refused('23514','invalid login purpose',"SELECT appointment_system.provision_login("+literal(READER)+",'reader');",role='postgres')

    def test_a_saved_document_before_format_3_fails_closed(self):
        self.forget_to_version_1()  # chunk 03 (lane VR): a version 1 document, as `forget_format_3` left before
        self.refused('P0422',UNSUPPORTED,'SELECT appointment_system.public_read();',role=READER)
        self.assertIsNone(self.db.value('SELECT appointment_system.public_read_document();'))

    def test_every_function_of_this_change_is_closed_to_public(self):
        source=(Path(__file__).parents[1]/'engine/appointment_system/migrations/042_public_read.sql').read_text()
        created=sorted({line.split('appointment_system.')[1].split('(')[0] for line in source.splitlines() if line.startswith('CREATE FUNCTION')})
        replaced=sorted({line.split('appointment_system.')[1].split('(')[0] for line in source.splitlines() if line.startswith('CREATE OR REPLACE FUNCTION')})
        # 13 since 042 was written, plus public_read_teacher_listed (chunk 03 part B, B1a) and public_read_provider_ready
        # (P2 chunk 04 part B, D10; specification 04 §7).
        self.assertEqual(len(created),15)
        self.assertIn('public_read_teacher_listed',created);self.assertIn('public_read_provider_ready',created)
        self.assertEqual(replaced,['configure_mail_connection','configure_resource_calendars','control_command','control_finish_publication',
                                   'control_restore_barrier','provision_login','restore_finish_publication'])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
                                        "WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname IN ("+','.join(literal(name) for name in created+replaced)+
                                        ") AND a.grantee=0;"),'0')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM pg_proc p WHERE p.pronamespace='appointment_system'::regnamespace AND p.proname='public_read' "
                                        "AND p.prosecdef AND p.provolatile='v' AND 'search_path=pg_catalog, appointment_system, pg_temp'=ANY(p.proconfig);"),'1')
