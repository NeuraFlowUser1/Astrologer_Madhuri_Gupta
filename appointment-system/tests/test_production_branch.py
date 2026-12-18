"""Chunk 04 D6 (RD-86): each website's publishing branch for its background workflows, ported from 1.0.2-rc.3's
`tests/test_production_branch.py` to 2.0 (RD-41: the files hold no repository and no owner). Configured branch
acceptance and refusal through the actual operational commands; no network."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from appointment_system.backup.protocol import BackupError
from tools.automation import backup, eligibility, monitor, trigger
from tools.automation.production import (
    FIELDS, WORKFLOWS, ProductionBranchError, branch_name, configuration_branch, read_settings, render_workflow,
    rendered_workflows, settings_branch,
)
from tools.install.monitor import prepare
from tools.install.package import PackageError
from . import test_monitor as monitor_fixtures
from . import test_monitor_install as install_fixtures
from . import test_backup_automation_commands as backup_fixtures
from . import test_backup_trigger as trigger_fixtures


ROOT = Path(__file__).resolve().parents[1]


class ProductionBranchContract(unittest.TestCase):
    def helper(self, kind):
        value = kind()
        value.setUp()
        self.addCleanup(value.doCleanups)
        return value

    def test_bounded_ascii_names_also_pass_actual_git_branch_validation(self):
        for name in ('main', 'prod', 'release/prod-v2', 'Prod_2.1', 'a' * 200):
            with self.subTest(name=name):
                self.assertEqual(branch_name(name), name)
                checked = subprocess.run(['git', 'check-ref-format', '--branch', name],
                                         capture_output=True, text=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)
        for name in (None, True, 1, '', 'a' * 201, 'HEAD', '-prod', '.prod', 'a..b',
                     'a//b', '/prod', 'prod/', 'a/.private', 'a/end.', 'a/file.lock',
                     'a/file.LOCK', 'prod\n', 'prod name', 'prod:other', 'a@{1}',
                     'refs/*', '$(printf synthetic)', 'a[prod]'):
            with self.subTest(name=name), self.assertRaisesRegex(ProductionBranchError, 'branch_invalid'):
                branch_name(name)

    def test_version_one_stays_main_and_version_two_is_explicit_without_unknown_keys(self):
        fields = FIELDS['monitor.json']
        base = {'version': 1, 'installation_id': 'x', 'environment': 'production', 'cron': monitor.CRON}
        self.assertEqual(configuration_branch(base, fields), 'main')
        self.assertEqual(configuration_branch(base | {'version': 2, 'production_branch': 'prod'}, fields), 'prod')
        invalid = [None, [], {}, base | {'version': True}, base | {'version': 1.0}, base | {'version': 3},
                   base | {'version': 2}, base | {'production_branch': 'prod'},
                   base | {'version': 2, 'production_branch': 'prod', 'extra': 1},
                   base | {'version': 2, 'production_branch': 'prod', 'repository': 'Owner/Repo'},
                   {'version': 2, 'production_branch': 'prod'}, base | {'version': 2, 'production_branch': False}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ProductionBranchError):
                configuration_branch(value, fields)
        self.assertEqual(FIELDS['backup.json'], {'version', 'installation_id', 'environment', 'folder', 'folder_name',
                                                 'cron', 'retention'})

    def test_three_trusted_workflows_pin_guards_and_source_filter_to_the_same_branch(self):
        for name in ('appointment-background-monitor.yml', 'appointment-database-backup.yml',
                     'appointment-backup-validation.yml'):
            body = (ROOT / 'deploy/workflows' / name).read_bytes()
            self.assertEqual(render_workflow(name, body), body)
            for branch in ('prod', 'release/prod-v2'):
                rendered = render_workflow(name, body, branch).decode()
                self.assertNotIn('refs/heads/main', rendered)
                self.assertIn("github.ref == 'refs/heads/" + branch + "'", rendered)
                self.assertIn("github.event.repository.visibility == 'public'", rendered)
                self.assertIn("github.event.repository.fork) == 'false'", rendered)
                self.assertEqual(rendered.count("github.ref == 'refs/heads/" + branch + "'"), WORKFLOWS[name][0])
                if name == 'appointment-backup-validation.yml':
                    self.assertIn('branches: [' + branch + ']', rendered)
            for invalid in (None, b'\xff', body.replace(b'refs/heads/main', b'refs/heads/foreign'),
                            body + b'\n# refs/heads/foreign'):
                with self.assertRaisesRegex(ProductionBranchError, 'workflow_invalid'):
                    render_workflow(name, invalid, 'prod')
        with self.assertRaises(ProductionBranchError):
            render_workflow('foreign.yml', b'', 'prod')
        with self.assertRaises(ProductionBranchError):
            render_workflow([], b'', 'prod')

    def test_backup_eligibility_pins_repository_event_runner_and_source_to_prod(self):
        repository = {'full_name': 'Owner/Repo', 'default_branch': 'prod', 'visibility': 'public',
                      'private': False, 'fork': False, 'archived': False, 'disabled': False}
        environment = {'GITHUB_REPOSITORY': 'Owner/Repo', 'GITHUB_REF': 'refs/heads/prod',
                       'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'Linux'}
        source = {'path': eligibility.WORKFLOW, 'head_branch': 'prod', 'status': 'completed',
                  'conclusion': 'success', 'event': 'schedule', 'repository': repository,
                  'head_repository': repository, 'id': 123, 'run_attempt': 1, 'head_sha': 'a' * 40}
        eligibility.eligible(repository, 'Owner/Repo', branch='prod')
        eligibility.runner(environment, 'Owner/Repo', {'repository': repository}, branch='prod')
        self.assertEqual(eligibility.source_run(source, repository, 'Owner/Repo', '123', branch='prod'),
                         ('123', '1', 'a' * 40))
        for change in ({'default_branch': 'main'}, {'private': True}, {'fork': True},
                       {'full_name': 'Foreign/Repo'}, {'disabled': True}):
            with self.assertRaises(BackupError):
                eligibility.eligible(repository | change, 'Owner/Repo', branch='prod')
        for ref in ('refs/heads/main', 'refs/heads/dev', 'refs/tags/prod', 'refs/pull/1/merge'):
            with self.assertRaises(BackupError):
                eligibility.runner(environment | {'GITHUB_REF': ref}, 'Owner/Repo',
                                   {'repository': repository}, branch='prod')
        for change in ({'head_branch': 'main'}, {'conclusion': 'failure'}, {'event': 'pull_request'},
                       {'head_repository': {'full_name': 'Foreign/Repo'}}):
            with self.assertRaises(BackupError):
                eligibility.source_run(source | change, repository, 'Owner/Repo', '123', branch='prod')
        for branch in (None, False, 'a..b'):
            with self.assertRaisesRegex(BackupError, 'branch_invalid'):
                eligibility.eligible(repository, 'Owner/Repo', branch=branch)

    def test_actual_prod_monitor_checks_fresh_default_before_reading_any_health(self):
        helper = self.helper(monitor_fixtures.MonitorTests)
        path = helper.settings / 'monitor.json'
        config = json.loads(path.read_text()) | {'version': 2, 'production_branch': 'prod'}
        path.write_text(json.dumps(config))
        helper.repository['default_branch'] = 'prod'
        helper.event.write_text(json.dumps({'repository': helper.repository, 'schedule': monitor.CRON}))
        helper.env['GITHUB_REF'] = 'refs/heads/prod'
        self.assertEqual(helper.run_monitor(), {'status': 'healthy', 'booking_enabled': False})
        self.assertEqual(len(helper.calls), 5)
        helper.calls.clear()
        for ref in ('refs/heads/main', 'refs/heads/dev', 'refs/tags/prod'):
            with self.assertRaisesRegex(monitor.MonitorError, 'runner'):
                helper.run_monitor(helper.env | {'GITHUB_REF': ref})
        self.assertEqual(helper.calls, [])
        url = 'https://api.github.com/repos/' + helper.repository['full_name']
        helper.responses[url] = helper.repository | {'default_branch': 'main'}
        with self.assertRaisesRegex(monitor.MonitorError, 'repository'):
            helper.run_monitor()
        self.assertEqual(len(helper.calls), 1)
        for invalid in ({'version': 2}, {'version': 1, 'production_branch': 'prod'},
                        {'version': 2, 'production_branch': False}):
            body = dict(config)
            body.pop('production_branch')
            body.update(invalid)
            path.write_text(json.dumps(body))
            with self.assertRaisesRegex(monitor.MonitorError, 'profile'):
                monitor.public(helper.settings / 'project.json', helper.env)
        with self.assertRaisesRegex(monitor.MonitorError, 'profile'):
            monitor.eligible(helper.repository, helper.repository['full_name'], branch=False)

    def test_actual_backup_source_selection_rechecks_configured_branch_for_all_duties(self):
        helper = self.helper(backup_fixtures.BackupCommandBoundaries)
        config = helper.config | {'version': 2, 'production_branch': 'prod'}
        repository = helper.base.repo | {'default_branch': 'prod'}
        record = helper.base.run | {'head_branch': 'prod'}
        environment = helper.base.env | {'GITHUB_REF': 'refs/heads/prod', 'GITHUB_EVENT_NAME': 'schedule',
            'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40, 'GITHUB_TOKEN': 'synthetic'}
        event = {'repository': repository, 'schedule': config['cron']}
        args = SimpleNamespace(source_run='123', source_attempt='1', source_commit='a' * 40)
        with patch.object(backup, 'github_read', side_effect=[repository]):
            self.assertEqual(backup.checked_source(environment, event, config, 'export', args),
                             ('123', '1', 'a' * 40))
        for mode in ('validate', 'retain'):
            with patch.object(backup, 'github_read', side_effect=[repository, record]):
                self.assertEqual(backup.checked_source(environment | {'GITHUB_EVENT_NAME': 'workflow_run'},
                    event | {'workflow_run': {'id': 123}}, config, mode, args), ('123', '1', 'a' * 40))
        with patch.object(backup, 'github_read', return_value=repository | {'default_branch': 'main'}):
            with self.assertRaises(BackupError):
                backup.checked_source(environment, event, config, 'export', args)
        with patch.object(backup, 'github_read') as read:
            with self.assertRaises(BackupError):
                backup.checked_source(environment | {'GITHUB_REF': 'refs/heads/main'}, event, config, 'export', args)
            read.assert_not_called()

    def test_actual_trigger_never_promotes_an_old_main_run_to_prod_authority(self):
        helper = self.helper(trigger_fixtures.BackupTriggerTests)
        helper.repository['default_branch'] = 'prod'
        helper.record['head_branch'] = 'prod'
        helper.event['repository'] = deepcopy(helper.repository)
        helper.environment['GITHUB_REF'] = 'refs/heads/prod'
        trigger.public_settings.return_value = {'repository': helper.repository['full_name'],
                                                'production_branch': 'prod'}
        helper.run_trigger()
        self.assertIn('source_run=123', helper.output.read_text())
        helper.output.unlink()
        helper.record['head_branch'] = 'main'
        with self.assertRaises(BackupError):
            helper.run_trigger()
        self.assertFalse(helper.output.exists())

    def test_monitor_preparation_renders_prod_and_preserves_existing_owner_main_files(self):
        helper = self.helper(install_fixtures.MonitorPreparation)
        report = prepare(helper.project, expected_root=helper.project, repository=helper.repository,
                         production_branch='prod')
        config = json.loads(helper.config.read_text())
        self.assertEqual((config['version'], config['production_branch']), (2, 'prod'))
        self.assertIn(b"refs/heads/prod", helper.workflow.read_bytes())
        self.assertNotIn(b"refs/heads/main", helper.workflow.read_bytes())
        self.assertFalse(report['published'])
        before = [helper.config.read_bytes(), helper.workflow.read_bytes()]
        with self.assertRaisesRegex(PackageError, 'existing monitoring'):
            helper.prepare()
        self.assertEqual(before, [helper.config.read_bytes(), helper.workflow.read_bytes()])
        with self.assertRaisesRegex(PackageError, 'valid production branch'):
            prepare(helper.project, expected_root=helper.project, repository=helper.repository,
                    production_branch='prod\n')



    def test_version_two_backup_file_is_validated_before_source_selection(self):
        helper = self.helper(backup_fixtures.BackupCommandBoundaries)
        config = helper.config | {'version': 2, 'production_branch': 'prod'}
        saved_v2 = helper.saved | {'version': 2, 'production_branch': 'prod'}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / 'appointment-system'
            package.mkdir()
            settings = root / 'appointment-settings'
            settings.mkdir()
            profile = settings / 'project.json'
            profile.write_text('{}')
            saved = settings / 'backup.json'
            with patch.object(backup, 'ROOT', package), patch.object(backup, 'load'), patch.object(
                    backup, 'installation', return_value=helper.facts):
                saved.write_text(json.dumps(saved_v2))
                self.assertEqual(backup.public_settings(profile, helper.source), config)
                for change in ({'version': 1}, {'production_branch': False}, {'extra': 1},
                               {'owner_email': 'foreign@example.test'}, {'production_branch': 'a..b'}):
                    saved.write_text(json.dumps(saved_v2 | change))
                    with self.assertRaises(BackupError):
                        backup.public_settings(profile, helper.source)
                missing = dict(saved_v2)
                del missing['production_branch']
                saved.write_text(json.dumps(missing))
                with self.assertRaises(BackupError):
                    backup.public_settings(profile, helper.source)

    def test_production_cli_flag_and_invalid_template_refuse_without_disclosing_input(self):
        import contextlib
        import io
        import runpy
        import sys
        import warnings
        helper = self.helper(install_fixtures.MonitorPreparation)
        argv = ['tools.install.monitor', str(helper.project), '--expected-root', str(helper.project),
                '--repository', helper.repository, '--production-branch', 'prod']
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()) as output:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', RuntimeWarning)
                runpy.run_module('tools.install.monitor', run_name='__main__')
        self.assertFalse(json.loads(output.getvalue())['published'])
        self.assertEqual(json.loads(helper.config.read_text())['production_branch'], 'prod')
        with patch.object(sys, 'argv', argv[:-1] + ['private invalid branch']):
            with warnings.catch_warnings(), self.assertRaises(SystemExit) as caught:
                warnings.simplefilter('ignore', RuntimeWarning)
                runpy.run_module('tools.install.monitor', run_name='__main__')
        self.assertNotIn('private invalid branch', str(caught.exception))
        helper.config.unlink()
        helper.workflow.unlink()
        template = helper.package / 'deploy/workflows/appointment-background-monitor.yml'
        template.write_text('malformed managed workflow')
        from tools.install.package import build
        build(helper.package, release='2.0.0-rc.1', test_copy=True)
        with self.assertRaisesRegex(PackageError, 'workflow is invalid'):
            prepare(helper.project, expected_root=helper.project, repository=helper.repository,
                    production_branch='prod')
        self.assertFalse(helper.config.exists())
        self.assertFalse(helper.workflow.exists())


class WebsiteWorkflows(unittest.TestCase):
    """The workflows a website already has, rendered for the one branch its automation files name (install and
    move)."""

    def test_one_branch_for_both_files_main_when_neither(self):
        backup_v2 = {'version': 2, 'installation_id': 'x', 'environment': 'production', 'folder': 'f', 'folder_name': 'n',
                     'cron': '37 1 * * *', 'retention': {}, 'production_branch': 'prod'}
        monitor_v2 = {'version': 2, 'installation_id': 'x', 'environment': 'production', 'cron': monitor.CRON,
                      'production_branch': 'prod'}
        self.assertEqual(settings_branch({}), 'main')
        self.assertEqual(settings_branch({'backup.json': backup_v2, 'monitor.json': monitor_v2}), 'prod')
        monitor_v1 = {key: value for key, value in monitor_v2.items() if key != 'production_branch'} | {'version': 1}
        self.assertEqual(settings_branch({'monitor.json': monitor_v1}), 'main')
        with self.assertRaisesRegex(ProductionBranchError, 'configuration_invalid'):
            settings_branch({'backup.json': backup_v2, 'monitor.json': monitor_v1})

    def test_rendered_from_the_sealed_templates_main_byte_for_byte(self):
        names = set(WORKFLOWS)
        plain = rendered_workflows(ROOT, {}, names)
        for name in names:
            self.assertEqual(plain[name], (ROOT / 'deploy/workflows' / name).read_bytes())
        monitor_v2 = {'version': 2, 'installation_id': 'x', 'environment': 'production', 'cron': monitor.CRON,
                      'production_branch': 'prod'}
        prod = rendered_workflows(ROOT, {'monitor.json': monitor_v2}, {'appointment-database-backup.yml'})
        self.assertEqual(set(prod), {'appointment-database-backup.yml'})
        self.assertEqual(prod['appointment-database-backup.yml'].count(b"refs/heads/prod"), 2)
        with self.assertRaisesRegex(ProductionBranchError, 'workflow_invalid'):
            rendered_workflows(ROOT, {}, {'foreign.yml'})
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ProductionBranchError, 'workflow_invalid'):
                rendered_workflows(temporary, {}, {'appointment-database-backup.yml'})

    def test_the_settings_folder_is_read_strictly(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            self.assertEqual(read_settings(folder), {})
            (folder / 'monitor.json').write_text('{"version": 1}')
            self.assertEqual(read_settings(folder), {'monitor.json': {'version': 1}})
            (folder / 'backup.json').write_text('not json')
            with self.assertRaisesRegex(ProductionBranchError, 'configuration_invalid'):
                read_settings(folder)
            (folder / 'backup.json').unlink()
            (folder / 'backup.json').symlink_to(folder / 'monitor.json')
            with self.assertRaisesRegex(ProductionBranchError, 'configuration_invalid'):
                read_settings(folder)


class InstallAndMove(unittest.TestCase):
    """The workflows written at installation (all three) and at a move (those the website has), and the move keeping
    a version 2 file as it is (`move._automation`)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'website'
        templates = self.root / 'appointment-system/deploy/workflows'
        templates.mkdir(parents=True)
        for name in WORKFLOWS:
            (templates / name).write_bytes((ROOT / 'deploy/workflows' / name).read_bytes())
        self.settings = self.root / 'appointment-settings'
        self.settings.mkdir()
        self.backup_v2 = {'version': 2, 'installation_id': 'x', 'environment': 'production', 'folder': 'f', 'folder_name': 'n',
                          'cron': '37 1 * * *', 'retention': {}, 'production_branch': 'prod'}
        self.folder = self.root / '.github/workflows'

    def test_installation_writes_all_three_for_the_branch_and_never_overwrites_owner_work(self):
        from tools.automation.production import website_workflows
        (self.settings / 'backup.json').write_text(json.dumps(self.backup_v2))
        written = website_workflows(self.root)
        self.assertEqual(set(written), set(WORKFLOWS))
        for name in WORKFLOWS:
            body = (self.folder / name).read_bytes()
            self.assertNotIn(b'refs/heads/main', body)
            self.assertEqual(body.count(b'refs/heads/prod'), WORKFLOWS[name][0])
        self.assertEqual(website_workflows(self.root), written)
        (self.folder / 'appointment-background-monitor.yml').write_text('owner work')
        with self.assertRaisesRegex(ProductionBranchError, 'workflow_conflict'):
            website_workflows(self.root)
        self.assertEqual((self.folder / 'appointment-background-monitor.yml').read_text(), 'owner work')
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), sorted(WORKFLOWS))

    def test_a_move_rewrites_only_the_workflows_the_website_has(self):
        from tools.automation.production import website_workflows
        (self.settings / 'backup.json').write_text(json.dumps(self.backup_v2))
        self.folder.mkdir(parents=True)
        (self.folder / 'appointment-database-backup.yml').write_text('the 1.x workflow')
        written = website_workflows(self.root, existing_only=True)
        self.assertEqual(set(written), {'appointment-database-backup.yml'})
        self.assertEqual((self.folder / 'appointment-database-backup.yml').read_bytes(), written['appointment-database-backup.yml'])
        self.assertIn(b'refs/heads/prod', written['appointment-database-backup.yml'])
        self.assertFalse((self.folder / 'appointment-background-monitor.yml').exists())
        self.assertEqual(website_workflows(self.root, existing_only=True), written)

    def test_unsafe_places_are_refused(self):
        from tools.automation.production import website_workflows
        (self.root / '.github').write_text('not a folder')
        with self.assertRaisesRegex(ProductionBranchError, 'workflow_invalid'):
            website_workflows(self.root)
        (self.root / '.github').unlink()
        self.folder.mkdir(parents=True)
        (self.folder / 'appointment-database-backup.yml').mkdir()
        with self.assertRaisesRegex(ProductionBranchError, 'workflow_invalid'):
            website_workflows(self.root, existing_only=True)

    def test_the_move_keeps_version_two_and_writes_the_workflows_at_step_4(self):
        from tools.install import move
        old_backup = dict(self.backup_v2, owner_email='practice@example.test', repository='Owner/Repo')
        old_monitor = {'version': 2, 'installation_id': 'x', 'environment': 'production', 'repository': 'Owner/Repo',
                       'cron': monitor.CRON, 'production_branch': 'prod'}
        automation = move._automation({'appointment-settings/backup.json': json.dumps(old_backup).encode(),
                                       'appointment-settings/monitor.json': json.dumps(old_monitor).encode()})
        self.assertEqual(automation['backup.json'], self.backup_v2)
        self.assertEqual(automation['monitor.json']['production_branch'], 'prod')
        self.assertEqual(automation['monitor.json']['version'], 2)
        conversion = {'installation_changes': {'committed': {'installation_id': 'x'}}, 'document': {'version': 3},
                      'automation': automation}
        self.folder.mkdir(parents=True)
        (self.folder / 'appointment-background-monitor.yml').write_text('the 1.x workflow')
        evidence = move._settings(self.root, conversion, [])
        self.assertIn('.github/workflows/appointment-background-monitor.yml', evidence)
        self.assertNotIn('.github/workflows/appointment-database-backup.yml', evidence)
        self.assertIn(b"refs/heads/prod", (self.folder / 'appointment-background-monitor.yml').read_bytes())
        self.assertEqual(json.loads((self.settings / 'monitor.json').read_text())['production_branch'], 'prod')
        monitor_v1 = {key: value for key, value in automation['monitor.json'].items() if key != 'production_branch'}
        conversion['automation'] = {'backup.json': self.backup_v2, 'monitor.json': monitor_v1 | {'version': 1}}
        with self.assertRaises(move.MoveError) as caught:
            move._settings(self.root, conversion, [])
        self.assertEqual(str(caught.exception), 'move_workflows_invalid')

    def test_the_command_line_needs_the_git_root_and_prints_no_input(self):
        import contextlib
        import io
        from tools.automation import production
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            self.assertEqual(production.main([str(self.root), '--expected-root', str(self.root)]), 1)
        self.assertIn('fresh clone', printed.getvalue())
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(production.main([str(self.root), '--expected-root', str(self.root)]), 0)
        self.assertEqual(json.loads(out.getvalue()), {'status': 'prepared', 'workflows': sorted(WORKFLOWS), 'published': False})
        (self.folder / 'appointment-backup-validation.yml').write_text('owner work')
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            self.assertEqual(production.main([str(self.root), '--expected-root', str(self.root)]), 1)
        self.assertEqual(json.loads(printed.getvalue()), {'status': 'failed', 'code': 'automation_workflow_conflict'})
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed), patch.object(production, 'website_workflows', side_effect=OSError('private')):
            self.assertEqual(production.main([str(self.root), '--expected-root', str(self.root)]), 1)
        self.assertEqual(json.loads(printed.getvalue())['code'], 'automation_workflow_invalid')


if __name__ == '__main__':
    unittest.main()
