"""Exercise the production entry point with a real locked compiler and tracked files."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / 'node-policy/typecheck.py'


def run(root, projects, verdict, message):
    result = subprocess.run([sys.executable, SCRIPT], cwd=root, text=True, check=False,
                            env={**os.environ, 'TYPECHECK_PROJECTS': projects},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert bool(result.returncode) == bool(verdict) and message in result.stdout, result.stdout
    print(next(line for line in result.stdout.splitlines() if message in line))


with tempfile.TemporaryDirectory() as scratch:
    root = Path(scratch)
    subprocess.run(['git', 'init', '-q', root], check=True)
    run(root, '', 0, 'No tracked TypeScript source')
    (root / 'a.ts').write_text('export const value: number = 1;\n')
    (root / 'b.ts').write_text('export const other: string = 1;\n')
    (root / 'a.json').write_text('{"compilerOptions":{"strict":true},"files":["a.ts"]}')
    (root / 'b.json').write_text('{"compilerOptions":{"strict":true},"files":["b.ts"]}')
    subprocess.run(['git', '-C', root, 'add', '.'], check=True)
    run(root, '', 1, 'no projects were declared')
    run(root, 'a.json', 1, 'no tracked npm manifest and lockfile')
    for name in ('package.json', 'package-lock.json'):
        shutil.copyfile(HERE / 'fixtures/typecheck' / name, root / name)
    subprocess.run(['git', '-C', root, 'add', 'package.json', 'package-lock.json'], check=True)
    run(root, 'a.json', 1, 'Tracked TypeScript files outside the declared projects')
    run(root, 'a.json\nb.json', 1, 'error TS2322')
    (root / 'b.ts').write_text('export const other: string = "valid";\n')
    run(root, 'a.json\nb.json', 0, 'TypeScript checked 2 declared project(s).')
