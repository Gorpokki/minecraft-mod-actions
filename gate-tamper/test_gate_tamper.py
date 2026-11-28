import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import gate_tamper


class GateTamperTest(unittest.TestCase):
    def setUp(self):
        cwd = os.getcwd()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, cwd)
        os.chdir(tmp.name)
        subprocess.run(['git', 'init', '-q'], check=True)
        self.write(**{'src/A.java': 'class A {}\n', '.github/workflows/quality.yml': 'name: q\n',
                      'old.java': 'class Old { // NOPMD\n}\n'})
        subprocess.run(['git', 'update-ref', 'refs/remotes/origin/main', 'HEAD'], check=True)
        self.event = os.path.join(tmp.name, 'event.json')
        self.calls = []

    def write(self, **files):
        for name, text in files.items():
            os.makedirs(os.path.dirname(name) or '.', exist_ok=True)
            with open(name, 'w', encoding='utf-8') as f:
                f.write(text)
            subprocess.run(['git', 'add', name], check=True)
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-qm', 'x'], check=True)

    def head(self):
        return subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()

    def gate(self, reviews=(), *args):
        with open(self.event, 'w', encoding='utf-8') as f:
            json.dump({'pull_request': {'number': 7, 'base': {'ref': 'main'}, 'user': {'login': 'alice'},
                                        'head': {'sha': self.head()}}}, f)

        def fetch(*call):
            self.calls.append(call)
            return list(reviews)

        env = {'GITHUB_EVENT_PATH': self.event, 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_TOKEN': 't'}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as out:
            code = gate_tamper.main(list(args), fetch=fetch)
        return code, out.getvalue()

    def review(self, login='bob', state='APPROVED', sha=None, kind='User'):
        return {'user': {'login': login, 'type': kind}, 'state': state, 'commit_id': sha or self.head()}

    def test_source_change_without_gate_change_passes_without_reading_reviews(self):
        self.write(**{'src/A.java': 'class A { int x; }\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertEqual([], self.calls)

    def test_workflow_change_without_review_fails(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('.github/workflows/quality.yml: changed gate file', out)
        self.assertEqual([('https://api.github.com', 'o/r', 7, 't')], self.calls)

    def test_threshold_file_change_fails(self):
        self.write(**{'.qlty/qlty.toml': 'x = 1\n'})
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_deleted_gate_file_fails(self):
        subprocess.run(['git', 'rm', '-q', '.github/workflows/quality.yml'], check=True)
        self.write(**{'notes.md': 'x\n'})
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_approval_from_another_person_on_head_passes(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review()])
        self.assertEqual(0, code, out)
        self.assertIn('bob approved', out)

    def test_approval_from_the_author_fails(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review(login='alice')])
        self.assertEqual(1, code, out)

    def test_approval_from_a_bot_fails(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review(login='helper[bot]', kind='Bot')])
        self.assertEqual(1, code, out)

    def test_approval_of_an_older_commit_fails(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review(sha='0' * 40)])
        self.assertEqual(1, code, out)

    def test_later_changes_requested_cancels_the_approval(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review(), self.review(state='CHANGES_REQUESTED')])
        self.assertEqual(1, code, out)

    def test_later_comment_keeps_the_approval(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n'})
        code, out = self.gate([self.review(), self.review(state='COMMENTED')])
        self.assertEqual(0, code, out)

    def test_added_suppression_marker_fails(self):
        self.write(**{'src/A.java': 'class A {\n  int f() { return 1; } // #lizard forgive\n}\n'})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('src/A.java: added lizard suppression marker', out)

    def test_each_tool_marker_is_found(self):
        lines = {
            'Qlty': '// qlty-ignore: pmd:GodClass',
            'PMD': '@SuppressWarnings("PMD.TooManyMethods")',
            'zizmor': 'run: x # zizmor: ignore[template-injection]',
            'Vale': '<!-- vale off -->',
            'JaCoCo': '@lombok.Generated',
            'PIT': '@DoNotMutate',
        }
        self.write(**{f'f{i}.txt': line + '\n' for i, line in enumerate(lines.values())})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        for tool in lines:
            self.assertIn(f'added {tool} suppression marker', out)

    def test_ordinary_suppress_warnings_is_not_a_marker(self):
        self.write(**{'src/A.java': '@SuppressWarnings("unchecked")\nclass A {}\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_removed_suppression_marker_passes(self):
        self.write(**{'old.java': 'class Old {\n}\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_path_input_replaces_the_defaults(self):
        self.write(**{'.github/workflows/quality.yml': 'name: q2\n', 'gradle/quality.gradle': 'x\n'})
        code, out = self.gate((), '--path', 'gradle/')
        self.assertEqual(1, code, out)
        self.assertIn('gradle/quality.gradle', out)
        self.assertNotIn('quality.yml', out)


class ApproverTest(unittest.TestCase):
    def test_dismissed_approval_does_not_count(self):
        reviews = [{'user': {'login': 'bob', 'type': 'User'}, 'state': 'DISMISSED', 'commit_id': 'h'}]
        self.assertEqual('', gate_tamper.approver(reviews, 'alice', 'h'))


if __name__ == '__main__':
    unittest.main()
