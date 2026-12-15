"""Profile-scoped Qt conversations, context and configuration review."""

import hashlib
import json
from difflib import unified_diff
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QFileDialog, QComboBox, QHBoxLayout, QLabel, QListWidget, QMenu, QPlainTextEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from assistant_server_tools import QUERIES, archive, backup_target, diagnose, profile_path, query, write_backup
from execution_trace import ExecutionTrace, STATUS, trace_output

SLASH = {
    "/status": ("status", "Состояние сервера"),
    "/logs": ("logs", "Консоль сервера"),
    "/mods": ("mods", "Моды и плагины"),
    "/diff": ("diff", "Показать предложенную правку"),
    "/backup": ("backup", "Создать копию указанного конфига"),
    "/backups": ("backups", "Найти копии конфига"),
    "/restore": ("restore", "Открыть diff для восстановления из .bak"),
    "/tree": ("tree", "Показать файлы каталога"),
    "/find": ("find", "Найти файлы по шаблону каталог|шаблон"),
    "/info": ("file_info", "Размер и права файла"),
    "/tail": ("tail", "Последние строки выбранного журнала"),
    "/sha256": ("checksum", "Вычислить SHA-256 файла"),
    "/diagnose": ("diagnose", "Найти ошибки в последнем журнале"),
    "/archive": ("archive", "Сохранить каталог в локальный ZIP"),
}
ROLES = {"user": "Вы", "assistant": "Ассистент", "tool": "Клиент"}


class AgentWorkspaceMixin:
    def setup_workspace(self, layout):
        self.threads = []
        self.thread = None
        self.thread_scope = None
        self.context = None
        self.change = None
        self.steps = 0
        self.trace = None
        self.trace_cache = {}
        self.pending_reply = ""
        self.progress_states = []

        body = QHBoxLayout()
        sidebar = QVBoxLayout()
        new = QPushButton("＋ Задача")
        new.clicked.connect(self.new_thread)
        sidebar.addWidget(new)
        self.thread_list = QListWidget()
        self.thread_list.setAccessibleName("История задач")
        self.thread_list.setFixedWidth(138)
        self.thread_list.setWordWrap(True)
        self.thread_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.thread_list.currentRowChanged.connect(self.select_thread)
        sidebar.addWidget(self.thread_list, 1)
        body.addLayout(sidebar)
        conversation = QVBoxLayout()
        body.addLayout(conversation, 1)
        layout.addLayout(body, 1)
        self.model = QLabel()
        self.model.setTextFormat(Qt.TextFormat.PlainText)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        self.reasoning = QComboBox()
        self.reasoning.setAccessibleName("Уровень рассуждения")
        for label, effort in (("Как у модели", ""), ("Низкое", "low"),
                              ("Среднее", "medium"), ("Высокое", "high")):
            self.reasoning.addItem(label, effort)
        self.reasoning.setCurrentIndex(max(0, self.reasoning.findData(
            self.settings.value("reasoning", ""))))
        self.reasoning.currentIndexChanged.connect(
            lambda: self.settings.setValue("reasoning", self.reasoning.currentData()))
        model_row.addWidget(self.reasoning)
        conversation.addLayout(model_row)
        return conversation

    def setup_review(self, layout):
        self.review = QWidget()
        group = QVBoxLayout(self.review)
        group.setContentsMargins(0, 0, 0, 0)
        self.diff_title = QLabel()
        self.diff_title.setTextFormat(Qt.TextFormat.PlainText)
        group.addWidget(self.diff_title)
        self.diff_view = QPlainTextEdit(readOnly=True)
        self.diff_view.setObjectName("agentDiff")
        self.diff_view.setAccessibleName("Предпросмотр изменений конфигурации")
        self.diff_view.setMaximumHeight(104)
        self.diff_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        group.addWidget(self.diff_view)
        row = QHBoxLayout()
        self.apply_change = QPushButton("Применить")
        self.rollback_change = QPushButton("Откатить")
        self.apply_change.clicked.connect(lambda: self.commit_change(False))
        self.rollback_change.clicked.connect(lambda: self.commit_change(True))
        row.addWidget(self.apply_change)
        row.addWidget(self.rollback_change)
        row.addStretch()
        group.addLayout(row)
        layout.addWidget(self.review)
        self.review.hide()
        self.mode.currentIndexChanged.connect(self.update_review)

    def setup_context(self, group, row):
        self.context_label = QPushButton()
        self.context_label.clicked.connect(self.clear_context)
        group.addWidget(self.context_label)
        self.context_label.hide()
        commands = QPushButton("/")
        commands.setAccessibleName("Команды ассистента")
        menu = QMenu(commands)
        labels = {command: label for command, (_, label) in SLASH.items()}
        labels.update(getattr(self, "extra_commands", {}))
        for command, label in labels.items():
            action = menu.addAction(f"{command} · {label}")
            action.triggered.connect(lambda _checked=False, cmd=command: self.enter_slash(cmd))
        commands.setMenu(menu)
        row.insertWidget(0, commands)

    def enter_slash(self, command):
        self.message.setPlainText(command + (" " if command not in {"/status", "/logs", "/mods", "/diff", "/diagnose"} else ""))
        self.message.moveCursor(QTextCursor.MoveOperation.End)
        self.message.setFocus()

    def attach_context(self, label, text):
        if not text.strip():
            return
        self.sync_threads()
        self.context = (label[:120], text[-12000:])
        self.context_label.setText(label[:36] + "  ×")
        self.context_label.setToolTip(label)
        self.context_label.show()
        if self.isVisible():
            self.message.setFocus()

    def clear_context(self):
        self.context = None
        self.context_label.hide()

    def history_key(self):
        connection, session, _files = self.current_scope()
        profile = getattr(connection, "profile", None) or getattr(self.window, "profile", None)
        host = getattr(session, "host", "") or getattr(connection, "host", "")
        if profile is not None:
            identity = [str(getattr(profile, field, "")) for field in
                        ("mode", "host", "port", "directory")]
        else:
            identity = [str(host), str(getattr(session, "directory", ""))]
        if not any(identity):
            return "threads/unconnected"
        return "threads/" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def sync_threads(self):
        key = self.history_key()
        if self.thread_scope == key:
            return
        self.thread_scope = key
        self.trace_cache.clear()
        self.threads = []
        if not self.window.demo:
            try:
                rows = json.loads(self.settings.value(key, "[]"))
                self.threads = [
                    row for row in rows if isinstance(row, dict)
                    and isinstance(row.get("title"), str)
                    and isinstance(row.get("messages"), list)
                    and all(isinstance(item, dict) and item.get("role") in (*ROLES, "trace")
                            and isinstance(item.get("content"), str) for item in row["messages"])
                ][:30]
            except (TypeError, ValueError):
                pass
        self.thread = None
        self.refresh_threads(0 if self.threads else -1)

    def refresh_threads(self, row):
        self.thread_list.blockSignals(True)
        self.thread_list.clear()
        for thread in self.threads:
            self.thread_list.addItem(thread["title"])
            self.thread_list.item(self.thread_list.count() - 1).setToolTip(thread["title"])
        self.thread_list.setCurrentRow(row)
        self.thread_list.blockSignals(False)
        self.select_thread(row)

    def new_thread(self):
        if self.job:
            return
        self.sync_threads()
        self.threads.insert(0, {"title": "Новая задача", "messages": []})
        del self.threads[30:]
        self.refresh_threads(0)

    def select_thread(self, row):
        if self.job and self.thread_scope == self.history_key() and self.thread in self.threads:
            self.thread_list.blockSignals(True)
            self.thread_list.setCurrentRow(self.threads.index(self.thread))
            self.thread_list.blockSignals(False)
            return
        self.thread = self.threads[row] if 0 <= row < len(self.threads) else None
        self.replay_thread()
        self.trace = None
        self.pending_reply = ""
        self.snapshots.clear()
        self.change = None
        self.review.hide()
        self.clear_context()

    def replay_thread(self):
        self.history = []
        self.transcript.clear()
        for item in self.thread["messages"] if self.thread else ():
            role = item["role"]
            if role == "trace":
                self.replay_trace(item)
            else:
                self.transcript.append(f"{ROLES[role]} · {item['content']}", role)
                self.history.append(item)

    def replay_trace(self, item):
        trace = ExecutionTrace()
        self.transcript.add_row(trace)
        steps = item.get("steps")
        if not isinstance(steps, list):
            steps = []
        identifier = item.get("id")
        cached = self.trace_cache.get(identifier, {}) if isinstance(identifier, str) else {}
        for index, step in enumerate(steps[:40]):
            if isinstance(step, str):
                trace.add_status(step)
            elif isinstance(step, list) and len(step) == 4 and all(isinstance(value, str) for value in step):
                title, category, environment, state = step
                command, output = cached.get(index, ("", "Подробный вывод доступен в текущем сеансе."))
                row = trace.add_step(title, category, environment, command)
                row.finish(state if state in STATUS else "done", output)
        trace.set_title(item["content"])

    def start_operation(self, name, category, *, environment="", command=""):
        if self.trace is None:
            self.trace = ExecutionTrace()
            self.transcript.add_row(self.trace)
        self.progress_states = []
        if not environment:
            environment = {"file": "SFTP" if self.scope and self.scope[1] else "Файловая система",
                           "console": "SSH" if self.scope and self.scope[1] else "Консоль сервера",
                           "web": "HTTPS", "request": "Провайдер"}[category]
        if self.key:
            command = command.replace(self.key, "[скрыто]")
        title = name
        if command and category != "request":
            sample = " ".join(command.split())
            title += " · " + (sample[:34] + "…" if len(sample) > 34 else sample)
        self.operation = self.trace.add_step(title, category, environment, command)

    def finish_operation(self, state, detail):
        if self.operation is None:
            return
        if self.operation.category == "request" and self.progress_states:
            detail = "\n".join((*self.progress_states, detail))
        if self.key:
            detail = detail.replace(self.key, "[скрыто]")
        self.operation.finish(state, trace_output(detail))
        self.operation = None

    def finish_turn(self, *, demo=False):
        if self.trace is not None:
            trace, self.trace = self.trace, None
            trace.complete(elapsed=4 if demo else None, expand=demo)
            identifier = uuid4().hex
            steps, outputs = [], {}
            for row in trace.rows:
                if row in trace.steps:
                    # Command arguments and tool output stay in memory, outside profile history.
                    title = row.name.split(" · ", 1)[0]
                    steps.append([title, row.category, row.environment, row.state])
                    outputs[len(steps) - 1] = (row.command, row.detail)
                else:
                    steps.append(row.text()[:300])
            self.trace_cache[identifier] = outputs
            if len(self.trace_cache) > 24:
                self.trace_cache.pop(next(iter(self.trace_cache)))
            self.record_message("trace", trace.title, id=identifier, steps=steps)
        reply, self.pending_reply = self.pending_reply, ""
        if reply:
            self.post("assistant", reply)

    def record_message(self, role, content, **fields):
        if not self.thread or not content.strip():
            return
        messages = self.thread["messages"]
        if role == "user" and not messages:
            self.thread["title"] = " ".join(content.split())[:55]
            row = self.thread_list.currentItem()
            if row:
                row.setText(self.thread["title"])
                row.setToolTip(self.thread["title"])
        messages.append({"role": role, "content": content[:16000], **fields})
        del messages[:-72]
        if not self.window.demo:
            self.settings.setValue(self.thread_scope, json.dumps(self.threads, ensure_ascii=False))

    def slash(self, message, flag):
        command, _, argument = message.partition(" ")
        if command not in SLASH:
            return False
        action = SLASH[command][0]
        if action == "diff":
            if self.change:
                self.review.show()
            else:
                self.post("tool", "Нет подготовленной правки.")
        elif self.window.demo and action in {"status", "mods", "backup"}:
            sample = {
                "status": "Демонстрационный сервер работает. Игроков: 0.",
                "mods": "Демонстрационный профиль без установленных модов.",
                "backup": "При применении правки клиент создаст резервную копию рядом с файлом.",
            }
            self.post("tool", sample[action])
        elif action == "archive":
            self.export_archive(argument.strip(), flag)
        elif action == "backup":
            self.backup_config(argument.strip(), flag)
        else:
            self.apply_result({"action": action, "argument": argument.strip(), "text": ""}, flag)
        return True

    def admin_action(self, action, argument, flag, *, follow):
        if action not in {*QUERIES, "backup", "restore", "diagnose", "archive"}:
            return False
        if action == "archive":
            self.export_archive(argument, flag)
            return True
        if action == "backup":
            self.backup_config(argument, flag, follow=follow)
            return True
        if self.window.demo or not self.scope or self.scope[2] is None:
            self.post("tool", "Для этой операции нужен подключённый файловый профиль.")
            return True
        files = self.scope[2]
        if action == "restore":
            if self.mode.currentData() == "read-only":
                self.post("tool", "Восстановление требует разрешения на запись.")
                return True
            try:
                target = backup_target(argument)
                self.validate_config(target)
            except ValueError as error:
                self.post("tool", str(error))
                return True

            def read_backup():
                return target, files.read(target), files.read(argument)

            self.start_operation("Подготовка восстановления", "file", command=argument)
            self.set_job(self.executor.submit(read_backup), flag, "restore-config")
            return True

        def run_query():
            output = (diagnose(self.profile_log(files)) if action == "diagnose"
                      else query(files, action, argument, self.validate_config))
            return "", None, output

        self.start_operation("Диагностика журнала" if action == "diagnose" else QUERIES[action],
                             "file", command=f"{action} {argument}".strip())
        self.set_job(self.executor.submit(run_query), flag, "follow" if follow else "tool")
        return True

    def prepare_restore(self, result):
        target, (current, before), (backup, after) = result
        if self.mode.currentData() == "read-only":
            self.finish_operation("cancelled", "Режим доступа изменился.")
            return
        if current.data == backup.data:
            self.finish_operation("done", "Конфигурация уже совпадает с этой копией.")
            return
        self.change = {"name": target, "scope": self.scope, "before": current,
                       "after": backup.data, "applied": None}
        self.show_diff(target, before.text, after.text)
        self.finish_operation("done", "Diff восстановления готов.")

    def export_archive(self, directory, flag):
        try:
            profile_path(directory)
        except ValueError as error:
            self.post("tool", str(error))
            return
        scope = self.scope
        if self.window.demo or not scope or scope[2] is None:
            self.post("tool", "Подключите файловый профиль.")
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Сохранить копию каталога. Для копии мира сначала остановите сервер.",
            directory.rsplit("/", 1)[-1] + ".zip", "ZIP (*.zip)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not destination or scope != self.current_scope() or flag.is_set():
            return
        self.start_operation("Экспорт каталога", "file", command=directory)
        files = self.archive_files(scope[2], directory)
        self.set_job(self.executor.submit(archive, files, directory, destination, flag), flag, "file-export")

    @staticmethod
    def archive_files(files, directory):
        return files

    def update_review(self):
        change = self.change
        writable = not self.job and self.mode.currentData() != "read-only"
        self.apply_change.setEnabled(bool(change and writable and change["applied"] is None))
        self.rollback_change.setEnabled(bool(change and writable and change["applied"] is not None))

    def show_diff(self, filename, before, after):
        self.diff_title.setText(filename)
        self.diff_view.clear()
        cursor = self.diff_view.textCursor()
        for line in unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                 fromfile="Текущая версия", tofile="Предложение", lineterm=""):
            style = QTextCharFormat()
            if line.startswith("+"):
                style.setForeground(QColor("#55e5ca"))
            elif line.startswith("-"):
                style.setForeground(QColor("#f48771"))
            cursor.insertText(line.rstrip("\n") + "\n", style)
        self.diff_view.moveCursor(QTextCursor.MoveOperation.Start)
        self.review.show()
        self.update_review()

    def stage_change(self, filename, replacement):
        snapshot = self.snapshots.get(filename)
        if snapshot is None:
            self.post("tool", "Сначала прочитайте текущую версию файла.")
            return
        document = self.text_file.from_snapshot(snapshot)
        try:
            data = document.encode(replacement)
        except ValueError as error:
            self.post("tool", str(error))
            return
        if data == snapshot.data:
            self.post("tool", "Конфигурация уже содержит предложенный текст.")
            return
        self.change = {"name": filename, "scope": self.scope, "before": snapshot,
                       "after": data, "applied": None}
        self.show_diff(filename, document.text, replacement)

    write_backup = staticmethod(write_backup)

    def backup_config(self, filename, flag, *, follow=False):
        if not filename and self.change:
            filename = self.change["name"]
        try:
            self.validate_config(filename)
        except ValueError as error:
            self.post("tool", str(error))
            return
        if self.mode.currentData() == "read-only":
            self.post("tool", "Укажите поддерживаемый конфиг и разрешите запись.")
            return
        files = self.scope[2]
        if files is None:
            self.post("tool", "Подключите файловый профиль.")
            return
        if not self.confirm_action("backup", filename, "") or self.scope != self.current_scope():
            return
        if self.mode.currentData() == "read-only":
            return

        def backup():
            snapshot, _ = files.read(filename)
            return self.write_backup(files, filename, snapshot.data)

        self.start_operation("Резервная копия", "file", command=f"backup {filename}")
        self.set_job(self.executor.submit(backup), flag, "backup-follow" if follow else "backup")

    def commit_change(self, rollback):
        change = self.change
        if (not change or self.job or self.mode.currentData() == "read-only"
                or change["scope"] != self.current_scope()
                or rollback != (change["applied"] is not None)):
            return
        if self.window.demo:
            change["applied"] = None if rollback else True
            self.post("tool", "Демонстрация · " + ("откат выполнен" if rollback else "правка применена"))
            self.update_review()
            return
        files = self.scope[2]
        filename = change["name"]
        expected = change["applied"] if rollback else change["before"]
        data = change["before"].data if rollback else change["after"]

        def commit():
            actual, _ = files.read(filename)
            if actual != expected:
                raise ValueError("Файл изменился. Перечитайте конфигурацию.")
            backup = None if rollback else self.write_backup(files, filename, expected.data)
            snapshot = files.save(filename, expected, data)
            return snapshot, backup

        self.start_operation("Откат" if rollback else "Применение правки", "file",
                             environment="Config Diff", command=filename)
        self.set_job(self.executor.submit(commit), self.new_flag(), "rollback" if rollback else "patch")

    def seed_demo(self):
        self.scope = self.current_scope()
        self.sync_threads()
        self.threads = [
            {"title": "Проверка конфигурации", "messages": []},
            {"title": "Инвентаризация модов", "messages": [
                {"role": "user", "content": "Покажи список модов."}]},
            {"title": "Разбор журнала запуска", "messages": [
                {"role": "user", "content": "Проверь последние сообщения сервера."}]},
        ]
        self.refresh_threads(0)
        pz = "servertest.ini" in self.configs
        filename = "servertest.ini" if pz else "server.properties"
        before, after = ("MaxPlayers=64", "MaxPlayers=24") if pz else ("view-distance=10", "view-distance=8")
        self.post("user", "Сверь конфигурацию сервера и проверь, кто онлайн.")
        self.start_operation("Рассуждение", "request", environment="Демо")
        self.finish_operation("done", "Сравнить настройки нагрузки и проверить список игроков.")
        self.start_operation("Чтение конфига", "file", environment="SFTP", command=f"read {filename}")
        self.finish_operation("done", before)
        self.trace.add_status("✓ Конфигурация прочитана")
        command = "players" if pz else "list"
        self.start_operation("Команда сервера", "console", environment="SSH", command=command)
        self.finish_operation("done", "Players connected (2): Rose, Morgan" if pz
                              else "There are 2 players online: Alex, Steve")
        self.trace.steps[-1].header.setChecked(True)
        self.pending_reply = f"Сейчас онлайн двое. Предлагаю снизить нагрузку настройкой в {filename}."
        self.finish_turn(demo=True)
        self.change = {"name": filename, "scope": self.scope, "applied": None}
        self.show_diff(filename, before + "\n", after + "\n")
