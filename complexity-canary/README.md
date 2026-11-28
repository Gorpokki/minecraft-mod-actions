# complexity-canary

A negative control for [complexity-ratchet](../complexity-ratchet). It passes only when the gate fails, so it proves the gate, with your configuration, can still fail.

It makes the workspace root a new git repository, with an empty root commit and one commit that adds one function with `max(ccn-max, cognitive-max) + 1` flat `if` statements, which is above both limits. The file sits at a path your `pathspec` selects and has one of your `extensions`. Then it runs the [complexity-ratchet](../complexity-ratchet) action twice, with the same inputs: on every function, and on only the functions changed since the root commit. Each run must fail and report two findings, a CCN finding and a cognitive finding on the fixture. A gate that passes, crashes, or drops a metric fails the canary. When no `.java`, `.cs`, `.js`, `.cjs` or `.py` file can be placed where your pathspecs and extensions select it, the canary fails and says so.

Run it in its own job, with this repository checked out at `.mma-actions` in an otherwise empty workspace: the action calls `./.mma-actions/complexity-ratchet`. It fails, and changes nothing, when the workspace holds anything else, such as a checkout an earlier job left on a reused self-hosted runner. Python 3 and git must be on the path; the reusable quality workflow uses the `code` job's container.

| Input | Default | Meaning |
|---|---|---|
| `ccn-max` | `10` | Cyclomatic limit given to the gate |
| `cognitive-max` | `15` | Cognitive limit given to the gate |
| `pathspec` | `*.java` | git pathspecs, one per line |
| `extensions` | `.py .js .cjs .cs .java` | File extensions, space separated, or `*` |

Give it the same inputs as the complexity ratchet. The reusable quality workflow does this when a caller sets `canary: true`.
