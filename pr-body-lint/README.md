# pr-body-lint

Fails when a pull request body misses a standard section. The reusable workflow [`pr-body-lint.yml`](../.github/workflows/pr-body-lint.yml) runs the script in this directory.

The rules:

1. The level-2 headings `## Context`, `## Change`, `## Evidence`, `## Merge Danger` and `## Not covered` each appear once. A research pull request may use `## Executive summary` in place of `## Change`. Matching ignores case and trailing spaces. A heading inside a fenced code block does not count.
2. The Change section (or Executive summary) holds a show-me sketch: a fenced code block, a Mermaid block or an image.
3. The Evidence section contains the words "before" and "after".
4. When the pull request changes a code file, a line starts with `Code quality:` (optionally in bold or as a list item) and holds at least one digit.

Every problem is printed, then the step exits 1. The changed file list comes from the GitHub API for the pull request number, so the token needs `pull-requests: read`. It is fetched only when the body has no valid `Code quality:` line.

The workflow input `code-extensions` sets the extensions that count as code, separated by spaces or commas. Empty means `java kt kts gradle groovy py sh bash js mjs ts tsx jsx rs c cc cpp h hpp ps1 yml yaml`. `json` is not code.

## Call the workflow

Use the normal `pull_request` event. Trigger on `opened`, `edited`, `synchronize` and `reopened`, so the check reports for body edits and for each new commit. Grant `pull-requests: read`. Pin `uses:` and `actions-ref` to the same commit.

```yaml
on:
  pull_request:
    types: [opened, edited, synchronize, reopened]
permissions:
  pull-requests: read
jobs:
  pr-body:
    uses: Gorpokki/minecraft-mod-actions/.github/workflows/pr-body-lint.yml@<40-char-sha> # vX.Y.Z
    with:
      actions-ref: <the same 40-char-sha>
```

Run the tests with `python3 -m unittest discover -s pr-body-lint`.
