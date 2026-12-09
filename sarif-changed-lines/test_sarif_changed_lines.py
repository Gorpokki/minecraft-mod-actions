import json
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from pathlib import Path

import sarif_changed_lines as gate

SCRIPT = Path(gate.__file__).resolve()

DIFF = """diff --git a/A.java b/A.java
--- a/A.java
+++ b/A.java
@@ -1,0 +5,2 @@
+x
+y
"""


def sarif(rule, line):
    region = {'startLine': line}
    location = {'physicalLocation': {'artifactLocation': {'uri': 'A.java'}, 'region': region}}
    return {'runs': [{'results': [{'ruleId': rule, 'message': {'text': 'm'}, 'locations': [location]}]}]}


class GateTest(unittest.TestCase):
    def test_changed_lines_parse(self):
        self.assertEqual({'A.java': {5, 6}}, gate.changed_lines(DIFF))

    def test_result_on_changed_line_fails(self):
        self.assertEqual(['A.java:5: r: m'], gate.on_changed_lines(sarif('r', 5), gate.changed_lines(DIFF)))

    def test_result_off_changed_line_passes(self):
        self.assertEqual([], gate.on_changed_lines(sarif('r', 9), gate.changed_lines(DIFF)))
    def test_no_findings_pass(self):
        self.assertEqual([], gate.on_changed_lines({'runs': [{'results': []}]}, gate.changed_lines(DIFF)))
    def test_gate_exit_code_blocks_only_changed_line_findings(self):
        cases = (
            (sarif('r', 5), 1),
            (sarif('r', 9), 0),
            ({'runs': [{'results': []}]}, 0),
        )
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'results.sarif'
            with patch.object(gate, 'changed_since', return_value=gate.changed_lines(DIFF)):
                for document, expected in cases:
                    report.write_text(json.dumps(document), encoding='utf-8')
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(expected, gate.main(['--sarif', str(report), '--base', 'main']))

    def test_overridden_method_skipped(self):
        read = lambda _: ['', '', '', '', '@Override void f(int a, int b) {}']
        self.assertEqual([], [r for r in gate.results(sarif('p', 5), ('p',), read)])
        self.assertEqual(1, len(list(gate.results(sarif('q', 5), ('p',), read))))


def qlty_report(counts, version='0.652.0', threshold=5):
    """A Qlty SARIF report with one qlty:file-complexity result per path, as `qlty smells --sarif` writes it."""
    results = [{'ruleId': 'qlty:file-complexity', 'message': {'text': f'High total complexity (count = {count})'},
                'locations': [{'physicalLocation': {'artifactLocation': {'uri': path},
                                                    'region': {'startLine': 1, 'endLine': 9}}}],
                'properties': {'threshold': float(threshold), 'actual': float(count)}}
               for path, count in counts.items()]
    return {'runs': [{'tool': {'driver': {'name': 'qlty', 'semanticVersion': version}}, 'results': results}]}


class FileComplexityRatchetTest(unittest.TestCase):
    """The command line with --base-sarif, in a repository where the pull request edits A.py and adds B.py."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'A.py').write_text('a = 1\n', encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-qm', 'base')
        self.git('checkout', '-qb', 'pr')
        (self.repo / 'A.py').write_text('a = 1\nb = 2\n', encoding='utf-8')
        (self.repo / 'B.py').write_text('c = 3\n', encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-qm', 'pull request')

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                       cwd=self.repo, check=True, capture_output=True)

    def gate(self, head, base):
        """Run the script on the head report and a base report, or no base report file when base is None."""
        (self.repo / 'head.sarif').write_text(json.dumps(head), encoding='utf-8')
        if base is not None:
            (self.repo / 'base.sarif').write_text(base if isinstance(base, str) else json.dumps(base))
        command = [sys.executable, str(SCRIPT), '--sarif', 'head.sarif', '--base', 'main', '--base-sarif', 'base.sarif']
        result = subprocess.run(command, cwd=self.repo, capture_output=True, text=True)
        return result.returncode, result.stdout

    def assert_fails(self, head, base, reason):
        code, out = self.gate(head, base)
        self.assertEqual(1, code, out)
        self.assertIn(reason, out)

    def test_a_higher_count_fails(self):
        self.assert_fails(qlty_report({'A.py': 7}), qlty_report({'A.py': 6}), 'count rose from 6 on ')

    def test_the_same_or_a_lower_count_passes(self):
        for count in (6, 5):
            with self.subTest(count=count):
                code, out = self.gate(qlty_report({'A.py': count}), qlty_report({'A.py': 6}))
                self.assertEqual(0, code, out)
                self.assertIn('(not higher than on the base)', out)
                self.assertIn('sarif gate: pass', out)

    def test_a_count_over_the_threshold_on_a_new_file_fails(self):
        self.assert_fails(qlty_report({'B.py': 6}), qlty_report({}), 'new over the threshold: a new file')

    def test_a_count_that_crosses_the_threshold_fails(self):
        self.assert_fails(qlty_report({'A.py': 6}), qlty_report({}), 'new over the threshold: below it on ')

    def test_a_missing_or_invalid_base_measurement_fails(self):
        no_count = qlty_report({'A.py': 6})
        del no_count['runs'][0]['results'][0]['properties']['actual']
        for name, base, reason in (
                ('no base report', None, 'no valid measurement of '),
                ('not JSON', '{', 'no valid measurement of '),
                ('another Qlty version', qlty_report({'A.py': 9}, version='0.1.0'), 'no valid measurement of '),
                ('no count', no_count, 'with the same threshold'),
                ('another threshold', qlty_report({'A.py': 9}, threshold=3), 'with the same threshold')):
            with self.subTest(name):
                self.assert_fails(qlty_report({'A.py': 6}), base, reason)

    def test_a_head_result_without_a_count_fails(self):
        head = qlty_report({'A.py': 6})
        del head['runs'][0]['results'][0]['properties']
        self.assert_fails(head, qlty_report({'A.py': 6}), 'the head report has no measured count')

    def test_other_rules_still_fail_on_changed_lines(self):
        head = qlty_report({'A.py': 6})
        head['runs'][0]['results'][0]['ruleId'] = 'qlty:function-complexity'
        self.assert_fails(head, qlty_report({'A.py': 9}), 'A.py:1: qlty:function-complexity: ')

    def test_without_base_sarif_a_file_result_on_a_changed_line_fails(self):
        (self.repo / 'head.sarif').write_text(json.dumps(qlty_report({'A.py': 6})), encoding='utf-8')
        command = [sys.executable, str(SCRIPT), '--sarif', 'head.sarif', '--base', 'main']
        self.assertEqual(1, subprocess.run(command, cwd=self.repo, capture_output=True).returncode)


if __name__ == '__main__':
    unittest.main()
