# ip-pin-gate

Fails a pull request that adds a **single-host IP pin** on a line it changes. A pin ties a workflow, firewall rule, guard, script or runbook to one host. Use a name, a variable or a network range instead.

The check reads only the added or changed lines of `git diff -U0 <base>...HEAD`, with the diff reader of [`sarif-changed-lines`](../sarif-changed-lines). Unchanged lines, deleted lines and the old side of a rename never fail. An unavailable base fails the step with exit code 2; it never skips. It reads the checked-out files and runs no pull request code. Python standard library only.

A diagnostic is `path:line: category`. It never shows the matched value or the line. Categories: `single-host-address`, `host-prefix`, `cidr-host-bits`, `unreadable-file`.

| Input | Meaning |
|---|---|
| `base` | Required. Base ref, such as `origin/main`. Needs `fetch-depth: 0` |

Output: `findings`. The reusable workflow [`ip-pin-gate.yml`](../.github/workflows/ip-pin-gate.yml) finds the diff base like the Oxlint workflow, and runs with `contents: read` only.

```yaml
jobs:
  ip-pin:
    uses: Gorpokki/minecraft-mod-actions/.github/workflows/ip-pin-gate.yml@<40-char-sha> # vX.Y.Z
    with:
      actions-ref: <the same 40-char-sha>
```

## What fails

Any IPv4 or IPv6 literal on an added line (also `[addr]:port`, `addr:port`, an address inside a URL, IPv4-mapped IPv6 addresses), unless a rule below lets it through:

- a bare address,
- `addr/32` or `addr/128`,
- `addr/n` with host bits set, for example a gateway written with a network prefix.

## What passes, and why

Every rule is about what the token is. No rule depends on a path, a repository switch or an input.

| Rule | Why |
|---|---|
| Loopback (`127.0.0.0/8`, `::1`) | Always this machine, never another host |
| Exactly `0.0.0.0` and `::` | The unspecified bind value. Other `0.x.x.x` addresses still fail: the block is not loopback |
| Documentation ranges `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`, `2001:db8::/32` | Reserved for examples (RFC 5737, RFC 3849). Use them in fixtures and docs |
| `addr/n` with `n` below the full length and host bits zero, for example a tailnet range `100.64.0.0/10` | A true network, not a host. A bare host inside that range still fails |
| `addr/n` with host bits set, only right after a `subnet`, `network`, `cidr`, `ip_range` or `iprange` key (`:` or `=`) | A network definition in interface form. Never for `/32` or `/128`, and never a bare address |
| Dotted netmasks such as `255.255.255.0` | A mask names no host |
| A four-part version: attached to a letter, digit or `_` before it (`v1.2.3.4`, `OpenSSH_9.6.0.1`, `mod-1.21.1.0.jar`), followed by `.x` or `-letter` (`1.2.3.4.jar`, `1.2.3.4-SNAPSHOT`), right after a `version` key, or in the path of a URL after its host (`https://repo.example/pkg/1.2.3.4/a.jar`) | A version, not an address. The address of a URL authority (`https://<addr>/`) is never a version. A comment that says `version` or `v1.2.3.4` elsewhere on the line changes nothing |

Known limits: a bare four-part version in prose, with no key or file name around it, fails, because it cannot be told from an address. Write the version after a `version` key, or in a file name. Two words made only of hex letters, joined by a double colon, read as an IPv6 address. A range written `a-b` is checked on both ends.
