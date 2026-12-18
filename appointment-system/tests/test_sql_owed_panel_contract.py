"""BP B8 and BP K3's engine contract (chunk 03, lane T2): the format 3 browser modules, unchanged, read the real
engine's answers over HTTP and a real database, and accept them under their own strict checks.

`tests/owed-panel-contract.mjs` runs `format-3.mjs` and `format-3-lookup.mjs` with a fetch this test answers from the real
application: the free times in the range form (056), the checkout's launch with its `mode` and the receipt's 056 keys,
`POST /api/checkout/status`, and the lookup's rows with their `service_id` and its detail. K3: a checkout whose answer is
lost, and whose one resend meets the visitor-address limit (the real application's 429 `please_wait`, the limit forced
at the store), keeps its credential, and the same form then answers the same booking, never a second one. Every person,
fee and account is invented; the payment provider is a synthetic double.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from appointment_system.application import create_application
from appointment_system.configuration import installation
from appointment_system.payment_configuration import ModeRule
from appointment_system.razorpay import Credentials, order_receipt
from appointment_system.recovery import Accounts
from appointment_system.secret_configuration import booking_settings
from appointment_system.webhook import WebhookAccount, WebhookRegistry
from tools.checks.sql_target import literal
from .child_stream import ChildLines
from .sql_settings_v3 import WEB, BookingV3Fixture
from .sql_store import IsolatedStore
from .test_application import environment

PHONE = '+919876543212'
SCRIPT = Path(__file__).with_name('owed-panel-contract.mjs')


class LimitedStore(IsolatedStore):
    """The real store; `limited` makes the next checkout's address check refuse, as the visitor-address limit does."""
    limited = False

    def consume_limit(self, scope, digest, **kwargs):
        if self.limited and scope == 'checkout':
            self.limited = False
            return {'allowed': False, 'retry_after': 30}
        return super().consume_limit(scope, digest, **kwargs)


class EpochReader:
    """The product state as the website's reader gives it, with this database's own activation epoch (the lookup's limit
    is kept per epoch)."""
    def __init__(self, epoch):
        self.epoch = epoch

    async def read(self):
        return {'enabled': True, 'activation_epoch': self.epoch}


class PanelContract(BookingV3Fixture):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.save(self.document)['saved'])
        self.settings = booking_settings(environment())
        adapter = Mock()
        adapter.credentials = Credentials('SyntheticMerchant', 'test', 'fixture', 'rzp_test_demo', 'synthetic-secret')
        adapter.creation_allowed = True
        self.orders = {}

        def create(identifier, amount, **_):
            self.orders[identifier] = {'id': 'order_' + identifier[:8], 'entity': 'order', 'amount': amount, 'currency': 'INR',
                                       'receipt': order_receipt(identifier, 'test'), 'partial_payment': False, 'status': 'created',
                                       'amount_paid': 0, 'amount_due': amount}
            return dict(self.orders[identifier])
        adapter.create_order.side_effect = create
        adapter.order.side_effect = lambda order_id: next(dict(o) for o in self.orders.values() if o['id'] == order_id)
        adapter.order_payments.return_value = {'entity': 'collection', 'count': 0, 'items': []}
        self.adapter = adapter
        accounts = Accounts([adapter], current_versions={('SyntheticMerchant', 'test'): 'fixture'}, providers={'SyntheticMerchant': 'asha'})
        self.store = LimitedStore(self.db, WEB)
        app = create_application(self.store, self.settings, payment_accounts=accounts,
                                 webhook_account=WebhookRegistry((WebhookAccount('SyntheticMerchant', 'test', ('synthetic-webhook-secret',)),)),
                                 payment_mode_rule=ModeRule('test', False, 'test'),
                                 projection_reader=EpochReader(self.db.scalar('SELECT activation_epoch::text FROM appointment_system.control_product_state;')),
                                 verified_client_address=lambda request: '127.0.0.1')
        self.client = TestClient(app, base_url=self.settings.origin)
        self.addCleanup(self.client.close)
        self.addCleanup(self.db.sql, 'TRUNCATE appointment_system.operational_incidents;')

    def answer(self, row, checkouts):
        """The real application's answer to one of the page's calls, or a lost one (K3)."""
        path = row['path']
        if path == 'test:settings':
            facts = installation()
            return {'body': {'installation_id': facts['installation_id'], 'environment': facts['environment'], 'from': str(self.day),
                             'service_id': 'asha-first', 'phone': PHONE}}
        if path == 'test:new-context':
            self.client.cookies.clear()
            return {'body': {}}
        self.assertTrue(path.startswith('/api/'), path)
        headers = {'Origin': self.settings.origin}
        if row.get('receipt'):
            headers['X-Booking-Receipt'] = row['receipt']
        lost = False
        if path == '/api/checkout':
            seen = checkouts.setdefault(row['body']['request_id'], [])
            seen.append(row['body'])
            # The second booking's first answer is lost after it committed; its resend meets the address limit.
            if len(checkouts) == 2 and len(seen) == 1:
                lost = True
            elif len(checkouts) == 2 and len(seen) == 2:
                self.store.limited = True
        response = self.client.post(path, headers=headers, json=row['body']) if 'body' in row else self.client.get(path, headers=headers)
        self.calls.append((path, response.status_code, response.json().get('code') if response.status_code >= 400 else None))
        if lost:
            self.assertEqual(response.status_code, 200, response.text)
            return {'lost': True}
        reply = {'status': response.status_code, 'body': response.json()}
        if 'retry-after' in response.headers:
            reply['retry_after'] = response.headers['retry-after']
        return reply

    def run_page(self):
        node = os.environ.get('BOOKING_NODE_EXECUTABLE') or shutil.which('node')
        self.assertIsNotNone(node, 'Node is required for the browser modules')
        process = subprocess.Popen([node, str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, bufsize=1)
        lines, report, checkouts, self.calls = ChildLines(process.stdout), None, {}, []
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and report is None:
                line = lines.readline(timeout=1)
                if line is None:
                    if process.poll() is not None:
                        break
                    continue
                if not line:
                    break
                row = json.loads(line)
                if row['path'] == 'test:finished':
                    report = row['report']
                    reply = {'body': {}}
                else:
                    reply = self.answer(row, checkouts)
                process.stdin.write(json.dumps({'id': row['id'], **reply}) + '\n')
                process.stdin.flush()
            if report is None and process.poll() is None:
                process.kill()
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error[-3000:] + '\n' + json.dumps(self.calls))
        finally:
            lines.close()
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
        self.assertIsNotNone(report, 'The page did not finish: ' + json.dumps(self.calls))
        return report, checkouts

    def test_the_modules_accept_the_engine_s_answers_and_a_lost_answer_books_once(self):
        report, checkouts = self.run_page()
        rows = {row['request_id']: row for row in self.db.value(
            "SELECT coalesce(jsonb_agg(jsonb_build_object('request_id',request_id,'number',booking_number,'state',state)),'[]') "
            'FROM appointment_system.bookings;')}
        # B8: the range form's three days from the asked day; the launch's mode; the 056 receipt keys.
        self.assertEqual(len(report['range']['days']), 3)
        self.assertEqual(report['range']['days'][0], str(self.day))
        first = report['checkout']
        self.assertEqual(first['launch']['mode'], 'test')
        self.assertEqual(first['launch']['order_id'], self.orders[self.db.scalar(
            'SELECT id FROM appointment_system.bookings WHERE request_id=' + literal(first['request_id']) + ';')]['id'])
        for keys in (first['receipt_keys'], report['status']['receipt_keys']):
            self.assertTrue({'booking_number', 'receipt_number', 'paid_at', 'payment_reference'} <= set(keys), keys)
        self.assertEqual((report['status']['request_id'], report['status']['booking_number'], report['status']['state']),
                         (first['request_id'], rows[first['request_id']]['number'], 'held'))
        self.assertEqual(first['booking_number'], rows[first['request_id']]['number'])
        # B8: the lookup's rows carry the service; the detail is the same booking.
        self.assertIn({'request_id': first['request_id'], 'service_id': 'asha-first', 'booking_number': first['booking_number']},
                      report['lookup']['items'])
        self.assertEqual(report['lookup']['detail'], {'request_id': first['request_id'], 'booking_number': first['booking_number']})

        # K3: the lost answer, the resend refused by the address limit, the credential kept, the same booking again.
        lost = report['lost']
        self.assertEqual(lost['refused'], {'code': 'please_wait', 'status': 429})
        self.assertEqual(lost['again']['request_id'], lost['kept'])
        self.assertEqual(lost['again']['booking_number'], rows[lost['kept']]['number'])
        sent = checkouts[lost['kept']]
        self.assertEqual(len(sent), 3)
        self.assertTrue(all(body == sent[0] for body in sent), 'every resend is byte for byte the same request')
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.adapter.create_order.call_count, 2)
        self.assertEqual([code for path, status, code in self.calls if path == '/api/checkout'], [None, None, 'please_wait', None])
