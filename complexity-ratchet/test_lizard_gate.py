import contextlib
import io
import os
import subprocess
import tempfile
import unittest
import unittest.mock

import lizard_gate

METRICS = (('CCN', 10), ('cognitive', 15))


def java(int_decl='int x', var='x', overload_ifs=11, string_value=0):
    ifs = ''.join(f' if ({var} == {i}) {{ return {i}; }}' for i in range(overload_ifs))
    return ('class A {\n'
            f'  int f({int_decl}) {{{ifs} return 0; }}\n'
            f'  int f(String s) {{ return {string_value}; }}\n'
            '}\n')


def enum_java(y_ifs=0, y_return=0, simple_z=False):
    x_ifs = ''.join(f' if (x == {i}) {{ return {i}; }}' for i in range(11))
    y_body = ''.join(f' if (x == {i}) {{ return {i}; }}' for i in range(y_ifs))
    z = '  Z { int g(int x) { return 0; } },\n' if simple_z else ''
    return ('enum E {\n'
            f'  X {{ int g(int x) {{{x_ifs} return 0; }} }},\n'
            f'{z}'
            f'  Y {{ int g(int x) {{{y_body} return {y_return}; }} }};\n'
            '}\n')


class OverloadRatchetTest(unittest.TestCase):
    def setUp(self):
        cwd = os.getcwd()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, cwd)
        os.chdir(tmp.name)
        subprocess.run(['git', 'init', '-q'], check=True)

    def commit(self, source):
        with open('A.java', 'w', encoding='utf-8') as f:
            f.write(source)
        subprocess.run(['git', 'add', 'A.java'], check=True)
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-qm', 'x'], check=True)

    def gate(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = lizard_gate.main(['--base', 'HEAD~1'])
        return code, out.getvalue()

    def test_unchanged_complex_overload_passes_when_sibling_overload_changes(self):
        self.commit(java(overload_ifs=11, string_value=0))
        self.commit(java(overload_ifs=11, string_value=1))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_renamed_or_final_parameter_of_unchanged_complex_overload_passes(self):
        self.commit(java(int_decl='int x', var='x'))
        self.commit(java(int_decl='final int count', var='count'))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_added_annotation_on_parameter_of_unchanged_complex_overload_passes(self):
        self.commit(java(int_decl='int x', var='x'))
        self.commit(java(int_decl='@Nullable int x', var='x'))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_c_style_array_parameter_renamed_on_unchanged_complex_overload_passes(self):
        self.commit(java(int_decl='int[] x', var='x'))
        self.commit(java(int_decl='int count[]', var='count'))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_unchanged_duplicate_signature_passes_when_sibling_changes(self):
        self.commit(enum_java(y_return=0))
        self.commit(enum_java(y_return=1))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_unchanged_complex_duplicate_passes_when_simple_duplicate_is_added(self):
        self.commit(enum_java())
        self.commit(enum_java(simple_z=True))
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_duplicate_signature_that_got_worse_fails(self):
        self.commit(enum_java(y_ifs=0))
        self.commit(enum_java(y_ifs=11))
        code, out = self.gate()
        self.assertEqual(1, code)
        self.assertIn('E::g(int) CCN 1 -> 12', out)

    def test_changed_complex_overload_worse_than_before_fails(self):
        self.commit(java(overload_ifs=11))
        self.commit(java(overload_ifs=12))
        code, out = self.gate()
        self.assertEqual(1, code)
        self.assertIn('CCN 12 -> 13', out)


def judges(a_ifs, b_ifs):
    def body(n):
        return ''.join(f'        if x == {i}:\n            return {i}\n' for i in range(n)) + '        return 0\n'
    return f'class A:\n    def judge(self, x):\n{body(a_ifs)}\n\nclass B:\n    def judge(self, x):\n{body(b_ifs)}'


WAIT_FOR = '\n'.join(
    ['jobs:', '  boot:', '    steps:', '      - run: |', '          wait_for() {']
    + [f'            if [ "$1" = {i} ]; then echo {i}; fi' for i in range(12)]
    + ['          }', ''])


class RepoTest(unittest.TestCase):
    def setUp(self):
        cwd = os.getcwd()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, cwd)
        os.chdir(tmp.name)
        subprocess.run(['git', 'init', '-q'], check=True)

    def commit(self, **files):
        for name, text in files.items():
            os.makedirs(os.path.dirname(name) or '.', exist_ok=True)
            with open(name, 'w', encoding='utf-8') as f:
                f.write(text)
            subprocess.run(['git', 'add', name], check=True)
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-qm', 'x'], check=True)

    def gate(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = lizard_gate.main(['--base', 'HEAD~1', '--pathspec', '.', *args])
        return code, out.getvalue()


class ExtensionTest(RepoTest):
    def test_node_suffixes_enforce_the_caller_ratchet(self):
        headers = {
            'score.ts': 'export function typed(x: number): number {',
            'score.tsx': 'export function jsx(x: number): number { const view = <span>{x}</span>;',
            'score.mjs': 'export function moduleScore(x) {',
        }
        def source(header, branches, fallback=0):
            return header + ''.join(f'\n if (x === {i}) return {i};' for i in range(branches)) + f'\n return {fallback};\n}}\n'

        self.commit(**{'notes.md': 'base\n'})
        self.commit(**{path: source(header, 16) for path, header in headers.items()})
        args = ('--ccn-max', '15', '--cognitive-max', '15', '--extensions', '.py', '.js', '.cjs', '.ts', '.tsx', '.mjs')
        code, out = self.gate(*args)
        self.assertEqual(1, code, out)
        self.assert_scores(out, headers, '0 -> 17', '0 -> 16')
        print(out, end='')

        self.commit(**{path: source(header, 16, -1) for path, header in headers.items()})
        code, out = self.gate(*args)
        self.assertEqual(0, code, out)
        self.assertEqual(0, self.gate()[0], 'Unrelated callers still use the old extension defaults.')

        self.commit(**{path: source(header, 17) for path, header in headers.items()})
        code, out = self.gate(*args)
        self.assertEqual(1, code, out)
        self.assert_scores(out, headers, '17 -> 18', '16 -> 17')
        print(out, end='')

    def assert_scores(self, out, paths, ccn, cognitive):
        for path in paths:
            self.assertRegex(out, rf'(?m)^{path}:1: .+ CCN {ccn} \(max 15\)$')
            self.assertRegex(out, rf'(?m)^{path}:1: .+ cognitive {cognitive} \(max 15\)$')

    def test_complex_shell_in_yaml_is_not_scored(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'.github/workflows/server-boot.yml': WAIT_FOR})
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_extensions_input_selects_files(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'.github/workflows/server-boot.yml': WAIT_FOR})
        code, out = self.gate('--extensions', '.yml')
        self.assertEqual(1, code)
        self.assertIn('wait_for() CCN 0 -> 13', out)

    def test_every_function_mode_skips_other_extensions(self):
        self.commit(**{'.github/workflows/server-boot.yml': WAIT_FOR})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = lizard_gate.main(['--pathspec', '.'])
        self.assertEqual(0, code, out.getvalue())

    def test_star_extension_checks_every_matched_file(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'.github/workflows/server-boot.yml': WAIT_FOR})
        code, out = self.gate('--extensions', '*')
        self.assertEqual(1, code, out)
        self.assertIn('wait_for() CCN 0 -> 13', out)
        self.assertNotIn('skipped', out)

    def test_pass_names_skipped_count_when_no_file_matches_extensions(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'.github/workflows/server-boot.yml': WAIT_FOR, 'notes.md': 'x\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertIn('skipped 2', out)

    def test_mixed_run_names_skipped_count(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'a.py': 'x = 2\n', 'notes.md': 'x\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertIn('skipped 1', out)


class SentinelTest(RepoTest):
    def run_gate(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = lizard_gate.main(list(args))
        return code, out.getvalue()

    def test_changed_source_with_pathspec_that_matches_nothing_fails(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'tools/b.py': 'def f():\n    return 1\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '*.java')
        self.assertEqual(1, code, out)
        self.assertIn('changes 1 source file(s)', out)
        self.assertIn('tools/b.py', out)
        self.assertIn('measured 0 file(s)', out)

    def test_changed_lines_pull_request_outside_pathspec_passes(self):
        self.commit(**{'A.java': 'class A {}\n', 'tools/gen.py': 'x = 1\n'})
        self.commit(**{'tools/gen.py': 'x = 2\n', '.github/scripts/x.js': 'let y = 1;\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '*.java')
        self.assertEqual(0, code, out)
        self.assertIn('measured 0 file(s)', out)

    def test_changed_lines_pull_request_outside_narrow_pathspec_passes(self):
        self.commit(**{'src/main/java/A.java': 'class A {}\n'})
        self.commit(**{'src/test/java/ATest.java': 'class ATest {}\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', 'src/main/java/**')
        self.assertEqual(0, code, out)

    def test_tracked_file_with_other_extension_does_not_satisfy_the_sentinel(self):
        self.commit(**{'A.kt': 'class A\n'})
        self.commit(**{'tools/b.py': 'x = 1\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '*.kt', '--extensions', '.py')
        self.assertEqual(1, code, out)

    def test_every_function_mode_with_pr_base_fails_when_nothing_is_measured(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'a.py': 'x = 2\n'})
        code, out = self.run_gate('--pr-base', 'HEAD~1', '--pathspec', '*.java')
        self.assertEqual(1, code, out)
        self.assertIn('.py .js .cjs .cs .java', out)

    def test_star_extensions_use_the_default_source_list(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'a.py': 'x = 2\n'})
        code, out = self.run_gate('--pr-base', 'HEAD~1', '--pathspec', '*.java', '--extensions', '*')
        self.assertEqual(1, code, out)

    def test_extensions_input_is_the_source_filter(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'a.py': 'x = 2\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '*.java', '--extensions', '.java')
        self.assertEqual(0, code, out)

    def test_pull_request_with_no_source_change_passes(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'notes.md': 'x\n', '.github/workflows/server-boot.yml': WAIT_FOR})
        code, out = self.run_gate('--pr-base', 'HEAD~1', '--pathspec', '*.java')
        self.assertEqual(0, code, out)

    def test_deleted_source_file_does_not_trip_the_sentinel(self):
        self.commit(**{'a.py': 'x = 1\n'})
        subprocess.run(['git', 'rm', '-q', 'a.py'], check=True)
        self.commit(**{'notes.md': 'x\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '*.java')
        self.assertEqual(0, code, out)

    def test_no_base_keeps_the_sentinel_off(self):
        self.commit(**{'a.py': 'x = 1\n'})
        code, out = self.run_gate('--pathspec', '*.java')
        self.assertEqual(0, code, out)
        self.assertIn('measured 0 file(s)', out)

    def test_measured_file_passes(self):
        self.commit(**{'a.py': 'x = 1\n'})
        self.commit(**{'a.py': 'x = 2\n'})
        code, out = self.run_gate('--base', 'HEAD~1', '--pathspec', '.')
        self.assertEqual(0, code, out)
        self.assertIn('measured 1 file(s)', out)


COMPLEX = java(overload_ifs=11)
WORKFLOW = 'on: pull_request\n'


class SyncPathTest(RepoTest):
    """A pull request that changes upstream copies under a sync path, alone or with other files."""

    def setUp(self):
        super().setUp()
        summary = tempfile.NamedTemporaryFile(delete=False)
        summary.close()
        self.addCleanup(os.unlink, summary.name)
        self.summary = summary.name
        env = unittest.mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': summary.name})
        env.start()
        self.addCleanup(env.stop)
        self.commit(**{'.github/workflows/quality.yml': WORKFLOW, 'notes.md': 'x\n'})

    def run_gate(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = lizard_gate.main(['--pathspec', '*.java', *args])
        with open(self.summary, encoding='utf-8') as f:
            return code, out.getvalue(), f.read()

    def test_change_only_under_sync_path_skips_and_lists_the_files(self):
        self.commit(**{'upstream/A.java': COMPLEX, 'upstream/B.java': COMPLEX})
        code, out, summary = self.run_gate('--base', 'HEAD~1', '--sync-path', 'upstream')
        self.assertEqual(0, code, out)
        self.assertIn('measured 0 file(s)', out)
        for text in (out, summary):
            self.assertIn('skipped 2 changed file(s) under sync-paths', text)
            self.assertIn('- upstream/A.java\n- upstream/B.java', text)

    def test_every_function_mode_skips_changed_synced_files_without_tripping_the_sentinel(self):
        self.commit(**{'upstream/A.java': COMPLEX})
        code, out, _ = self.run_gate('--pr-base', 'HEAD~1', '--sync-path', 'upstream/')
        self.assertEqual(0, code, out)
        self.assertNotIn('source file(s)', out)

    def test_unchanged_file_under_sync_path_is_still_measured(self):
        self.commit(**{'upstream/A.java': COMPLEX})
        self.commit(**{'upstream/B.java': 'class B {}\n'})
        code, out, _ = self.run_gate('--pr-base', 'HEAD~1', '--sync-path', 'upstream')
        self.assertEqual(1, code, out)
        self.assertIn('upstream/A.java:2: A::f(int) CCN 0 -> 12', out)
        self.assertIn('- upstream/B.java', out)

    def test_file_outside_sync_path_is_still_gated(self):
        self.commit(**{'upstream/A.java': COMPLEX, 'src/C.java': COMPLEX})
        code, out, summary = self.run_gate('--base', 'HEAD~1', '--sync-path', 'upstream')
        self.assertEqual(1, code, out)
        self.assertIn('src/C.java:2: A::f(int) CCN 0 -> 12', out)
        self.assertNotIn('upstream/A.java:', out)
        self.assertIn('skipped 1 changed file(s) under sync-paths\n- upstream/A.java', summary)

    def test_sentinel_counts_only_files_outside_sync_paths(self):
        self.commit(**{'upstream/A.java': 'class A {}\n', 'tools/b.py': 'x = 1\n'})
        code, out, _ = self.run_gate('--base', 'HEAD~1', '--sync-path', 'upstream', '--extensions', '.java', '.py')
        self.assertEqual(1, code, out)
        self.assertIn('changes 1 source file(s)', out)
        self.assertIn('tools/b.py', out)

    def test_empty_sync_paths_changes_nothing(self):
        self.commit(**{'upstream/A.java': COMPLEX, 'src/C.java': COMPLEX})
        code, out, summary = self.run_gate('--base', 'HEAD~1')
        self.assertEqual(1, code, out)
        self.assertIn('upstream/A.java:2: A::f(int) CCN 0 -> 12', out)
        self.assertIn('src/C.java:2: A::f(int) CCN 0 -> 12', out)
        self.assertNotIn('sync-paths', out)
        self.assertEqual('', summary)

    def test_sync_path_that_matches_no_change_says_no_files_skipped(self):
        self.commit(**{'src/C.java': 'class C {}\n'})
        code, out, summary = self.run_gate('--base', 'HEAD~1', '--sync-path', 'upstream')
        self.assertEqual(0, code, out)
        self.assertIn('no files skipped', out)
        self.assertIn('no files skipped', summary)

    def test_sync_path_covering_a_protected_file_is_ignored_and_fails(self):
        for i, spec in enumerate(('.', '.github', '*.yml', ':!src', ':(exclude)src')):
            with self.subTest(spec=spec):
                self.commit(**{'.github/workflows/quality.yml': WORKFLOW + f'# {spec}\n', f'src/C{i}.java': COMPLEX})
                code, out, summary = self.run_gate('--base', 'HEAD~1', '--sync-path', spec)
                self.assertEqual(1, code, out)
                self.assertIn(f"::error::sync-paths entry '{spec}' is ignored", out)
                self.assertIn(f'src/C{i}.java:2: A::f(int)', out)
                self.assertIn(f"sync-paths entry '{spec}' is ignored", summary)

    def test_protected_build_file_under_sync_path_rejects_the_entry(self):
        self.commit(**{'upstream/build.gradle': 'x\n', 'upstream/A.java': COMPLEX})
        code, out, _ = self.run_gate('--base', 'HEAD~1', '--sync-path', 'upstream')
        self.assertEqual(1, code, out)
        self.assertIn('(upstream/build.gradle)', out)
        self.assertIn('upstream/A.java:2: A::f(int) CCN 0 -> 12', out)


def nested_builders(server_ifs, client_ifs):
    def build(n):
        return 'void build(int x) {' + ''.join(f' if (x == {i}) {{ return; }}' for i in range(n)) + ' }'
    return ('class Config {\n'
            f'  static class Server {{ static class Builder {{ {build(server_ifs)} }} }}\n'
            f'  static class Client {{ static class Builder {{ {build(client_ifs)} }} }}\n'
            '}\n')


def judge_after_nested(nested, ifs):
    body = ''.join(f' if (x == {i}) {{ return {i}; }}' for i in range(ifs))
    nest = 'static class S {}\n  ' if nested else ''
    return f'class O {{\n  {nest}int judge(int x) {{{body} return 0; }}\n}}\n'


def two_classes_after_nested(o_ifs, p_ifs):
    def judge(n):
        return 'int judge(int x) {' + ''.join(f' if (x == {i}) {{ return {i}; }}' for i in range(n)) + ' return 0; }'
    return (f'class O {{ static class S {{}} {judge(o_ifs)} }}\n'
            f'class P {{ static class S {{}} {judge(p_ifs)} }}\n')


def namespaced_judges(n_ifs, m_ifs):
    def judge(n):
        return 'int Judge(int x) {' + ''.join(f' if (x == {i}) {{ return {i}; }}' for i in range(n)) + ' return 0; }'
    return (f'namespace N {{ class A {{ {judge(n_ifs)} }} }}\n'
            f'namespace M {{ class A {{ {judge(m_ifs)} }} }}\n')


class QualifiedNameTest(RepoTest):
    def test_nested_java_classes_with_same_method_name_are_not_paired_by_rank(self):
        self.commit(**{'Config.java': nested_builders(server_ifs=4, client_ifs=18)})
        self.commit(**{'Config.java': nested_builders(server_ifs=18, client_ifs=4)})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('Config::Server::Builder::build(int) CCN 5 -> 19 (max 10)', out)

    def test_unchanged_method_after_nested_class_passes_when_nested_class_is_added(self):
        self.commit(**{'O.java': judge_after_nested(nested=False, ifs=13)})
        self.commit(**{'O.java': judge_after_nested(nested=True, ifs=13)})
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_method_after_nested_class_is_not_paired_by_rank_with_sibling_class(self):
        self.commit(**{'O.java': two_classes_after_nested(o_ifs=4, p_ifs=18)})
        self.commit(**{'O.java': two_classes_after_nested(o_ifs=18, p_ifs=4)})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('O::judge(int) CCN 5 -> 19 (max 10)', out)

    def test_same_class_name_in_two_csharp_namespaces_is_not_paired_by_rank(self):
        self.commit(**{'A.cs': namespaced_judges(n_ifs=4, m_ifs=18)})
        self.commit(**{'A.cs': namespaced_judges(n_ifs=18, m_ifs=4)})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('N::A::Judge(int) CCN 5 -> 19 (max 10)', out)

    def test_same_method_name_in_two_classes_is_not_paired_by_rank(self):
        self.commit(**{'j.py': judges(a_ifs=18, b_ifs=4)})
        self.commit(**{'j.py': judges(a_ifs=4, b_ifs=18)})
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertIn('B.judge CCN 5 -> 19 (max 10)', out)

    def test_unchanged_python_method_passes_when_sibling_class_changes(self):
        self.commit(**{'j.py': judges(a_ifs=18, b_ifs=4)})
        self.commit(**{'j.py': judges(a_ifs=18, b_ifs=5)})
        code, out = self.gate()
        self.assertEqual(0, code, out)


class UnparseablePythonTest(RepoTest):
    def test_unchanged_function_in_unparseable_file_passes_when_line_above_moves(self):
        body = ''.join(f'    if x == {i}:\n        return {i}\n' for i in range(11))
        self.commit(**{'legacy.py': f'print "legacy"\ndef f(x):\n{body}    return 0\n'})
        self.commit(**{'legacy.py': f'import os\nprint "legacy"\ndef f(x):\n{body}    return 0\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)

    def test_null_byte_in_python_source_does_not_crash_the_gate(self):
        self.commit(**{'nul.py': 'x = 1\x00\n'})
        self.commit(**{'nul.py': 'x = 2\x00\n'})
        code, out = self.gate()
        self.assertEqual(0, code, out)


class RatchetTest(unittest.TestCase):
    def test_new_function_above_limit_fails(self):
        self.assertEqual(1, len(lizard_gate.ratchet(METRICS, 'A.java', 'f', [((11, 0), 3)], ())))

    def test_new_function_below_limit_passes(self):
        self.assertEqual([], lizard_gate.ratchet(METRICS, 'A.java', 'f', [((10, 15), 3)], ()))

    def test_old_function_not_worse_passes(self):
        self.assertEqual([], lizard_gate.ratchet(METRICS, 'A.java', 'f', [((12, 0), 3)], [((12, 0), 3)]))

    def test_old_function_worse_fails(self):
        found = lizard_gate.ratchet(METRICS, 'A.java', 'f', [((13, 0), 3)], [((12, 0), 3)])
        self.assertEqual(['A.java:3: f CCN 12 -> 13 (max 10)'], found)


if __name__ == '__main__':
    unittest.main()
