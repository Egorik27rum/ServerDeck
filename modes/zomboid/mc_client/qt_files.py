"""Background file operations and conflict resolution for the Qt workspace."""

from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QTreeWidgetItem, QVBoxLayout,
)

from .file_preview import FilePreview, is_archive
from .qt_preview import PreviewDialog
from .sftp_files import ServerFiles, TextFile, VersionConflict


PATH = Qt.ItemDataRole.UserRole
DIRECTORY = PATH + 1
LOADED = PATH + 2


class FileWorkspace(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sftp")
        self.files = None
        self.job = None
        self.archive_prompt = None
        self.root_loaded = False
        self.refresh_pending = False
        self.timer = QTimer(self, interval=75)
        self.timer.timeout.connect(self.finish_job)
        self.timer.start()
        self.window.tree.itemExpanded.connect(self.expand)
        self.window.save.clicked.connect(self.save)
        self.update_controls()

    def attach(self, session, *, files=None):
        if self.job is not None:
            self.job[0].cancel()
            self.job = None
        self.refresh_pending = False
        self.window.copied_remote_file = None
        self.files = files if files is not None else ServerFiles(session) if session else None
        self.root_loaded = False
        self.window.tree.clear()
        if session:
            self.refresh_tree()
        else:
            self.set_status("Отключено")

    def retry_tree(self):
        if self.files and self.job is None and not self.root_loaded:
            self.refresh_tree()

    def refresh_tree(self):
        if not self.files or self.job is not None:
            self.refresh_pending = bool(self.files)
            return
        self.refresh_pending = False
        self.submit("Загрузка дерева…", self.files.list, "",
                    completed=self.replace_root)

    def refresh_loaded_directories(self, paths):
        if not self.files or self.job is not None:
            return
        items = {}
        for path in paths:
            item = self.window.tree.topLevelItem(0)
            for part in path.split("/") if path else ():
                if item is None:
                    break
                item = next((item.child(i) for i in range(item.childCount())
                             if item.child(i).data(0, DIRECTORY) and item.child(i).text(0) == part), None)
            if item is not None and item.data(0, LOADED):
                items[path] = item
        if not items:
            return
        files = self.files

        def read_entries():
            return {path: files.list(path) for path in items}

        def refresh(results):
            for path, entries in sorted(results.items(), key=lambda pair: -len(pair[0].split("/")) if pair[0] else 0):
                self.update_directory(items[path], entries)
            self.window.filter_tree(self.window.filter.text())

        self.submit("Обновление файлов…", read_entries, completed=refresh)

    def update_directory(self, directory, entries):
        base = directory.data(0, PATH)
        existing = {directory.child(i).data(0, PATH): directory.child(i)
                    for i in range(directory.childCount())}
        with QSignalBlocker(self.window.tree):
            for name, folder in entries:
                path = f"{base}/{name}" if base else name
                child = existing.pop(path, None)
                if child is not None and child.data(0, DIRECTORY) != folder:
                    directory.removeChild(child)
                    child = None
                if child is None:
                    self.make_item(directory, name, path, folder)
            for child in existing.values():
                directory.removeChild(child)
            directory.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)

    def replace_root(self, entries):
        tree = self.window.tree
        with QSignalBlocker(tree):
            tree.clear()
            root = self.make_item(tree, getattr(self.files, "name", "Zomboid/Server"), "", True)
            self.fill_directory(root, entries)
            root.setExpanded(True)
        self.root_loaded = True
        self.window.filter_tree(self.window.filter.text())

    def expand(self, item):
        if item.data(0, DIRECTORY) and not item.data(0, LOADED) and self.job is None and self.files:
            path = item.data(0, PATH)
            self.submit("Загрузка папки…", self.files.list, path,
                        completed=lambda entries: self.fill_directory(item, entries),
                        failed=lambda: item.setExpanded(False))

    def make_item(self, parent, name, path, directory):
        item = QTreeWidgetItem(parent, [name if directory else "·   " + name])
        item.setData(0, PATH, path)
        item.setData(0, DIRECTORY, directory)
        if directory:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return item

    def fill_directory(self, directory, entries):
        directory.setData(0, LOADED, True)
        directory.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
        base = directory.data(0, PATH)
        for name, folder in entries:
            path = f"{base}/{name}" if base else name
            self.make_item(directory, name, path, folder)
        self.window.filter_tree(self.window.filter.text())

    def open(self, item):
        if self.files is None or self.job is not None or item.data(0, DIRECTORY):
            return
        path = item.data(0, PATH)
        if path is None:
            return
        self.open_path(path)

    def search(self, query):
        if self.files is not None and self.job is None:
            self.submit("Поиск файлов…", self.files.search, query,
                        completed=lambda result: self.window.show_search_results(query, *result))

    def open_path(self, path):
        if self.files is None or self.job is not None:
            return
        host = getattr(self.files.session, "file_scope", self.files.session.host)
        existing = self.window.find_tab(path, host)
        if existing >= 0:
            self.window.tabs.setCurrentIndex(existing)
            return
        if is_archive(path):
            if self.archive_prompt is not None:
                return
            files = self.files
            prompt = QMessageBox(QMessageBox.Icon.Question, "Открыть архив?",
                                 "Загрузить архив во временную папку и распаковать для просмотра?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                 self.window)
            prompt.setInformativeText(path)
            prompt.setTextFormat(Qt.TextFormat.PlainText)
            prompt.setDefaultButton(QMessageBox.StandardButton.No)
            self.archive_prompt = prompt
            accepted = prompt.exec() == QMessageBox.StandardButton.Yes
            self.archive_prompt = None
            prompt.deleteLater()
            if accepted and self.files is files and self.job is None:
                self.load_file(path, host, archive=True)
        else:
            self.load_file(path, host)

    def load_file(self, path, host, *, archive=False):
        read = self.files.read_previewable
        self.submit("Загрузка и распаковка архива…" if archive else "Чтение файла…",
                    lambda: read(path, archive=archive),
                    completed=lambda result: self.show_file(path, host, result, archive),
                    failed=lambda: QMessageBox.warning(self.window, "Открытие файла",
                                                       self.window.transfer.toolTip()))

    def show_file(self, path, host, result, archive):
        if not isinstance(result, FilePreview):
            self.open_tab(path, host, *result)
            return
        try:
            dialog = PreviewDialog(self.window, path, result, archive=archive)
            try:
                dialog.exec()
            finally:
                dialog.close_stream()
                dialog.deleteLater()
        finally:
            result.close()

    def open_tab(self, path, host, snapshot, text_file):
        page = self.window.open_file(path, text_file.text, host=host)
        page.snapshot = snapshot
        page.text_file = text_file
        self.window.update_editor_status()

    def can_save(self, page):
        return bool(page and self.files and page.host == getattr(self.files.session, "file_scope", self.files.session.host) and
                    hasattr(page, "snapshot") and page.editor.document().isModified())

    def save(self):
        page = self.window.tabs.currentWidget()
        if not self.can_save(page) or self.job is not None:
            return
        if page.conflict is not None:
            self.resolve(page)
        else:
            self.write(page, page.snapshot)

    def write(self, page, expected):
        if not self.can_save(page) or self.job is not None:
            return
        text = page.editor.raw_text()
        try:
            data = page.text_file.encode(text)
        except (ValueError, UnicodeError) as error:
            self.set_status("Ошибка", str(error))
            QMessageBox.warning(self.window, "Сохранение файла", str(error))
            return
        self.submit("Сохранение…", self.files.save, page.path, expected, data,
                    completed=lambda snapshot: self.saved(page, snapshot, text),
                    conflict=lambda snapshot: self.show_conflict(page, snapshot),
                    page=page)

    def saved(self, page, snapshot, text):
        page.snapshot = snapshot
        page.editor.document().setModified(page.editor.raw_text() != text)
        page.conflict = None
        page.conflict_banner.hide()
        self.set_status("Сохранено")

    def show_conflict(self, page, snapshot):
        page.conflict = VersionConflict(snapshot)
        page.conflict_banner.show()
        self.set_status("Конфликт версий")

    def resolve(self, page):
        if (self.job is not None or self.files is None or page.conflict is None
                or page.host != getattr(self.files.session, "file_scope", self.files.session.host)):
            return
        shown_conflict = page.conflict
        snapshot = shown_conflict.snapshot
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Конфликт версий — " + page.path)
        dialog.resize(940, 530)
        layout = QVBoxLayout(dialog)
        columns = QHBoxLayout()
        layout.addLayout(columns, 1)
        remote_text = None
        explanation = "Файл удалён на сервере."
        if snapshot is not None:
            try:
                remote_text = TextFile.from_snapshot(snapshot)
                explanation = remote_text.text
            except ValueError as error:
                explanation = str(error)
        for heading, contents in (("Локальная версия", page.editor.raw_text()),
                                  ("Проверенная версия сервера", explanation)):
            column = QVBoxLayout()
            column.addWidget(QLabel(heading))
            preview = QPlainTextEdit(contents)
            preview.setReadOnly(True)
            column.addWidget(preview, 1)
            columns.addLayout(column, 1)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        actions.rejected.connect(dialog.reject)
        cancel = actions.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setText("Отмена")
        cancel.setDefault(True)
        take_remote = actions.addButton("Загрузить версию сервера",
                                        QDialogButtonBox.ButtonRole.ActionRole)
        take_remote.setEnabled(remote_text is not None)
        take_remote.clicked.connect(lambda: dialog.done(2))
        keep_local = actions.addButton("Записать локальную версию" if snapshot is not None
                                       else "Восстановить из локальной версии",
                                       QDialogButtonBox.ButtonRole.ActionRole)
        keep_local.clicked.connect(lambda: dialog.done(3))
        layout.addWidget(actions)
        result = dialog.exec()
        if page.conflict is not shown_conflict:
            return
        if result == 2 and remote_text is not None:
            page.snapshot = snapshot
            page.text_file = remote_text
            page.conflict = None
            page.editor.load_text(remote_text.text)
            page.conflict_banner.hide()
            self.window.update_editor_status()
        elif result == 3:
            self.write(page, snapshot)

    def submit(self, state, operation, *args, completed, failed=None, conflict=None, page=None):
        self.job = (self.executor.submit(operation, *args), completed, failed, conflict, page)
        self.set_status(state)

    def finish_job(self):
        if self.job is None or not self.job[0].done():
            return
        future, completed, failed, conflict, page = self.job
        self.job = None
        try:
            result = future.result()
        except VersionConflict as error:
            conflict(error.snapshot)
        except (OSError, RuntimeError, ValueError, UnicodeError) as error:
            self.set_status("Ошибка", str(error))
            if failed is not None:
                failed()
            notice = getattr(self.window.connection, "notice", None)
            if notice is not None:
                notice(f"SFTP · {error}", "#f48771")
            else:
                self.window.write_log_parts(((f"[Клиент] Файлы · {error}\n", "#f48771"),))
        else:
            self.set_status("Готов")
            completed(result)
        self.update_controls()
        if self.refresh_pending and self.job is None:
            self.refresh_tree()

    def set_status(self, state, details=""):
        transport = getattr(self.files, "transport", "SFTP")
        self.window.transfer.setText(f"●  {transport} · {state}")
        self.window.transfer.setToolTip(details)
        color = {"Ошибка": "#f48771", "Конфликт версий": "#f3bc61", "Отключено": "#a1a1c6"}
        self.window.transfer.setStyleSheet("color: " + color.get(state, "#d0b1fa"))
        self.update_controls()

    def update_controls(self):
        pending = self.job is not None
        connection = self.window.connection
        idle = not hasattr(connection, "idle") or connection.idle()
        self.window.connection_button.setEnabled(idle and not self.saving())
        self.window.tree.setEnabled(self.files is not None and not pending)
        self.window.filter.setEnabled(self.root_loaded)
        self.window.refresh_files.setEnabled(self.files is not None and not pending)
        self.window.search_button.setEnabled(self.files is not None and not pending)
        page = self.window.tabs.currentWidget()
        self.window.save.setEnabled(self.can_save(page) and not pending)
        if page and page.resolve_button:
            page.resolve_button.setEnabled(bool(page.conflict and self.files and not pending
                                               and page.host == getattr(self.files.session, "file_scope", self.files.session.host)))

    def saving(self):
        assistant_job = getattr(self.window.assistant, "job", None)
        return bool((assistant_job and assistant_job[2] == "profile-commit")
                    or (self.job is not None and self.job[-1] is not None))

    def saving_page(self, page):
        return self.job is not None and self.job[-1] is page

    def close(self):
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
