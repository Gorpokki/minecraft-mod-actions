# minecraft-mod-actions

Reusable GitHub Actions and workflows for Minecraft mod CI: Java quality checks, headless server boot, coverage and complexity gates.

Licensed under the MIT License (see `LICENSE`). The tools these actions download have their own licenses, listed [below](#third-party-tools-and-licenses). **Qlty CLI is Business Source License 1.1, not open source until 2028-12-10.**

## What is in here

| Piece | Type | What it does |
|---|---|---|
| [`.github/workflows/quality.yml`](.github/workflows/quality.yml) | Reusable workflow | Qlty lint and smells (with PMD rules), complexity ratchet, poutine, zizmor, tests with coverage, PIT mutation score, Vale prose |
| [`.github/workflows/pr-body-lint.yml`](.github/workflows/pr-body-lint.yml) | Reusable workflow | Fails a pull request whose body lacks the standard headings, the Change sketch, before and after evidence, or a `Code quality:` line with numbers when code changed. Check run name: `<caller job name> / Check PR body`, for example `pr-body / Check PR body` |
| [`server-boot`](server-boot) | Composite action | Boots a headless server from a built jar, waits for the ready line, stops it, checks the log, and always kills leftover processes |
| [`complexity-ratchet`](complexity-ratchet) | Composite action | Fails functions above a CCN or cognitive limit, for the whole repository or only for new or worsened functions |
| [`complexity-canary`](complexity-canary) | Composite action | Passes only when the complexity ratchet fails on a planted fixture above its limits, proving the gate can still fail |
| [`sarif-changed-lines`](sarif-changed-lines) | Composite action | Gates a SARIF report on the lines a pull request changed |
| [`.github/workflows/ip-pin-gate.yml`](.github/workflows/ip-pin-gate.yml), [`ip-pin-gate`](ip-pin-gate) | Reusable workflow, composite action | Fails a pull request that adds a single-host IP address pin on a changed line. Check run name: `<caller job name> / Check for single-host IP pins` |
| [`diff-coverage`](diff-coverage) | Composite action | Fails when changed lines are covered below a floor; runs diff-cover with pipx, else a venv, else pip --user |
| [`.github/workflows/gate-tamper.yml`](.github/workflows/gate-tamper.yml), [`gate-tamper`](gate-tamper) | Reusable workflow, composite action | Fails a pull request that changes a quality gate or adds a suppression marker, until a person other than the author approves it |
| [`.github/workflows/pick-runner.yml`](.github/workflows/pick-runner.yml), [`pick-runner`](pick-runner) | Reusable workflow, composite action | Picks a GitHub-hosted runner, or your fallback runner when GitHub last refused a hosted job or the evidence cannot be read. Reads recent completed runs and the earlier attempts of the current run, so a re-run of a refused run falls back too. Runner labels are inputs only. Outputs `runner` (feed it to `fromJSON`) and `label`. Check run name: `<caller job name> / Pick the runner`, for example `pick / Pick the runner` |
| [`.github/workflows/recover-runner.yml`](.github/workflows/recover-runner.yml), [`pick-runner/recover.py`](pick-runner/recover.py) | Reusable workflow | The recover mode of the runner picker, a separate file because a called workflow cannot ask for more permissions than the caller grants. Call it from a `workflow_run` job. When a finished run failed and GitHub refused one of its jobs for billing, it re-runs the run once, never more. A failure that ran steps stays failed. It reads only the first 100 jobs of the run and does not paginate. The caller grants `actions: write` and `checks: read`; pick callers keep `actions: read` only. The job runs on the `fallback-runner` input |

Call the quality workflow on `pull_request`, and also on `push` and `workflow_dispatch` if you want. See [Run on push and manual dispatch](#run-on-push-and-manual-dispatch).

## Use the quality workflow

```yaml
name: Quality
on:
  pull_request:
    branches: [main]
permissions:
  contents: read
jobs:
  quality:
    uses: Gorpokki/minecraft-mod-actions/.github/workflows/quality.yml@<40-char-sha> # vX.Y.Z
    with:
      actions-ref: <the same 40-char-sha>
      java-version: '21'
      gradle-test-tasks: build jacocoTestReport
      src-roots: src/main/java
      coverage-min: '80'
      mutation-min: '60'
```

`actions-ref` must be the same commit as the pin on `uses:`. The workflow checks out its composite actions at that commit.

Your repository supplies the configs the jobs read: `.qlty/qlty.toml` and `.qlty/configs/` (including the PMD rule set), `.vale.ini`, and the Gradle tasks you name in the inputs. Each input has a description under `on.workflow_call.inputs` in [`quality.yml`](.github/workflows/quality.yml).

Set `changed-lines-only: true` to gate only changed lines, for example on a pull request that merges upstream code. Vale prose checks every Markdown file in both modes.

In that mode zizmor (`workflows` job) and poutine (`code` job) still scan every workflow file, write SARIF, and pass it to [`sarif-changed-lines`](sarif-changed-lines) with the pull request's base branch. A finding fails the job when its lines overlap a line the pull request changed. A finding on an unchanged line is not reported, so findings in a workflow file the pull request does not touch never fail it. poutine reports a finding that has no line on line 1 of its file, so that finding fails only when line 1 changes. With the default `false`, both scans fail on any finding in the repository, as before.

Qlty reports `qlty:file-complexity` on the whole of each changed file, so in that mode any edit to a file over the threshold would fail it. The `code` job therefore also measures the merge base with the same Qlty binary and the same `.qlty` config, and fails such a file only when its count is new or higher than on the base. A missing or invalid count on either side fails too.

### Scan whole workflow files on changed lines

Set `workflow-scan-scope: whole` to keep the workflow-file scans strict when `changed-lines-only` is `true`. zizmor, poutine and the Qlty actionlint plugin then scan every workflow file and fail on any finding, also on a line the pull request does not change. The other Qlty lint checks, the Qlty smells and the complexity ratchet still gate only changed lines.

```yaml
    with:
      actions-ref: <the same 40-char-sha>
      changed-lines-only: true
      workflow-scan-scope: whole
```

- The empty default, and `changed`, follow `changed-lines-only`, as before. With `changed-lines-only: false` every value scans whole files.
- With `whole`, the `code` job runs `qlty check --all --filter actionlint`, so your `.qlty/qlty.toml` must enable the actionlint plugin. If it does not, Qlty fails with `Plugin not found: actionlint`.
- Any other value fails the `code` and `workflows` jobs. No value turns a scan off.

### Run on push and manual dispatch

The workflow also runs on `push` and `workflow_dispatch`. With `changed-lines-only: false`, every check scans the whole repository on every event. With `changed-lines-only: true`, the "Find the diff base" step in the `code`, `workflows` and `java` jobs picks what the changed lines are compared with:

| Event | Diff base |
| --- | --- |
| `pull_request` | The pull request's base branch, as before |
| `push` | The commit before the push (`github.event.before`) when HEAD descends from it, else the parent of HEAD, for example after a force push or on a new branch |
| `workflow_dispatch` and other events | The previous commit of the default branch, or the parent of HEAD when the event does not name the default branch |

The step prints the base it picked. The complexity ratchet's sentinel stays on pull requests only, because it reads the pull request's base branch.

```yaml
name: Quality
on:
  pull_request:
    branches: [main]
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  quality:
    uses: Gorpokki/minecraft-mod-actions/.github/workflows/quality.yml@<40-char-sha> # vX.Y.Z
    with:
      actions-ref: <the same 40-char-sha>
      changed-lines-only: true
```

### Pull requests that sync upstream code

Set `sync-paths` to the directories that hold code copied from upstream, one git pathspec per line:

```yaml
    with:
      actions-ref: <the same 40-char-sha>
      sync-paths: |
        upstream/
```

- The workflow reads the pull request diff itself. Only the complexity ratchet skips a file, and only when the pull request changes that file and the file is under a sync path. Unchanged files and every other changed file are still measured.
- Qlty, poutine, zizmor, the java job, the prose job and the canary still check every file. No input turns a gate off.
- The code job's summary lists each skipped file and the count, or says `no files skipped`.
- Sentinel rule: skipped files count neither as measured files nor as changed source files. The sentinel fails when the pull request changes a source file outside the sync paths, and `pathspec` and `extensions` match no tracked file outside the sync paths. A pull request that changes only synced files passes the sentinel.
- Tamper rule: an entry that covers a workflow, action or threshold file is ignored, and the code job fails with an error that names the file. These files are `.github/**`, `action.yml` and `action.yaml` in any folder, `.qlty/**`, `.vale.ini`, `.vale/**`, `.poutine.yml`, `.poutine.yaml`, and `*.gradle`, `*.gradle.kts` and `gradle.properties` in any folder. An entry with exclude magic (`:!`, `:^`, `:(exclude)`) is also ignored and fails, because it would cover every other file.
- The default is empty, which skips nothing.

### Run on your own runner, or skip a job

A job that starts with `uses:` cannot choose its runner, so the workflow takes it as an input. `runs-on` is one runner label and defaults to `ubuntu-24.04`, so a caller that does not set it runs as before. Pass the label of a self-hosted runner to run every job there. The `code` job, and the canary job when enabled, run in a container, so that runner needs Docker. Every job container in these workflows is limited to 2 GiB of memory and no swap, on hosted and self-hosted runners alike. A process that needs more is killed, and its job can fail.

Set `java: false` when the repository has no Gradle build, and `prose: false` when it has no `.vale.ini`. Both default to `true`. A skipped job shows as skipped in the run.

```yaml
    with:
      actions-ref: <the same 40-char-sha>
      runs-on: ${{ needs.pick.outputs.label || 'private-my-repo' }}
      changed-lines-only: true
      java: false
      prose: false
```

### Prove the gate can still fail

Set `canary: true` to add the canary job. It runs in the `code` job's container and calls the [complexity-canary](complexity-canary) action at `actions-ref` with your `ccn-max`, `cognitive-max`, `pathspec` and `extensions`. The action plants a function above both limits in a new git repository under `RUNNER_TEMP`, at a path your pathspecs and extensions select. It runs the complexity-ratchet action on it twice, on every function and on the changed functions, and passes only when both runs fail with a CCN and a cognitive finding. A gate that passes, crashes, or drops a metric fails the job. So does a configuration where no fixture can be placed. The fixture never enters any workspace, so nothing else scores it, and files an earlier job left on a reused self-hosted runner do not affect the canary. The default is `false`, so a caller that does not set it runs as before. This repository's own CI runs the same action with the default limits on every pull request.

### Require human review for gate changes

A pull request can weaken the checks it is checked by: edit a workflow or a threshold, or add a suppression comment. The gate tamper workflow fails such a pull request until a repository owner, member or collaborator other than its author approves its head commit. Only the pull request author is excluded, not a person who pushed a commit to it, so also turn on the branch ruleset option "Require approval of the most recent reviewable push". It is a separate workflow because it runs on `pull_request_target`, so the base branch's copy of the caller workflow runs, not the pull request's copy. It reads the pull request through the API and never checks out its code. See [`gate-tamper`](gate-tamper) for the files, threshold keys and markers it watches, and for what the check does not see.

```yaml
on:
  pull_request_target:
    types: [opened, synchronize, reopened]
permissions: {}
jobs:
  tamper:
    permissions:
      contents: read
      pull-requests: read
    uses: Gorpokki/minecraft-mod-actions/.github/workflows/gate-tamper.yml@<40-char-sha> # vX.Y.Z
    with:
      actions-ref: <the same 40-char-sha>
```

Make `tamper / Require human review for gate changes` a required status check. After the approving review, re-run the failed job.

A passing check of that name is not proof on its own. A pull request can add a new workflow file with a job that reports the same check name from the same GitHub Actions app. Your merge tool must verify which workflow run produced the required check. A ruleset "required workflow" can enforce this on the server, but only on GitHub Enterprise Cloud.

zizmor, which `quality.yml` runs on your workflows, reports the `pull_request_target` trigger as `dangerous-triggers`. Add a reasoned ignore for that one caller file to your `.github/zizmor.yml`, as shown in [`gate-tamper`](gate-tamper#caller-wiring). The trigger is safe here because the job reads the pull request only through the API and never checks out its code.

### Pin by full commit SHA

Pin every `uses:` to a full 40-character commit SHA with the release in a comment. A tag can be moved or deleted. A SHA cannot. This applies to this repository's actions and to reusable workflow calls too. Let Dependabot bump the pins.

[GitHub's hardening guide](https://docs.github.com/en/actions/reference/security/secure-use) gives the reasoning. Keep `permissions: contents: read` on the caller, as above. A called workflow can lower the token's scope but never raise it.

The action repository's own `uses:` lines follow the same rule.

## Use the runner picker

See the `pick-runner.yml` row under [What is in here](#what-is-in-here) for what it reads and outputs.

- Grant `actions: read` to the job that calls the workflow. A called workflow cannot raise its token.
- The picker job starts on the hosted runner. With a `fallback-runner`, a whole-run retry puts the picker itself on the fallback, even after an ordinary failure. Job placement cannot read refusal evidence, but the picker still uses that evidence to choose the runner for your jobs.
- The picker job runs in a container, so the fallback runner needs Docker. If the fallback is offline, the retry's picker queues. With no fallback, the picker always uses the hosted runner.
- The picker job is `continue-on-error`, so a caller that reads an empty output keeps its own default.
- GitHub can refuse the hosted picker job for billing. Then no step runs and both outputs are empty. A caller with a fallback must therefore default to that fallback, and the job that needs the picker must run on `!cancelled()`, because a failed needed job skips its dependents otherwise.
- "Re-run all jobs" picks again. "Re-run failed jobs" keeps the earlier pick.

## Work on this repository

`tests/test_workflow_scans.py` runs the scan steps of `quality.yml` outside GitHub Actions. It depends on these facts:

- PyYAML reads the workflow `on` key as `True`.
- `zizmorcore/zizmor-action` installs zizmor from its PyPI wheel. The CI job must install the same zizmor version with pip.
- The workflow-level `BASE` value uses `format()`, which the test's expression evaluator does not know. The test passes the base branch itself.
- Each job starts from a fresh checkout, without the composite actions that an earlier job checked out.
- A self-hosted runner can leave the workspace owned by another user, for example after a container job. Git then does not trust the repository, and `git diff` exits 129 unless the job trusts the workspace. The test for this sets `GIT_TEST_ASSUME_DIFFERENT_OWNER=1` and `GIT_CONFIG_NOSYSTEM=1`. The second variable drops a system `safe.directory`, such as one a hosted runner image sets.

In `quality.yml`, the `code` and `workflows` jobs check out the composite actions into `.mma-actions` after their scans, so Qlty, poutine and zizmor never see those files.

`.github/zizmor.yml` ignores the `self-repository` rule for `quality.yml` and `gate-tamper.yml`. They run this repository's actions from `.mma-actions` in a caller's run. `$/` would point at the caller's repository.

Source `node-policy/setup.sh` from a Bash step, and pass it a temporary directory that belongs to that step. It installs Node there, not in the runner's shared tool cache.

## Third-party tools and licenses

These actions download and run the tools below. The table is a convenience, not legal advice. Check each project's own license.

| Tool | Used by | License |
|---|---|---|
| **Qlty CLI** | `quality.yml` | **Business Source License 1.1. Not open source.** It changes to GPL-3.0 on 2028-12-10. The Additional Use Grant allows any use except offering a commercial "Code Quality Service" or an "Artificial Intelligence Coding Service". Running it in your own CI is allowed by that grant. Read the license before you use it for anything else. |
| PMD (Qlty plugin) | `quality.yml` | BSD-style, with Apache-2.0 parts |
| lizard | `complexity-ratchet` | MIT-style permission text, with documented exceptions |
| zizmor, `zizmorcore/zizmor-action` | `quality.yml`, `ci.yml` | MIT |
| poutine | `quality.yml` | Apache-2.0 |
| diff-cover | `diff-coverage` | Apache-2.0 |
| PIT (pitest) | your Gradle build | Apache-2.0 |
| JaCoCo | your Gradle build | Eclipse Public License 2.0 |
| Vale, `vale-cli/vale-action` | `quality.yml` | MIT |
| actionlint | `ci.yml` | MIT |
| `actions/checkout` | `quality.yml`, `pr-body-lint.yml` | MIT |
| `actions/setup-java` | `quality.yml` | MIT |
| `gradle/actions/setup-gradle` | `quality.yml` | MIT, with a proprietary vendored caching component. See its `LICENSE` |
| NeoForge (if your `start-command` installs it) | `server-boot` | LGPL-2.1 |

Qlty also runs its own plugins (checkstyle, shellcheck, yamllint, trufflehog, and others). They are chosen in your `.qlty/qlty.toml` and carry their own licenses, some of them copyleft.

## Releases

Releases use semver tags (`vX.Y.Z`) and a moving major tag (`vX`). A renamed or removed input is a new major version. These actions live in subfolders and are not listed on the GitHub Marketplace.
