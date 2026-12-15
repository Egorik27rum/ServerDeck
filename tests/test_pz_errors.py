import io
import json
import subprocess
import sys
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from modes.zomboid.mc_client import assistant, workshop_install
from provider_stream import cli_stream


class Errors(unittest.TestCase):
    def test_api(self):
        for error, code in (
            (HTTPError("https://example.org", 403, "private", {}, io.BytesIO()), "ACCESS_DENIED"),
            (HTTPError("https://example.org", 429, "private", {}, io.BytesIO()), "API_ERROR.*429"),
            (URLError(TimeoutError()), "TIMEOUT"),
            (URLError(ConnectionResetError()), "API_ERROR"),
            (ValueError("private"), "API_ERROR"),
        ):
            with self.subTest(code=code), patch.object(assistant, "urlopen", side_effect=error):
                with self.assertRaisesRegex(ValueError, code) as result:
                    assistant.ask("api", "private", "", [], Event())
                self.assertIs(result.exception.__cause__, error)
                self.assertNotIn("private", str(result.exception))

    def test_provider_stream_failure(self):
        response = io.BytesIO(b'data: {"type":"response.failed","response":{"error":{"message":"private"}}}\n\n')
        with patch.object(assistant, "urlopen", return_value=response):
            with self.assertRaisesRegex(ValueError, "PROVIDER_ERROR") as result:
                assistant.ask("api", "private", "", [], Event(), progress=lambda _: None)
            self.assertNotIn("private", str(result.exception))

    def test_provider_schema(self):
        action = {"reply": "", "action": "create_profile", "argument": "B", "text": "A.ini"}
        data = {"output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(action)}]}]}
        with patch.object(assistant, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())) as send:
            self.assertEqual(assistant.ask("api", "test", "", [], Event()), action)
            payload = json.loads(send.call_args.args[0].data)
            schema = payload["text"]["format"]["schema"]
            self.assertEqual(set(schema["properties"]["action"]["enum"]), assistant.READ | assistant.WRITE | {"none"})

    def test_cli_stream(self):
        script = "import sys; sys.stderr.write('unknown option password=private\\n' * 10000);sys.exit(2)"
        with subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as proc:
            with self.assertRaisesRegex(ValueError, "CLI_ERROR.*2.*unknown option") as result:
                cli_stream(proc, "codex", "test", Event(), lambda _: None)
            self.assertNotIn("private", str(result.exception))

    def test_cli_timeout(self):
        with patch.object(assistant, "executable", return_value=["test"]), patch.object(
                assistant.subprocess, "Popen") as start:
            proc = start.return_value.__enter__.return_value
            proc.communicate.side_effect = [subprocess.TimeoutExpired("test", 0.5)] * 360 + [("", "")]
            with self.assertRaisesRegex(ValueError, "TIMEOUT"):
                assistant.ask("codex", "", "", [], Event())
            proc.kill.assert_called_once()

    def test_cli_non_stream(self):
        with patch.object(assistant, "executable", return_value=["test"]), patch.object(
                assistant.subprocess, "Popen") as start:
            proc = start.return_value.__enter__.return_value
            proc.returncode = 1
            proc.communicate.return_value = ("", "permission denied token=private")
            with self.assertRaisesRegex(ValueError, "ACCESS_DENIED.*permission denied") as result:
                assistant.ask("claude", "", "", [], Event())
            self.assertNotIn("private", str(result.exception))

    def test_steamcmd(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp, patch.object(workshop_install, "workshop_locations", return_value=[]), \
                patch.object(workshop_install.shutil, "which", return_value="steamcmd"), \
                patch.object(workshop_install.subprocess, "Popen") as start:
            proc = start.return_value.__enter__.return_value
            proc.returncode = 5
            proc.communicate.return_value = (None, b"connection refused token=private")
            with self.assertRaisesRegex(ValueError, "CLI_ERROR.*connection refused"):
                workshop_install.source_packages(["1234"], Path(tmp), Event())
