"""Profile-scoped file operations shared by both assistants."""

from fnmatch import fnmatchcase
import hashlib
from itertools import islice
import os
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


QUERIES = {
    "tree": "Список файлов",
    "find": "Поиск по именам",
    "file_info": "Сведения о файле",
    "checksum": "Контрольная сумма SHA-256",
    "tail": "Последние строки журнала",
    "backups": "Список резервных копий",
}
BACKUP_SUFFIX = re.compile(r"\.[0-9a-f]{12}\.bak$")
MAX_HASH_BYTES = 512 * 1024**2
ISSUES = re.compile(r"exception|\berror\b|\bfatal\b|crash|outofmemory|failed|missing depend", re.I)


def write_backup(files, filename, data):
    destination = f"{filename}.{uuid4().hex[:12]}.bak"
    files.save(destination, None, data)
    return destination


def profile_path(value, *, root=False):
    if not value and root:
        return ""
    if (not value or len(value) > 400 or not value.isprintable()
            or any(char in value for char in "\\:|")
            or any(not part or part.startswith(".") or part.endswith(".")
                   for part in value.split("/"))):
        raise ValueError("Укажите относительный путь к файлу или каталогу профиля.")
    return value


def backup_target(backup):
    profile_path(backup)
    match = BACKUP_SUFFIX.search(backup)
    if not match:
        raise ValueError("Укажите имя .bak из списка резервных копий ассистента.")
    return backup[:match.start()]


def entries(files, fs, directory, *, maximum):
    path = files.remote_path(fs, directory, directory=True)
    for index, entry in enumerate(islice(fs.listdir_iter(path, read_aheads=1), maximum + 1)):
        if index == maximum:
            raise ValueError(f"В каталоге более {maximum} объектов. Выберите более узкую папку.")
        try:
            name = profile_path(entry.filename)
            if "/" in name:
                continue
        except ValueError:
            continue
        if stat.S_ISDIR(entry.st_mode or 0) or stat.S_ISREG(entry.st_mode or 0):
            yield name, stat.S_ISDIR(entry.st_mode or 0)


def walk(files, fs, root, *, depth, complete=False):
    folders = [(root, depth)]
    count = 0
    while folders:
        directory, level = folders.pop()
        for name, folder in entries(files, fs, directory, maximum=3000 if complete else 600):
            relative = f"{directory}/{name}" if directory else name
            count += 1
            if count > 3000:
                raise ValueError("Слишком много объектов. Выберите более узкий каталог.")
            yield relative, folder
            if folder and level:
                folders.append((relative, level - 1))
            elif folder and complete:
                raise ValueError("Вложенность каталогов превышает предел архивации.")


def checksum(fs, path, size):
    if size > MAX_HASH_BYTES:
        raise ValueError("Вычисление SHA-256 доступно для файлов до 512 МиБ.")
    digest = hashlib.sha256()
    remaining = MAX_HASH_BYTES
    with fs.open(path, "rb") as stream:
        while chunk := stream.read(1024**2):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError("Файл вырос во время чтения.")
            digest.update(chunk)
    return digest.hexdigest()


def query(files, action, argument, validate_config):
    directory, pattern = argument, ""
    if action == "find":
        directory, separator, pattern = argument.partition("|")
        if not separator or not pattern or len(pattern) > 120 or not pattern.isprintable():
            raise ValueError("Укажите каталог|шаблон, например logs|*.log.")
    path = profile_path(directory, root=action in {"tree", "find"})
    with files.open_files() as fs:
        if action in {"tree", "find", "backups"}:
            if action == "backups":
                validate_config(path)
                path, prefix = str(PurePosixPath(path).parent), PurePosixPath(path).name
                path = "" if path == "." else path
                listing = (name for name, folder in walk(files, fs, path, depth=0)
                           if not folder and PurePosixPath(name).name.startswith(prefix + ".")
                           and BACKUP_SUFFIX.search(name)
                           and PurePosixPath(backup_target(name)).name == prefix)
            else:
                listing = (name + ("/" if folder else "") for name, folder in walk(
                    files, fs, path, depth=3 if action == "find" else 0)
                    if not pattern or fnmatchcase(PurePosixPath(name).name.casefold(), pattern.casefold()))
            rows = list(islice(listing, 121))
            if len(rows) == 121:
                rows[120] = "Показаны первые 120 совпадений."
            return "\n".join(rows) or "Совпадений нет."
        remote = files.remote_path(fs, path)
        attrs = files.regular_file(fs, remote)
        size = attrs.st_size or 0
        if action == "file_info":
            return f"{path}\nРазмер: {size} байт\nПрава: {stat.S_IMODE(attrs.st_mode):04o}"
        if action == "checksum":
            return f"{checksum(fs, remote, size)}  {path}"
        if (PurePosixPath(path).suffix.lower() not in {".log", ".txt"}
                or not (path == "server-console.txt" or path.startswith(("logs/", "crash-reports/", "Logs/")))):
            raise ValueError("Для tail выберите журнал .log или .txt.")
        with fs.open(remote, "rb") as source:
            source.seek(max(0, size - 12000))
            return source.read(12000).decode("utf-8", "replace")


def diagnose(log):
    lines = [line[:420] for line in log.splitlines() if ISSUES.search(line)]
    if not lines:
        return "В просмотренном фрагменте журнала нет строк с типичными признаками ошибок."
    return "Строки, которые стоит проверить:\n" + "\n".join(lines[-20:])


def archive(files, directory, destination, cancel):
    """Build a bounded ZIP locally and publish it only after the archive closes."""
    directory = profile_path(directory)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Архив с таким именем уже существует.")
    limit = 2 * 1024**3
    with NamedTemporaryFile(dir=destination.parent, prefix=".serverdeck-", suffix=".zip",
                            delete=False) as pending:
        temporary = Path(pending.name)
    try:
        count = 0
        with files.open_files(timeout_seconds=1200) as fs, ZipFile(temporary, "w", ZIP_DEFLATED) as output:
            for path, folder in walk(files, fs, directory, depth=30, complete=True):
                if cancel.is_set():
                    raise ValueError("Архивация отменена.")
                if folder:
                    output.mkdir(path)
                    continue
                remote = files.remote_path(fs, path)
                files.regular_file(fs, remote)
                with fs.open(remote, "rb") as source, output.open(path, "w", force_zip64=True) as entry:
                    while data := source.read(1024**2):
                        limit -= len(data)
                        if limit < 0 or cancel.is_set():
                            raise ValueError("Архивация отменена или данные превышают 2 ГиБ.")
                        entry.write(data)
                count += 1
        if cancel.is_set():
            raise ValueError("Архивация отменена.")
        os.link(temporary, destination)
        return f"Архив сохранён: {destination.name}. Файлов: {count}."
    finally:
        temporary.unlink(missing_ok=True)
