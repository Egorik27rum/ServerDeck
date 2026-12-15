import io
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from mc_client.sftp_files import ServerFiles, Snapshot, TextFile, VersionConflict
except ModuleNotFoundError as error:
    if error.name != "paramiko":
        raise
    ServerFiles = None


@unittest.skipIf(ServerFiles is None, "Install the Qt requirements to test SFTP")
class ServerFilesTest(unittest.TestCase):
    def setUp(self):
        self.target = "/home/Zomboid/Server/servertest.ini"
        self.original = b"max-players=12\n"
        self.mode = stat.S_IFREG | 0o640
        self.client = MemorySftp(self.target, self.original, self.mode)
        self.files = ServerFiles(object())

        @contextmanager
        def local_sftp(_session, **options):
            yield self.client

        replacement = patch("mc_client.sftp_files.open_sftp", local_sftp)
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_truncated_staging_never_replaces_config(self):
        self.client.truncate = True
        with self.assertRaises(OSError):
            self.files.save("servertest.ini", Snapshot(self.original, self.mode), b"Mods=B;A\n")
        self.assertEqual(self.client.contents, {self.target: self.original})

    def test_create_profile_via_sftp(self):
        from mc_client.server_profiles import prepare, commit
        data = b"Public=true\nMods=B;A\nWorkshopItems=34;12"
        self.client.contents[self.target] = data
        plan = prepare(self.files, "create_profile", "Zomdberb", "servertest.ini")
        commit(self.files, plan)
        self.assertEqual(self.client.contents[self.target], data)
        self.assertIn(b"Public=false", self.client.contents["/home/Zomboid/Server/Zomdberb.ini"])
        self.assertIn(b"Mods=B;A\nWorkshopItems=34;12", plan.data)

    def test_conflict_after_upload_keeps_server_version_and_removes_staging_file(self):
        self.client.change_during_upload = b"max-players=18\n"

        with self.assertRaises(VersionConflict) as raised:
            self.files.save("servertest.ini", Snapshot(self.original, self.mode), b"max-players=16\n")

        self.assertEqual(raised.exception.snapshot.data, b"max-players=18\n")
        self.check_backup()
        self.assertEqual(self.client.contents, {self.target: b"max-players=18\n"})

    def check_backup(self):
        backup, = [name for name in self.client.contents if name.endswith(".bak")]
        self.assertEqual(self.client.contents.pop(backup), self.original)
        self.assertEqual(stat.S_IMODE(self.client.modes[backup]), 0o600)

    def test_save_uses_atomic_replace_and_preserves_mode(self):
        saved = self.files.save("servertest.ini", Snapshot(self.original, self.mode), b"x=1\n")

        self.assertEqual(saved, Snapshot(b"x=1\n", self.mode))
        self.check_backup()
        self.assertEqual(self.client.contents, {self.target: b"x=1\n"})
        self.assertEqual(self.client.modes[self.target], self.mode)

    def test_duplicate_refuses_to_replace_destination_and_cleans_staging(self):
        target = "/home/Zomboid/Server/copy.txt"
        self.files.duplicate("servertest.ini", "copy.txt")
        self.assertEqual(self.client.contents[target], self.original)
        self.client.contents[target] = b"keep me"
        with self.assertRaises(FileExistsError):
            self.files.duplicate("servertest.ini", "copy.txt")
        self.assertEqual(self.client.contents, {self.target: self.original, target: b"keep me"})

    def test_download_and_delete_keeps_remote_if_installing_local_copy_fails(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "copy.txt"
            with patch("mc_client.sftp_files.os.replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    self.files.download_and_delete("servertest.ini", target)
            self.assertEqual(self.client.contents[self.target], self.original)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.files.download_and_delete("servertest.ini", target)
            self.assertEqual(target.read_bytes(), self.original)
            self.assertNotIn(self.target, self.client.contents)

    def test_utf8_bom_crlf_and_final_newline_round_trip(self):
        data = "\ufeffmotd=Привет\r\n\r\n".encode()
        text = TextFile.from_snapshot(Snapshot(data, self.mode))
        self.assertEqual(text.text, "motd=Привет\n\n")
        self.assertEqual(text.encode(text.text), data)

    def test_mixed_newlines_rejected(self):
        with self.assertRaises(ValueError):
            TextFile.from_snapshot(Snapshot(b"x=1\r\ny=2\n", self.mode))


class MemorySftp:
    def __init__(self, path, data, mode):
        self.target = path
        self.contents = {path: data}
        self.modes = {path: mode}
        self.change_during_upload = None

    def listdir_iter(self, path, *, read_aheads):
        for name in self.contents:
            yield SimpleNamespace(filename=name.rsplit("/", 1)[1], st_mode=self.modes[name])

    def normalize(self, path):
        return "/home"

    def lstat(self, path):
        if path == "/home/Zomboid/Server":
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700)
        if path not in self.contents:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_mode=self.modes[path], st_size=len(self.contents[path]),
                               st_mtime=1, st_uid=2, st_gid=3)

    @contextmanager
    def open(self, path, mode):
        if mode == "rb":
            yield io.BytesIO(self.contents[path])
        else:
            assert mode == "wx" and path not in self.contents
            self.contents[path] = b""
            with io.BytesIO() as pending:
                yield pending
                self.contents[path] = pending.getvalue()[:1] if getattr(self, "truncate", False) else pending.getvalue()
            if self.change_during_upload is not None:
                self.contents[self.target] = self.change_during_upload

    def chmod(self, path, permissions):
        self.modes[path] = stat.S_IFREG | permissions

    def rename(self, source, target):
        if target in self.contents:
            raise FileExistsError(target)
        self.posix_rename(source, target)

    def posix_rename(self, source, target):
        self.contents[target] = self.contents.pop(source)
        self.modes[target] = self.modes.pop(source)

    def remove(self, path):
        if path not in self.contents:
            raise FileNotFoundError(path)
        del self.contents[path]
        del self.modes[path]
