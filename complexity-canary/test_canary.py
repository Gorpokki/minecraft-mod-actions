import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CANARY = Path(__file__).resolve().parent / 'canary.py'


def canary(*args):
    return subprocess.run([sys.executable, str(CANARY), *args], capture_output=True, text=True)


class RealGateTest(unittest.TestCase):
    """The real gate must fail on the fixture for any limits and any pathspec that can host it."""

    def assertPasses(self, *args):
        result = canary(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_default_configuration(self):
        self.assertPasses()

    def test_high_limits_still_exceeded(self):
        out = self.assertPasses('--ccn-max', '50', '--cognitive-max', '70')
        self.assertIn('CCN 0 -> 72 (max 50)', out)
        self.assertIn('cognitive 0 -> 71 (max 70)', out)

    def test_nested_java_pathspec(self):
        out = self.assertPasses('--pathspec', 'src/main/java/**/*.java', '--extensions', '.java')
        self.assertIn('fixture src/main/java/canary/Canary.java', out)

    def test_python_directory_pathspec(self):
        out = self.assertPasses('--pathspec', 'tools\nscripts/', '--extensions', '.py')
        self.assertIn('fixture tools/Canary.py', out)

    def test_every_extension_with_javascript_pathspec(self):
        out = self.assertPasses('--pathspec', '*.js', '--extensions', '*')
        self.assertIn('fixture Canary.js', out)

    def test_no_host_fails_loudly(self):
        result = canary('--pathspec', 'docs/*.md')
        self.assertEqual(result.returncode, 1)
        self.assertIn('No fixture can be planted', result.stdout)

    def test_extension_without_fixture_fails_loudly(self):
        result = canary('--pathspec', '*.kt', '--extensions', '.kt')
        self.assertEqual(result.returncode, 1)
        self.assertIn('No fixture can be planted', result.stdout)


class BrokenGateTest(unittest.TestCase):
    """A gate that cannot fail, or that drops a metric, must fail the canary."""

    def gate(self, body):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name, 'gate.py')
        path.write_text('import os, sys\n' + body, encoding='utf-8')
        return str(path)

    def test_passing_gate_fails_canary(self):
        gate = self.gate("open(os.environ['GITHUB_OUTPUT'], 'a').write('findings=0\\n')\nprint('lizard gate: pass')\n")
        result = canary('--gate', gate)
        self.assertEqual(result.returncode, 1)
        self.assertIn('did not fail on the planted fixture', result.stdout)

    def test_gate_without_cognitive_finding_fails_canary(self):
        gate = self.gate("open(os.environ['GITHUB_OUTPUT'], 'a').write('findings=2\\n')\n"
                         "print('Canary.java:2: Canary::over(int) CCN 0 -> 12 (max 10)')\nsys.exit(1)\n")
        result = canary('--gate', gate)
        self.assertEqual(result.returncode, 1)
        self.assertIn('metrics: CCN', result.stdout)

    def test_crashing_gate_fails_canary(self):
        result = canary('--gate', self.gate("sys.exit(1)\n"))
        self.assertEqual(result.returncode, 1)


if __name__ == '__main__':
    unittest.main()
