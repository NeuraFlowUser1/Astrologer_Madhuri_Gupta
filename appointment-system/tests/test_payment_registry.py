"""No network or money: account isolation, retired writers and signed event identity."""
from copy import deepcopy
import hashlib,hmac,json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from appointment_system.configuration import installation
from appointment_system.errors import Rejected
from appointment_system.payment_configuration import payment_accounts,payment_webhook
from appointment_system.razorpay import RazorpayFailure,order_receipt,saved_order_receipt
from appointment_system.webhook import accept_webhook,InvalidWebhook,EventConflict

def accounts_document():
    facts=installation()
    return {'version':1,'installation_id':facts['installation_id'],'environment':facts['environment'],
      'provider':'razorpay','active_account_version':'new', 'accounts':[
       {'account_version':'old','merchant_id':'SyntheticOldMID','mode':'live','key_id':'rzp_live_old',
        'key_secret':'SyntheticOldAPISecret001','state':'retired'},
       {'account_version':'new','merchant_id':'SyntheticNewMID','mode':'live','key_id':'rzp_live_new',
        'key_secret':'SyntheticNewAPISecret002','state':'active'}]}

def webhook_document():
    facts=installation()
    return {'version':1,'installation_id':facts['installation_id'],'environment':facts['environment'],
      'provider':'razorpay','purpose':'razorpay-webhook','key_map':{
       'old':{'merchant_id':'SyntheticOldMID','keys':[{'key_id':'old-hook','secret':'SyntheticOldWebhookSecret001'}]},
       'new':{'merchant_id':'SyntheticNewMID','keys':[{'key_id':'new-hook','secret':'SyntheticNewWebhookSecret002'}]}}}

class RegistryTests(TestCase):
    def parse(self,value):return payment_accounts(json.dumps(value))

    def test_scoped_document_has_one_writer_and_retired_accounts_only_read_pinned_history(self):
        accounts=self.parse(accounts_document())
        self.assertEqual(accounts.current('SyntheticNewMID','live').credentials.version,'new')
        old=accounts.pinned('SyntheticOldMID','live','old')
        with self.assertRaises(RazorpayFailure):accounts.current('SyntheticOldMID','live')
        with patch.object(old,'_request') as network:
            with self.assertRaises(RazorpayFailure):old.create_order(uuid4(),100)
            network.assert_not_called()
        with self.assertRaises(RazorpayFailure):accounts.pinned('UnrelatedMID','live','old')
        with self.assertRaises(TypeError):accounts.versions['other']=old

    def test_scope_type_duplicate_fields_and_active_selection_are_rejected(self):
        original=accounts_document()
        for key,value in [('version',True),('installation_id',str(uuid4())),('environment','production'),('provider','other'),('active_account_version','old')]:
            bad=deepcopy(original);bad[key]=value
            with self.assertRaises((ValueError,Rejected,RazorpayFailure)):self.parse(bad)
        with self.assertRaises(Rejected):payment_accounts(json.dumps(original).replace('"version": 1','"version": 1,"version": 1'))
        with self.assertRaises((ValueError,Rejected)):payment_accounts(' '*65537)
        bad=deepcopy(original);bad['accounts'][0]['state']='active'
        with self.assertRaises(ValueError):self.parse(bad)

    def test_duplicate_account_and_api_identity_and_malformed_secret_are_rejected(self):
        original=accounts_document()
        for key,value in [('account_version','new'),('key_id','rzp_live_new'),('key_secret',' '),('key_id',{})]:
            bad=deepcopy(original);bad['accounts'][0][key]=value
            with self.assertRaises((ValueError,Rejected,RazorpayFailure)):self.parse(bad)
        bad=deepcopy(original);bad['accounts'][1]['key_id']='rzp_test_new'
        with self.assertRaises(RazorpayFailure):self.parse(bad)

    def test_test_writer_allowed_only_outside_production(self):
        value=accounts_document();value['accounts'][1].update(mode='test',key_id='rzp_test_new')
        self.assertEqual(self.parse(value).current('SyntheticNewMID','test').mode,'test')
        facts=deepcopy(installation());facts['environment']='production';value['environment']='production'
        with patch('appointment_system.payment_configuration.installation',return_value=facts):
            with self.assertRaises(ValueError):self.parse(value)

    def registry(self):return payment_webhook(json.dumps(webhook_document()),self.parse(accounts_document()))

    def event(self,account='SyntheticOldMID'):
        return json.dumps({'entity':'event','account_id':'acc_'+account,'event':'payment.captured',
             'payload':{'payment':{'entity':{'id':'pay_synthetic','order_id':'order_synthetic'}}}}).encode()

    def test_signed_retired_account_event_is_saved_under_its_original_account(self):
        body=self.event();signature=hmac.new(b'SyntheticOldWebhookSecret001',body,hashlib.sha256).hexdigest()
        class Store:
            def save_provider_event(inner,*args):inner.args=args;return args[4]
        store=Store();self.assertEqual(accept_webhook(store,self.registry(),body,signature,'event1'),{'received':True})
        self.assertEqual(store.args[:4],('razorpay','SyntheticOldMID','live','event1'))
        forged=self.event('SyntheticNewMID');signature=hmac.new(b'SyntheticOldWebhookSecret001',forged,hashlib.sha256).hexdigest()
        with self.assertRaises(InvalidWebhook):accept_webhook(store,self.registry(),forged,signature,'event2')
        with self.assertRaises(InvalidWebhook):accept_webhook(store,self.registry(),body,'0'*64,'event3')
        with self.assertRaises(InvalidWebhook):accept_webhook(store,self.registry(),b'x'*131073,'0'*64,'event4')

    def test_webhook_scope_key_reuse_and_account_mismatch_are_rejected(self):
        accounts=self.parse(accounts_document());original=webhook_document()
        for key,value in [('purpose','other'),('key_map',{}),('installation_id',str(uuid4()))]:
            bad=deepcopy(original);bad[key]=value
            with self.assertRaises((ValueError,Rejected)):payment_webhook(json.dumps(bad),accounts)
        for field,value in [('merchant_id','OtherMID'),('keys',original['key_map']['new']['keys'])]:
            bad=deepcopy(original);bad['key_map']['old'][field]=value
            with self.assertRaises(ValueError):payment_webhook(json.dumps(bad),accounts)

    def test_repeated_event_with_a_different_saved_body_cannot_replace_evidence(self):
        class Store:
            def save_provider_event(self,*args):return '0'*64
        body=self.event();signature=hmac.new(b'SyntheticOldWebhookSecret001',body,hashlib.sha256).hexdigest()
        with self.assertRaises(EventConflict):accept_webhook(Store(),self.registry(),body,signature,'event1')

    def test_external_reference_formats_are_explicit_and_old_prefixes_are_preserved(self):
        booking=uuid4()
        self.assertEqual(order_receipt(booking,'live'),'bl_'+booking.hex)
        self.assertEqual(order_receipt(booking,'test','astro-order-receipt-v1'),'at_'+booking.hex)
        self.assertEqual(saved_order_receipt({'booking_id':booking,'mode':'live','provider_receipt_format':'sarsa-order-receipt-v1'}),'s4l_'+booking.hex)
        with self.assertRaises(ValueError):order_receipt(booking,'live','unknown')
        with self.assertRaises(RazorpayFailure):saved_order_receipt({'booking_id':booking,'mode':'live'})


# ---- Chunk 04, A3 (RD-90): the website's own account, `BOOKING_RAZORPAY_WEBSITE`, held by `*` ----

import httpx
from appointment_system import payment_configuration as pc
from appointment_system import provider_payments as pp
from appointment_system.configuration_evidence import _payments
from appointment_system.payment_accounts import note_refused
from appointment_system.payment_readiness import ready_accounts, usable_record
from .test_owed_p3_host_values import document, facts, hook, person, record, text, version_1
from .test_owed_p3_payment_lane import Database, Pretend, ok


def website(merchant='SiteMerchant1', key='rzp_test_Site1', secret='site-key.secret-0001', hook_secret='site-webhook.secret-0001'):
    """The website's value: a provider value's shape without `provider_id`."""
    value = document(accounts=[record('w1', merchant, key=key, secret=secret)], webhooks=[hook(merchant, secrets=(hook_secret,))])
    del value['provider_id']
    return value


class WebsiteValue(TestCase):
    def setUp(self):
        bound = facts()
        bound.start()
        self.addCleanup(bound.stop)

    def host(self, *people, site=None, legacy=None, development=True):
        environment = dict(legacy or {})
        for item in people:
            environment[pc.provider_value_name(item['provider_id'])] = text(item)
        if site is not None:
            environment[pc.WEBSITE_VALUE] = site if type(site) is str else text(site)
        return pc.host_payments(environment, development=development)

    def refused(self, host):
        return {item['provider_id']: item['reason'] for item in host.evidence['provider_accounts_refused']}

    def test_its_value_is_held_by_star_beside_the_people_s(self):
        host = self.host(person('asha', 1), site=website())
        self.assertEqual(host.evidence['provider_accounts'], ['*', 'asha'])
        self.assertEqual(_payments(host.evidence), host.evidence)
        self.assertEqual([r[:2] for r in host.accounts.records()], [('*', 'SiteMerchant1'), ('asha', 'AshaMerchant1')])
        self.assertEqual(host.accounts.provider_of('SiteMerchant1'), '*')
        self.assertTrue(host.webhook.holds('SiteMerchant1', 'test'))
        self.assertEqual(pc.value_name('*'), 'BOOKING_RAZORPAY_WEBSITE')
        self.assertEqual(pc.value_name('asha'), 'BOOKING_RAZORPAY_PROVIDER_ASHA')
        # It alone is enough.
        alone = self.host(site=website())
        self.assertEqual((alone.evidence['provider_accounts'], [r[0] for r in alone.accounts.records()]), (['*'], ['*']))

    def test_its_exact_shape(self):
        named = website() | {'provider_id': 'asha'}
        for value in (named, website() | {'extra': 1}, '{"version":2', website() | {'version': 1},
                      website() | {'installation_id': 'another'}):
            with self.subTest(value=str(value)[:40]):
                host = self.host(person('bina', 2), site=value)
                self.assertEqual(self.refused(host), {'*': 'invalid'})
                self.assertEqual(host.evidence['provider_accounts'], ['bina'])
        # A person's value never stands in for it.
        with self.assertRaises(ValueError):
            pc.provider_value(pc.WEBSITE_VALUE, text(person('asha', 1)), pc.ModeRule('test', False, None))

    def test_a_merchant_key_or_secret_shared_with_a_person_refuses_both(self):
        shared = website(merchant='AshaMerchant1')
        shared['webhooks'][0]['merchant_id'] = 'AshaMerchant1'
        for site in (shared, website(key='rzp_test_Asha1'), website(hook_secret='asha-webhook.secret-0001')):
            with self.subTest(site=str(site['accounts'])[:60]):
                host = self.host(person('asha', 1), person('bina', 2), site=site)
                self.assertEqual(self.refused(host), {'*': 'shared_with_another_provider', 'asha': 'shared_with_another_provider'})
                self.assertEqual(host.evidence['provider_accounts'], ['bina'])

    def test_an_overlap_with_version_1_refuses_it_only(self):
        host = self.host(person('bina', 2), site=website(merchant='LegacyMerchant1'), legacy=version_1())
        self.assertEqual(self.refused(host), {'*': 'shared_with_version_1'})
        self.assertEqual(host.evidence['provider_accounts'], ['bina'])

    def test_too_many_people_s_values_leave_it_parsed(self):
        people = [person('p%02d' % number, number) for number in range(51)]
        host = self.host(*people, site=website())
        self.assertEqual(host.evidence['provider_accounts'], ['*'])
        self.assertEqual(set(self.refused(host).values()), {'too_many_provider_values'})

    def test_the_ready_list_names_it_star_and_its_refused_key_marks_star(self):
        host = self.host(person('asha', 1), site=website())
        ready = ready_accounts(host.accounts, host.webhook, object(), mode_rule=host.mode_rule)
        self.assertIn({'provider_id': '*', 'merchant_id': 'SiteMerchant1', 'mode': 'test', 'credential_version': 'w1'}, ready)
        self.assertTrue(usable_record(host.accounts, host.webhook, '*', 'SiteMerchant1', 'test', 'w1', mode_rule=host.mode_rule))
        self.assertFalse(usable_record(host.accounts, host.webhook, 'asha', 'SiteMerchant1', 'test', 'w1', mode_rule=host.mode_rule))
        marks = []

        class Store:
            def note_provider_payment_problem(self, *arguments):
                marks.append(arguments)
                return True
        self.assertTrue(note_refused(Store(), host.accounts, host.accounts.pinned('SiteMerchant1', 'test', 'w1')))
        self.assertEqual(marks, [('*', 'SiteMerchant1', 'test', 'w1', 'credentials_refused')])

    def test_the_team_s_steps_take_star(self):
        pretend = Pretend()
        host = self.host(person('asha', 1), site=website())
        for adapter in host.accounts.adapters():
            adapter.transport = httpx.MockTransport(pretend)
        pretend.routes[('GET', '/v1/orders')] = ok({'entity': 'collection', 'count': 0, 'items': []})
        database = Database(configured={'code': 'active'})
        service = pp.ProviderPayments(database, host.accounts, host.webhook, mode_rule=host.mode_rule)
        answer = service.connect('*', 'w1')
        self.assertEqual((answer['code'], answer['provider_id'], answer['merchant_id'], answer['key_last_four']),
                         ('active', '*', 'SiteMerchant1', 'ite1'))
        self.assertEqual(database.calls, [('configure', ('*', 'SiteMerchant1', 'test', 'w1'))])
        for bad in ('**', 'Website', '', None, 'web site'):
            with self.subTest(bad=bad), self.assertRaises(pp.ProviderPaymentRefused) as caught:
                service.state(bad)
            self.assertEqual(caught.exception.code, 'provider_invalid')
        self.assertIn('for the website', pp.ProviderPaymentRefused('merchant_taken').message)
