"""Resolve and install Minecraft mods from Modrinth metadata."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import tomllib
from urllib.error import URLError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

from .assistant_install import MAX_JAR, NAME
from .assistant_inventory import read_log_excerpt

LOADERS = {
    "fabric": ("fabric.mod.json",),
    "quilt": ("quilt.mod.json", "fabric.mod.json"),
    "forge": ("META-INF/mods.toml",),
    "neoforge": ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"),
}
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")
GAME = r"(?:1\.\d{1,2}(?:\.\d{1,2})?|\d{2}\.\d{1,2}(?:\.\d{1,2})?)"
REQUEST = re.compile(r"^(?:пожалуйста[, ]+)?(?:(?:найди(?:те)?\s+и\s+)?(?:установи(?:те)?|поставь(?:те)?)\s+мод\s+"
                     r"|(?:find and )?install\s+(?:the\s+)?mod\s+|/install-mod(?:\s+|$))", re.I)


@dataclass(frozen=True)
class Artifact:
    project: str
    version: str
    filename: str
    url: str
    digest: str
    size: int
    algorithm: str = "sha512"


@dataclass(frozen=True)
class Plan:
    game: str
    loader: str
    artifacts: tuple
    source: str = "Modrinth"

    def summary(self):
        return f"Minecraft {self.game} · {self.loader} · {self.source}\n" + "\n".join(
            f"{item.project} · {item.version} · {item.filename}" for item in self.artifacts)


def install_request(message):
    match = REQUEST.match(" ".join(message.split()))
    if match is None:
        return None
    target = " ".join(message.split())[match.end():].strip(" `\"«»")
    target = re.sub(r"^по ссылке\s*:?\s*", "", target, flags=re.I)
    target = re.sub(r"\s+(?:на сервер|on the server)[.!]?$", "", target, flags=re.I)
    return target.strip(" <>`\"«»")


def folders(files, path):
    try:
        return [name for name, folder in files.list(path) if folder]
    except (FileNotFoundError, ValueError):
        return []


def server_runtime(files, live=""):
    try:
        persisted = read_log_excerpt(files, "")
    except (OSError, ValueError):
        persisted = ""
    for output in (live, persisted):
        pairs = list(re.finditer(rf"Loading Minecraft ({GAME}) with (Fabric|Quilt) Loader", output, re.I))
        starts = list(re.finditer(rf"Starting minecraft server version ({GAME})(?=\s|$)", output, re.I))
        if not starts:
            if pairs:
                return pairs[-1][1], pairs[-1][2].lower()
            continue
        start = starts[-1]
        if pairs and pairs[-1].start() > start.start():
            return pairs[-1][1], pairs[-1][2].lower()
        previous = starts[-2].end() if len(starts) > 1 else 0
        nearby = output[max(previous, start.start() - 6000):]
        if re.search(r"\b(?:Running (?:Paper|Purpur)|server is running (?:CraftBukkit|Paper|Purpur|Spigot))\b",
                     nearby, re.I):
            raise ValueError("Обнаружен сервер плагинов. Для него используйте /install-jar plugins.")
        candidates = re.findall(r"(?:launchTarget\W{1,6}|--launchTarget\s+)(neoforgeserver|forgeserver)\b",
                                nearby, re.I)
        if candidates:
            return start[1], candidates[-1].lower().removesuffix("server")
        if pairs and pairs[-1].start() >= previous and pairs[-1][1] == start[1]:
            return pairs[-1][1], pairs[-1][2].lower()
    hints = set()
    for item in folders(files, "libraries/net/neoforged/neoforge"):
        # NeoForge releases 20.2 through 21.x use the Minecraft minor and patch.
        match = re.fullmatch(r"(20|21)\.(\d{1,2})\.\d+(?:-beta)?", item)
        if match:
            release = f"{match[1]}.{match[2]}"
            hints.add((f"1.{release}" if match[2] != "0" else f"1.{match[1]}", "neoforge"))
    for item in folders(files, "libraries/net/minecraftforge/forge"):
        match = re.fullmatch(rf"({GAME})-\d+(?:\.\d+){{1,3}}", item)
        if match:
            hints.add((match[1], "forge"))
    try:
        root = files.list("")
    except (OSError, ValueError):
        root = []
    for name, directory in root:
        if not directory and (match := re.fullmatch(rf"fabric-server-mc\.({GAME})-loader\..+\.jar", name, re.I)):
            hints.add((match[1], "fabric"))
    if len(hints) == 1:
        return next(iter(hints))
    raise ValueError("Не удалось однозначно определить версию и загрузчик. Запустите модовый сервер, чтобы появился журнал запуска.")


def approved_url(url, host):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == host


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class CatalogRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, request, fp, code, message, headers, newurl):
        if not any(approved_url(newurl, host) for host in self.hosts):
            return None
        return super().redirect_request(request, fp, code, message, headers, newurl)


def open_modrinth(url, host, *, redirect_hosts=()):
    if not approved_url(url, host):
        raise ValueError("Адрес файла или API выходит за пределы Modrinth.")
    return build_opener(CatalogRedirect(redirect_hosts) if redirect_hosts else NoRedirect()).open(Request(url, headers={
        "User-Agent": "Egorik27rum/ServerDeck (github.com/Egorik27rum/ServerDeck)",
    }), timeout=20)


def api(path, **params):
    url = "https://api.modrinth.com/v2/" + path + ("?" + urlencode(params) if params else "")
    try:
        with open_modrinth(url, "api.modrinth.com") as response:
            data = response.read(8 * 1024**2 + 1)
        if len(data) > 8 * 1024**2:
            raise ValueError("Ответ каталога Modrinth слишком большой.")
        return json.loads(data)
    except URLError as error:
        raise ValueError(f"Modrinth не ответил на запрос каталога ({getattr(error, 'code', 'сеть')}).") from error


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Недопустимый идентификатор проекта или сборки Modrinth.")
    return value


def choose_project(target, game, loader):
    if "://" in target:
        url = urlsplit(target)
        parts = url.path.strip("/").split("/")
        if (url.scheme != "https" or url.netloc not in {"modrinth.com", "www.modrinth.com"}
                or len(parts) not in {2, 4} or parts[0] != "mod"
                or len(parts) == 4 and parts[2] != "version"):
            raise ValueError("Для автоматической установки используйте ссылку на мод или его версию на Modrinth.")
        return api(f"project/{identifier(parts[1])}"), unquote(parts[3]) if len(parts) == 4 else ""
    if not target or len(target) > 150 or not target.isprintable():
        raise ValueError("Укажите название мода или ссылку Modrinth.")
    hits = api("search", query=target, limit=12, facets=json.dumps([
        ["project_type:mod"], [f"versions:{game}"], [f"categories:{loader}"],
    ]))["hits"]
    hits = [hit for hit in hits if hit.get("server_side") != "unsupported"]
    exact = [hit for hit in hits if target.casefold() in {hit["title"].casefold(), hit["slug"].casefold()}]
    matches = exact or hits
    if len(matches) != 1:
        choices = ", ".join(f"{hit['title']} (https://modrinth.com/mod/{hit['slug']})" for hit in matches[:5])
        if choices:
            raise ValueError("Уточните ссылку на мод: " + choices)
        raise ModNotFound(f"Подходящие моды Modrinth не найдены для Minecraft {game} · {loader}.")
    return api(f"project/{identifier(matches[0]['project_id'])}"), ""


def get_artifact(project, edition):
    jars = [file for file in edition["files"] if NAME.fullmatch(file.get("filename", ""))
            and file.get("file_type") in {None, "unknown"}]
    primary = [file for file in jars if file.get("primary")]
    options = primary or jars
    if len(options) != 1:
        raise ValueError(f"У {project} нет единственного основного JAR в выбранной версии.")
    file = options[0]
    digest = file.get("hashes", {}).get("sha512", "")
    if (not re.fullmatch(r"[0-9a-f]{128}", digest) or not isinstance(file.get("size"), int)
            or not 0 < file["size"] <= MAX_JAR or not approved_url(file["url"], "cdn.modrinth.com")):
        raise ValueError(f"Недоступен проверяемый JAR для {project}.")
    return Artifact(project, edition["version_number"], file["filename"], file["url"], digest, file["size"])


class ModNotFound(ValueError):
    pass


class Resolver:
    def __init__(self, game, loader, cancel):
        self.game = game
        self.loader = loader
        self.cancel = cancel
        self.projects = {}
        self.versions = {}
        self.pins = {}

    def editions(self, project_id):
        if project_id not in self.versions:
            self.versions[project_id] = api(f"project/{project_id}/version",
                                            loaders=json.dumps([self.loader]),
                                            game_versions=json.dumps([self.game]), include_changelog="false")
        return self.versions[project_id]

    def project(self, project_id):
        if project_id not in self.projects:
            self.projects[project_id] = api(f"project/{project_id}")
        return self.projects[project_id]

    def artifact(self, project, edition):
        return get_artifact(project["title"], edition)

    def visit(self, project_id, selected, active):
        if self.cancel.is_set():
            raise ValueError("Установка отменена.")
        if project_id in active:
            raise ValueError("Каталог объявляет циклические зависимости.")
        if project_id in selected:
            return
        if len(selected) + len(active) >= 40:
            raise ValueError("В цепочке больше 40 модов.")
        project = self.project(project_id)
        if project.get("server_side") == "unsupported" or project.get("project_type") != "mod":
            raise ValueError(f"{project['title']} не предназначен для установки на сервер.")
        versions = [item for item in self.editions(project_id)
                    if self.game in item.get("game_versions", ()) and self.loader in item.get("loaders", ())]
        if pin := self.pins.get(project_id):
            versions = [item for item in versions if pin in (item["id"], item["version_number"])]
        if not versions:
            error = ValueError if active else ModNotFound
            raise error(f"Нет совместимой версии {project['title']} для {self.game} · {self.loader}.")
        edition = max(versions, key=lambda version: (
            version.get("version_type") == "release", version.get("date_published", "")))
        for dependency in edition.get("dependencies", ()):
            if dependency.get("dependency_type") != "required":
                continue
            required = dependency.get("project_id")
            pinned = dependency.get("version_id")
            if pinned and not required:
                required = api(f"version/{identifier(pinned)}")["project_id"]
            if not required:
                raise ValueError(f"{project['title']} требует файл вне Modrinth: {dependency.get('file_name') or 'имя не указано'}.")
            required = identifier(required)
            if pinned:
                pinned = identifier(pinned)
                if self.pins.get(required, pinned) != pinned:
                    raise ValueError(f"Зависимости требуют разные версии проекта {required}.")
                self.pins[required] = pinned
                if required in selected and selected[required][0]["id"] != pinned:
                    return False
            if self.visit(required, selected, active | {project_id}) is False:
                return False
        selected[project_id] = edition, self.artifact(project, edition)
        return True

    def plan(self, root):
        for _ in range(41):
            selected = {}
            if self.visit(root, selected, set()):
                for edition, artifact in selected.values():
                    for dep in edition.get("dependencies", ()):
                        if dep.get("dependency_type") != "incompatible":
                            continue
                        conflict = selected.get(dep.get("project_id"))
                        if conflict and (not dep.get("version_id") or dep["version_id"] == conflict[0]["id"]):
                            raise ValueError(f"Конфликт модов: {artifact.project} и {conflict[1].project}.")
                return Plan(self.game, self.loader, tuple(artifact for _, artifact in selected.values()))
        raise ValueError("Не удалось согласовать версии зависимостей.")


def plan_mod(files, target, live, cancel):
    game, loader = server_runtime(files, live)
    project, pin = choose_project(target, game, loader)
    root = identifier(project["id"])
    resolver = Resolver(game, loader, cancel)
    resolver.projects[root] = project
    if pin:
        # A link can contain a displayed version number or an ID.
        resolver.pins[root] = pin
    return resolver.plan(root)


def download(item, path, cancel):
    host = urlsplit(item.url).netloc
    approved = {"sha512": {"cdn.modrinth.com"},
                "sha1": {"edge.forgecdn.net", "mediafilez.forgecdn.net", "media.forgecdn.net"}}
    if host not in approved.get(item.algorithm, ()):
        raise ValueError("Неизвестный источник JAR.")
    digest = hashlib.new(item.algorithm)
    remaining = item.size
    try:
        with open_modrinth(item.url, host, redirect_hosts=approved[item.algorithm]) as incoming, path.open("xb") as target:
            while data := incoming.read(1024**2):
                remaining -= len(data)
                if remaining < 0 or cancel.is_set():
                    raise ValueError("Загрузка отменена или размер JAR не совпадает с каталогом.")
                digest.update(data)
                target.write(data)
    except URLError as error:
        raise ValueError(f"Не удалось скачать {item.filename} из каталога модов.") from error
    if remaining or digest.hexdigest() != item.digest:
        raise ValueError(f"Контрольная сумма или размер {item.filename} не совпадает с каталогом.")


def mod_ids(stream, loader):
    with ZipFile(stream) as jar:
        for name in LOADERS[loader]:
            if name not in jar.namelist():
                continue
            info = jar.getinfo(name)
            if info.file_size > 65536:
                raise ValueError("Слишком большой манифест JAR.")
            body = jar.read(info)
            if name.endswith(".toml"):
                manifest = tomllib.loads(body.decode("utf-8-sig"))
                return {mod["modId"] for mod in manifest.get("mods", ()) if "modId" in mod}
            manifest = json.loads(body)
            if name == "quilt.mod.json":
                manifest = manifest.get("quilt_loader", {})
            return {manifest["id"]} if manifest.get("id") else set()
    return set()


def install_plan(files, plan, live, cancel):
    with TemporaryDirectory(prefix="serverdeck-modrinth-") as directory:
        staged = {}
        names = {item.filename.casefold() for item in plan.artifacts}
        if len(names) != len(plan.artifacts):
            raise ValueError("В плане есть разные моды с одним именем JAR.")
        for item in plan.artifacts:
            target = Path(directory) / item.filename
            download(item, target, cancel)
            try:
                ids = mod_ids(target, plan.loader)
            except (BadZipFile, ValueError, UnicodeError) as error:
                raise ValueError(f"Некорректный JAR {item.filename}.") from error
            if not ids:
                raise ValueError(f"Манифест {item.filename} не подходит для {plan.loader}.")
            if any(ids & existing for existing in staged.values()):
                raise ValueError(f"Моды в плане объявляют одинаковые идентификаторы: {item.filename}.")
            staged[item] = ids
        if cancel.is_set() or server_runtime(files, live) != (plan.game, plan.loader):
            raise ValueError("Установка отменена или версия сервера изменилась.")
        installed, skipped = [], []
        with files.open_files(timeout_seconds=1200) as fs:
            try:
                root = files.remote_path(fs, "mods", directory=True)
            except FileNotFoundError:
                fs.mkdir(files.remote_path(fs, "mods"))
                root = files.remote_path(fs, "mods", directory=True)
            pending = dict(staged)
            for name, folder in files.entries(fs, root):
                if folder or not NAME.fullmatch(name):
                    continue
                remote = files.remote_path(fs, f"mods/{name}")
                attrs = files.regular_file(fs, remote)
                if not 0 < attrs.st_size <= MAX_JAR:
                    if name.casefold() in names:
                        raise ValueError(f"Файл {name} существует и отличается от плана.")
                    continue
                with fs.open(remote, "rb") as stream:
                    try:
                        ids = mod_ids(stream, plan.loader)
                    except (BadZipFile, ValueError, UnicodeError):
                        ids = set()
                    for item, new_ids in list(pending.items()):
                        if name.casefold() != item.filename.casefold() and not ids & new_ids:
                            continue
                        stream.seek(0)
                        digest = hashlib.new(item.algorithm)
                        if attrs.st_size == item.size:
                            while chunk := stream.read(1024**2):
                                if cancel.is_set():
                                    raise ValueError("Установка отменена.")
                                digest.update(chunk)
                        if digest.hexdigest() != item.digest:
                            raise ValueError(f"Уже установлен {name}. Он отличается от {item.filename}; замена требует отдельного решения.")
                        skipped.append(item.filename)
                        del pending[item]
                        break
            for item in pending:
                if cancel.is_set():
                    progress = f"Уже загружены: {', '.join(installed)}. " if installed else ""
                    raise ValueError(f"{progress}Установка отменена.")
                try:
                    with (Path(directory) / item.filename).open("rb") as source:
                        files.publish_file(fs, files.remote_path(fs, f"mods/{item.filename}"), source)
                except OSError as error:
                    progress = f"Уже загружены: {', '.join(installed)}. " if installed else ""
                    raise ValueError(f"{progress}Не удалось записать {item.filename} в mods.") from error
                installed.append(item.filename)
    return "\n".join(filter(None, (
        "Установлены: " + ", ".join(installed) if installed else "",
        "Уже установлены: " + ", ".join(skipped) if skipped else "",
        "Для загрузки новых модов нужен следующий запуск сервера." if installed else "",
    )))
