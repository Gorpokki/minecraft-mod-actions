"""Run the zizmor and poutine steps of quality.yml on a planted pull request, in both changed-lines modes.

The base branch holds a workflow with findings. Each test adds one commit on top and runs the steps of the
workflows job and the poutine steps of the code job as GitHub Actions would: `if:` conditions, `run` steps in bash,
the sarif-changed-lines action from this repository. The zizmor-action step runs zizmor from pip with the arguments
that zizmor-action v0.8.1 builds from the step's inputs. The install steps run once, for real, before the tests.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
JOBS = yaml.safe_load((REPO / '.github/workflows/quality.yml').read_text(encoding='utf-8'))['jobs']
# The steps of each job that scan workflows. The other code job steps have their own tests.
SCANS = {'workflows': None, 'code': ('Trust the workspace for git', 'Check workflows for supply-chain risks',
                                     'Check out the composite actions',
                                     'Fail on poutine findings on changed lines')}
# zizmor-action installs zizmor from its PyPI wheel. The CI job installs the same version with pip.
ZIZMOR = shutil.which('zizmor')
EXPRESSION = re.compile(r'\$\{\{\s*(.+?)\s*\}\}')

RISKY = """name: {name}
on: pull_request_target
jobs:
  echo:
    runs-on: ubuntu-24.04
    steps:
      - run: echo "${{{{ github.event.pull_request.title }}}}"
"""


def term(text, context):
    text = text.strip()
    if text.startswith('!'):
        return not truthy(term(text[1:], context))
    if text == "''":
        return ''
    return context[text]


def truthy(value):
    return value not in (False, '', 0, None)


def evaluate(text, context):
    """`a && b || c` with GitHub's operand-returning semantics, enough for quality.yml."""
    value = None
    for alternative in text.split('||'):
        for operand in alternative.split('&&'):
            value = term(operand, context)
            if not truthy(value):
                break
        if truthy(value):
            return value
    return value


def resolve(text, context):
    whole = EXPRESSION.fullmatch(str(text).strip())
    if whole:
        return evaluate(whole[1], context)
    return EXPRESSION.sub(lambda m: str(evaluate(m[1], context)), str(text))


def runs(step, passed, context):
    """Whether a step runs: an implied success() unless the condition names cancelled(), then the condition."""
    condition = str(step.get('if', ''))
    if not passed and 'cancelled()' not in condition:
        return False
    return not condition or truthy(resolve(condition, context))


class Runner:
    """Runs job steps in one workspace with a shared RUNNER_TEMP, as one runner would."""

    def __init__(self, workspace, temp, env=None):
        self.workspace, self.temp, self.env = workspace, temp, env or {}
        self.path_file = temp / 'github_path'
        self.path_file.touch()
        self.log = []

    def shell(self, script, env, action_path=REPO):
        path = os.pathsep.join([*self.path_file.read_text().split(), os.environ['PATH']])
        result = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script],
                                cwd=self.workspace, capture_output=True, text=True,
                                env={**os.environ, **self.env, **env, 'PATH': path, 'RUNNER_TEMP': str(self.temp),
                                     'GITHUB_PATH': str(self.path_file), 'GITHUB_ACTION_PATH': str(action_path),
                                     'GITHUB_WORKSPACE': str(self.workspace),
                                     # Steps that run `git config --global` change this file, not the user's.
                                     'GIT_CONFIG_GLOBAL': str(self.temp / 'gitconfig')})
        self.log.append(result.stdout + result.stderr)
        return result.returncode == 0

    def uses(self, action, inputs, env):
        if action.startswith('actions/checkout'):
            if inputs.get('path') == '.mma-actions':
                shutil.copytree(REPO / 'sarif-changed-lines', self.workspace / '.mma-actions/sarif-changed-lines',
                                ignore=shutil.ignore_patterns('__pycache__'))
            return True
        if action.startswith('zizmorcore/zizmor-action'):
            assert inputs['advanced-security'] == 'false' and inputs['annotations'] == 'true', inputs
            online = '' if inputs['online-audits'] == 'true' else '--no-online-audits'
            return self.shell(f'{ZIZMOR} --persona=regular --format=github --collect=default '
                              f'{online} --color=always -- {inputs["inputs"]}', env)
        local = self.workspace / action
        spec = yaml.safe_load((local / 'action.yml').read_text(encoding='utf-8'))
        step = spec['runs']['steps'][0]
        context = {f'inputs.{k}': str(v.get('default', '')) for k, v in spec['inputs'].items()}
        context.update({f'inputs.{k}': str(v) for k, v in inputs.items()})
        return self.shell(step['run'], {k: str(resolve(v, context)) for k, v in step['env'].items()}, local)

    def job(self, name, changed_lines_only, base, steps=None):
        """Run the named steps of a job; return True when the job passes."""
        # Each job starts from a fresh checkout, without the composite actions an earlier job checked out.
        shutil.rmtree(self.workspace / '.mma-actions', ignore_errors=True)
        context = {'inputs.changed-lines-only': changed_lines_only, 'env.BASE': base, 'runner.temp': str(self.temp),
                   'cancelled()': False, 'inputs.actions-ref': 'local'}
        env = {'BASE': base, 'CHANGED_LINES_ONLY': str(changed_lines_only).lower()}
        passed = True
        for step in (s for s in JOBS[name]['steps'] if not steps or s.get('name') in steps):
            if not runs(step, passed, context):
                continue
            inputs = {k: resolve(v, context) for k, v in step.get('with', {}).items()}
            ok = self.uses(step['uses'], inputs, env) if 'uses' in step else self.shell(step['run'], env)
            passed = passed and ok
        return passed


class WorkflowScanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = tempfile.TemporaryDirectory()
        installer = Runner(Path(cls.tools.name), Path(cls.tools.name))
        for job in SCANS:
            for step in JOBS[job]['steps']:
                if step.get('name', '').startswith('Install'):
                    assert installer.shell(step['run'], {}), installer.log[-1]
        cls.path_file = installer.path_file

    @classmethod
    def tearDownClass(cls):
        cls.tools.cleanup()

    def pull_request(self, change, env=None):
        """A repository whose main branch has a risky workflow, checked out at one pull request commit."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = Path(tmp.name, 'workspace')
        (workspace / '.github/workflows').mkdir(parents=True)
        (workspace / '.github/workflows/old.yml').write_text(RISKY.format(name='old'), encoding='utf-8')
        (workspace / 'README.md').write_text('# fixture\n', encoding='utf-8')
        git = lambda *args: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                                           cwd=workspace, check=True, capture_output=True)
        git('init', '-q', '-b', 'main')
        git('add', '-A')
        git('commit', '-qm', 'base')
        git('checkout', '-qb', 'pr')
        change(workspace)
        git('add', '-A')
        git('commit', '-qm', 'pull request')
        temp = Path(tmp.name, 'temp')
        temp.mkdir()
        shutil.copytree(Path(self.tools.name, 'bin'), temp / 'bin')
        runner = Runner(workspace, temp, env)
        runner.path_file.write_text(f'{temp / "bin"}\n')
        return runner

    def scan(self, runner, changed_lines_only):
        return {job: runner.job(job, changed_lines_only, 'main', steps) for job, steps in SCANS.items()}

    def test_changed_lines_fail_on_a_finding_on_a_changed_line(self):
        runner = self.pull_request(lambda w: (w / '.github/workflows/new.yml').write_text(RISKY.format(name='new')))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, True), runner.log)
        reported = re.findall(r'^\.github/workflows/(\w+)\.yml:\d+: (\S+):', ''.join(runner.log), re.MULTILINE)
        self.assertEqual({'new'}, {name for name, _ in reported}, runner.log)
        self.assertTrue(any(rule.startswith('zizmor/') for _, rule in reported), reported)
        self.assertTrue(any(not rule.startswith('zizmor/') for _, rule in reported), reported)

    def test_changed_lines_pass_with_findings_only_on_unchanged_lines(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': True, 'code': True}, self.scan(runner, True), runner.log)

    def test_changed_lines_pass_in_a_workspace_another_user_owns(self):
        # A self-hosted runner can leave the workspace owned by another user, for example after a container job.
        # git then does not trust the repository, and `git diff` exits 129 unless the job trusts the workspace.
        # GIT_CONFIG_NOSYSTEM drops a system safe.directory, such as one a hosted runner image sets.
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'),
                                   {'GIT_TEST_ASSUME_DIFFERENT_OWNER': '1', 'GIT_CONFIG_NOSYSTEM': '1'})
        self.assertEqual({'workflows': True, 'code': True}, self.scan(runner, True), runner.log)

    def test_whole_repository_fails_on_findings_on_unchanged_lines(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, False), runner.log)
        self.assertIn('old.yml', ''.join(runner.log))


if __name__ == '__main__':
    unittest.main()
