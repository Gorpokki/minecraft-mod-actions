"""Run the real complexity step of quality.yml, not the composite action, on small git repos."""
import os
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOW = os.path.join(HERE, '..', '.github', 'workflows', 'quality.yml')
EXTENSIONS = '.py .js .cjs .ts .tsx .mjs'
HEADERS = {
    'score.ts': 'export function typed(x: number): number {',
    'score.tsx': 'export function jsx(x: number): number { const view = <span>{x}</span>;',
    'score.mjs': 'export function moduleScore(x) {',
}


def code_steps():
    with open(WORKFLOW, encoding='utf-8') as f:
        return yaml.safe_load(f)['jobs']['code']['steps']


def source(header, branches):
    return header + ''.join(f'\n if (x === {i}) return {i};' for i in range(branches)) + '\n return 0;\n}\n'


class DirectStepTest(unittest.TestCase):
    def test_no_step_uses_the_composite_action(self):
        self.assertEqual([], [s['uses'] for s in code_steps() if 'complexity-ratchet' in s.get('uses', '')])

    def test_requirements_pin_every_package_with_a_hash(self):
        with open(os.path.join(HERE, 'requirements.txt'), encoding='utf-8') as f:
            lines = [l.split('#')[0].strip() for l in f.read().replace('\\\n', ' ').splitlines()]
        pins = [l for l in lines if l]
        self.assertGreaterEqual(len(pins), 3)
        for pin in pins:
            self.assertRegex(pin, r'^[\w.-]+==[\w.]+ +--hash=sha256:[0-9a-f]{64}$')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.join(tmp.name, 'repo')
        os.makedirs(os.path.join(self.repo, '.mma-actions'))
        os.symlink(HERE, os.path.join(self.repo, '.mma-actions', 'complexity-ratchet'))
        os.makedirs(os.path.join(tmp.name, 'bin'))
        os.symlink(sys.executable, os.path.join(tmp.name, 'bin', 'python3'))
        self.path = os.path.join(tmp.name, 'bin') + os.pathsep + os.environ['PATH']
        self.git('init', '-q')
        self.commit(**{'notes.md': 'base\n'})

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], cwd=self.repo, check=True)

    def commit(self, **files):
        for name, text in files.items():
            with open(os.path.join(self.repo, name), 'w', encoding='utf-8') as f:
                f.write(text)
            self.git('add', name)
        self.git('commit', '-qm', 'x')

    def gate(self):
        step = next(s for s in code_steps() if s.get('name') == 'Fail functions above the complexity limits')
        env = {**os.environ, 'PATH': self.path, 'CCN_MAX': '15', 'COGNITIVE_MAX': '15', 'PATHSPEC': '.',
               'EXTENSIONS': EXTENSIONS, 'SYNC_PATHS': '', 'GATE_BASE': 'HEAD~1', 'GATE_PR_BASE': ''}
        run = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', step['run']],
                             cwd=self.repo, env=env, capture_output=True, text=True)
        return run.returncode, run.stdout + run.stderr

    def test_hash_pinned_install_step_succeeds_in_the_checkout_layout(self):
        step = next(s for s in code_steps() if s.get('name') == 'Install Lizard from the hash-pinned requirements file')
        runner_temp = os.path.join(os.path.dirname(self.repo), 'runner-temp')
        os.makedirs(runner_temp)
        env = {**os.environ, 'PATH': self.path, 'RUNNER_TEMP': runner_temp}
        run = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', step['run']],
                             cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        self.assertTrue(os.path.isfile(os.path.join(runner_temp, 'lizard', 'lizard.py')))
        probe = subprocess.run([sys.executable, '-c', 'import lizard; print(lizard.version)'], capture_output=True,
                               text=True, env={**env, 'PYTHONPATH': os.path.join(runner_temp, 'lizard')})
        self.assertEqual('1.24.1', probe.stdout.strip(), probe.stderr)

    def test_typescript_tsx_and_mjs_above_the_limit_are_rejected(self):
        self.commit(**{p: source(h, 16) for p, h in HEADERS.items()})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        for path in HEADERS:
            self.assertRegex(out, rf'(?m)^{path}:1: .+ CCN 0 -> 17 \(max 15\)$')

    def test_typescript_tsx_and_mjs_below_the_limit_pass(self):
        self.commit(**{p: source(h, 3) for p, h in HEADERS.items()})
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertIn('measured 3 file(s)', out)

    def test_python_above_the_limit_is_still_rejected(self):
        body = ''.join(f'    if x == {i}:\n        return {i}\n' for i in range(16))
        self.commit(**{'score.py': f'def judge(x):\n{body}    return 0\n'})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('score.py:1: judge CCN 0 -> 17', out)


if __name__ == '__main__':
    unittest.main()
