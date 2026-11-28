#!/usr/bin/env python3
"""Fail a pull request that changes a quality gate until a person other than its author approves it.

A gate change is a changed file that matches one of the --path pathspecs (workflows, thresholds, baselines and
tool configs), or an added line that carries a suppression marker from MARKERS. When the pull request has a gate
change, it passes only with an APPROVED review on its head commit from a user account that is not the author.

The pull request comes from the event payload at GITHUB_EVENT_PATH. Reviews come from the REST API with the token
in GITHUB_TOKEN, which needs pull-requests: read.

Usage: gate_tamper.py [--path PATHSPEC ...]    (default: DEFAULT_PATHS)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request

# Workflows, tool configs, thresholds and baselines of the quality workflow, as git pathspecs.
DEFAULT_PATHS = (
    '.github/workflows/',
    '.github/zizmor.yml',
    'zizmor.yml',
    '.qlty/',
    '.vale.ini',
    '.poutine.yml',
    '.github/poutine.yml',
)

# Inline suppression markers of the tools the quality workflow runs, with the tool that honours each one.
# poutine has no inline marker; its skips live in .poutine.yml, which DEFAULT_PATHS covers.
MARKERS = (
    ('lizard', re.compile(r'#lizard forgive|GENERATED CODE')),
    ('Qlty', re.compile(r'qlty-ignore')),
    ('PMD', re.compile(r'NOPMD|@SuppressWarnings\b.*"(?:PMD[\w.]*|all|unused|serial|fallthrough)"')),
    ('zizmor', re.compile(r'zizmor: ignore')),
    ('Vale', re.compile(r'<!--\s*vale\s')),
    ('JaCoCo', re.compile(r'@[\w.]*Generated')),
    ('PIT', re.compile(r'@[\w.]*(?:DoNotMutate|CoverageIgnore)\b')),
)


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout


def changed_paths(base, pathspecs):
    """Files the pull request adds, modifies, renames or deletes that match the pathspecs."""
    return git('diff', '--name-only', '--no-renames', base, 'HEAD', '--', *pathspecs).splitlines()


def added_markers(base):
    """(path, tool, line) for each line the pull request adds that carries a suppression marker."""
    found, path = [], ''
    for line in git('diff', '--unified=0', '--no-color', '--no-ext-diff', base, 'HEAD').splitlines():
        if line.startswith('+++ '):
            path = line[6:] if line.startswith('+++ b/') else ''
        elif line.startswith('+') and path:
            found += [(path, tool, line[1:].strip()) for tool, marker in MARKERS if marker.search(line)]
    return found


def fetch_reviews(api, repository, number, token):
    """Every review of the pull request, following pages of 100."""
    reviews, page = [], 1
    while True:
        request = urllib.request.Request(
            f'{api}/repos/{repository}/pulls/{number}/reviews?per_page=100&page={page}',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'})
        with urllib.request.urlopen(request, timeout=30) as response:
            batch = json.load(response)
        reviews += batch
        if len(batch) < 100:
            return reviews
        page += 1


def approver(reviews, author, head_sha):
    """Login of a user, not the author, whose latest review approves the head commit. Empty when there is none."""
    latest = {}
    for review in reviews:
        user = review.get('user') or {}
        if user.get('type') == 'User' and user.get('login') != author and review.get('state') != 'COMMENTED':
            latest[user['login']] = review
    return next((login for login, review in latest.items()
                 if review.get('state') == 'APPROVED' and review.get('commit_id') == head_sha), '')


def gate_changes(base, pathspecs):
    """Lines that describe each gate change in the pull request."""
    return ([f'{path}: changed gate file' for path in changed_paths(base, pathspecs)]
            + [f'{path}: added {tool} suppression marker: {line}' for path, tool, line in added_markers(base)])


def main(argv, fetch=fetch_reviews):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--path', action='append', default=[], help='git pathspec of a gate file; repeatable')
    args = parser.parse_args(argv)
    with open(os.environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
        pull = json.load(f)['pull_request']
    base = git('merge-base', f"origin/{pull['base']['ref']}", 'HEAD').strip()
    changes = gate_changes(base, args.path or DEFAULT_PATHS)
    if not changes:
        print('gate tamper check: pass, no gate change')
        return 0
    print('\n'.join(changes))
    reviews = fetch(os.environ.get('GITHUB_API_URL', 'https://api.github.com'), os.environ['GITHUB_REPOSITORY'],
                    pull['number'], os.environ['GITHUB_TOKEN'])
    who = approver(reviews, pull['user']['login'], pull['head']['sha'])
    if who:
        print(f'gate tamper check: pass, {who} approved the head commit')
        return 0
    print('gate tamper check: this pull request changes a quality gate. It needs an approving review on its head '
          'commit from a person other than its author. After that review, re-run this job.')
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
