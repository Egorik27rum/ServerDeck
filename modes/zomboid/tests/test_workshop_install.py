from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from mc_client.local_files import LocalFiles, LocalFilesystem
from mc_client.sftp_files import ServerFiles
from mc_client.workshop_install import install, install_request, read_plan, source_packages


class WorkshopInstallTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.server = root / "Zomboid" / "Server"
        self.server.mkdir(parents=True)
        self.ini = self.server / "servertest.ini"
        self.ini.write_text("WorkshopItems=12345\nMods=Demo\n", encoding="utf-8")
        self.mods = self.server.parent / "mods"
        self.cache = root / "steamapps" / "workshop" / "content" / "108600"
        self.source = self.cache / "12345" / "mods" / "DemoFolder" / "42"
        self.source.mkdir(parents=True)
        (self.source / "mod.info").write_text("id = Demo\nversionMin=42\n", encoding="utf-8")
        (self.source / "example.txt").write_text("sample", encoding="utf-8")
        self.files = LocalFiles(self.server)

    def test_explicit_user_request(self):
        self.assertEqual(install_request("прочитай servertest.ini  и установи моды которые там перечислены на сервер"),
                         "servertest.ini")
        self.assertEqual(install_request("/install-mods servertest.ini"), "servertest.ini")
        self.assertIsNone(install_request("Не установи моды из servertest.ini"))
        self.assertIsNone(install_request("Как установить моды из servertest.ini?"))
        self.assertIsNone(install_request("/install-mods ../servertest.ini"))

    def test_installs_bytes_from_cache_and_recognizes_retry(self):
        plan = read_plan(self.files, "servertest.ini")
        with patch("mc_client.workshop_install.workshop_locations", return_value=[self.cache]):
            result = install(self.files, plan, Event())
        self.assertIn("Demo", result)
        self.assertEqual((self.mods / "DemoFolder" / "42" / "example.txt").read_text(), "sample")
        self.assertEqual(self.ini.read_bytes(), plan.snapshot.data)
        self.assertEqual(read_plan(self.files, "servertest.ini").missing, ())

    def test_update_preserves_previous_version(self):
        plan = read_plan(self.files, "servertest.ini")
        with patch("mc_client.workshop_install.workshop_locations", return_value=[self.cache]):
            install(self.files, plan, Event())
            (self.source / "example.txt").write_text("new")
            install(self.files, plan, Event(), update=True)
        self.assertEqual((self.mods / "DemoFolder/42/example.txt").read_text(),"new")
        backup, = self.mods.glob(".serverdeck-backups/*")
        self.assertEqual((backup / "42/example.txt").read_text(),"sample")
        self.assertEqual(len(self.files.mod_manifests()[1]["Demo"]),1)
        self.assertEqual(self.files.mod_manifests()[1]["Demo"][0][1]["_item"], "12345")

    def test_install_uses_zomboid_parent_in_sftp_transport(self):
        class FakeSftp(LocalFilesystem):
            def normalize(self, path):
                return self.root.as_posix()

        files = ServerFiles(None)
        transport = FakeSftp(self.server.parent.parent)
        with patch.object(files, "open_files", side_effect=lambda **_options: nullcontext(transport)), patch(
                "mc_client.workshop_install.workshop_locations", return_value=[self.cache]):
            install(files, read_plan(files, "servertest.ini"), Event())
        self.assertTrue((self.mods / "DemoFolder" / "42" / "example.txt").is_file())
        self.assertFalse((self.server / "mods").exists())

    def test_rejects_stale_config_and_cleans_staging(self):
        plan = read_plan(self.files, "servertest.ini")
        self.ini.write_text("WorkshopItems=12345\nMods=Other\n", encoding="utf-8")
        with patch("mc_client.workshop_install.workshop_locations", return_value=[self.cache]):
            with self.assertRaises(ValueError):
                install(self.files, plan, Event())
        self.assertEqual(list(self.mods.iterdir()), [])

    def test_reports_missing_dependency_before_writing(self):
        (self.source / "mod.info").write_text("id=Demo\nrequire=Dependency\n", encoding="utf-8")
        with patch("mc_client.workshop_install.workshop_locations", return_value=[self.cache]):
            with self.assertRaisesRegex(ValueError, "Dependency"):
                install(self.files, read_plan(self.files, "servertest.ini"), Event())
        self.assertFalse(self.mods.exists())

    def test_missing_source_has_actionable_error(self):
        with patch("mc_client.workshop_install.workshop_locations", return_value=[]), patch(
                "mc_client.workshop_install.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "12345.*SteamCMD"):
                source_packages(("12345",), Path(os.devnull).parent, Event())
