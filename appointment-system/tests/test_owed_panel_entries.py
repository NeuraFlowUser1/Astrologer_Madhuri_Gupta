"""Tests owed by the booking panel register (BP G1, G2, A7 and K6's fall-back log line; chunk 03, lane T2).
No database, no network.

G1: the guarded `ENTRY` (`api/index.py`) — a copy that cannot load answers the plain ASGI 503
(`temporarily_unavailable`, `Content-Length`, `no-store`, `no-referrer`, `nosniff`) on every path and completes the
server's lifespan; `app` is bound by one plain statement; a missing, linked or changed package, a development build,
and any package given D-116's value (refused in every form since 2.0.0-rc.2, RD-72) → 503. K6 (review (b)): its one log line carries only the stage and the class name. G2: `api/openings.py` is byte for
byte `api/public-read.py`; `ENTRIES`, `prepare`'s `openings_entry`, `source.py`'s `REQUIRED` and the website file
list. A7: the installed copy carries the session's new files and `release.json`'s inventory names them.
"""
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.install import host, source
from tools.install.package import PackageError, build, install, verify
from .fixtures import installation
from .format_3_twin import business_3
from . import test_host_source

RELEASE = Path(__file__).resolve().parents[1]
UNAVAILABLE = b'{"code": "temporarily_unavailable", "message": "We cannot complete this request right now. Please try again shortly."}'
SECRETS = {'BOOKING_SITE_PURGE_KEY': 'synthetic.purge-key-value', 'BOOKING_SITE_PURGE_URL': 'https://hidden.example.test/x',
           'BOOKING_MIGRATION_DATABASE_URL': 'postgresql://owner:synthetic.pw@db.example.test/postgres'}
# D-116's value in its old shape, naming another installation; since 2.0.0-rc.2 every value is refused.
FOREIGN = json.dumps({'installation_id': '00000000-0000-4000-8000-000000000041', 'origin': 'https://foreign.example.test',
                      'database_host': 'foreign-db.example.test', 'until': 'sealed-release'})
# The files session 2.3 added to the package (register A7), less D-116's module, which 2.0.0-rc.2 removed (RD-72).
NEW_FILES = ('tools/initialize_profiles.py', 'engine/appointment_system/migrations/057_format_3_initial_profiles.sql',
             'engine/appointment_system/site_purge.py',
             'hosting/site-purge.mjs', 'browser/booking/format-3.mjs', 'browser/booking/format-3-phone-code.mjs',
             'browser/booking/format-3-lookup.mjs', 'browser/enquiry/interest.mjs')
# The smallest package that imports the entry's own modules (the guard needs nothing else to answer).
MINIMAL = ('engine/appointment_system/__init__.py', 'engine/appointment_system/runtime.py',
           'tools/__init__.py', 'tools/install/__init__.py', 'tools/install/package.py')

CHILD = r'''import asyncio,importlib.util,json,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location("guarded_entry",Path(sys.argv[1]))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
sent=[]
async def drive():
    lifespan=[{"type":"lifespan.startup"},{"type":"lifespan.shutdown"}]
    async def receive_lifespan():return lifespan.pop(0)
    async def record(message):
        sent.append({key:(value.decode() if isinstance(value,bytes) else [[a.decode(),b.decode()] for a,b in value] if key=="headers" else value)
                     for key,value in message.items()})
    await module.app({"type":"lifespan"},receive_lifespan,record)
    for method,path in (("GET","/api/health"),("POST","/api/checkout"),("GET","/booking")):
        async def receive():return {"type":"http.request","body":b"","more_body":False}
        await module.app({"type":"http","method":method,"path":path,"headers":[]},receive,record)
asyncio.run(drive())
print(json.dumps({"fallback":module.app is module.unavailable,"sent":sent}))
'''


class GuardedEntry(unittest.TestCase):
    """G1 and K6: the booking application's entry in its own process."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='owed-panel-entry-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / 'client'
        (self.project / 'api').mkdir(parents=True)
        (self.project / 'api/index.py').write_text(host.ENTRY)
        settings = self.project / 'appointment-settings'
        settings.mkdir()
        facts = installation()
        facts['environment'] = 'production'
        (settings / 'project.json').write_text(json.dumps(facts))

    def package(self, release, *, test_copy=False):
        package = self.project / 'appointment-system'
        for name in MINIMAL:
            destination = package / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(RELEASE / name, destination)
        (package / 'engine/appointment_system/application.py').write_text('SYNTHETIC=1\n')
        (package / 'requirements.txt').write_text('synthetic-package==1\n')
        build(package, release=release, test_copy=test_copy)
        return package

    def run_entry(self, path, extra):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ('PYTHONPATH', 'PYTHONHOME') and not key.startswith(('BOOKING_', 'PG', 'VERCEL'))}
        environment.update(PYTHONDONTWRITEBYTECODE='1', VERCEL='1', VERCEL_ENV='production', **SECRETS, **extra)
        reply = subprocess.run([sys.executable, '-c', CHILD, str(path)], cwd=self.root, env=environment,
                               capture_output=True, text=True, timeout=120)
        self.assertEqual(reply.returncode, 0, reply.stderr[-3000:])
        return json.loads(reply.stdout), reply.stderr

    def assert_unavailable(self, path, stage, kind, **extra):
        answer, log = self.run_entry(path, extra)
        self.assertTrue(answer['fallback'])
        headers = [['content-type', 'application/json'], ['content-length', str(len(UNAVAILABLE))],
                   ['cache-control', 'no-store'], ['referrer-policy', 'no-referrer'], ['x-content-type-options', 'nosniff']]
        response = [{'type': 'http.response.start', 'status': 503, 'headers': headers},
                    {'type': 'http.response.body', 'body': UNAVAILABLE.decode()}]
        self.assertEqual(answer['sent'], [{'type': 'lifespan.startup.complete'}, {'type': 'lifespan.shutdown.complete'}]
                         + response * 3)
        # K6: one line, the stage and the kind of failure only.
        self.assertEqual(log.splitlines(), ['appointment-system: the booking application is unavailable (' + stage + '): ' + kind])
        for leaked in list(SECRETS.values()) + list(extra.values()) + [str(self.root), 'example.test', 'synthetic']:
            self.assertNotIn(leaked, log)

    def test_a_missing_package_answers_503(self):
        self.assert_unavailable(self.project / 'api/index.py', 'import', 'ModuleNotFoundError')

    def test_a_development_build_answers_503(self):
        self.package('2.0.0-dev.1')
        self.assert_unavailable(self.project / 'api/index.py', 'start', 'PackageError')

    def test_a_development_build_with_a_value_for_another_installation_answers_503(self):
        self.package('2.0.0-dev.1')
        self.assert_unavailable(self.project / 'api/index.py', 'start', 'DevelopmentHostingRefused',
                                BOOKING_DEVELOPMENT_HOSTING=FOREIGN)

    def test_a_development_build_with_its_own_installation_s_value_answers_503(self):
        # The value D-116's rule 1 once accepted (this installation, on Vercel's production) is refused too.
        facts = installation()
        own = json.dumps({'installation_id': facts['installation_id'], 'origin': facts['origin'],
                          'database_host': facts['database_targets']['web']['host'], 'until': 'sealed-release'})
        self.package('2.0.0-dev.1')
        self.assert_unavailable(self.project / 'api/index.py', 'start', 'DevelopmentHostingRefused',
                                BOOKING_DEVELOPMENT_HOSTING=own)

    def test_a_sealed_package_with_the_value_answers_503(self):
        self.package('2.0.0-rc.1', test_copy=True)
        self.assert_unavailable(self.project / 'api/index.py', 'start', 'DevelopmentHostingRefused',
                                BOOKING_DEVELOPMENT_HOSTING=FOREIGN)

    def test_a_changed_package_answers_503(self):
        package = self.package('2.0.0-rc.1', test_copy=True)
        (package / 'engine/appointment_system/application.py').write_text('CHANGED=1\n')
        self.assert_unavailable(self.project / 'api/index.py', 'start', 'PackageError')

    def test_a_linked_project_folder_answers_503(self):
        linked = self.root / 'linked-client'
        linked.symlink_to(self.project, target_is_directory=True)
        self.assert_unavailable(linked / 'api/index.py', 'links', 'RuntimeError')

    def test_app_is_bound_by_one_plain_top_level_statement(self):
        for name, body in host.ENTRIES.items():
            with self.subTest(name=name):
                tree = ast.parse(body)
                plain = [node for node in tree.body if isinstance(node, ast.Assign)
                         and [type(target) for target in node.targets] == [ast.Name] and node.targets[0].id == 'app']
                self.assertEqual([ast.unparse(node) for node in plain], ['app = _load()'])
                nested = [node for node in tree.body if not isinstance(node, (ast.Assign, ast.FunctionDef, ast.AsyncFunctionDef))
                          and any(isinstance(inner, ast.Name) and inner.id == 'app' and isinstance(inner.ctx, ast.Store)
                                  for inner in ast.walk(node))]
                self.assertEqual(nested, [])
        # The fall-back needs only the standard library: no import outside it at the entry's top level.
        imported = {alias.name for node in ast.parse(host.ENTRY).body if isinstance(node, (ast.Import, ast.ImportFrom))
                    for alias in node.names} | {node.module for node in ast.parse(host.ENTRY).body if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported - {None}, {'os', 'sys', 'pathlib', 'Path'})

    def test_the_log_line_prints_the_class_never_the_message(self):
        for body in (host.ENTRY, host.PUBLIC_READ_ENTRY):
            handler = [node for node in ast.walk(ast.parse(body)) if isinstance(node, ast.ExceptHandler)]
            self.assertEqual(len(handler), 1)
            printed = [ast.unparse(node) for node in ast.walk(handler[0]) if isinstance(node, ast.Call)
                       and getattr(node.func, 'id', None) == 'print']
            self.assertEqual(len(printed), 1)
            self.assertIn('type(error).__name__', printed[0])
            self.assertNotIn('str(error)', printed[0])
            self.assertNotIn('error.args', printed[0])
            self.assertNotIn('environ', printed[0])


class OpeningsEntry(unittest.TestCase):
    """G2: the third entry."""

    def test_the_openings_entry_is_the_public_read_entry_byte_for_byte(self):
        self.assertEqual(list(host.ENTRIES), ['index.py', 'public-read.py', 'openings.py'])
        self.assertEqual(host.ENTRIES['openings.py'].encode(), host.ENTRIES['public-read.py'].encode())
        self.assertEqual(host.ENTRIES['public-read.py'], host.PUBLIC_READ_ENTRY)
        self.assertEqual(host.ENTRIES['index.py'], host.ENTRY)
        self.assertIn('api/openings.py', source.REQUIRED)
        self.assertTrue({'api/index.py', 'api/public-read.py', 'api/openings.py'} <= source.REQUIRED)


class OpeningsPrepared(unittest.TestCase):
    """G2 with the installer's and the export's real fixture (`test_host_source.HostingSource`)."""

    setUp = test_host_source.HostingSource.setUp
    save = test_host_source.HostingSource.save
    run_export = test_host_source.HostingSource.run_export

    def test_prepare_writes_all_three_and_names_the_openings_entry(self):
        api = self.project / 'api'
        self.assertEqual((api / 'openings.py').read_bytes(), (api / 'public-read.py').read_bytes())
        answer = host.prepare(self.project, expected_root=self.project)
        self.assertEqual(answer['status'], 'existing')
        self.assertEqual((answer['entry'], answer['public_read_entry'], answer['openings_entry']),
                         ('api/index.py', 'api/public-read.py', 'api/openings.py'))
        (api / 'openings.py').unlink()
        self.assertEqual(host.prepare(self.project, expected_root=self.project)['status'], 'created')
        self.assertEqual((api / 'openings.py').read_text(), host.PUBLIC_READ_ENTRY)

    def test_an_edited_openings_entry_is_refused_before_anything_is_written(self):
        api = self.project / 'api'
        (api / 'openings.py').write_text('import the_booking_application\n')
        (api / 'index.py').unlink()
        with self.assertRaisesRegex(PackageError, 'existing host entry point'):
            host.prepare(self.project, expected_root=self.project)
        self.assertFalse((api / 'index.py').exists())
        self.assertEqual((api / 'openings.py').read_text(), 'import the_booking_application\n')

    def test_the_export_carries_the_openings_entry_and_refuses_one_edited_or_missing(self):
        report = self.run_export()
        exported = Path(report['destination'])
        self.assertEqual((exported / 'api/openings.py').read_bytes(), host.PUBLIC_READ_ENTRY.encode())
        listed = [item['path'] for item in json.loads(Path(report['manifest']).read_text())['files']]
        self.assertIn('api/openings.py', listed)
        shutil.rmtree(exported)
        Path(report['manifest']).unlink()
        self.created.clear()
        openings = self.project / 'api/openings.py'
        openings.write_text(host.PUBLIC_READ_ENTRY + '\n')
        with self.assertRaisesRegex(PackageError, 'contained engine'):
            self.run_export()
        openings.unlink()
        with self.assertRaises(PackageError):
            self.run_export()
        openings.write_text(host.PUBLIC_READ_ENTRY)
        self.names.remove('api/openings.py')
        self.save()
        with self.assertRaisesRegex(PackageError, 'incomplete'):
            self.run_export()
        self.assertEqual(self.created, [])


class InstalledCopy(unittest.TestCase):
    """A7: the release inventory names the new files, and an installed copy carries them byte for byte."""

    def test_the_release_inventory_names_every_new_file_with_its_identity(self):
        manifest = json.loads((RELEASE / 'release.json').read_text())
        for name in NEW_FILES:
            with self.subTest(name=name):
                self.assertIn(name, manifest['files'])
                data = (RELEASE / name).read_bytes()
                self.assertEqual(manifest['files'][name], {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)})
        # 2.0.0-rc.2 (RD-72): D-116's module left the package.
        self.assertNotIn('engine/appointment_system/development_hosting.py', manifest['files'])

    def test_an_installed_copy_carries_the_new_files(self):
        listed = json.loads((RELEASE / 'release.json').read_text())['files']
        with tempfile.TemporaryDirectory(prefix='owed-panel-installed-') as temporary:
            root = Path(temporary).resolve()
            master = root / 'master'
            for name in listed:
                destination = master / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(RELEASE / name, destination)
            release = build(master, release='2.0.0-rc.1', test_copy=True)
            project = root / 'client'
            project.mkdir()
            subprocess.run(['git', 'init', '-q', str(project)], check=True, timeout=30)
            settings = project / 'appointment-settings'
            settings.mkdir()
            (settings / 'project.json').write_text(json.dumps(installation()))
            # Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads a format 3 document only, so the installed copy gets one.
            (settings / 'business-settings.json').write_text(json.dumps(business_3()))
            report = install(master, project, expected_root=project, installation_id=installation()['installation_id'],
                             project_id=installation()['project_id'])
            self.assertEqual(report['status'], 'installed')
            installed = project / 'appointment-system'
            copied = verify(installed)
            self.assertEqual(copied['content_digest'], release['content_digest'])
            for name in NEW_FILES:
                with self.subTest(name=name):
                    self.assertEqual((installed / name).read_bytes(), (RELEASE / name).read_bytes())
                    self.assertIn(name, copied['files'])
            self.assertEqual(set(copied['files']), set(listed))


if __name__ == '__main__':
    unittest.main()
