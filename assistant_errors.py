"""Typed assistant failures. Never log arbitrary responses, commands or file contents."""

import logging
import re
from subprocess import TimeoutExpired
from urllib.error import HTTPError, URLError


MESSAGES = {
    "PROVIDER_ERROR": "Провайдер не смог подготовить ответ.",
    "UNSUPPORTED_ACTION": "Действие не поддерживается.",
    "ACCESS_DENIED": "Недостаточно прав. Проверьте режим доступа и разрешения.",
    "FILE_NOT_FOUND": "Файл не найден.",
    "NAME_CONFLICT": "Имя занято. Выберите другое имя профиля.",
    "FILE_READ_ERROR": "Не удалось прочитать данные.",
    "FILE_WRITE_ERROR": "Не удалось записать данные.",
    "CLI_ERROR": "Ошибка выполнения CLI.",
    "API_ERROR": "Ошибка API.",
    "TIMEOUT": "Истекло время ожидания.",
    "INVALID_DATA": "Некорректные данные.",
    "PARTIAL_FAILURE": "Не все этапы подтверждены.",
}


class Failure(ValueError):
    def __init__(self, code, detail=""):
        self.code = code
        super().__init__(f"[{code}] {MESSAGES[code]} {detail}".rstrip())


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Failure("INVALID_DATA", "Повторяющиеся поля JSON.")
    return result


def classify(error, default="FILE_READ_ERROR", context=""):
    if isinstance(error, Failure):
        return error
    code = default
    cause = error
    while cause is not None:
        if isinstance(cause, HTTPError):
            code = "ACCESS_DENIED" if cause.code in (401, 403) else (
                "TIMEOUT" if cause.code in (408, 504) else "API_ERROR")
            context += f" HTTP {cause.code}."
            if cause.code == 429:
                context += " Проверьте лимиты запросов."
            elif cause.code >= 500:
                context += " Сервис временно недоступен."
            break
        if isinstance(cause, (TimeoutError, TimeoutExpired)) or (
                isinstance(cause, RuntimeError) and str(cause).startswith("Истекло время")):
            code = "TIMEOUT"
            break
        if isinstance(cause, PermissionError):
            code = "ACCESS_DENIED"
            break
        if isinstance(cause, FileNotFoundError) and default.startswith("FILE_"):
            code = "FILE_NOT_FOUND"
        elif isinstance(cause, (ConnectionError, EOFError, URLError)):
            context += " Проверьте сетевое соединение."
        elif isinstance(cause, OSError) and cause.errno:
            context += f" Код ОС {cause.errno}."
        elif isinstance(cause, ValueError) and default.startswith("FILE_"):
            code = "INVALID_DATA"
        cause = cause.reason if isinstance(cause, URLError) and isinstance(cause.reason, Exception) else cause.__cause__
    return Failure(code, context)


def log_failure(error, stage):
    # Only types and numeric codes go to diagnostic logs.
    chain = []
    cause = error
    while cause is not None:
        chain.append(f"{type(cause).__name__}({getattr(cause, 'code', None) or getattr(cause, 'errno', '')})")
        if isinstance(cause, Failure) and hasattr(cause, "exit_status"):
            chain.append(f"exit={cause.exit_status} stderr={cause.diagnostic}")
        cause = cause.__cause__
    logging.getLogger("serverdeck.assistant").warning("%s: %s", stage, " <- ".join(chain))


def cli_failure(status, stderr):
    # CLI may echo prompt, environment, keys or INI lines. Extract known diagnostics only.
    hints = re.findall(
        r"permission denied|access denied|unauthorized|forbidden|not logged in|authentication failed|"
        r"rate limit|quota exceeded|model not found|unknown option|unexpected argument|"
        r"connection refused|connection reset|network unreachable|timed out|invalid api key|"
        r"command not found|no such file or directory|out of memory|bad request|HTTP [45]\d\d",
        stderr or "", re.I)
    detail = ", ".join(dict.fromkeys(h.lower() for h in hints))
    code = "CLI_ERROR"
    if "timed out" in detail:
        code = "TIMEOUT"
    elif any(x in detail for x in ("denied", "unauthorized", "forbidden")):
        code = "ACCESS_DENIED"
    suffix = detail or ("неизвестная ошибка, вывод скрыт" if stderr else "нет диагностики")
    failure = Failure(code, f"Код выхода {status}. stderr · {suffix}.")
    failure.exit_status = status
    failure.diagnostic = detail
    return failure
