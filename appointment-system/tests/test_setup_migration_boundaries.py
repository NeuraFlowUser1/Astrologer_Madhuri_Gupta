"""Setup command routing, migration refusal and redacted operator outcomes."""
from contextlib import ExitStack,redirect_stdout,redirect_stderr,nullcontext
import hashlib,io,json,os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
import psycopg
from tools import setup
from appointment_system import migrate
from appointment_system.settings import Installation,BusinessSettings
# Chunk 03 (plan section 8.1): a website is installed with a format 3 document (the engine refuses 1 and 2).
from .fixtures import installation
from .format_3_twin import business_3


class SetupMigrationBoundaries(unittest.TestCase):
    def profile(self):
        facts=installation();facts['database_targets']['migration']=dict(facts['database_targets']['web'],role='synthetic_owner',pooling=False)
        return SimpleNamespace(installation=Installation.parse(facts),initial_business=BusinessSettings.parse(business_3()))

    def test_migration_source_bytes_checksums_and_links_are_checked_without_applying_sql(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(migrate,'MIGRATIONS',Path(directory)):
            with self.assertRaises(ValueError):migrate.migration_sources()
            target=Path(directory)/'001_fixture.sql';target.write_text('SELECT 1;')
            self.assertEqual(migrate.migration_sources(),[('001_fixture.sql','SELECT 1;',hashlib.sha256(b'SELECT 1;').hexdigest())])
            link=Path(directory)/'002_link.sql';link.symlink_to(target)
            with self.assertRaises(ValueError):migrate.migration_sources()

    def test_migration_history_refuses_unknown_or_changed_sources_and_replay_avoids_ddl(self):
        for applied,expected in [({},'apply'),({'001_fixture.sql':'a'*64},'same'),({'999_foreign.sql':'a'*64},'unknown'),({'001_fixture.sql':'b'*64},'changed')]:
            connection=Mock();connection.transaction.return_value=nullcontext()
            def execute(query,values=None):
                if 'to_regclass' in query:return Mock(fetchone=lambda:('schema_migrations' if applied else None,))
                if query.startswith('SELECT version'):return Mock(fetchall=lambda:list(applied.items()))
                return Mock()
            connection.execute.side_effect=execute
            with patch.object(migrate,'migration_sources',return_value=[('001_fixture.sql','SELECT fixture_ddl();','a'*64)]):
                if expected in ('unknown','changed'):
                    with self.assertRaises(ValueError):migrate.apply(connection)
                else:migrate.apply(connection)
            ddl=[c for c in connection.execute.call_args_list if c.args[0]=='SELECT fixture_ddl();']
            self.assertEqual(len(ddl),int(expected=='apply'))
            self.assertTrue(any('pg_advisory_xact_lock' in c.args[0] for c in connection.execute.call_args_list))

    def test_setup_routes_only_the_selected_action_and_never_prints_private_material(self):
        profile=self.profile();target=profile.installation.document['database_targets']['migration']
        for action,function in [('install-schema','appointment_system.migrate.apply'),('initialize','tools.setup.initialize'),('register-logins','tools.setup.register'),('enroll-company','tools.setup.enroll')]:
            with ExitStack() as stack:
                stack.enter_context(patch('appointment_system.runtime.contained_release',return_value=(Path('/synthetic/appointment-system'),{})))
                stack.enter_context(patch('appointment_system.configuration.load',return_value=profile))
                connection=Mock();connection.execute.return_value.fetchone.return_value=(target['database'],target['role'])
                database=stack.enter_context(patch('tools.install.connections.migration_connection',return_value=nullcontext(connection)))
                operation=stack.enter_context(patch(function,return_value={'status':'fixture-complete'}))
                stack.enter_context(patch('sys.stdin.isatty',return_value=True));stack.enter_context(patch('builtins.input',return_value='synthetic.owner'))
                stack.enter_context(patch('getpass.getpass',return_value='Synthetic secret never printed'))
                output=stack.enter_context(redirect_stdout(io.StringIO()));errors=stack.enter_context(redirect_stderr(io.StringIO()))
                self.assertEqual(setup.main([action],environment={'BOOKING_MIGRATION_DATABASE_URL':'synthetic-private-connection'}),0)
                self.assertEqual(json.loads(output.getvalue())['action'],action);operation.assert_called_once();database.assert_called_once()
                self.assertNotIn('Synthetic secret',output.getvalue()+errors.getvalue());self.assertNotIn('synthetic-private-connection',output.getvalue()+errors.getvalue())

    def test_bind_worker_routes_with_the_installed_package_s_own_digest(self):
        # 2.0.0-rc.2 (RD-176): a new installation's set-up has a step that binds the worker to the installed release.
        profile=self.profile();digest='c'*64
        with ExitStack() as stack:
            stack.enter_context(patch('appointment_system.runtime.contained_release',return_value=(Path('/synthetic/appointment-system'),digest)))
            stack.enter_context(patch('appointment_system.configuration.load',return_value=profile))
            connection=Mock()
            database=stack.enter_context(patch('tools.install.connections.migration_connection',return_value=nullcontext(connection)))
            bound=stack.enter_context(patch('tools.setup.bind_worker',return_value={'status':'bound','before':'absent','changed':True,'release_digest':digest}))
            output=stack.enter_context(redirect_stdout(io.StringIO()));errors=stack.enter_context(redirect_stderr(io.StringIO()))
            self.assertEqual(setup.main(['bind-worker'],environment={'BOOKING_MIGRATION_DATABASE_URL':'synthetic-private-connection'}),0)
        bound.assert_called_once_with(connection,profile.installation,digest)
        database.assert_called_once_with('synthetic-private-connection',profile.installation)
        answer=json.loads(output.getvalue())
        self.assertEqual(answer,{'project':profile.installation.document['project_id'],'action':'bind-worker','status':'bound',
                                 'before':'absent','changed':True,'release_digest':digest})
        self.assertEqual(errors.getvalue(),'')
        self.assertNotIn('synthetic-private-connection',output.getvalue())

    def bind_connection(self,profile,row,*,stored=None):
        """A connection double for `bind_worker`: the owner check passes; `row` is what `worker_release` holds."""
        target=profile.installation.document['database_targets']['migration']
        connection=Mock(autocommit=True);connection.transaction.return_value=nullcontext()
        def execute(query,values=None):
            if 'current_database()' in query:return Mock(fetchone=lambda:(target['database'],target['role'],True))
            if 'SELECT specification' in query:return Mock(fetchone=lambda:((stored or profile.installation.document),))
            if 'FROM appointment_system.worker_release' in query:return Mock(fetchone=lambda:row)
            if 'site_purge' in query or 'public_read_state' in query:return Mock(fetchone=lambda:None)
            return Mock(fetchone=lambda:None)
        connection.execute.side_effect=execute
        return connection

    def test_bind_worker_binds_only_when_the_row_does_not_name_the_release(self):
        profile=self.profile();digest='d'*64
        for row,before in ((None,'absent'),(('e'*64,),'other'),((digest,),'same')):
            connection=self.bind_connection(profile,row)
            with patch('appointment_system.site_purge.pending',return_value=None),patch('appointment_system.site_purge.committed'):
                answer=setup.bind_worker(connection,profile.installation,digest)
            self.assertEqual(answer,{'status':'bound','before':before,'changed':before!='same','release_digest':digest})
            queries=[call.args for call in connection.execute.call_args_list]
            binds=[query for query in queries if 'configure_worker_release' in query[0]]
            self.assertEqual(binds,[] if before=='same' else [('SELECT appointment_system.configure_worker_release(%s)',(digest,))])
            # The row is read under the owner step's locks, after the installation check, and locked for the change.
            texts=[query[0] for query in queries]
            read=texts.index(setup.WORKER_RELEASE)
            self.assertIn('FOR UPDATE',setup.WORKER_RELEASE)
            self.assertLess(texts.index('SELECT pg_advisory_xact_lock(83124,4)'),read)
            self.assertLess(next(i for i,text in enumerate(texts) if 'SELECT specification' in text),read)
            connection.transaction.assert_called_once()

    def test_bind_worker_refuses_another_installation_and_a_malformed_digest_before_writing(self):
        profile=self.profile();digest='d'*64
        other=dict(profile.installation.document,installation_id='22222222-2222-4222-8222-222222222222')
        connection=self.bind_connection(profile,None,stored=other)
        with patch('appointment_system.site_purge.pending',return_value=None),patch('appointment_system.site_purge.committed') as committed:
            with self.assertRaisesRegex(setup.SetupError,'setup_installation_mismatch'):setup.bind_worker(connection,profile.installation,digest)
        committed.assert_not_called()
        self.assertFalse(any('worker_release' in call.args[0] for call in connection.execute.call_args_list))
        for wrong in ('D'*64,'d'*63,'d'*65,{},None,'d'*63+'\n'):
            connection=self.bind_connection(profile,None)
            with self.assertRaisesRegex(setup.SetupError,'setup_release_invalid'):setup.bind_worker(connection,profile.installation,wrong)
            connection.execute.assert_not_called();connection.transaction.assert_not_called()

    def test_setup_schema_wrong_database_is_refused_before_migration(self):
        profile=self.profile();connection=Mock();connection.execute.return_value.fetchone.return_value=('wrong','wrong')
        with patch('appointment_system.runtime.contained_release',return_value=(Path('/synthetic/appointment-system'),{})),patch('appointment_system.configuration.load',return_value=profile),\
             patch('tools.install.connections.migration_connection',return_value=nullcontext(connection)),patch.object(migrate,'apply') as apply,redirect_stderr(io.StringIO()) as output:
            self.assertEqual(setup.main(['install-schema'],environment={}),1);self.assertIn('setup_target_invalid',output.getvalue());apply.assert_not_called()

    def test_setup_owner_and_registration_refusals_cannot_silently_provision_a_login(self):
        profile=self.profile();connection=Mock(autocommit=False)
        with self.assertRaises(setup.SetupError):
            with setup.owner(connection,profile.installation):self.fail('Owner not verified')
        connection.autocommit=True;connection.transaction.return_value=nullcontext()
        target=profile.installation.document['database_targets']['migration']
        def execute(query,values=None):
            if 'current_database()' in query:return Mock(fetchone=lambda:(target['database'],target['role'],True))
            if 'SELECT specification' in query:return Mock(fetchone=lambda:(profile.installation.document,))
            if 'rolcanlogin' in query:return Mock(fetchone=lambda:(True,))
            if 'SELECT purpose' in query:return Mock(fetchone=lambda:None)
            if 'provision_login' in query:return Mock(fetchone=lambda:(False,))
            return Mock()
        connection.execute.side_effect=execute
        with self.assertRaisesRegex(setup.SetupError,'login_rejected'):setup.register(connection,profile.installation)
        with self.assertRaisesRegex(setup.SetupError,'business_invalid'):setup.initialize(connection,profile.installation,None)

    def test_a_setup_script_reached_through_a_link_refuses_to_load(self):
        import importlib.util
        with tempfile.TemporaryDirectory() as directory:
            linked=Path(directory)/'linked-tools';linked.symlink_to(Path(setup.__file__).parent,target_is_directory=True)
            spec=importlib.util.spec_from_file_location('linked_setup',linked/'setup.py')
            before=list(os.sys.path)
            with self.assertRaisesRegex(SystemExit,'links are forbidden'):spec.loader.exec_module(importlib.util.module_from_spec(spec))
            self.assertEqual(os.sys.path,before)

    def test_owner_work_needs_a_declared_migration_target(self):
        facts=installation();facts['database_targets'].pop('migration',None)
        connection=Mock(autocommit=True)
        with self.assertRaisesRegex(setup.SetupError,'setup_target_invalid'):
            with setup.owner(connection,Installation.parse(facts)):self.fail('Owner not verified')
        connection.transaction.assert_not_called()

    def test_calendar_cutover_refuses_a_profile_the_database_did_not_confirm(self):
        from appointment_system.serialization import fingerprint
        facts=self.profile().installation.document
        facts|={'resource_notifications':{'asha':'asha@example.test'},'resource_calendars':{'asha':'asha@example.test'}}
        profile=Installation.parse(facts);target=facts['database_targets']['migration']
        expected,worker,new_worker=fingerprint(profile.document),'a'*64,'b'*64
        connection=Mock(autocommit=True);connection.transaction.return_value=nullcontext()
        def execute(query,values=None):
            if 'current_database()' in query:return Mock(fetchone=lambda:(target['database'],target['role'],True))
            if 'SELECT specification' in query:return Mock(fetchone=lambda:(profile.document,))
            if 'control_product_state' in query:return Mock(fetchone=lambda:(False,False))
            if 'worker_release' in query:return Mock(fetchone=lambda:(worker,None,None))
            if 'EXISTS(' in query:return Mock(fetchone=lambda:(False,))
            if 'configure_resource_calendars' in query:return Mock(fetchone=lambda:({'profile_digest':'0'*64},))
            return Mock()
        connection.execute.side_effect=execute
        with self.assertRaisesRegex(setup.SetupError,'setup_installation_mismatch'):
            setup.configure_resource_calendars(connection,profile,expected_profile=expected,expected_worker=worker,new_worker=new_worker)
        self.assertTrue(any('configure_worker_release' in call.args[0] for call in connection.execute.call_args_list))

    def test_schema_entrypoint_pins_tls_and_redacts_driver_errors(self):
        profile=self.profile();connection=Mock()
        for failure in (False,True):
            with ExitStack() as stack:
                stack.enter_context(patch('appointment_system.runtime.contained_release',return_value=(Path('/synthetic/appointment-system'),{})))
                stack.enter_context(patch('appointment_system.configuration.load'));stack.enter_context(patch('appointment_system.configuration.installation',return_value=profile.installation.document))
                stack.enter_context(patch.object(migrate,'checked_config',return_value={'host':'synthetic.example.test'}))
                connect=stack.enter_context(patch.object(psycopg,'connect',return_value=nullcontext(connection)))
                stack.enter_context(patch.object(migrate,'apply',side_effect=psycopg.OperationalError('synthetic-secret') if failure else None))
                out=stack.enter_context(redirect_stdout(io.StringIO()))
                if failure:
                    with self.assertRaises(SystemExit) as raised:migrate.main()
                    self.assertNotIn('synthetic-secret',str(raised.exception))
                else:migrate.main();self.assertIn('verified and installed',out.getvalue())
                self.assertEqual(connect.call_args.kwargs['sslmode'],'verify-full');self.assertEqual(connect.call_args.kwargs['channel_binding'],'require');self.assertTrue(connect.call_args.kwargs['autocommit'])
