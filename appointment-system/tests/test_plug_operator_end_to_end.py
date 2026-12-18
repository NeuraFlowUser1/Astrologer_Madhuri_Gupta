"""The operator tool end to end (contract `docs/room-plug.md` §22, §23; plan chunk 01 §19.4), all invented.

`tools/plug.py` runs its real steps (`plug.run`, `Steps` and its database functions) over a real psycopg connection of
the maintenance login on the owned target; the same website answers the room through the plug
(`test_plug_end_to_end.Website`). Only the connection opener is test-only (the real one reads a contained release's
settings and needs TLS), and the worker's ring is a pretend worker that records each ring. People, their keys and their
passwords live only in the room (RD-48): the tool adds and removes nobody.
"""
from contextlib import contextmanager
import io
import json
import time
from unittest import mock

import psycopg

from tools import plug
from .test_plug_end_to_end import Person, Session, Website

MAINTENANCE = 'abs_maintenance'


class Terminal(io.StringIO):
    """The operator at a terminal, typing what the tool asks for."""

    def isatty(self):
        return True


class Operator(Website):
    def setUp(self):
        super().setUp()
        self.rings = []

    @contextmanager
    def site(self, source):
        with psycopg.connect(host=self.db.native_socket(), dbname='postgres', user=MAINTENANCE,
                             autocommit=True) as connection:
            yield connection, 'example-practice'

    def wake(self, source):
        self.rings.append(source.get(plug.WAKE_KEY))
        return 'sent'

    def step(self, *argv, typed=None, stdin=None, address=None, status=0):
        """One step of the tool; answers its JSON lines (stdout, then stderr)."""
        out, err = io.StringIO(), io.StringIO()
        terminal = Terminal(typed or '')
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err), mock.patch('sys.stdin', terminal):
            code = plug.run(plug.parser().parse_args(list(argv)), {plug.WAKE_KEY: 'synthetic-wake-key'},
                            site=self.site, wake=self.wake, stdin=stdin,
                            **({'address': address} if address else {}))
        self.assertEqual(code, status, err.getvalue())
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')]
        return lines + [json.loads(line) for line in err.getvalue().splitlines() if line.startswith('{')]

    def test_the_operator_switches_booking_off_shuts_and_reopens(self):
        master = Person('master')
        team = Session(master)
        self.assertEqual(self.ok(team, 'fees.read')['settings']['version'], 3)
        status = self.step('status')[0]
        self.assertEqual((status['shut'], status['leases_alive'], status['rotation']), (False, 1, 'not_needed'))
        self.assertNotIn(master.sub, json.dumps(status))

        # The emergency booking switch-off: the engine's own switch with the actor `operator`, then the worker rung.
        off = self.step('booking-off', '--reason', 'Emergency stop by the operator')[0]
        self.assertEqual((off['code'], off['requested_enabled'], off['ring']), ('switched', False, 'sent'))
        self.assertEqual(self.rings, ['synthetic-wake-key'])
        self.assertEqual(self.ok(team, 'plug.hello')['booking'], {'enabled': False})
        again = self.step('booking-off', '--reason', 'Emergency stop by the operator', '--operation',
                          off['operation_id'])[0]
        self.assertEqual(again['operation_id'], off['operation_id'])
        on = self.step('booking-on')[0]
        self.assertTrue(on['requested_enabled'])
        self.assertEqual(len(self.rings), 3)

        # Shut: every request answers `plug_shut` and every lease ends. Reopening waits for the room's signing key
        # to be rotated (the website, redeployed with only the new key, answers a request), and every room session
        # begun before the shut must sign in again (security review H2).
        self.assertEqual(self.step('shut', '--reason', 'Shut by the operator')[0]['code'], 'shut')
        status = self.step('status')[0]
        self.assertEqual((status['shut'], status['shut_by'], status['rotation']), (True, 'operator', 'required'))
        self.refused(team, 'plug.hello', code='plug_shut', status=403)
        self.assertEqual(self.count('plug_leases', 'ended_at IS NULL'), 0)
        with self.assertRaises(plug.PlugToolError) as caught:
            self.step('reopen')
        self.assertEqual(caught.exception.code, 'plug_rotation_required')
        self.rotate()
        self.refused(team, 'plug.hello', code='plug_shut', status=403)
        self.assertEqual(self.step('status')[0]['rotation'], 'recorded')
        self.assertEqual(self.step('reopen')[0]['code'], 'reopened')
        self.assertFalse(self.step('status')[0]['shut'])
        self.refused(team, 'fees.read', code='sign_in_required', status=403)
        time.sleep(1)
        team = Session(master, started=0)
        self.assertEqual(self.ok(team, 'fees.read')['settings']['version'], 3)

        # `shut --all` over the operator store's addresses from a pipe: each website tried, a failure reported.
        @contextmanager
        def address(value):
            if value != 'website-one':
                raise plug.PlugToolError('plug_connection_unavailable')
            with self.site({}) as opened:
                yield opened
        lines = self.step('shut', '--all', '--reason', 'Shut every website', stdin=io.StringIO('website-one\nwebsite-two\n'),
                          address=address, status=1)
        self.assertEqual([(line['site'], line.get('code')) for line in lines],
                         [(1, 'shut'), (2, 'plug_connection_unavailable')])
        self.refused(team, 'plug.hello', code='plug_shut', status=403)
        self.rotate()
        self.refused(team, 'plug.hello', code='plug_shut', status=403)
        self.assertEqual(self.step('reopen')[0]['code'], 'reopened')
        time.sleep(1)
        self.assertEqual(self.ok(Session(master, started=0), 'fees.read')['settings']['version'], 3)
