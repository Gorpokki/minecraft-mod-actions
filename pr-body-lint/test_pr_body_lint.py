import contextlib
import io
import os
import unittest
from unittest.mock import patch

import pr_body_lint as lint

SKETCH = '```\nfoo() -> bar()\n```'
GOOD = f"""## Context
Why.

## Change
- One bullet.

{SKETCH}

## Evidence
Before: 3 failures. After: 0 failures.

Code quality: worst CCN 4 before, 4 after.

## Merge Danger
**Door:** two-way. **Blast Radius:** low

## Not covered
- Nothing.
"""
CODE = lint.extension_set(lint.DEFAULT_CODE_EXTENSIONS)


def run(body, files=()):
    return lint.check(body, lambda: list(files), CODE)


class HeadingTest(unittest.TestCase):
    def test_good_body_passes(self):
        self.assertEqual([], run(GOOD))

    def test_each_missing_heading_is_listed(self):
        for name in ('Context', 'Evidence', 'Merge Danger', 'Not covered'):
            body = GOOD.replace(f'## {name}', f'### {name}')
            problems = run(body)
            self.assertTrue(any(f'"## {name}"' in p for p in problems), name)

    def test_missing_change_is_listed(self):
        problems = run(GOOD.replace('## Change', '## Something else'))
        self.assertTrue(any('Change (or Executive summary)' in p for p in problems))

    def test_heading_is_case_insensitive_with_trailing_spaces(self):
        self.assertEqual([], run(GOOD.replace('## Context', '## CONTEXT   ').replace('## Not covered', '## not COVERED\t')))

    def test_duplicate_heading_fails(self):
        problems = run(GOOD + '\n## Context\nAgain.\n')
        self.assertEqual(['The "## Context" heading appears 2 times. It must appear once.'], problems)

    def test_heading_inside_code_fence_does_not_count(self):
        body = GOOD.replace('## Not covered\n- Nothing.\n', '```\n## Not covered\n```\n')
        self.assertEqual(['Missing the "## Not covered" heading.'], run(body))

    def test_tilde_fence_and_longer_closing_fence(self):
        body = GOOD.replace('## Merge Danger', '~~~~\n## Merge Danger\n~~~~~\n')
        self.assertEqual(['Missing the "## Merge Danger" heading.'], run(body))

    def test_fence_not_closed_by_shorter_or_other_fence(self):
        body = GOOD.replace('## Merge Danger', '````\n```\n~~~\n## Merge Danger\n')
        self.assertTrue(any('Merge Danger' in p for p in run(body)))

    def test_research_variant_passes(self):
        self.assertEqual([], run(GOOD.replace('## Change', '## Executive summary')))

    def test_change_and_executive_summary_together_fail(self):
        body = GOOD.replace('## Evidence', f'## Executive summary\n{SKETCH}\n\n## Evidence')
        self.assertEqual(['The "## Change (or Executive summary)" heading appears 2 times. It must appear once.'], run(body))


class SketchTest(unittest.TestCase):
    def test_change_without_sketch_fails(self):
        problems = run(GOOD.replace(SKETCH, 'Just words.'))
        self.assertEqual(1, len(problems))
        self.assertIn('no show-me sketch', problems[0])

    def test_image_counts(self):
        self.assertEqual([], run(GOOD.replace(SKETCH, '![diagram](diagram.svg)')))

    def test_mermaid_block_counts(self):
        self.assertEqual([], run(GOOD.replace(SKETCH, '```mermaid\ngraph TD\n```')))

    def test_sketch_in_another_section_does_not_count(self):
        body = GOOD.replace(SKETCH, 'Just words.').replace('Why.', f'Why.\n{SKETCH}')
        self.assertEqual(1, len(run(body)))

    def test_research_sketch_counts_in_executive_summary(self):
        body = GOOD.replace('## Change', '## Executive summary').replace(SKETCH, 'Words.')
        self.assertEqual(1, len(run(body)))


class EvidenceTest(unittest.TestCase):
    def test_missing_before_and_after_are_listed(self):
        problems = run(GOOD.replace('Before: 3 failures. After: 0 failures.', 'Tests pass.').replace('before, 4 after', 'ok'))
        self.assertEqual(['The Evidence section does not mention "before".', 'The Evidence section does not mention "after".'], problems)

    def test_words_must_stand_alone(self):
        problems = run(GOOD.replace('Before: 3 failures. After: 0 failures.', 'Beforehand and afterwards.').replace('before, 4 after', 'ok'))
        self.assertEqual(2, len(problems))

    def test_words_are_case_insensitive(self):
        self.assertEqual([], run(GOOD.replace('Before: 3 failures. After: 0 failures.', 'BEFORE 3, AFTER 0.')))


class CodeQualityTest(unittest.TestCase):
    NO_LINE = GOOD.replace('Code quality: worst CCN 4 before, 4 after.', 'Nothing here.')

    def test_code_change_needs_the_line(self):
        problems = run(self.NO_LINE, ['src/Main.java', 'README.md'])
        self.assertEqual(1, len(problems))
        self.assertIn('src/Main.java', problems[0])

    def test_docs_only_change_needs_no_line(self):
        self.assertEqual([], run(self.NO_LINE, ['README.md', 'data/config.json']))

    def test_json_is_not_code_by_default(self):
        self.assertFalse(lint.is_code_file('a/b.json', CODE))

    def test_default_extensions_are_code(self):
        for name in ('A.java', 'a.kt', 'b.kts', 'build.gradle', 'a.groovy', 'a.py', 'a.sh', 'a.bash', 'a.js', 'a.mjs', 'a.ts', 'a.tsx', 'a.jsx', 'a.rs', 'a.c', 'a.cc', 'a.cpp', 'a.h', 'a.hpp', 'a.ps1', 'ci.yml', 'action.yaml', 'A.JAVA'):
            self.assertTrue(lint.is_code_file(f'dir/{name}', CODE), name)

    def test_file_without_extension_is_not_code(self):
        self.assertFalse(lint.is_code_file('dir.java/Makefile', CODE))

    def test_extensions_override(self):
        self.assertEqual({'json', 'toml'}, lint.extension_set('.json, toml'))
        self.assertEqual(1, len(lint.check(self.NO_LINE, lambda: ['a.json'], lint.extension_set('json'))))

    def test_line_forms(self):
        for line in ('Code quality: CCN 3', '**Code quality:** CCN 3', '**Code quality**: CCN 3', '- Code quality: 3', '* **Code quality:** 3', 'code quality: 3'):
            self.assertTrue(lint.has_code_quality_line(line), line)

    def test_line_needs_a_digit(self):
        self.assertFalse(lint.has_code_quality_line('Code quality: not applicable'))

    def test_line_must_start_the_line(self):
        self.assertFalse(lint.has_code_quality_line('See Code quality: 3'))

    def test_line_in_code_fence_does_not_count(self):
        self.assertFalse(lint.has_code_quality_line('```\nCode quality: 3\n```'))

    def test_file_list_is_not_fetched_when_body_has_the_line(self):
        def boom():
            raise AssertionError('fetched')
        self.assertEqual([], lint.check(GOOD, boom, CODE))


class ShowMeTest(unittest.TestCase):
    BODY = '## Summary\n### Sketch\n' + SKETCH + '\n## Evidence\nBefore: no check. After: one check.\n'

    def test_summary_and_nested_sketch_pass_without_standard_headings(self):
        self.assertEqual([], lint.show_me_problems(self.BODY))

    def test_empty_fence_and_template_evidence_do_not_pass(self):
        body = ('## Change\n```\n\n```\n## Evidence\n'
                '- **Before:** <screenshot, output or failing run>\n'
                '- **After:** <the same change working; passing run or output>\n'
                '**Code quality:** 3 before, 4 after.\n')
        self.assertEqual(['show-me-change-missing', 'show-me-evidence-missing'],
                         [problem.split(':')[0] for problem in lint.show_me_problems(body)])

    def test_live_body_overrides_the_snapshot_in_both_directions(self):
        for live, snapshot, expected in [(self.BODY, '', 0), ('', self.BODY, 1)]:
            env = {'SHOW_ME_ONLY': 'true', 'PR_BODY': snapshot, 'GH_TOKEN': 'test-token',
                   'GITHUB_API_URL': 'https://api.example.test', 'GITHUB_REPOSITORY': 'o/r', 'PR_NUMBER': '7'}
            with patch.dict(os.environ, env), patch.object(lint, 'api_json', return_value={'body': live}) as api:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(expected, lint.main(), out.getvalue())
                api.assert_called_once_with('https://api.example.test/repos/o/r/pulls/7', 'test-token')
                print(out.getvalue(), end='')


class ReportTest(unittest.TestCase):
    def test_empty_body_lists_every_missing_heading(self):
        self.assertEqual(5, len(run('')))

    def test_every_problem_is_listed_at_once(self):
        body = '## Context\n## Change\nwords\n## Evidence\nwords\n'
        problems = run(body, ['a.py'])
        self.assertEqual(6, len(problems))


if __name__ == '__main__':
    unittest.main()
