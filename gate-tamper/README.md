# gate-tamper

Fails a pull request that changes a quality gate until a person other than its author approves the pull request's head commit. Use it through the reusable workflow `.github/workflows/gate-tamper.yml`.

A gate change is one of these:

- A changed, added, renamed or deleted file that matches `paths`. The default list is `.github/workflows/`, `.github/zizmor.yml`, `zizmor.yml`, `.qlty/` (Qlty config, plugin configs and PMD rules), `.vale.ini`, `.poutine.yml` and `.github/poutine.yml`.
- An added line, in any file, with an inline suppression marker:

| Tool | Markers |
|---|---|
| lizard | `#lizard forgive` (also `forgive global` and `forgives(...)`), `GENERATED CODE` |
| Qlty | `qlty-ignore` |
| PMD | `NOPMD`, `@SuppressWarnings` with `"PMD"`, `"PMD.<rule>"`, `"all"`, `"unused"`, `"serial"` or `"fallthrough"` |
| zizmor | `zizmor: ignore` |
| Vale | `<!-- vale ...` comments, such as `<!-- vale off -->` |
| JaCoCo | an annotation whose name contains `Generated` |
| PIT | `@DoNotMutate`, `@CoverageIgnore` (and `Generated`, as above) |

poutine has no inline marker. Its skips live in `.poutine.yml`, which the default `paths` cover.

The human-review signal is an `APPROVED` review on the head commit from a user account (`type: User`) that is not the author. A later `CHANGES_REQUESTED` or a dismissal from that reviewer cancels it, and a new push needs a new approval. A label is not used, because any token, a bot's too, can add one. The check reads reviews from the REST API, so the token needs `pull-requests: read`.

After the approval, re-run the failed job. Make the job a required status check: a pull request runs its own copy of the caller workflow, so without that it could delete the caller job.

| Input | Default | Meaning |
|---|---|---|
| `paths` | empty | git pathspecs of gate files, one per line. Empty uses the default list |
| `token` | `github.token` | Token that reads the reviews |
