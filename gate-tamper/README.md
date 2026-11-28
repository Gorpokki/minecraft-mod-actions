# gate-tamper

Fails a pull request that changes a quality gate until a person other than its author signs off on it. Use it through the reusable workflow `.github/workflows/gate-tamper.yml`, called from a workflow that runs on `pull_request_target`.

The check reads the pull request's file list and per-file patches from the REST API (`GET /repos/{owner}/{repo}/pulls/{number}/files`). It never checks out or runs pull request code. A gate change is one of these:

- A changed, added, renamed or deleted file that matches `paths` (by its new or old name). An entry ending in `/` is a directory, an entry with `*` is a glob, any other entry is one file, all relative to the repository root. The default list is `.github/workflows/`, `.github/zizmor.yml`, `zizmor.yml`, `.qlty/` (Qlty config, plugin configs and PMD rules), `.vale.ini`, `.poutine.yml` and `.github/poutine.yml`.
- An added or removed line with a threshold key in a Gradle build file: `build.gradle`, `build.gradle.kts` or `gradle.properties` in any directory, or any file under `gradle/`. The PIT mutation floor and the JaCoCo coverage rules live there when `quality.yml` leaves them to the caller's build. The keys are `mutationThreshold`, `mutationScore`, `coverageThreshold`, `testStrengthThreshold`, `minimum`, `maximum` and `limit`, as whole words. The `threshold-keys` input adds keys to this list. Other edits, such as a dependency bump, are not gate changes.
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

- A file whose patch the API leaves out or cuts short (it does so for large diffs), when the file has added lines, or removed lines in a Gradle build file. The check cannot read it, so it needs review. The same goes for a file list the API cuts short.

poutine has no inline marker. Its skips live in `.poutine.yml`, which the default `paths` cover.

## Human-review signal

The `review-signal` input selects what lets a gate change pass. A separate effort may change which signal is used.

- `approval` (default): an `APPROVED` review on the head commit from a user account (`type: User`) that is not the author and whose `author_association` is `OWNER`, `MEMBER` or `COLLABORATOR`. On a public repository any signed-in account can approve, so an approval from a `CONTRIBUTOR` or `NONE` account does not count. A later `CHANGES_REQUESTED` or a dismissal from that reviewer cancels it, and a new push needs a new approval. After the approval, re-run the failed job.
- `label`: the `label` label (default `gate-change-reviewed`) is on the pull request, and the last account that added it is a user account, not a bot, and not the author. The check reads this from the issue events API. The label stays on after a new push; remove it to ask for a new review.

## Caller wiring

Trigger the caller on `pull_request_target` with types `opened`, `synchronize` and `reopened`, plus `labeled` and `unlabeled` for the `label` signal. Grant `contents: read` and `pull-requests: read`. The script fails on any other event.

For `pull_request_target`, GitHub runs the workflow file from the base branch. A pull request that edits the caller workflow, for example to replace the job with a same-named job that runs `true`, to empty `paths` or to move `actions-ref`, does not change the check that runs on it. Under `pull_request` it would.

The job is named `Require human review for gate changes`. Its check run is `<caller job name> / Require human review for gate changes`, for example `tamper / Require human review for gate changes`. Make that exact string a required status check.

| Input | Default | Meaning |
|---|---|---|
| `paths` | empty | Gate files, directories (`dir/`) or globs, one per line. Empty uses the default list |
| `threshold-keys` | empty | Extra threshold keys for Gradle build files, one per line. They add to the default keys |
| `review-signal` | `approval` | `approval` or `label` |
| `label` | `gate-change-reviewed` | Label for the `label` signal |
| `token` | `github.token` | Token that reads the files, reviews and label events. It needs `pull-requests: read` |
