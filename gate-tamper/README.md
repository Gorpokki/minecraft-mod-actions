# gate-tamper

Fails a pull request that changes a quality gate until an owner, member or collaborator other than its author approves its head commit. Use it through the reusable workflow `.github/workflows/gate-tamper.yml`, called from a workflow that runs on `pull_request_target`.

The check reads the pull request's file list and per-file patches from the REST API (`GET /repos/{owner}/{repo}/pulls/{number}/files`). It never checks out or runs pull request code. A gate change is one of these:

- A changed, added, renamed or deleted file that matches `paths` (by its new or old name). An entry ending in `/` is a directory, an entry with `*` is a glob, any other entry is one file, all relative to the repository root. The default list is `.github/workflows/`, `.github/zizmor.yml`, `zizmor.yml`, `.qlty/` (Qlty config, plugin configs and PMD rules), `.vale.ini`, `.poutine.yml` and `.github/poutine.yml`.
- An added or removed line with a threshold key in a Gradle build file: `build.gradle`, `build.gradle.kts` or `gradle.properties` in any directory, or any file under the top-level `gradle/`. The PIT mutation floor and the JaCoCo coverage rules live there when `quality.yml` leaves them to the caller's build. The keys are `mutationThreshold`, `mutationScore`, `coverageThreshold`, `testStrengthThreshold`, `minimum`, `maximum` and `limit`, as whole words. Other edits, such as a dependency bump, are not gate changes.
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

## What the check does not see

The Gradle threshold check reads only changed lines that contain one of the keys, in `build.gradle`, `build.gradle.kts`, `gradle.properties` and files under the top-level `gradle/`. It does not see:

- a value defined elsewhere and referenced by name, such as `minimum = coverageMin` where the pull request changes only `val coverageMin = 0.5` or `jacoco.min=0.5`,
- a disabled task, such as `tasks.jacocoTestCoverageVerification { enabled = false }`,
- exclusions, such as JaCoCo `excludes` or `classDirectories` filters and PIT `excludedClasses`,
- convention plugins in `buildSrc/` or `build-logic/`, and scripts applied with `apply from:` outside `gradle/`.

A caller covers more through the existing inputs: add those files or directories to `paths`, so any change to them needs review, and add its own property names to `threshold-keys`.

The Vale styles directory, the `StylesPath` that `.vale.ini` names (for example `.github/styles/` or `.vale/`), is not a default path either. Its style rules and vocabulary accept lists (`<StylesPath>/config/vocabularies/*/accept.txt`) can silence Vale without a change to `.vale.ini`. Add your `StylesPath` directory to `paths`.

## Human-review signal

A gate change passes only with an `APPROVED` review on the head commit from a user account (`type: User`) that is not the pull request author and whose `author_association` is `OWNER`, `MEMBER` or `COLLABORATOR`. On a public repository any signed-in account can approve, so an approval from a `CONTRIBUTOR` or `NONE` account does not count. The review carries the commit it approved, so a new push needs a new approval. A later `CHANGES_REQUESTED` or a dismissal from that reviewer cancels it. Only the pull request author is excluded: a person who pushed a commit to the pull request, for example a maintainer who pushed a fix-up onto a Dependabot or contributor pull request, can approve their own gate change. Also turn on the branch ruleset option "Require approval of the most recent reviewable push", so the person who pushed last cannot be the approver. After the approval, re-run the failed job. A separate effort may change which signal is used.

## Caller wiring

Trigger the caller on `pull_request_target` with types `opened`, `synchronize` and `reopened`. Grant `contents: read` and `pull-requests: read`. The script fails on any other event.

For `pull_request_target`, GitHub runs the workflow file from the base branch, so an edit to the caller workflow in the pull request, for example one that empties `paths` or moves `actions-ref`, does not change the run on it. Under `pull_request` it would.

The job is named `Require human review for gate changes`. Its check run is `<caller job name> / Require human review for gate changes`, for example `tamper / Require human review for gate changes`. A passing check of that name is not proof on its own: a pull request can add a new workflow file with a job that reports the same name from the same GitHub Actions app. The repository's merge tool, outside this repository, must verify which workflow run produced the required check. A server-side ruleset "required workflow" can enforce it instead, but rulesets with required workflows exist only on GitHub Enterprise Cloud.

zizmor's `dangerous-triggers` audit reports every `pull_request_target` workflow, so the `quality.yml` workflow scan fails on the caller file. Ignore that audit for the caller file only, with the reason, in the caller's `.github/zizmor.yml`:

```yaml
rules:
  dangerous-triggers:
    ignore:
      # gate-tamper runs on pull_request_target so the base branch's workflow file runs. It reads the pull request
      # only through the API and never checks out or runs its code.
      - gate-tamper.yml
```

| Input | Default | Meaning |
|---|---|---|
| `paths` | empty | Gate files, directories (`dir/`) or globs, one per line. Empty uses the default list |
| `threshold-keys` | empty | Extra threshold keys for Gradle build files, one per line. They add to the default keys |
| `token` | `github.token` | Token that reads the files and reviews. It needs `pull-requests: read` |
