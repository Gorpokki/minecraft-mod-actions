# complexity-canary

A negative control for [complexity-ratchet](../complexity-ratchet). It passes only when the gate fails, so it proves the gate, with your configuration, can still fail.

It makes a new git repository in a temporary folder under `RUNNER_TEMP`, with an empty root commit and one commit that adds one function with `max(ccn-max, cognitive-max) + 1` flat `if` statements, which is above both limits. The file sits at a path your `pathspec` selects and has one of your `extensions`. Then it runs the [complexity-ratchet](../complexity-ratchet) action twice, with the same inputs: on every function, and on only the functions changed since the root commit. `GIT_DIR` and `GIT_WORK_TREE` point those runs at the temporary repository. The action writes both to `GITHUB_ENV`. Their values name the directory that the step has just made with `mktemp`, so no input reaches `GITHUB_ENV`. That is why the step suppresses the zizmor `github-env` finding. Each run must fail and report two findings, a CCN finding and a cognitive finding on the fixture. A gate that passes, crashes, or drops a metric fails the canary. When no `.java`, `.cs`, `.js`, `.cjs` or `.py` file can be placed where your pathspecs and extensions select it, the canary fails and says so.

Run it as the last step of its own job, with this repository checked out at `.mma-actions` in the workspace: the action calls `./.mma-actions/complexity-ratchet`, and it sets `GIT_DIR` and `GIT_WORK_TREE` for the rest of the job. It never reads or changes anything else in the workspace, so a checkout an earlier job left on a reused self-hosted runner does not affect it. Python 3 and git must be on the path; the reusable quality workflow uses the `code` job's container.

| Input | Default | Meaning |
|---|---|---|
| `ccn-max` | `10` | Cyclomatic limit given to the gate |
| `cognitive-max` | `15` | Cognitive limit given to the gate |
| `pathspec` | `*.java` | git pathspecs, one per line |
| `extensions` | `.py .js .cjs .cs .java` | File extensions, space separated, or `*` |

Give it the same inputs as the complexity ratchet. The reusable quality workflow does this when a caller sets `canary: true`.
