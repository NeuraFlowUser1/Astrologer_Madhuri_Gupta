"""Tests owed by the booking panel register (BP E3; chunk 03, lane T2): `tools/initialize_profiles.py`. No database:
the connection is a recorded double at the tool's own seam (`migration_connection`); the SQL side (057's refusals and
writes, BP E1, E2, E4) is `test_sql_*`'s.

The release check as the `test_setup*` modules (the strict check; `BOOKING_DEVELOPMENT_HOSTING` refused in every form
since 2.0.0-rc.2 removed D-116's rule 2, `setup_development_hosting_refused`); the file checks (missing, a link,
oversize, duplicate keys, floats, a list, a bad id, `default`, control characters); the refusal-code mapping
(`setup_owner_required`, `profiles_invalid`, `settings_version_not_supported`, `profiles_already_saved`,
`read_too_large`); one printed line; `owner()`'s clear call after the commit. Every person and number is invented.
"""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import psycopg

from appointment_system import runtime, site_purge as sp
from appointment_system.settings import Installation
from tools import initialize_profiles as tool
from tools.setup import SetupError
from .test_owed_panel_development_hosting import FORMS, HOST, NAME, Layout, facts
from .test_owed_panel_operator import URL, strict_verify, value

SEALED = '2.0.0-rc.4'
ENVIRONMENT = {'BOOKING_MIGRATION_DATABASE_URL': URL}


REVISION = 'c3' * 32
PURGE = {sp.URL_NAME: facts()['origin'] + '/api/clear-pages', sp.KEY_NAME: 'Kq7-' + 'y' * 39}


def row(**changes):
    value = {'hours': [{'weekday': 0, 'start': '10:00', 'end': '12:00', 'start_grace_minutes': 0, 'extra_starts': []}],
             'contact_hours': [],
             'contact': {'whatsapp': {'shown': True, 'value': '+919800000101'},
                         'phone': {'shown': True, 'value': '+919800000102', 'second': None},
                         'email': {'shown': True, 'value': 'asha@example.test'},
                         'map': {'shown': False, 'kind': None, 'label': None, 'url': None}},
             'answering_phone': True}
    value.update(changes)
    return value


def project():
    value = facts()
    value['database_targets']['migration'] = dict(value['database_targets']['web'], role='abs_owner')
    return value


def failure(sqlstate, message):
    """A database refusal as psycopg raises it: its SQLSTATE and its primary message."""
    kind = type('SyntheticRefusal', (psycopg.Error,), {'sqlstate': sqlstate,
                                                       'diag': SimpleNamespace(message_primary=message)})
    return kind('synthetic detail +919800000101')


class Connection:
    """The migration login's connection, in autocommit as set-up opens it; records statements and the transaction."""

    autocommit = True

    def __init__(self, installation, *, answer=None, error=None, owner=True, revision=REVISION):
        self.installation, self.answer, self.error, self.revision = installation, answer, error, revision
        target = installation.document['database_targets']['migration']
        self.actual = (target['database'], target['role'], owner)
        self.events = []

    @contextmanager
    def transaction(self):
        self.events.append(('begin',))
        try:
            yield
        except BaseException:
            self.events.append(('rollback',))
            raise
        self.events.append(('commit',))

    def execute(self, statement, parameters=()):
        self.events.append(('statement', statement))
        if 'pg_has_role' in statement:
            return SimpleNamespace(fetchone=lambda: self.actual)
        if 'FROM appointment_system.installation' in statement:
            return SimpleNamespace(fetchone=lambda: (self.installation.document,))
        if 'initialize_provider_profiles' in statement:
            self.events.append(('profiles', parameters[0].obj))
            if self.error:
                raise self.error
            return SimpleNamespace(fetchone=lambda: (self.answer,))
        if statement == sp.SETTING:
            return SimpleNamespace(fetchone=lambda: (self.revision,))
        return SimpleNamespace(fetchone=lambda: None)


class Profiles(unittest.TestCase):
    """The settings folder's file, checked as the company save checks a body."""

    def setUp(self):
        self.layout = Layout(self)
        self.file = self.layout.settings / tool.FILE

    def write(self, data):
        self.file.write_bytes(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode())

    def refused(self, code):
        with self.assertRaises(SetupError) as caught:
            tool.profiles(self.layout.settings)
        self.assertEqual(str(caught.exception), code)

    def test_a_valid_file_is_returned_in_its_canonical_form(self):
        self.write({'asha': row(), 'meera-2': row(answering_phone=False)})
        self.assertEqual(tool.profiles(self.layout.settings), {'asha': row(), 'meera-2': row(answering_phone=False)})
        self.write({'p' + str(index): row() for index in range(50)})
        self.assertEqual(len(tool.profiles(self.layout.settings)), 50)
        self.write({'a' * 80: row()})
        self.assertEqual(list(tool.profiles(self.layout.settings)), ['a' * 80])

    def test_a_missing_file_a_folder_or_a_link_is_missing(self):
        self.refused('profiles_file_missing')
        self.file.mkdir()
        self.refused('profiles_file_missing')
        self.file.rmdir()
        real = self.layout.project / 'elsewhere.json'
        real.write_text(json.dumps({'asha': row()}))
        self.file.symlink_to(real)
        self.refused('profiles_file_missing')

    def test_every_malformed_file_is_profiles_invalid(self):
        valid = json.dumps({'asha': row()})
        cases = {'oversize': b'{"asha": ' + json.dumps(row()).encode() + b'}' + b' ' * 131072,
                 'duplicate keys': ('{"asha": ' + json.dumps(row()) + ', "asha": ' + json.dumps(row()) + '}').encode(),
                 'a float': {'asha': row(answering_phone=1.5)},
                 'a float in hours': {'asha': row(hours=[{'weekday': 0.0}])},
                 'NaN': valid[:-1].encode() + b', "x": NaN}',
                 'a list': [{'asha': row()}], 'a string': 'asha', 'empty': {}, 'not json': b'{asha}', 'not UTF-8': b'\xff\xfe{}',
                 'fifty-one': {'p' + str(index): row() for index in range(51)},
                 'upper case id': {'Asha': row()}, 'id with a space': {'asha ji': row()}, 'id starting with a dash': {'-asha': row()},
                 'id too long': {'a' * 81: row()}, 'empty id': {'': row()}, 'default': {'default': row()},
                 'a row not an object': {'asha': [row()]}, 'a row null': {'asha': None},
                 'control character': {'asha': row(contact={'email': {'shown': True, 'value': 'asha@example.test\n'}})},
                 'C1 control character': {'asha': row(hours=[{'note': 'a\u0085b'}])},
                 'too deep': {'asha': json.loads('[' * 40 + ']' * 40)}}
        for name, data in cases.items():
            with self.subTest(case=name):
                self.write(data)
                self.refused('profiles_invalid')

    def test_an_unreadable_file_is_profiles_invalid(self):
        self.write({'asha': row()})
        with mock.patch.object(Path, 'read_bytes', side_effect=PermissionError('synthetic')):
            self.refused('profiles_invalid')


class Fill(unittest.TestCase):
    """Inside set-up's owner transaction: its checks, its one call, its refusal codes, its clear after the commit."""

    def setUp(self):
        self.installation = Installation.parse(project())
        sp.configure({})
        self.addCleanup(sp.configure, {})

    def test_the_call_runs_in_set_up_s_owner_transaction_and_returns_the_database_s_answer(self):
        connection = Connection(self.installation, answer={'status': 'initialized', 'providers': 2})
        document = {'asha': row()}
        self.assertEqual(tool.fill(connection, self.installation, document), {'status': 'initialized', 'providers': 2})
        statements = [event[1] for event in connection.events if event[0] == 'statement']
        self.assertEqual(statements[:4], ["SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'",
                                          'SELECT pg_advisory_xact_lock(83124,5)', 'SELECT pg_advisory_xact_lock(83124,4)',
                                          "SELECT current_database(),session_user,pg_has_role(session_user,'appointment_system_owner','MEMBER')"])
        self.assertIn('SELECT specification FROM appointment_system.installation WHERE singleton', statements)
        self.assertEqual(statements[-1], 'SELECT appointment_system.initialize_provider_profiles(%s)')
        self.assertIn(('profiles', document), connection.events)
        self.assertEqual(connection.events[0], ('begin',))
        self.assertEqual(connection.events[-1], ('commit',))

    def test_each_database_refusal_has_its_set_up_code(self):
        cases = {('42501', 'owner setup required'): 'setup_owner_required',
                 ('P0422', 'invalid provider profile'): 'profiles_invalid',
                 ('P0422', 'settings version not supported here'): 'settings_version_not_supported',
                 ('P0409', 'provider profile changed'): 'profiles_already_saved',
                 ('P0422', 'read too large'): 'read_too_large',
                 # Any other refusal, or a known text under another code, is the generic failure.
                 ('P0409', 'invalid provider profile'): 'setup_failed', ('42501', 'permission denied for function'): 'setup_failed',
                 ('P0422', 'Invalid provider profile'): 'setup_failed', (None, None): 'setup_failed',
                 ('57014', 'canceling statement due to statement timeout'): 'setup_failed'}
        for (sqlstate, message), code in cases.items():
            with self.subTest(sqlstate=sqlstate, message=message):
                connection = Connection(self.installation, error=failure(sqlstate, message))
                with self.assertRaises(SetupError) as caught:
                    tool.fill(connection, self.installation, {'asha': row()})
                self.assertEqual(str(caught.exception), code)
                self.assertIsNone(caught.exception.__cause__)
                self.assertIn(('rollback',), connection.events)
                self.assertNotIn('+91', str(caught.exception))

    def test_set_up_s_own_checks_come_first(self):
        connection = Connection(self.installation, owner=False)
        with self.assertRaisesRegex(SetupError, 'setup_owner_required'):
            tool.fill(connection, self.installation, {'asha': row()})
        self.assertFalse(any(event[0] == 'profiles' for event in connection.events))
        other = project()
        other['installation_id'] = '00000000-0000-4000-8000-000000000051'
        connection = Connection(self.installation)
        with self.assertRaisesRegex(SetupError, 'setup_installation_mismatch'):
            tool.fill(connection, Installation.parse(other), {'asha': row()})
        self.assertFalse(any(event[0] == 'profiles' for event in connection.events))

    def test_the_clear_call_follows_the_commit_once_and_never_a_refusal(self):
        sp.configure(PURGE)
        sent = []
        with mock.patch.object(sp.SitePurge, 'send', lambda self, revision: sent.append(revision)):
            connection = Connection(self.installation, answer={'status': 'initialized', 'providers': 1})
            tool.fill(connection, self.installation, {'asha': row()})
            self.assertEqual(connection.events[-2:], [('statement', sp.SETTING), ('commit',)])
            self.assertEqual(sent, [REVISION])
            for error in (failure('P0409', 'provider profile changed'), failure('42501', 'owner setup required')):
                with self.assertRaises(SetupError):
                    tool.fill(Connection(self.installation, error=error), self.installation, {'asha': row()})
            # A repeat that changed nothing leaves no new revision: nothing to clear.
            tool.fill(Connection(self.installation, answer={'status': 'existing', 'providers': 1}, revision=None),
                      self.installation, {'asha': row()})
        self.assertEqual(sent, [REVISION])


class Main(unittest.TestCase):
    """The command: the release check, the file before the connection, one printed line."""

    def setUp(self):
        self.layout = Layout(self, project=project(), release=SEALED)
        (self.layout.settings / tool.FILE).write_text(json.dumps({'asha': row(), 'meera': row()}))
        self.installation = Installation.parse(project())
        self.profile = mock.Mock()
        self.profile.installation = self.installation
        self.verified, self.opened = [], []
        self.connection = Connection(self.installation, answer={'status': 'initialized', 'providers': 2})

        @contextmanager
        def migration_connection(url, installation):
            self.opened.append((url, installation))
            yield self.connection

        for target, replacement in (('appointment_system.runtime._package_root', lambda: self.layout.root),
                                    ('tools.install.package.verify', strict_verify(self.verified)),
                                    ('appointment_system.configuration.load', mock.Mock(return_value=self.profile)),
                                    ('tools.install.connections.migration_connection', migration_connection)):
            patcher = mock.patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        runtime.contained_release.cache_clear()
        self.addCleanup(runtime.contained_release.cache_clear)
        self.addCleanup(sp.configure, {})

    def main(self, environment, argv=()):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = tool.main(list(argv), environment=environment)
        return code, out.getvalue(), err.getvalue()

    def assert_failed(self, environment, code):
        status, out, err = self.main(environment)
        self.assertEqual((status, out), (1, ''))
        self.assertEqual(err.splitlines(), [json.dumps({'status': 'failed', 'code': code})])
        for leaked in (HOST, 'abs_owner', '+91980000010', 'asha@example.test', value()):
            self.assertNotIn(leaked, err)

    def test_a_sealed_release_fills_the_rows_and_prints_one_line(self):
        status, out, err = self.main(dict(ENVIRONMENT))
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(out.splitlines(), [json.dumps({'project': project()['project_id'], 'action': 'initialize-profiles',
                                                        'status': 'initialized', 'providers': 2}, sort_keys=True)])
        self.assertEqual(self.verified, [(self.layout.root, False)])
        self.assertEqual(self.opened, [(URL, self.installation)])
        self.assertIn(('profiles', {'asha': row(), 'meera': row()}), self.connection.events)
        for leaked in (HOST, URL, '+91'):
            self.assertNotIn(leaked, out)
        self.connection.answer = {'status': 'existing', 'providers': 2}
        status, out, err = self.main(dict(ENVIRONMENT))
        self.assertEqual(json.loads(out)['status'], 'existing')

    def test_without_the_value_the_development_build_is_refused_by_the_strict_check(self):
        self.layout.release('2.0.0-dev.4')
        self.assert_failed({'BOOKING_MIGRATION_DATABASE_URL': URL}, 'setup_failed')
        self.assertEqual(self.verified, [(self.layout.root, False)])
        self.assertEqual(self.opened, [])

    def test_a_sealed_release_without_the_value_runs_as_before(self):
        self.layout.release('2.0.0-rc.4')
        status, out, err = self.main({'BOOKING_MIGRATION_DATABASE_URL': URL})
        self.assertEqual(status, 0, err)
        self.assertEqual(self.verified, [(self.layout.root, False)])

    def test_every_form_of_the_value_is_refused_before_the_file_or_a_connection(self):
        cases = dict({name: {NAME: item, 'BOOKING_MIGRATION_DATABASE_URL': URL} for name, item in FORMS.items()},
                     **{'another host': {NAME: value(), 'BOOKING_MIGRATION_DATABASE_URL':
                                         'postgresql://abs_owner@other.example.test/postgres'},
                        'no address': {NAME: value()},
                        'another origin': {NAME: value(origin='https://other.example.test'),
                                           'BOOKING_MIGRATION_DATABASE_URL': URL}})
        for release in ('2.0.0-dev.4', SEALED):
            for name, environment in cases.items():
                with self.subTest(release=release, case=name):
                    self.layout.release(release)
                    with mock.patch.object(tool, 'profiles', side_effect=AssertionError('the file is read first')):
                        self.assert_failed(environment, 'setup_development_hosting_refused')
        self.assertEqual((self.verified, self.opened), ([], []))

    def test_the_file_is_checked_before_any_connection(self):
        environment = dict(ENVIRONMENT)
        (self.layout.settings / tool.FILE).write_text('{"Asha": {}}')
        self.assert_failed(environment, 'profiles_invalid')
        (self.layout.settings / tool.FILE).unlink()
        self.assert_failed(environment, 'profiles_file_missing')
        self.assertEqual(self.opened, [])

    def test_each_refusal_reaches_the_operator_as_its_code(self):
        environment = dict(ENVIRONMENT)
        for (sqlstate, message), code in tool.REFUSALS.items():
            with self.subTest(code=code):
                self.connection.error = failure(sqlstate, message)
                self.assert_failed(environment, code)
        self.connection.error = failure('XX000', 'internal error')
        self.assert_failed(environment, 'setup_failed')

    def test_an_answer_of_any_other_shape_is_a_failure(self):
        environment = dict(ENVIRONMENT)
        for answer in (None, [], {'status': 'initialized'}, {'status': 'initialized', 'providers': 2, 'extra': 1},
                       {'status': 'saved', 'providers': 2}, {'status': 'existing', 'providers': '2'},
                       {'status': 'existing', 'providers': 2.0}):
            with self.subTest(answer=answer):
                self.connection.answer = answer
                self.assert_failed(environment, 'setup_failed')

    def test_the_clear_call_is_configured_from_the_environment_and_follows_the_commit(self):
        sent = []
        environment = {**ENVIRONMENT, **PURGE}
        with mock.patch.object(sp.SitePurge, 'send', lambda self, revision: sent.append(revision)):
            status, out, err = self.main(environment)
        self.assertEqual((status, sent), (0, [REVISION]))
        self.assertEqual(sp.evidence(), {'declared': True, 'usable': True})
        for leaked in PURGE.values():
            self.assertNotIn(leaked, out + err)

    def test_an_interruption_is_cancelled_plainly_and_arguments_are_refused(self):
        with mock.patch.object(tool, 'profiles', side_effect=KeyboardInterrupt()):
            status, out, err = self.main(dict(ENVIRONMENT))
        self.assertEqual((status, out, err), (1, '', 'Setup cancelled.\n'))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            tool.main(['--provider', 'asha'], environment={})

    def test_the_value_is_read_from_the_process_environment_only_when_none_is_given(self):
        with mock.patch.dict(os.environ, {NAME: value(), 'BOOKING_MIGRATION_DATABASE_URL': URL}):
            self.assert_failed(None, 'setup_development_hosting_refused')
            self.assertEqual((self.verified, self.opened), ([], []))
            status, out, err = self.main(dict(ENVIRONMENT))
        self.assertEqual(status, 0, err)
        self.assertEqual(self.verified, [(self.layout.root, False)])


if __name__ == '__main__':
    unittest.main()
