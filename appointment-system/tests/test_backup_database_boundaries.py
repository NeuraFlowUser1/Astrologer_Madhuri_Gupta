"""Isolated restore failures preserve ownership and never imply a verified backup."""
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock,Mock,patch
import psycopg
from appointment_system.backup import database
from appointment_system.backup.protocol import INVARIANT_NAMES,BackupError,invariant_digest
from appointment_system.connection import StorageUnavailable
from .backup_fixtures import counting_answer

class BackupProcessBoundaries(unittest.TestCase):
 def test_migration_manifest_requires_real_release_files(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   with self.assertRaisesRegex(BackupError,'migrations_invalid'):database.migration_hashes(root)
   (root/'001_valid.sql').write_text('SELECT 1;');self.assertEqual(len(database.migration_hashes(root)['001_valid.sql']),64)
   (root/'002_link.sql').symlink_to(root/'001_valid.sql')
   with self.assertRaisesRegex(BackupError,'migrations_invalid'):database.migration_hashes(root)

 def test_dump_process_receives_password_only_through_environment_and_enforces_read_only_tls(self):
  with tempfile.TemporaryDirectory() as directory:
   ca=Path(directory)/'ca.pem';ca.write_text('synthetic certificate')
   config=dict(host='synthetic.invalid',dbname='synthetic',user='backup',password='synthetic-private-password',sslrootcert=str(ca))
   with patch.object(database.subprocess,'Popen',return_value=Mock()) as start:
    database.start_dump(config,{'postgres_major':16,'snapshot':'synthetic-snapshot'})
   args=start.call_args.args[0];env=start.call_args.kwargs['env']
   self.assertNotIn(config['password'],' '.join(args));self.assertEqual(env['PGPASSWORD'],config['password']);self.assertEqual(env['PGSSLMODE'],'verify-full');self.assertIn('default_transaction_read_only=on',env['PGOPTIONS']);self.assertIn('--snapshot=synthetic-snapshot',args)
   for snapshot in ({'postgres_major':17,'snapshot':'x'},):
    with self.assertRaisesRegex(BackupError,'dump_tool_invalid'):database.start_dump(config,snapshot)
   with patch.object(database.subprocess,'Popen',side_effect=OSError('private process detail')):
    with self.assertRaisesRegex(BackupError,'^backup_dump_start_failed$'):database.start_dump(config,{'postgres_major':16,'snapshot':'x'})

 def source(self,**connect):
  target={'database_targets':{'backup':{'host':'synthetic.invalid'}}}
  config={'host':'synthetic.invalid','password':'synthetic-pw'}
  return (patch.object(database,'installation',return_value=target),patch.object(database,'checked_config',return_value=config),
          patch.object(database.psycopg,'connect',**connect))

 def test_source_opens_read_only_with_verified_tls_inside_one_transaction(self):
  connection=MagicMock();installed,checked,connect=self.source(return_value=connection)
  with installed,checked,connect as opened,database.source_connection('synthetic-dsn') as (session,config):
   self.assertIs(session,connection.__enter__.return_value);session.transaction.assert_called_once_with()
  settings=opened.call_args.kwargs
  self.assertEqual((settings['sslmode'],settings['channel_binding']),('verify-full','require'))
  self.assertIn('default_transaction_read_only=on',settings['options']);self.assertEqual(config,settings)

 def test_source_failures_stay_fixed_codes_and_a_backup_error_passes_through(self):
  installed,checked,connect=self.source(side_effect=psycopg.OperationalError('synthetic-private-password'))
  with installed,checked,connect,self.assertRaisesRegex(BackupError,'^backup_snapshot_unavailable$'):
   with database.source_connection('synthetic-dsn'):self.fail('No connection may open.')
  installed,checked,connect=self.source()
  with installed,checked as refused,connect:
   refused.side_effect=StorageUnavailable('synthetic-private-password')
   with self.assertRaisesRegex(BackupError,'^backup_snapshot_unavailable$'):
    with database.source_connection('synthetic-dsn'):self.fail('No connection may open.')
  installed,checked,connect=self.source(return_value=MagicMock())
  with installed,checked,connect,self.assertRaisesRegex(BackupError,'^backup_inner_failure$'):
   with database.source_connection('synthetic-dsn'):raise BackupError('backup_inner_failure')

 def test_export_hands_the_opened_source_to_the_dump(self):
  hooks=[]
  @contextmanager
  def opened(dsn,*,before=None):
   # 2.0.0-rc.2 (fix D): the pinned dump image is fetched once the source is open, before its snapshot.
   hooks.append(before);yield 'synthetic-connection',{'host':'synthetic.invalid'}
  with patch.object(database,'source_connection',opened),patch.object(database,'export_connection',return_value={'saved':True}) as export,patch.object(database,'start_dump') as dump:
   self.assertEqual(database.export_age('synthetic-dsn','identity','ledger','tables','destination','recipient','binary'),{'saved':True})
   export.call_args.kwargs['dump_factory']({'snapshot':'x'})
  self.assertEqual(export.call_args.args,('synthetic-connection','identity','ledger','tables','destination','recipient','binary'))
  dump.assert_called_once_with({'host':'synthetic.invalid'},{'snapshot':'x'})
  self.assertEqual(hooks,[database.pull_image])

 def test_failed_dump_removes_partial_ciphertext_and_always_closes_process(self):
  for failure in [BackupError('encryption_failed'),OSError('private-detail'),subprocess.TimeoutExpired('synthetic',1),None]:
   with self.subTest(failure=failure),tempfile.TemporaryDirectory() as directory:
    destination=Path(directory)/'archive.age';process=Mock();process.stdout=BytesIO(b'synthetic');process.wait.return_value=1
    def encrypt(*args):
     destination.write_bytes(b'partial ciphertext')
     if failure:raise failure
    with patch.object(database,'capture',return_value={'snapshot':'synthetic'}),patch.object(database,'encrypt',side_effect=encrypt),patch.object(database,'stop') as stop,patch.object(database.threading,'Timer') as timer:
     with self.assertRaises(BackupError):database.export_connection(None,None,{},[],destination,'synthetic','synthetic',dump_factory=lambda _:process)
    self.assertFalse(destination.exists());self.assertTrue(process.stdout.closed);timer.return_value.cancel.assert_called_once();stop.assert_called_once_with(process)

 def test_a_finished_dump_returns_its_snapshot(self):
  process=Mock();process.stdout=BytesIO(b'synthetic');process.wait.return_value=0
  with patch.object(database,'capture',return_value={'snapshot':'synthetic'}),patch.object(database,'encrypt'),patch.object(database,'stop'),patch.object(database.threading,'Timer'):
   self.assertEqual(database.export_connection(None,None,{},[],'destination','synthetic','synthetic',dump_factory=lambda _:process),{'snapshot':'synthetic'})

 def test_cleanup_of_a_container_already_gone_only_confirms_nothing_remains(self):
  target=database.IsolatedPostgres(16)
  with patch.object(database.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout=b'')),patch.object(target,'run',return_value=b'') as run:target.close()
  self.assertEqual(run.call_count,1);self.assertEqual(run.call_args.args[0][0],'ps')

 def test_a_failed_restore_stream_still_stops_the_process_when_closing_its_input_fails(self):
  target=database.IsolatedPostgres(16);process=Mock();process.stdin=Mock(closed=False);process.stdin.close.side_effect=OSError('private')
  with patch.object(database.subprocess,'Popen',return_value=process),patch.object(database,'restore_stream',side_effect=BackupError('backup_size_limit')),patch.object(database,'stop') as stop,patch.object(database.threading,'Timer'):
   with self.assertRaisesRegex(BackupError,'backup_size_limit'):target.load(None)
  stop.assert_called_once_with(process)

 def test_restore_commands_bound_output_time_and_owned_cleanup(self):
  for value in [True,17,'16']:
   with self.assertRaisesRegex(BackupError,'version_invalid'):database.IsolatedPostgres(value)
  target=database.IsolatedPostgres(16)
  for result in [SimpleNamespace(returncode=1,stdout=b''),SimpleNamespace(returncode=0,stdout=b'x'*9)]:
   with patch.object(database.subprocess,'run',return_value=result):
    with self.assertRaisesRegex(BackupError,'command_failed'):target.run(['synthetic'],capture=True,limit=8)
  with patch.object(database.subprocess,'run',side_effect=OSError('private')):
   with self.assertRaisesRegex(BackupError,'^backup_restore_command_failed$'):target.run(['synthetic'])
  with patch.object(database.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b'foreign-owner')),patch.object(target,'run') as run:
   with self.assertRaisesRegex(BackupError,'cleanup_refused'):target.close()
   run.assert_not_called()
  with patch.object(database.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=target.owner.encode())),patch.object(target,'run',side_effect=[None,b'still-present']):
   with self.assertRaisesRegex(BackupError,'cleanup_unconfirmed'):target.close()

 def test_restore_start_and_wait_failures_cleanup_only_the_new_owned_container(self):
  # The image's fetch before the start is its own boundary (2.0.0-rc.2, review S1; the next test): here it is present.
  for failure in [OSError('private'),subprocess.TimeoutExpired('synthetic',1),SimpleNamespace(returncode=1)]:
   target=database.IsolatedPostgres(16)
   with patch.object(database,'pull_image',return_value='present'),patch.object(database.subprocess,'run',**({'side_effect':failure} if isinstance(failure,Exception) else {'return_value':failure})),patch.object(target,'close') as close:
    with self.assertRaisesRegex(BackupError,'start_failed'):target.__enter__()
    close.assert_called_once()
  target=database.IsolatedPostgres(16)
  with patch.object(database.subprocess,'run',return_value=SimpleNamespace(returncode=0)),patch.object(database.time,'monotonic',side_effect=[0,36]),patch.object(target,'close') as close:
   with self.assertRaisesRegex(BackupError,'not_ready'):target.__enter__()
   close.assert_called_once()

 def test_the_restore_image_is_fetched_before_the_container_starts_and_its_failure_keeps_its_own_code(self):
  # 2.0.0-rc.2 (review S1): on a fresh runner (the daily validation's) `docker run` would fetch the image inside its own
  # 45 seconds; the fetch now comes first, with its own limit, and a failed fetch starts and removes nothing.
  for major in (16,18):
   calls=[]
   def run(args,**kwargs):
    calls.append((args[len(database.DOCKER):],kwargs.get('timeout')))
    if args[len(database.DOCKER):][:2]==['image','inspect']:return SimpleNamespace(returncode=1)
    if args[len(database.DOCKER):][0]=='run':raise OSError('stop after the start')
    return SimpleNamespace(returncode=0,stdout=b'')
   target=database.IsolatedPostgres(major)
   with self.subTest(major=major),patch.object(database.subprocess,'run',side_effect=run),patch.object(target,'close') as close:
    with self.assertRaisesRegex(BackupError,'^backup_restore_start_failed$'):target.__enter__()
   self.assertEqual([c[0][:2] for c in calls],[['image','inspect'],['pull','--quiet'],['run','--detach']])
   self.assertEqual((calls[1][0][2],calls[1][1]),(database.IMAGES[major],database.PULL_TIMEOUT))
   self.assertEqual((calls[2][0][-1],calls[2][1]),(database.IMAGES[major],45))
  for failure in (SimpleNamespace(returncode=1),OSError('private'),subprocess.TimeoutExpired('docker',300)):
   calls=[]
   def run(args,failure=failure,**kwargs):
    calls.append(args[len(database.DOCKER):])
    if args[len(database.DOCKER):][:2]==['image','inspect']:return SimpleNamespace(returncode=1)
    if args[len(database.DOCKER):][0]=='pull':
     if isinstance(failure,Exception):raise failure
     return failure
    raise AssertionError('started after a failed fetch')
   target=database.IsolatedPostgres(16)
   with self.subTest(failure=failure),patch.object(database.subprocess,'run',side_effect=run),patch.object(target,'close') as close:
    with self.assertRaisesRegex(BackupError,'^backup_dump_image_unavailable$'):target.__enter__()
   close.assert_not_called();self.assertFalse(target.started)
   self.assertEqual([c[0] for c in calls],['image','pull'])

 def test_restore_stream_creation_and_failed_exit_never_claim_success(self):
  target=database.IsolatedPostgres(16)
  with patch.object(database.subprocess,'Popen',side_effect=OSError('private')):
   with self.assertRaisesRegex(BackupError,'command_failed'):target.load(None)
  process=Mock();process.stdin=BytesIO();process.wait.return_value=1
  with patch.object(database.subprocess,'Popen',return_value=process),patch.object(database,'restore_stream'),patch.object(database,'stop') as stop,patch.object(database.threading,'Timer') as timer:
   with self.assertRaisesRegex(BackupError,'restore_failed'):target.load(None)
  self.assertTrue(process.stdin.closed);stop.assert_called_once_with(process);timer.return_value.cancel.assert_called_once()


class RestoreProofBoundaries(unittest.TestCase):
 """A scripted restored database: each wrong answer ends the proof with its own fixed code."""
 LEDGER={'001_valid.sql':'a'*64}
 TABLE='appointment_system.installation'

 def setUp(self):
  self.identity=SimpleNamespace(installation_id='synthetic-id',project='synthetic',environment='test')
  self.manifest=dict(migrations=dict(self.LEDGER),postgres_major=16,archive_sha256='a'*64,archive_bytes=1,table_counts={self.TABLE:1},
                     restore_generation='first',generation_sequence='1')
  self.facts=dict(installation_id='synthetic-id',project='synthetic',environment='test',restore_generation='first',generation_sequence='1')
  self.answers=dict(ledger=self.LEDGER,names=[self.TABLE],count='1',invariants=dict.fromkeys(INVARIANT_NAMES,0),config=self.facts,
                    recovered=dict(enabled=False,restore_generation='second',generation_sequence='2'),closed='f')

 def restored(self):
  answers=self.answers
  class Target:
   def __enter__(self):return self
   def __exit__(self,*_):return False
   def load(self,archive):pass
   def query(self,statement):
    for mark,value in (('jsonb_object_agg(version,sha256)',json.dumps(answers['ledger'])),('jsonb_agg(n.nspname',json.dumps(answers['names'])),
                       ('jsonb_object_agg(t,n)',None),("'unvalidated_constraints'",json.dumps(answers['invariants'])),
                       ('control_snapshot',json.dumps(answers['config'])),('control_restore_barrier',json.dumps({'snapshot':answers['recovered']})),
                       ('enabled OR requested_enabled',answers['closed'])):
     # 2.0.0-rc.2 (fix C): every table's count in one call, each the scripted count.
     if mark in statement:return counting_answer(statement,lambda table:int(answers['count'])) if value is None else value
    return ''
  return Target()

 def prove(self):
  @contextmanager
  def archive(*_):yield 'synthetic-archive'
  with patch.object(database,'checked'),patch.object(database,'authenticated_archive',archive),patch.object(database,'IsolatedPostgres',lambda major:self.restored()):
   return database.validate_archive('path',self.identity,self.manifest,'identity','binary',self.LEDGER)

 def test_a_restored_database_that_answers_as_expected_gives_the_proof(self):
  self.assertEqual(self.prove(),{'migration_count':1,'invariants_digest':invariant_digest(),'restored_authority':'off_new_generation'})

 def test_each_wrong_answer_ends_the_proof_with_its_own_code(self):
  for name,value,code in (('ledger',{'002_other.sql':'b'*64},'restored_migrations_mismatch'),('names',['appointment_system.other'],'restored_relations_mismatch'),
                          ('count','2','restore_counts_mismatch'),('invariants',{'overlapping_claims':0},'restored_invariants_failed'),
                          ('invariants',dict.fromkeys(INVARIANT_NAMES,0)|{'provider_profile_mismatch':1},'restored_invariants_failed'),
                          ('config',self.facts|{'project':'foreign'},'restored_identity_mismatch'),
                          ('recovered',dict(enabled=True,restore_generation='second',generation_sequence='2'),'restore_barrier_failed'),
                          ('closed','t','restore_barrier_failed')):
   with self.subTest(name=name,code=code):
    saved=self.answers[name];self.answers[name]=value
    with self.assertRaisesRegex(BackupError,code):self.prove()
    self.answers[name]=saved

 def test_a_manifest_from_another_release_never_reaches_a_database(self):
  self.manifest['migrations']={'002_other.sql':'b'*64}
  with self.assertRaisesRegex(BackupError,'release_migrations_mismatch'):self.prove()

 def test_counting_past_its_budget_stops_the_proof(self):
  with patch.object(database,'time',Mock(monotonic=Mock(side_effect=[0,31]))),self.assertRaisesRegex(BackupError,'restore_count_timeout'):self.prove()
