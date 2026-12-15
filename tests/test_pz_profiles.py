import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from modes.zomboid.mc_client import assistant, server_profiles as profiles
from modes.zomboid.mc_client.local_files import LocalFiles


class ProfileTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = LocalFiles(directory.name)
        self.source = self.root / "servertest.ini"
        self.original = b"\xef\xbb\xbfPublic=false\r\nMaxPlayers=2\r\n Mods = \\Z; \\A;\\Z;\r\nWorkshopItems=32; 14\r\n"
        self.source.write_bytes(self.original)

    def test_create(self):
        self.assertEqual(assistant.permission("full", "create_profile"), "allow")
        plan = profiles.prepare(self.files, "create_profile", "Zomdberb", "servertest.ini")
        self.assertFalse((self.root / "Zomdberb.ini").exists())
        result = profiles.commit(self.files, plan)
        self.assertIn("Zomdberb", result)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertIn(("Zomdberb.ini", False), self.files.list(""))
        self.assertEqual((self.root / "Zomdberb.ini").read_text(),
                         "# Project Zomboid Build 42\nPublicName=Zomdberb\nDefaultPort=16261\n"
                         "Public=false\nMaxPlayers=64\nMap=Muldraugh, KY\n"
                         "Mods= \\Z; \\A;\\Z;\nWorkshopItems=32; 14\n")

    def test_bad_api(self):
        with patch.object(assistant, "urlopen", return_value=io.BytesIO(b'{"output":[]}')):
            with self.assertRaisesRegex(ValueError, "API_ERROR"):
                assistant.ask("api", "test", "", [], Event())

    def test_compare_and_list(self):
        (self.root / "B.ini").write_bytes(b"Mods=X;\\Z\nWorkshopItems=32;33")
        self.assertIn("servertest.ini", profiles.query(self.files, "profiles", "", ""))
        out = profiles.query(self.files, "compare_mods", "servertest", "B")
        for expected in ("Общие · \\Z", "Только B.ini · X", "Общие · 32", "Только servertest.ini · 14"):
            self.assertIn(expected, out)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_add_remove(self):
        def run(action, **changes):
            plan = profiles.prepare(self.files, action, "servertest", json.dumps(changes))
            return profiles.commit(self.files, plan)
        run("add_mods", Mods=["X", "Y", "X"], WorkshopItems=["32", "42"])
        extended = self.source.read_bytes()
        self.assertIn(b"\\Z; \\A;\\Z;X;Y\r\nWorkshopItems=32; 14;42", extended)
        self.assertIn("Без изменений", run("add_mods", Mods=["X"]))
        self.assertIn("нет", run("remove_mods", Mods=["missing"]))
        run("remove_mods", Mods=["X", "Y"], WorkshopItems=["42"])
        self.assertIn(b"\\Z; \\A;\\Z\r\nWorkshopItems=32; 14", self.source.read_bytes())

    def test_copy(self):
        target = self.root / "B.ini"
        target.write_bytes(b"MaxPlayers=15\nMods=X;\\A\nWorkshopItems=32")
        profiles.commit(self.files, profiles.prepare(self.files, "merge_mods", "B", "servertest"))
        self.assertEqual(target.read_bytes(), b"MaxPlayers=15\nMods=X;\\A;\\Z\nWorkshopItems=32;14")
        plan = profiles.prepare(self.files, "sync_mods", "B", "servertest")
        self.assertTrue(plan.destructive)
        self.assertIn("X", plan.detail)
        profiles.commit(self.files, plan)
        self.assertEqual(target.read_bytes(), b"MaxPlayers=15\nMods= \\Z; \\A;\\Z;\nWorkshopItems=32; 14")
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_missing_and_invalid(self):
        for source, code in (("absent.ini", "FILE_NOT_FOUND"), ("../other.ini", "INVALID_DATA")):
            with self.assertRaisesRegex(ValueError, code):
                profiles.prepare(self.files, "create_profile", "New", source)
        for data in (b"Mods", b"Mods=X\nMods=Y", b"WorkshopItems=no", b"Mods=A;;B",
                     b"Mods=A\nWorkshopItems=0", b"Mods=\xff", b"Mods:bad", b"Mods=X\n=oops"):
            self.source.write_bytes(data)
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "INVALID_DATA"):
                profiles.prepare(self.files, "create_profile", "New", "servertest.ini")
            self.assertEqual(self.source.read_bytes(), data)
        self.assertFalse((self.root / "New.ini").exists())

    def test_empty_missing_large(self):
        for index, (data, warning) in enumerate((
            ("Mods=\nWorkshopItems=12", "Mods (0) = пусто"),
            ("Mods=A\nWorkshopItems= ", "WorkshopItems (0) = пусто"),
            ("Public=true", "Mods (0) = отсутствует"),
            ("Mods=A", "WorkshopItems (0) = отсутствует"),
            ("WorkshopItems=12", "Mods (0) = отсутствует"),
            ("Mods=" + ";".join("Mod"+str(i) for i in range(14000)), "Mods (14000)"),
        )):
            name = f"New{index}"
            self.source.write_bytes(data.encode())
            plan = profiles.prepare(self.files, "create_profile", name, "servertest")
            self.assertIn(warning, profiles.commit(self.files, plan))
            new = (self.root / (name + ".ini")).read_bytes()
            self.assertIn(b"Public=false", new)
            for line in data.splitlines():
                if not line.startswith("Public="):
                    self.assertIn(line.encode(), new)
            self.assertEqual(self.source.read_bytes(), data.encode())

    def test_conflicts(self):
        for name in ("../file", "dir/name", "CON", "nul.ini", "a.txt", "", "a\nb"):
            with self.assertRaisesRegex(ValueError, "INVALID_DATA"):
                profiles.create_profile(self.files, name)
        for name in ("SERVERTEST", "servertest.ini"):
            with self.assertRaisesRegex(ValueError, "NAME_CONFLICT"):
                profiles.create_profile(self.files, name)
        plan = profiles.prepare(self.files, "create_profile", "Z")
        (self.root / "Z_SandboxVars.lua").write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "NAME_CONFLICT"):
            profiles.commit(self.files, plan)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_stale_review(self):
        profiles.create_profile(self.files, "Other")
        plan = profiles.prepare(self.files, "sync_mods", "Other", "servertest")
        self.source.write_bytes(b"Mods=X")
        with self.assertRaisesRegex(ValueError, "Источник изменился"):
            profiles.commit(self.files, plan)
        self.source.write_bytes(self.original)
        target = self.root / "Other.ini"
        target.write_bytes(b"Mods=New")
        with self.assertRaisesRegex(ValueError, "Цель изменилась"):
            profiles.commit(self.files, plan)
        self.assertEqual(target.read_bytes(), b"Mods=New")

    def test_read_write_errors(self):
        for error, code in ((PermissionError(), "ACCESS_DENIED"), (TimeoutError(), "TIMEOUT"),
                            (ConnectionResetError(), "FILE_READ_ERROR")):
            with patch.object(self.files, "read", side_effect=error), self.assertRaisesRegex(ValueError, code):
                profiles.prepare(self.files, "create_profile", "Other", "servertest")
        plan = profiles.prepare(self.files, "create_profile", "Other", "servertest")
        with patch.object(self.files, "save", side_effect=OSError()), self.assertRaisesRegex(
                ValueError, "FILE_WRITE_ERROR"):
            profiles.commit(self.files, plan)
        self.assertFalse((self.root / "Other.ini").exists())
        profiles.commit(self.files, plan)

    def test_lost_ack_and_retry(self):
        plan = profiles.prepare(self.files, "create_profile", "Other", "servertest")
        save = self.files.save

        def lost(*args):
            save(*args)
            raise ConnectionResetError()

        with patch.object(self.files, "save", side_effect=lost), self.assertRaisesRegex(
                ValueError, "PARTIAL_FAILURE"):
            profiles.commit(self.files, plan)
        with self.assertRaisesRegex(ValueError, "NAME_CONFLICT"):
            profiles.prepare(self.files, "create_profile", "Other", "servertest")
        self.assertEqual((self.root / "Other.ini").read_bytes(), plan.data)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_short_write(self):
        plan = profiles.prepare(self.files, "create_profile", "Other", "servertest")
        save = self.files.save
        with patch.object(self.files, "save", side_effect=lambda n, s, d: save(n, s, d[:30])):
            with self.assertRaisesRegex(ValueError, "PARTIAL_FAILURE"):
                profiles.commit(self.files, plan)
        with self.assertRaisesRegex(ValueError, "NAME_CONFLICT"):
            profiles.commit(self.files, plan)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_invalid_args(self):
        for arg in ("{}", "[]", "bad", '{"Mods":"X"}', '{"Mods":["X;Y"]}', '{"Mods":["X\\nY"]}',
                    '{"WorkshopItems":[123]}', '{"Mods":["X"],"Map":["M"]}', '{"Mods":["X"],"Mods":["Y"]}'):
            with self.subTest(arg=arg), self.assertRaisesRegex(ValueError, "INVALID_DATA"):
                assistant.validate("add_mods", "A", arg)

    def test_existing_profile_after_interrupted_setup(self):
        target = self.root / "New.ini"
        profiles.create_profile(self.files, "New")
        template = target.read_bytes()
        plan = profiles.prepare(self.files, "merge_mods", "New", "servertest")
        save = self.files.save

        def fail_target(path, *args):
            if path == "New.ini":
                raise OSError("disk full")
            return save(path, *args)

        with patch.object(self.files, "save", side_effect=fail_target):
            with self.assertRaisesRegex(ValueError, "PARTIAL_FAILURE.*bak"):
                profiles.commit(self.files, plan)
        self.assertEqual(target.read_bytes(), template)
        with self.assertRaisesRegex(ValueError, "NAME_CONFLICT.*отличается"):
            profiles.prepare(self.files, "create_profile", "New", "servertest")
        profiles.commit(self.files, profiles.prepare(self.files, "merge_mods", "New", "servertest"))
        self.assertIn(b"Mods=\\Z;\\A", target.read_bytes())
        self.assertEqual(self.source.read_bytes(), self.original)
