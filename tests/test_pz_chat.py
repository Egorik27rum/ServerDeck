from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from modes.zomboid.mc_client.profile import Profile
from modes.zomboid.mc_client.qt_window import MainWindow
from modes.zomboid.mc_client.qt_file_menu import FileMenu

REQUEST = "Создай новый сервер с названием Zomdberb и настрой его с теми модами, что сейчас лежат в servertest.ini"


class ChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Server"
        self.root.mkdir()
        self.original = b"Public=true\nMods=B;A\nWorkshopItems=34;12"
        (self.root / "servertest.ini").write_bytes(self.original)
        settings = QSettings(str(self.root.parent / "config.ini"), QSettings.Format.IniFormat)
        with patch("modes.zomboid.mc_client.qt_assistant.QSettings", return_value=settings):
            self.window = MainWindow(None, profile=Profile("local", str(self.root), ""))
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.toggle_console()
        self.panel = self.window.assistant
        self.assertTrue(self.panel.isVisible())
        self.drain()

    def drain(self):
        for obj, done in ((self.panel, self.panel.poll), (self.window.files, self.window.files.finish_job)):
            for _ in range(10):
                if not obj.job:
                    break
                obj.job[0].exception(timeout=5)
                done()
            self.assertIsNone(obj.job)

    def send(self, message):
        self.panel.message.setPlainText(message)
        self.panel.submit()
        self.drain()
        return self.panel.history[-1]["content"]

    def test_chat(self):
        with patch.object(self.panel, "ask_provider") as provider, patch.object(
                self.panel, "confirm_action", return_value=True) as confirm, patch.object(
                    self.panel, "remote_action") as remote:
            reply = self.send(REQUEST)
            self.assertIn("проверены", reply)
            confirm.assert_called_once()
            self.assertIn("34;12", confirm.call_args.args[2])
            self.assertIn("NAME_CONFLICT", self.send(REQUEST))
            remote.assert_not_called()
            provider.assert_not_called()
        root = self.window.tree.topLevelItem(0)
        self.assertIn("Zomdberb.ini", [root.child(i).text(0).removeprefix("·   ") for i in range(root.childCount())])
        self.assertEqual((self.root / "servertest.ini").read_bytes(), self.original)
        self.assertIn(b"Public=false\nMaxPlayers=64\nMap=Muldraugh, KY\nMods=B;A\nWorkshopItems=34;12",
                      (self.root / "Zomdberb.ini").read_bytes())

    def test_manual(self):
        menu = FileMenu(self.window, self.window.tree.topLevelItem(0), "", True)
        with patch.object(menu, "ask", return_value="Manual"):
            menu.create_profile()
        self.drain()
        self.assertIn(b"PublicName=Manual", (self.root / "Manual.ini").read_bytes())

    def test_access(self):
        self.panel.mode.setCurrentIndex(1)
        self.assertIn("ACCESS_DENIED", self.send(REQUEST))
        self.panel.mode.setCurrentIndex(0)
        with patch.object(self.panel, "confirm_action", return_value=False):
            self.assertIn("отклонил", self.send(REQUEST))
        self.assertFalse((self.root / "Zomdberb.ini").exists())
        self.panel.mode.setCurrentIndex(2)
        with patch.object(self.panel, "confirm_action") as confirm:
            self.send("Создай сервер Other")
            confirm.assert_not_called()
        target = self.root / "Other.ini"
        original = target.read_bytes()
        reply = dict(action="sync_mods", argument="Other", text="servertest", reply="Готово")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", return_value=reply), patch.object(
                self.panel, "confirm_action", return_value=False) as confirm:
            self.send("Синхронизируй Other с servertest")
            confirm.assert_called_once()
            self.assertIn("B;A", confirm.call_args.args[2])
            self.assertEqual(target.read_bytes(), original)
            confirm.return_value = True
            self.send("Синхронизируй Other с servertest")
            self.assertIn(b"Mods=B;A\nWorkshopItems=34;12", target.read_bytes())
            self.assertEqual(next(self.root.glob("Other.ini.*.bak")).read_bytes(), original)

    def test_provider_dispatch_and_no_launch(self):
        self.panel.mode.setCurrentIndex(2)
        reply = dict(action="create_profile", argument="Other", text="servertest", reply="Готово")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", return_value=reply) as ask:
            self.assertIn("проверены", self.send("Подготовь профиль Other по модам из servertest.ini"))
            ask.assert_called_once()
            self.assertIn(b"Mods=B;A", (self.root / "Other.ini").read_bytes())
            ask.return_value = dict(reply, action="start", argument="", text="")
            self.assertIn("ACCESS_DENIED", self.send("Сделай новый сервер Test"))
            ask.return_value = dict(reply, action="invented")
            self.assertIn("UNSUPPORTED_ACTION", self.send("Ещё один"))
            ask.side_effect = TimeoutError("password=private")
            with self.assertLogs("serverdeck.assistant") as captured:
                self.assertIn("TIMEOUT", self.send("Покажи серверы"))
            self.assertIn("TimeoutError", str(captured.output))
            self.assertNotIn("private", str(captured.output) + self.panel.transcript.toPlainText())

    def test_config_stays_local(self):
        path = self.root / "servertest.ini"
        path.write_bytes(self.original + b"\nMaxPlayers=17\nPassword=private\nDiscordToken=private")
        reply = dict(action="profile_config", argument="servertest", text="", reply="")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", return_value=reply):
            self.send("Покажи конфигурацию сервера servertest")
        self.assertIn("MaxPlayers=17", self.panel.transcript.toPlainText())
        self.assertNotIn("private", self.panel.transcript.toPlainText())
        self.assertNotIn("MaxPlayers=17", str(self.panel.threads) + str(self.panel.history))

    def test_bulk_delete_needs_confirmation(self):
        self.panel.mode.setCurrentIndex(2)
        reply = dict(action="remove_mods", argument="servertest", text='{"Mods":["B","A"]}', reply="")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", return_value=reply), patch.object(
                self.panel, "confirm_action", return_value=False) as confirm:
            self.send("Удали моды B и A с сервера servertest")
            confirm.assert_called_once()
            self.assertIn("удалить · B; A", confirm.call_args.args[2])
        self.assertEqual((self.root / "servertest.ini").read_bytes(), self.original)

    def test_unrequested_write(self):
        self.panel.mode.setCurrentIndex(2)
        reply = dict(action="remove_mods", argument="servertest", text='{"Mods":["B"]}', reply="")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", return_value=reply), patch.object(
                self.panel, "confirm_action", return_value=False):
            self.send("Есть ли мод B на сервере servertest?")
        self.assertEqual((self.root / "servertest.ini").read_bytes(), self.original)

    def test_mode_changed_during_confirmation(self):
        def changed(*args):
            self.panel.mode.setCurrentIndex(1)
            return True

        with patch.object(self.panel, "confirm_action", side_effect=changed):
            self.send(REQUEST)
        self.assertFalse((self.root / "Zomdberb.ini").exists())

    def test_existing_diff_preserves_hidden_value(self):
        path = self.root / "servertest.ini"
        path.write_bytes(b"Password=private\nMaxPlayers=12")
        read = dict(action="read", argument="servertest.ini", text="", reply="")
        save = dict(read, action="save", text="Password=[скрыто]\nMaxPlayers=15")
        with patch("modes.zomboid.mc_client.qt_assistant.ask", side_effect=[read, save]):
            self.send("Исправь MaxPlayers")
        self.assertNotIn("private", str(self.panel.history))
        self.assertEqual(self.panel.change["after"], b"Password=private\nMaxPlayers=15")
        self.assertEqual(path.read_bytes(), b"Password=private\nMaxPlayers=12")
