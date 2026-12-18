"""A version under construction carries a development seal that no product entry point accepts."""
from contextlib import redirect_stderr,redirect_stdout
from io import StringIO
import hashlib,json,os,runpy,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tools.install import development,package
from tools.install.package import PackageError,build,identical,install,inventory,verify
from . import test_owed_panel_development_hosting as hosting_tests
from . import test_owed_panel_operator as operator_tests

# The line this folder is on (RD-72; the release's status rule 4): 'sealed' since 2.0.0-rc.2's seal, which set
# `LINE='sealed'` in tools/install/package.py and here (plan chunk 07 section 9.2 step 3).
FOLDER_LINE='sealed'
from . import test_package as package_tests
from .fixtures import installation


class DevelopmentSeal(unittest.TestCase):
    setUp=package_tests.PackageTests.setUp
    run_install=package_tests.PackageTests.run_install

    def manifest(self):return json.loads((self.source/'release.json').read_text())

    def test_development_names_are_built_but_only_an_explicit_development_check_accepts_them(self):
        release=build(self.source,release='2.0.0-dev.3')
        with self.assertRaisesRegex(PackageError,'Development builds'):verify(self.source)
        self.assertEqual(verify(self.source,development=True),release)
        with self.assertRaisesRegex(PackageError,'Development builds'):identical(self.source,self.source)
        with self.assertRaisesRegex(PackageError,'Development builds'):self.run_install()
        self.assertFalse((self.target/'appointment-system').exists())
        for name in ('2.0.0-dev.0','2.0.0-dev','2.0.0-dev.1-rc.1','2.0.0-DEV.1','2.0.0-dev.01','1.0.0-dev.1','3.0.0-dev.1',None,2):
            with self.subTest(name=name),self.assertRaises(PackageError):build(self.source,release=name,test_copy=True)

    def test_the_sealed_line_writes_a_sealed_name_and_a_development_line_only_in_tests(self):
        # RD-72 (plan chunk 07 section 9.2 step 3): on the sealed line `build` writes a sealed name without test_copy; a
        # version's folder is on the development line until its own seal, where only the tests write one. Both lines are
        # set here as the seal sets them, so this proof holds whichever line this folder is on (FOLDER_LINE).
        with patch.object(package,'LINE','sealed'):
            for name in ('2.0.0','2.1.0-rc.3','2.0.0-rc.1'):
                with self.subTest(name=name):
                    self.assertEqual(build(self.source,release=name)['release'],name)
                    self.assertEqual(verify(self.source)['release'],name)
        sealed=self.manifest()
        with patch.object(package,'LINE','development'):
            for name in ('2.0.0-rc.2','2.0.0','2.1.0-rc.3'):
                with self.subTest(line='development',name=name),self.assertRaisesRegex(PackageError,'still in development'):
                    build(self.source,release=name)
            self.assertEqual(self.manifest(),sealed)
            self.assertEqual(build(self.source,release='2.0.0-rc.2',test_copy=True)['release'],'2.0.0-rc.2')
            self.assertEqual(build(self.source,release='2.0.0-dev.2')['release'],'2.0.0-dev.2')
        with patch.object(package,'LINE','sealed'):
            self.assertEqual(build(self.source,release='2.0.0-rc.1')['release'],'2.0.0-rc.1')
        with self.assertRaises(TypeError):build(self.source)
        for name in ('1.0.0-rc.1','1.2.0-rc.2'):
            with self.subTest(name=name),self.assertRaisesRegex(PackageError,'Invalid release name'):build(self.source,release=name,test_copy=True)
        value=self.manifest();value.pop('content_digest');value['release']='1.0.0-rc.1'
        value['content_digest']=hashlib.sha256(package.canonical(value)).hexdigest()
        (self.source/'release.json').write_text(json.dumps(value))
        with self.assertRaisesRegex(PackageError,'Unsupported runtime or release'):verify(self.source)

    def test_release_contracts_are_version_two_and_other_contracts_are_refused(self):
        value=self.manifest()
        self.assertEqual({k:value[k] for k in package.CONTRACTS},{'engine_contract':2,'database_contract':2,'worker_contract':2})
        def save(changes):
            data=dict(value,**changes);data.pop('content_digest')
            data['content_digest']=hashlib.sha256(package.canonical(data)).hexdigest()
            (self.source/'release.json').write_text(json.dumps(data))
        for changes in ({'engine_contract':1,'database_contract':1,'worker_contract':1},{'database_contract':1},
                        {'worker_contract':3},{'engine_contract':2.0},{'format_version':True},{'release':'2.0.0+dev'}):
            save(changes)
            for development_check in (False,True):
                with self.subTest(changes=changes,development=development_check),self.assertRaises(PackageError):
                    verify(self.source,development=development_check)

    def test_seal_replaces_only_the_named_sealed_release_then_reseals_freely(self):
        with self.assertRaisesRegex(PackageError,'name the sealed release'):development.seal(self.source)
        with self.assertRaisesRegex(PackageError,'name the sealed release'):development.seal(self.source,replacing='2.0.0-rc.9')
        self.assertEqual(self.manifest()['release'],'2.0.0-rc.1')
        sealed=development.seal(self.source,replacing='2.0.0-rc.1')
        self.assertEqual(sealed['release'],development.RELEASE);self.assertEqual(development.check(self.source),sealed)
        (self.source/'engine/appointment_system/application.py').write_text('VALUE=2\n')
        with self.assertRaisesRegex(PackageError,'differ'):development.check(self.source)
        resealed=development.seal(self.source)
        self.assertNotEqual(resealed['content_digest'],sealed['content_digest']);self.assertEqual(resealed['release'],development.RELEASE)

    def test_seal_refuses_a_missing_linked_oversized_or_malformed_manifest(self):
        manifest=self.source/'release.json';original=manifest.read_bytes()
        for content in (b'NaN',b'[]',b'{}',b'{"release":"a","release":"b"}',b'\xff',b'['*100000):
            manifest.write_bytes(content)
            with self.subTest(content=content[:20]),self.assertRaisesRegex(PackageError,'Invalid release manifest'):
                development.seal(self.source,replacing='2.0.0-rc.1')
        manifest.write_bytes(b' '*(1024*1024+1))
        with self.assertRaisesRegex(PackageError,'required'):development.seal(self.source)
        manifest.unlink()
        with self.assertRaisesRegex(PackageError,'required'):development.seal(self.source)
        foreign=self.root/'foreign.json';foreign.write_bytes(original);manifest.symlink_to(foreign)
        with self.assertRaisesRegex(PackageError,'required'):development.seal(self.source,replacing='2.0.0-rc.1')
        self.assertEqual(foreign.read_bytes(),original)

    def test_local_tool_caches_never_enter_the_seal(self):
        before=inventory(self.source)
        for name in ('.ruff_cache/x.txt','.mypy_cache/y.json','.venv/bin/python.txt','coverage-results/r.json',
                     '.coverage','.coverage.host.123','engine/.coverage.worker.9','tests/__pycache__/x.pyc'):
            path=self.source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('local tool output')
        self.assertEqual(inventory(self.source),before)

    def test_installed_tools_refuse_a_development_copy_placed_by_hand(self):
        from tools.install import host,monitor,source,worker
        self.run_install();host.prepare(self.target,expected_root=self.target);entry=(self.target/'api/index.py').read_bytes()
        for name,body in (('requirements.txt','-r appointment-system/requirements.txt\n'),('package.json','{}'),('vercel.json','{}')):
            (self.target/name).write_text(body)
        (self.target/source.MANIFEST).write_text(json.dumps({'version':1,'files':sorted(source.REQUIRED)}))
        build(self.target/'appointment-system',release='2.0.0-dev.1')
        with self.assertRaisesRegex(PackageError,'Development builds'):host.prepare(self.target,expected_root=self.target)
        self.assertEqual((self.target/'api/index.py').read_bytes(),entry)
        with patch.object(source.tempfile,'mkdtemp',side_effect=AssertionError('nothing may be copied')):
            with self.assertRaisesRegex(PackageError,'Development builds'):source.prepare(self.target,expected_root=self.target)
        with self.assertRaisesRegex(PackageError,'Development builds'):
            monitor.prepare(self.target,expected_root=self.target,repository='example-team/example-site')
        config=self.target/'wrangler.json';config.write_text('{}')
        with self.assertRaisesRegex(PackageError,'Development builds'):
            worker.prepare(self.target,config,expected_root=self.target,expected_digest=hashlib.sha256(b'{}').hexdigest())
        self.assertEqual(config.read_text(),'{}')

    def command(self,module,*args):
        output=StringIO()
        with patch.object(sys,'argv',[module,*map(str,args)]),redirect_stdout(output):
            runpy.run_module(module,run_name='__main__')
        return json.loads(output.getvalue())

    def test_commands_accept_a_development_build_only_when_asked(self):
        with redirect_stdout(StringIO()):development.main(['seal',str(self.source),'--replacing','2.0.0-rc.1'])
        with redirect_stdout(StringIO()) as output:development.main(['check',str(self.source)])
        self.assertEqual(json.loads(output.getvalue())['release'],development.RELEASE)
        self.assertEqual(self.command('tools.install.package','verify',self.source,'--development')['release'],development.RELEASE)
        # runpy re-executes the module, so its PackageError is a fresh subclass of ValueError.
        with self.assertRaisesRegex(ValueError,'Development builds'):self.command('tools.install.package','verify',self.source)
        # RD-72: the command runs this folder's own line (runpy re-executes the module, so it cannot be patched): on the
        # development line it refuses a sealed name, on the sealed line it writes one.
        if FOLDER_LINE=='development':
            with self.assertRaisesRegex(ValueError,'still in development'):
                self.command('tools.install.package','build',self.source,'--release','2.0.0-rc.4')
            self.assertEqual(json.loads((self.source/'release.json').read_text())['release'],development.RELEASE)
        else:
            self.assertEqual(self.command('tools.install.package','build',self.source,'--release','2.0.0-rc.4')['release'],'2.0.0-rc.4')
            self.assertEqual(self.command('tools.install.package','verify',self.source)['release'],'2.0.0-rc.4')
        self.assertEqual(self.command('tools.install.package','build',self.source,'--release','2.0.0-dev.2')['release'],'2.0.0-dev.2')
        for module,args in (('tools.install.package',('build',self.source,'--development')),
                            ('tools.install.package',('build',self.source)),
                            ('tools.install.package',('verify',self.source,'--release','2.0.0-dev.2')),
                            ('tools.install.development',('check',self.source,'--replacing','2.0.0-rc.1'))):
            with self.subTest(module=module),redirect_stderr(StringIO()),self.assertRaises(SystemExit):self.command(module,*args)
        self.assertEqual(self.command('tools.install.development','check',self.source)['release'],'2.0.0-dev.2')


class NoProductPathAcceptsDevelopment(unittest.TestCase):
    def test_only_the_development_tool_asks_for_a_development_check(self):
        # Every other engine and tool module verifies strictly; a future development=True elsewhere fails here.
        root=Path(__file__).absolute().parents[1];found=[]
        for path in sorted((root/'engine').rglob('*.py'))+sorted((root/'tools').rglob('*.py')):
            text=path.read_text()
            if 'development=True' in text or 'development=arguments' in text or 'test_copy=True' in text:
                found.append(path.relative_to(root).as_posix())
        # 2.0.0-rc.2 (RD-72): D-116's rule 2 (`runtime.operator_release` accepting one named installation's development
        # build) left with its module; only the development tool and the package's own command ask for one now.
        self.assertEqual(found,['tools/install/development.py','tools/install/package.py'])
        self.assertEqual(package.LINE,FOLDER_LINE)  # RD-72: set at the seal (plan chunk 07 section 9.2 step 3)


class TheRealLineRefusesDevelopmentHosting(unittest.TestCase):
    """RD-72, plan chunk 07 sections 6.8 and 9.2 step 3: the outsider's M-2 refusals hold on this folder's own line,
    unpatched (tests/test_sealed_line_development_hosting.py proves them with the line set both ways). Since 2.0.0-rc.2
    the refusal no longer depends on the line, so it holds before the seal as after it."""
    setUp=operator_tests.PackageRefusesTheValue.setUp
    install=operator_tests.PackageRefusesTheValue.install
    installed=operator_tests.PackageRefusesTheValue.installed

    def test_the_real_line_refuses_the_value_in_the_hosted_entry_the_set_up_tools_and_the_installer(self):
        from appointment_system import runtime
        self.assertEqual(package.LINE,FOLDER_LINE)
        layout=hosting_tests.Layout(self);value=hosting_tests.value()
        hosted={hosting_tests.NAME:value,**hosting_tests.PRODUCTION}
        checked=[]
        with patch.object(runtime,'_package_root',lambda:layout.root),patch.object(package,'verify',lambda *a,**k:checked.append(a)):
            runtime._hosted.cache_clear();self.addCleanup(runtime._hosted.cache_clear)
            runtime.contained_release.cache_clear();self.addCleanup(runtime.contained_release.cache_clear)
            with self.assertRaisesRegex(package.DevelopmentHostingRefused,'sealed release'):runtime.hosted_release(layout.file,hosted)
            with self.assertRaisesRegex(package.DevelopmentHostingRefused,'sealed release'):runtime.operator_release(hosted)
        self.assertEqual(checked,[])
        for environment in ({hosting_tests.NAME:self.value},{}):
            with self.subTest(environment=sorted(environment)),self.assertRaises(PackageError):self.install(environment)
        self.assertFalse(self.installed());self.assertFalse((self.target/package.INTENT).exists())


class ContainedDevelopmentCopy(unittest.TestCase):
    """The real engine entry points, run from a whole development copy in a fresh process."""
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name)
        cls.project=cls.root/'client';package_root=cls.project/'appointment-system'
        master=Path(__file__).absolute().parents[1]
        for name in inventory(master):
            destination=package_root/name;destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(master/name,destination)
        build(package_root,release='2.0.0-dev.1')
        settings=cls.project/'appointment-settings';settings.mkdir()
        facts=installation();facts['environment']='production'
        (settings/'project.json').write_text(json.dumps(facts))
        cls.package=package_root

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def run_child(self,code):
        environment={key:value for key,value in os.environ.items()
                     if key not in ('PYTHONPATH','PYTHONHOME') and not key.startswith(('BOOKING_','PG','VERCEL','COVERAGE'))}
        environment.update(PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=os.pathsep.join((str(self.package),str(self.package/'engine'))),
                           VERCEL='1',VERCEL_ENV='production',BOOKING_MIGRATION_DATABASE_URL='host=localhost dbname=x user=y password=z')
        return subprocess.run([sys.executable,'-c',code],cwd=self.project,env=environment,capture_output=True,text=True,timeout=60)

    def test_hosted_application_and_runtime_refuse_the_development_copy(self):
        reply=self.run_child(
            'import sys\n'
            'from appointment_system.runtime import contained_release,create_application\n'
            'from tools.install.package import PackageError\n'
            # The hosted entry binds its own project file first (runtime._bound_project), so it is given the real one.
            'for call in (contained_release,lambda:create_application("appointment-settings/project.json",{})):\n'
            '    try:call()\n'
            '    except PackageError as error:assert "Development builds" in str(error),error\n'
            '    else:raise AssertionError("accepted")\n'
            'print("refused")\n')
        self.assertEqual(reply.returncode,0,reply.stderr[-2000:]);self.assertEqual(reply.stdout.strip(),'refused')

    def test_migration_command_refuses_before_any_connection(self):
        reply=self.run_child(
            'import socket\n'
            'def blocked(*args,**kwargs):raise AssertionError("connection attempted")\n'
            'socket.create_connection=blocked;socket.socket.connect=blocked\n'
            'import appointment_system.runtime as runtime\n'
            'original=runtime.contained_release\n'
            'def watched():\n'
            '    try:return original()\n'
            '    except Exception as error:print("refused:",error,flush=True);raise\n'
            'runtime.contained_release=watched\n'
            'from appointment_system.migrate import main\n'
            'main()\n')
        self.assertNotEqual(reply.returncode,0)
        self.assertIn('refused: Development builds',reply.stdout)
        self.assertIn('Schema installation failed',reply.stderr)
        self.assertNotIn('connection attempted',reply.stderr+reply.stdout)

    def test_the_whole_copy_passes_an_explicit_development_check(self):
        self.assertEqual(development.check(self.package)['release'],'2.0.0-dev.1')
        with self.assertRaisesRegex(PackageError,'Development builds'):verify(self.package)


if __name__=='__main__':
    unittest.main()
