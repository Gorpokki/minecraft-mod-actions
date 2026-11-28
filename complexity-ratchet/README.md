# complexity-ratchet

Fails when a function is above a cyclomatic (CCN) or cognitive complexity limit, measured by [lizard](https://github.com/terryyin/lizard).

- Without `base`, every function in the files matched by `pathspec` is checked.
- With `base`, a function fails only when it is new or got worse, and ends above a limit. Use this to gate a pull request that brings in code you did not write. Moves and renames count as new.
- A reviewed exception is a `// #lizard forgive` comment inside the function.
- `extensions` defaults to the source extensions the forks check. Set it to `*` to check every file `pathspec` matches. Whenever the gate skips a matched file, it prints how many, so a skip is never silent.
- Sentinel: when the pull request changes a source file but `pathspec` and `extensions` match no tracked file, the gate fails. This stops a `pathspec` that matches nothing from passing silently. A pull request whose changes all fall outside `pathspec` still passes. A source file is a file the pull request adds, modifies or renames, in any path, whose extension is in `extensions` (or in the default list when `extensions` is `*`). The diff runs from the merge base of `pr-base` (or `base`) to `HEAD`. With neither set, the sentinel is off.

- `sync-paths` names directories of code copied from upstream. The files that the pull request diff (the sentinel's diff) changes under them are not measured, and the gate lists them and their count in the step summary, or prints `no files skipped`. Unchanged files are still measured. Skipped files count neither as measured files nor as changed source files for the sentinel. With no `pr-base` or `base`, nothing is skipped.
- An entry of `sync-paths` that covers a workflow, action or threshold file (`PROTECTED` in `lizard_gate.py`), or that uses exclude magic, is ignored and fails the gate with an error. So `sync-paths` cannot hide a gate edit.

The checkout needs `fetch-depth: 0` when you set `base` or `pr-base`.

| Input | Default | Meaning |
|---|---|---|
| `ccn-max` | `10` | Cyclomatic limit |
| `cognitive-max` | `15` | Cognitive limit |
| `pathspec` | `*.java` | git pathspecs, one per line |
| `extensions` | `.py .js .cjs .cs .java` | File extensions to check, space separated. `*` checks every matched file. Other matched files are skipped |
| `base` | empty | Base ref, such as `origin/main` |
| `pr-base` | empty | Base ref of the pull request for the sentinel. Empty uses `base` |
| `sync-paths` | empty | git pathspecs of synced upstream code, one per line. Empty skips nothing |
| `lizard-version` | `1.24.1` | Installed with pip |

Functions are paired between base and head by identity: the AST-qualified name for Python (`A.judge`), lizard's qualified name plus parameter types for Java and C# (`Outer::Inner::judge`, including C# namespaces). Python files that `ast` cannot parse, and other languages such as JavaScript, use the bare name plus parameter types, so same-named functions in one file are paired by rank.

Output: `findings`, the number of functions above a limit.

```yaml
- uses: Gorpokki/minecraft-mod-actions/complexity-ratchet@<40-char-sha> # vX.Y.Z
  with:
    base: origin/${{ github.base_ref }}
```

Lizard 1.24.1 misreads some Java record declarations and then skips a file's functions. Back the gate with a second complexity check in your linter.
