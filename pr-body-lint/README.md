# pr-body-lint

Fails when a pull request body misses a standard section. Most callers use the reusable workflow [`pr-body-lint.yml`](../.github/workflows/pr-body-lint.yml), which runs the same script. This composite action is for a caller that wants the script in its own job.

The rules:

1. The level-2 headings `## Context`, `## Change`, `## Evidence`, `## Merge Danger` and `## Not covered` each appear once. A research pull request may use `## Executive summary` in place of `## Change`. Matching ignores case and trailing spaces. A heading inside a fenced code block does not count.
2. The Change section (or Executive summary) holds a show-me sketch: a fenced code block, a Mermaid block or an image.
3. The Evidence section contains the words "before" and "after".
4. When the pull request changes a code file, a line starts with `Code quality:` (optionally in bold or as a list item) and holds at least one digit.

Every problem is printed, then the step exits 1. The changed file list comes from the GitHub API for the pull request number, so the token needs `pull-requests: read`. It is fetched only when the body has no valid `Code quality:` line.

| Input | Default | Meaning |
|---|---|---|
| `body` | required | The pull request body. Passed through the environment, never into a shell script |
| `pr-number` | required | Pull request number |
| `repository` | `github.repository` | `owner/name` |
| `github-token` | `github.token` | Needs `pull-requests: read` |
| `code-extensions` | empty | Extensions that count as code, separated by spaces or commas. Empty means `java kt kts gradle groovy py sh js ts rs c cpp h`. `json` is not code |

```yaml
- uses: Gorpokki/minecraft-mod-actions/pr-body-lint@<40-char-sha> # vX.Y.Z
  with:
    body: ${{ github.event.pull_request.body }}
    pr-number: ${{ github.event.pull_request.number }}
```

Run the tests with `python3 -m unittest discover -s pr-body-lint`.
