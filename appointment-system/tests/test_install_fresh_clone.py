"""Chunk 04 D5 (RD-86): a website published from its own public repository is installed from a fresh clone of that
repository. The tools keep their Git-root rule, and a folder that is not its own Git root (a mirror inside a bigger
repository, or no repository) is refused with a message naming the clone route. Local temporary repositories only;
no network, no account."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.install import host, move
from tools.install.package import CLONE_ROUTE, NotGitRoot, PackageError, build, install, inventory, verify
from .fixtures import installation
from .format_3_twin import business_3

RELEASE = Path(__file__).resolve().parents[1]
GIT = ['git', '-c', 'user.name=Website Maker', '-c', 'user.email=maker@example.test', '-c', 'init.defaultBranch=main']


def git(*arguments, cwd):
    subprocess.run(GIT + list(arguments), cwd=cwd, check=True, capture_output=True, timeout=60)


class FreshClone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.source = cls.root / 'release'
        for name in inventory(RELEASE):
            destination = cls.source / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(RELEASE / name, destination)
        cls.release = build(cls.source, release='2.0.0-rc.1', test_copy=True)
        cls.facts = installation()
        # The website's own public repository: its pages and its settings, and nothing else in its history.
        cls.public = cls.root / 'public-website'
        settings = cls.public / 'appointment-settings'
        settings.mkdir(parents=True)
        (cls.public / 'index.html').write_text('<!doctype html><title>Practice</title>')
        (settings / 'project.json').write_text(json.dumps(cls.facts))
        (settings / 'business-settings.json').write_text(json.dumps(business_3()))
        git('init', '-q', str(cls.public), cwd=cls.root)
        git('add', '.', cwd=cls.public)
        git('commit', '-q', '-m', 'Website pages and settings', cwd=cls.public)

    def options(self):
        return {'installation_id': self.facts['installation_id'], 'project_id': self.facts['project_id']}

    def test_an_install_in_a_fresh_clone_with_only_the_public_history_works(self):
        clone = self.root / 'fresh-clone'
        git('clone', '-q', '--no-local', str(self.public), str(clone), cwd=self.root)
        self.addCleanup(shutil.rmtree, clone, True)
        history = subprocess.run(['git', 'log', '--format=%s'], cwd=clone, capture_output=True, text=True, check=True)
        self.assertEqual(history.stdout.split('\n')[:-1], ['Website pages and settings'])
        result = install(self.source, clone, expected_root=clone, **self.options())
        self.assertEqual((result['status'], result['release_digest']), ('installed', self.release['content_digest']))
        verify(clone / 'appointment-system')
        prepared = host.prepare(clone, expected_root=clone)
        self.assertEqual(prepared['status'], 'created')
        self.assertTrue((clone / 'api/index.py').is_file())
        changed = subprocess.run(['git', 'status', '--porcelain'], cwd=clone, capture_output=True, text=True, check=True).stdout
        self.assertIn('appointment-system/', changed)
        self.assertIn('api/', changed)

    def mirror(self):
        """The website kept as a folder inside a bigger working repository."""
        working = self.root / 'working-folder'
        if not working.exists():
            working.mkdir()
            git('init', '-q', str(working), cwd=self.root)
        folder = working / 'websites' / 'practice'
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(self.public, folder, ignore=shutil.ignore_patterns('.git'))
        return folder

    def test_a_mirror_folder_is_refused_and_told_the_clone_route(self):
        folder = self.mirror()
        for call in (lambda: install(self.source, folder, expected_root=folder, **self.options()),
                     lambda: host.prepare(folder, expected_root=folder)):
            with self.assertRaises(NotGitRoot) as caught:
                call()
            self.assertIsInstance(caught.exception, PackageError)
            self.assertIn('Target is not its Git root.', str(caught.exception))
            self.assertIn('fresh clone', str(caught.exception))
            self.assertIn('From a fresh clone', str(caught.exception))
        self.assertFalse((folder / 'appointment-system').exists())
        self.assertFalse((folder / 'api').exists())

    def test_a_folder_with_no_repository_is_refused_the_same_way(self):
        bare = self.root / 'no-repository' / 'practice'
        shutil.copytree(self.public, bare, ignore=shutil.ignore_patterns('.git'))
        self.addCleanup(shutil.rmtree, bare.parent, True)
        if subprocess.run(['git', '-C', str(bare), 'rev-parse', '--show-toplevel'], capture_output=True).returncode == 0:
            self.skipTest('the temporary folder lies inside a repository on this computer')
        with self.assertRaisesRegex(NotGitRoot, 'An existing target Git root is required. Run this in a fresh clone'):
            host.prepare(bare, expected_root=bare)

    def test_each_command_line_names_the_route(self):
        folder = self.mirror()
        environment = {k: v for k, v in os.environ.items() if not k.startswith(('BOOKING_', 'PYTHON'))}
        environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='.' + os.pathsep + 'engine')
        for command in ([sys.executable, '-m', 'tools.install.host', str(folder), '--expected-root', str(folder)],
                        [sys.executable, '-m', 'tools.install.package', 'install', str(self.source), '--target', str(folder),
                         '--expected-root', str(folder), '--installation-id', self.facts['installation_id'],
                         '--project-id', self.facts['project_id']]):
            done = subprocess.run(command, cwd=RELEASE, env=environment, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn('refused', done.stderr)
            self.assertIn(CLONE_ROUTE, done.stderr)
            self.assertNotIn('Traceback', done.stderr)
        operator = self.root / 'operator'
        operator.mkdir(exist_ok=True)
        (operator / 'names.json').write_text('["Example Team"]')
        (operator / 'facts.json').write_text('{}')
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            code = move.main([str(folder), '--expected-root', str(folder), '--operator-folder', str(operator),
                              '--facts', str(operator / 'facts.json'), '--names', str(operator / 'names.json'),
                              '--provider-login', 'provider_login'], environment={})
        self.assertEqual(code, 1)
        answer = json.loads(printed.getvalue())
        self.assertEqual((answer['status'], answer['code']), ('failed', 'move_not_git_root'))
        self.assertIn('fresh clone', answer['next'])
        self.assertIn('docs/move-from-1x.md', answer['next'])


if __name__ == '__main__':
    unittest.main()
