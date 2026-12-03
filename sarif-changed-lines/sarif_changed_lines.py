#!/usr/bin/env python3
"""Fail on SARIF results: all of them, or with --base only results that overlap a line changed since that ref.

Some tools report every finding in each changed file, so this script decides what fails. Results of the rules
named by --skip-overridden-rule do not fail when the flagged declaration is annotated `@Override`, because an
overriding method cannot change its parameters.

Qlty reports qlty:file-complexity on the whole of a file, so with --base it overlaps any edit. With --base-sarif, a
Qlty report of the merge base measured by the same Qlty version and config, such a result fails only when its count
is new or higher than on the base. A missing or invalid measurement on either side fails.

Usage: sarif_changed_lines.py --sarif FILE [--base REF [--base-sarif FILE]] [--skip-overridden-rule RULE ...]
"""
import argparse
import json
import os
import re
import subprocess
import sys

FILE = re.compile(r'^diff --git ', re.MULTILINE)
NEW_PATH = re.compile(r'^\+\+\+ b/(.+)$', re.MULTILINE)
HUNK = re.compile(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', re.MULTILINE)
FILE_COMPLEXITY = 'qlty:file-complexity'


def changed_lines(diff):
    """Map each path in a `git diff -U0` to the set of line numbers it adds or changes."""
    changed = {}
    for section in FILE.split(diff)[1:]:
        header, _, hunks = section.partition('\n@@')
        path = NEW_PATH.search(header)
        if path:
            changed[path[1]] = added_lines('@@' + hunks)
    return changed


def added_lines(hunks):
    """The new-side line numbers of each `@@ -a,b +c,d @@` hunk header."""
    spans = ((int(h[1]), int(h[2] or 1)) for h in HUNK.finditer(hunks))
    return {line for start, count in spans for line in range(start, start + count)}


def read_lines(path):
    with open(path, encoding='utf-8') as source:
        return source.read().splitlines()


def overrides(source, start):
    """Whether the declaration starting on 1-based line `start` of `source` is annotated `@Override`."""
    line = start - 1
    if '@Override' in source[line]:
        return True
    line -= 1
    while line >= 0 and source[line].strip().startswith('@'):
        if source[line].strip().startswith('@Override'):
            return True
        line -= 1
    return False


def results(sarif, skip_rules=(), read=read_lines):
    """Each result as (path, its lines, `path:line: rule: message`, result), leaving out skipped overridden methods."""
    for result in (r for run in sarif['runs'] for r in run['results']):
        location = result['locations'][0]['physicalLocation']
        path, region = location['artifactLocation']['uri'], location['region']
        if result['ruleId'] in skip_rules and overrides(read(path), region['startLine']):
            continue
        lines = range(region['startLine'], region.get('endLine', region['startLine']) + 1)
        yield path, lines, f"{path}:{region['startLine']}: {result['ruleId']}: {result['message']['text']}", result


def on_changed_lines(sarif, changed, skip_rules=(), read=read_lines, ratchet=None):
    """Each result whose region overlaps a changed line of its file.

    With `ratchet`, a qlty:file-complexity result fails only when ratchet(path, result) gives a reason.
    """
    found = []
    for path, lines, text, result in results(sarif, skip_rules, read):
        if not changed.get(path, set()).intersection(lines):
            continue
        if ratchet and result['ruleId'] == FILE_COMPLEXITY:
            reason = ratchet(path, result)
            if reason:
                found.append(f'{text} ({reason})')
            else:
                print(f'{text} (not higher than on the base)')
        else:
            found.append(text)
    return found


def measured(result):
    """The (count, threshold) Qlty measured for a result, or None when its properties do not hold both numbers."""
    properties = result.get('properties') or {}
    values = properties.get('actual'), properties.get('threshold')
    return values if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values) else None


def qlty_version(sarif):
    return sarif['runs'][0]['tool']['driver'].get('semanticVersion')


def base_counts(report, version):
    """Map each path to its measured qlty:file-complexity, from the base report at `report`.

    None when the report is missing, invalid, or written by another Qlty version than `version`.
    """
    try:
        with open(report, encoding='utf-8') as source:
            sarif = json.load(source)
        if not version or qlty_version(sarif) != version:
            return None
        return {path: measured(result) for path, _, _, result in results(sarif) if result['ruleId'] == FILE_COMPLEXITY}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def file_complexity_ratchet(base, counts, in_base):
    """ratchet(path, result): why a head qlty:file-complexity result fails against `counts` of the base, or None."""
    def ratchet(path, result):
        head = measured(result)
        if head is None:
            return 'the head report has no measured count'
        if counts is None:
            return f'no valid measurement of {base} by the same Qlty version'
        if path not in counts:
            return 'new over the threshold: ' + ('a new file' if not in_base(path) else f'below it on {base}')
        if counts[path] is None or counts[path][1] != head[1]:
            return f'no measurement of {base} with the same threshold'
        if head[0] > counts[path][0]:
            return f'count rose from {counts[path][0]:g} on {base}'
        return None
    return ratchet


def changed_since(base):
    diff_command = ['git', 'diff', '-U0', '--no-color', f'{base}...HEAD']
    return changed_lines(subprocess.run(diff_command, capture_output=True, text=True, check=True).stdout)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--sarif', required=True, help='SARIF file.')
    parser.add_argument('--base', default='', help='Base ref. Empty fails on every result.')
    parser.add_argument('--base-sarif', default='', help='Qlty SARIF report of the merge base of --base and HEAD.')
    parser.add_argument('--skip-overridden-rule', action='append', default=[])
    args = parser.parse_args(argv)
    with open(args.sarif, encoding='utf-8') as source:
        sarif = json.load(source)
    if args.base:
        ratchet = None
        if args.base_sarif:
            merge_base = ['git', 'merge-base', args.base, 'HEAD']
            base = subprocess.run(merge_base, capture_output=True, text=True, check=True).stdout.strip()
            in_base = lambda path: subprocess.run(['git', 'cat-file', '-e', f'{base}:{path}'],
                                                  capture_output=True).returncode == 0
            ratchet = file_complexity_ratchet(base, base_counts(args.base_sarif, qlty_version(sarif)), in_base)
        found = on_changed_lines(sarif, changed_since(args.base), args.skip_overridden_rule, ratchet=ratchet)
    else:
        found = [text for _, _, text, _ in results(sarif, args.skip_overridden_rule)]
    print('\n'.join(found) or 'sarif gate: pass')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            out.write(f'findings={len(found)}\n')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
