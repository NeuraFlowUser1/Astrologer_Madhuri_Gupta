"""Chunk 03 lane T4 (plan section 9, whole-file coverage): `tools/install/move.py`'s later steps without a database.

What `test_move_tool` leaves (the whole move on real 1.x databases is lane X's proof, on its own targets): a move
resumed after step 1 runs steps 2 to 4 in order and stops where it is asked, the 1.x backup taken with the 1.x
package; step 2 refuses once the package in the project is no longer the 1.x one; a swap left half-staged is staged
again from the start; step 6 converts when the saved document is still the 1.x one, and refuses when it changed; step
7 backs up with this release's package; step 8 writes the report, its Markdown and the names search beside the
journal; the command run as a program exits with its code. The databases are `test_move_tool.Fake` scripts.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools.install import move as tool
from tools.install.move import MoveError
from tools.install.package import canonical
from .test_move_tool import FIXTURE, OLDER, Fake, rules, tiny_release


class Backups:
    """`Wiring.backup`: records each call, answers the evidence a verified backup would."""

    def __init__(self):
        self.calls = []

    def __call__(self, stage, package, folder):
        self.calls.append((stage, Path(package), Path(folder)))
        return {'stage': stage, 'verified': True}


class Adoption(unittest.TestCase):
    """Chunk 04 A3: who adopts the 1.x installation's one payment account at step 6."""

    @staticmethod
    def conversion(*payments):
        return {'document': {'providers': [{'id': 'person-%d' % n, 'payment': payment}
                                           for n, payment in enumerate(payments)]}}

    def test_the_website_adopts_it_once_when_its_providers_share_it(self):
        note = {'en': 'Pay at the desk.'}
        shared = {'online': True, 'direct': True, 'account': 'website', 'direct_note': note}
        self.assertEqual(tool._adopt(self.conversion(shared, dict(shared))), ['*'])
        # The converter gives every provider the same account; a mixed document still adopts each holder once.
        self.assertEqual(tool._adopt(self.conversion(shared, {'online': True, 'direct_note': note}, dict(shared))),
                         ['*', 'person-1'])

    def test_each_provider_paid_online_into_her_own_account_adopts_it_and_a_direct_one_nothing(self):
        note = {'en': 'Pay at the desk.'}
        self.assertEqual(tool._adopt(self.conversion({'online': True, 'direct_note': note},
                                                     {'online': False, 'direct_note': note})), ['person-0'])
        self.assertEqual(tool._adopt(self.conversion({'online': False, 'account': 'website', 'direct_note': note})), [])

    def test_step_6_adopts_the_clinic_s_account_as_the_website_s(self):
        from tools.format3.convert import convert
        fixture = json.loads((FIXTURE.parent / 'clinic.json').read_text())
        made = convert(fixture['saved'], fixture['installation'], fixture['facts'], counts=fixture['counts'],
                       provider_login=fixture['provider_login'])
        conversion = {'document': made.document, 'profiles': made.profiles, 'pack': made.pack,
                      'stored_before': {}, 'stored_after': {}}
        maintenance = Fake([('operator_replace_installation', ({'installation_id': 'x', 'replaced': True},)),
                            ('operator_number_open_bookings', ({'numbered': 0},)), ('operator_', ({'saved': True},))])
        recorded = []
        execute = maintenance.execute
        maintenance.execute = lambda statement, parameters=None: recorded.append((statement, parameters)) or execute(
            statement, parameters)
        answer = tool._convert(maintenance, conversion, '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', tool._adopt(conversion))
        self.assertEqual([parameters for statement, parameters in recorded if 'operator_adopt_site_account' in statement],
                         [('*',)])
        self.assertIn('account:*', answer['saved'])


@unittest.skipUnless((OLDER / 'release.json').is_file(), 'The 1.x release beside this one is required.')
class LaterSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='move-later-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        cls.source = cls.folder / 'release'
        cls.release = tiny_release(cls.source)
        fixture = json.loads(FIXTURE.read_text())
        from .fixtures import installation
        cls.saved, cls.stored, cls.facts = fixture['saved'], installation(), fixture['facts']

    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix='website-', dir=self.folder))
        manifest = json.loads((OLDER / 'release.json').read_text())
        for item in list(manifest['files']) + ['release.json']:
            target = self.project / 'appointment-system' / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(OLDER / item, target)
        (self.project / 'appointment-settings').mkdir()
        (self.project / 'appointment-settings/project.json').write_text(json.dumps(self.stored))
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.operator = Path(tempfile.mkdtemp(prefix='operator-', dir=self.folder))
        (self.operator / 'facts.json').write_text(json.dumps(self.facts))
        self.backups = Backups()
        self.connection = Fake(rules(self.saved, self.stored))

    def wiring(self, maintenance=None):
        @contextmanager
        def owner():
            yield self.connection
        return tool.Wiring(owner, maintenance, self.backups)

    def run_move(self, stop_after):
        return tool.move(self.project, expected_root=self.project, source=self.source, operator=self.operator,
                         facts=self.operator / 'facts.json', names=['synthetic-team-name'], provider_login='abs_provider',
                         wiring=self.wiring(), environment={'BOOKING_TEAM_EMAIL': 'agency@example.test'},
                         stop_after=stop_after)

    def conversion(self):
        return json.loads((self.operator / 'conversion.json').read_text())

    def test_a_resumed_move_runs_the_next_steps_in_order_and_stops_where_asked(self):
        self.assertEqual(list(self.run_move('backed_up')['steps']), ['checked', 'backed_up'])
        self.assertEqual(self.backups.calls, [('1.x', self.project / 'appointment-system', self.operator)])
        journal = self.run_move('settings_written')
        self.assertEqual(set(journal['steps']), {'checked', 'backed_up', 'swapped', 'settings_written'})
        self.assertEqual(journal['steps']['swapped'], {'rollback': journal['rollback'], 'release': self.release['content_digest']})
        self.assertEqual(json.loads((self.project / 'appointment-system/release.json').read_text())['content_digest'],
                         self.release['content_digest'])
        self.assertTrue((self.project / journal['rollback'] / 'release.json').is_file())
        self.assertEqual(json.loads((self.project / 'appointment-settings/business-settings.json').read_text()),
                         self.conversion()['document'])
        self.assertEqual(len(self.backups.calls), 1, 'step 2 is not repeated on a resume')
        on_disk = json.loads((self.operator / tool.JOURNAL).read_text())
        self.assertEqual(on_disk['steps'], journal['steps'])

    def test_the_1x_backup_refuses_once_the_package_is_no_longer_the_1x_one(self):
        journal = self.run_move('swapped')
        with self.assertRaisesRegex(MoveError, '^move_release_not_accepted$'):
            tool._step('backed_up', self.project, self.source, self.release, self.operator, journal, self.conversion(),
                       None, self.wiring())
        self.assertEqual(len(self.backups.calls), 1)

    def test_a_half_staged_swap_is_staged_again_from_the_start(self):
        journal = self.run_move('backed_up')
        staged = self.project / ('.appointment-stage-move-' + journal['move_id'][:8])
        (staged / 'engine').mkdir(parents=True)
        (staged / 'engine/left-over.py').write_text('"""From an interrupted swap."""\n')
        self.assertIn('swapped', self.run_move('swapped')['steps'])
        self.assertFalse(staged.exists())
        self.assertFalse((self.project / 'appointment-system/engine/left-over.py').exists())

    def test_step_6_converts_a_saved_1x_document_and_refuses_a_changed_one(self):
        self.run_move('checked')
        conversion = self.conversion()
        maintenance = Fake([('operator_replace_installation', ({'installation_id': 'x', 'replaced': True},)),
                            ('operator_number_open_bookings', ({'numbered': 1},)), ('operator_', ({'saved': True},))])

        @contextmanager
        def maintain():
            yield maintenance
        self.connection = Fake([('release_digest FROM', ('e' * 64,)), ('current_business', (self.saved,)),
                                ('booking_number IS NOT NULL', (0,))])
        journal = {'move_id': '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a'}
        answer = tool._step('converted', self.project, self.source, self.release, self.operator, journal, conversion,
                            None, self.wiring(maintain))
        self.assertEqual((answer['worker'], answer['installation'], answer['numbered']), ('bound', 'replaced', 1))
        adopted = [s for s in maintenance.statements if 'operator_adopt_site_account' in s]
        self.assertEqual(len(adopted), len([p for p in conversion['document']['providers'] if p['payment']['online']]))
        self.connection = Fake([('release_digest FROM', ('e' * 64,)),
                                ('current_business', (dict(self.saved, notice_minutes=self.saved['notice_minutes'] + 5),)),
                                ('booking_number IS NOT NULL', (0,))])
        maintenance.statements.clear()
        with self.assertRaisesRegex(MoveError, '^move_saved_settings_changed$'):
            tool._step('converted', self.project, self.source, self.release, self.operator, journal, conversion, None,
                       self.wiring(maintain))
        self.assertEqual(maintenance.statements, [])

    def test_steps_7_and_8_back_up_this_release_and_write_the_report(self):
        self.run_move('checked')
        conversion = self.conversion()
        journal = {'move_id': '7d1b4a2c-9e3f-4d6a-8b5c-1f2e3d4c5b6a', 'steps': {'converted': {'numbered': 3}}}
        evidence = tool._step('backed_up_2', self.project, self.source, self.release, self.operator, journal, conversion,
                              None, self.wiring())
        self.assertEqual(evidence, {'stage': '2.0', 'verified': True})
        self.assertEqual(self.backups.calls[-1], ('2.0', self.project / 'appointment-system', self.operator))
        answer = tool._step('reported', self.project, self.source, self.release, self.operator, journal, conversion,
                            None, self.wiring())
        report = json.loads((self.operator / 'conversion-report.json').read_text())
        self.assertEqual(report, dict(conversion['report'], numbered_bookings=3))
        self.assertEqual(answer, {'report_sha256': hashlib.sha256(canonical(report)).hexdigest()})
        self.assertTrue((self.operator / 'conversion-report.md').read_text().endswith(
            '## Booking numbers\n\nOpen bookings given a booking number at step 6: 3.\n'))
        self.assertEqual(json.loads((self.operator / 'names-search.json').read_text()),
                         {'written': {}, 'inputs_1x': conversion['names_in_1x_inputs']})


class Program(unittest.TestCase):
    def test_run_as_a_program_it_exits_with_the_commands_code(self):
        folder = Path(tempfile.mkdtemp(prefix='move-program-'))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / 'names.json').write_text('"not a list"')
        arguments = ['move', str(folder / 'website'), '--expected-root', str(folder / 'website'), '--operator-folder',
                     str(folder), '--facts', str(folder / 'facts.json'), '--names', str(folder / 'names.json'),
                     '--provider-login', 'abs_provider']
        with mock.patch.object(sys, 'argv', arguments), mock.patch('sys.stderr') as error, \
                self.assertRaises(SystemExit) as caught:
            runpy.run_module('tools.install.move', run_name='__main__')
        self.assertEqual(caught.exception.code, 1)
        self.assertIn('move_names_invalid', ''.join(call.args[0] for call in error.write.call_args_list))


if __name__ == '__main__':
    unittest.main()
