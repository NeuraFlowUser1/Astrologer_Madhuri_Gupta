"""The names search (`tools/checks/public_names.py`, RD-41, RD-62, RD-73), with a synthetic neutral names list.

Always run, with no database and no private list: a throwaway sealed copy of a tiny package is searched for invented
names; an exact exception passes, a planted name fails (the deliberate break), a stale exception fails, a full folder
location fails, the lists are read strictly, and the move tool uses this one implementation. The real list and its
exceptions are kept outside the package (the seal runs the command with them).
"""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from tools.checks import public_names as search
from tools.install import move
from tools.install.package import build

NAMES = '# invented names only\n\nsynthetic[\\s_-]*team\nvelvet[\\s_-]*lantern\nकाल्पनिक\n'
HEADER = 'path\tstring\tcount\truling\n'


class NamesSearch(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='public-names-'))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.package = self.folder / 'package'
        (self.package / 'engine/appointment_system').mkdir(parents=True)
        (self.package / 'engine/appointment_system/application.py').write_text('"""A synthetic engine."""\n')
        (self.package / 'docs').mkdir()
        (self.package / 'docs/guide.md').write_text('Stored id: velvet-lantern-v1.\nAgain velvet-lantern-v1 here.\n',
                                                    encoding='utf-8')
        build(self.package, release='2.0.0-rc.1', test_copy=True)
        self.names = self.write('names.txt', NAMES)
        self.allowed = self.write('allowed.tsv', HEADER + '# a stored identifier\n'
                                  'docs/guide.md\tvelvet-lantern\t2\tstored identifier (synthetic)\n')

    def write(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding='utf-8')
        return path

    def run_command(self, *extra, environment=None):
        out = io.StringIO()
        with redirect_stdout(out):
            status = search.main(['--root', str(self.package), '--allowed', str(self.allowed), *extra],
                                 environment=environment if environment is not None else {})
        return status, json.loads(out.getvalue())

    def test_a_clean_package_with_its_exact_exception_passes(self):
        status, answer = self.run_command('--names', str(self.names))
        self.assertEqual((status, answer), (0, {'status': 'clean', 'files': 3}))
        # The names file may also come from BOOKING_NAMES_FILE.
        self.assertEqual(self.run_command(environment={'BOOKING_NAMES_FILE': str(self.names)})[0], 0)

    def test_a_planted_name_fails_the_search(self):
        # The deliberate break (plan section 10): one invented name planted in a file, and in a file's path.
        (self.package / 'docs/guide.md').write_text('Stored id: velvet-lantern-v1.\nAgain velvet-lantern-v1 here.\n'
                                                    'Made by Synthetic Team.\n', encoding='utf-8')
        (self.package / 'docs/synthetic_team.md').write_text('काल्पनिक नाम\n', encoding='utf-8')
        status, answer = self.run_command('--names', str(self.names))
        self.assertEqual(status, 1)
        self.assertEqual(answer['status'], 'names_found')
        self.assertEqual(answer['problems'], [
            {'path': 'docs/guide.md', 'string': 'Synthetic Team', 'count': 1, 'allowed': 0},
            {'path': 'docs/synthetic_team.md', 'string': 'synthetic_team', 'count': 1, 'allowed': 0},
            {'path': 'docs/synthetic_team.md', 'string': 'काल्पनिक', 'count': 1, 'allowed': 0}])

    def test_a_count_that_differs_and_a_stale_exception_fail(self):
        self.write('allowed.tsv', HEADER + 'docs/guide.md\tvelvet-lantern\t1\tstored identifier (synthetic)\n'
                   'docs/gone.md\tvelvet-lantern\t1\tno longer there\n')
        status, answer = self.run_command('--names', str(self.names))
        self.assertEqual(status, 1)
        self.assertEqual(answer['problems'], [
            {'path': 'docs/guide.md', 'string': 'velvet-lantern', 'count': 2, 'allowed': 1},
            {'path': 'docs/gone.md', 'string': 'velvet-lantern', 'count': 0, 'allowed': 1}])

    def test_full_folder_locations_fail_without_any_name(self):
        for text in ('/home/someone/project', '/Users/someone/project', 'cd /mnt/d/work', 'C:\\Work\\project',
                     '"D:\\\\Work"', 'E:/Work', '\\\\wsl$\\Ubuntu', '\\\\wsl.localhost\\Ubuntu'):
            with self.subTest(text=text):
                self.assertTrue(search.hits({'a.md': text.encode()}, [re.compile(p) for p in search.LOCATIONS]))
        for text in ('relative/home/x', 'https://site.example/home/x', '\\d:\\d', 'a.b:/c', 'docs/guide.md',
                     '~/home/x', 'postgresql:/x'):
            with self.subTest(text=text):
                self.assertFalse(search.hits({'a.md': text.encode()}, [re.compile(p) for p in search.LOCATIONS]))
        (self.package / 'docs/guide.md').write_text('Stored id: velvet-lantern-v1.\nAgain velvet-lantern-v1 here.\n'
                                                    'Open /home/someone/work first.\n', encoding='utf-8')
        status, answer = self.run_command('--names', str(self.names))
        self.assertEqual((status, answer['problems'][0]['string']), (1, '/home/someone'))

    def test_overlapping_matches_join_into_one_stretch(self):
        patterns = search.load_names(self.write('two.txt', 'velvet\nvelvet[\\s-]*lantern\nlantern-v1\n'))
        self.assertEqual(search.hits({'a': b'velvet-lantern-v1 and velvet'}, patterns),
                         {('a', 'velvet-lantern-v1'): 1, ('a', 'velvet'): 1})
        self.assertEqual(search.hits({'a': b'nothing here'}, patterns), {})
        # An empty match never counts.
        self.assertEqual(search.hits({'a': b'xyz'}, [re.compile('q*')]), {})

    def test_the_lists_are_read_strictly(self):
        cases = [('names.txt', '# only a comment\n\n', '--names', 'holds no name'),
                 ('names.txt', 'velvet\n(unclosed\n', '--names', ':2: not a regular expression'),
                 ('allowed.tsv', 'wrong\theader\n', '--allowed', 'the first line must be the header'),
                 ('allowed.tsv', '', '--allowed', 'the first line must be the header'),
                 ('allowed.tsv', HEADER + 'a\tb\t0\tc\n', '--allowed', ':2: a row is'),
                 ('allowed.tsv', HEADER + 'a\tb\t1\n', '--allowed', ':2: a row is'),
                 ('allowed.tsv', HEADER + 'a\t\t1\tc\n', '--allowed', ':2: a row is'),
                 ('allowed.tsv', HEADER + 'a\tb\t1\tc\na\tb\t2\td\n', '--allowed', ':3: the same path and string twice')]
        for name, text, option, reason in cases:
            with self.subTest(name=name, text=text):
                path = self.write('case-' + name, text)
                arguments = {'--names': str(self.names), '--allowed': str(self.allowed), option: str(path)}
                out = io.StringIO()
                with redirect_stdout(out):
                    status = search.main(['--root', str(self.package), '--names', arguments['--names'],
                                          '--allowed', arguments['--allowed']], environment={})
                answer = json.loads(out.getvalue())
                self.assertEqual((status, answer['status']), (2, 'names_unreadable'))
                self.assertIn(reason, answer['reason'])
        with self.assertRaisesRegex(search.NamesError, 'cannot be read'):
            search.load_names(self.folder / 'missing.txt')
        (self.folder / 'latin1.txt').write_bytes(b'caf\xe9\n')
        with self.assertRaisesRegex(search.NamesError, 'cannot be read'):
            search.load_names(self.folder / 'latin1.txt')
        # Windows line endings are read as plain lines.
        self.assertEqual(len(search.load_allowed(self.write('crlf.tsv', HEADER.replace('\n', '\r\n') +
                                                             'a\tb\t1\tc\r\n'))), 1)

    def test_a_package_that_is_not_one_is_refused(self):
        (self.package / 'stray.bin').write_bytes(b'x')
        status, answer = self.run_command('--names', str(self.names))
        self.assertEqual((status, answer['status']), (2, 'names_unreadable'))

    def test_the_names_list_is_required(self):
        with redirect_stdout(io.StringIO()), mock.patch('sys.stderr', io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                search.main(['--root', str(self.package), '--allowed', str(self.allowed)], environment={})
        self.assertEqual(stopped.exception.code, 2)

    def test_package_files_take_release_json_only_when_it_is_a_file(self):
        self.assertIn('release.json', search.package_files(self.package))
        (self.package / 'release.json').unlink()
        self.assertNotIn('release.json', search.package_files(self.package))

    def test_the_command_line_entry(self):
        arguments = ['public_names', '--root', str(self.package), '--names', str(self.names), '--allowed',
                     str(self.allowed)]
        with mock.patch.object(sys, 'argv', arguments), redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module('tools.checks.public_names', run_name='__main__')
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(json.loads(out.getvalue())['status'], 'clean')
        # main() reads the process environment when none is given.
        with mock.patch.dict('os.environ', {'BOOKING_NAMES_FILE': str(self.names)}), redirect_stdout(io.StringIO()):
            self.assertEqual(search.main(['--root', str(self.package), '--allowed', str(self.allowed)]), 0)

    def test_the_move_tool_uses_this_one_implementation(self):
        self.assertIs(move.names_search, search.names_search)
        files = {'a.json': b'{\n "x": "Velvet Lantern"\n}\n', 'b.json': b'nothing\n'}
        self.assertEqual(search.names_search(files, search.load_names(self.names)), {'a.json': [2]})


if __name__ == '__main__':
    unittest.main()
