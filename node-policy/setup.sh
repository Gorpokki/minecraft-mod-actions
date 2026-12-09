#!/usr/bin/env bash
# Source this from a Bash step with its own temporary tool directory.
case "$RUNNER_ARCH" in
  X64) node_arch=x64; node_sha=472655581fb851559730c48763e0c9d3bc25975c59d518003fc0849d3e4ba0f6 ;;
  ARM64) node_arch=arm64; node_sha=f3d5a797b5d210ce8e2cb265544c8e482eaedcb8aa409a8b46da7e8595d0dda0 ;;
  *) echo 'This check needs a Linux X64 or ARM64 runner.' >&2; return 1 ;;
esac
node_archive="node-v24.15.0-linux-$node_arch.tar.xz"
mkdir -p "$1/node" "$1/tmp"
curl -fsS --max-time 60 -o "$1/$node_archive" "https://nodejs.org/dist/v24.15.0/$node_archive"
printf '%s  %s\n' "$node_sha" "$1/$node_archive" | sha256sum --check
# No install in the runner's shared tool cache.
tar -xJf "$1/$node_archive" --strip-components=1 -C "$1/node"
export PATH="$1/node/bin:$PATH" npm_config_cache="$1/npm" TMPDIR="$1/tmp"
