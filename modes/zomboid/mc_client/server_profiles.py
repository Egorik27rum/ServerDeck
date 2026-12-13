"""PZ profiles live in the active Server directory. No process or SSH settings change."""

from dataclasses import dataclass
import json
import re

from assistant_errors import Failure, classify, unique_object
from assistant_server_tools import write_backup
from .pz_ini import KEYS, PROFILE_TEMPLATE, check, items, parse, replace, summary
from .sftp_files import MAX_FILE_SIZE, MissingFile, Snapshot, TextFile, VersionConflict

PROFILE_READ = {"profiles", "profile_config", "profile_mods", "compare_mods"}
PROFILE_WRITE = {"create_profile", "add_mods", "remove_mods", "merge_mods", "sync_mods"}


@dataclass(frozen=True)
class Plan:
    action: str
    target: str
    before: Snapshot | None
    data: bytes
    source: str
    original: Snapshot | None
    detail: str
    destructive: bool = False


def filename(name):
    stem = name.removesuffix(".ini")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", stem) or re.fullmatch(
            r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", stem, re.I):
        raise Failure("INVALID_DATA", "Имя профиля · 1–128 латинских букв, цифр, _ или -.")
    return stem + ".ini"


def read(files, path):
    try:
        return files.read(path)
    except MissingFile as error:
        raise Failure("FILE_NOT_FOUND", path) from error
    except Exception as error:
        raise classify(error, context=path) from error


def names(files):
    return [name for name, folder in files.list("") if not folder
            and re.fullmatch(r"[A-Za-z0-9_-]+\.ini", name)]


def check_free(files, target, expected):
    stem = target[:-4].casefold()
    reserved = {stem + suffix for suffix in (".ini", "_sandboxvars.lua", "_spawnpoints.lua", "_spawnregions.lua")}
    entries = files.list("")
    if any(name.casefold() in reserved for name, _ in entries):
        detail = target
        if (target, False) in entries:
            try:
                current, _ = read(files, target)
            except Failure as error:
                raise Failure("NAME_CONFLICT", f"{target} · {error}") from error
            detail += (" уже содержит ожидаемую конфигурацию." if current.data == expected else
                       " отличается от запрошенной конфигурации. Можно отдельно сравнить и перенести моды.")
        raise Failure("NAME_CONFLICT", detail)


def changes(text):
    try:
        values = json.loads(text, object_pairs_hook=unique_object)
    except ValueError as error:
        raise Failure("INVALID_DATA", "Ожидаются списки Mods или WorkshopItems.") from error
    if not isinstance(values, dict) or set(values).difference(KEYS):
        raise Failure("INVALID_DATA", "Разрешены только Mods и WorkshopItems.")
    for key, entries in values.items():
        if not isinstance(entries, list):
            raise Failure("INVALID_DATA", f"{key} должен быть списком.")
        for item in entries:
            check(key, item)
        values[key] = list(dict.fromkeys(item.strip() for item in entries))
    if not any(values.values()):
        raise Failure("INVALID_DATA", "Укажите хотя бы один идентификатор.")
    return values


def validate(action, argument, text):
    if action == "profiles":
        if argument or text:
            raise Failure("INVALID_DATA", "Список профилей не принимает параметры.")
        return
    if argument or action != "profile_mods":
        filename(argument)
    if action in {"add_mods", "remove_mods"}:
        changes(text)
    elif action in {"merge_mods", "sync_mods", "compare_mods"} or (action == "create_profile" and text):
        if filename(text).casefold() == filename(argument).casefold():
            raise Failure("INVALID_DATA", "Укажите разные профили.")
    elif text:
        raise Failure("INVALID_DATA", "Лишние параметры запроса.")


def public_config(text):
    """Show PZ options locally without credentials, freeform comments or webhook URLs."""
    rows = []
    for line in text.split("\n"):
        key, sep, value = line.partition("=")
        if not sep or line.lstrip().startswith(("#", ";")):
            continue
        if re.search(r"password|passwd|secret|token|key|auth|webhook|rcon|discord|credential", key, re.I):
            value = "[скрыто]"
        rows.append(key + "=" + value)
    return "\n".join(rows)


def query(files, action, argument, text):
    validate(action, argument, text)
    if action == "profiles":
        rows = []
        for path in names(files):
            try:
                info = summary(parse(read(files, path)[1].text))
            except Failure as error:
                info = str(error)
            rows.append(f"{path}\n{info}")
        return "\n\n".join(rows) or "В каталоге нет профилей."
    if not argument:
        choices = names(files)
        if len(choices) != 1:
            return "Укажите профиль. Доступны " + (", ".join(choices) or "—")
        argument = choices[0]
    first = filename(argument)
    document = read(files, first)[1]
    if action == "profile_config":
        return first + "\n" + public_config(document.text)
    left = parse(document.text)
    if action == "profile_mods":
        return first + "\n" + summary(left)
    second = filename(text)
    right = parse(read(files, second)[1].text)
    rows = []
    for key in KEYS:
        a = dict.fromkeys(items(left.get(key, "")))
        b = dict.fromkeys(items(right.get(key, "")))
        rows.append(key)
        for name, values in ((first, left), (second, right)):
            if key not in values:
                rows.append(f"{name} · ключ отсутствует")
        for label, group in (("Общие", [x for x in a if x in b]),
                             ("Только " + first, [x for x in a if x not in b]),
                             ("Только " + second, [x for x in b if x not in a])):
            rows.append(f"{label} · {'; '.join(group) or '—'}")
    return "\n".join(rows)


def prepare(files, action, argument, text=""):
    validate(action, argument, text)
    target = filename(argument)
    source = ""
    original = None
    values = {}
    if action == "create_profile":
        if text:
            source = filename(text)
            original, document = read(files, source)
            values = parse(document.text)
        template = PROFILE_TEMPLATE.format(name=target[:-4])
        data = replace(template, values).encode("utf-8")
        if len(data) > MAX_FILE_SIZE:
            raise Failure("INVALID_DATA", "Размер нового INI превышает 2 МиБ.")
        check_free(files, target, data)
        detail = f"Создать {target} из шаблона Build 42 без запуска. PublicName={target[:-4]}."
        if source:
            detail += f"\nПеренести из {source}\n{summary(values)}"
        return Plan(action, target, None, data, source, original, detail)
    if action not in PROFILE_WRITE:
        raise Failure("UNSUPPORTED_ACTION")
    before, document = read(files, target)
    current = parse(document.text)
    if action in {"merge_mods", "sync_mods"}:
        source = filename(text)
        original, other = read(files, source)
        values = parse(other.text)
        if action == "sync_mods" and set(values) != set(KEYS):
            raise Failure("INVALID_DATA", "Неполный источник для замены.\n" + summary(values))
        requested = {key: items(value) for key, value in values.items()}
    else:
        requested = changes(text)

    rows = [f"{action} · {target}" + (f" ← {source}" if source else "")]
    updates = {}
    removed_count = 0
    for key, entries in requested.items():
        raw = current.get(key, "")
        prior = items(raw)
        existing = set(prior)
        selected = set(entries)
        added, removed = [], []
        if action == "sync_mods":
            updates[key] = values[key]
            added = [v for v in entries if v not in existing]
            removed = [v for v in prior if v not in selected]
            rows.append(f"{key} · полная замена\nБыло · {raw}\nСтанет · {values[key]}")
        elif action == "remove_mods":
            missing = [v for v in entries if v not in existing]
            if missing:
                rows.append(f"{key} · нет в профиле · {'; '.join(missing)}")
            removed = [v for v in prior if v in selected]
            if removed:
                updates[key] = ";".join(v for v in raw.split(";") if v.strip() not in selected)
        else:
            added = [v for v in dict.fromkeys(entries) if v not in existing]
            if added:
                prefix = raw + (";" if prior and not raw.rstrip().endswith(";") else "")
                updates[key] = prefix + ";".join(added)
        if added:
            rows.append(f"{key} · добавить · {'; '.join(added)}")
        if removed:
            rows.append(f"{key} · удалить · {'; '.join(removed)}")
        removed_count += len(removed)
    data = document.encode(replace(document.text, updates))
    return Plan(action, target, before, data, source, original, "\n".join(rows),
                action == "sync_mods" or removed_count > 1)


def commit(files, plan):
    if plan.source and read(files, plan.source)[0] != plan.original:
        raise Failure("INVALID_DATA", "Источник изменился. Повторите запрос.")
    backup = None
    if plan.before is None:
        check_free(files, plan.target, plan.data)
    else:
        if read(files, plan.target)[0] != plan.before:
            raise Failure("FILE_WRITE_ERROR", "Цель изменилась. Перечитайте профиль.")
        if plan.before.data == plan.data:
            return "Без изменений. " + plan.detail
        try:
            backup = write_backup(files, plan.target, plan.before.data)
        except Exception as error:
            raise classify(error, "FILE_WRITE_ERROR", "Не создана резервная копия.") from error
    saved = f" Резервная копия · {backup}." if backup else ""
    try:
        files.save(plan.target, plan.before, plan.data)
    except (VersionConflict, FileExistsError) as error:
        if plan.before is None:
            raise Failure("NAME_CONFLICT", plan.target) from error
        raise Failure("PARTIAL_FAILURE", "Цель изменилась. Запись отменена." + saved) from error
    except Exception as error:
        failure = classify(error, "FILE_WRITE_ERROR", plan.target)
        # A dropped SFTP acknowledgement does not imply the rename failed.
        try:
            actual = read(files, plan.target)[0]
        except Failure as probe:
            if probe.code == "FILE_NOT_FOUND" and plan.before is None:
                raise failure from error
            raise Failure("PARTIAL_FAILURE", f"Запись не подтверждена. {failure} Проверка · {probe}{saved}") from error
        state = ("Профиль не изменён." if actual == plan.before else
                 "Данные совпадают с планом, публикация не подтверждена." if actual.data == plan.data else
                 "Данные отличаются от плана. Проверьте конфигурацию.")
        raise Failure("PARTIAL_FAILURE", f"{failure} {state}{saved}") from error
    try:
        actual, document = read(files, plan.target)
        if actual.data != plan.data or plan.target not in names(files):
            raise Failure("FILE_WRITE_ERROR", "Содержимое или список профилей не совпадает.")
        if plan.source and read(files, plan.source)[0] != plan.original:
            raise Failure("INVALID_DATA", "Источник изменился во время операции.")
    except Exception as error:
        raise Failure("PARTIAL_FAILURE", f"{plan.target} записан. Проверка не пройдена. {classify(error)}{saved}") from error
    result = "Создан" if plan.before is None else "Обновлён"
    if plan.before is None:
        options = summary(parse(document.text))
        if plan.source:
            options = summary(parse(TextFile.from_snapshot(plan.original).text))
    else:
        options = plan.detail
    return (f"{result} профиль {plan.target} · запись и список профилей проверены. Запуск не выполнялся.\n"
            + (f"{plan.source} не изменён.\n" if plan.source else "") + options + saved)


def create_profile(files, name):
    return commit(files, prepare(files, "create_profile", name))
