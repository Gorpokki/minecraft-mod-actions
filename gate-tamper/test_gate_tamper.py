import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import gate_tamper

HEAD = 'h' * 40
FILES, REVIEWS, EVENTS = '/repos/o/r/pulls/7/files', '/repos/o/r/pulls/7/reviews', '/repos/o/r/issues/7/events'


class GateTamperTest(unittest.TestCase):
    """Runs main() against fake REST responses shaped like GitHub's pull request files, reviews and issue events."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.event = os.path.join(tmp.name, 'event.json')
        self.api = {FILES: [], REVIEWS: [], EVENTS: []}
        self.calls = []
        self.changed_files = None

    def change(self, name, added=(), removed=(), **extra):
        lines = [f'@@ -1,{len(removed)} +1,{len(added)} @@'] + ['-' + l for l in removed] + ['+' + l for l in added]
        entry = {'filename': name, 'status': 'modified', 'additions': len(added), 'deletions': len(removed),
                 'patch': '\n'.join(lines)}
        entry.update(extra)
        self.api[FILES].append(entry)
        return entry

    def gate(self, *args, event='pull_request_target'):
        changed = len(self.api[FILES]) if self.changed_files is None else self.changed_files
        with open(self.event, 'w', encoding='utf-8') as f:
            json.dump({'pull_request': {'number': 7, 'user': {'login': 'alice'}, 'head': {'sha': HEAD},
                                        'changed_files': changed}}, f)

        def fetch(api, token, path):
            self.calls.append((api, token, path))
            return list(self.api[path])

        env = {'GITHUB_EVENT_PATH': self.event, 'GITHUB_EVENT_NAME': event, 'GITHUB_REPOSITORY': 'o/r',
               'GITHUB_TOKEN': 't'}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as out:
            code = gate_tamper.main(list(args), fetch=fetch)
        return code, out.getvalue()

    def paths_read(self):
        return [path for _, _, path in self.calls]

    def review(self, login='bob', state='APPROVED', sha=HEAD, kind='User', association='MEMBER'):
        self.api[REVIEWS].append({'user': {'login': login, 'type': kind}, 'state': state, 'commit_id': sha,
                                  'author_association': association})

    def label_event(self, action='labeled', login='bob', kind='User', name='gate-change-reviewed'):
        self.api[EVENTS].append({'event': action, 'actor': {'login': login, 'type': kind}, 'label': {'name': name}})

    def workflow_change(self):
        self.change('.github/workflows/quality.yml', added=['name: q2'], removed=['name: q'])

    def test_source_change_without_gate_change_passes_without_reading_reviews(self):
        self.change('src/A.java', added=['class A { int x; }'], removed=['class A {}'])
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertEqual([FILES], self.paths_read())

    def test_any_event_other_than_pull_request_target_fails_without_reading_the_api(self):
        self.change('src/A.java', added=['class A {}'])
        code, out = self.gate(event='pull_request')
        self.assertEqual(1, code, out)
        self.assertIn('pull_request_target', out)
        self.assertEqual([], self.calls)

    def test_workflow_change_without_review_fails(self):
        self.workflow_change()
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('.github/workflows/quality.yml: changed gate file', out)
        self.assertEqual([('https://api.github.com', 't', FILES), ('https://api.github.com', 't', REVIEWS)],
                         self.calls)

    def test_threshold_file_change_fails(self):
        self.change('.qlty/qlty.toml', added=['x = 1'])
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_deleted_gate_file_fails(self):
        self.change('.github/workflows/quality.yml', removed=['name: q'], status='removed')
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_gate_file_renamed_away_fails(self):
        self.change('docs/quality.yml', status='renamed', previous_filename='.github/workflows/quality.yml')
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('docs/quality.yml: changed gate file', out)

    def test_approval_from_a_member_on_head_passes(self):
        self.workflow_change()
        self.review()
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertIn('bob approved', out)

    def test_approval_from_an_owner_or_collaborator_passes(self):
        for association in ('OWNER', 'COLLABORATOR'):
            with self.subTest(association):
                self.setUp()
                self.workflow_change()
                self.review(association=association)
                self.assertEqual(0, self.gate()[0])

    def test_approval_from_an_account_without_repository_access_fails(self):
        for association in ('CONTRIBUTOR', 'NONE', 'FIRST_TIME_CONTRIBUTOR'):
            with self.subTest(association):
                self.setUp()
                self.workflow_change()
                self.review(association=association)
                self.assertEqual(1, self.gate()[0])

    def test_approval_from_the_author_fails(self):
        self.workflow_change()
        self.review(login='alice', association='OWNER')
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_approval_from_a_bot_fails(self):
        self.workflow_change()
        self.review(login='helper[bot]', kind='Bot')
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_approval_of_an_older_commit_fails(self):
        self.workflow_change()
        self.review(sha='0' * 40)
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_later_changes_requested_cancels_the_approval(self):
        self.workflow_change()
        self.review()
        self.review(state='CHANGES_REQUESTED')
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_later_comment_keeps_the_approval(self):
        self.workflow_change()
        self.review()
        self.review(state='COMMENTED')
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_added_suppression_marker_fails(self):
        self.change('src/A.java', added=['  int f() { return 1; } // #lizard forgive'])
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
        for i, line in enumerate(lines.values()):
            self.change(f'f{i}.txt', added=[line])
        code, out = self.gate()
        self.assertEqual(1, code, out)
        for tool in lines:
            self.assertIn(f'added {tool} suppression marker', out)

    def test_marker_after_a_line_that_starts_with_plus_plus_is_found(self):
        self.change('src/A.java', added=['++ counter;', 'int f() {} // NOPMD'])
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('src/A.java: added PMD suppression marker', out)

    def test_marker_in_a_non_ascii_file_name_is_reported_with_that_name(self):
        self.change('src/Café.java', added=['int f() {} // NOPMD'])
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('src/Café.java: added PMD suppression marker', out)

    def test_marker_after_a_form_feed_in_the_same_line_is_found(self):
        self.change('src/A.java', added=['int f() {}\f// NOPMD'])
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_ordinary_suppress_warnings_is_not_a_marker(self):
        self.change('src/A.java', added=['@SuppressWarnings("unchecked")'])
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_removed_suppression_marker_passes(self):
        self.change('old.java', removed=['class Old { // NOPMD'], added=['class Old {'])
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_file_without_a_patch_that_adds_lines_fails(self):
        self.change('src/Big.java', additions=5000, patch=None)
        del self.api[FILES][-1]['patch']
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('src/Big.java: the API left out all or part of its patch', out)

    def test_patch_shorter_than_its_additions_fails(self):
        self.change('src/A.java', added=['int x;'], additions=3)
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_binary_file_without_a_patch_passes(self):
        self.change('assets/icon.png', status='added')
        del self.api[FILES][-1]['patch']
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_file_list_shorter_than_changed_files_fails(self):
        self.change('src/A.java', added=['int x;'])
        self.changed_files = 3001
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('listed 1 of 3001 changed files', out)

    def test_dependency_bump_in_a_gradle_build_passes(self):
        self.change('build.gradle.kts', added=['implementation("a:b:2.0")'], removed=['implementation("a:b:1.0")'])
        self.change('gradle/libs.versions.toml', added=['b = "2.0"'], removed=['b = "1.0"'])
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_threshold_change_in_a_gradle_build_fails(self):
        cases = {
            'build.gradle': ('mutationThreshold = 60', 'mutationThreshold = 80'),
            'mod/build.gradle.kts': ('minimum = "0.50".toBigDecimal()', 'minimum = "0.80".toBigDecimal()'),
            'gradle.properties': ('pitest.mutationThreshold=70', 'pitest.mutationThreshold=85'),
            'gradle/quality.gradle': ('limit { minimum = 0.5 }', 'limit { minimum = 0.8 }'),
        }
        for name, (new, old) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.change(name, added=[new], removed=[old])
                code, out = self.gate()
                self.assertEqual(1, code, out)
                self.assertIn(f'{name}: changed threshold line', out)

    def test_removed_threshold_line_in_a_gradle_build_fails(self):
        self.change('build.gradle.kts', removed=['    minimum = "0.80".toBigDecimal()'])
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_gradle_build_without_a_patch_that_removes_lines_fails(self):
        self.change('build.gradle.kts', deletions=40)
        del self.api[FILES][-1]['patch']
        code, out = self.gate()
        self.assertEqual(1, code, out)

    def test_threshold_key_outside_a_gradle_build_passes(self):
        self.change('src/A.java', added=['int limit = minimum;'])
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_threshold_key_inside_a_longer_word_passes(self):
        self.change('build.gradle.kts', added=['val rateLimiter = "x"'])
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_threshold_key_input_adds_to_the_defaults(self):
        self.change('gradle.properties', added=['diffCoverageMin=70'], removed=['diffCoverageMin=80'])
        self.assertEqual(0, self.gate()[0])
        code, out = self.gate('--threshold-key', 'diffCoverageMin')
        self.assertEqual(1, code, out)
        self.setUp()
        self.change('build.gradle', added=['mutationThreshold = 1'])
        self.assertEqual(1, self.gate('--threshold-key', 'diffCoverageMin')[0])

    def test_path_input_replaces_the_defaults(self):
        self.workflow_change()
        self.change('config/thresholds.toml', added=['ccn = 20'])
        code, out = self.gate('--path', 'config/*.toml')
        self.assertEqual(1, code, out)
        self.assertIn('config/thresholds.toml: changed gate file', out)
        self.assertNotIn('quality.yml', out)

    def test_label_signal_passes_with_a_label_from_another_person(self):
        self.workflow_change()
        self.label_event()
        code, out = self.gate('--review-signal', 'label')
        self.assertEqual(0, code, out)
        self.assertIn('bob added the gate-change-reviewed label', out)
        self.assertEqual([FILES, EVENTS], self.paths_read())

    def test_label_signal_ignores_approvals(self):
        self.workflow_change()
        self.review()
        code, out = self.gate('--review-signal', 'label')
        self.assertEqual(1, code, out)

    def test_label_from_the_author_or_a_bot_fails(self):
        for login, kind in (('alice', 'User'), ('helper[bot]', 'Bot')):
            with self.subTest(login):
                self.setUp()
                self.workflow_change()
                self.label_event(login=login, kind=kind)
                self.assertEqual(1, self.gate('--review-signal', 'label')[0])

    def test_removed_label_fails(self):
        self.workflow_change()
        self.label_event()
        self.label_event(action='unlabeled')
        code, out = self.gate('--review-signal', 'label')
        self.assertEqual(1, code, out)

    def test_label_added_again_by_the_author_fails(self):
        self.workflow_change()
        self.label_event()
        self.label_event(action='unlabeled', login='alice')
        self.label_event(login='alice')
        code, out = self.gate('--review-signal', 'label')
        self.assertEqual(1, code, out)

    def test_custom_label_name(self):
        self.workflow_change()
        self.label_event(name='gate-change-reviewed')
        self.assertEqual(1, self.gate('--review-signal', 'label', '--label', 'gate-ok')[0])
        self.label_event(name='gate-ok')
        self.assertEqual(0, self.gate('--review-signal', 'label', '--label', 'gate-ok')[0])


class ApproverTest(unittest.TestCase):
    def test_dismissed_approval_does_not_count(self):
        reviews = [{'user': {'login': 'bob', 'type': 'User'}, 'state': 'DISMISSED', 'commit_id': 'h',
                    'author_association': 'MEMBER'}]
        self.assertEqual('', gate_tamper.approver(reviews, 'alice', 'h'))


if __name__ == '__main__':
    unittest.main()
