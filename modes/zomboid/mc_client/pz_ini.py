"""Lossless edits of the two ordered lists in a PZ server configuration."""

import re
from assistant_errors import Failure

PROFILE_TEMPLATE = """# Project Zomboid Build 42
PublicName={name}
DefaultPort=16261
Public=false
MaxPlayers=64
Map=Muldraugh, KY
Mods=
WorkshopItems=
"""

KEYS = ("Mods", "WorkshopItems")
WORKSHOP_ID = re.compile(r"[1-9][0-9]{0,19}")


def items(value):
    return [part.strip() for part in value.split(";") if part.strip()]


def check(key, value):
    if not isinstance(value, str) or not value.strip() or any(
            c in value for c in ";=") or not value.isprintable():
        raise Failure("INVALID_DATA", f"Недопустимый элемент {key}.")
    if key == "WorkshopItems" and (not WORKSHOP_ID.fullmatch(value) or int(value) >= 2**64):
        raise Failure("INVALID_DATA", "WorkshopItems требует числовые идентификаторы Steam.")


def parse(text, *, strict=True):
    values = {}
    for line in text.split("\n"):
        if not line.strip() or line.lstrip().startswith(("#", ";")):
            continue
        key, sep, raw = line.partition("=")
        key = key.strip()
        if strict and (not key or not sep):
            raise Failure("INVALID_DATA", "Неполная строка INI.")
        if key not in KEYS:
            if strict and re.match(r"^(Mods|WorkshopItems)(?:\s|:|$)", key, re.I):
                raise Failure("INVALID_DATA", "Проверьте написание ключей Mods и WorkshopItems.")
            continue
        if key in values:
            raise Failure("INVALID_DATA", f"Несколько строк {key}.")
        if strict and raw.strip():
            parts = raw.split(";")
            if not parts[-1].strip():
                parts.pop()
            for item in parts:
                check(key, item.strip())
        values[key] = raw
    return values


def replace(text, updates):
    lines = text.split("\n")
    remaining = updates.copy()
    for i, line in enumerate(lines):
        key, sep, _ = line.partition("=")
        if sep and key.strip() in remaining:
            lines[i] = key + "=" + remaining.pop(key.strip())
    for key, value in remaining.items():
        lines.insert(len(lines) - int(lines[-1] == ""), key + "=" + value)
    return "\n".join(lines)


def summary(values):
    rows = []
    for key in KEYS:
        value = values.get(key, "")
        state = "отсутствует" if key not in values else value if value.strip() else "пусто"
        rows.append(f"{key} ({len(items(value))}) = {state}")
    return "\n".join(rows)
