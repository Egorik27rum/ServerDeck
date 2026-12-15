"""Profile operations shared by SSH and local workspaces."""

import re
from collections import Counter
from dataclasses import dataclass
from uuid import uuid4

from .assistant_mods import version

KEYS = ("Mods", "WorkshopItems", "Map")


def profile_name(name):
    if (
        not re.fullmatch(r"[\w .-]{1,96}", name)
        or name.strip(" .") != name
        or re.fullmatch(r"(?i:con|prn|aux|nul|com\d|lpt\d)", name.split(".")[0])
    ):
        raise ValueError("Недопустимое имя профиля.")
    return name


def options(text):
    result = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if sep and key in KEYS:
            if key in result:
                raise ValueError("Повтор параметра " + key)
            result[key] = [v.strip() for v in value.split(";") if v.strip()]
    return result


def identifiers(values):
    return [v.lstrip("\\") for v in values.get("Mods", [])]


def issues(values, inventory):
    ids = identifiers(values)
    items = values.get("WorkshopItems", [])
    for key, entries in (("Mods", ids), ("WorkshopItems", items), ("Map", values.get("Map", []))):
        for v, count in Counter(entries).items():
            if count > 1:
                yield f"{key} · повтор {v}"
    for item in items:
        if not re.fullmatch("[1-9][0-9]{0,19}", item) or int(item) >= 2**64:
            yield f"Некорректный Workshop ID {item}"
        elif not any(f["_item"] == item for variants in inventory.values() for _, f in variants):
            yield f"{item} · нет пакета или не найден mod.info"
    for name, variants in inventory.items():
        if len(variants) > 1:
            yield f"{name} · несколько источников на сервере"
    for name in ids:
        if name not in inventory:
            yield f"{name} · отсутствует на сервере"
        for _, fields in inventory.get(name, []):
            for key, required in (("require", True), ("incompatible", False)):
                for value in fields.get(key, "").split(","):
                    dep = value.strip().lstrip("\\")
                    if dep and (dep in ids) != required:
                        yield f"{name} · {key} {dep}"


def change(values, name, fields, enable, build):
    if any(c in name for c in ";\r\n{}") or not name:
        raise ValueError("Проверьте Mod ID")
    mods = values.setdefault("Mods", [])
    if not enable:
        mods[:] = [v for v in mods if v.lstrip("\\") != name]
        return
    lower, upper = version(fields.get("versionMin", "")), version(fields.get("versionMax", ""))
    if version(build) and ((lower and version(build) < lower) or (upper and version(build) > upper)):
        minimum = fields.get("versionMin") or "…"
        maximum = fields.get("versionMax") or "…"
        raise ValueError(f"{name} несовместим с PZ {build} (заявлено {minimum}–{maximum})")
    if name not in identifiers(values):
        prefix = "\\" if any(v.startswith("\\") for v in mods) else ""
        mods.append(prefix + name)
    item = fields.get("_item")
    if item and item not in values.setdefault("WorkshopItems", []):
        values["WorkshopItems"].append(item)
    for folder in fields.get("_maps", []):
        if any(c in folder for c in ";\r\n"):
            raise ValueError("Недопустимое имя карты")
        maps = values.setdefault("Map", [])
        if not maps:
            maps.append("Muldraugh, KY")
        if folder not in maps:
            maps.insert(maps.index("Muldraugh, KY") if "Muldraugh, KY" in maps else len(maps), folder)


@dataclass
class Document:
    filename: str
    snapshot: object
    text: object

    @classmethod
    def load(cls, files, filename):
        return cls(filename, *files.read(filename))

    def save(self, files, values):
        old = options(self.text.text)
        content = self.text.text
        for key in KEYS:
            if key not in values or old.get(key) == values[key]:
                continue
            value = ";".join(values[key])
            if any(c in value for c in "\r\n{}"):
                raise ValueError("Некорректное поле " + key)
            if key == "WorkshopItems" and any(
                not re.fullmatch("[1-9][0-9]{0,19}", i) or int(i) >= 2**64 for i in values[key]
            ):
                raise ValueError("Проверьте WorkshopItems")
            if key in old:
                content = re.sub(
                    rf"(?m)^([ \t]*{key}[ \t]*=).*", lambda m, value=value: m[1] + value, content
                )
            else:
                content += ("" if content.endswith("\n") else "\n") + key + "=" + value + "\n"
        data = self.text.encode(content)
        if data != self.snapshot.data:
            files.save(self.filename, self.snapshot, data)


def create(files, name, source=None):
    target = profile_name(name)
    if any(n.casefold() == (target + ".ini").casefold() for n, _ in files.list("")):
        raise ValueError("Профиль уже существует")
    data = b"Mods=\nWorkshopItems=\nMap=Muldraugh, KY\n"
    companions = {}
    if source:
        data = files.read(source)[0].data
        names = {n for n, folder in files.list("") if not folder}
        for suffix in ("_SandboxVars.lua", "_spawnpoints.lua", "_spawnregions.lua"):
            if source[:-4] + suffix in names:
                companions[target + suffix] = files.read(source[:-4] + suffix)[0].data
    if any(n.lower().startswith(target.lower() + "_") and n.endswith(".lua") for n, _ in files.list("")):
        raise ValueError("У этого имени уже есть Lua-файлы. Выберите другое имя.")
    for path, body in companions.items():
        files.save(path, None, body)
    files.save(target + ".ini", None, data)


def archive(files, filename, snapshot):
    if files.read(filename)[0] != snapshot:
        raise ValueError("INI изменён. Откройте профиль заново.")
    files.move(filename, filename + "." + uuid4().hex[:12] + ".bak")
