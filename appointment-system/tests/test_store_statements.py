"""Every Store entry point sends one declared statement, naming a real, closed database function.

The storage half of the database contract is the statement each method sends (one call, the
right number of placeholders, a saved job claim where the database checks one). The database
half is read from a migrated target: the named function exists with that number of arguments,
PUBLIC cannot run it and some purpose's access role can. A renamed or re-signed SQL function is
caught here without a provider or the full suite. All values are invented.
"""
import inspect
import os
import re
import unittest
from types import SimpleNamespace
from uuid import uuid4
from appointment_system.configuration import installation
from appointment_system.connection import StorageUnavailable
from appointment_system.job_authority import JobClaim
from appointment_system.secret_configuration import booking_settings
from appointment_system.storage import Store
from tools.checks.sql_target import SQLTarget,literal
from .test_application import environment
from .test_booking_request_v3 import v3

STATEMENT=re.compile(r'SELECT appointment_system\.(\w+)\(([^()]*)\);?')
# Methods that receive a saved worker job, by the job kind the database checks.
CLAIMED={'begin_email_send':'booking','finish_email_delivery':'booking','finish_google_delivery':'booking',
         'assign_sheet_row':'booking','begin_enquiry_send':'contact','finish_enquiry_delivery':'contact',
         'assign_enquiry_row':'contact','begin_booking_code':'booking_code','finish_booking_code':'booking_code'}


class Row(dict):
    """An invented saved row: a job's claim fields are real, any other field reads as an invented value."""
    def __missing__(self,key):return 'value-'+key


def job(**changes):
    return Row({'id':str(uuid4()),'lease_token':str(uuid4()),'attempts':1,'claim_installation':installation()['installation_id'],
            'claim_generation':str(uuid4()),'claim_release':'a'*64,'claim_contract':1,'kind':'delivery'}|changes)


def argument(name):
    if name=='job':return job()
    # Revisions are integers: `message_pack_at` (the frozen pack a queued message names) refuses anything else
    # before it reaches the database, and every other method passes a revision through unchanged.
    if name=='revision':return 1
    # Format 3's provider payment checks (049) take a declared problem and a yes-or-no outcome, refused in Python
    # before any statement is sent; one valid value of each reaches the statement this test checks.
    if name=='problem':return 'credentials_refused'
    if name=='passed':return True
    if name=='intent':return {'merchant_id':'SyntheticMerchant','mode':'live','credential_version':'fixture'}
    if name=='evidence':
        return SimpleNamespace(id='pay_synthetic',order_id='order_synthetic',digest='d'*64,status='created',
                               amount=60000,currency='INR',amount_refunded=0,captured=False)
    # Any other argument is passed through or read by field, so one invented row serves both.
    return Row(value='value-'+name)


def plain_calls():
    """Each public method once, with its required arguments only."""
    for name,method in vars(Store).items():
        if name.startswith('_') or not inspect.isfunction(method) or name in ('reserve','request_receipt_copy'):continue
        parameters=list(inspect.signature(method).parameters.values())[1:]
        positional=[argument(p.name) for p in parameters if p.default is inspect.Parameter.empty and p.kind is p.POSITIONAL_OR_KEYWORD]
        named={p.name:argument(p.name) for p in parameters if p.default is inspect.Parameter.empty and p.kind is p.KEYWORD_ONLY}
        yield name,(lambda store,name=name,positional=positional,named=named:getattr(store,name)(*positional,**named))


def variant_calls():
    """The methods whose statement depends on an argument, once per branch."""
    keys=booking_settings(environment()).receipt_key
    secret=keys.issue();request=str(uuid4())
    yield 'begin_email_send',lambda s:s.begin_email_send(job(),{'kind':'synthetic'},'d'*64,binding={'scope':'synthetic'})
    yield 'begin_enquiry_send',lambda s:s.begin_enquiry_send(job(render_version=1,observed_product_revision=1,observed_product_generation=str(uuid4())),'cipher','d'*64)
    yield 'begin_enquiry_send',lambda s:s.begin_enquiry_send(job(),'cipher','d'*64,binding={'scope':'synthetic'})
    yield 'finish_enquiry_delivery',lambda s:s.finish_enquiry_delivery(job(kind='verification',message_digest='d'*64),'provider',None,False,15)
    yield 'finish_publication',lambda s:s.finish_publication(job(operation_id=str(uuid4())),ack={'enabled':True})
    yield 'claim_google_resource_refresh',lambda s:s.claim_google_resource_refresh('calendar',grant_id=str(uuid4()))
    yield 'claim_google_delivery',lambda s:s.claim_google_delivery(resource='calendar')
    yield 'request_receipt_copy',lambda s:s.request_receipt_copy(request,secret,keys,str(uuid4()),1,'visitor@example.test',sending_ready=True)
    yield 'reserve',lambda s:s.reserve(str(uuid4()),v3(request_id=str(uuid4())),secret,keys)


def recorded():
    """[(method, statement, parameters, claim)] for every call above."""
    store=object.__new__(Store);seen=[]
    def call(statement,parameters=(),**kwargs):
        seen.append((statement,tuple(parameters),kwargs.get('job_authority')))
        return 'pending'
    store._call=call
    calls=[]
    for name,run in [*plain_calls(),*variant_calls()]:
        seen.clear();run(store);calls.append((name,list(seen)))
    return calls


def arity(arguments):
    return len(arguments.split(',')) if arguments.strip() else 0


class StoreStatements(unittest.TestCase):
    def test_every_entry_point_sends_one_declared_statement_with_its_claim(self):
        calls=recorded()
        names={name for name,_ in calls}
        self.assertEqual(names,{name for name,method in vars(Store).items() if not name.startswith('_') and inspect.isfunction(method)})
        for name,sent in calls:
            with self.subTest(name):
                # reserve admits first, then reserves; everything else is one call.
                self.assertEqual(len(sent),2 if name=='reserve' else 1,sent)
                for statement,parameters,claim in sent:
                    match=STATEMENT.fullmatch(statement)
                    self.assertIsNotNone(match,statement)
                    self.assertEqual(match.group(2).count('%s'),len(parameters),statement)
                    if name in CLAIMED:
                        self.assertIsInstance(claim,JobClaim);self.assertEqual(claim.kind,CLAIMED[name])
                    else:
                        self.assertIsNone(claim)

    def test_a_reservation_without_its_protection_never_reaches_the_database(self):
        store=object.__new__(Store);store._call=lambda *a,**k:self.fail('A reservation call was sent unprotected.')
        keys=booking_settings(environment()).receipt_key;secret=keys.issue()
        with self.assertRaisesRegex(ValueError,'Declared receipt protection is required'):
            store.reserve(str(uuid4()),v3(),secret,'not-a-key-ring')
        draft=v3(email='Asha.Verma@Example.in',verification_grant='g'*64)
        with self.assertRaises(StorageUnavailable):store.reserve(str(uuid4()),draft,secret,keys)

    def test_a_job_without_its_saved_claim_never_reaches_the_database(self):
        store=object.__new__(Store);store._call=lambda *a,**k:self.fail('A call was sent without a valid claim.')
        for name in CLAIMED:
            method=getattr(store,name)
            parameters=list(inspect.signature(method).parameters.values())
            values=[{'id':str(uuid4()),'lease_token':str(uuid4()),'kind':'delivery','attempts':1} if p.name=='job' else argument(p.name)
                    for p in parameters if p.default is inspect.Parameter.empty and p.kind is p.POSITIONAL_OR_KEYWORD]
            with self.subTest(name),self.assertRaisesRegex(ValueError,'job_claim_invalid'):method(*values)


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'),'Owned isolated SQL target required.')
class StoreStatementsSQL(unittest.TestCase):
    def test_every_named_function_exists_with_that_arity_and_is_closed_to_public(self):
        db=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);db.check_owned()
        wanted=sorted({(STATEMENT.fullmatch(statement).group(1),arity(STATEMENT.fullmatch(statement).group(2)))
                       for _,sent in recorded() for statement,_,_ in sent})
        rows=db.value('SELECT coalesce(jsonb_agg(jsonb_build_array(w.name,w.arguments,('
            'SELECT count(*) FROM pg_proc p WHERE p.pronamespace=\'appointment_system\'::regnamespace AND p.proname=w.name '
            'AND w.arguments BETWEEN p.pronargs-p.pronargdefaults AND p.pronargs AND NOT EXISTS(SELECT 1 FROM '
            'aclexplode(coalesce(p.proacl,acldefault(\'f\',p.proowner))) a WHERE a.grantee=0 AND a.privilege_type=\'EXECUTE\') '
            'AND EXISTS(SELECT 1 FROM pg_roles r WHERE r.rolname LIKE \'appointment\\_system\\_%\\_access\' '
            'AND has_function_privilege(r.oid,p.oid,\'EXECUTE\'))))),\'[]\'::jsonb) FROM jsonb_to_recordset('+
            literal([{'name':name,'arguments':count} for name,count in wanted])+'::jsonb) w(name text,arguments integer);')
        self.assertEqual(len(rows),len(wanted))
        self.assertEqual([row[:2] for row in rows if row[2]!=1],[])
