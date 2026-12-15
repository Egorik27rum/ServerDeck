"""Inspect Project Zomboid mod.info files without loading game code."""

import posixpath
import re
import stat


VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}")


def version(value):
    if not VERSION.fullmatch(value):
        return ()
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (4 - len(parts))


def read_metadata(fs, path, limit):
    try:
        attrs = fs.lstat(path)
        if not stat.S_ISREG(attrs.st_mode or 0) or (attrs.st_size or 0) > limit:
            return ""
        with fs.open(path, "rb") as stream:
            data = stream.read(limit + 1)
        return data.decode("utf-8-sig", "replace") if len(data) <= limit else ""
    except FileNotFoundError:
        return ""


def entries(fs, directory):
    try:
        if not stat.S_ISDIR(fs.lstat(directory).st_mode or 0):
            return []
        return [entry.filename for entry in fs.listdir_iter(directory, read_aheads=1)
                if stat.S_ISDIR(entry.st_mode or 0) and entry.filename not in (".", "..")
                and not any(char in entry.filename for char in ("/", "\\", "\0"))]
    except FileNotFoundError:
        return []


def inspect(fs, root, *, mods=None, build="", item="", first=False):
    if not stat.S_ISDIR(fs.lstat(root).st_mode or 0):
        return "", {}
    build = build or read_metadata(fs, posixpath.join(root, "version.txt"), 512).strip()
    build = build if version(build) else ""
    mods = mods or posixpath.join(root, "mods")
    inventory = {}
    for folder in entries(fs, mods):
        if folder.startswith(".serverdeck-"):
            continue
        directory = posixpath.join(mods, folder)
        branches = entries(fs, directory)
        variants = [name for name in branches if version(name)]
        if build:
            variants = [name for name in variants if version(name) <= version(build)]
        for variant in [*sorted(variants, key=version, reverse=True), "common", ""]:
            if variant and variant not in branches:
                continue
            path = posixpath.join(directory, variant, "mod.info")
            fields = {}
            for line in read_metadata(fs, path, 65536).splitlines():
                key, sep, value = line.partition("=")
                if sep:
                    fields[key.strip()] = value.strip()
            identifier = fields.get("id", "").lstrip("\\")
            if identifier:
                fields["_folder"] = directory
                source = item or read_metadata(fs, posixpath.join(directory,".serverdeck-workshop"), 20)
                fields["_item"] = source if re.fullmatch("[1-9][0-9]{0,19}",source) else ""
                fields["_maps"] = []
                for branch in dict.fromkeys((variant, "common", "")):
                    if branch and branch not in branches:
                        continue
                    media = posixpath.join(directory, branch, "media")
                    try:
                        if not stat.S_ISDIR(fs.lstat(media).st_mode):
                            continue
                    except FileNotFoundError:
                        continue
                    base = posixpath.join(media, "maps")
                    for name in entries(fs, base):
                        if read_metadata(fs, posixpath.join(base, name, "map.info"), 65536):
                            fields["_maps"].append(name)
                inventory.setdefault(identifier, []).append((variant, fields))
                if build or first:
                    break
    return build, inventory


def describe(enabled, build, inventory):
    selected = {name.lstrip("\\") for name in enabled}
    lines = [f"Сборка сервера: {build}" if build else "Сборка сервера не определена по version.txt."]
    for identifier in dict.fromkeys(name.lstrip("\\") for name in enabled):
        variants = inventory.get(identifier, ())
        if not variants:
            lines.append(f"{identifier} · нет mod.info в каталоге mods.")
        for branch, fields in variants:
            mod_version = fields.get("modversion") or "версия не указана"
            lower, upper = fields.get("versionMin", ""), fields.get("versionMax", "")
            details = [branch or "корень мода", mod_version]
            if lower or upper:
                details.append(f"игра {lower or '…'}–{upper or '…'}")
            if build and ((version(lower) and version(build) < version(lower))
                          or (version(upper) and version(build) > version(upper))):
                details.append("версия игры вне заявленного диапазона")
            for key, prefix, missing in (("require", "не включены", True),
                                         ("incompatible", "конфликтуют", False)):
                names = [name.strip().lstrip("\\") for name in fields.get(key, "").split(",")]
                issues = [name for name in names if name and ((name not in selected) == missing)]
                if issues:
                    details.append(f"{prefix}: {', '.join(issues)}")
            lines.append(f"{identifier} · " + " · ".join(details))
    return lines
