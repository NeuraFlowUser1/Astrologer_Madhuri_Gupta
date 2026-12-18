"""A fresh process executes a relocated complete copy, without factory access."""
import ast,json,os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from tools.install.package import build,inventory,install,identical,PackageError
from tools.install.host import prepare,ENTRY,ENTRIES,PUBLIC_READ_ENTRY
from .fixtures import installation
from .format_3_twin import business_3

CHILD = '''import builtins,importlib.util,json,os,socket,sys
from pathlib import Path
project=Path(sys.argv[1]);blocked=Path(sys.argv[2]);original=builtins.open
def audit(event,args):
    if event=="open" and args and isinstance(args[0],(str,bytes,os.PathLike)):
        value=Path(os.fsdecode(args[0])).absolute()
        denied=(blocked,project/"src/backend",project/"backend")
        if any(value==path or path in value.parents for path in denied):raise AssertionError("An external or retired engine path was accessed")
    if event=="socket.connect":raise AssertionError("External connection attempted")
sys.addaudithook(audit)
def open_file(path,*args,**kwargs):
    if isinstance(path,(str,bytes,os.PathLike)):
        value=Path(os.fsdecode(path)).absolute()
        if value==blocked or blocked in value.parents:raise AssertionError("Master path was accessed")
    return original(path,*args,**kwargs)
builtins.open=open_file
def no_network(*args,**kwargs):raise AssertionError("External connection attempted")
socket.create_connection=no_network
socket.socket.connect=no_network
spec=importlib.util.spec_from_file_location("contained_entry",project/"api/index.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
from fastapi.testclient import TestClient
from appointment_system.configuration import installation
from appointment_system.runtime import contained_release
facts=installation();root,digest=contained_release()
client=TestClient(module.app,base_url=facts["origin"])
health=client.get("/api/health");assert health.status_code==200,health.text
for path in ("/booking","/studio","/studio/calendar","/booking-help"):
    assert client.get(path).status_code==404
assert client.get("/api/health",headers={"Host":"foreign.example.test"}).status_code==421
from appointment_system.configuration import configure
try:configure(dict(facts,project_id="foreign-project"),json.loads((project/"appointment-settings/business-settings.json").read_bytes()))
except ValueError:pass
else:raise AssertionError("Process switched installations")
assert root==project/"appointment-system"
assert all(str(blocked) not in value for value in sys.path)
assert not any(name.startswith(("src.backend", "backend.booking_engine")) for name in sys.modules)
print(json.dumps({"status":"passed","installation_id":facts["installation_id"],"project_id":facts["project_id"],"release_digest":digest}))
'''

# The light read (S19) in its own process: the generated file, only the modules it needs, 503 when the
# database cannot be reached. The connection itself is replaced, so nothing outside is contacted. Each of the two
# generated files (`api/public-read.py` and its byte-for-byte twin `api/openings.py`, booking panel C4) runs alone and
# answers its own address. The allowed set gained `site_catalogue` (the catalogue parser `settings.py` imports,
# 065-067; standard-library only); `development_hosting` (D-116's rule 1, booking panel A2) left it with its module in
# 2.0.0-rc.2. The request names the website's own host (session 3.1, C8: any other host answers 421).
READ_CHILD = '''import importlib.util,json,sys
from pathlib import Path
import psycopg
project=Path(sys.argv[1]);name,path=sys.argv[2],sys.argv[3];seen={}
def unreachable(**config):
    seen.update(config);raise psycopg.OperationalError("synthetic unreachable database")
psycopg.connect=unreachable
spec=importlib.util.spec_from_file_location("contained_read",project/"api"/name)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
assert type(module.app).__name__=="PublicRead",module.app
engine={name for name in sys.modules if name.split(".")[0]=="appointment_system"}
allowed={"appointment_system","appointment_system.public_read","appointment_system.runtime","appointment_system.configuration",
         "appointment_system.connection","appointment_system.settings","appointment_system.serialization","appointment_system.errors",
         "appointment_system.site_catalogue"}
assert engine<=allowed,sorted(engine-allowed)
assert not any(name.split(".")[0] in ("fastapi","starlette","pydantic","httpx","uvicorn","google","cryptography","svix") for name in sys.modules)
host=json.loads((project/"appointment-settings/project.json").read_bytes())["origin"].split("://",1)[1]
answer={}
body=b"".join(module.app({"REQUEST_METHOD":"GET","PATH_INFO":path,"HTTP_HOST":host},
                         lambda status,headers:answer.update(status=status,headers=dict(headers))))
assert answer["status"]=="503 Service Unavailable" and answer["headers"]["Cache-Control"]=="no-store",answer
assert b"synthetic" not in body and seen["sslmode"]=="verify-full" and seen["user"]=="booking_public_read",seen
print(json.dumps({"status":"passed","modules":sorted(engine)}))
'''

# A copy that cannot load still answers 503 with no-store (S19): a missing driver, or a linked path.
READ_FAILURE_CHILD = '''import importlib.util,json,sys
from pathlib import Path
project=Path(sys.argv[1])
if sys.argv[2]=="no-driver":sys.modules["psycopg"]=None
spec=importlib.util.spec_from_file_location("contained_read",project/"api/public-read.py")
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
assert module.app is module.unavailable,module.app
answer={}
body=b"".join(module.app({"REQUEST_METHOD":"GET"},lambda status,headers:answer.update(status=status,headers=dict(headers))))
assert answer["status"]=="503 Service Unavailable" and answer["headers"]["Cache-Control"]=="no-store",answer
assert answer["headers"]["Content-Length"]==str(len(body)),answer
print(json.dumps({"status":"passed","body":body.decode()}))
'''


class ContainedHost(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'master'
        master=Path(__file__).absolute().parents[1]
        for name in inventory(master):
            destination=self.source/name;destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(master/name,destination)
        self.release=build(self.source,release='2.0.0-rc.1',test_copy=True)
        self.project=self.root/'initial'/'client';self.project.mkdir(parents=True)
        subprocess.run(['git','init','-q',str(self.project)],check=True)
        facts=installation();facts['environment']='production'
        settings=self.project/'appointment-settings';settings.mkdir()
        (settings/'project.json').write_text(json.dumps(facts))
        # Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads a format 3 document only, so the installed copy gets one.
        (settings/'business-settings.json').write_text(json.dumps(business_3()))
        self.facts=facts
        install(self.source,self.project,expected_root=self.project,installation_id=facts['installation_id'],project_id=facts['project_id'])

    def test_fresh_relocated_process_uses_its_whole_copy_and_own_settings(self):
        prepare(self.project,expected_root=self.project)
        moved=self.root/'different-parent'/'handed-over-client';moved.parent.mkdir()
        shutil.move(self.project,moved)
        identical(self.source,moved/'appointment-system')
        # The original master is removed before process creation, not merely absent from sys.path.
        shutil.rmtree(self.source)
        from appointment_system.keys import encode
        environment={key:value for key,value in os.environ.items() if key not in ('PYTHONPATH','PYTHONHOME') and not key.startswith(('BOOKING_','PG','VERCEL'))}
        environment.update(VERCEL='1',VERCEL_ENV='production',PYTHONDONTWRITEBYTECODE='1')
        environment['BOOKING_DATABASE_URL']='host=localhost dbname=postgres user=appointment_system_web password=synthetic sslmode=require'
        for purpose,byte in (('receipt',41),('context',42),('risk',43)):
            environment['BOOKING_'+purpose.upper()+'_KEYS']=json.dumps({'version':1,'installation_id':self.facts['installation_id'],
                'environment':'production','purpose':purpose,'active':'test','keys':{'test':encode(bytes([byte])*32)}})
        reply=subprocess.run([sys.executable,'-c',CHILD,str(moved),str(self.source)],cwd=moved,
            env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(reply.returncode,0,reply.stderr[-2500:])
        value=json.loads(reply.stdout);self.assertEqual(value['status'],'passed')
        self.assertEqual(value['installation_id'],self.facts['installation_id'])
        self.assertEqual(value['release_digest'],self.release['content_digest'])

    def test_existing_host_work_is_preserved_and_matching_preparation_is_idempotent(self):
        path=self.project/'api';path.mkdir();entry=path/'index.py';entry.write_text('existing client work')
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
        self.assertEqual(entry.read_text(),'existing client work');self.assertFalse((path/'public-read.py').exists())
        entry.write_text(ENTRY)
        self.assertEqual(prepare(self.project,expected_root=self.project)['status'],'created')
        self.assertEqual((path/'public-read.py').read_text(),PUBLIC_READ_ENTRY)
        self.assertEqual((path/'openings.py').read_text(),PUBLIC_READ_ENTRY)
        # Chunk 04 D2: the answer also says whether the website's vercel.json forwards /admin (no such file here); 2.0.0-rc.2
        # (RD-177): and the calendar-approval page.
        self.assertEqual(prepare(self.project,expected_root=self.project),{'status':'existing','entry':'api/index.py',
            'public_read_entry':'api/public-read.py','openings_entry':'api/openings.py','release_digest':self.release['content_digest'],
            'admin_forwarding':False,'google_repair_forwarding':False})

    def test_three_entries_are_generated_and_the_openings_entry_is_the_light_read_byte_for_byte(self):
        # Booking panel C4: Vercel gives each file its own address; the one light module answers by the request's path.
        self.assertEqual(ENTRIES,{'index.py':ENTRY,'public-read.py':PUBLIC_READ_ENTRY,'openings.py':PUBLIC_READ_ENTRY})
        self.assertEqual(prepare(self.project,expected_root=self.project)['status'],'created')
        self.assertEqual(sorted(path.name for path in (self.project/'api').iterdir()),['index.py','openings.py','public-read.py'])
        for name,body in ENTRIES.items():
            with self.subTest(name):self.assertEqual((self.project/'api'/name).read_text(),body)
        # An edited openings entry is refused like the other two, and nothing is written.
        (self.project/'api/openings.py').write_text('import the_booking_application\n');(self.project/'api/index.py').unlink()
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
        self.assertFalse((self.project/'api/index.py').exists())

    def test_an_edited_public_read_entry_is_refused_before_anything_is_written(self):
        path=self.project/'api';path.mkdir();read=path/'public-read.py';read.write_text('import the_booking_application\n')
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
        self.assertEqual(read.read_text(),'import the_booking_application\n');self.assertFalse((path/'index.py').exists())
        read.unlink();read.symlink_to(self.root/'outside-read.py')
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
        self.assertFalse((path/'index.py').exists())

    def test_a_public_read_entry_that_cannot_load_answers_503_and_is_never_cached(self):
        prepare(self.project,expected_root=self.project)
        from appointment_system.public_read import UNAVAILABLE
        self.assertIn(UNAVAILABLE.decode(),PUBLIC_READ_ENTRY)
        linked=self.root/'linked-client';linked.symlink_to(self.project,target_is_directory=True)
        environment={key:value for key,value in os.environ.items() if key not in ('PYTHONPATH','PYTHONHOME') and not key.startswith(('BOOKING_','PG','VERCEL'))}
        environment.update(PYTHONDONTWRITEBYTECODE='1')
        for path,case in ((self.project,'no-driver'),(linked,'linked')):
            with self.subTest(case):
                reply=subprocess.run([sys.executable,'-c',READ_FAILURE_CHILD,str(path),case],cwd=self.root,env=environment,capture_output=True,text=True,timeout=60)
                self.assertEqual(reply.returncode,0,reply.stderr[-2500:])
                self.assertEqual(json.loads(reply.stdout),{'status':'passed','body':UNAVAILABLE.decode()})

    def test_every_generated_entry_binds_app_by_one_plain_top_level_statement(self):
        # Vercel serves a Python function only when `app` is assigned at module level (P1-R6): an `app`
        # bound only inside try/except answered 404 on a preview and refused its `functions` entry.
        prepare(self.project,expected_root=self.project)
        for name in ('index.py','public-read.py','openings.py'):
            with self.subTest(name):
                tree=ast.parse((self.project/'api'/name).read_text())
                plain=[node for node in tree.body if isinstance(node,ast.Assign)
                       and [type(target) for target in node.targets]==[ast.Name] and node.targets[0].id=='app']
                self.assertEqual(len(plain),1)
                nested=[node for node in tree.body if not isinstance(node,(ast.Assign,ast.FunctionDef))
                        and any(isinstance(inner,ast.Name) and inner.id=='app' and isinstance(inner.ctx,ast.Store) for inner in ast.walk(node))]
                self.assertEqual(nested,[])

    def test_the_public_read_entry_runs_alone_in_its_own_process(self):
        prepare(self.project,expected_root=self.project)
        facts=dict(self.facts);facts['database_targets']=dict(facts['database_targets'],public_read={'host':'db.example.test',
            'database':'booking','role':'booking_public_read','port':5432,'pooling':True})
        (self.project/'appointment-settings/project.json').write_text(json.dumps(facts))
        environment={key:value for key,value in os.environ.items() if key not in ('PYTHONPATH','PYTHONHOME') and not key.startswith(('BOOKING_','PG','VERCEL'))}
        environment.update(VERCEL='1',VERCEL_ENV='production',PYTHONDONTWRITEBYTECODE='1',
            BOOKING_PUBLIC_READ_DATABASE_URL='host=db.example.test dbname=booking user=booking_public_read password=synthetic sslmode=require')
        for name,path in (('public-read.py','/api/public-read'),('openings.py','/api/openings')):
            with self.subTest(name):
                reply=subprocess.run([sys.executable,'-c',READ_CHILD,str(self.project),name,path],cwd=self.project,env=environment,
                                     capture_output=True,text=True,timeout=60)
                self.assertEqual(reply.returncode,0,reply.stderr[-2500:])
                self.assertEqual(json.loads(reply.stdout)['status'],'passed')

    def test_entry_directory_and_file_links_are_refused(self):
        outside=self.root/'outside';outside.mkdir();(self.project/'api').symlink_to(outside,target_is_directory=True)
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
        self.assertEqual(list(outside.iterdir()),[])
        (self.project/'api').unlink();(self.project/'api').mkdir()
        (self.project/'api/index.py').symlink_to(outside/'index.py')
        with self.assertRaises(PackageError):prepare(self.project,expected_root=self.project)
