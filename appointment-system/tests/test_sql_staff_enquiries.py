"""The engine's enquiry review on a real staff SQL login while the booking product is OFF.

The enquiry studio's pages, its Google sign-in, its HTTP routes and its staff login's reach are gone (2.0, chunk 01;
security review L3). The review functions stay in the engine for the room: chunk 02's `enquiries.*` will call them in
owner scope through the company login, which 064 does not grant them yet. These tests reach them that way already, with
a master lease's session, the support marker and a test-only grant removed after each test.
"""
from uuid import uuid4
from fastapi.testclient import TestClient
from appointment_system.application import create_application
from appointment_system.configuration import installation
from tools.checks.sql_target import literal
from . import test_sql_enquiry_flow as enquiry_tests
from .test_application import Reader,environment
from appointment_system.secret_configuration import booking_settings
from .sql_store import IsolatedStore
from .plug_fixtures import lease

CLIENT='123456789-syntheticclient.apps.googleusercontent.com'
# 068 grants studio_inbox_review to the company login (inquiries.answered), so it is not granted, nor revoked, here.
GRANTED=','.join('appointment_system.'+name for name in ('studio_inbox_list(text,text,text,text,text)',
    'studio_inbox_detail(text,text,text,text)'))


class StaffEnquiriesSQL(enquiry_tests.EnquiryFlowSQL):
    def setUp(self):
        super().setUp()
        self.db.sql("TRUNCATE appointment_system.studio_identities,appointment_system.google_attempts,appointment_system.staff_reviews CASCADE;UPDATE appointment_system.control_product_state SET enabled=false,requested_enabled=false;")
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        self.db.scalar("SELECT appointment_system.provision_login('abs_company','company');")
        self.db.sql('TRUNCATE appointment_system.control_company_sessions;TRUNCATE appointment_system.plug_leases;'
                    'UPDATE appointment_system.plug_state SET shut=false,shut_at=NULL,shut_by=NULL,shut_reason=NULL,restored_at=NULL;')
        # Test-only: part B reads inquiries through 068's plug_inquiries, so the inbox's list and detail stay out of the
        # company login's reach (064); this module proves their rules through it.
        self.db.sql('GRANT EXECUTE ON FUNCTION '+GRANTED+' TO appointment_system_company_access;')
        self.addCleanup(self.db.sql,'REVOKE EXECUTE ON FUNCTION '+GRANTED+' FROM appointment_system_company_access;')
        self.staff=IsolatedStore(self.db,'abs_company')
        self.reader=Reader(False);self.settings=booking_settings(environment())
        app=create_application(self.public,self.settings,verified_client_address=lambda request:'127.0.0.1',projection_reader=self.reader,
            contact_secrets=self.keys,contact_delivery_ready=True,worker_store=self.worker)
        self.client=TestClient(app,base_url=installation()['origin']);self.reader.enabled=False

    def sign_in(self):
        """The owner scope's session: a master lease (contract §9.1), as the plug opens it."""
        self.session,_,client,self.place=lease(self.db,role='master');self.assertEqual(client,CLIENT)

    def inbox(self,name,*arguments):
        # Chunk 03 (build map rows T3-1 and V-7): the Store's list and detail methods left (no program calls them; 064
        # took the functions from every login); this module proves their rules through the same statements.
        if name in ('list','detail'):
            return self.staff._call('SELECT appointment_system.studio_inbox_'+name+'('+','.join(['%s']*(3+len(arguments)))+')',
                                    (self.session,CLIENT,self.place,*arguments))
        return getattr(self.staff,'studio_inbox_'+name)(self.session,CLIENT,self.place,*arguments)

    def test_staff_can_list_open_and_review_a_verified_enquiry_while_off(self):
        self.start();code,_=self.code();self.assertEqual(self.verify(code).status_code,200)
        self.sign_in()
        page=self.inbox('list','enquiries',None);self.assertEqual(page['code'],'ok');self.assertEqual(len(page['items']),1)
        key=page['items'][0]['item_key'];detail=self.inbox('detail',key)
        self.assertEqual(detail['code'],'ok');self.assertEqual(detail['item']['enquiry']['message'],self.body['message'])
        operation=uuid4()
        for _ in range(2):
            result=self.inbox('review',operation,key,0,'Called the customer and replied.');self.assertEqual(result['code'],'review_saved')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.staff_reviews;'),'1')
        # The studio's pending-result read was its old staff login's only (gone since 064, review L3): the saved row instead.
        saved=self.db.value('SELECT jsonb_build_object(\'operation_id\',operation_id,\'revision\',revision) FROM appointment_system.staff_reviews;')
        self.assertEqual(saved,{'revision':1,'operation_id':str(operation)})

    def failed_delivery_setup(self):
        self.start();code,_=self.code();self.assertEqual(self.verify(code).status_code,200)
        self.db.sql("UPDATE appointment_system.enquiry_delivery_jobs SET state='needs_review',last_error_code='synthetic_failure' WHERE kind<>'verification';")
        self.sign_in()
        return self.db.value("SELECT jsonb_agg('enquiry-delivery:'||id ORDER BY ('enquiry-delivery:'||id)) FROM appointment_system.enquiry_delivery_jobs WHERE kind<>'verification';")

    def test_off_enquiry_issue_view_returns_all_four_failed_delivery_obligations(self):
        expected=self.failed_delivery_setup()
        result=self.inbox('list','enquiry-issues',None)
        self.assertEqual(result['code'],'ok')
        self.assertEqual(result['view'],'enquiry-issues')
        self.assertEqual([row['item_key'] for row in result['items']],expected)
        self.assertEqual(sorted(row['category'] for row in result['items']),
            ['agency_records','client_records','enquiry_email','enquiry_email'])
        self.assertIsNone(result['next_cursor'])
        self.assertEqual(self.client.get('/api/booking-policy').status_code,404)

    def test_enquiry_issue_cursor_keeps_only_remaining_enquiry_delivery_items(self):
        expected=self.failed_delivery_setup()
        result=self.inbox('list','enquiry-issues',expected[1])
        self.assertEqual(result['code'],'ok')
        self.assertEqual([row['item_key'] for row in result['items']],expected[2:])
        self.assertIsNone(result['next_cursor'])

    def test_enquiry_issue_view_does_not_treat_unverified_work_as_a_failure(self):
        self.start()
        self.db.sql("UPDATE appointment_system.enquiry_delivery_jobs SET state='needs_review',last_error_code='synthetic_failure';")
        self.sign_in()
        result=self.inbox('list','enquiry-issues',None)
        self.assertEqual(result['code'],'ok');self.assertEqual(result['items'],[])

    def test_visible_enquiry_delivery_issue_accepts_one_replayed_review_without_changing_delivery(self):
        expected=self.failed_delivery_setup();key=expected[0]
        detail=self.inbox('detail',key)
        self.assertEqual(detail['code'],'ok');self.assertEqual(detail['item']['item_key'],key)
        operation=uuid4()
        for _ in range(2):
            result=self.inbox('review',operation,key,0,'Checked the saved enquiry delivery.')
            self.assertEqual(result['code'],'review_saved')
        self.assertEqual(self.db.scalar('SELECT count(*) FROM appointment_system.staff_reviews;'),'1')
        self.assertEqual(self.db.scalar("SELECT count(*) FROM appointment_system.enquiry_delivery_jobs WHERE kind<>'verification' AND state='needs_review';"),'4')
        result=self.inbox('list','enquiry-issues',None)
        self.assertEqual(len(result['items']),4)
        self.assertEqual(next(row for row in result['items'] if row['item_key']==key)['review_revision'],1)
