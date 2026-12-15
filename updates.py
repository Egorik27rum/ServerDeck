"""Check stable ServerDeck releases and verify update downloads."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

REPOSITORY = "Egorik27rum/ServerDeck"
ASSET = "GameServerClient-Setup-x64.exe"
APPIMAGE = "GameServerClient-x86_64.AppImage"
FLATPAK = "GameServerClient-x86_64.flatpak"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"


def version_tuple(text):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        raise ValueError(f"Недопустимая версия: {text}")
    return tuple(map(int, match.groups()))


def installed_client():
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    import winreg

    try:
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Egorik27rum.GameServerClient_is1"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as entry:
            directory = Path(winreg.QueryValueEx(entry, "Inno Setup: App Path")[0]).resolve()
            version = winreg.QueryValueEx(entry, "DisplayVersion")[0]
        if directory == Path(sys.executable).resolve().parent:
            return directory, version
    except OSError:
        pass
    return None


def latest_release(current, asset_name=ASSET):
    with urlopen(Request(API, headers={"Accept": "application/vnd.github+json"}), timeout=15) as response:
        release = json.load(response)
    if (not isinstance(release, dict) or not isinstance(release.get("tag_name"), str)
            or not isinstance(release.get("draft"), bool)
            or not isinstance(release.get("prerelease"), bool)):
        raise ValueError("Некорректные данные выпуска GitHub.")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or version_tuple(tag) <= version_tuple(current):
        return None
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{asset_name}"
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Нет списка файлов выпуска GitHub.")
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != asset_name:
            continue
        digest, size = asset.get("digest"), asset.get("size")
        if (asset.get("browser_download_url") == url and isinstance(digest, str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                and type(size) is int and 0 < size <= 256 * 1024 ** 2):
            return tag, url, digest[7:], size
    raise ValueError(f"В выпуске нет проверенного файла {asset_name} с контрольной суммой.")


def clear_downloads():
    directory = Path(tempfile.gettempdir()) / "GameServerClientUpdates"
    for path in directory.glob("GameServerClient-Update-*.exe"):
        try:
            path.unlink()
        except OSError:
            pass


def linux_version():
    try:
        version = Path(__file__).with_name("release-version.txt").read_text(encoding="utf-8").strip()
        version_tuple(version)
        return version
    except (OSError, ValueError):
        return None


def install_flatpak_update(url, expected, size):
    cache = Path(os.environ["XDG_CACHE_HOME"])
    with tempfile.TemporaryDirectory(prefix="pz-client-update-", dir=cache) as directory:
        bundle = download_setup(url, expected, size, directory=Path(directory), suffix=".flatpak")
        result = subprocess.run(
            ["flatpak-spawn", "--host", "flatpak", "install", "--user", "--or-update",
             "--noninteractive", "--bundle", str(bundle)],
            capture_output=True, text=True,
        )
        if result.returncode:
            raise OSError(result.stderr.strip() or "Flatpak не смог установить обновление.")


def replace_appimage(path, url, expected, size):
    pending = download_setup(url, expected, size, directory=path.parent, suffix=".AppImage")
    try:
        pending.chmod(path.stat().st_mode & 0o777)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def download_setup(url, expected, size, *, directory=None, suffix=".exe"):
    digest = hashlib.sha256()
    if directory is None:
        directory = Path(tempfile.gettempdir()) / "GameServerClientUpdates"
        directory.mkdir(exist_ok=True)
    path = None
    try:
        with urlopen(url, timeout=30) as source, tempfile.NamedTemporaryFile(
                prefix="GameServerClient-Update-", suffix=suffix, dir=directory, delete=False) as target:
            path = Path(target.name)
            remaining = size
            while chunk := source.read(128 * 1024):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("Неверный размер установщика.")
                digest.update(chunk)
                target.write(chunk)
        if remaining or digest.hexdigest() != expected:
            raise ValueError("Контрольная сумма установщика не совпала.")
        return path
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
