"""Saved profile for a configured server."""

from dataclasses import asdict, dataclass
import ipaddress
import json

from .settings import settings_path, write_setting
from .ssh import validate_host


@dataclass(frozen=True)
class Profile:
    mode: str
    directory: str
    game: str
    host: str = ""
    port: int = 22
    identity: str = ""

    def __post_init__(self):
        if not all(isinstance(value, str) for value in
                   (self.mode, self.directory, self.game, self.host, self.identity)):
            raise ValueError("Некорректные поля профиля.")
        if type(self.port) is not int:
            raise ValueError("Недопустимый порт SSH.")
        if self.mode not in ("local", "remote") or not self.directory or not self.game:
            raise ValueError("Укажите каталог и игровой адрес.")
        if any(ord(char) < 32 for char in self.directory):
            raise ValueError("Недопустимый символ в каталоге.")
        if self.mode == "remote":
            validate_host(self.host)
            if not self.directory.startswith("/"):
                raise ValueError("Укажите абсолютный путь к серверу на удалённой машине.")
            if not 1 <= self.port <= 65535:
                raise ValueError("Недопустимый порт SSH.")


def game_address(host):
    host = host.rsplit("@", 1)[-1]
    try:
        if ipaddress.ip_address(host).version == 6:
            return f"[{host}]"
    except ValueError:
        pass
    return host


def load_profile():
    try:
        return Profile(**json.loads(settings_path().with_name("server.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def save_profile(profile):
    write_setting(settings_path().with_name("server.json"), json.dumps(asdict(profile), ensure_ascii=False))
