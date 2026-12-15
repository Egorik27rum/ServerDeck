import hashlib
import io
import json
import os
import sys
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from modes.minecraft.mc_client import profile as mc, qt_window, qt_setup, qt_connection
from modes.zomboid.mc_client import profile as pz, qt_connection as pz_connection
from provider_stream import api_stream
import updates


class Regression(unittest.TestCase):
    def test_release(self):
        for name in (updates.ASSET, updates.APPIMAGE, updates.FLATPAK):
            with self.subTest(name=name):
                url = f"https://github.com/Egorik27rum/ServerDeck/releases/download/v1.0.0/{name}"
                asset = dict(name=name, browser_download_url=url, size=1, digest="sha256:" + "a" * 64)
                data = dict(tag_name="v1.0.0", draft=False, prerelease=False, assets=[asset])
                with patch.object(
                    updates, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())
                ):
                    self.assertEqual(updates.latest_release("0.3.6", name), ("v1.0.0", url, "a" * 64, 1))

    def test_bad_release(self):
        for data in (
            None,
            {"tag_name": None, "draft": False, "prerelease": False},
            dict(tag_name="v1.0.0", draft=False, prerelease=False, assets=[None]),
        ):
            with (
                self.subTest(data=data),
                patch.object(updates, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())),
            ):
                with self.assertRaises(ValueError):
                    updates.latest_release("0.3.6")

    def test_download(self):
        with tempfile.TemporaryDirectory() as d:
            for size, digest in [(1, "a" * 64), (2, "a" * 64), (0, "a" * 64)]:
                with (
                    patch.object(updates, "urlopen", return_value=io.BytesIO(b"x")),
                    self.assertRaises(ValueError),
                ):
                    updates.download_setup("unused", digest, size, directory=d)
                self.assertFalse(list(Path(d).iterdir()))
            with patch.object(updates, "urlopen", return_value=io.BytesIO(b"x")):
                path = updates.download_setup("unused", hashlib.sha256(b"x").hexdigest(), 1, directory=d)
                self.assertEqual(path.read_bytes(), b"x")

    def test_profile(self):
        for module in (mc, pz):
            with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, LOCALAPPDATA=d):
                valid = module.Profile("remote", "/srv", "localhost", "test")
                module.save_profile(valid)
                self.assertEqual(module.load_profile(), valid)
                path = module.settings_path().with_name("server.json")
                for field, value in (
                    ("directory", ["/"]),
                    ("identity", []),
                    ("port", True),
                    ("game", 42),
                ):
                    with self.subTest(module=module, field=field):
                        path.write_text(json.dumps({**vars(valid), field: value}))
                        self.assertIsNone(module.load_profile())

    def test_stream(self):
        for lines in (
            [b'data:{"type":"response.completed","response":{}}'],
            [b'data: {"type":"response.completed",', b'data: "response":{}}', b""],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(api_stream(lines, Event(), lambda _: None), {})

    def test_save_disconnect(self):
        for module in (qt_connection, pz_connection):
            with self.subTest(module=module):
                controller = Mock()
                controller.window.files.saving.return_value = True
                module.Connection.toggle(controller)
                controller.disconnect.assert_not_called()

    def test_setup(self):
        app = QApplication.instance() or QApplication([])
        window = qt_window.MainWindow(None)
        try:
            self.assertFalse(window.connection_button.isHidden())
            with patch.object(qt_setup, "Setup") as setup:
                setup.return_value.exec.return_value = 0
                window.connection_button.click()
                setup.return_value.exec.assert_called_once()
                self.assertIsNone(window.connection)
                setup.return_value.exec.return_value = 1
                setup.return_value.profile = mc.Profile("remote", "/srv", "localhost", "test")
                with patch.object(qt_connection, "Connection") as connect:
                    window.connection_button.click()
                    connect.assert_called_once_with(window, "test", profile=setup.return_value.profile)
        finally:
            window.close()
            app.processEvents()

    def test_local_files(self):
        from modes.zomboid.mc_client import qt_window as z_window

        app = QApplication.instance() or QApplication([])
        for module, model in ((qt_window, mc), (z_window, pz)):
            with self.subTest(module=module), tempfile.TemporaryDirectory() as d:
                profile = model.Profile("local", d, "localhost")
                window = module.MainWindow(None, profile=profile)
                files = window.files
                try:
                    files.job[0].result(timeout=5)
                    files.finish_job()
                    files.submit("test", lambda: None, completed=lambda _: None, page=object())
                    self.assertFalse(window.connection_button.isEnabled())
                    files.job[0].result(timeout=5)
                    files.finish_job()
                    self.assertTrue(window.connection_button.isEnabled())
                    files.submit("test", Path(d, "missing.ini").read_bytes, completed=self.fail)
                    with self.assertRaises(FileNotFoundError):
                        files.job[0].result(timeout=5)
                    files.finish_job()
                    self.assertIn("missing.ini", window.output.toPlainText())
                    self.assertIsNone(files.job)
                finally:
                    window.close()
                    app.processEvents()


class FirstRun(unittest.TestCase):
    def test_launch_modes(self):
        from importlib import import_module

        for game in ("minecraft", "zomboid"):
            entry = import_module(f"modes.{game}.client_qt")
            windows = import_module(f"modes.{game}.mc_client.qt_window")
            profiles = import_module(f"modes.{game}.mc_client.profile")
            setup = import_module(f"modes.{game}.mc_client.qt_setup")
            for case in ("fresh", "profile", "alias", "explicit", "demo", "demo-conflict", "setup"):
                with (
                    self.subTest(game=game, case=case),
                    tempfile.TemporaryDirectory() as d,
                    patch.dict(os.environ, LOCALAPPDATA=d),
                    patch.object(windows, "MainWindow") as window,
                    patch.object(setup, "Setup") as wizard,
                    patch.object(QApplication, "exec", return_value=0),
                    patch("sys.argv", ["ServerDeck"]),
                ):
                    if case == "profile":
                        profiles.save_profile(profiles.Profile("remote", "/srv", "localhost", "test"))
                    elif case == "alias":
                        entry.settings_path().parent.mkdir(parents=True)
                        entry.settings_path().write_text("legacy", encoding="utf-8")
                    elif case == "explicit":
                        sys.argv.append("example")
                    elif case in ("demo", "demo-conflict", "setup"):
                        sys.argv.append("--" + case)
                    wizard.return_value.exec.return_value = 0
                    self.assertEqual(entry.main(), 0)
                    self.assertEqual(
                        window.return_value.configure_profile.call_count, int(case == "fresh")
                    )
                    self.assertEqual(wizard.call_count, int(case == "setup"))
                    if case in ("alias", "profile", "explicit"):
                        expected = {"alias": "legacy", "profile": "test", "explicit": "example"}
                        self.assertEqual(window.call_args.args[0], expected[case])
