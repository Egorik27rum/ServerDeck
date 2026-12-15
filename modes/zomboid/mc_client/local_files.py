"""Use the workspace's file operations against the selected local server folder."""

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from types import SimpleNamespace

from .sftp_files import ServerFiles


class LocalFiles(ServerFiles):
    transport = "Файлы"

    def __init__(self, directory, profile=None):
        root = Path(directory).resolve(strict=True)
        self.root = root
        self.name = root.name
        super().__init__(SimpleNamespace(profile=profile, host=str(root), directory=root.as_posix()))

    def open_files(self, **options):
        return nullcontext(LocalFilesystem(self.root))

    def config_root(self, sftp):
        return self.root.as_posix()

    def mod_root(self):
        if self.session.profile and self.session.profile.data:
            return Path(self.session.profile.data).resolve(strict=True)
        if self.root.name.casefold() == "server" and self.root.parent.name.casefold() == "zomboid":
            return self.root.parent
        return self.root

    def game_data_files(self):
        return LocalFiles(self.mod_root())

    def mod_manifests(self):
        if self.session.profile:
            return super().mod_manifests()
        from .assistant_mods import inspect

        root = self.mod_root()
        return inspect(LocalFilesystem(root), root.as_posix())

    @contextmanager
    def open_mods(self):
        root = self.mod_root()
        destination = root / "mods"
        destination.mkdir(exist_ok=True)
        if destination.is_symlink() or destination.is_junction():
            raise ValueError("Каталог mods является ссылкой.")
        yield LocalFilesystem(root), destination.as_posix()

    def log_tail(self):
        path = self.mod_root() / "server-console.txt"
        if self.root.name.casefold() == "server" and not path.exists():
            path = self.root.parent / "server-console.txt"
        try:
            if not path.is_file() or path.is_symlink():
                return ""
            with path.open("rb") as stream:
                stream.seek(max(0, stream.seek(0, os.SEEK_END) - 48_000))
                return stream.read(48_000).decode("utf-8", "replace")[-12_000:]
        except OSError:
            return ""


class LocalFilesystem:
    def __init__(self, root):
        self.root = root

    def path(self, value):
        path = Path(value)
        if os.name == "nt" and any(":" in part or part.endswith((" ", "."))
                                  or getattr(os.path, "isreserved", lambda p: Path(p).is_reserved())(part) for part in path.parts[1:]):
            raise ValueError("Недопустимый путь Windows.")
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Путь выходит за пределы каталога сервера.")
        return path

    def lstat(self, path):
        return self.path(path).lstat()

    def listdir_iter(self, path, *, read_aheads):
        for entry in self.path(path).iterdir():
            if entry.is_symlink() or entry.is_junction():
                continue
            attrs = entry.lstat()
            yield SimpleNamespace(filename=entry.name, st_mode=attrs.st_mode)

    def open(self, path, mode):
        return self.path(path).open("xb" if mode == "wx" else mode)

    def chmod(self, path, mode):
        self.path(path).chmod(mode)

    def mkdir(self, path):
        self.path(path).mkdir()

    def remove(self, path):
        self.path(path).unlink()

    def rmdir(self, path):
        self.path(path).rmdir()

    def rename(self, source, destination):
        source, destination = self.path(source), self.path(destination)
        if source.is_dir():
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(destination)
            source.rename(destination)
        else:
            os.link(source, destination)
            source.unlink()

    def posix_rename(self, source, destination):
        self.path(source).replace(self.path(destination))
