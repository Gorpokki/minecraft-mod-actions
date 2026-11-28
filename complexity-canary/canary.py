#!/usr/bin/env python3
"""Plant a fixture above the complexity limits, and check that the complexity ratchet failed on it.

`plant` makes the current folder a new git repository: an empty root commit, then one commit that adds one
function with max(ccn-max, cognitive-max) + 1 flat `if` statements, so it is above both limits. The file sits at
a path the pathspecs select and has one of the extensions. It writes `root` to GITHUB_OUTPUT.
It fails when the folder holds anything other than `.mma-actions`, such as a checkout left on a reused runner.

`check` takes the outcome and findings of each complexity-ratchet run on that repository and exits 1 unless
every run failed with a CCN and a cognitive finding, which is two findings for the one fixture function.

Usage: canary.py plant [--ccn-max N] [--cognitive-max N] [--pathspec LINES] [--extensions EXTS]
       canary.py check --run NAME OUTCOME FINDINGS [--run NAME OUTCOME FINDINGS ...]
"""
import argparse
import contextlib
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path


def java_like(count):
    ifs = ''.join(f'        if (x == {i}) {{ return {i}; }}\n' for i in range(count))
    return f'class Canary {{\n    int over(int x) {{\n{ifs}        return -1;\n    }}\n}}\n'


def javascript(count):
    ifs = ''.join(f'    if (x === {i}) {{ return {i}; }}\n' for i in range(count))
    return f'function over(x) {{\n{ifs}    return -1;\n}}\n'


def python(count):
    ifs = ''.join(f'    if x == {i}:\n        return {i}\n' for i in range(count))
    return f'def over(x):\n{ifs}    return -1\n'


FIXTURES = {'.java': java_like, '.cs': java_like, '.js': javascript, '.cjs': javascript, '.py': python}
IDENTITY = ('-c', 'user.name=canary', '-c', 'user.email=canary@invalid')


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout


def host_paths(spec, ext):
    """Paths a non-magic pathspec could select for a file with this extension."""
    if spec.startswith(':'):
        return []
    stem = re.sub(r'\[!?\^?(.)[^\]]*\]', r'\1', spec)
    stem = stem.replace('**', 'canary').replace('*', 'Canary').replace('?', 'C').rstrip('/')
    paths = [stem, stem + ext, f'{stem}/Canary{ext}']
    return [posixpath.normpath(p) for p in paths if p.endswith(ext) and not p.startswith(('/', '..'))]


def place(pathspecs, extensions, count):
    """Write the fixture at the first path the pathspecs select. Return the path, or None when none is selected."""
    for ext in extensions:
        for spec in pathspecs:
            for path in host_paths(spec, ext):
                file = Path(path)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(FIXTURES[ext](count), encoding='utf-8')
                if path in git('ls-files', '--others', '--', *pathspecs).splitlines():
                    return path
                file.unlink()
                with contextlib.suppress(OSError):
                    os.removedirs(file.parent)
    return None


def plant(args):
    pathspecs = [line for line in args.pathspec.splitlines() if line] or ['*.java']
    exts = args.extensions.split()
    hosts = list(FIXTURES) if not exts or '*' in exts else [e for e in exts if e in FIXTURES]
    others = sorted(entry.name for entry in Path('.').iterdir() if entry.name != '.mma-actions')
    if others:
        print(f"::error::The canary needs a workspace that holds only .mma-actions, but it also holds {', '.join(others)}. "
              'Run the canary in its own job on a clean workspace.')
        return 1
    git('init', '-q')
    git(*IDENTITY, 'commit', '-q', '--allow-empty', '-m', 'root')
    root = git('rev-parse', 'HEAD').strip()
    path = place(pathspecs, hosts, max(int(args.ccn_max), int(args.cognitive_max)) + 1)
    if path is None:
        print(f"::error::No fixture can be planted: no file with an extension in {', '.join(hosts) or 'none'} "
              f"is selected by the pathspecs {pathspecs}. The canary supports {', '.join(FIXTURES)}.")
        return 1
    git('add', '--', path)
    git(*IDENTITY, 'commit', '-q', '-m', 'canary')
    print(f'canary: planted {path}')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        out.write(f'root={root}\n')
    return 0


def check(args):
    failed = False
    for name, outcome, findings in args.run:
        count = int(findings) if findings.isdigit() else 0
        if outcome == 'failure' and count >= 2:
            print(f'canary: {name}: the gate failed with {count} findings, as it must.')
        else:
            failed = True
            print(f'::error::Canary ({name}): the gate did not fail on the planted fixture with a CCN and a '
                  f"cognitive finding (outcome: {outcome}, findings: {findings or 'none'}). "
                  'It can no longer catch a function above the limits.')
    return 1 if failed else 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    planter = commands.add_parser('plant')
    planter.add_argument('--ccn-max', default='10')
    planter.add_argument('--cognitive-max', default='15')
    planter.add_argument('--pathspec', default='*.java', help='git pathspecs, one per line')
    planter.add_argument('--extensions', default='', help="Space-separated extensions, or '*'. Empty means every fixture extension")
    checker = commands.add_parser('check')
    checker.add_argument('--run', nargs=3, action='append', required=True, metavar=('NAME', 'OUTCOME', 'FINDINGS'))
    args = parser.parse_args(argv)
    return plant(args) if args.command == 'plant' else check(args)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
