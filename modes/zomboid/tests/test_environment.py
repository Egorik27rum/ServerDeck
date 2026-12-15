import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from mc_client import pz
from mc_client.environment import LAUNCHERS, installations, local
from mc_client.local_files import LocalFiles
from mc_client.profile import Profile
from mc_client.qt_profiles import Manager
from mc_client.qt_window import MainWindow
from PySide6.QtWidgets import QApplication, QMessageBox


class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.server = self.root / "user data" / "Server"
        self.server.mkdir(parents=True)
        self.ini = self.server / "World.ini"
        self.ini.write_bytes(
            b"\xef\xbb\xbf# test\r\nMods=Lost;A\r\nMap=Muldraugh, KY\r\nWorkshopItems=123\r\n"
        )
        self.install = self.root / "steamapps/common/Project Zomboid Dedicated Server"
        self.install.mkdir(parents=True)
        self.script = self.install / LAUNCHERS[0]
        self.script.touch()
        self.workshop = self.root / "other" / "108600"
        for name, variant in (("A", "common"), ("B", "42")):
            path = self.workshop / "123" / "mods" / name / variant
            path.mkdir(parents=True)
            (path / "mod.info").write_text(f"id={name}\nrequire=Missing\n")
        self.profile = local(
            Profile(
                "local",
                str(self.server),
                "",
                install=str(self.install),
                workshop=str(self.workshop),
                selected="World",
            )
        )
        self.files = LocalFiles(self.server, self.profile)

    def test_discovery(self):
        self.assertEqual(installations(self.root, [self.root / "steamapps"]), [self.install])
        other = self.root / "pzserver"
        other.mkdir()
        (other / LAUNCHERS[0]).touch()
        self.assertEqual(len(installations(self.root, [self.root / "steamapps"])), 2)
        with self.assertRaises(ValueError):
            local(
                Profile(
                    "local",
                    str(self.server),
                    "",
                    install=str(self.install),
                    workshop=str(self.root / "missing"),
                )
            )

    def test_data_and_profiles(self):
        build, inventory = self.files.mod_manifests()
        self.assertEqual(set(inventory), {"A", "B"})
        doc = pz.Document.load(self.files, "World.ini")
        values = pz.options(doc.text.text)
        self.assertIn("Lost", " ".join(pz.issues(values, inventory)))
        pz.change(values, "B", inventory["B"][0][1], True, build)
        doc.save(self.files, values)
        self.assertEqual(self.ini.read_bytes(), doc.snapshot.data.replace(b"Lost;A", b"Lost;A;B"))
        (backup,) = self.server.glob("*.bak")
        self.assertEqual(backup.read_bytes(), doc.snapshot.data)
        pz.create(self.files, "Second", "World.ini")
        self.assertEqual((self.server / "Second.ini").read_bytes(), self.ini.read_bytes())
        self.files.save("World.ini", self.files.read("World.ini")[0], backup.read_bytes())
        self.assertEqual(self.ini.read_bytes(), doc.snapshot.data)
        with self.assertRaises(ValueError):
            pz.create(self.files, "../bad")
        with self.assertRaises(ValueError):
            pz.options("Mods=a\nMods=b")

    def test_extra_duplicate_and_dependencies(self):
        from dataclasses import replace

        extra = self.root / "extra"
        folder = extra / "second"
        folder.mkdir(parents=True)
        (folder / "mod.info").write_text("id=A")
        files = LocalFiles(self.server, replace(self.profile, extra=str(extra)))
        _, inventory = files.mod_manifests()
        self.assertEqual(len(inventory["A"]), 2)
        warnings = list(pz.issues({"Mods": ["A", "A"], "WorkshopItems": ["999", "invalid"]}, inventory))
        for text in ("999", "invalid", "Missing", "повтор", "несколько"):
            self.assertIn(text, " ".join(warnings))

    def test_symlink_and_permission(self):
        from mc_client.local_files import LocalFilesystem

        with patch.object(LocalFilesystem, "lstat", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.files.mod_manifests()
        try:
            (self.server / "outside").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ValueError):
            self.files.save("outside/escape.ini", None, b"")
        self.assertFalse((self.root / "escape.ini").exists())

    def test_custom_home(self):
        from mc_client.environment import remote
        from mc_client.local_files import LocalFilesystem

        root = self.root.resolve()

        class Transport(LocalFilesystem):
            def normalize(self, path):
                return "/custom/user" if path == "." else path

            def path(self, path):
                return super().path(root / str(path).removeprefix("/custom/user").lstrip("/"))

            def stat(self, path):
                return self.path(path).stat()

        for filename in ("serverctl.sh", "start.sh"):
            (root / "other" / filename).write_text("pz-server")
            (root / "steamapps" / filename).write_text("mc-server-client")
        (root / "Zomboid" / "Server").mkdir(parents=True)
        profile = remote(Transport(root), Profile("remote", "/", "pz", "termux"))
        self.assertEqual(profile.directory, "/custom/user/other")
        self.assertEqual(profile.config, "/custom/user/Zomboid/Server")

    def test_console_reconnect(self):
        from unittest.mock import Mock

        from mc_client.console import Console

        session = Mock()
        session.closed.is_set.side_effect = lambda: session.closed.wait.call_count >= 2
        session.logs.side_effect = [OSError("lost"), ["online"]]
        with patch("mc_client.console.Thread"):
            console = Console(session)
        console._follow()
        self.assertIn("online", console.drain())

    def test_qt_process(self):
        app = QApplication.instance() or QApplication([])
        (self.install / "fixture.py").write_text(
            "import sys\nprint('ready',sys.argv,flush=True)\n"
            "for line in sys.stdin.buffer:\n"
            " sys.stderr.buffer.write(line);sys.stderr.flush()\n"
            " if line.strip()==b'quit': break\n"
            " if line.strip()==b'crash':sys.exit(9)\n"
        )
        if os.name == "nt":
            self.script.write_text(f'@echo off\n"{sys.executable}" -u fixture.py %*\nexit /b %errorlevel%\n')
        else:
            self.script.write_text(f'exec "{sys.executable}" -u fixture.py "$@"\n')
        window = MainWindow(None, profile=self.profile)
        c = window.connection

        def wait(predicate):
            limit = time.monotonic() + 7
            while not predicate() and time.monotonic() < limit:
                app.processEvents()
                time.sleep(0.015)
            self.assertTrue(predicate(), window.output.toPlainText())

        try:
            with patch("mc_client.qt_profiles.cache", return_value={}):
                dialog = Manager(window)
                wait(lambda: not dialog.pending)
                self.assertEqual(dialog.tree.topLevelItemCount(), 3)
                dialog.build = "42.22.2"
                dialog.cache = {
                    "Future": [("42", {"_item": "124", "versionMin": "42.23"})],
                    "Other": [("42", {"_item": "125"})],
                }
                dialog.fields["WorkshopItems"].setText("123;124;125")
                dialog.suggest()
                self.assertEqual(dialog.values()["Mods"], ["Lost", "A", "Other"])
                self.assertIn("42.23", dialog.notes.toPlainText())
                dialog.display(dialog.doc)
                dialog.reject()
            c.run("start")
            wait(lambda: "ready" in window.output.toPlainText())
            pid = c.process.processId()
            c.run("start")
            self.assertEqual(c.process.processId(), pid)
            with patch.object(QMessageBox, "information"):
                self.assertFalse(c.can_close())
            window.command.setText("say привет")
            c.send()
            wait(lambda: "привет" in window.output.toPlainText())
            c.run("restart")
            wait(lambda: window.output.toPlainText().count("ready") == 2)
            c.run("stop")
            wait(c.idle)
            c.run("start")
            wait(lambda: window.output.toPlainText().count("ready") == 3)
            c.write("crash")
            wait(c.idle)
            self.assertIn("код 9", window.output.toPlainText())
            self.script.unlink()
            c.run("start")
            wait(c.idle)
            self.assertIn("скрипт", window.output.toPlainText())
        finally:
            if c.process.processId():
                c.process.kill()
                c.process.waitForFinished()
            window.close()
