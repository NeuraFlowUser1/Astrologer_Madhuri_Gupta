"""Tests owed by P4 K6's Python half (chunk 03, lane T2): `privacy/runner.run_once` and `tools.privacy`. No database.

`run_once`: paging (each page after the last target), deterministic operation ids (the same target and hash always the
same journal operation, so an interrupted pass resumes its intent), the budget across policies, the policy order,
unapproved policies skipped, malformed inspections refused, its own bounds. `tools.privacy`: `approve`, `state` and
`request` and their refusals; a development build and no private terminal refused; the database address never printed.
The SQL half (`privacy_due`, `configure_privacy_approval`, `privacy_policy_state`, the ledger's table) is
`test_sql_owed_privacy`'s.
"""
import getpass
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import UUID, uuid4, uuid5

from appointment_system.privacy import runner
from appointment_system.privacy.ledger import PrivacyError
from tools import privacy

HASH = 'a' * 64


def ids(count):
    return sorted(str(uuid4()) for _ in range(count))


class Retention:
    """The maintenance login's three calls, with each policy's due targets and approvals."""

    def __init__(self, targets, approved=runner.POLICIES, broken=None, fail_on=None, changed=()):
        self.targets, self.approved, self.broken, self.fail_on = targets, approved, broken, fail_on
        self.changed = set(changed)  # changed under their own locks: the apply cancels them
        self.inspected, self.intents, self.applied, self.done = [], [], [], set()

    def inspect(self, policy, *, limit, after):
        self.inspected.append((policy, limit, after))
        if self.broken is not None:
            return self.broken(policy)
        due = [item for item in self.targets.get(policy, []) if item not in self.done and (after is None or item > after)]
        return {'policy_id': policy, 'approved': policy in self.approved,
                'targets': [{'id': item, 'target_hash': HASH} for item in due[:limit]]}

    def record_intent(self, operation, policy, target, target_hash):
        self.intents.append((operation, policy, target, target_hash))

    def apply(self, operation):
        if operation == self.fail_on:
            raise PrivacyError('privacy_apply_interrupted')
        self.applied.append(operation)
        target = next(item[2] for item in reversed(self.intents) if item[0] == operation)
        self.done.add(target)
        return {'erased': target not in self.changed}


class Operation(unittest.TestCase):
    def test_the_same_target_and_hash_is_always_the_same_operation(self):
        target = str(uuid4())
        first = runner.operation_id('consultation-record-v1', target, HASH)
        self.assertEqual(first, runner.operation_id('consultation-record-v1', target, HASH))
        self.assertEqual(first, str(uuid5(UUID('6a1f3c52-8d0e-5b7a-9c41-2e7d5f0a9b13'),
                                          'consultation-record-v1:' + target + ':' + HASH)))
        self.assertNotEqual(first, runner.operation_id('consultation-record-v1', target, 'b' * 64))
        self.assertNotEqual(first, runner.operation_id('course-interest-v1', target, HASH))

    def test_refusals(self):
        target = str(uuid4())
        for arguments, code in ((('retention-v0', target, HASH), 'privacy_policy_unknown'),
                                (('change-record-v1', target.upper(), HASH), 'privacy_operation_invalid'),
                                (('change-record-v1', str(UUID(int=0)), HASH), 'privacy_operation_invalid'),
                                (('change-record-v1', 'x', HASH), 'privacy_operation_invalid'),
                                (('change-record-v1', target, 'A' * 64), 'privacy_hash_invalid'),
                                (('change-record-v1', target, 'a' * 63), 'privacy_hash_invalid')):
            with self.subTest(arguments=arguments):
                with self.assertRaises(PrivacyError) as caught:
                    runner.operation_id(*arguments)
                self.assertEqual(str(caught.exception), code)

    def test_the_order_of_a_pass(self):
        self.assertEqual(runner.POLICIES, ('erasure-request-v1', 'consultation-record-v1', 'course-interest-v1',
                                           'message-traces-v1', 'change-record-v1'))
        self.assertEqual(privacy.POLICIES, runner.POLICIES)


class Pass(unittest.TestCase):
    def test_paging_and_the_counts(self):
        bookings = ids(7)
        retention = Retention({'consultation-record-v1': bookings, 'message-traces-v1': ids(2)}, changed=[bookings[4]])
        summary = runner.run_once(retention, limit=3)
        self.assertEqual(summary['consultation-record-v1'], {'erased': 6, 'cancelled': 1, 'skipped': 0})
        self.assertEqual(summary['message-traces-v1'], {'erased': 2, 'cancelled': 0, 'skipped': 0})
        self.assertEqual(summary['erasure-request-v1'], {'erased': 0, 'cancelled': 0, 'skipped': 0})
        pages = [item for item in retention.inspected if item[0] == 'consultation-record-v1']
        self.assertEqual(pages, [('consultation-record-v1', 3, None), ('consultation-record-v1', 3, bookings[2]),
                                 ('consultation-record-v1', 3, bookings[5])])
        self.assertEqual([item[2] for item in retention.intents[:7]], bookings)
        for operation, policy, target, target_hash in retention.intents:
            self.assertEqual(operation, runner.operation_id(policy, target, target_hash))
        self.assertEqual(retention.applied, [item[0] for item in retention.intents])

    def test_a_policy_not_approved_is_skipped(self):
        retention = Retention({'course-interest-v1': ids(2), 'change-record-v1': ids(1)}, approved=('change-record-v1',))
        summary = runner.run_once(retention)
        self.assertEqual(summary['course-interest-v1'], {'erased': 0, 'cancelled': 0, 'skipped': 1})
        self.assertEqual(summary['change-record-v1'], {'erased': 1, 'cancelled': 0, 'skipped': 0})
        self.assertEqual({item[1] for item in retention.intents}, {'change-record-v1'})

    def test_the_budget_spans_the_policies(self):
        retention = Retention({'erasure-request-v1': ids(3), 'consultation-record-v1': ids(4),
                               'change-record-v1': ids(2)})
        summary = runner.run_once(retention, limit=2, budget=5)
        self.assertEqual(sum(counts['erased'] for counts in summary.values()), 5)
        self.assertEqual(summary['consultation-record-v1']['erased'], 2)
        self.assertNotIn('course-interest-v1', summary)  # the pass stops once the budget is spent
        self.assertEqual([item[1] for item in retention.inspected], [2, 2, 2])
        # Each page asks for no more than the budget left.
        retention = Retention({'erasure-request-v1': ids(3), 'consultation-record-v1': ids(4)})
        summary = runner.run_once(retention, limit=3, budget=4)
        self.assertEqual([item[1] for item in retention.inspected], [3, 1, 1])
        self.assertEqual((summary['erasure-request-v1']['erased'], summary['consultation-record-v1']['erased']), (3, 1))
        self.assertEqual(runner.MAXIMUM_TARGETS, 1000)

    def test_an_interrupted_pass_resumes_the_same_intent(self):
        targets = ids(3)
        first = Retention({'consultation-record-v1': targets})
        interrupted = runner.operation_id('consultation-record-v1', targets[1], HASH)
        first.fail_on = interrupted
        with self.assertRaises(PrivacyError):
            runner.run_once(first)
        second = Retention({'consultation-record-v1': targets})
        second.done = set(first.done)
        runner.run_once(second)
        self.assertEqual(second.intents[0][0], interrupted)  # recorded again under the same id
        self.assertEqual(second.applied, [interrupted, runner.operation_id('consultation-record-v1', targets[2], HASH)])

    def test_malformed_inspections_are_refused(self):
        target = {'id': str(uuid4()), 'target_hash': HASH}
        for answer in (None, [], {'policy_id': 'course-interest-v1', 'approved': True, 'targets': []},
                       {'approved': True, 'targets': []}, {'policy_id': 'erasure-request-v1', 'approved': 1, 'targets': []},
                       {'policy_id': 'erasure-request-v1', 'approved': True},
                       {'policy_id': 'erasure-request-v1', 'approved': True, 'targets': {}},
                       {'policy_id': 'erasure-request-v1', 'approved': True, 'targets': [dict(target, extra=1)]},
                       {'policy_id': 'erasure-request-v1', 'approved': True, 'targets': [{'id': target['id']}]},
                       {'policy_id': 'erasure-request-v1', 'approved': True, 'targets': [[target['id'], HASH]]}):
            with self.subTest(answer=answer):
                retention = Retention({}, broken=lambda policy, answer=answer: answer)
                with self.assertRaises(PrivacyError) as caught:
                    runner.run_once(retention)
                self.assertEqual(str(caught.exception), 'privacy_inspection_invalid')
                self.assertEqual(retention.intents, [])
        retention = Retention({}, broken=lambda policy: {'policy_id': policy, 'approved': True,
                                                         'targets': [{'id': 'x', 'target_hash': HASH}]})
        with self.assertRaises(PrivacyError) as caught:
            runner.run_once(retention)
        self.assertEqual(str(caught.exception), 'privacy_operation_invalid')

    def test_its_own_bounds(self):
        for options in ({'limit': 0}, {'limit': 101}, {'limit': True}, {'limit': 1.0}, {'budget': 0},
                        {'budget': 1001}, {'budget': '5'}):
            with self.subTest(options=options):
                with self.assertRaises(PrivacyError) as caught:
                    runner.run_once(Retention({}), **options)
                self.assertEqual(str(caught.exception), 'privacy_pass_invalid')
        self.assertEqual(runner.run_once(Retention({}), limit=100, budget=1000)['change-record-v1']['erased'], 0)


class Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class Connection:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def execute(self, statement, values=()):
        self.calls.append((statement, values))
        for fragment, row in self.answers.items():
            if fragment in statement:
                return Cursor(row)
        raise AssertionError(statement)


class Steps(unittest.TestCase):
    def refused(self, code, connection, step, **options):
        with self.assertRaises(privacy.PrivacyStepError) as caught:
            privacy.run(connection, step, **options)
        self.assertEqual(str(caught.exception), code)
        self.assertEqual(connection.calls, [])

    def test_approve(self):
        saved = {'policy_id': 'consultation-record-v1', 'reference': 'D-84 and the privacy notice'}
        connection = Connection({'configure_privacy_approval': (saved,)})
        answer = privacy.run(connection, 'approve', policy='consultation-record-v1', reference='  D-84 and the privacy notice ')
        self.assertEqual(answer, {'approval': saved})
        self.assertEqual(connection.calls, [('SELECT appointment_system.configure_privacy_approval(%s,%s)',
                                             ('consultation-record-v1', 'D-84 and the privacy notice'))])
        for policy in runner.POLICIES:
            privacy.run(Connection({'configure_privacy_approval': ({},)}), 'approve', policy=policy, reference='abc')

    def test_approve_refusals(self):
        empty = Connection({})
        self.refused('privacy_policy_unknown', empty, 'approve', policy='retention-v0', reference='D-84')
        self.refused('privacy_policy_unknown', empty, 'approve', policy=None, reference='D-84')
        for reference in (None, 'ab', '  ab  ', 'x' * 181, 'D-84\nnotice', 'D-84\x7f', 7):
            self.refused('privacy_reference_invalid', empty, 'approve', policy='change-record-v1', reference=reference)
        self.refused('privacy_arguments_invalid', empty, 'approve', policy='change-record-v1', reference='D-84',
                     booking='48271953')
        privacy.run(Connection({'configure_privacy_approval': ({},)}), 'approve', policy='change-record-v1',
                    reference='x' * 180)

    def test_state(self):
        rows = [{'policy_id': policy, 'approved': False} for policy in runner.POLICIES]
        connection = Connection({'privacy_policy_state': (rows,)})
        self.assertEqual(privacy.run(connection, 'state'), {'policies': rows})
        self.refused('privacy_arguments_invalid', Connection({}), 'state', policy='change-record-v1')
        self.refused('privacy_arguments_invalid', Connection({}), 'state', reference='D-84')
        self.refused('privacy_arguments_invalid', Connection({}), 'state', interest=str(uuid4()))
        self.refused('privacy_step_invalid', Connection({}), 'erase')

    def test_request(self):
        booking = str(uuid4())
        connection = Connection({'FROM appointment_system.bookings': (booking,),
                                 'request_personal_erasure': ({'code': 'requested', 'subject': 'booking', 'id': 'private',
                                                               'email': 'visitor@example.test'},)})
        answer = privacy.run(connection, 'request', booking='48271953', reference=' CASE-2027-0042 ')
        self.assertEqual(answer, {'request': {'code': 'requested', 'subject': 'booking'}})
        self.assertEqual(connection.calls[1], ('SELECT appointment_system.request_personal_erasure(%s,%s,%s)',
                                               ('booking', booking, 'CASE-2027-0042')))
        interest = str(uuid4())
        connection = Connection({'request_personal_erasure': ({'code': 'booking_still_open'},)})
        self.assertEqual(privacy.run(connection, 'request', interest=interest.upper(), reference='CASE-2027-0043'),
                         {'request': {'code': 'booking_still_open'}})
        self.assertEqual(connection.calls[0][1], ('interest', interest, 'CASE-2027-0043'))
        unknown = Connection({'FROM appointment_system.bookings': None})
        self.assertEqual(privacy.run(unknown, 'request', booking='48271953', reference='CASE-2027-0044'),
                         {'request': {'code': 'record_unknown'}})
        self.assertEqual(len(unknown.calls), 1)

    def test_request_refusals(self):
        empty = Connection({})
        self.refused('privacy_arguments_invalid', empty, 'request', reference='CASE-1')
        self.refused('privacy_arguments_invalid', empty, 'request', booking='48271953', interest=str(uuid4()), reference='CASE-1')
        self.refused('privacy_arguments_invalid', empty, 'request', booking='48271953', policy='change-record-v1',
                     reference='CASE-1')
        for booking in ('08271953', '4827195', '482719531', '4827195a', 48271953, '48271953\n'):
            self.refused('privacy_booking_invalid', empty, 'request', booking=booking, reference='CASE-1')
        for interest in ('x', '1234', 7):
            self.refused('privacy_interest_invalid', empty, 'request', interest=interest, reference='CASE-1')
        connection = Connection({'FROM appointment_system.bookings': (str(uuid4()),)})
        with self.assertRaises(privacy.PrivacyStepError):
            privacy.run(connection, 'request', booking='48271953', reference='J')
        self.assertEqual(len(connection.calls), 1)  # the lookup only; nothing recorded


class Terminal(unittest.TestCase):
    def test_no_private_terminal(self):
        with mock.patch('sys.stdin', io.StringIO('')):
            with self.assertRaises(privacy.PrivacyStepError) as caught:
                privacy.hidden('Address: ')
        self.assertEqual(str(caught.exception), 'privacy_private_terminal_required')
        terminal = mock.Mock(isatty=mock.Mock(return_value=True))

        def echoing(prompt):
            import warnings
            warnings.warn('echo', getpass.GetPassWarning)
            return 'typed'
        with mock.patch('sys.stdin', terminal), mock.patch('getpass.getpass', echoing):
            with self.assertRaises(privacy.PrivacyStepError) as caught:
                privacy.hidden('Address: ')
        self.assertEqual(str(caught.exception), 'privacy_private_terminal_required')
        with mock.patch('sys.stdin', terminal), mock.patch('getpass.getpass', return_value='typed'):
            self.assertEqual(privacy.hidden('Address: '), 'typed')


class OwnerTransaction(unittest.TestCase):
    def test_every_step_runs_as_the_owner_of_this_installation(self):
        seen = []

        class Owner:
            def __init__(self, connection, installation):
                seen.append(('owner', connection, installation))

            def __enter__(self):
                seen.append('entered')

            def __exit__(self, *failure):
                seen.append('left')
        with mock.patch('tools.setup.owner', Owner), \
                mock.patch('tools.setup.installed', side_effect=lambda c, i: seen.append(('installed', c, i))):
            with privacy.owner_transaction('connection', 'installation'):
                seen.append('step')
        self.assertEqual(seen, [('owner', 'connection', 'installation'), 'entered',
                                ('installed', 'connection', 'installation'), 'step', 'left'])


ADDRESS = 'postgresql://owner:SyntheticSecret1@db.example.test/booking'


class Main(unittest.TestCase):
    def setUp(self):
        self.out, self.err = io.StringIO(), io.StringIO()
        for target, value in (('sys.stdout', self.out), ('sys.stderr', self.err)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def wired(self, release=None, answer=None):
        installation = SimpleNamespace(document={'project_id': 'example-practice'})
        profile = SimpleNamespace(installation=installation)
        self.connection = mock.MagicMock()
        self.opened = []

        def connect(address, bound):
            self.opened.append((address, bound))
            return self.connection
        patches = [mock.patch('appointment_system.runtime.contained_release',
                              release or mock.Mock(return_value=(Path('/release/2.0.0'), 'digest'))),
                   mock.patch('appointment_system.configuration.load', return_value=profile),
                   mock.patch('tools.install.connections.migration_connection', side_effect=connect),
                   mock.patch.object(privacy, 'owner_transaction', return_value=mock.MagicMock()),
                   mock.patch('appointment_system.site_purge.configure'),
                   mock.patch.object(privacy, 'run', return_value=answer or {'policies': []})]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return installation

    def test_a_step_prints_one_json_line_and_never_the_address(self):
        environment = {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS}
        installation = self.wired()
        self.assertEqual(privacy.main(['state'], environment), 0)
        self.assertEqual(json.loads(self.out.getvalue()), {'project': 'example-practice', 'step': 'state', 'policies': []})
        self.assertEqual(self.opened, [(ADDRESS, installation)])
        self.assertEqual(environment, {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})  # its own copy is cleared, not the caller's
        privacy.run.assert_called_once_with(self.connection.__enter__.return_value, 'state', policy=None, reference=None,
                                            booking=None, interest=None)
        for text in (self.out.getvalue(), self.err.getvalue()):
            self.assertNotIn('SyntheticSecret1', text)
            self.assertNotIn('db.example.test', text)

    def test_a_development_build_is_refused(self):
        self.wired(release=mock.Mock(side_effect=RuntimeError('Development release ' + ADDRESS)))
        self.assertEqual(privacy.main(['approve', '--policy', 'change-record-v1', '--reference', 'D-84'],
                                      {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS}), 1)
        self.assertEqual(json.loads(self.err.getvalue()), {'status': 'failed', 'step': 'approve', 'code': 'privacy_step_failed'})
        self.assertEqual(self.out.getvalue(), '')
        self.assertEqual(self.opened, [])
        self.assertNotIn('SyntheticSecret1', self.err.getvalue())

    def test_no_address_and_no_terminal(self):
        self.wired()
        with mock.patch('sys.stdin', io.StringIO('')):
            self.assertEqual(privacy.main(['state'], {}), 1)
        self.assertEqual(json.loads(self.err.getvalue())['code'], 'privacy_private_terminal_required')
        self.assertEqual(self.opened, [])

    def test_a_step_s_own_refusal_and_a_cancel(self):
        self.wired()
        privacy.run.side_effect = privacy.PrivacyStepError('privacy_reference_invalid')
        self.assertEqual(privacy.main(['approve', '--policy', 'change-record-v1', '--reference', 'x'],
                                      {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS}), 1)
        self.assertEqual(json.loads(self.err.getvalue())['code'], 'privacy_reference_invalid')
        privacy.run.side_effect = KeyboardInterrupt
        self.assertEqual(privacy.main(['state'], {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS}), 1)
        self.assertIn('Privacy step cancelled.', self.err.getvalue())

    def test_unknown_steps_and_policies_never_reach_the_database(self):
        self.wired()
        for argv in (['erase'], ['approve', '--policy', 'retention-v0', '--reference', 'D-84']):
            with self.assertRaises(SystemExit):
                privacy.main(argv, {'BOOKING_MIGRATION_DATABASE_URL': ADDRESS})
        self.assertEqual(self.opened, [])


if __name__ == '__main__':
    unittest.main()
