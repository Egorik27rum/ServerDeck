import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "serverctl.sh"
FAKE_TMUX = """#!/usr/bin/env python
import os
from pathlib import Path
import sys

socket, config, action, *args = sys.argv[2:]
assert socket == "mc-server-client" and config == "-f"
assert action == "/dev/null"
action, *args = args
active = Path("active")
if action == "has-session":
    sys.exit(0 if active.exists() else 1)
if action == "new-session":
    assert not active.exists()
    assert args[-2:] == ["./start.sh", "nogui"]
    active.touch()
    record = "start"
elif action == "load-buffer":
    assert args == ["-b", "mc-command", "-"]
    Path("tmux-buffer").write_bytes(sys.stdin.buffer.read())
    sys.exit(0)
elif action == "paste-buffer":
    assert args == ["-d", "-b", "mc-command", "-t", "=mc-server:",
                    ";", "send-keys", "-t", "=mc-server:", "Enter"]
    buffer = Path("tmux-buffer")
    record = buffer.read_text(encoding="utf-8")
    buffer.unlink()
    if record == "help":
        with Path("logs/latest.log").open("a") as server_log:
            print("[12:00:01] [Server thread/INFO]: /list", file=server_log)
    if record == "stop" and not os.getenv("FAKE_STUCK"):
        active.unlink()
else:
    raise AssertionError(action)
with Path("actions").open("a") as log:
    print(record, file=log)
"""


@unittest.skipIf(os.name == "nt", "requires a POSIX host with flock")
class ServerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.script = self.directory / SCRIPT.name
        shutil.copyfile(SCRIPT, self.script)
        (self.directory / "start.sh").touch()
        fake = self.directory / "tmux"
        fake.write_text(FAKE_TMUX, encoding="utf-8")
        fake.chmod(0o700)
        self.env = dict(os.environ, PATH=temp.name + os.pathsep + os.environ["PATH"],
                        MC_STOP_TIMEOUT="1")

    def invoke(self, action, command=None, **environment):
        return subprocess.run(
            ["bash", self.script, action], input=command, text=True,
            capture_output=True, env=self.env | environment, timeout=8,
        )

    def recorded(self):
        return (self.directory / "actions").read_text().splitlines()

    def test_lifecycle_and_literal_command(self):
        self.assertEqual(self.invoke("status").stdout.strip(), "stopped")
        self.assertEqual(self.invoke("start").returncode, 0)
        self.assertEqual(self.invoke("status").stdout.strip(), "running")
        self.assertEqual(self.invoke("start").stdout.strip(), "already running")
        command = "say $(touch unexpected); & ;"
        self.assertEqual(self.invoke("command", command + "\n").returncode, 0)
        self.assertNotEqual(self.invoke("command", "say \x1b\n").returncode, 0)
        self.assertEqual(self.invoke("restart").returncode, 0)
        self.assertEqual(self.invoke("stop").returncode, 0)
        self.assertEqual(self.invoke("status").stdout.strip(), "stopped")
        self.assertFalse((self.directory / "unexpected").exists())
        self.assertEqual(self.recorded(), ["start", command, "stop", "start", "stop"])

    def test_restart_timeout_leaves_server_alone(self):
        self.assertEqual(self.invoke("start").returncode, 0)
        result = self.invoke("restart", FAKE_STUCK="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out", result.stderr)
        self.assertEqual(self.invoke("status").stdout.strip(), "running")
        self.assertEqual(self.recorded(), ["start", "stop"])

    def test_catalog_reads_new_output_and_uses_fixed_help_command(self):
        self.assertNotEqual(self.invoke("catalog").returncode, 0)
        self.assertEqual(self.invoke("start").returncode, 0)
        log = self.directory / "logs" / "latest.log"
        log.parent.mkdir()
        log.write_text("[12:00:00] [Server thread/INFO]: /old-usage\n", encoding="utf-8")
        result = self.invoke("catalog")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[12:00:01] [Server thread/INFO]: /list")
        self.assertEqual(self.recorded(), ["start", "help"])

    def test_concurrent_starts(self):
        processes = [
            subprocess.Popen(["bash", self.script, "start"], env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for _ in range(4)
        ]
        for process in processes:
            output, error = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, (output, error))
        self.assertEqual(self.recorded(), ["start"])
