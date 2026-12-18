"""Each website's publishing branch for its background workflows (chunk 04 D6, RD-86; ported from 1.0.2-rc.3).

`backup.json` and `monitor.json` version 1 keep their main-only meaning; version 2 holds exactly version 1's members
plus `production_branch`, a bounded ASCII Git-compatible name. The sealed workflow templates guard on
`refs/heads/main`; `render_workflow` pins every guard (and the validator's `workflow_run` branch filter) to the
website's branch, and leaves `main` byte for byte as it is. This module has no engine, database or provider import.
"""
import json
from pathlib import Path
import re


class ProductionBranchError(ValueError):
    pass


def branch_name(value):
    if (type(value) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', value)
            or value == 'HEAD' or '..' in value):
        raise ProductionBranchError('automation_branch_invalid')
    for part in value.split('/'):
        if not part or part.startswith('.') or part.endswith('.') or part.lower().endswith('.lock'):
            raise ProductionBranchError('automation_branch_invalid')
    return value


def configuration_branch(value, fields):
    """The branch a backup or monitor file names: `main` for version 1, its `production_branch` for version 2; any
    other member, version or branch refuses."""
    if type(value) is not dict or type(value.get('version')) is not int or value['version'] not in (1, 2):
        raise ProductionBranchError('automation_branch_configuration_invalid')
    expected = set(fields) | ({'production_branch'} if value['version'] == 2 else set())
    if set(value) != expected:
        raise ProductionBranchError('automation_branch_configuration_invalid')
    return branch_name(value['production_branch']) if value['version'] == 2 else 'main'


# Each workflow's `github.ref == 'refs/heads/main'` guards and `branches: [main]` filters. The backup workflow's second
# guard is the daily removal job (chunk 04 D7), which runs after a successful export.
WORKFLOWS = {
    'appointment-background-monitor.yml': (1, 0),
    'appointment-database-backup.yml': (2, 0),
    'appointment-backup-validation.yml': (2, 1),
}
# The members of each settings file besides `version` (RD-41: no repository and no owner in either).
FIELDS = {'backup.json': {'version', 'installation_id', 'environment', 'folder', 'folder_name', 'cron', 'retention'},
          'monitor.json': {'version', 'installation_id', 'environment', 'cron'}}


def render_workflow(name, body, production_branch='main'):
    branch = branch_name(production_branch)
    if type(name) is not str or name not in WORKFLOWS or type(body) is not bytes:
        raise ProductionBranchError('automation_workflow_invalid')
    try:
        text = body.decode('utf-8')
    except UnicodeError:
        raise ProductionBranchError('automation_workflow_invalid') from None
    guards, filters = WORKFLOWS[name]
    if (text.count("github.ref == 'refs/heads/main'") != guards
            or text.count('refs/heads/') != guards
            or text.count('branches: [main]') != filters):
        raise ProductionBranchError('automation_workflow_invalid')
    if branch == 'main':
        return body
    return text.replace('refs/heads/main', 'refs/heads/' + branch).replace(
        'branches: [main]', 'branches: [' + branch + ']').encode('utf-8')


def settings_branch(documents):
    """The one branch of a website's automation files (`{'backup.json': value, 'monitor.json': value}`, either may be
    missing): both name the same branch, `main` when neither is there."""
    branches = {configuration_branch(value, FIELDS[name]) for name, value in documents.items()}
    if len(branches) > 1:
        raise ProductionBranchError('automation_branch_configuration_invalid')
    return branches.pop() if branches else 'main'


def rendered_workflows(package, documents, present):
    """The workflows of `present` (names a website already has), rendered from the package's sealed templates for
    the branch its automation files name. Answers `{name: bytes}`."""
    branch = settings_branch(documents)
    out = {}
    for name in sorted(present):
        template = Path(package) / 'deploy/workflows' / name
        if name not in WORKFLOWS or template.is_symlink() or not template.is_file():
            raise ProductionBranchError('automation_workflow_invalid')
        out[name] = render_workflow(name, template.read_bytes(), branch)
    return out


def read_settings(settings):
    """The automation files present in a website's `appointment-settings/` folder."""
    documents = {}
    for name in FIELDS:
        path = Path(settings) / name
        if path.is_symlink():
            raise ProductionBranchError('automation_branch_configuration_invalid')
        if path.is_file():
            try:
                documents[name] = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, UnicodeError, ValueError):
                raise ProductionBranchError('automation_branch_configuration_invalid') from None
    return documents


def website_workflows(root, *, existing_only=False):
    """Write a website's background workflows into its `.github/workflows/`, rendered for its branch (chunk 04 D6).

    At installation (`existing_only` false) every workflow is written; one already there with other content is refused
    (`automation_workflow_conflict`), so owner work is never overwritten. At a move (`existing_only` true) only the
    workflows the website already has are rewritten from the new release's templates. Answers `{name: bytes}`."""
    root = Path(root)
    folder = root / '.github' / 'workflows'
    for path in (root / '.github', folder):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ProductionBranchError('automation_workflow_invalid')
    present = {name for name in WORKFLOWS if (folder / name).exists() or (folder / name).is_symlink()}
    bodies = rendered_workflows(root / 'appointment-system', read_settings(root / 'appointment-settings'),
                                present if existing_only else set(WORKFLOWS))
    for name, body in bodies.items():
        path = folder / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ProductionBranchError('automation_workflow_invalid')
        if not existing_only and path.exists() and path.read_bytes() != body:
            raise ProductionBranchError('automation_workflow_conflict')
    for name, body in bodies.items():
        path = folder / name
        if not path.exists() or path.read_bytes() != body:
            folder.mkdir(parents=True, exist_ok=True)
            temporary = folder / ('.' + name + '.writing')
            temporary.write_bytes(body)
            temporary.replace(path)
    return bodies


def main(argv=None):
    """`python -m tools.automation.production <project> --expected-root <project>`: the three workflows for the branch
    the website's backup and monitor files name. No account, no network."""
    import argparse
    import sys
    from tools.install.package import NotGitRoot, PackageError, git_root
    parser = argparse.ArgumentParser(description='Write the background workflows for the website\'s publishing branch.')
    parser.add_argument('target', type=Path)
    parser.add_argument('--expected-root', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        root = git_root(args.target, args.expected_root)
        written = website_workflows(root)
    except NotGitRoot as error:
        print('Workflow preparation refused. ' + str(error), file=sys.stderr)
        return 1
    except (PackageError, ProductionBranchError, OSError) as error:
        code = str(error) if isinstance(error, ProductionBranchError) else 'automation_workflow_invalid'
        print(json.dumps({'status': 'failed', 'code': code}), file=sys.stderr)
        return 1
    print(json.dumps({'status': 'prepared', 'workflows': sorted(written), 'published': False}, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
