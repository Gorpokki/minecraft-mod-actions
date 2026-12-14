#!/usr/bin/env python3
"""Fail a pull request that adds a single-host IP address pin on a line it changed.

A pin ties a workflow, firewall rule, guard, script or runbook to one host. Use a name, a variable or a network
range instead. The rules, and what they let through, are in README.md. Only added or changed lines are read, so
unchanged lines, deletions and renamed files never fail. A missing base fails; it never skips.

A diagnostic holds the path, the line number and a category. It never holds the matched value or the line.

Usage: ip_pin_gate.py --base REF
"""
import argparse
import ipaddress
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sarif-changed-lines'))
import sarif_changed_lines  # noqa: E402  the diff reader of the changed-line gates

V4 = re.compile(r'(?<![\w.])(?<![A-Za-z_]-)(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,3}))?(?!\w|\.\w|-[A-Za-z])')
V6 = re.compile(r'(?<![\w:.])([0-9A-Fa-f.]*(?::[0-9A-Fa-f.]*){2,})(?:%[\w.-]+)?(?:/(\d{1,3}))?(?![\w:])')
# A version number: after a `version` key, or in the path of a URL (after its authority).
VERSION_KEY = re.compile(r'version["\']?\s*[:=]\s*["\']?$', re.IGNORECASE)
URL_PATH = re.compile(r'://[^\s/]+/\S*$')
# Keys that define a network, where `gateway/prefix` interface form is allowed.
NETWORK_KEY = re.compile(r'\b(?:subnet|network|cidr|ip_?range)["\']?\s*[:=]\s*["\']?$', re.IGNORECASE)
EXAMPLE_NETWORKS = [ipaddress.ip_network(n) for n in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24', '2001:db8::/32')]


def parse(text):
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def netmask(addr):
    """A dotted IPv4 netmask such as 255.255.255.0 names no host."""
    inverse = ~int(addr) & 0xFFFFFFFF
    return addr.version == 4 and int(addr) != 0 and inverse & (inverse + 1) == 0


def exempt(addr):
    """Not a host: loopback, the unspecified bind (exactly 0.0.0.0 or ::), a documentation address or a netmask."""
    return (addr.is_loopback or addr.is_unspecified or netmask(addr)
            or any(addr in net for net in EXAMPLE_NETWORKS if net.version == addr.version))


def category(addr, prefix, network_key=False):
    """Why an address or `address/prefix` is a single-host pin, or None."""
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if exempt(addr):
        return None
    if prefix is None:
        return 'single-host-address'
    if int(prefix) > addr.max_prefixlen:
        return None
    if int(prefix) == addr.max_prefixlen:
        return 'host-prefix'
    host_bits = ipaddress.ip_network(f'{addr}/{prefix}', strict=False).network_address != addr
    return 'cidr-host-bits' if host_bits and not network_key else None


def v6_candidates(token):
    yield token
    yield token.rstrip('.')
    if token.endswith(':') and not token.endswith('::'):
        yield token[:-1]


def line_categories(line):
    found = set()
    for m in V4.finditer(line):
        before = line[:m.start()]
        addr = None if VERSION_KEY.search(before) or URL_PATH.search(before) else parse(m[1])
        found.add(category(addr, m[2], bool(NETWORK_KEY.search(before)))) if addr else None
    for m in V6.finditer(line):
        addr = next(filter(None, map(parse, v6_candidates(m[1]))), None)
        found.add(category(addr, m[2], bool(NETWORK_KEY.search(line[:m.start()])))) if addr else None
    return found - {None}


def read_text(path):
    """The lines of a text file as git numbers them, or None for a binary file or a directory."""
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as source:
        data = source.read()
    return None if b'\0' in data else data.decode('utf-8', 'replace').split('\n')


def scan(changed):
    """`path:line: category` for each added line that holds a pin."""
    found = []
    for path, numbers in sorted(changed.items()):
        path = path.rstrip('\t')
        try:
            lines = read_text(path)
        except OSError:
            found.append(f'{path}: unreadable-file')
            continue
        for number in sorted(numbers) if lines else ():
            text = lines[number - 1] if number <= len(lines) else ''
            found.extend(f'{path}:{number}: {name}' for name in sorted(line_categories(text)))
    return found


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', required=True, help='Base ref, such as origin/main. The checkout needs full history.')
    args = parser.parse_args(argv)
    os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.quotepath', GIT_CONFIG_VALUE_0='off')
    try:
        changed = sarif_changed_lines.changed_since(args.base)
    except (subprocess.CalledProcessError, OSError):
        print(f'ip-pin gate: cannot read the diff against {args.base}; failing instead of skipping')
        return 2
    found = scan(changed)
    print('\n'.join(found) or 'ip-pin gate: pass')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            out.write(f'findings={len(found)}\n')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
