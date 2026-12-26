import os
import subprocess
import tempfile
import unittest
from pathlib import Path

BOOT = Path(__file__).resolve().parent.parent / 'server-boot/boot.sh'
READY_LINE = 'Done (1.234s)! For help, type "help"'
WAIT_FOR_STOP = f"echo '{READY_LINE}'; read -r line; echo \"received $line\""
EXIT_AFTER_READY = f"read -r _ < release; echo '{READY_LINE}'"
EXIT_WITHOUT_READY = 'echo "Failed to start the minecraft server"'
RELEASE_SERVER_AND_AWAIT_ITS_EXIT = """#!/usr/bin/env bash
echo go > "$SB_DIR/release"
while kill -0 "$(cat "$SB_PIDFILE")" 2>/dev/null; do /bin/sleep 0.01; done
"""


class ServerBootTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = self.root / 'server'
        self.server.mkdir()
        self.bin = self.root / 'bin'
        self.bin.mkdir()

    def boot(self, command):
        output = self.root / 'output'
        env = {**os.environ, 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}', 'GITHUB_OUTPUT': str(output),
               'SB_DIR': str(self.server), 'SB_COMMAND': command, 'SB_TIMEOUT': '10', 'SB_READY': 'Done (',
               'SB_FAIL': '', 'SB_EXPECT': '', 'SB_LOG': 'server.log', 'SB_PIDFILE': str(self.root / 'server.pid')}
        done = subprocess.run([BOOT], env=env, capture_output=True, text=True, timeout=30)
        outputs = dict(line.split('=', 1) for line in output.read_text(encoding='utf-8').splitlines())
        return done, outputs['result']

    def test_server_that_exits_after_the_ready_line_fails(self):
        os.mkfifo(self.server / 'release')
        between_polls = self.bin / 'sleep'
        between_polls.write_text(RELEASE_SERVER_AND_AWAIT_ITS_EXIT, encoding='utf-8')
        between_polls.chmod(0o755)

        done, result = self.boot(EXIT_AFTER_READY)

        self.assertIn(READY_LINE, (self.server / 'server.log').read_text(encoding='utf-8'))
        self.assertEqual((done.returncode, result), (1, 'exited'), done.stdout + done.stderr)
        self.assertIn(READY_LINE, done.stdout)

    def test_live_server_is_stopped_and_passes(self):
        done, result = self.boot(WAIT_FOR_STOP)

        self.assertEqual((done.returncode, result), (0, 'ready'), done.stdout + done.stderr)
        self.assertIn('received stop', (self.server / 'server.log').read_text(encoding='utf-8'))

    def test_server_that_exits_without_the_ready_line_fails(self):
        done, result = self.boot(EXIT_WITHOUT_READY)

        self.assertEqual((done.returncode, result), (1, 'exited'), done.stdout + done.stderr)
        self.assertIn('Failed to start the minecraft server', done.stdout)


if __name__ == '__main__':
    unittest.main()
