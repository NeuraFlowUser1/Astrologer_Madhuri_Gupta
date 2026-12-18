"""The target tool deletes the socket folders earlier containers of its own target left behind, and nothing else.

Docker replies are synthetic here; no container is started, stopped or erased (as `test_sql_target_safety`).
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import contextlib
import io
import json
import os
import tempfile
import unittest
from tools.checks import sql_target as module

NAME='abs-implementation-pg16'


def reply(text='',code=0):
    return SimpleNamespace(returncode=code,stdout=text,stderr='Synthetic failure')


class OrphanSockets(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.parent=Path(folder.name)
        sockets=patch.object(module,'SOCKETS',self.parent);sockets.start();self.addCleanup(sockets.stop)
        locks=patch.object(module,'_PROOF_LOCKS',{NAME:Mock()});locks.start();self.addCleanup(locks.stop)
        self.target=object.__new__(module.SQLTarget);self.target.name=NAME

    def folder(self,name,owner=NAME,label=module.LABEL):
        path=self.parent/('abs-native-socket-'+name);path.mkdir()
        (path/'proof-target').write_text(label+'\n'+owner+'\n');(path/'.s.PGSQL.5432.lock').write_text('synthetic')
        return path

    def mounts(self,*sources):
        return json.dumps([{'Type':'bind','Source':str(source),'Destination':'/var/run/postgresql'} for source in sources])

    def test_only_this_target_s_unmounted_folders_are_handed_back_and_deleted(self):
        orphan,second=self.folder('a1'),self.folder('a2');live=self.folder('live')
        other=self.folder('other',owner='abs-plug-p2-pg16');foreign=self.folder('foreign',label='foreign-purpose')
        plain=self.parent/'abs-native-socket-plain';plain.mkdir()
        linked=self.parent/'abs-native-socket-link';linked.symlink_to(orphan,target_is_directory=True)
        unrelated=self.parent/'other-folder';unrelated.mkdir();(unrelated/'proof-target').write_text(module.LABEL+'\n'+NAME+'\n')
        replies=[reply('c1\nc2\n'),reply(self.mounts(live)+'\nnull\n'),reply(),reply()]
        with patch.object(module,'command',side_effect=replies) as command:
            removed=self.target.sweep_orphan_sockets()
        self.assertEqual(removed,[str(orphan),str(second)])
        self.assertFalse(orphan.exists());self.assertFalse(second.exists())
        for kept in (live,other,foreign,plain,unrelated):self.assertTrue(kept.is_dir(),kept)
        self.assertTrue(linked.is_symlink())
        calls=[c.args[0] for c in command.call_args_list]
        self.assertEqual(calls[:2],[['ps','-aq','--no-trunc'],['inspect','--format','{{json .Mounts}}','c1','c2']])
        for call,path in zip(calls[2:],(orphan,second)):
            self.assertEqual(call[:2],['run','--rm'])
            self.assertEqual(call[call.index('--network')+1],'none');self.assertNotIn('-p',call)
            self.assertIn('type=bind,src='+str(path)+',dst=/handback',call)
            self.assertEqual(call[call.index('--entrypoint')+1:],['chown',module.IMAGES[NAME],'-R',f'{os.getuid()}:{os.getgid()}','/handback'])

    def test_a_folder_that_cannot_be_handed_back_stays_and_the_rest_still_go(self):
        first,second=self.folder('b1'),self.folder('b2')
        with patch.object(module,'command',side_effect=[reply(''),reply(code=1),reply()]) as command:
            self.assertEqual(self.target.sweep_orphan_sockets(),[str(second)])
        self.assertTrue(first.is_dir());self.assertFalse(second.exists())
        # No container at all: nothing to inspect, every folder of the target is an orphan.
        self.assertEqual([c.args[0][0] for c in command.call_args_list],['ps','run','run'])

    def test_when_the_mounts_cannot_be_read_nothing_is_touched(self):
        path=self.folder('c1')
        for replies in ([reply(code=1)],[reply('c1\n'),reply(code=1)]):
            with self.subTest(replies=len(replies)),patch.object(module,'command',side_effect=replies) as command:
                self.assertEqual(self.target.sweep_orphan_sockets(),[])
                self.assertFalse(any(c.args[0][0] in ('run','rm') for c in command.call_args_list))
        self.assertTrue(path.is_dir())

    def test_an_unreadable_mark_is_left_alone(self):
        path=self.folder('d1');(path/'proof-target').unlink();(path/'proof-target').mkdir()
        with patch.object(module,'command',side_effect=[reply('')]) as command:
            self.assertEqual(self.target.sweep_orphan_sockets(),[])
        self.assertEqual(command.call_count,1);self.assertTrue(path.is_dir())

    def test_without_the_proof_lock_it_refuses_before_docker(self):
        with patch.object(module,'_PROOF_LOCKS',{}),patch.object(module,'command') as command:
            with self.assertRaisesRegex(ValueError,'lock'):self.target.sweep_orphan_sockets()
        command.assert_not_called()

    def test_the_command_line_sweeps_after_preparing_and_before_stopping(self):
        output=io.StringIO();order=[]
        with patch.object(module,'SQLTarget') as target,contextlib.redirect_stdout(output):
            target.return_value.name=NAME;target.return_value.migrate.return_value=71
            for name in ('start','sweep_orphan_sockets','stop','migrate'):
                getattr(target.return_value,name).side_effect=lambda *a,name=name,**k:order.append(name) or (71 if name=='migrate' else [])
            module.main([NAME,'--reset','--native-socket'])
            self.assertEqual(order,['start','sweep_orphan_sockets','migrate'])
            order.clear();module.main([NAME,'--stop'])
            self.assertEqual(order,['sweep_orphan_sockets','stop'])



class CoreLimit(unittest.TestCase):
    """Every container is made with a hard 1-byte core-file limit, and one made without it is made again."""

    def setUp(self):
        locks=patch.object(module,'_PROOF_LOCKS',{NAME:Mock()});locks.start();self.addCleanup(locks.stop)
        self.target=object.__new__(module.SQLTarget);self.target.name=NAME
        for name in ('check_owned','_remove'):
            method=patch.object(module.SQLTarget,name);self.addCleanup(method.stop);setattr(self,name,method.start())

    def start(self,inspected,**options):
        """Starts against a synthetic Docker: `inspected` is `docker inspect`'s answer, None for no container."""
        calls=[]
        def run(arguments,*,body=None):
            calls.append(arguments)
            if arguments==['inspect',NAME]:return reply(inspected or '',0 if inspected is not None else 1)
            return reply()
        with patch.object(module,'command',side_effect=run):self.target.start(**options)
        return calls,[arguments for arguments in calls if arguments[0]=='run']

    def inspected(self,limits):
        return json.dumps([{'HostConfig':{'Ulimits':limits}}])

    def test_a_new_container_carries_the_hard_one_byte_limit(self):
        _,(run,)=self.start(None)
        self.assertEqual(run[run.index('--ulimit'):run.index('--ulimit')+2],['--ulimit','core=1:1'])
        self.assertEqual(module.CORE_LIMIT,['--ulimit','core=1:1'])
        self._remove.assert_not_called()

    def test_a_reset_makes_the_container_again_with_the_limit(self):
        _,(run,)=self.start(self.inspected([{'Name':'core','Soft':1,'Hard':1}]),reset=True)
        self._remove.assert_called_once()
        self.assertIn('core=1:1',run)

    def test_a_container_made_without_the_limit_is_made_again_without_a_reset(self):
        # A soft limit of 0 does not stop WSL's crash handler (chunk 04's review): only the hard 1-byte limit counts.
        for inspected in (self.inspected(None),self.inspected([]),self.inspected([{'Name':'core','Soft':0,'Hard':-1}]),
                          self.inspected([{'Name':'core','Soft':0,'Hard':0}]),self.inspected([{'Name':'nofile','Soft':1,'Hard':1}]),
                          '[]','[{}]','not json',''):
            with self.subTest(inspected=inspected):
                self._remove.reset_mock()
                _,(run,)=self.start(inspected)
                self._remove.assert_called_once()
                self.assertIn('core=1:1',run)

    def test_a_container_with_the_limit_is_only_started(self):
        calls,runs=self.start(self.inspected([{'Name':'nofile','Soft':9,'Hard':9},{'Name':'core','Soft':1,'Hard':1}]))
        self._remove.assert_not_called()
        self.assertEqual(runs,[])
        self.assertIn(['start',NAME],calls)

if __name__=='__main__':
    unittest.main()
