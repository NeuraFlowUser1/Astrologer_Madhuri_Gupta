"""Format 3 on a real database: settings, her rows and bookings, all invented."""
from copy import deepcopy
from datetime import date,datetime,time
from threading import Thread
from uuid import uuid4
from zoneinfo import ZoneInfo
from appointment_system.google_oauth import RESOURCE_SCOPES
from appointment_system.serialization import fingerprint
from tools.checks.sql_target import literal
from .fixtures import business
from .format_3_twin import business_3
from .settings_v3_cases import base
from .test_sql_company import CompanyFixture

UNSUPPORTED='settings version not supported here'
HOURS=[{'weekday':0,'start':'10:00','end':'12:00','start_grace_minutes':10,'extra_starts':['11:15']}]
CONTACT_HOURS=[{'weekday':0,'start':'09:00','end':'17:00'}]
EPOCH='(SELECT activation_epoch FROM appointment_system.control_product_state)'
WEB='appointment_system_web'
# Her own Razorpay account (049, session 3.2: each provider is paid into her own account; the installation's one
# account, decision D2, is version 1 and 2 only). A test installation accepts `test` mode only (049 A5, C3).
ACCOUNT={'merchant_id':'SyntheticMerchant','mode':'test','credential_version':'fixture'}
# Her conversation hours on every day of the week, so any test day can be booked: with 30-minute
# steps, 10 minutes of grace and one extra start, a 45-minute service starts at these local times. Since session
# 3.1 (C1; provider_windows, 043) she stops at the window's end, so a start is offered only while it ends by
# 12:10 (end + grace): 11:30 and 12:00 are no longer offered.
WEEK=[{'weekday':day,'start':'10:00','end':'12:00','start_grace_minutes':10,'extra_starts':['11:15']} for day in range(7)]
LOCAL_STARTS=['10:00','10:30','11:00','11:15']
ABSENT=object()
GOOGLE_CLIENT='123456789-syntheticclient.apps.googleusercontent.com'


def hidden_contact():
    return {'whatsapp':{'shown':False,'value':None},'phone':{'shown':False,'value':None},
            'email':{'shown':False,'value':None},'map':{'shown':False,'kind':None,'label':None,'url':None}}


def empty_profile():
    return {'hours':[],'contact_hours':[],'contact':hidden_contact(),'answering_phone':False}


def full_profile():
    """Every part filled, so each test removes just the thing it is about."""
    return {'hours':deepcopy(HOURS),'contact_hours':deepcopy(CONTACT_HOURS),'answering_phone':True,
            'contact':{'whatsapp':{'shown':True,'value':'+919876543210'},'phone':{'shown':False,'value':'+919876543211'},
                       'email':{'shown':False,'value':'asha@example.test'},
                       'map':{'shown':True,'kind':'area','label':'Example area','url':'https://maps.example.test/area'}}}


def booking_profile():
    """A complete row with hours on every weekday (WEEK)."""
    return full_profile()|{'hours':deepcopy(WEEK)}


class SettingsV3Fixture(CompanyFixture):
    """Starts each test on a saved format 3 document with one complete provider."""

    def setUp(self):
        super().setUp()
        # Whatever an earlier module left (her rows, her accounts, contexts, calendars) goes first, so set-up is
        # order-independent.
        self.forget_format_3();self.forget_meet_calendars()
        self.addCleanup(self.forget_meet_calendars);self.addCleanup(self.forget_format_3)
        self.accounts={}
        self.document=base()
        self.use(self.document)
        self.fill('asha',full_profile())

    def forget_format_3(self):
        """Her rows (and with them her accounts), contexts with their bookings and claims, every closure (a claim
        with no booking, which no truncate reaches) with its closure actions, and 063's refund items, so no later module
        meets them (with 063 a live closure left behind closes the time a later test's booking leaves); then the standard
        document, the format 3 twin of `fixtures.business()` (chunk 03, lane VR: versions 1 and 2 leave the engine)."""
        older=business_3()
        self.db.sql('TRUNCATE appointment_system.provider_profiles CASCADE;TRUNCATE appointment_system.checkout_contexts CASCADE;'
                    'TRUNCATE appointment_system.resource_closure_actions,appointment_system.booking_refund_items;'
                    'DELETE FROM appointment_system.slot_claims WHERE booking_id IS NULL;'
                    'INSERT INTO appointment_system.booking_policies(version,specification) VALUES('+literal(fingerprint(older))+','+
                    literal(older)+'::jsonb) ON CONFLICT DO NOTHING;UPDATE appointment_system.intake_settings SET policy_version='+
                    literal(fingerprint(older))+' WHERE singleton;')

    def forget_to_version_1(self):
        """`forget_format_3`, then the version 1 document `fixtures.business()` saved, as `forget_format_3` left it
        before chunk 03: for the checks of what a version 1 document answers, which leave with V's 073 (lane VR)."""
        SettingsV3Fixture.forget_format_3(self);SettingsV3Fixture.use(self,business(),rows=False)  # its canonical form (VP-2: no parse)

    def use(self,document,*,rows=True):
        """Arranges saved state directly; the save itself has its own tests."""
        version=fingerprint(document)
        self.db.sql('INSERT INTO appointment_system.booking_policies(version,specification) VALUES('+literal(version)+','+
                    literal(document)+'::jsonb) ON CONFLICT DO NOTHING;UPDATE appointment_system.intake_settings SET policy_version='+
                    literal(version)+' WHERE singleton;')
        if rows:
            self.db.sql('INSERT INTO appointment_system.provider_profiles(provider_id,updated_by) SELECT item->>\'id\',\'test\' FROM '
                        'jsonb_array_elements('+literal(document['providers'])+'::jsonb) item ON CONFLICT DO NOTHING;')

    def fill(self,provider,profile):
        self.db.sql('UPDATE appointment_system.provider_profiles SET hours='+literal(profile['hours'])+'::jsonb,contact_hours='+
                    literal(profile['contact_hours'])+'::jsonb,contact='+literal(profile['contact'])+'::jsonb,answering_phone='+
                    literal(profile['answering_phone'])+' WHERE provider_id='+literal(provider)+';')

    def connect_account(self,provider,merchant='SyntheticMerchant'):
        """Her account connected and active, as the team's connect leaves it (049 A5); one merchant per provider."""
        answer=self.db.value('SELECT appointment_system.configure_provider_payment_account('+literal(provider)+','+
                             literal(merchant)+','+literal(ACCOUNT['mode'])+','+literal(ACCOUNT['credential_version'])+');')
        self.assertIn(answer['code'],('active','rechecked'),answer)
        self.accounts[provider]=ACCOUNT|{'merchant_id':merchant}

    def calendar(self,provider):
        """Her Google calendar connected, as her finished consent leaves it (a `doctor-<id>` grant for `calendar_<id>`);
        arranged directly, the consent itself has its own tests (test_sql_meet_v3)."""
        grant=str(uuid4());address=provider+'@example.test'
        self.db.sql('INSERT INTO appointment_system.google_resource_grants(id,owner_role,owner_email,subject,client_id,resources,scopes,'
                    'encrypted_grant,grant_format) VALUES('+literal(grant)+','+literal('doctor-'+provider)+','+literal(address)+','+
                    literal('synthetic-'+provider)+','+literal(GOOGLE_CLIENT)+',ARRAY['+literal('calendar_'+provider)+'],'+
                    literal(sorted(RESOURCE_SCOPES['calendar']))+'::jsonb,'+literal('synthetic-encrypted'*20)+",'v2');"
                    'INSERT INTO appointment_system.google_resources(resource,owner_email,active_client,retained_clients,grant_id) VALUES('+
                    literal('calendar_'+provider)+','+literal(address)+','+literal(GOOGLE_CLIENT)+',ARRAY['+literal(GOOGLE_CLIENT)+'],'+
                    literal(grant)+') ON CONFLICT(resource) DO UPDATE SET grant_id=excluded.grant_id;'
                    'SELECT appointment_system.refresh_public_read();')

    def forget_meet_calendars(self):
        """Every provider's calendar and grant (what `calendar` and her consent add), nothing of the practice's own.
        Connect links first (063): a plug module that issued one for her calendar would otherwise block the delete."""
        self.db.sql("DELETE FROM appointment_system.google_resource_connect_links WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resource_owner_links WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resource_attempts WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resources WHERE resource ~ '^calendar_';"
                    "DELETE FROM appointment_system.google_resource_grants WHERE owner_role ~ '^doctor-';")

    def bookable(self,provider,merchant=None):
        """Her readiness (054 public_read_provider_ready): her own account and, under Google Meet, her calendar."""
        self.connect_account(provider,merchant or 'SyntheticMerchant'+(provider.capitalize() if provider!='asha' else ''))
        self.calendar(provider)

    def settings(self):
        return self.db.value('SELECT appointment_system.company_business_settings('+literal(self.token)+');',role='abs_company')

    def save_statement(self,document,*,operation=None,revision=None,reason=None):
        revision=self.settings()['revision'] if revision is None else revision
        return ('SELECT appointment_system.company_save_settings('+literal(self.token)+','+literal(self.csrf)+','+
                literal(str(operation or uuid4()))+','+str(revision)+','+literal(document)+'::jsonb,'+literal(reason)+');')

    def save(self,document,**changes):
        return self.db.value(self.save_statement(document,**changes),role='abs_company')

    def profile_revision(self,provider='asha'):
        return int(self.db.scalar('SELECT revision FROM appointment_system.provider_profiles WHERE provider_id='+literal(provider)+';'))

    def profile_statement(self,profile,*,provider='asha',operation=None,revision=None,reason=None):
        revision=self.profile_revision(provider) if revision is None else revision
        return ('SELECT appointment_system.save_provider_profile('+literal(self.token)+','+literal(self.csrf)+','+
                literal(str(operation or uuid4()))+','+literal(provider)+','+str(revision)+','+literal(profile)+'::jsonb,'+literal(reason)+');')

    def save_profile(self,profile,**changes):
        return self.db.value(self.profile_statement(profile,**changes),role='abs_company')

    def refused(self,code,message,statement,*,role='abs_company'):
        """SQLSTATE and message, read from psql's verbose error."""
        result=self.db.sql('\\set VERBOSITY verbose\n'+statement,role=role,check=False)
        self.assertNotEqual(result.returncode,0,statement[:200])
        self.assertIn(code+': '+message,result.stderr)
        return result

    def held(self,statement,*,role='abs_company',seconds=3):
        """Runs a statement, then keeps its transaction and locks open a while."""
        sleep='SELECT pg_sleep('+str(seconds)+');'
        thread=Thread(target=lambda:self.db.sql('BEGIN;'+statement+sleep+'COMMIT;',role=role,check=False))
        self.addCleanup(thread.join);thread.start()
        started=any(self.db.scalar('SELECT count(*) FROM pg_stat_activity WHERE query='+literal(sleep)+" AND state='active';")=='1' for _ in range(100))
        self.assertTrue(started,'The held transaction never started.')
        return thread

    def stale_session(self):
        self.db.sql("UPDATE appointment_system.control_company_sessions SET created_at=clock_timestamp()-interval '11 minutes',fresh_until=clock_timestamp()-interval '1 second';")

    def place_context(self):
        context=str(uuid4())
        self.db.sql("INSERT INTO appointment_system.checkout_contexts(id,credential_digest,expires_at,activation_epoch) VALUES("+
                    literal(context)+","+literal(uuid4().hex*2)+",clock_timestamp()+interval '1 day',"+EPOCH+");")
        return context

    def place_booking(self,provider,*,service='asha-first',state='confirmed',starts="interval '2 days'",hold="interval '10 minutes'"):
        """A booking as P2 will write it: `resource_id` is the provider."""
        context,request,booking=SettingsV3Fixture.place_context(self),str(uuid4()),str(uuid4())
        epoch=EPOCH
        self.db.sql("INSERT INTO appointment_system.checkout_admissions(request_id,context_id,receipt_digest,request_fingerprint,outcome,activation_epoch) VALUES("+
                    literal(request)+","+literal(context)+",'"+'b'*64+"','"+'c'*64+"','committed',"+epoch+");"
                    "INSERT INTO appointment_system.bookings(id,request_id,context_id,state,service_id,policy_version,service_snapshot,amount_paise,"
                    "currency,starts_at,ends_at,practice_timezone,full_name,phone,hold_expires_at,receipt_expires_at,created_at,activation_epoch,resource_id) VALUES("+
                    literal(booking)+","+literal(request)+","+literal(context)+","+literal(state)+","+literal(service)+
                    ",(SELECT policy_version FROM appointment_system.intake_settings),"+literal({'resource_id':provider})+
                    "::jsonb,60000,'INR',clock_timestamp()+"+starts+",clock_timestamp()+"+starts+"+interval '45 minutes','Asia/Kolkata','Synthetic Visitor','+919876543212',"
                    "clock_timestamp()+"+hold+",clock_timestamp()+"+starts+"+interval '2 days',clock_timestamp()-interval '30 days',"+epoch+","+literal(provider)+");")
        return booking


class BookingV3Fixture(SettingsV3Fixture):
    """A saved format 3 document whose one provider can be booked every day (P2, plan chunk 02 §6).

    Payment goes to her own account (049, 050): connected for her as the team would, and listed in the host's ready
    list the checkout receives (`ready`). The document's meeting is Google Meet, so she is bookable only with her own
    calendar connected (047, 054 public_read_provider_ready): `calendar` arranges that directly. Each draft gets its
    own context, because a context admits only six requests an hour.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.db.scalar("SELECT appointment_system.provision_login('appointment_system_web','web');")

    def setUp(self):
        super().setUp()
        self.db.sql('TRUNCATE appointment_system.checkout_contexts CASCADE;')
        self.connect_account('asha')
        self.calendar('asha')
        self.fill('asha',booking_profile())
        self.day=self.local_day(2)

    def ready(self):
        """The host's ready list (050's `p_expected`): every connected provider's record."""
        return [{'provider_id':provider}|account for provider,account in sorted(self.accounts.items())]

    def local_day(self,days,zone='Asia/Kolkata'):
        return date.fromisoformat(self.db.scalar("SELECT ((clock_timestamp() AT TIME ZONE "+literal(zone)+")::date+"+str(days)+")::text;"))

    def at(self,local,day=None,zone='Asia/Kolkata'):
        """The instant of a local time on the test day, as the booking page sends it."""
        return datetime.combine(day or self.day,time.fromisoformat(local),ZoneInfo(zone)).isoformat()

    def promise(self,provider='asha',service='asha-first'):
        return self.db.scalar('SELECT appointment_system.settings_digest(appointment_system.booking_promise('+literal(provider)+','+literal(service)+'));') or None

    def promised(self,provider='asha',service='asha-first'):
        return self.db.value('SELECT appointment_system.booking_promise('+literal(provider)+','+literal(service)+');')

    def available(self,service='asha-first',day=None,questions=1):
        return self.db.value('SELECT appointment_system.available_times('+literal(service)+','+literal(str(day or self.day))+'::date,'+
                             literal(questions)+');',role=WEB)

    def local_starts(self,answer,zone='Asia/Kolkata'):
        return [datetime.fromisoformat(slot['starts_at']).astimezone(ZoneInfo(zone)).strftime('%H:%M') for slot in answer['slots']]

    def context(self):
        context=str(uuid4())
        self.db.sql('SELECT appointment_system.api_create_context('+literal(context)+','+literal(uuid4().hex*2)+');',role=WEB)
        return context

    def draft(self,*,start=None,context=None,**changes):
        """A request as the format 3 page sends it; ABSENT leaves a field out."""
        request=str(uuid4())
        payload={'request_id':request,'full_name':'Synthetic Visitor','phone':'+919876543212','service_id':'asha-first',
                 'starts_at':start or self.at('10:00'),'questions':1,'birth_date':'1990-04-12','birth_time':'06:30',
                 'birth_place':'Synthetic town','notes':'','normalization_version':3,'promise':self.promise(),'booking_for':'self',
                 'language':'hi'}
        payload={key:value for key,value in (payload|changes).items() if value is not ABSENT}
        try:digest=fingerprint(payload)
        except Exception:
            # Python refuses a fraction outright; the database's own digest lets SQL judge one.
            digest=self.db.scalar('SELECT appointment_system.settings_digest('+literal(payload)+'::jsonb);')
        return {'context':context or self.context(),'request':request,'receipt':uuid4().hex*2,'payload':payload,'hash':digest}

    def admit(self,draft):
        return self.db.scalar('SELECT appointment_system.admit_checkout('+','.join(literal(draft[key])
                              for key in ('context','request','receipt','hash'))+');',role=WEB)

    def reserve_statement(self,draft,*,account=True):
        return ('SELECT appointment_system.reserve_configured_checkout('+','.join(literal(draft[key]) for key in ('context','request','receipt','hash'))+
                ','+literal(draft['payload'])+'::jsonb,'+(literal(self.ready())+'::jsonb' if account else 'NULL')+');')

    def reserve(self,draft,*,account=True,admitted=False):
        if not admitted:self.assertEqual(self.admit(draft),'pending')
        return self.db.value(self.reserve_statement(draft,account=account),role=WEB)

    def outcome(self,draft):
        return self.db.scalar('SELECT outcome FROM appointment_system.checkout_admissions WHERE request_id='+literal(draft['request'])+';')

    def booking(self,booking_id):
        return self.db.value('SELECT to_jsonb(b) FROM appointment_system.bookings b WHERE id='+literal(booking_id)+';')

    def bookings(self):
        return int(self.db.scalar('SELECT count(*) FROM appointment_system.bookings;'))

    def confirmed(self,*,start=None,**changes):
        """A confirmed format 3 booking (plan chunk 03 §6): held through this fixture's checkout, so its
        snapshot is real (facts_version 2, settings_version 3, booking_for), then confirmed as postgres,
        as a captured payment would. Staff moves and cancels need a confirmed booking; no job is queued."""
        draft=self.draft(start=start,**changes)
        answer=self.reserve(draft)
        self.assertEqual(answer['code'],'reserved',answer)
        booking=answer['booking_id']
        self.db.sql("UPDATE appointment_system.bookings SET state='confirmed' WHERE id="+literal(booking)+" AND state='held';")
        claim=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(booking)+' AND released_at IS NULL;')
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id='+literal(booking)+';'),'confirmed')
        return {'booking':booking,'claim':claim,'draft':draft}

    def paid(self,*,order='order_synthetic',payment='pay_synthetic',**changes):
        """A format 3 booking confirmed by the real payment path: the order, then a captured payment,
        so the confirmation queues its jobs as it does for a visitor (plan chunk 04 §6). A second paid
        booking in one test needs its own order and payment ids."""
        draft=self.draft(**changes);answer=self.reserve(draft);self.assertEqual(answer['code'],'reserved')
        booking=answer['booking_id'];pair=literal(draft['context'])+','+literal(booking)
        self.assertEqual(self.db.scalar('SELECT appointment_system.start_order_creation('+pair+');',role=WEB),'t')
        self.assertEqual(self.db.scalar('SELECT appointment_system.record_order_creation('+pair+",'SyntheticMerchant','test','fixture',"+literal(order)+");",role=WEB),'ready')
        self.assertEqual(self.db.scalar('SELECT appointment_system.observe_payment('+pair+",'SyntheticMerchant','test','fixture',"+literal(payment)+','+
                                        literal(order)+",'"+'a'*64+"','captured',60000,'INR',0,true);",role=WEB),'confirmed')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.accepted_payments WHERE booking_id='+literal(booking)+';'),'1')
        claim=self.db.scalar('SELECT id::text FROM appointment_system.slot_claims WHERE booking_id='+literal(booking)+' AND released_at IS NULL;')
        return {'booking':booking,'claim':claim,'draft':draft}

    def refused_booking(self,draft,code,**options):
        """A refusal: its own code, the admission rejected and nothing booked."""
        before=self.bookings()
        answer=self.reserve(draft,**options)
        self.assertEqual(answer,{'code':code})
        self.assertEqual(self.outcome(draft),'rejected')
        self.assertEqual(self.bookings(),before)
        return answer

    def holding(self,statement,*,role='postgres',seconds=3):
        """As held(), but keeps the held transaction's own result, so a test can prove it committed."""
        outcome={}
        sleep='SELECT pg_sleep('+str(seconds)+');'
        def run():outcome['result']=self.db.sql('BEGIN;'+statement+sleep+'COMMIT;',role=role,check=False)
        thread=Thread(target=run);self.addCleanup(thread.join);thread.start()
        started=any(self.db.scalar('SELECT count(*) FROM pg_stat_activity WHERE query='+literal(sleep)+" AND state='active';")=='1' for _ in range(100))
        self.assertTrue(started,'The held transaction never started.')
        return thread,outcome

    def committed(self,thread,outcome):
        thread.join()
        self.assertEqual(outcome['result'].returncode,0,outcome['result'].stderr[:600])
        return outcome['result'].stdout
