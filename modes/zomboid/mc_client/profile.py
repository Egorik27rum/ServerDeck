"""Saved profile for a configured server."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path

from .settings import settings_path, write_setting
from .ssh import validate_host


@dataclass(frozen=True)
class Profile:
    mode: str
    directory: str
    game: str
    host: str = ""
    port: int | None = None
    identity: str = ""

    install: str = ""
    data: str = ""
    config: str = ""
    workshop: str = ""
    extra: str = ""
    selected: str = ""
    loopback: bool = False

    def __post_init__(self):
        if not all(isinstance(value, str) for value in
                   (self.mode, self.directory, self.game, self.host, self.identity)):
            raise ValueError("Некорректные поля профиля.")
        if self.port is not None and type(self.port) is not int:
            raise ValueError("Недопустимый порт SSH.")
        if self.mode not in {"local", "remote"} or not self.directory:
            raise ValueError("Укажите каталог и игровой адрес.")
        if any(ord(char) < 32 for char in self.directory):
            raise ValueError("Недопустимый символ в каталоге.")
        from .pz import profile_name
        if self.selected:
            profile_name(self.selected)
        for path in (self.install, self.data, self.config, *self.workshop.split(";"), *self.extra.split(";")):
            if path and (any(ord(c) < 32 for c in path) or ".." in path.replace("\\", "/").split("/")
                         or not (Path(path).is_absolute() if self.mode == "local" else path.startswith("/"))):
                raise ValueError(f"Укажите абсолютный путь без ..: {path}")
        if self.mode == "local":
            if not Path(self.directory).is_absolute():
                raise ValueError("Укажите абсолютный путь к локальным файлам конфигурации.")
            return
        if not self.game:
            raise ValueError("Укажите игровой адрес.")
        validate_host(self.host)
        if not self.directory.startswith("/"):
            raise ValueError("Укажите абсолютный путь к серверу на удалённой машине.")
        if self.port is not None and not 1 <= self.port <= 65535:
            raise ValueError("Недопустимый порт SSH.")


def load_profile():
    try:
        return Profile(**json.loads(settings_path().with_name("server.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def save_profile(profile):
    write_setting(settings_path().with_name("server.json"), json.dumps(asdict(profile), ensure_ascii=False))
