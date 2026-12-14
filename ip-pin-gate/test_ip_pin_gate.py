import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import ip_pin_gate as gate

# Built from parts so this file holds no real-looking pin of its own. Every value is synthetic.
v4 = lambda *octets: '.'.join(map(str, octets))
v6 = lambda *groups: ':'.join(groups)
HOST = v4(10, 20, 30, 40)
V = v4(1, 2, 3, 4)
HOST6 = v6('fd12', '3456', '', '7')


def cats(line):
    return gate.line_categories(line)


class ClassifyTest(unittest.TestCase):
    def test_single_host_forms_fail(self):
        for line in (f'ip: {HOST}', f'url http://{HOST}:8080/x', f'ssh {HOST}', f'bind [{HOST6}]:443', f'v6 {HOST6}',
                     f'{v6("", "", "ffff", HOST)}', f'{HOST}-{v4(10, 20, 30, 41)}'):
            self.assertTrue(cats(line), line)

    def test_host_prefix_fails(self):
        self.assertEqual({'host-prefix'}, cats(f'allow {HOST}/32'))
        self.assertEqual({'host-prefix'}, cats(f'allow {HOST6}/128'))

    def test_host_bits_set_fails(self):
        self.assertEqual({'cidr-host-bits'}, cats(f'allow {HOST}/24'))
        self.assertEqual({'cidr-host-bits'}, cats(f'allow {HOST6}/64'))
        self.assertEqual({'cidr-host-bits'}, cats(f'gateway: {HOST}/24'))

    def test_true_networks_pass(self):
        for line in (f'allow {v4(10, 20, 30, 0)}/24', 'allow 100.64.0.0/10', f'allow {v6("fd12", "3456", "")}/48',
                     f'allow {v4(0, 0, 0, 0)}/8', 'allow ::/0'):
            self.assertEqual(set(), cats(line), line)

    def test_network_key_allows_interface_form_but_never_a_host_prefix(self):
        self.assertEqual(set(), cats(f'subnet: {HOST}/24'))
        self.assertEqual(set(), cats(f'  "Subnet": "{HOST}/16"'))
        self.assertEqual({'host-prefix'}, cats(f'subnet: {HOST}/32'))
        self.assertEqual({'host-prefix'}, cats(f'network: {HOST6}/128'))
        self.assertEqual({'single-host-address'}, cats(f'subnet: {HOST}'))
        self.assertEqual({'cidr-host-bits'}, cats(f'allow {HOST}/24 # subnet: x'))

    def test_loopback_unspecified_and_examples_pass(self):
        for line in ('bind 127.0.0.1:25565', 'bind 0.0.0.0', 'listen [::]:80', 'v6 ::1', 'host 192.0.2.7',
                     'host 198.51.100.7', 'host 203.0.113.7', 'v6 2001:db8::7', 'mask 255.255.255.0'):
            self.assertEqual(set(), cats(line), line)

    def test_only_the_unspecified_bind_is_exempt_in_the_zero_block(self):
        self.assertEqual({'single-host-address'}, cats(f'host {v4(0, 1, 2, 3)}'))
        self.assertEqual(set(), cats(f'bind {v4(0, 0, 0, 0)}'))

    def test_versions_pass(self):
        for line in ('mod-1.21.1.0.jar', 'v1.2.3.4', 'x1.2.3.4', 'lib 1.2.3.4-SNAPSHOT', 'version: 1.2.3.4',
                     '"version": "1.2.3.4"', 'SSH-2.0-OpenSSH_9.6.0.1', 'OpenSSH_9.6.0.1 ready', '1.2.3.4.5',
                     'https://repo.example/pkg/1.2.3.4/pkg-1.2.3.4.jar'):
            self.assertEqual(set(), cats(line), line)

    def test_fake_annotations_and_url_authority_do_not_pass(self):
        for line in (f'{HOST} # version {V}', f'{HOST} # v{V}', f'x {HOST} OpenSSH_9.6.0.1',
                     f'https://{HOST}/pkg/1.2.3.4/a.jar', f'https://user@{HOST}/a.jar', f'{HOST}/32 # subnet: x'):
            self.assertTrue(cats(line), line)

    def test_not_addresses_pass(self):
        for line in ('12:30:45', 'aa:bb:cc:dd:ee:ff', 'std::vector', f'{v4(300, 1, 1, 1)}', 'a.b.c.d', '1.2.3'):
            self.assertEqual(set(), cats(line), line)


def git(root, *args):
    subprocess.run(['git', '-C', root, '-c', 'user.name=t', '-c', 'user.email=t@example.test', *args],
                   check=True, capture_output=True)


class PullRequestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.old)
        git(self.root, 'init', '-q', '-b', 'main')
        Path('notes.md').write_text(f'old debt {v4(10, 9, 8, 7)}\nplain\n')
        Path('gone.txt').write_text(f'{v4(10, 9, 8, 6)}\n')
        Path('moved.txt').write_text(f'{v4(10, 9, 8, 5)}\nkeep\n' * 3)
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-qm', 'base')
        git(self.root, 'checkout', '-qb', 'pr')

    def run_gate(self, base='main'):
        out = io.StringIO()
        with redirect_stdout(out):
            code = gate.main(['--base', base])
        return code, out.getvalue()

    def commit(self):
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-qm', 'change')

    def test_added_pin_fails_with_path_line_category_only(self):
        Path('notes.md').write_text(f'old debt {v4(10, 9, 8, 7)}\nplain\nnew {HOST}\n')
        self.commit()
        code, out = self.run_gate()
        self.assertEqual((1, 'notes.md:3: single-host-address\n'), (code, out))
        self.assertNotIn(HOST, out)

    def test_unchanged_debt_deletion_and_rename_pass(self):
        Path('notes.md').write_text(f'old debt {v4(10, 9, 8, 7)}\nplain\nmore text\n')
        Path('gone.txt').unlink()
        git(self.root, 'mv', 'moved.txt', 'renamed.txt')
        self.commit()
        self.assertEqual((0, 'ip-pin gate: pass\n'), self.run_gate())

    def test_line_numbers_follow_the_new_side(self):
        Path('notes.md').write_text(f'a\nb\nc\nold debt {v4(10, 9, 8, 7)}\nplain\nx {HOST}/32\n')
        self.commit()
        self.assertEqual((1, 'notes.md:6: host-prefix\n'), self.run_gate())

    def test_unavailable_base_fails(self):
        code, out = self.run_gate('no-such-base')
        self.assertEqual(2, code)
        self.assertNotIn('pass', out)

    def test_binary_and_odd_names_are_handled(self):
        Path('bin.dat').write_bytes(b'\0' + HOST.encode())
        Path('café notes.md').write_text(f'{HOST}\n')
        self.commit()
        self.assertEqual((1, 'café notes.md:1: single-host-address\n'), self.run_gate())


if __name__ == '__main__':
    unittest.main()
