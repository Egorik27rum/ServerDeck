"""SFTP file operations over the same system OpenSSH used by the console."""

from contextlib import contextmanager, suppress
from collections import deque
from dataclasses import dataclass
import codecs
import os
import posixpath
import shutil
import stat
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from threading import Timer
from uuid import uuid4

from paramiko import SFTPClient, SSHException
from paramiko.sftp import SFTPError

from .file_preview import FilePreview, MAX_BYTES, copy_limited
from .ssh import ssh_options


MAX_FILE_SIZE = 2 * 1024 * 1024
REQUEST_TIMEOUT = 30


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    mode: int


@dataclass(frozen=True)
class TextFile:
    text: str
    newline: str
    bom: bool

    @classmethod
    def from_snapshot(cls, snapshot):
        try:
            text = snapshot.data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Редактор открывает только текстовые файлы UTF-8.") from error
        lf_text = text.replace("\r\n", "\n")
        if ("\r" in lf_text or ("\r\n" in text and "\n" in text.replace("\r\n", ""))
                or any(character in text for character in ("\0", "\u2028", "\u2029"))):
            raise ValueError("Формат файла не поддерживается. Нужен текст UTF-8 с LF или CRLF.")
        return cls(lf_text, "\r\n" if "\r\n" in text else "\n", snapshot.data.startswith(codecs.BOM_UTF8))

    def encode(self, text):
        if "\0" in text or "\r" in text:
            raise ValueError("Текст содержит неподдерживаемые символы.")
        data = text.replace("\n", self.newline).encode("utf-8-sig" if self.bom else "utf-8")
        if len(data) > MAX_FILE_SIZE:
            raise ValueError("Размер текстового файла превышает 2 МиБ.")
        return data


class MissingFile(ValueError):
    """The requested file was absent at snapshot time."""


class VersionConflict(Exception):
    def __init__(self, snapshot):
        super().__init__("Файл изменился на сервере.")
        self.snapshot = snapshot


class ProcessChannel:
    """Adapt binary OpenSSH pipes to Paramiko's SFTP channel interface."""

    def __init__(self, child):
        self.child = child

    def send(self, data):
        count = self.child.stdin.write(data)
        self.child.stdin.flush()
        return count

    def recv(self, size):
        return self.child.stdout.read(size)

    def close(self):
        self.child.stdin.close()

    def get_name(self):
        return "OpenSSH sftp"


@contextmanager
def open_sftp(session, *, timeout_seconds=REQUEST_TIMEOUT):
    options = session.options() if hasattr(session, "options") else ssh_options(session.host)
    args = options + ["-s", session.host, "sftp"]
    with TemporaryFile() as errors:
        with session.open_process(args, stdin=subprocess.PIPE, stderr=errors) as child:
            expired = False

            def cancel():
                nonlocal expired
                expired = True
                with suppress(ProcessLookupError):
                    child.kill()

            timeout = Timer(timeout_seconds, cancel)
            timeout.daemon = True
            timeout.start()
            channel = ProcessChannel(child)
            try:
                client = SFTPClient(channel)
                try:
                    yield client
                finally:
                    with suppress(OSError):
                        client.close()
            except (OSError, EOFError, SSHException, SFTPError) as error:
                if expired:
                    raise RuntimeError("Истекло время операции SFTP.") from error
                errors.seek(0)
                detail = errors.read(4096).decode("utf-8", "replace").strip()
                raise RuntimeError(detail or str(error) or "Соединение SFTP закрыто.") from error
            finally:
                with suppress(OSError):
                    channel.close()
                try:
                    child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        child.kill()
                timeout.cancel()


class ServerFiles:
    def __init__(self, session):
        self.session = session

    def open_files(self, **options):
        return open_sftp(self.session, **options)

    def list(self, directory):
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, directory, directory=True)
            entries = self.entries(sftp, remote)
            return sorted(entries, key=lambda entry: (not entry[1], entry[0].casefold(), entry[0]))

    @staticmethod
    def entries(sftp, directory):
        for item in sftp.listdir_iter(directory, read_aheads=1):
            name, mode = item.filename, item.st_mode or 0
            if (name in (".", "..") or "/" in name or "\\" in name
                    or name.startswith(".mc-client-")):
                continue
            if stat.S_ISDIR(mode) or stat.S_ISREG(mode):
                yield name, stat.S_ISDIR(mode)

    def search(self, query):
        matches = []
        folders = deque([""])
        scanned = 0
        incomplete = False
        needle = query.casefold()
        with self.open_files() as sftp:
            root = self.remote_path(sftp, "", directory=True)
            while folders and scanned < 300:
                folder = folders.popleft()
                directory = posixpath.join(root, folder) if folder else root
                scanned += 1
                try:
                    if not stat.S_ISDIR(sftp.lstat(directory).st_mode or 0):
                        continue
                    for name, is_folder in self.entries(sftp, directory):
                        path = posixpath.join(folder, name)
                        if is_folder and len(folders) < 300:
                            folders.append(path)
                        elif is_folder:
                            incomplete = True
                        elif needle in path.casefold():
                            if len(matches) == 200:
                                return sorted(matches, key=str.casefold), True
                            matches.append(path)
                except (PermissionError, FileNotFoundError):
                    if not folder:
                        raise
                    incomplete = True
        return sorted(matches, key=str.casefold), incomplete or bool(folders)

    def read(self, path):
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path)
            snapshot = self.snapshot(sftp, remote)
            if snapshot is None:
                raise MissingFile("Файл удалён с сервера.")
            return snapshot, TextFile.from_snapshot(snapshot)

    def read_previewable(self, path, *, archive=False):
        preview = None
        try:
            with self.open_files(timeout_seconds=1200) as sftp:
                remote = self.remote_path(sftp, path)
                attrs = self.regular_file(sftp, remote)
                if attrs.st_size is not None and attrs.st_size > MAX_BYTES:
                    raise ValueError("Размер файла превышает 1 ГиБ.")
                with sftp.open(remote, "rb") as source:
                    initial = b""
                    if not archive and (attrs.st_size is None or attrs.st_size <= MAX_FILE_SIZE):
                        initial = source.read(MAX_FILE_SIZE + 1)
                        if len(initial) <= MAX_FILE_SIZE:
                            snapshot = Snapshot(initial, attrs.st_mode)
                            return snapshot, TextFile.from_snapshot(snapshot)
                    preview = FilePreview()
                    with preview.download.open("xb") as target:
                        copy_limited(source, target, MAX_BYTES, initial)
            if archive:
                preview.unpack(path)
            return preview
        except BaseException:
            if preview is not None:
                preview.close()
            raise

    @staticmethod
    def regular_file(sftp, remote):
        attrs = sftp.lstat(remote)
        if not stat.S_ISREG(attrs.st_mode or 0):
            raise ValueError("Можно выбрать только обычный файл сервера.")
        return attrs

    def download_and_delete(self, path, destination):
        self.download(path, destination, remove=True)

    def download(self, path, destination, *, remove=False):
        destination = Path(destination)
        temporary = None
        try:
            with self.open_files(timeout_seconds=1200) as sftp:
                remote = self.remote_path(sftp, path)
                before = self.regular_file(sftp, remote)
                with NamedTemporaryFile(dir=destination.parent, delete=False) as target:
                    temporary = Path(target.name)
                    with sftp.open(remote, "rb") as source:
                        shutil.copyfileobj(source, target, 128 * 1024)
                os.replace(temporary, destination)
                if remove:
                    after = self.regular_file(sftp, remote)
                    fields = ("st_size", "st_mtime", "st_mode", "st_uid", "st_gid")
                    if any(getattr(before, field) != getattr(after, field) for field in fields):
                        raise ValueError("Копия сохранена. Файл на сервере изменился и остался на месте.")
                    sftp.remove(remote)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def upload(self, source, destination):
        with Path(source).open("rb") as local, self.open_files(timeout_seconds=1200) as sftp:
            remote = self.remote_path(sftp, destination)
            self.publish_file(sftp, remote, local)

    def duplicate(self, path, destination):
        with self.open_files(timeout_seconds=1200) as sftp:
            source = self.remote_path(sftp, path)
            attrs = self.regular_file(sftp, source)
            remote = self.remote_path(sftp, destination)
            with sftp.open(source, "rb") as incoming:
                self.publish_file(sftp, remote, incoming, stat.S_IMODE(attrs.st_mode) & 0o777)

    @staticmethod
    def publish_file(sftp, destination, source, mode=0o600):
        temporary = posixpath.join(posixpath.dirname(destination), ".mc-client-" + uuid4().hex)
        created = False
        try:
            with sftp.open(temporary, "wx") as pending:
                created = True
                sftp.chmod(temporary, 0o600)
                if source is not None:
                    shutil.copyfileobj(source, pending, 128 * 1024)
            sftp.chmod(temporary, mode)
            sftp.rename(temporary, destination)
        finally:
            if created:
                with suppress(OSError, EOFError, SSHException, SFTPError):
                    sftp.remove(temporary)

    def create(self, path, *, directory):
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path)
            if directory:
                sftp.mkdir(remote)
            else:
                self.publish_file(sftp, remote, None)

    def move(self, path, destination):
        with self.open_files() as sftp:
            source = self.remote_path(sftp, path)
            self.regular_file(sftp, source)
            target = self.remote_path(sftp, destination)
            sftp.rename(source, target)

    def delete(self, path):
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path)
            self.regular_file(sftp, remote)
            sftp.remove(remote)

    def properties(self, path, *, directory=False):
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path, directory=directory)
            return sftp.lstat(remote) if directory else self.regular_file(sftp, remote)

    def change_permissions(self, path, mode, *, directory=False):
        if not 0 <= mode <= 0o7777:
            raise ValueError("Укажите права доступа от 000 до 7777.")
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path, directory=directory)
            if not directory:
                self.regular_file(sftp, remote)
            sftp.chmod(remote, mode)

    def save(self, path, expected, data):
        if len(data) > MAX_FILE_SIZE:
            raise ValueError("Размер текстового файла превышает 2 МиБ.")
        with self.open_files() as sftp:
            remote = self.remote_path(sftp, path)
            current = self.snapshot(sftp, remote)
            if current != expected:
                raise VersionConflict(current)
            mode = stat.S_IMODE(expected.mode) if expected is not None else 0o600
            temporary = posixpath.join(posixpath.dirname(remote), ".mc-client-" + uuid4().hex)
            created = False
            try:
                with sftp.open(temporary, "wx") as pending:
                    created = True
                    sftp.chmod(temporary, 0o600)
                    pending.write(data)
                staged = self.snapshot(sftp, temporary)
                if staged is None or staged.data != data:
                    raise OSError("Временная копия повреждена. Исходный файл сохранён.")
                if expected and path.lower().endswith((".ini", ".lua")):
                    backup = remote + "." + uuid4().hex[:12] + ".bak"
                    with sftp.open(backup, "wx") as copy:
                        sftp.chmod(backup, 0o600)
                        copy.write(expected.data)
                    verified = self.snapshot(sftp, backup)
                    if verified is None or verified.data != expected.data:
                        sftp.remove(backup)
                        raise OSError("Не удалось проверить резервную копию. Сохранение отменено.")
                sftp.chmod(temporary, mode)
                current = self.snapshot(sftp, remote)
                if current != expected:
                    raise VersionConflict(current)
                # SFTP has no compare-and-rename operation. This check is immediately
                # before publication, and OpenSSH replaces the file atomically.
                if expected is None:
                    sftp.rename(temporary, remote)
                else:
                    sftp.posix_rename(temporary, remote)
            finally:
                if created:
                    with suppress(OSError, EOFError, SSHException, SFTPError):
                        sftp.remove(temporary)
            return Snapshot(data, stat.S_IFREG | mode)

    @staticmethod
    def snapshot(sftp, remote):
        try:
            attrs = ServerFiles.regular_file(sftp, remote)
            if attrs.st_size is not None and attrs.st_size > MAX_FILE_SIZE:
                raise ValueError("Размер текстового файла превышает 2 МиБ.")
            with sftp.open(remote, "rb") as source:
                data = source.read(MAX_FILE_SIZE + 1)
        except FileNotFoundError:
            return None
        if len(data) > MAX_FILE_SIZE:
            raise ValueError("Размер текстового файла превышает 2 МиБ.")
        return Snapshot(data, attrs.st_mode)

    def remote_path(self, sftp, path, *, directory=False):
        parts = path.split("/") if path else []
        if any(part in ("", ".", "..") or "\\" in part or "\0" in part
               or part.startswith(".mc-client-") for part in parts):
            raise ValueError("Недопустимый путь к файлу сервера.")
        if not directory and not parts:
            raise ValueError("Выберите файл сервера.")
        remote = self.config_root(sftp)
        parents = parts if directory else parts[:-1]
        for part in ["", *parents]:
            remote = posixpath.join(remote, part) if part else remote
            if not stat.S_ISDIR(sftp.lstat(remote).st_mode or 0):
                raise ValueError("Папка сервера недоступна или является символической ссылкой.")
        return posixpath.join(remote, parts[-1]) if not directory else remote

    def config_root(self, sftp):
        return getattr(getattr(self.session, "profile", None), "config", "") or posixpath.join(self.data_root(sftp), "Server")

    def data_root(self, sftp):
        return getattr(getattr(self.session, "profile", None), "data", "") or posixpath.join(sftp.normalize("."), "Zomboid")

    def log_tail(self):
        with self.open_files() as sftp:
            config = self.remote_path(sftp, "", directory=True)
            parent = self.data_root(sftp)
            if not stat.S_ISDIR(sftp.lstat(parent).st_mode or 0):
                raise ValueError("Каталог журнала является символической ссылкой.")
            path = posixpath.join(parent, "server-console.txt")
            try:
                attrs = self.regular_file(sftp, path)
                with sftp.open(path, "rb") as stream:
                    stream.seek(max(0, (attrs.st_size or 0) - 48_000))
                    return stream.read(48_000).decode("utf-8", "replace")[-12_000:]
            except FileNotFoundError:
                return ""

    def mod_manifests(self):
        if getattr(self.session, "profile", None):
            from .environment import inventory
            return inventory(self)
        from .assistant_mods import inspect

        with self.open_files() as sftp:
            config = self.remote_path(sftp, "", directory=True)
            return inspect(sftp, posixpath.dirname(config))

    @contextmanager
    def open_mods(self):
        with self.open_files(timeout_seconds=1200) as sftp:
            config = self.remote_path(sftp, "", directory=True)
            root = self.data_root(sftp)
            if not stat.S_ISDIR(sftp.lstat(root).st_mode or 0):
                raise ValueError("Каталог Zomboid недоступен или является ссылкой.")
            destination = posixpath.join(root, "mods")
            try:
                attrs = sftp.lstat(destination)
            except FileNotFoundError:
                sftp.mkdir(destination)
            else:
                if not stat.S_ISDIR(attrs.st_mode or 0):
                    raise ValueError("Каталог mods недоступен или является ссылкой.")
            yield sftp, destination

    def game_data_files(self):
        return GameDataFiles(self.session)


class GameDataFiles(ServerFiles):
    """Use the game data root for explicit save and mod exports."""

    def config_root(self, sftp):
        return self.data_root(sftp)
