"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `tools/payments.py`'s command line.

What its own tests (`test_owed_p3_payment_lane.LocalCommand`) leave: the refusal of a linked copy at import, the
`check` and `retire` steps through `run`, the owner transaction (the owner's lock first, then the installation
check, then the step), and `main` itself: one JSON line of ids and outcomes on success, a refusal's fixed code and
plain words, hidden prompts for her value and the owner's address, the environment copy cleared before any
connection, a cancelled prompt, and a failure that names only its fixed code. Session 07 (plan chunk 07 §6.1, runbook
§9 step 0): `ready-for-live`, which names no holder, and its refusal while practice payment work is open.
"""
from contextlib import contextmanager, nullcontext
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

from appointment_system.provider_payments import PracticeWorkOpen, ProviderPaymentRefused
from tools import payments as command

ADDRESS = 'postgresql://owner@db.example.test/x'


class LinkedCopy(unittest.TestCase):
    def test_a_linked_copy_of_the_tool_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as folder:
            link = Path(folder) / 'payments.py'
            link.symlink_to(Path(command.__file__).resolve())
            with self.assertRaises(SystemExit) as caught:
                runpy.run_path(str(link), run_name='linked_copy')
        self.assertEqual(str(caught.exception), 'Contained payment links are forbidden.')


class Run(unittest.TestCase):
    def test_check_and_retire_reach_the_service_and_show_only_outcomes(self):
        service = mock.Mock()
        service.check.return_value = {'code': 'passed', 'provider_id': 'asha', 'key_id': 'rzp_test_A1'}
        service.retire.return_value = {'code': 'retired', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant7', 'note': 'x'}
        self.assertEqual(command.run(service, 'check', 'asha'), {'code': 'passed', 'provider_id': 'asha'})
        self.assertEqual(command.run(service, 'retire', 'asha'), {'code': 'retired', 'provider_id': 'asha', 'merchant_id': 'AshaMerchant7'})
        service.check.assert_called_once_with('asha')
        service.retire.assert_called_once_with('asha')
        service.state.assert_not_called()


class ReadyForLiveRun(unittest.TestCase):
    ZERO = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 0}

    def test_it_reaches_the_service_and_shows_the_counts(self):
        service = mock.Mock()
        service.ready_for_live.return_value = {'code': 'ready', 'practice_work': self.ZERO, 'key_id': 'rzp_test_A1'}
        self.assertEqual(command.run(service, 'ready-for-live', None), {'code': 'ready', 'practice_work': self.ZERO})
        service.ready_for_live.assert_called_once_with()

    def test_it_takes_no_holder_version_or_merchant(self):
        service = mock.Mock()
        for options in ({'provider': 'asha'}, {'provider': '*'}, {'version': 'l1'}, {'merchant': 'acc_AshaMerchant7'}):
            with self.subTest(options=options), self.assertRaisesRegex(command.PaymentsError, 'payments_arguments_invalid'):
                command.run(service, 'ready-for-live', options.pop('provider', None), **options)
        service.ready_for_live.assert_not_called()


class OwnerTransaction(unittest.TestCase):
    def test_the_owner_lock_comes_first_then_the_installation_check_then_the_step(self):
        order = []

        @contextmanager
        def owner(connection, installation):
            order.append(('owner', connection, installation))
            yield
            order.append(('committed',))
        with mock.patch('tools.setup.owner', side_effect=owner), \
                mock.patch('tools.setup.installed', side_effect=lambda c, i: order.append(('installed', c, i))):
            with command.owner_transaction('connection', 'installation'):
                order.append(('step',))
        self.assertEqual(order, [('owner', 'connection', 'installation'), ('installed', 'connection', 'installation'),
                                 ('step',), ('committed',)])

    def test_a_wrong_installation_stops_before_the_step(self):
        from tools.setup import SetupError
        ran = []

        @contextmanager
        def owner(connection, installation):
            yield
        with mock.patch('tools.setup.owner', side_effect=owner), \
                mock.patch('tools.setup.installed', side_effect=SetupError('setup_installation_mismatch')):
            with self.assertRaisesRegex(SetupError, 'setup_installation_mismatch'):
                with command.owner_transaction('connection', 'installation'):
                    ran.append(True)
        self.assertEqual(ran, [])


class Main(unittest.TestCase):
    def setUp(self):
        self.service = mock.Mock()
        self.service.state.return_value = {'code': 'state', 'provider_id': 'asha',
                                           'accounts': [{'merchant_id': 'AshaMerchant7', 'state': 'active', 'key_id': 'rzp_test_A1'}]}
        self.profile = mock.Mock()
        self.profile.installation.document = {'project_id': 'example-practice'}
        self.seen = {}

    def call(self, argv, environment, *, prompts=(), release_error=None):
        out, err = io.StringIO(), io.StringIO()
        answers = list(prompts)
        connection = object()

        def local_service(database, host, *, provider_payments):
            self.seen['database'] = database
            self.seen['host'] = host
            return self.service

        def host_payments(source):
            self.seen['host_source'] = dict(source)
            self.seen['source_object'] = source
            return 'host-values'

        def connect(address, installation):
            self.seen['address'] = address
            self.seen['left_at_connect'] = dict(self.seen['source_object'])
            return nullcontext(connection)

        def hidden(prompt):
            self.seen.setdefault('prompts', []).append(prompt)
            answer = answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        release = mock.patch('appointment_system.runtime.contained_release',
                             side_effect=release_error, return_value=(Path('/release/2.0.0'), 'digest'))
        with release, mock.patch('appointment_system.configuration.load', return_value=self.profile) as load, \
                mock.patch('appointment_system.site_purge.configure') as purge, \
                mock.patch('appointment_system.payment_configuration.host_payments', side_effect=host_payments), \
                mock.patch('tools.install.connections.migration_connection', side_effect=connect) as connection_call, \
                mock.patch.object(command, 'local_service', side_effect=local_service), \
                mock.patch.object(command, 'hidden', side_effect=hidden), \
                mock.patch.object(command.sys, 'stdout', out), mock.patch.object(command.sys, 'stderr', err):
            status = command.main(argv, environment)
        self.seen.update(load=load, purge=purge, connection_call=connection_call, connection=connection)
        return status, out.getvalue(), err.getvalue()

    def test_a_step_prints_one_line_of_ids_and_outcomes(self):
        status, out, err = self.call(['state', '--provider', 'asha'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS, 'OTHER': 'kept'})
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'state', 'code': 'state', 'provider_id': 'asha',
                                           'accounts': [{'merchant_id': 'AshaMerchant7', 'state': 'active'}]})
        self.assertNotIn('rzp_test_A1', out)
        self.service.state.assert_called_once_with('asha')
        self.assertEqual(self.seen['address'], ADDRESS)
        self.assertEqual(self.seen['host'], 'host-values')
        self.seen['load'].assert_called_once_with(Path('/release/appointment-settings/project.json'))
        self.seen['purge'].assert_called_once()
        self.assertNotIn('prompts', self.seen)
        # The copied environment (her value, the owner's address) is emptied before any connection is made.
        self.assertEqual(self.seen['left_at_connect'], {})
        # The owner connection carries the owner transaction for this installation.
        self.assertIs(self.seen['database'].connection, self.seen['connection'])
        with mock.patch.object(command, 'owner_transaction', return_value='owner-guard') as guard:
            self.assertEqual(self.seen['database'].transaction(), 'owner-guard')
        guard.assert_called_once_with(self.seen['connection'], self.profile.installation)

    def test_her_value_and_the_owner_address_are_asked_at_hidden_prompts(self):
        self.service.check.return_value = {'code': 'passed', 'provider_id': 'asha-ji'}
        status, out, _ = self.call(['check', '--provider', 'asha-ji', '--hidden-value'], {},
                                   prompts=('typed-value', 'postgresql://owner@db.example.test/typed'))
        self.assertEqual(status, 0)
        self.assertEqual(self.seen['prompts'], ['Her protected host value (input hidden): ', 'Database owner address (input hidden): '])
        self.assertEqual(self.seen['host_source'], {'BOOKING_RAZORPAY_PROVIDER_ASHA_JI': 'typed-value'})
        self.assertEqual(self.seen['address'], 'postgresql://owner@db.example.test/typed')
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'check', 'code': 'passed', 'provider_id': 'asha-ji'})

    def test_a_refusal_prints_its_fixed_code_and_plain_words_only(self):
        self.service.connect.side_effect = ProviderPaymentRefused('record_missing')
        status, out, err = self.call(['connect', '--provider', 'asha', '--version', 'a2'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
        self.assertEqual((status, out), (1, ''))
        self.assertEqual(json.loads(err), {'status': 'refused', 'step': 'connect', 'code': 'record_missing',
                                           'message': ProviderPaymentRefused.MESSAGES['record_missing']})

    def test_a_cancelled_prompt_changes_nothing(self):
        for interruption in (KeyboardInterrupt(), EOFError()):
            with self.subTest(interruption=type(interruption).__name__):
                status, out, err = self.call(['state', '--provider', 'asha'], {}, prompts=(interruption,))
                self.assertEqual((status, out, err), (1, '', 'Payment step cancelled.\n'))
                self.seen['connection_call'].assert_not_called()

    def test_failures_name_only_their_fixed_code(self):
        status, out, err = self.call(['waiting', '--provider', 'asha'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
        self.assertEqual((status, out, json.loads(err)), (1, '', {'status': 'failed', 'step': 'waiting', 'code': 'payments_merchant_required'}))
        status, out, err = self.call(['state', '--provider', 'asha'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS},
                                     release_error=ValueError('a development build at ' + ADDRESS))
        self.assertEqual((status, out, json.loads(err)), (1, '', {'status': 'failed', 'step': 'state', 'code': 'payments_failed'}))
        self.assertNotIn('db.example.test', err)

    def test_the_process_environment_is_read_when_none_is_given(self):
        with mock.patch.dict(os.environ, {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS}):
            status, _, _ = self.call(['state', '--provider', 'asha'], None)
        self.assertEqual((status, self.seen['address']), (0, ADDRESS))


class Website(unittest.TestCase):
    """Chunk 04 (A3, RD-90): `--website` runs a step on the website's own account (`*`), read from
    `BOOKING_RAZORPAY_WEBSITE`; it and `--provider` exclude each other, and one of them is required."""
    setUp, call = Main.setUp, Main.call

    def test_a_step_on_the_website_s_account(self):
        self.service.state.return_value = {'code': 'state', 'provider_id': '*', 'accounts': []}
        status, out, err = self.call(['state', '--website'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
        self.assertEqual((status, err), (0, ''))
        self.service.state.assert_called_once_with('*')
        self.assertEqual(json.loads(out)['provider_id'], '*')

    def test_its_value_is_asked_at_a_hidden_prompt_under_its_own_name(self):
        self.service.check.return_value = {'code': 'passed', 'provider_id': '*'}
        status, _, _ = self.call(['check', '--website', '--hidden-value'], {}, prompts=('typed-value', ADDRESS))
        self.assertEqual(status, 0)
        self.assertEqual(self.seen['host_source'], {'BOOKING_RAZORPAY_WEBSITE': 'typed-value'})
        self.assertEqual((command.value_name('*'), command.value_name('asha-ji')),
                         ('BOOKING_RAZORPAY_WEBSITE', 'BOOKING_RAZORPAY_PROVIDER_ASHA_JI'))

    def test_one_holder_exactly(self):
        for argv in (['state'], ['state', '--website', '--provider', 'asha']):
            with self.subTest(argv=argv), mock.patch.object(command.sys, 'stderr', io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                command.main(argv, {})
            self.assertEqual(caught.exception.code, 2)


class ReadyForLive(unittest.TestCase):
    """Runbook §9 step 0 before the one-restart switch: `ready` only with no open practice work; otherwise a refusal that
    names it (code, one sentence and the counts) and a failing status."""
    setUp, call = Main.setUp, Main.call

    def test_ready_prints_the_counts(self):
        zero = {'payment_orders': 0, 'payment_cases': 0, 'provider_inbox': 0}
        self.service.ready_for_live.return_value = {'code': 'ready', 'practice_work': zero}
        status, out, err = self.call(['ready-for-live'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out), {'project': 'example-practice', 'step': 'ready-for-live', 'code': 'ready',
                                           'practice_work': zero})
        self.service.ready_for_live.assert_called_once_with()
        self.assertNotIn('prompts', self.seen)

    def test_open_practice_work_is_refused_naming_it(self):
        counts = {'payment_orders': 1, 'payment_cases': 0, 'provider_inbox': 1}
        refusal = PracticeWorkOpen(counts)
        for step, argv, method in (('ready-for-live', ['ready-for-live'], 'ready_for_live'),
                                   ('connect', ['connect', '--provider', 'asha', '--version', 'l1'], 'connect')):
            with self.subTest(step=step):
                getattr(self.service, method).side_effect = refusal
                status, out, err = self.call(argv, {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
                self.assertEqual((status, out), (1, ''))
                self.assertEqual(json.loads(err), {'status': 'refused', 'step': step, 'code': 'practice_work_open',
                                                   'message': refusal.message, 'practice_work': counts})

    def test_it_takes_no_holder_version_merchant_or_hidden_value(self):
        for argv in (['ready-for-live', '--provider', 'asha'], ['ready-for-live', '--website'],
                     ['ready-for-live', '--version', 'l1'], ['ready-for-live', '--merchant', 'acc_AshaMerchant7'],
                     ['ready-for-live', '--hidden-value']):
            with self.subTest(argv=argv), mock.patch.object(command.sys, 'stderr', io.StringIO()) as err, \
                    self.assertRaises(SystemExit) as caught:
                command.main(argv, {})
            self.assertEqual(caught.exception.code, 2)
            self.assertIn('ready-for-live takes no holder', err.getvalue())


class CommandLine(unittest.TestCase):
    def test_the_module_run_as_a_command_exits_with_mains_status(self):
        # Run as a fresh command (session 07): this module has already imported `tools.payments`, and runpy's warning
        # about a module run while it is imported would otherwise come first on the captured error stream.
        with mock.patch.dict('sys.modules'):
            del sys.modules['tools.payments']
            self.run_as_command()

    def run_as_command(self):
        with mock.patch('sys.argv', ['tools.payments', 'state', '--provider', 'asha']), \
                mock.patch('appointment_system.runtime.contained_release', side_effect=ValueError('development build')), \
                mock.patch('sys.stderr', io.StringIO()) as err, self.assertRaises(SystemExit) as caught:
            runpy.run_module('tools.payments', run_name='__main__')
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(json.loads(err.getvalue())['code'], 'payments_failed')


if __name__ == '__main__':
    unittest.main()
