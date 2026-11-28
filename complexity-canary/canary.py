#!/usr/bin/env python3
"""Pass only when the complexity gate fails on a planted fixture scored with the caller's configuration.

The fixture is one function with max(ccn-max, cognitive-max) + 1 flat `if` statements, so it is above both
limits. It is written to a new git repository in a temporary folder, at a path that the caller's pathspecs and
extensions select, so nothing else ever scores it. The gate must exit 1 and report a CCN and a cognitive
finding, both for every function in the repository and for only the functions changed since the root commit.

Usage: canary.py [--ccn-max N] [--cognitive-max N] [--pathspec LINES] [--extensions EXTS] [--gate PATH]
"""
import argparse
import contextlib
import os
import posixpath
import re
import subprocess
import sys
import tempfile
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
DEFAULT_GATE = Path(__file__).resolve().parent.parent / 'complexity-ratchet' / 'lizard_gate.py'


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True, check=True).stdout


def host_paths(spec, ext):
    """Paths a non-magic pathspec could select for a file with this extension."""
    if spec.startswith(':'):
        return []
    stem = re.sub(r'\[!?\^?(.)[^\]]*\]', r'\1', spec)
    stem = stem.replace('**', 'canary').replace('*', 'Canary').replace('?', 'C').rstrip('/')
    paths = [stem, stem + ext, f'{stem}/Canary{ext}']
    return [posixpath.normpath(p) for p in paths if p.endswith(ext) and not p.startswith(('/', '..'))]


def plant(repo, pathspecs, extensions, count):
    """Write the fixture at the first path the pathspecs select. Return the path, or None when none is selected."""
    for ext in extensions:
        for spec in pathspecs:
            for path in host_paths(spec, ext):
                file = Path(repo, path)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(FIXTURES[ext](count), encoding='utf-8')
                if path in git(repo, 'ls-files', '--others', '--', *pathspecs).splitlines():
                    return path
                file.unlink()
                with contextlib.suppress(OSError):
                    os.removedirs(file.parent)
    return None


def run_gate(gate, repo, args, path):
    """Return an error message, or None when the gate failed with a CCN and a cognitive finding on the fixture."""
    with tempfile.NamedTemporaryFile('r', encoding='utf-8') as output:
        result = subprocess.run([sys.executable, str(gate), *args], cwd=repo, capture_output=True, text=True,
                                env={**os.environ, 'GITHUB_OUTPUT': output.name})
        findings = re.findall(r'^findings=(\d+)$', output.read(), re.MULTILINE)
    print(result.stdout + result.stderr, end='')
    metrics = {m for m in ('CCN', 'cognitive') if re.search(rf'^{re.escape(path)}:\d+: .* {m} ', result.stdout, re.MULTILINE)}
    count = int(findings[-1]) if findings else 0
    if result.returncode == 1 and count >= 2 and metrics == {'CCN', 'cognitive'}:
        return None
    return (f'the gate did not fail on the planted fixture {path} (exit {result.returncode}, findings: {count}, '
            f"metrics: {', '.join(sorted(metrics)) or 'none'}). It can no longer catch a function above the limits.")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--ccn-max', default='10')
    parser.add_argument('--cognitive-max', default='15')
    parser.add_argument('--pathspec', default='*.java', help='git pathspecs, one per line')
    parser.add_argument('--extensions', default='', help="Space-separated extensions, or '*'. Empty uses the gate's default")
    parser.add_argument('--gate', default=str(DEFAULT_GATE))
    args = parser.parse_args(argv)
    pathspecs = [line for line in args.pathspec.splitlines() if line] or ['*.java']
    exts = args.extensions.split()
    hosts = list(FIXTURES) if not exts or '*' in exts else [e for e in exts if e in FIXTURES]
    gate_args = ['--ccn-max', args.ccn_max, '--cognitive-max', args.cognitive_max]
    gate_args += [arg for spec in pathspecs for arg in ('--pathspec', spec)]
    if exts:
        gate_args += ['--extensions', *exts]
    count = max(int(args.ccn_max), int(args.cognitive_max)) + 1
    with tempfile.TemporaryDirectory() as repo:
        git(repo, 'init', '-q')
        git(repo, '-c', 'user.name=canary', '-c', 'user.email=canary@invalid', 'commit', '-q', '--allow-empty', '-m', 'root')
        root = git(repo, 'rev-parse', 'HEAD').strip()
        path = plant(repo, pathspecs, hosts, count)
        if path is None:
            print(f"::error::No fixture can be planted: no file with an extension in {', '.join(hosts) or 'none'} "
                  f"is selected by the pathspecs {pathspecs}. The canary supports {', '.join(FIXTURES)}.")
            return 1
        git(repo, 'add', '--', path)
        git(repo, '-c', 'user.name=canary', '-c', 'user.email=canary@invalid', 'commit', '-q', '-m', 'canary')
        for mode, extra in (('every function', []), ('changed functions', ['--base', root])):
            print(f'canary: {mode}, fixture {path}')
            error = run_gate(args.gate, repo, gate_args + extra, path)
            if error:
                print(f'::error::Canary ({mode}): {error}')
                return 1
    print('canary: the gate failed on the planted fixture in both modes, as it must.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
