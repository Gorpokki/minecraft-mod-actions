"""Run the zizmor, poutine and Qlty smells steps of quality.yml on a planted pull request, in both changed-lines
modes.

Each mode also runs with each workflow-scan-scope value. DiffBaseTest runs the step that finds the diff base on
the events a caller can use.

The base branch holds a workflow with findings. Each test adds one commit on top and runs the steps of the
workflows job and the poutine steps of the code job as GitHub Actions would: `if:` conditions, `run` steps in bash,
the sarif-changed-lines action from this repository. The zizmor-action step runs zizmor from pip with the arguments
that zizmor-action v0.8.1 builds from the step's inputs. The install steps run once, for real, before the tests.
QltyFileComplexityTest runs the Qlty smells steps of the code job with the pinned Qlty CLI.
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
WORKFLOW = yaml.safe_load((REPO / '.github/workflows/quality.yml').read_text(encoding='utf-8'))
JOBS = WORKFLOW['jobs']
# PyYAML reads the `on` key as True.
INPUTS = WORKFLOW[True]['workflow_call']['inputs']
# The steps of each job that scan workflows. The other code job steps have their own tests.
SCANS = {'workflows': None, 'code': ('Trust the workspace for git', 'Check the workflow-scan-scope input',
                                     'Find the diff base',
                                     'Check workflows for supply-chain risks',
                                     'Check out the composite actions',
                                     'Fail on poutine findings on changed lines')}
# zizmor-action installs zizmor from its PyPI wheel. The CI job installs the same version with pip.
ZIZMOR = shutil.which('zizmor')
# The GitHub variables and event payload fields of a pull request event. A field missing from the event is ''.
PULL_REQUEST = {'GITHUB_EVENT_NAME': 'pull_request', 'GITHUB_BASE_REF': 'main'}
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
    for operator, equal in (('!=', False), ('==', True)):
        if operator in text:
            left, right = (term(side, context) for side in text.split(operator))
            return (left == right) == equal
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1]
    # A skipped step has no outputs, and an event without a payload field gives ''.
    if text.startswith(('steps.', 'github.event.')):
        return context.get(text, '')
    return context[text]


def as_env(value):
    """An expression result as GitHub writes it into an environment variable."""
    return str(value).lower() if isinstance(value, bool) else str(value)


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


def workflow_env(context, base):
    """The workflow-level env of quality.yml for one call."""
    # BASE uses format(), which this evaluator does not know; the test passes the base branch itself.
    env = {k: as_env(resolve(v, context)) for k, v in WORKFLOW['env'].items() if k != 'BASE'}
    return {**env, 'BASE': base}


def call(changed_lines_only, scope, base, event):
    """The expression context and the environment of one call of quality.yml on one event."""
    context = {**{f'inputs.{k}': v.get('default', '') for k, v in INPUTS.items()},
               'inputs.changed-lines-only': changed_lines_only, 'inputs.workflow-scan-scope': scope,
               'cancelled()': False, 'inputs.actions-ref': 'local',
               **{f'github.event.{k}': v for k, v in event.items() if not k.isupper()}}
    env = {**workflow_env(context, base), **{k: v for k, v in event.items() if k.isupper()}}
    return context, env


class Runner:
    """Runs job steps in one workspace with a shared RUNNER_TEMP, as one runner would."""

    def __init__(self, workspace, temp, env=None):
        self.workspace, self.temp, self.env = workspace, temp, env or {}
        self.path_file = temp / 'github_path'
        self.path_file.touch()
        self.env_file, self.output_file = temp / 'github_env', temp / 'github_output'
        self.log = []

    def shell(self, script, env, action_path=REPO):
        path = os.pathsep.join([*self.path_file.read_text().split(), os.environ['PATH']])
        result = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script],
                                cwd=self.workspace, capture_output=True, text=True,
                                env={**os.environ, **self.env, **env, 'PATH': path, 'RUNNER_TEMP': str(self.temp),
                                     'GITHUB_PATH': str(self.path_file), 'GITHUB_ACTION_PATH': str(action_path),
                                     'GITHUB_WORKSPACE': str(self.workspace), 'GITHUB_ENV': str(self.env_file),
                                     'GITHUB_OUTPUT': str(self.output_file),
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

    def collect(self, step, context, env):
        """Read what a step wrote to GITHUB_ENV and GITHUB_OUTPUT, as the runner does after each step."""
        for file, store in ((self.env_file, env), (self.output_file, None)):
            for line in file.read_text().splitlines() if file.exists() else ():
                key, _, value = line.partition('=')
                if store is None:
                    context[f'steps.{step.get("id")}.outputs.{key}'] = value
                else:
                    store[key] = value
            file.write_text('')

    def step(self, step, context, env):
        """Run one step; return True when it passes."""
        inputs = {k: resolve(v, context) for k, v in step.get('with', {}).items()}
        step_env = {**env, **{k: as_env(resolve(v, context)) for k, v in step.get('env', {}).items()}}
        ok = self.uses(step['uses'], inputs, step_env) if 'uses' in step else self.shell(step['run'], step_env)
        self.collect(step, context, env)
        return ok

    def job(self, name, changed_lines_only, base, steps=None, scope='', event=None):
        """Run the named steps of a job; return True when the job passes."""
        # Each job starts from a fresh checkout, without the composite actions an earlier job checked out.
        shutil.rmtree(self.workspace / '.mma-actions', ignore_errors=True)
        context, env = call(changed_lines_only, scope, base, event or PULL_REQUEST)
        context['runner.temp'] = str(self.temp)
        passed = True
        for step in (s for s in JOBS[name]['steps'] if not steps or s.get('name') in steps):
            if runs(step, passed, context):
                passed = self.step(step, context, env) and passed
        return passed


# The scanner tool installs these tests run once, by exact step name. The Lizard install has its own test.
SCANNER_INSTALLS = ('Install Qlty CLI 0.652.0 and poutine 1.1.6', 'Install zizmor 1.30.1')


def install(tools, jobs):
    """Run the scanner install steps of the jobs into the directory `tools`."""
    installer = Runner(Path(tools), Path(tools))
    for job in jobs:
        for step in JOBS[job]['steps']:
            if step.get('name') in SCANNER_INSTALLS:
                assert installer.shell(step['run'], {}), installer.log[-1]


def pull_request(test, tools, files, change, env=None):
    """A repository whose main branch holds `files`, checked out at one pull request commit made by `change`."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    workspace = Path(tmp.name, 'workspace')
    for name, text in files.items():
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text(text, encoding='utf-8')
    git = lambda *args: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                                       cwd=workspace, check=True, capture_output=True)
    git('init', '-q', '-b', 'main')
    git('add', '-A')
    git('commit', '-qm', 'base')
    git('update-ref', 'refs/remotes/origin/main', 'main')
    git('checkout', '-qb', 'pr')
    change(workspace)
    git('add', '-A')
    git('commit', '-qm', 'pull request')
    temp = Path(tmp.name, 'temp')
    temp.mkdir()
    shutil.copytree(Path(tools, 'bin'), temp / 'bin')
    runner = Runner(workspace, temp, env)
    runner.path_file.write_text(f'{temp / "bin"}\n')
    return runner


class WorkflowScanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = tempfile.TemporaryDirectory()
        install(cls.tools.name, SCANS)

    @classmethod
    def tearDownClass(cls):
        cls.tools.cleanup()

    def pull_request(self, change, env=None):
        """A repository whose main branch has a risky workflow, checked out at one pull request commit."""
        files = {'.github/workflows/old.yml': RISKY.format(name='old'), 'README.md': '# fixture\n'}
        return pull_request(self, self.tools.name, files, change, env)

    def scan(self, runner, changed_lines_only, scope=''):
        return {job: runner.job(job, changed_lines_only, 'origin/main', steps, scope) for job, steps in SCANS.items()}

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

    def test_whole_scope_fails_on_findings_on_unchanged_lines_with_changed_lines_only(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, True, 'whole'), runner.log)
        self.assertIn('old.yml', ''.join(runner.log))
        self.assertNotIn('workflow-scan-scope must be', ''.join(runner.log))

    def test_whole_scope_fails_on_findings_on_unchanged_lines_in_whole_repository_mode(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, False, 'whole'), runner.log)
        self.assertIn('old.yml', ''.join(runner.log))

    def test_changed_scope_is_the_default(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': True, 'code': True}, self.scan(runner, True, 'changed'), runner.log)
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, False, 'changed'), runner.log)

    def test_an_unknown_scope_fails_both_jobs(self):
        runner = self.pull_request(lambda w: (w / 'README.md').write_text('# fixture, changed\n'))
        self.assertEqual({'workflows': False, 'code': False}, self.scan(runner, True, 'Whole'), runner.log)
        self.assertIn("workflow-scan-scope must be changed, whole or empty, not 'Whole'", ''.join(runner.log))


# Qlty counts 6 for this file. The fixture's .qlty/qlty.toml sets the qlty:file-complexity threshold to 5.
COMPLEX = 'def f(a):\n    if a:\n        if a > 1:\n            if a > 2:\n                return 1\n    return 0\n'
QLTY_CONFIG = 'config_version = "0"\n\n[smells.file_complexity]\nthreshold = 5\n'
QLTY_STEPS = ('Trust the workspace for git', 'Find the diff base', 'Collect Qlty code smells',
              'Measure Qlty code smells on the diff base', 'Check out the composite actions',
              'Fail on Qlty code smells')


def append(text):
    def change(workspace):
        with (workspace / 'src/a.py').open('a', encoding='utf-8') as source:
            source.write(text)
    return change


class QltyFileComplexityTest(unittest.TestCase):
    """The Qlty smells steps of the code job, with the pinned Qlty CLI, on a pull request that edits src/a.py.

    On the base branch src/a.py is already over the qlty:file-complexity threshold.
    """
    @classmethod
    def setUpClass(cls):
        cls.tools = tempfile.TemporaryDirectory()
        install(cls.tools.name, ('code',))

    @classmethod
    def tearDownClass(cls):
        cls.tools.cleanup()

    def check(self, change, changed_lines_only=True, steps=QLTY_STEPS):
        files = {'.qlty/qlty.toml': QLTY_CONFIG, 'src/a.py': COMPLEX}
        runner = pull_request(self, self.tools.name, files, change, {'QLTY_TELEMETRY': 'off'})
        return runner.job('code', changed_lines_only, 'origin/main', steps), ''.join(runner.log)

    def test_a_higher_count_fails(self):
        passed, log = self.check(append('\n\ndef g(b):\n    if b:\n        return 1\n    return 0\n'))
        self.assertFalse(passed, log)
        self.assertIn('src/a.py:1: qlty:file-complexity: High total complexity (count = ', log)
        self.assertIn('(count rose from 6 on ', log)

    def test_an_unchanged_count_passes(self):
        passed, log = self.check(append('# a comment\n'))
        self.assertTrue(passed, log)
        self.assertIn('src/a.py:1: qlty:file-complexity: High total complexity (count = 6) (not higher than', log)

    def test_an_unchanged_count_fails_without_a_base_measurement(self):
        steps = tuple(s for s in QLTY_STEPS if s != 'Measure Qlty code smells on the diff base')
        passed, log = self.check(append('# a comment\n'), steps=steps)
        self.assertFalse(passed, log)
        self.assertIn('(count = 6) (no valid measurement of ', log)

    def test_an_unchanged_count_fails_in_whole_repository_mode(self):
        passed, log = self.check(append('# a comment\n'), changed_lines_only=False)
        self.assertFalse(passed, log)
        self.assertIn('src/a.py:1: qlty:file-complexity: High total complexity (count = 6)\n', log)
        self.assertNotIn('qlty-base', log)


class ActionlintScopeTest(unittest.TestCase):
    """The Qlty lint step covers actionlint on every file unless changed-lines-only is true.

    Then only workflow-scan-scope whole adds the whole-file actionlint step. Running it needs the caller's Qlty
    plugins, so this test checks when it runs and what it runs.
    """
    STEP = next(s for s in JOBS['code']['steps']
                if s.get('name') == 'Lint whole workflow files with the Qlty actionlint plugin')

    def test_runs_only_with_whole_scope_and_changed_lines_only(self):
        for changed_lines_only in (True, False):
            for scope in ('', 'changed', 'whole'):
                context = {'inputs.changed-lines-only': changed_lines_only, 'inputs.workflow-scan-scope': scope,
                           'cancelled()': False}
                with self.subTest(changed_lines_only=changed_lines_only, scope=scope):
                    self.assertEqual(changed_lines_only and scope == 'whole', runs(self.STEP, True, context))
        # It also runs after the changed-lines lint step failed.
        context = {'inputs.changed-lines-only': True, 'inputs.workflow-scan-scope': 'whole', 'cancelled()': False}
        self.assertTrue(runs(self.STEP, False, context))

    def test_checks_every_file_with_the_actionlint_plugin_only(self):
        self.assertIn('qlty check --all --filter actionlint ', self.STEP['run'])
        self.assertNotIn('--upstream', self.STEP['run'])


class DiffBaseTest(unittest.TestCase):
    """The "Find the diff base" step on a pull request, a push and a workflow_dispatch.

    History: main has c1 and c2, and origin/main is c2. HEAD is c4, on top of c3, on top of c2. A side commit off c1
    stands for a commit that a force push replaced.
    """
    JOBS_WITH_BASE = ('code', 'workflows', 'java')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace, self.temp = Path(tmp.name, 'workspace'), Path(tmp.name, 'temp')
        self.workspace.mkdir()
        self.temp.mkdir()
        self.sha = {}
        self.git('init', '-q', '-b', 'main')
        for name in ('c1', 'c2'):
            self.commit(name)
        self.git('update-ref', 'refs/remotes/origin/main', 'main')
        self.git('checkout', '-qb', 'side', self.sha['c1'])
        self.commit('side')
        self.git('checkout', '-q', 'main')
        for name in ('c3', 'c4'):
            self.commit(name)

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                              cwd=self.workspace, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, name):
        self.git('commit', '-q', '--allow-empty', '-m', name)
        self.sha[name] = self.git('rev-parse', 'HEAD')

    def base(self, job, event, changed_lines_only=True):
        runner = Runner(self.workspace, self.temp)
        passed = runner.job(job, changed_lines_only, 'origin/', ('Find the diff base',), event=event)
        self.assertTrue(passed, runner.log)
        outputs = [line for line in runner.log if line.startswith('Diff base: ')]
        return outputs[0].strip()[len('Diff base: '):] if outputs else None

    def assert_base(self, event, expected):
        for job in self.JOBS_WITH_BASE:
            with self.subTest(job=job):
                self.assertEqual(expected, self.base(job, event))

    def test_every_job_finds_the_base_with_the_same_step(self):
        steps = [next(s for s in JOBS[job]['steps'] if s.get('id') == 'base') for job in self.JOBS_WITH_BASE]
        self.assertTrue(all(step == steps[0] for step in steps), steps)

    def test_pull_request_compares_with_its_base_branch(self):
        self.assert_base(PULL_REQUEST, 'origin/main')

    def test_push_compares_with_the_commit_before_the_push(self):
        self.assert_base({'GITHUB_EVENT_NAME': 'push', 'GITHUB_BASE_REF': '', 'before': self.sha['c2']},
                         self.sha['c2'])

    def test_push_after_a_force_push_compares_with_the_parent_of_head(self):
        self.assert_base({'GITHUB_EVENT_NAME': 'push', 'GITHUB_BASE_REF': '', 'before': self.sha['side']},
                         self.sha['c3'])

    def test_push_of_a_new_branch_compares_with_the_parent_of_head(self):
        self.assert_base({'GITHUB_EVENT_NAME': 'push', 'GITHUB_BASE_REF': '', 'before': '0' * 40}, self.sha['c3'])

    def test_workflow_dispatch_compares_with_the_previous_commit_of_the_default_branch(self):
        self.assert_base({'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_BASE_REF': '',
                          'repository.default_branch': 'main'}, self.sha['c1'])

    def test_workflow_dispatch_without_a_default_branch_compares_with_the_parent_of_head(self):
        self.assert_base({'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_BASE_REF': ''}, self.sha['c3'])

    def test_whole_repository_mode_needs_no_base(self):
        for job in self.JOBS_WITH_BASE:
            with self.subTest(job=job):
                self.assertIsNone(self.base(job, {'GITHUB_EVENT_NAME': 'push', 'GITHUB_BASE_REF': ''}, False))


if __name__ == '__main__':
    unittest.main()
