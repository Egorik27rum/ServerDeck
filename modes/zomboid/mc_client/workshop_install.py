"""Install explicitly configured Workshop mods through the profile's file transport."""

from contextlib import suppress
from dataclasses import dataclass
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from .assistant_mods import version
from .host_tools import host_command

APP_ID = "108600"
INI_NAME = re.compile(r"[\w .-]+\.ini", re.IGNORECASE)
WORKSHOP_ID = re.compile(r"[1-9][0-9]{0,19}")
INSTALL = re.compile(r"^(?:пожалуйста[, ]+)?(?:(?:прочитай|read)\s+`?[a-z0-9_-]+\.ini`?\s+(?:и|and)\s+)?"
                     r"(?:установи(?:те)?\s+моды|install\s+(?:the\s+)?mods)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Plan:
    filename: str
    snapshot: object
    packages: tuple
    mods: tuple
    build: str
    missing: tuple


def install_request(text):
    text = " ".join(text.split())
    if text.lower().startswith("/install-mods "):
        name = text.split(maxsplit=1)[1]
        return name if INI_NAME.fullmatch(name) else None
    if not INSTALL.match(text):
        return None
    names = {match[0] for match in re.finditer(r"(?<![\w/\\.-])[\w-]+\.ini\b", text, re.IGNORECASE)}
    if len(names) == 1:
        name = next(iter(names))
        return name if INI_NAME.fullmatch(name) else None
    return None


def read_plan(files, filename):
    if not INI_NAME.fullmatch(filename):
        raise ValueError("Укажите INI сервера.")
    snapshot, ini = files.read(filename)
    if len(snapshot.data) > 65536:
        raise ValueError("INI больше 64 КиБ.")
    options = {}
    for line in ini.text.splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if sep and key in {"Mods", "WorkshopItems"}:
            if key in options:
                raise ValueError(f"{filename} содержит несколько строк {key}.")
            options[key] = tuple(dict.fromkeys(item.strip() for item in value.split(";") if item.strip()))
    packages = options.get("WorkshopItems", ())
    mods = tuple(dict.fromkeys(name.lstrip("\\") for name in options.get("Mods", ())))
    if any("{" in name or "}" in name for name in mods):
        raise ValueError("Исправьте Mods: нужны Mod ID через ; без фигурных скобок.")
    if not mods:
        raise ValueError(f"В {filename} поле Mods пустое.")
    if len(packages) > 200 or any(not WORKSHOP_ID.fullmatch(item) or int(item) >= 2**64 for item in packages):
        raise ValueError("WorkshopItems должен содержать до 200 числовых идентификаторов Steam.")
    build, existing = files.mod_manifests()
    missing = tuple(item for item in mods if item not in existing)
    if missing and not packages:
        raise ValueError("Нет WorkshopItems для отсутствующих модов: " + ", ".join(missing))
    return Plan(filename, snapshot, packages, mods, build, missing)


def workshop_locations():
    steam_roots = [Path.home() / ".steam/steam", Path.home() / ".local/share/Steam"]
    if os.name == "nt":
        import winreg

        with suppress(OSError):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam_roots.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        if directory := os.environ.get("ProgramFiles(x86)"):
            steam_roots.append(Path(directory) / "Steam")
    for root in steam_roots.copy():
        with suppress(OSError):
            library_file = root / "steamapps/libraryfolders.vdf"
            if library_file.stat().st_size <= 1024 * 1024:
                for value in re.findall(r'"path"\s+"([^"]+)"', library_file.read_text(encoding="utf-8-sig")):
                    stem = Path(value.replace("\\\\", "\\"))
                    if stem.is_absolute():
                        steam_roots.append(stem)
    return list(dict.fromkeys(root / "steamapps/workshop/content" / APP_ID for root in steam_roots))


def find_package(roots, item):
    return next((root / item for root in roots
                 if regular_directory(root / item) and regular_directory(root / item / "mods")), None)


def source_packages(items, scratch, cancel):
    roots = workshop_locations()
    executable = shutil.which("steamcmd")
    if executable:
        roots += [Path(executable).resolve().parent / "steamapps/workshop/content" / APP_ID]
    sources = {item: find_package(roots, item) for item in items}
    missing = [item for item in items if sources[item] is None]
    if not missing:
        return sources
    if not executable:
        raise ValueError("На компьютере нет файлов Workshop для " + ", ".join(missing)
                         + ". Подпишитесь на эти моды в Steam или добавьте SteamCMD в PATH, затем повторите запрос.")
    args = [executable, "+force_install_dir", str(scratch), "+login", "anonymous"]
    for item in missing:
        args += ["+workshop_download_item", APP_ID, item, "validate"]
    with subprocess.Popen(host_command(*args, "+quit", directory=str(scratch)), cwd=scratch,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        for _ in range(600):
            if cancel.is_set():
                process.kill()
                raise ValueError("Установка отменена.")
            try:
                process.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                continue
        else:
            process.kill()
            raise ValueError("SteamCMD не завершил загрузку за 10 минут.")
    roots.insert(0, scratch / "steamapps/workshop/content" / APP_ID)
    for item in missing:
        sources[item] = find_package(roots, item)
    if unavailable := [item for item in missing if sources[item] is None]:
        raise ValueError("SteamCMD не загрузил WorkshopItems: " + ", ".join(unavailable)
                         + ". Проверьте доступность этих публикаций в Steam.")
    return sources


def regular_directory(path):
    return path.is_dir() and not path.is_symlink() and not path.is_junction()


def mod_fields(folder, build):
    variants = [path for path in folder.iterdir() if regular_directory(path) and version(path.name)
                and (not build or version(path.name) <= version(build))]
    for path in [*sorted(variants, key=lambda path: version(path.name), reverse=True), folder / "common", folder]:
        if not regular_directory(path):
            continue
        manifest = path / "mod.info"
        if not manifest.is_file() or manifest.is_symlink() or manifest.stat().st_size > 65536:
            continue
        result = {}
        for line in manifest.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            key, separator, value = line.partition("=")
            if separator:
                result[key.strip()] = value.strip()
        identifier = result.get("id", "").strip().lstrip("\\")
        if identifier:
            return identifier, result
    return "", {}


def selected_folders(plan, sources):
    available = {}
    for package in sources.values():
        for folder in (package / "mods").iterdir():
            if not regular_directory(folder):
                continue
            identifier, fields = mod_fields(folder, plan.build)
            if identifier not in plan.missing:
                continue
            if identifier in available:
                raise ValueError(f"Несколько Workshop-папок объявляют один Mod ID: {identifier}.")
            dependencies = {value.strip().lstrip("\\") for value in fields.get("require", "").split(",")}
            if absent := (dependencies - {""} - set(plan.mods)):
                raise ValueError(f"Для {identifier} добавьте в Mods зависимости: " + ", ".join(sorted(absent)))
            if plan.build and ((version(fields.get("versionMin", "")) and
                               version(plan.build) < version(fields["versionMin"])) or
                              (version(fields.get("versionMax", "")) and
                               version(plan.build) > version(fields["versionMax"]))):
                raise ValueError(f"{identifier} несовместим со сборкой сервера {plan.build}.")
            available[identifier] = folder
    if absent := [name for name in plan.missing if name not in available]:
        raise ValueError("В WorkshopItems не найдены папки для Mod ID: " + ", ".join(absent))
    names = [folder.name.casefold() for folder in available.values()]
    if len(set(names)) != len(names):
        raise ValueError("Разные моды используют одно имя папки.")
    return available


def stage_tree(fs, source, target, cancel, created, budget):
    if not regular_directory(source):
        raise ValueError("Папка мода является ссылкой.")
    fs.mkdir(target)
    created.append((True, target))
    for entry in source.iterdir():
        if cancel.is_set():
            raise ValueError("Установка отменена.")
        if entry.is_symlink() or entry.is_junction() or not entry.name.isprintable() or any(char in entry.name for char in "\\:"):
            raise ValueError("Пакет мода содержит неподдерживаемый путь.")
        destination = posixpath.join(target, entry.name)
        if entry.is_dir():
            stage_tree(fs, entry, destination, cancel, created, budget)
        elif entry.is_file():
            with entry.open("rb") as stream, fs.open(destination, "wx") as output:
                created.append((False, destination))
                while data := stream.read(1024 * 1024):
                    budget[0] -= len(data)
                    if budget[0] < 0 or cancel.is_set():
                        raise ValueError("Передача отменена или общий размер модов превышает 4 ГиБ.")
                    output.write(data)
        else:
            raise ValueError("Пакет мода содержит специальный файл.")


def install(files, plan, cancel, *, update=False):
    with TemporaryDirectory(prefix="serverdeck-workshop-") as directory:
        sources = source_packages(plan.packages, Path(directory), cancel)
        folders = selected_folders(plan, sources)
        staged = {}
        previous = {}
        if update:
            _, current = files.mod_manifests()
        installed = []
        budget = [4 * 1024**3]
        with files.open_mods() as (fs, target):
            try:
                for identifier, folder in folders.items():
                    destination = posixpath.join(target, folder.name)
                    try:
                        fs.lstat(destination)
                    except FileNotFoundError:
                        pass
                    else:
                        if update:
                            matches = current.get(identifier, [])
                            if len(matches) != 1 or matches[0][1]["_folder"] != destination:
                                raise ValueError("Можно обновить только уникальный мод в пользовательском mods.")
                            previous[identifier] = destination
                        else:
                            raise ValueError(f"Папка {folder.name} уже существует. Проверьте её содержимое.")
                    temporary = posixpath.join(target, ".serverdeck-mod-" + uuid4().hex)
                    created = []
                    staged[identifier] = temporary, destination, created
                    stage_tree(fs, folder, temporary, cancel, created, budget)
                    # Preserve provenance when copying out of the numbered Workshop directory.
                    source_item = next(item for item, package in sources.items() if folder.parent.parent == package)
                    marker = posixpath.join(temporary, ".serverdeck-workshop")
                    with fs.open(marker, "wx") as output:
                        created.append((False, marker))
                        output.write(source_item.encode("ascii"))
                if cancel.is_set() or files.read(plan.filename)[0] != plan.snapshot:
                    raise ValueError("Установка отменена или INI изменён. Повторите запрос.")
                for identifier, (temporary, destination, created) in staged.items():
                    if cancel.is_set():
                        raise ValueError("Установка отменена.")
                    if identifier in previous:
                        archive = posixpath.join(target, ".serverdeck-backups")
                        try:
                            info = fs.lstat(archive)
                        except FileNotFoundError:
                            fs.mkdir(archive)
                        else:
                            if not stat.S_ISDIR(info.st_mode):
                                raise ValueError("Каталог копий модов недоступен или является ссылкой.")
                        backup = posixpath.join(archive, uuid4().hex)
                        fs.rename(destination, backup)
                        try:
                            fs.rename(temporary, destination)
                        except Exception:
                            fs.rename(backup, destination)
                            raise
                    elif update:
                        raise ValueError("Каталог мода изменился, перечитайте список.")
                    else:
                        fs.rename(temporary, destination)
                    created.clear()
                    installed.append(identifier)
            except (OSError, ValueError) as error:
                if installed:
                    raise ValueError(f"Установлены {', '.join(installed)}. Остальные не установлены: {error}") from error
                if isinstance(error, OSError):
                    reason = error.strerror or type(error).__name__
                    raise ValueError(f"Не удалось записать моды в серверный каталог: {reason}.") from error
                raise
            finally:
                for _, _, created in staged.values():
                    for is_directory, path in reversed(created):
                        with suppress(OSError, ValueError):
                            (fs.rmdir if is_directory else fs.remove)(path)
    return "Установлены в mods: " + ", ".join(installed) + ". Для загрузки модов нужен следующий запуск сервера."
