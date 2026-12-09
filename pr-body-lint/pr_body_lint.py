"""Check that a pull request body carries the standard sections.

The standard policy reads the event snapshot and fetches changed files only if needed.
The show-me policy reads the live body and checks only the sketch and evidence.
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
REVIEW_HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$')
REVIEW_SECTIONS = ('change', 'summary', 'evidence')
REVIEW_IMAGE = re.compile(r'!\[|<img\b', re.IGNORECASE)
REVIEW_PLACEHOLDERS = {
    '**Before:** <screenshot, output or failing run>',
    '**After:** <the same change working; passing run or output>',
}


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


def review_sections(body):
    """Recognize subsections and keep headings inside fenced sketches as text."""
    found, current, level, fenced = {}, None, 0, False
    for line in body.splitlines():
        heading = None if fenced else REVIEW_HEADING.match(line)
        if heading and (current is None or len(heading[1]) <= level):
            level, name = len(heading[1]), heading[2].strip().lower()
            current = found.setdefault(name, []) if name in REVIEW_SECTIONS else None
        elif current is not None:
            current.append(line)
        fenced ^= line.strip().startswith(('```', '~~~'))
    return found


def review_sketch(lines):
    fenced = False
    for line in lines:
        if line.strip().startswith(('```', '~~~')):
            fenced = not fenced
        elif (fenced and line.strip()) or REVIEW_IMAGE.search(line):
            return True
    return False


def show_me_problems(body):
    found = review_sections(body)
    change = found.get('change', found.get('summary', []))
    lines = (line.strip().removeprefix('- ') for line in found.get('evidence', []))
    evidence = '\n'.join(line for line in lines if line not in REVIEW_PLACEHOLDERS
                         and not line.startswith('**Code quality:**'))
    problems = []
    if not review_sketch(change):
        problems.append('show-me-change-missing: Add a fenced sketch or image under Change.')
    if not all(re.search(rf'\b{word}\b', evidence, re.IGNORECASE) for word in ('before', 'after')):
        problems.append('show-me-evidence-missing: Add Before and After evidence under Evidence.')
    return problems


def api_json(url, token):
    headers = {'Accept': 'application/vnd.github+json', 'Authorization': f'Bearer {token}'}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        return json.load(response)


def api_changed_files(api_url, repo, number, token):
    """List the file paths of a pull request through the GitHub API, page by page."""
    paths, page = [], 1
    while True:
        url = f'{api_url}/repos/{repo}/pulls/{number}/files?per_page=100&page={page}'
        batch = api_json(url, token)
        paths += [item['filename'] for item in batch]
        if len(batch) < 100:
            return paths
        page += 1


def main():
    env = os.environ
    api = env.get('GITHUB_API_URL', 'https://api.github.com')
    if env.get('SHOW_ME_ONLY') == 'true':
        repo, number, token = (env[key] for key in ('GITHUB_REPOSITORY', 'PR_NUMBER', 'GH_TOKEN'))
        body = api_json(f'{api}/repos/{repo}/pulls/{int(number)}', token)['body']
        problems = show_me_problems(body or '')
        success = 'The current pull request body has a sketch and Before and After evidence.'
    else:
        extensions = extension_set(env.get('CODE_EXTENSIONS') or DEFAULT_CODE_EXTENSIONS)
        changed = lambda: api_changed_files(api, env['GITHUB_REPOSITORY'], env['PR_NUMBER'], env['GH_TOKEN'])
        problems = check(env.get('PR_BODY', ''), changed, extensions)
        success = 'The pull request body has every required section.'
    for problem in problems:
        print(f'- {problem}')
    if problems:
        print(f'The pull request body has {len(problems)} problem(s) to fix.')
        return 1
    print(success)
    return 0


if __name__ == '__main__':
    sys.exit(main())
