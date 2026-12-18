"""Run the shipped setup commands from a relocated, factory-independent copy.

The only substituted boundary is the database transport: an owned local Unix
socket replaces production TLS. Password prompts use synthetic test input.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import psycopg
from psycopg import sql
from tools.checks.sql_target import SQLTarget, ROOT
from tools.install.package import build, inventory, install
from .fixtures import installation
from .format_3_twin import business_3

DATABASE = 'abs_setup_contained'
CHILD = r'''
import builtins, importlib.util, json, os, socket, sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import psycopg

project=Path(sys.argv[1]);db_socket=sys.argv[2];blocked=Path(sys.argv[3])
root=project/'appointment-system'
sys.path[:0]=[str(root),str(root/'engine')]
def audit(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes,os.PathLike)):
        path=Path(os.fsdecode(args[0])).absolute()
        if path==blocked or blocked in path.parents:raise AssertionError('Factory access attempted')
sys.addaudithook(audit)
def no_network(*args,**kwargs):raise AssertionError('External provider access attempted')
socket.create_connection=no_network
socket.socket.connect=no_network
from appointment_system.configuration import load
profile=load(project/'appointment-settings/project.json')
assert profile.installation.document['environment']=='test'
assert profile.installation.document['database_targets']['migration']['database']=='abs_setup_contained'
# Chunk 03 (MR-13): the migration login's connection moved to `tools/install/connections.py`.
from tools.install import connections
@contextmanager
def isolated_connection(dsn,declared):
    assert dsn=='synthetic-owned-socket'
    assert declared==profile.installation
    with psycopg.connect(host=db_socket,dbname='abs_setup_contained',user='postgres',autocommit=True) as connection:
        yield connection
spec=importlib.util.spec_from_file_location('contained_setup',root/'tools/setup.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
environment={'BOOKING_MIGRATION_DATABASE_URL':'synthetic-owned-socket'}
with patch.object(connections,'migration_connection',isolated_connection):
    for action in ('install-schema','install-schema','initialize','initialize','register-logins'):
        assert module.main([action],environment)==0,action
    # 2.0: enrolment asks nothing (no human password; the plug's two company identities).
    with patch('getpass.getpass',side_effect=AssertionError('asked')), patch('builtins.input',side_effect=AssertionError('asked')):
        assert module.main(['enroll-company'],environment)==0
        assert module.main(['enroll-company'],environment)==0
    # 2.0.0-rc.2 (RD-176): the worker bound to this installed release, once; the second run changes nothing.
    assert module.main(['bind-worker'],environment)==0
    assert module.main(['bind-worker'],environment)==0
from appointment_system.runtime import contained_release
package,digest=contained_release()
assert package==root
assert all(str(blocked) not in value for value in sys.path)
print(json.dumps({'status':'contained_setup_passed','release_digest':digest}))
'''


@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET'), 'Owned isolated SQL target required.')
class ContainedSetup(unittest.TestCase):
    def forget(self,db_socket,made):
        """The test's database, then the logins it made (their grants and memberships go with them)."""
        with psycopg.connect(host=db_socket,dbname='postgres',user='postgres',autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(DATABASE)))
            for role in made:admin.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))

    def test_complete_setup_runs_from_relocated_copy_without_factory_or_provider_access(self):
        target=SQLTarget(os.environ['BOOKING_SQL_TEST_TARGET']);target.check_owned();db_socket=target.native_socket()
        with psycopg.connect(host=db_socket,dbname='postgres',user='postgres',autocommit=True) as admin:
            admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(DATABASE)))
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(DATABASE)))
            # `register-logins` registers logins the hosting provider has already made; it never makes one (setup.py
            # `register`: a declared login that does not exist answers `setup_database_login_missing`). So the test
            # makes, as the provider would, each declared login this server lacks, with the attributes 058's
            # `provision_login` gives one, and removes them afterwards; a login an earlier module made is left alone.
            made=[]
            for declared in installation()['database_targets'].values():
                if admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(declared['role'],)).fetchone() is None:
                    admin.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
                        .format(sql.Identifier(declared['role'])))
                    made.append(declared['role'])
        self.addCleanup(self.forget,db_socket,made)
        with tempfile.TemporaryDirectory() as temporary:
            home=Path(temporary);source=home/'master';project=home/'client'
            for name in inventory(ROOT):
                destination=source/name;destination.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(ROOT/name,destination)
            release=build(source,release='2.0.0-rc.1',test_copy=True)
            project.mkdir();subprocess.run(['git','init','-q',str(project)],check=True)
            facts=installation()
            for declared in facts['database_targets'].values():declared['database']=DATABASE
            facts['database_targets']['migration']=dict(facts['database_targets']['web'],role='postgres',pooling=False)
            settings=project/'appointment-settings';settings.mkdir()
            (settings/'project.json').write_text(json.dumps(facts))
            # Chunk 03 (plan section 8.1, J10; row VP-2): the engine reads a format 3 document only, so the copy gets one.
            (settings/'business-settings.json').write_text(json.dumps(business_3()))
            install(source,project,expected_root=project,installation_id=facts['installation_id'],project_id=facts['project_id'])
            moved=home/'handed-over';shutil.move(project,moved);shutil.rmtree(source)
            environment={key:value for key,value in os.environ.items()
                if key not in ('PYTHONPATH','PYTHONHOME') and not key.startswith(('BOOKING_','PG','VERCEL'))}
            environment['PYTHONDONTWRITEBYTECODE']='1'
            result=subprocess.run([sys.executable,'-c',CHILD,str(moved),db_socket,str(ROOT)],
                cwd=moved,env=environment,text=True,capture_output=True,timeout=45)
            self.assertEqual(result.returncode,0,result.stderr[-3000:])
            output=[json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([row['status'] for row in output],
                ['schema_verified','schema_verified','initialized','existing','registered','enrolled','enrolled',
                 'bound','bound','contained_setup_passed'])
            self.assertEqual([row['changed'] for row in output[5:7]],[True,False])
            self.assertEqual([(row['before'],row['changed'],row['release_digest']) for row in output[7:9]],
                [('absent',True,release['content_digest']),('same',False,release['content_digest'])])
            self.assertEqual(output[-1]['release_digest'],release['content_digest'])
        with psycopg.connect(host=db_socket,dbname=DATABASE,user='postgres',autocommit=True) as connection:
            self.assertIs(connection.execute('SELECT enabled FROM appointment_system.control_product_state').fetchone()[0],False)
            self.assertEqual(connection.execute('SELECT count(*) FROM appointment_system.company_credentials').fetchone()[0],0)
            self.assertEqual(connection.execute("SELECT subject FROM appointment_system.control_company_identities "
                "WHERE subject LIKE 'plug-%' ORDER BY subject").fetchall(),[('plug-client',),('plug-team',)])
            self.assertEqual(connection.execute('SELECT count(*) FROM appointment_system.control_company_sessions').fetchone()[0],0)
            self.assertEqual(connection.execute('SELECT release_digest FROM appointment_system.worker_release').fetchall(),
                [(release['content_digest'],)])
            applied=dict(connection.execute('SELECT version,sha256 FROM appointment_system.schema_migrations').fetchall())
            expected={path.name:hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (ROOT/'engine/appointment_system/migrations').glob('[0-9][0-9][0-9]_*.sql')}
            self.assertEqual(applied,expected)
