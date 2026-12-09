#!/usr/bin/env python3
"""Fail when a function is above a cyclomatic (CCN) or cognitive complexity limit.

CCN counts the paths through a function. Cognitive complexity (lizard -Ecognitive) counts how hard a function
is to read: nesting costs more. A reviewed exception is a `// #lizard forgive` comment inside the function.

Without --base, every function in every tracked file that matches the pathspecs is checked. With --base, only
changed functions count: a function fails when it is new or got worse and ends above a limit. Function moves
and renames count as new.

Sentinel: when the pull request changes a source file but the pathspecs and --extensions match no tracked file,
the gate fails, so a pathspec that matches nothing cannot pass silently. A pull request whose changes fall outside
the pathspecs still passes. Source files are the files the pull request adds, modifies or renames (merge base of
--pr-base, or of --base, to HEAD, every path) whose extension is in --extensions, or in the default source list when
--extensions is '*'. Without --pr-base and --base there is no pull request and no sentinel.

Sync paths: --sync-path names a directory of copied upstream code. The pull request's changed files (the same diff
as the sentinel) under a sync path are not measured, and the step summary lists them. Unchanged files are never
skipped. A sync path that covers a workflow, action or threshold file (PROTECTED) is ignored and fails the gate, so
a sync path cannot hide a gate edit. Skipped files count neither as measured files nor as changed source files.

Usage: lizard_gate.py [--base REF] [--pr-base REF] [--ccn-max N] [--cognitive-max N] [--pathspec GLOB ...]
                      [--extensions EXT ...] [--sync-path PATHSPEC ...]
"""
import argparse
import ast
import os
import re
import subprocess
import sys

import lizard
from lizard_languages import get_reader_for


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout


MODIFIERS = re.compile(r'\bfinal\b|@ [\w$]+(?: \. [\w$]+)*')
PARAMETER_NAME = re.compile(r' [\w$]+((?: \[ \])*)$')


def parameter_type(parameter):
    """Type of one lizard parameter, without annotations, final, or the name."""
    text = ' ' + MODIFIERS.sub(' ', parameter)
    return ' '.join(PARAMETER_NAME.sub(r'\1', text).split())


SOURCES = ('.py', '.js', '.cjs', '.cs', '.java')
NODE_READERS = {'.ts': 'TypeScriptReader', '.tsx': 'TSXReader', '.mjs': 'JavaScriptReader'}

# Files that run the gates or hold their thresholds. A sync path may never cover one of them.
PROTECTED = ('.github/**', '**/action.yml', '**/action.yaml', '.qlty/**', '.vale.ini', '.vale/**',
             '.poutine.yml', '.poutine.yaml', '**/*.gradle', '**/*.gradle.kts', '**/gradle.properties')


def python_names(source):
    """Map the start line of each Python function to its AST-qualified name, such as `A.judge`."""
    names = {}

    def visit(node, scopes=()):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = (*scopes, child.name)
                if not isinstance(child, ast.ClassDef):
                    names[child.lineno] = '.'.join(name)
                visit(child, name)
            else:
                visit(child, scopes)

    try:
        visit(ast.parse(source))
    except (SyntaxError, ValueError):
        pass
    return names


def signature(function):
    """Qualified name and parameter types, minus parameter names, final, and annotations. long_name gives the scope when it has one; name is used otherwise, since long_name omits the owner of a top-level enum constant body."""
    qualified = function.long_name.split('(')[0].strip()
    if '::' not in qualified:
        qualified = function.name
    types = (parameter_type(parameter) for parameter in function.full_parameters)
    return f"{qualified}({', '.join(types)})"


def complexity(analyzer, rev, path):
    """Map each function signature in one file to its [(CCN, cognitive), start line] versions."""
    try:
        source = git('show', f'{rev}:{path}')
    except subprocess.CalledProcessError:
        return {}
    reader = NODE_READERS.get(os.path.splitext(path)[1])
    if reader and getattr(get_reader_for(path), '__name__', None) != reader:
        raise SystemExit(f'lizard gate: {path} needs the {reader} parser; use Lizard 1.24.1 or a compatible version.')
    names = python_names(source) if path.endswith('.py') else {}
    functions = {}
    for function in analyzer.analyze_source_code(path, source).function_list:
        scores = (function.cyclomatic_complexity, function.cognitive_complexity)
        key = names.get(function.start_line) or signature(function)
        functions.setdefault(key, []).append((scores, function.start_line))
    return functions


def ratchet(metrics, path, name, versions, old_versions):
    """Report each metric where a function is new or worse and ends above its limit. A new function's old score is 0."""
    paired = [[0] * len(metrics) for _ in versions]
    for m in range(len(metrics)):
        olds = sorted((scores[m] for scores, _ in old_versions), reverse=True) + [0] * len(versions)
        ranked = sorted(range(len(versions)), key=lambda i: versions[i][0][m], reverse=True)
        for i, old in zip(ranked, olds):
            paired[i][m] = old
    return [f'{path}:{line}: {name} {metric} {paired[i][m]} -> {score} (max {limit})'
            for i, (scores, line) in enumerate(versions)
            for m, ((metric, limit), score) in enumerate(zip(metrics, scores))
            if score > max(limit, paired[i][m])]


def wanted(path, extensions):
    return extensions is None or path.endswith(extensions)


def every_function(analyzer, metrics, pathspecs, extensions, synced):
    bad, checked, skipped = [], 0, 0
    for path in sorted(set(git('ls-files', '--', *pathspecs).splitlines()) - synced):
        if not wanted(path, extensions):
            skipped += 1
            continue
        checked += 1
        for name, versions in complexity(analyzer, 'HEAD', path).items():
            bad += ratchet(metrics, path, name, versions, ())
    return bad, checked, skipped


def changed_functions(analyzer, metrics, pathspecs, base, extensions, synced):
    base = git('merge-base', base, 'HEAD').strip()
    changes = git('diff', '--name-status', '--find-renames', '--diff-filter=AMR', base, 'HEAD', '--', *pathspecs)
    bad, checked, skipped = [], 0, 0
    for status, *paths in (line.split('\t') for line in changes.splitlines()):
        before, path = paths[0], paths[-1]
        if path in synced:
            continue
        if not wanted(path, extensions):
            skipped += 1
            continue
        checked += 1
        old = complexity(analyzer, base, before) if status[0] != 'A' else {}
        for name, versions in complexity(analyzer, 'HEAD', path).items():
            bad += ratchet(metrics, path, name, versions, old.get(name, ()))
    return bad, checked, skipped


def changed_files(base, *pathspecs):
    """Files the pull request adds, modifies or renames: merge base of base to HEAD, limited to pathspecs when given."""
    base = git('merge-base', base, 'HEAD').strip()
    changes = git('diff', '--name-only', '--find-renames', '--diff-filter=AMR', base, 'HEAD', '--', *pathspecs)
    return changes.splitlines()


def sync_paths(specs, pr_base):
    """Return (changed files under the usable sync paths, error lines). An entry that covers a PROTECTED file, or that
    uses exclude magic, is ignored and gives an error."""
    protected = set(git('ls-files', '--', *(f':(glob){glob}' for glob in PROTECTED)).splitlines())
    usable, errors = [], []
    for spec in specs:
        covered = sorted(protected & set(git('ls-files', '--', spec).splitlines()))
        if covered or spec.startswith((':!', ':^')) or re.match(r':\([^)]*exclude', spec):
            errors.append(f"::error::sync-paths entry '{spec}' is ignored: it covers a workflow, action or threshold file "
                          f"({covered[0] if covered else 'exclude magic'}). Name only directories of synced code.")
        else:
            usable.append(spec)
    return (changed_files(pr_base, *usable) if usable and pr_base else []), errors


def summarize(specs, synced, errors):
    """Print the sync-paths result and append it to the step summary. No sync paths prints nothing."""
    if not specs:
        return
    lines = [f'lizard gate: skipped {len(synced)} changed file(s) under sync-paths', *(f'- {p}' for p in synced)]
    lines = [*errors, *(lines if synced else ['lizard gate: sync-paths: no files skipped'])]
    print('\n'.join(lines))
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
            out.write('### Complexity gate: sync-paths\n\n' + '\n'.join(line.removeprefix('::error::') for line in lines) + '\n')


def sentinel(pr_base, pathspecs, extensions, synced):
    """Message when the pull request changes source files outside the sync paths but the pathspecs and extensions
    match no tracked file outside them, else empty."""
    tracked = set(git('ls-files', '--', *pathspecs).splitlines()) - synced
    if not pr_base or any(wanted(path, extensions) for path in tracked):
        return ''
    sources = [path for path in changed_files(pr_base) if path.endswith(extensions or SOURCES) and path not in synced]
    if not sources:
        return ''
    return (f'lizard gate: the pull request changes {len(sources)} source file(s) with extensions '
            f"{' '.join(extensions or SOURCES)}, for example {sources[0]}, but the pathspec and extensions inputs match no tracked file. "
            'Fix the pathspec or extensions input so the gate measures them.')


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', default='', help='Base ref. Empty checks every function.')
    parser.add_argument('--pr-base', default='', help='Base ref of the pull request for the sentinel. Default: --base')
    parser.add_argument('--ccn-max', type=int, default=10)
    parser.add_argument('--cognitive-max', type=int, default=15)
    parser.add_argument('--pathspec', action='append', default=[], help='git pathspec; repeatable. Default *.java')
    parser.add_argument('--extensions', nargs='+', default=list(SOURCES), help="File extensions to check, or '*' for every matched file. Default: %(default)s")
    parser.add_argument('--sync-path', action='append', default=[], help='git pathspec of synced upstream code; repeatable')
    args = parser.parse_args(argv)
    extensions = None if '*' in args.extensions else tuple(args.extensions)
    pathspecs = args.pathspec or ['*.java']
    metrics = (('CCN', args.ccn_max), ('cognitive', args.cognitive_max))
    analyzer = lizard.FileAnalyzer(lizard.get_extensions(['cognitive']))
    pr_base = args.pr_base or args.base
    synced, errors = sync_paths(args.sync_path, pr_base) if args.sync_path else ([], [])
    summarize(args.sync_path, synced, errors)
    synced = set(synced)
    if args.base:
        bad, checked, skipped = changed_functions(analyzer, metrics, pathspecs, args.base, extensions, synced)
    else:
        bad, checked, skipped = every_function(analyzer, metrics, pathspecs, extensions, synced)
    return report(bad, sentinel(pr_base, pathspecs, extensions, synced), checked, skipped) or int(bool(errors))


def report(bad, empty, checked, skipped):
    """Print the result, write the step outputs, and return the exit code."""
    print('\n'.join(bad) or empty or 'lizard gate: pass')
    print(f'lizard gate: measured {checked} file(s)')
    if skipped:
        print(f'lizard gate: skipped {skipped} file(s) not matching --extensions')
    if bad:
        print('Split the function, or add a reviewed `// #lizard forgive` comment inside it.')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            out.write(f'findings={len(bad)}\n')
    return 1 if bad or empty else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
