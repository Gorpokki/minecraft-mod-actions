"""Compile every declared project and account for every tracked TypeScript file."""
import json
import os
from pathlib import Path
import subprocess
import sys

TS_SUFFIXES = {'.ts', '.tsx', '.mts', '.cts'}


def tracked_files():
    files = subprocess.check_output(['git', 'ls-files', '-z']).split(b'\0')
    return {Path(os.fsdecode(file)) for file in files if file}


def lock_root(project, tracked):
    for root in project.parents:
        manifests = (root / 'package.json', root / 'package-lock.json')
        if all(path in tracked and not path.is_symlink() for path in manifests):
            return root
    raise SystemExit(f'{project}: no tracked npm manifest and lockfile in its directory or ancestors.')


def install_compiler(root):
    lock = json.loads((root / 'package-lock.json').read_text())
    packages = lock.get('packages', {})
    compiler = packages.get('node_modules/typescript', {})
    manifest = packages.get('', {})
    declared = (manifest.get('dependencies', {}) | manifest.get('devDependencies', {}))
    if 'typescript' not in declared or not compiler.get('version') or not compiler.get('integrity'):
        raise SystemExit(f'{root}: declare TypeScript directly and lock its version and integrity with npm.')
    subprocess.run(['npm', 'ci', '--ignore-scripts', '--include=dev', '--no-audit', '--no-fund'],
                   cwd=root, check=True)
    return root / 'node_modules/typescript/bin/tsc'


def compile_project(compiler, project, build_info):
    print(f'Checking {project} with the locked TypeScript compiler.', flush=True)
    result = subprocess.run(['node', compiler, '--project', project, '--noEmit', '--noCheck', 'false',
                             '--pretty', 'false', '--incremental', '--tsBuildInfoFile', build_info,
                             '--listFiles'], stdout=subprocess.PIPE, text=True)
    if result.returncode:
        print(result.stdout, end='', file=sys.stderr)
        raise SystemExit(result.returncode)
    return {Path(file) for file in result.stdout.splitlines()}


def check_projects(projects, tracked, temp, uncovered):
    compilers = {}
    for index, project in enumerate(projects):
        if project not in tracked or project.is_symlink():
            raise SystemExit(f'{project}: project must be a tracked file in the repository.')
        root = lock_root(project, tracked)
        if root not in compilers:
            compilers[root] = install_compiler(root)
        uncovered -= compile_project(compilers[root], project, temp / f'{index}.tsbuildinfo')


def main(projects_input, temp):
    tracked = tracked_files()
    uncovered = {path.resolve() for path in tracked if path.suffix in TS_SUFFIXES}
    projects = dict.fromkeys(Path(line.strip()) for line in projects_input.splitlines() if line.strip())
    if not projects:
        if uncovered:
            raise SystemExit('Tracked TypeScript files exist but no projects were declared.')
        print('No tracked TypeScript source and no declared projects; skipping the compiler.')
        return

    check_projects(projects, tracked, temp, uncovered)

    if uncovered:
        files = '\n'.join(str(path) for path in sorted(uncovered))
        raise SystemExit(f'Tracked TypeScript files outside the declared projects:\n{files}')
    print(f'TypeScript checked {len(projects)} declared project(s).')


if __name__ == '__main__':
    main(os.environ['TYPECHECK_PROJECTS'], Path(os.environ['TMPDIR']))
