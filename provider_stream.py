"""Normalize provider stream events without exposing raw reasoning or tool output."""

import json
from collections import deque
from assistant_errors import Failure, cli_failure
from queue import Empty, Full, Queue
from subprocess import TimeoutExpired
from threading import Event, Thread
from time import monotonic


def _event_data(response, cancel):
    fields = []
    for line in response:
        if cancel.is_set():
            raise ValueError("Запрос прерван.")
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            fields.append(line[5:].removeprefix(b" "))
        elif not line and fields:
            yield b"\n".join(fields)
            fields.clear()
    if fields:
        yield b"\n".join(fields)


def api_stream(response, cancel, progress):
    for data in _event_data(response, cancel):
        if data == b"[DONE]":
            break
        event = json.loads(data)
        if not isinstance(event, dict):
            raise ValueError("Некорректное событие провайдера.")
        kind = event.get("type")
        item = event.get("item")
        if kind == "response.output_item.added" and isinstance(item, dict) and item.get("type") == "reasoning":
            progress("Рассуждение")
        elif kind == "response.output_text.delta":
            progress("Получение ответа")
        elif kind == "response.completed":
            if not isinstance(event.get("response"), dict):
                raise ValueError("Некорректный ответ провайдера.")
            return event["response"]
        elif kind in {"error", "response.failed", "response.incomplete"}:
            raise Failure("PROVIDER_ERROR", kind)
    raise ValueError("Провайдер завершил поток без готового ответа.")


def cli_stream(process, provider, prompt, cancel, progress):
    lines = Queue(maxsize=32)
    closed = Event()

    diagnostics = deque(maxlen=16)

    def drain_errors():
        for chunk in iter(lambda: process.stderr.read(1024), ""):
            diagnostics.append(chunk)

    def drain():
        try:
            for line in process.stdout:
                while not closed.is_set():
                    try:
                        lines.put(line, timeout=0.25)
                        break
                    except Full:
                        continue
        finally:
            while not closed.is_set():
                try:
                    lines.put(None, timeout=0.25)
                    break
                except Full:
                    continue

    def send():
        try:
            with process.stdin:
                process.stdin.write(prompt)
        except (BrokenPipeError, OSError):
            pass

    errors = Thread(target=drain_errors, daemon=True)
    if getattr(process, "stderr", None) is not None:
        errors.start()
    Thread(target=drain, daemon=True).start()
    Thread(target=send, daemon=True).start()
    deadline = monotonic() + 180
    output = None
    try:
        while not cancel.is_set() and monotonic() < deadline:
            try:
                line = lines.get(timeout=0.25)
            except Empty:
                continue
            if line is None:
                status = process.wait(timeout=2)
                if errors.ident is not None:
                    errors.join(timeout=1)
                if status == 0 and output is not None:
                    return output
                raise cli_failure(status, "".join(diagnostics))
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if provider == "codex":
                item = event.get("item", {})
                if item.get("type") == "reasoning":
                    progress("Рассуждение")
                elif kind == "item.completed" and item.get("type") == "agent_message":
                    progress("Получение ответа")
                    output = item.get("text")
            elif kind == "stream_event":
                content = event.get("event", {})
                block = content.get("content_block", {})
                if block.get("type") == "thinking":
                    progress("Рассуждение")
                elif block.get("type") == "text":
                    progress("Получение ответа")
            elif kind == "result" and not event.get("is_error") and "structured_output" in event:
                output = json.dumps(event["structured_output"])
    except TimeoutExpired as error:
        raise Failure("TIMEOUT", "CLI") from error
    finally:
        closed.set()
        if process.poll() is None:
            process.kill()
        process.wait()
    if cancel.is_set():
        raise ValueError("Запрос прерван.")
    raise Failure("TIMEOUT", "CLI")
