"""Resolve independent roots. Never use a Workshop root as a write target."""

import os
import posixpath as posix
import re
import stat
from dataclasses import replace
from pathlib import Path

from .assistant_mods import entries, inspect, read_metadata, version
from .local_files import LocalFilesystem
from .workshop_install import workshop_locations

LAUNCHERS = (
    ("StartServer64.bat", "StartServer32.bat", "ProjectZomboidServer.bat")
    if os.name == "nt"
    else ("start-server.sh", "start.sh")
)


def launcher(root):
    return next(
        (root / name for name in LAUNCHERS if (root / name).is_file() and not (root / name).is_symlink()),
        None,
    )


def installations(home, libraries):
    candidates = [
        home / name
        for name in (
            "pzserver",
            "pz-server",
            "ZomboidDedicatedServer",
            "steamcmd/pzserver",
            "steamcmd/pz-server",
        )
    ]
    for lib in libraries:
        candidates.extend(
            lib / "common" / name
            for name in (
                "Project Zomboid Dedicated Server",
                "ProjectZomboidDedicatedServer",
                "ProjectZomboid",
            )
        )
    return list(dict.fromkeys(p.resolve() for p in candidates if launcher(p)))


def local(profile):
    root = Path(profile.directory).resolve(strict=True)
    data = (
        Path(profile.data)
        if profile.data
        else (
            root.parent
            if root.name.lower() == "server"
            else root
            if (root / "Server").is_dir()
            else Path.home() / "Zomboid"
            if launcher(root)
            else root
        )
    )
    config = (
        Path(profile.config)
        if profile.config
        else (data / "Server" if root == data or launcher(root) else root)
    )
    if not profile.config and config == data / "Server" and not config.exists() and not launcher(root):
        config = root
    install = profile.install
    if not install:
        found = (
            [root]
            if launcher(root)
            else installations(Path.home(), [p.parents[2] for p in workshop_locations()])
        )
        if len(found) > 1:
            raise ValueError("Укажите установку: " + ", ".join(map(str, found)))
        install = str(found[0]) if found else ""
    if install and not launcher(Path(install)):
        raise ValueError("Не найден " + " / ".join(LAUNCHERS) + " в " + install)
    for path in (data, config, *roots(profile)):
        if not Path(path).is_dir():
            raise ValueError(f"Папка недоступна: {path}")
    return replace(
        profile,
        directory=str(config.resolve()),
        config=str(config.resolve()),
        data=str(data.resolve()),
        install=install,
    )


def roots(profile):
    return [p for p in (*profile.workshop.split(";"), *profile.extra.split(";")) if p]


def controller(fs, path):
    for filename in ("serverctl.sh", "start.sh"):
        if not stat.S_ISREG(fs.lstat(posix.join(path, filename)).st_mode):
            return False
    script = read_metadata(fs, posix.join(path, "serverctl.sh"), 131072).lower()
    start = read_metadata(fs, posix.join(path, "start.sh"), 131072).lower()
    if "mc-server-client" in script or "minecraft" in start:
        return False
    if any(
        marker in script + "\n" + start for marker in ("pz-server", "zomboid", "zombie.network.gameserver")
    ):
        return True
    for filename in ("ProjectZomboid64", "projectzomboid.jar", "start-server.sh"):
        try:
            if stat.S_ISREG(fs.lstat(posix.join(path, filename)).st_mode):
                return True
        except FileNotFoundError:
            continue
    return False


def remote(fs, profile):
    home = fs.normalize(".")
    install = profile.directory
    if install == "/":
        found = []
        for name in entries(fs, home):
            path = posix.join(home, name)
            try:
                if controller(fs, path):
                    found.append(path)
            except (FileNotFoundError, PermissionError):
                continue
        if len(found) != 1:
            raise ValueError("Укажите каталог с serverctl.sh и start.sh: " + ", ".join(found))
        install = found[0]
    elif not controller(fs, fs.normalize(install)):
        raise ValueError(
            "Проверьте каталог PZ и скрипты start.sh и serverctl.sh. Признаки Project Zomboid не найдены."
        )
    data = profile.data or (posix.dirname(profile.config) if profile.config else home + "/Zomboid")
    config = profile.config or posix.join(data, "Server")
    for path in (install, data, config, *roots(profile)):
        if not stat.S_ISDIR(fs.stat(path).st_mode):
            raise ValueError("Папка недоступна: " + path)
    return replace(
        profile, directory=fs.normalize(install), config=fs.normalize(config), data=fs.normalize(data)
    )


def merge(target, source):
    for name, variants in source.items():
        target.setdefault(name, []).extend(variants)


def workshop(fs, root, build, result):
    for item in entries(fs, root):
        if re.fullmatch("[0-9]+", item):
            merge(
                result,
                inspect(fs, root, mods=posix.join(root, item, "mods"), build=build, item=item, first=True)[1],
            )


def cache(build, paths=None):
    result = {}
    seen = set()
    for path in workshop_locations() if paths is None else paths:
        root = Path(path).resolve()
        if root.is_dir() and root not in seen:
            seen.add(root)
            workshop(LocalFilesystem(root), root.as_posix(), build, result)
    return result


def inventory(files):
    p = files.session.profile
    local_mode = p.mode == "local"
    result = {}
    with files.open_files(timeout_seconds=240) as fs:
        data = files.mod_root().as_posix() if local_mode else files.data_root(fs)
        if local_mode:
            fs = LocalFilesystem(Path(data))
        build = read_metadata(fs, posix.join(data, "version.txt"), 512).strip()
        if not version(build):
            build = ""
            try:
                path = posix.join(data, "server-console.txt")
                if stat.S_ISREG(fs.lstat(path).st_mode):
                    with fs.open(path, "rb") as stream:
                        match = re.search(rb"\bversion=([0-9.]+)", stream.read(65536))
                        if match:
                            build = match[1].decode()
            except FileNotFoundError:
                pass
        result = inspect(fs, data, build=build, first=True)[1]
        for extra in filter(None, p.extra.split(";")):
            root = Path(extra).resolve(strict=True).as_posix() if local_mode else fs.normalize(extra)
            transport = LocalFilesystem(Path(root)) if local_mode else fs
            merge(result, inspect(transport, root, mods=root, build=build, first=True)[1])
        install = p.install if local_mode else p.directory
        paths = list(filter(None, p.workshop.split(";")))
        if install:
            paths.append(posix.join(install, "steamapps/workshop/content/108600"))
        if local_mode:
            if (
                install
                and not p.loopback
                and not (Path(install) / "ProjectZomboidServer.bat").exists()
                and Path(install).parent.name.lower() == "common"
            ):
                paths.append(Path(install).parents[1] / "workshop/content/108600")
            merge(result, cache(build, paths))
        else:
            home = fs.normalize(".")
            paths.extend(
                posix.join(home, name, "steamapps/workshop/content/108600")
                for name in ("Steam", "steamcmd", ".steam/steam", ".local/share/Steam")
            )
            seen = set()
            for path in paths:
                try:
                    root = fs.normalize(path)
                except FileNotFoundError:
                    continue
                if root not in seen:
                    seen.add(root)
                    workshop(fs, root, build, result)
    return build, result
