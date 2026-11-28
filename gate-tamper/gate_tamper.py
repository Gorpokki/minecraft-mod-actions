#!/usr/bin/env python3
"""Fail a pull request that changes a quality gate until a person other than its author signs off on it.

The check reads the pull request's files and patches from the REST API. It never checks out or runs pull request
code. A gate change is one of these:
- a changed file that matches a --path entry (workflows, tool configs, thresholds and baselines),
- an added or removed line with a threshold key (THRESHOLD_KEYS and --threshold-key) in a Gradle build file,
- an added line that carries a suppression marker from MARKERS,
- a file whose patch the API leaves out or cuts short, or a file list the API cuts short, since neither can be read.

With a gate change, the pull request passes only with the human-review signal that --review-signal selects:
- approval: an APPROVED review on its head commit from a user account that is not the author and is an OWNER,
  MEMBER or COLLABORATOR of the repository.
- label: the --label label on the pull request, last added by a user account that is not the author.

The pull request comes from the pull_request_target event payload at GITHUB_EVENT_PATH. The token in GITHUB_TOKEN
needs pull-requests: read.

Usage: gate_tamper.py [--path PATH ...] [--threshold-key KEY ...] [--review-signal approval|label] [--label NAME]
"""
import argparse
import fnmatch
import json
import os
import posixpath
import re
import sys
import urllib.request

# Workflows, tool configs, thresholds and baselines of the quality workflow: a directory (trailing /), a file, or a
# glob, relative to the repository root.
DEFAULT_PATHS = (
    '.github/workflows/',
    '.github/zizmor.yml',
    'zizmor.yml',
    '.qlty/',
    '.vale.ini',
    '.poutine.yml',
    '.github/poutine.yml',
)

# Gradle build files, where the caller keeps its PIT mutation floor and JaCoCo coverage rules.
GRADLE_FILES = ('build.gradle', 'build.gradle.kts', 'gradle.properties')

# Keys of the PIT and JaCoCo thresholds in a Gradle build.
THRESHOLD_KEYS = ('mutationThreshold', 'mutationScore', 'coverageThreshold', 'testStrengthThreshold',
                  'minimum', 'maximum', 'limit')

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

# Author associations of a reviewer whose approval counts.
TRUSTED = ('OWNER', 'MEMBER', 'COLLABORATOR')


def fetch_pages(api, token, path):
    """Every item of a REST list endpoint, following pages of 100."""
    items, page = [], 1
    while True:
        request = urllib.request.Request(
            f'{api}{path}?per_page=100&page={page}',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'})
        with urllib.request.urlopen(request, timeout=30) as response:
            batch = json.load(response)
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def matches(path, spec):
    return path == spec or path.startswith(spec.rstrip('/') + '/') or fnmatch.fnmatchcase(path, spec)


def is_gradle_build(path):
    return posixpath.basename(path) in GRADLE_FILES or path.startswith('gradle/')


def file_changes(file, paths, threshold):
    """Lines that describe each gate change in one entry of the pull request's file list."""
    path = file['filename']
    names = [path] + ([file['previous_filename']] if file.get('previous_filename') else [])
    if any(matches(name, spec) for name in names for spec in paths):
        return [f'{path}: changed gate file']
    lines = (file.get('patch') or '').split('\n')
    added = [line[1:] for line in lines if line.startswith('+')]
    removed = [line[1:] for line in lines if line.startswith('-')]
    gradle = any(is_gradle_build(name) for name in names)
    if len(added) < file.get('additions', 1) or (gradle and len(removed) < file.get('deletions', 1)):
        return [f'{path}: the API left out all or part of its patch, so it needs review']
    found = [f'{path}: changed threshold line: {line.strip()}'
             for line in (added + removed if gradle else []) if threshold.search(line)]
    return found + [f'{path}: added {tool} suppression marker: {line.strip()}'
                    for line in added for tool, marker in MARKERS if marker.search(line)]


def gate_changes(files, changed_files, paths, threshold):
    """Lines that describe each gate change in the pull request."""
    found = [line for file in files for line in file_changes(file, paths, threshold)]
    if len(files) < changed_files:
        found.append(f'the API listed {len(files)} of {changed_files} changed files, so the rest need review')
    return found


def approver(reviews, author, head_sha):
    """Login of a trusted user, not the author, whose latest review approves the head commit. Empty when none."""
    latest = {}
    for review in reviews:
        user = review.get('user') or {}
        if user.get('type') == 'User' and user.get('login') != author and review.get('state') != 'COMMENTED':
            latest[user['login']] = review
    return next((login for login, review in latest.items()
                 if review.get('state') == 'APPROVED' and review.get('commit_id') == head_sha
                 and review.get('author_association') in TRUSTED), '')


def labeler(events, author, label):
    """Login of the user, not the author, who last added the label while it is still on. Empty when none."""
    who = ''
    for event in events:
        if (event.get('label') or {}).get('name') != label:
            continue
        actor = event.get('actor') or {}
        added = event.get('event') == 'labeled' and actor.get('type') == 'User' and actor.get('login') != author
        who = actor['login'] if added else ''
    return who


def main(argv, fetch=fetch_pages):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--path', action='append', default=[], help='gate file, directory or glob; repeatable')
    parser.add_argument('--threshold-key', action='append', default=[],
                        help='extra threshold key for Gradle build files; repeatable')
    parser.add_argument('--review-signal', choices=('approval', 'label'), default='approval')
    parser.add_argument('--label', default='gate-change-reviewed', help='label for --review-signal label')
    args = parser.parse_args(argv)
    if os.environ.get('GITHUB_EVENT_NAME') != 'pull_request_target':
        print('gate tamper check: run this from a workflow triggered by pull_request_target. Under any other '
              "event the pull request's own copy of the workflow runs, and it can change the check.")
        return 1
    with open(os.environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
        pull = json.load(f)['pull_request']
    api, token = os.environ.get('GITHUB_API_URL', 'https://api.github.com'), os.environ['GITHUB_TOKEN']
    repo, number = os.environ['GITHUB_REPOSITORY'], pull['number']
    keys = THRESHOLD_KEYS + tuple(args.threshold_key)
    threshold = re.compile(r'\b(?:' + '|'.join(map(re.escape, keys)) + r')\b')
    files = fetch(api, token, f'/repos/{repo}/pulls/{number}/files')
    changes = gate_changes(files, pull.get('changed_files', 0), args.path or DEFAULT_PATHS, threshold)
    if not changes:
        print('gate tamper check: pass, no gate change')
        return 0
    print('\n'.join(changes))
    author = pull['user']['login']
    if args.review_signal == 'approval':
        who = approver(fetch(api, token, f'/repos/{repo}/pulls/{number}/reviews'), author, pull['head']['sha'])
        passed, needed = (f'{who} approved the head commit',
                          'an approving review on its head commit from a repository owner, member or collaborator '
                          'other than its author. After that review, re-run this job')
    else:
        who = labeler(fetch(api, token, f'/repos/{repo}/issues/{number}/events'), author, args.label)
        passed, needed = (f'{who} added the {args.label} label',
                          f'the {args.label} label, added by a person other than its author')
    if who:
        print(f'gate tamper check: pass, {passed}')
        return 0
    print(f'gate tamper check: this pull request changes a quality gate. It needs {needed}.')
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
