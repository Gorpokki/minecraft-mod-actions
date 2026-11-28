"""Run the complexity-canary composite action, and the complexity-ratchet action it calls, from their action.yml.

A small runner executes each composite step the way GitHub Actions does: `run` steps in bash with their resolved
`env`, `uses: ./...` steps as nested composite actions, `continue-on-error`, step outcomes and outputs. Lizard's
CCN and cognitive scores are the oracle for the fixture; the canary must pass on a working gate and fail on a gate
whose wiring is broken.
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
EXPRESSION = re.compile(r'\$\{\{\s*([\w.-]+)\s*\}\}')


class Composite:
    def __init__(self, workspace, home):
        self.workspace = workspace
        self.home = home
        self.log = []

    def run(self, action, inputs):
        """Run a composite action. Return its outcome and outputs."""
        spec = yaml.safe_load(Path(action, 'action.yml').read_text(encoding='utf-8'))
        context = {f'inputs.{k}': str(v.get('default', '')) for k, v in spec.get('inputs', {}).items()}
        context.update({f'inputs.{k}': v for k, v in inputs.items()})
        resolve = lambda text: EXPRESSION.sub(lambda m: context.get(m.group(1), ''), str(text))
        result = 'success'
        for step in spec['runs']['steps']:
            if 'uses' in step:
                outcome, outputs = self.run(Path(self.workspace, step['uses']),
                                            {k: resolve(v) for k, v in step.get('with', {}).items()})
            else:
                outcome, outputs = self.shell(action, resolve(step['run']),
                                              {k: resolve(v) for k, v in step.get('env', {}).items()})
            if 'id' in step:
                context[f"steps.{step['id']}.outcome"] = outcome
                context.update({f"steps.{step['id']}.outputs.{k}": v for k, v in outputs.items()})
            if outcome == 'failure' and not step.get('continue-on-error'):
                result = 'failure'
                break
        return result, {k: resolve(v['value']) for k, v in spec.get('outputs', {}).items()}

    def shell(self, action, script, env):
        with tempfile.NamedTemporaryFile('r', encoding='utf-8') as output:
            result = subprocess.run(
                ['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script],
                cwd=self.workspace, capture_output=True, text=True,
                env={**os.environ, **env, 'HOME': self.home, 'GITHUB_WORKSPACE': self.workspace,
                     'GITHUB_ACTION_PATH': str(action), 'GITHUB_OUTPUT': output.name})
            outputs = dict(line.split('=', 1) for line in output.read().splitlines() if '=' in line)
        self.log.append(result.stdout + result.stderr)
        return ('success' if result.returncode == 0 else 'failure'), outputs


class CanaryTest(unittest.TestCase):
    def canary(self, inputs=None, break_ratchet=None, leftover=None):
        """Run the canary in a workspace like the canary job's: this repository at .mma-actions, nothing else."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace, home = Path(tmp.name, 'workspace'), Path(tmp.name, 'home')
        home.mkdir()
        for action in ('complexity-canary', 'complexity-ratchet'):
            shutil.copytree(REPO / action, workspace / '.mma-actions' / action,
                            ignore=shutil.ignore_patterns('__pycache__'))
        if leftover:
            Path(workspace, leftover).write_text('class Leftover {}\n', encoding='utf-8')
        if break_ratchet:
            action_yml = workspace / '.mma-actions' / 'complexity-ratchet' / 'action.yml'
            text = action_yml.read_text(encoding='utf-8')
            broken = text.replace(*break_ratchet)
            self.assertNotEqual(broken, text, 'the fault was not injected')
            action_yml.write_text(broken, encoding='utf-8')
        runner = Composite(str(workspace), str(home))
        outcome, _ = runner.run(workspace / '.mma-actions' / 'complexity-canary', inputs or {})
        return outcome, ''.join(runner.log)

    def assertPasses(self, inputs=None):
        outcome, log = self.canary(inputs)
        self.assertEqual(outcome, 'success', log)
        return log

    def assertFails(self, inputs=None, break_ratchet=None, leftover=None):
        outcome, log = self.canary(inputs, break_ratchet, leftover)
        self.assertEqual(outcome, 'failure', log)
        return log

    def test_default_configuration(self):
        log = self.assertPasses()
        self.assertIn('canary: every function: the gate failed with 2 findings', log)
        self.assertIn('canary: changed functions: the gate failed with 2 findings', log)

    def test_high_limits_still_exceeded(self):
        log = self.assertPasses({'ccn-max': '50', 'cognitive-max': '70'})
        self.assertIn('CCN 0 -> 72 (max 50)', log)
        self.assertIn('cognitive 0 -> 71 (max 70)', log)

    def test_nested_java_pathspec(self):
        log = self.assertPasses({'pathspec': 'src/main/java/**/*.java', 'extensions': '.java'})
        self.assertIn('planted src/main/java/canary/Canary.java', log)

    def test_python_directory_pathspec(self):
        log = self.assertPasses({'pathspec': 'tools\nscripts/', 'extensions': '.py'})
        self.assertIn('planted tools/Canary.py', log)

    def test_every_extension_with_javascript_pathspec(self):
        log = self.assertPasses({'pathspec': '*.js', 'extensions': '*'})
        self.assertIn('planted Canary.js', log)

    def test_no_host_fails_loudly(self):
        log = self.assertFails({'pathspec': 'docs/*.md'})
        self.assertIn('No fixture can be planted', log)

    def test_extension_without_fixture_fails_loudly(self):
        log = self.assertFails({'pathspec': '*.kt', 'extensions': '.kt'})
        self.assertIn('No fixture can be planted', log)

    def test_leftover_workspace_fails_loudly(self):
        log = self.assertFails(leftover='Leftover.java')
        self.assertIn('also holds Leftover.java', log)
        self.assertNotIn('canary: planted', log)

    def test_dropped_pathspec_wiring_fails_canary(self):
        log = self.assertFails({'pathspec': 'src/*.py', 'extensions': '.py'},
                               ('args+=(--pathspec "$spec")', ':'))
        self.assertIn('lizard gate: pass', log)
        self.assertIn('the gate did not fail on the planted fixture', log)

    def test_unsplit_extensions_wiring_fails_canary(self):
        log = self.assertFails({'pathspec': '*.py', 'extensions': '.java .py'},
                               ('args+=(--extensions "${exts[@]}")', 'args+=(--extensions "$EXTENSIONS")'))
        self.assertIn('lizard gate: pass', log)
        self.assertIn('the gate did not fail on the planted fixture', log)

    def test_dropped_cognitive_metric_fails_canary(self):
        log = self.assertFails(break_ratchet=('--cognitive-max "$COGNITIVE_MAX"', '--cognitive-max 100000'))
        self.assertIn('findings: 1', log)


if __name__ == '__main__':
    unittest.main()
