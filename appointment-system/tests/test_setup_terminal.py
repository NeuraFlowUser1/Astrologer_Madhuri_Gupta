"""Enrolment asks nothing and prints nothing secret (2.0: no human password; contract `docs/room-plug.md` §22).

The private-terminal prompts for a company username and password are gone with the company sign-in; a failure before
the database is still redacted and opens no database.
"""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import setup


class SetupTerminal(unittest.TestCase):
    def attempt(self, failure):
        with ExitStack() as context:
            context.enter_context(patch('appointment_system.runtime.operator_release', side_effect=failure))
            database = context.enter_context(patch('tools.install.connections.migration_connection'))
            stdin = context.enter_context(patch('sys.stdin'))
            getpass = context.enter_context(patch('getpass.getpass'))
            errors = context.enter_context(redirect_stderr(io.StringIO()))
            output = context.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(setup.main(['enroll-company'], environment={}), 1)
            database.assert_not_called();getpass.assert_not_called();stdin.readline.assert_not_called()
            self.assertEqual(output.getvalue(), '')
            return errors.getvalue()

    def test_enrolment_reads_no_answer_and_redacts_an_unexpected_failure(self):
        output = self.attempt(RuntimeError('synthetic-private-secret'))
        self.assertIn('setup_failed', output);self.assertNotIn('synthetic-private-secret', output)
        self.assertIn('Setup cancelled.', self.attempt(KeyboardInterrupt()))

    def test_the_set_up_link_option_is_gone(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            setup.main(['enroll-company', '--set-up-link'], environment={})
