"""Check that a pull request body carries the standard sections.

Reads the body from PR_BODY. Reads the changed file list from the GitHub API only when the
code-quality rule needs it. Prints every problem found and exits 1 when there is one.
"""
import json
import os
import re
import sys
import urllib.request

DEFAULT_CODE_EXTENSIONS = 'java kt kts gradle groovy py sh bash js mjs ts tsx jsx rs c cc cpp h hpp ps1 yml yaml'
REQUIRED = ('Context', 'Change (or Executive summary)', 'Evidence', 'Merge Danger', 'Not covered')
CHANGE_NAMES = ('change', 'executive summary')
HEADING = re.compile(r'^ {0,3}##[ \t]+(.+?)[ \t]*$')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
FENCE_END = re.compile(r'^ {0,3}(`{3,}|~{3,})[ \t]*$')
IMAGE = re.compile(r'!\[[^\]]*\]\([^)\s]+|<img\s', re.IGNORECASE)
CODE_QUALITY = re.compile(r'^\s*(?:[-*+]\s+)?(?:\*\*|__)?Code quality(?:\*\*|__)?:(.*)$', re.IGNORECASE)


def scan(body):
    """Yield (line, in_fence). Fence delimiter lines count as inside the fence."""
    fence = None
    for line in body.splitlines():
        match = FENCE.match(line)
        if fence is None and match:
            fence = match.group(1)
            yield line, True
        elif fence is not None:
            yield line, True
            end = FENCE_END.match(line)
            if end and end.group(1)[0] == fence[0] and len(end.group(1)) >= len(fence):
                fence = None
        else:
            yield line, False


def sections(body):
    """Map a lower-case level-2 heading to a list of its (line, in_fence) pairs, one list per occurrence."""
    found = {}
    current = None
    for line, in_fence in scan(body):
        heading = None if in_fence else HEADING.match(line)
        if heading:
            current = []
            found.setdefault(heading.group(1).strip().lower(), []).append(current)
        elif current is not None:
            current.append((line, in_fence))
    return found


def heading_problems(found):
    problems = []
    for label in REQUIRED:
        names = CHANGE_NAMES if label.startswith('Change') else (label.lower(),)
        count = sum(len(found.get(n, [])) for n in names)
        if count == 0:
            problems.append(f'Missing the "## {label}" heading.')
        elif count > 1:
            problems.append(f'The "## {label}" heading appears {count} times. It must appear once.')
    return problems


def first_section(found, names):
    for name in names:
        if found.get(name):
            return found[name][0]
    return None


def has_sketch(section):
    return any(in_fence or IMAGE.search(line) for line, in_fence in section)


def sketch_problems(found):
    section = first_section(found, CHANGE_NAMES)
    if section is not None and not has_sketch(section):
        return ['The Change section has no show-me sketch. Add a fenced code block (diff-sketch, call tree, ASCII diagram or Mermaid) or an image.']
    return []


def evidence_problems(found):
    section = first_section(found, ('evidence',))
    if section is None:
        return []
    text = '\n'.join(line for line, _ in section)
    return [f'The Evidence section does not mention "{word}".' for word in ('before', 'after')
            if not re.search(rf'\b{word}\b', text, re.IGNORECASE)]


def has_code_quality_line(body):
    for line, in_fence in scan(body):
        match = None if in_fence else CODE_QUALITY.match(line)
        if match and re.search(r'\d', match.group(1)):
            return True
    return False


def extension_set(raw):
    return {item.lower().lstrip('.') for item in re.split(r'[\s,]+', raw) if item.strip('.')}


def is_code_file(path, extensions):
    name = path.rsplit('/', 1)[-1]
    return '.' in name and name.rsplit('.', 1)[-1].lower() in extensions


def code_quality_problems(body, changed_files, extensions):
    if has_code_quality_line(body):
        return []
    code_files = [path for path in changed_files() if is_code_file(path, extensions)]
    if not code_files:
        return []
    return [(f'The pull request changes {len(code_files)} code file(s), for example {code_files[0]}, '
             'but the body has no "Code quality:" line with numbers.')]


def check(body, changed_files, extensions):
    found = sections(body)
    return (heading_problems(found) + sketch_problems(found) + evidence_problems(found)
            + code_quality_problems(body, changed_files, extensions))


def api_changed_files(api_url, repo, number, token):
    """List the file paths of a pull request through the GitHub API, page by page."""
    paths, page = [], 1
    while True:
        url = f'{api_url}/repos/{repo}/pulls/{number}/files?per_page=100&page={page}'
        headers = {'Accept': 'application/vnd.github+json', 'Authorization': f'Bearer {token}'}
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
            batch = json.load(response)
        paths += [item['filename'] for item in batch]
        if len(batch) < 100:
            return paths
        page += 1


def main():
    env = os.environ
    extensions = extension_set(env.get('CODE_EXTENSIONS') or DEFAULT_CODE_EXTENSIONS)
    changed = lambda: api_changed_files(env.get('GITHUB_API_URL', 'https://api.github.com'),
                                        env['GITHUB_REPOSITORY'], env['PR_NUMBER'], env['GH_TOKEN'])
    problems = check(env.get('PR_BODY', ''), changed, extensions)
    for problem in problems:
        print(f'- {problem}')
    if problems:
        print(f'The pull request body has {len(problems)} problem(s) to fix.')
        return 1
    print('The pull request body has every required section.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
