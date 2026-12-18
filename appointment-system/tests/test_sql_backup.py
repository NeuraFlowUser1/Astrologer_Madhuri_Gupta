"""Real read-only snapshot, concurrent write, age export and offline PG restore."""
from datetime import datetime,timezone
import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from uuid import uuid4
from unittest.mock import patch
import psycopg
from appointment_system.backup.database import export_connection,validate_archive,migration_hashes,IsolatedPostgres
from appointment_system.backup.snapshot import capture
from appointment_system.backup.protocol import Identity,BackupError
from appointment_system.backup.age_stream import hashed
from .test_sql_booking import BookingFixture
from .sql_store import IsolatedStore
from appointment_system.google_records import sheet_values
from appointment_system.sheet_projection import values_for
from appointment_system.serialization import fingerprint
from . import test_backup_protocol as backup_tests
from tools.checks.sql_target import literal
from .test_mail_contracts import document
from appointment_system.email_configuration import connection as mail_connection
from .test_sql_receipt_copy import ReceiptCopySQL
from . import old_rows

@unittest.skipUnless(os.environ.get('BOOKING_SQL_TEST_TARGET') and os.environ.get('BOOKING_AGE_BINARY'),
    'Owned native PostgreSQL socket and pinned native age tool are both required.')
class BackupSQL(BookingFixture):
    @classmethod
    def setUpClass(cls):
        BookingFixture.setUpClass.__func__(cls);backup_tests.NativeAge.setUpClass.__func__(cls)

    def setUp(self):
        super().setUp()
        self.db.scalar("SELECT appointment_system.provision_login('abs_backup','backup');")
        self.db.scalar("SELECT appointment_system.configure_worker_release('"+'a'*64+"');")
        self.ledger=migration_hashes(Path(__file__).resolve().parents[1]/'engine/appointment_system/migrations')
        self.tables=json.loads((Path(__file__).resolve().parents[1]/'database/relations.json').read_text())
        actual=self.db.value("SELECT jsonb_agg(n.nspname||'.'||c.relname ORDER BY c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='appointment_system' AND c.relkind IN ('r','p') AND NOT c.relispartition;")
        self.assertEqual(sorted(self.tables),actual,'The shipped backup allowlist must include every installed relation.')
        row=self.db.value("SELECT jsonb_build_object('installation',installation_id,'project',project_id,'environment',environment) FROM appointment_system.installation WHERE singleton;")
        self.scope=Identity(row['installation'],row['project'],row['environment'],'practice@example.test','a'*64)
        self.socket=self.db.native_socket()

    def connection(self):return psycopg.connect(host=self.socket,dbname='postgres',user='abs_backup')

    def dump(self,snapshot):
        self.assertIn(snapshot['postgres_major'],(16,18))
        return subprocess.Popen(['docker','exec','--user','postgres',self.db.name,'pg_dump','-U','abs_backup','-d','postgres',
            '--format=custom','--schema=appointment_system','--no-owner','--no-privileges','--snapshot='+snapshot['snapshot']],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)

    def test_native_snapshot_remains_consistent_during_write_and_restores_exactly(self):
        self.db.sql('TRUNCATE appointment_system.company_password_recoveries;')
        # Session 07 (plan section 4.4, MR-25; pass A2): the credential row written below goes too, after the recovery
        # evidence that refers to it (029), so no later module on the target meets a plug credential this test made
        # (`test_sql_plug_leases` proves the plug's identities have none).
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.company_password_recoveries;'
                        "DELETE FROM appointment_system.company_credentials WHERE username='backup.proof';")
        with psycopg.connect(host=self.socket,dbname='postgres',user='postgres',autocommit=True) as native:
            # 2.0 (064) keeps no password: an emptied, disabled credential row of a plug identity, as 064 leaves an old one.
            native.execute('SELECT appointment_system.plug_provision_identities()');subject='plug-team'
            native.execute("DELETE FROM appointment_system.company_credentials WHERE subject=%s",(subject,))
            native.execute("INSERT INTO appointment_system.company_credentials(subject,username,credential_revision,enabled) VALUES(%s,'backup.proof',1,false)",(subject,))
            revision=1
            native.execute('INSERT INTO appointment_system.company_password_recoveries(operation_id,subject,previous_revision,resulting_revision,operator_role,reason,body_hash) VALUES(%s,%s,%s,%s,session_user,%s,%s)',
                (str(uuid4()),subject,revision,revision+1,'Synthetic snapshot recovery evidence','a'*64))
        self.db.sql('TRUNCATE appointment_system.conversion_retained_enquiries,appointment_system.conversion_handover CASCADE;')
        retained=str(uuid4());handover=str(uuid4())
        self.addCleanup(self.db.sql,'TRUNCATE appointment_system.conversion_retained_enquiries,appointment_system.conversion_handover CASCADE;'
            'DELETE FROM appointment_system.enquiries WHERE request_id='+literal(retained)+';')
        self.db.sql('INSERT INTO appointment_system.enquiries(request_id,email_key,receipt_digest,request_fingerprint,payload,code_expires_at,resend_after) VALUES ('+
            literal(retained)+','+literal('a'*64)+','+literal('b'*64)+','+literal('c'*64)+",'{}',clock_timestamp(),clock_timestamp());")
        with psycopg.connect(host=self.socket,dbname='postgres',user='postgres',autocommit=True) as native:
            row=native.execute('SELECT to_jsonb(e) FROM appointment_system.enquiries e WHERE request_id=%s',(retained,)).fetchone()[0]
            # Chunk 03 (MR-13): the completed hand-over's manifest, as the retired tools wrote it (`tests/old_rows.py`).
            manifest,verified=old_rows.manifest({'enquiries':(['request_id'],[row])})
        self.db.sql('INSERT INTO appointment_system.conversion_handover(id,installation_id,source_layout,source_digest,phase,writer_roles,provider_accounts,source_counts,release_digest,completed_at,verification_manifest,verified_target_digest) SELECT '+
            literal(handover)+",installation_id,'legacy-004-31',"+literal('d'*64)+",'complete',ARRAY['synthetic_retired'],'[]','{}',"+
            literal('e'*64)+',clock_timestamp(),'+literal(manifest)+'::jsonb,'+literal(verified)+
            ' FROM appointment_system.installation WHERE singleton;')
        self.db.sql('INSERT INTO appointment_system.conversion_retained_enquiries VALUES ('+literal(handover)+','+
            literal(retained)+",'synthetic_retired',"+literal('f'*64)+",'{}');")
        # Chunk 03 (map row V-8, plan §8.2 item 2): a receipt copy exists only for a version 1 or 2 booking (053: a format 3
        # one answers `copy_unavailable`), and since 073 none can be made; this one is an old paid Meet booking with no
        # email, written by the old-row fixture as 2.0's version 1 checkout made it (shape `v1-meet-booking`), on the
        # moved website's format 3 document, as `test_sql_receipt_copy` writes them.
        booking=old_rows.OldRows(self.db).write('v1-meet-booking',state='confirmed-meet')
        self.assertEqual(self.db.scalar('SELECT state FROM appointment_system.bookings WHERE id='+literal(booking['booking'])+';'),'confirmed')
        declared=mail_connection(json.dumps(document()))
        self.db.scalar('SELECT appointment_system.configure_mail_connection('+literal({
            'account_id':declared.account_id,'active_key_id':declared.active_key_id,
            'retained_keys':list(declared.keys),'legacy_identities':document()['legacy_identities']})+'::jsonb,20,600);')
        accepted=ReceiptCopySQL.copy(self,booking)
        self.assertEqual(accepted['code'],'receipt_copy_accepted')
        ReceiptCopySQL.history(self,booking,age=120,state='suppressed')
        copy_query="SELECT jsonb_agg(to_jsonb(j) ORDER BY id) FROM appointment_system.delivery_jobs j WHERE kind='booking_receipt';"
        expected_copies=self.db.value(copy_query)
        self.db.sql('TRUNCATE appointment_system.google_workbooks,appointment_system.google_workbook_volumes CASCADE;'
            "UPDATE appointment_system.sheet_projection_turns SET last_was_current=false;"
            "INSERT INTO appointment_system.google_workbooks(role,subject,client_id,spreadsheet_id,state,connection_revision,layout_version) "
            "VALUES('client','synthetic-subject','synthetic-client','synthetic_sheet','ready',1,4);")
        self.db.scalar("SELECT appointment_system.provision_login('abs_worker','worker');")
        worker=IsolatedStore(self.db,'abs_worker');job=worker.claim_google_delivery('client_sheet')
        self.assertIsNotNone(worker.assign_sheet_row('client',job,sheet_values(job,4)))
        current=worker.claim_sheet_projection('booking','client');values=values_for(current)
        self.assertEqual(worker.approve_sheet_projection(current,values,fingerprint(values),None),'ok')
        self.db.sql('INSERT INTO appointment_system.company_sheet_reviews(operation_id,role,record_kind,record_id,sequence,actor,reason) VALUES ('+
            literal(str(uuid4()))+",'client','booking',"+literal(booking['booking'])+","+literal(current['sequence'])+
            ",'company:synthetic','Synthetic backup review');")
        operation=str(uuid4())
        self.db.sql('INSERT INTO appointment_system.historical_staff_operations VALUES('+literal(operation)+','+
            literal(booking['booking'])+",'receipt_recovery','client:synthetic',"+literal('e'*64)+",1,1,'{}'::jsonb,clock_timestamp());")
        self.db.sql('INSERT INTO appointment_system.historical_staff_appointment_history VALUES('+literal(operation)+
            ",clock_timestamp(),clock_timestamp(),86400,false,'Synthetic retained history');")
        closure=str(uuid4())
        self.db.sql('INSERT INTO appointment_system.resource_closure_actions(operation_id,actor,resource_selector,reason,starts_at,ends_at,claim_ids) VALUES ('+
            literal(closure)+",'company:synthetic','all','Synthetic backup closure history',clock_timestamp()+interval '1 day',"
            "clock_timestamp()+interval '2 days',ARRAY[]::uuid[]);")
        self.addCleanup(self.db.sql,'DELETE FROM appointment_system.resource_closure_actions WHERE operation_id='+literal(closure)+';')
        closure_query='SELECT to_jsonb(a) FROM appointment_system.resource_closure_actions a WHERE operation_id='+literal(closure)+';'
        expected_closure=self.db.value(closure_query)
        challenge=str(uuid4());provider=str(uuid4());event='evt_backup_'+uuid4().hex
        self.db.sql('INSERT INTO appointment_system.historical_verification_receipts VALUES('+literal(challenge)+','+
            literal(provider)+",'synthetic-team','contact',clock_timestamp());")
        self.db.sql('INSERT INTO appointment_system.historical_email_observations VALUES('+literal(event)+','+
            literal(provider)+",'synthetic-team','verification',"+literal(challenge)+",'email.delivered',clock_timestamp(),clock_timestamp());")
        self.addCleanup(self.db.sql,'DELETE FROM appointment_system.historical_verification_receipts WHERE challenge_id='+literal(challenge)+';')
        self.addCleanup(self.db.sql,'DELETE FROM appointment_system.historical_email_observations WHERE event_id='+literal(event)+';')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'archive.age'
            def concurrent_dump(snapshot):
                self.db.scalar("SELECT appointment_system.consume_request_limit('availability','"+'d'*64+"');",role='appointment_system_web')
                self.assertGreater(int(self.db.scalar('SELECT count(*) FROM appointment_system.request_limits;')),snapshot['table_counts']['appointment_system.request_limits'])
                return self.dump(snapshot)
            with self.connection() as connection:
                with connection.transaction():
                    facts=export_connection(connection,self.scope,self.ledger,self.tables,path,self.recipient,self.binary,dump_factory=concurrent_dump)
            self.assertGreaterEqual(facts['table_counts']['appointment_system.historical_verification_receipts'],1)
            self.assertGreaterEqual(facts['table_counts']['appointment_system.historical_email_observations'],1)
            self.assertEqual(facts['table_counts']['appointment_system.conversion_retained_enquiries'],1)
            self.assertEqual(facts['table_counts']['appointment_system.historical_staff_operations'],1)
            self.assertEqual(facts['table_counts']['appointment_system.historical_staff_appointment_history'],1)
            self.assertGreaterEqual(facts['table_counts']['appointment_system.resource_closure_actions'],1)
            self.assertEqual(facts['table_counts']['appointment_system.sheet_current_records'],1)
            self.assertEqual(facts['table_counts']['appointment_system.sheet_current_digests'],1)
            self.assertEqual(facts['table_counts']['appointment_system.company_sheet_reviews'],1)
            self.assertEqual(facts['table_counts']['appointment_system.company_password_recoveries'],1)
            self.assertEqual(facts['table_counts']['appointment_system.sheet_projection_turns'],4)
            sha,size=hashed(path)
            manifest=dict(version=1,purpose='database-export',**self.scope.fields(),source_commit='b'*40,source_run='12345',source_attempt='1',
                archive_name='appointment-'+self.scope.installation_id+'-12345-1.dump.age',archive_sha256=sha,archive_bytes=size,
                created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),schemas=['appointment_system'],database_contract=2,
                **{key:value for key,value in facts.items() if key!='snapshot'})
            restored_facts=[];original_query=IsolatedPostgres.query
            def query_with_copy_proof(target,query):
                result=original_query(target,query)
                if 'jsonb_object_agg(version,sha256)' in query:
                    self.assertEqual(original_query(target,'SELECT count(*) FROM appointment_system.bookings WHERE email IS NULL;'),'1')
                    self.assertEqual(json.loads(original_query(target,copy_query)),expected_copies)
                    self.assertEqual(json.loads(original_query(target,closure_query)),expected_closure)
                    restored_facts.append(True)
                return result
            with patch.object(IsolatedPostgres,'query',query_with_copy_proof):
                proof=validate_archive(path,self.scope,manifest,self.identity,self.binary,self.ledger)
            self.assertEqual(restored_facts,[True],'The independent restored database must preserve NULL contacts, immutable copy rows and resource closure history exactly.')
            self.assertEqual(proof['migration_count'],len(self.ledger));self.assertEqual(proof['restored_authority'],'off_new_generation')
            self.assertEqual(len(proof['invariants_digest']),64)

    def test_a_neon_made_dump_restores_without_its_own_column_options_and_any_other_unknown_option_still_refuses(self):
        """2.0.0-rc.2 (fix E, the first live move, 18 Dec 2026): a dump of a Neon database carries Neon's own column option
        (`ALTER TABLE ONLY appointment_system.<table> ALTER COLUMN <column> SET (pg_attver=N);`), which the pinned
        PostgreSQL 16 refuses. A real export is made here with ordinary column options at four places; in the decrypted
        archive (its table of contents is stored uncompressed) two of them are turned, byte for byte at the same length,
        into Neon's statement, and the archive is encrypted again. Its restore leaves those two out and keeps the others;
        an unknown option of any other name still refuses the whole restore, and so does pg_attver beside another option
        where the server does not know it (16). The pinned PostgreSQL 18 keeps an option of that name of its own on every
        column (its pg_dump leaves it out, and it accepts the statement, keeping its own value), so there the restored
        columns carry the restore server's own pg_attver and nothing from the dump."""
        columns=(('starts_at','n_distinct=5'),('ends_at','n_distinct=6'),('created_at','n_distinct=7'),
                 ('hold_expires_at','n_distinct=8, n_distinct_inherited=3'))
        for column,options in columns:
            self.db.sql('ALTER TABLE appointment_system.bookings ALTER COLUMN '+column+' SET ('+options+');')
            self.addCleanup(self.db.sql,'ALTER TABLE appointment_system.bookings ALTER COLUMN '+column+' RESET (n_distinct,n_distinct_inherited);')
        from appointment_system.backup.age_stream import authenticated_archive,encrypt,restore_stream
        import io
        with tempfile.TemporaryDirectory() as directory:
            exported=Path(directory)/'exported.age'
            with self.connection() as connection:
                with connection.transaction():
                    facts=export_connection(connection,self.scope,self.ledger,self.tables,exported,self.recipient,self.binary,dump_factory=self.dump)
            plain=io.BytesIO()
            with authenticated_archive(exported,self.identity,self.binary,*hashed(exported)) as archive:restore_stream(archive,plain)
            plain=plain.getvalue()
            # The pinned tools' own dump names no pg_attver on either version: every one below is the test's.
            self.assertNotIn(b'pg_attver',plain)
            def archive(name,replacements):
                body=plain
                for old,new in replacements:
                    self.assertEqual((len(old),body.count(old)),(len(new),1),old)
                    body=body.replace(old,new)
                path=Path(directory)/name
                encrypt(io.BytesIO(body),path,self.recipient,self.binary)
                sha,size=hashed(path)
                return path,dict(version=1,purpose='database-export',**self.scope.fields(),source_commit='b'*40,source_run='12346',
                    source_attempt='1',archive_name='appointment-'+self.scope.installation_id+'-12346-1.dump.age',archive_sha256=sha,
                    archive_bytes=size,created_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),schemas=['appointment_system'],
                    database_contract=2,**{key:value for key,value in facts.items() if key!='snapshot'})
            neon=((b'(n_distinct=5)',b'(pg_attver=12)'),(b'(n_distinct=6)',b'(pg_attver=16)'))
            left_out=[];options=[];original_load=IsolatedPostgres.load;original_query=IsolatedPostgres.query
            def load(target,stream):
                left_out.append(original_load(target,stream));return left_out[-1]
            def query(target,statement):
                if 'jsonb_object_agg(version,sha256)' in statement:
                    options.append(json.loads(original_query(target,"SELECT jsonb_object_agg(attname,coalesce(attoptions,'{}')) FROM "
                        "pg_attribute WHERE attrelid='appointment_system.bookings'::regclass AND attname IN "
                        "('id','starts_at','ends_at','created_at','hold_expires_at');")))
                return original_query(target,statement)
            def restored():
                """The restored columns' options, and the restore server's own on a column the dump sets nothing on."""
                answer,=options;own=answer.pop('id')
                if facts['postgres_major']==16:self.assertEqual(own,[])
                else:self.assertEqual(len(own),1);self.assertRegex(own[0],'^pg_attver=[0-9]+$')
                self.assertFalse({'pg_attver=12','pg_attver=16','pg_attver=17'}&{o for v in answer.values() for o in v})
                return {column:sorted(set(values)-set(own)) for column,values in answer.items()},own
            with patch.object(IsolatedPostgres,'load',load),patch.object(IsolatedPostgres,'query',query):
                path,manifest=archive('neon.age',neon)
                proof=validate_archive(path,self.scope,manifest,self.identity,self.binary,self.ledger)
                self.assertEqual(proof['restored_authority'],'off_new_generation')
                self.assertEqual(left_out,[2])
                kept,own=restored()
                self.assertEqual(kept,{'starts_at':[],'ends_at':[],'created_at':['n_distinct=7'],
                                       'hold_expires_at':['n_distinct=8','n_distinct_inherited=3']})
                self.assertTrue(all(set(own)<=set(values) for values in options[0].values()))
                # Every other unknown option still refuses the whole restore; so does pg_attver beside another option
                # where the server does not know it (16). The pinned 18 knows it, so there the restore stands with the
                # other option kept and the server's own pg_attver.
                for name,extra in (('unknown.age',(b'(n_distinct=7)',b'(zz_unknown=7)')),
                                   ('beside.age',(b'(n_distinct=8, ',b'(pg_attver=17, '))):
                    path,manifest=archive(name,neon+(extra,));left_out.clear();options.clear()
                    with self.subTest(archive=name,major=facts['postgres_major']):
                        if name=='beside.age' and facts['postgres_major']==18:
                            validate_archive(path,self.scope,manifest,self.identity,self.binary,self.ledger)
                            self.assertEqual(left_out,[2])
                            self.assertEqual(restored()[0]['hold_expires_at'],['n_distinct_inherited=3'])
                        else:
                            with self.assertRaisesRegex(BackupError,'^backup_restore_failed$'):
                                validate_archive(path,self.scope,manifest,self.identity,self.binary,self.ledger)
                            self.assertEqual((left_out,options),([],[]))

    def test_backup_login_is_readonly_and_release_and_relation_allowlist_are_checked(self):
        with self.connection() as connection:
            with connection.transaction():
                saved=capture(connection,self.scope,self.ledger,self.tables)
                self.assertEqual(saved['migrations'],self.ledger)
                with self.assertRaises(psycopg.Error):connection.execute("UPDATE appointment_system.intake_settings SET public_open=false;")
        wrong=Identity(self.scope.installation_id,self.scope.project,self.scope.environment,self.scope.owner_email,'b'*64)
        with self.assertRaises(BackupError),self.connection() as connection:
            with connection.transaction():capture(connection,wrong,self.ledger,self.tables)
        self.db.sql('CREATE TABLE appointment_system.unreleased_table(id integer);')
        try:
            with self.assertRaises(BackupError),self.connection() as connection:
                with connection.transaction():capture(connection,self.scope,self.ledger,self.tables)
        finally:self.db.sql('DROP TABLE appointment_system.unreleased_table;')
