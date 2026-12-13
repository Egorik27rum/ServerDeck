"""Actions on files in the server tree."""

import posixpath
import stat
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMenu, QMessageBox


class FileMenu:
    def __init__(self, window, item, path, directory):
        self.window = window
        self.workspace = window.files
        self.files = self.workspace.files if self.workspace else None
        self.item = item
        self.path = path
        self.directory = directory

    def show(self, position):
        menu = QMenu(self.window)
        if self.directory:
            self.add(menu, "Развернуть" if not self.item.isExpanded() else "Свернуть",
                     lambda: self.item.setExpanded(not self.item.isExpanded()), remote=False)
        else:
            self.add(menu, "Открыть в клиенте", lambda: self.window.open_item(self.item, 0), remote=False)
            menu.addSeparator()
            self.add(menu, "Скачать…", self.download)
            self.add(menu, "Скачать и удалить с сервера…", lambda: self.download(remove=True))
            self.add(menu, "Переименовать…", lambda: self.relocate("rename"))
            self.add(menu, "Переместить…", lambda: self.relocate("move"))
            self.add(menu, "Дублировать…", lambda: self.relocate("duplicate"))
            self.add(menu, "Удалить…", self.delete)
            self.add(menu, "Копировать файл", self.copy_file)
        if self.directory:
            menu.addSeparator()
            self.add(menu, "Загрузить с компьютера…", self.upload)
            self.add(menu, "Вставить файл", self.paste_file, enabled=self.can_paste())
            if not self.path:
                self.add(menu, "Создать профиль Project Zomboid…", self.create_profile)
            self.add(menu, "Создать файл…", lambda: self.create(directory=False))
            self.add(menu, "Создать папку…", lambda: self.create(directory=True))
        menu.addSeparator()
        self.add(menu, "Копировать имя", lambda: self.copy_text(posixpath.basename(self.path) or "Zomboid/Server"),
                 remote=False)
        self.add(menu, "Копировать путь", lambda: self.copy_text(self.server_path()), remote=False)
        self.add(menu, "Свойства…", self.properties)
        menu.exec(position)
        menu.deleteLater()

    def add(self, menu, name, action, *, remote=True, enabled=True):
        entry = menu.addAction(name)
        entry.setEnabled(enabled and (not remote or self.ready()))
        entry.triggered.connect(action)

    def ready(self):
        return bool(self.files and self.workspace.files is self.files and self.workspace.job is None)

    def server_path(self):
        return "~/Zomboid/Server/" + self.path if self.path else "~/Zomboid/Server"

    def ask(self, title, prompt, default):
        value, accepted = QInputDialog.getText(self.window, title, prompt, text=default)
        return value if accepted and value else None

    def confirm(self, title, question):
        dialog = QMessageBox(QMessageBox.Icon.Question, title, question,
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self.window)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setInformativeText(self.server_path())
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        return dialog.exec() == QMessageBox.StandardButton.Yes

    def submit(self, state, operation, *args, completed=None, page=None):
        if not self.ready():
            return

        def failed():
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Файлы сервера",
                                 self.window.transfer.toolTip(), parent=self.window)
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.exec()

        self.workspace.submit(state, operation, *args, completed=completed or (lambda _: None),
                              failed=failed, page=page)

    def download(self, *, remove=False):
        if remove and not self.confirm("Скачать и удалить?", "Удалить файл после сохранения копии на компьютере?"):
            return
        destination, _ = QFileDialog.getSaveFileName(self.window, "Скачать файл", posixpath.basename(self.path))
        if not destination or (remove and not self.close_for_change()):
            return
        if remove:
            self.submit("Загрузка файла…", self.files.download_and_delete, self.path, destination,
                        completed=self.refresh)
        else:
            self.submit("Загрузка файла…", self.files.download, self.path, destination)

    def relocate(self, operation):
        folder, name = posixpath.split(self.path)
        if operation == "rename":
            target = self.ask("Переименовать", "Новое имя файла", name)
            if not target or not self.valid_name(target):
                return
            target = posixpath.join(folder, target)
        else:
            copy = operation == "duplicate"
            stem, suffix = posixpath.splitext(name)
            default = posixpath.join(folder, f"{stem} — копия{suffix}") if copy else self.path
            title = "Дублировать файл" if copy else "Переместить файл"
            target = self.ask(title, "Новый путь от корня Zomboid/Server, включая имя файла", default)
        if not target or target == self.path:
            return
        if operation == "duplicate":
            self.submit("Дублирование…", self.files.duplicate, self.path, target,
                        completed=lambda _: self.refresh(destination=target))
        elif self.close_for_change():
            self.submit("Перемещение…", self.files.move, self.path, target,
                        completed=lambda _: self.refresh(destination=target))

    def close_for_change(self):
        if not self.ready():
            return False
        index = self.window.find_tab(self.path, self.files.session.host)
        if index < 0:
            return True
        page = self.window.tabs.widget(index)
        if page.editor.document().isModified():
            QMessageBox.information(self.window, "Файл открыт", "Сохраните правки или закройте вкладку файла.")
            return False
        self.window.close_tab(index)
        return True

    def delete(self):
        if self.confirm("Удалить файл?", "Удалить файл с сервера?") and self.close_for_change():
            self.submit("Удаление…", self.files.delete, self.path, completed=self.refresh)

    def refresh(self, _result=None, *, destination=None):
        directory = self.path if self.directory else posixpath.dirname(self.path)
        other = posixpath.dirname(destination) if destination else directory
        self.workspace.refresh_loaded_directories({directory, other})

    def create_profile(self):
        from .server_profiles import create_profile

        name = self.ask("Создать профиль Project Zomboid", "Имя сервера без .ini", "")
        if name:
            self.submit("Создание профиля…", create_profile, self.files, name,
                        completed=self.refresh, page=self)

    def create(self, *, directory):
        title = "Создать папку" if directory else "Создать файл"
        name = self.ask(title, "Имя", "")
        if name and self.valid_name(name):
            path = posixpath.join(self.path, name)
            self.submit("Создание…", lambda: self.files.create(path, directory=directory),
                        completed=self.refresh)

    def upload(self):
        source, _ = QFileDialog.getOpenFileName(self.window, "Выберите файл для загрузки")
        if source:
            self.upload_file(source)

    def upload_file(self, source):
        name = self.ask("Загрузить на сервер", "Имя файла на сервере", Path(source).name)
        if name and self.valid_name(name):
            self.submit("Отправка файла…", self.files.upload, source, posixpath.join(self.path, name),
                        completed=self.refresh)

    def copy_file(self):
        self.window.copied_remote_file = (self.files, self.path)
        self.copy_text(self.server_path())

    def can_paste(self):
        clipboard = QApplication.clipboard().mimeData()
        if clipboard and clipboard.hasUrls() and clipboard.urls()[0].isLocalFile():
            return len(clipboard.urls()) == 1
        copied = self.window.copied_remote_file
        return bool(copied and copied[0] is self.files and QApplication.clipboard().text() ==
                    "~/Zomboid/Server/" + copied[1])

    def paste_file(self):
        if not self.can_paste():
            return
        mime = QApplication.clipboard().mimeData()
        if mime.hasUrls():
            self.upload_file(mime.urls()[0].toLocalFile())
        else:
            _, source = self.window.copied_remote_file
            name = self.ask("Вставить файл", "Имя копии", posixpath.basename(source))
            if name and self.valid_name(name):
                self.submit("Копирование…", self.files.duplicate, source, posixpath.join(self.path, name),
                            completed=self.refresh)

    @staticmethod
    def copy_text(text):
        QApplication.clipboard().setText(text)

    def valid_name(self, name):
        if name in (".", "..") or "/" in name or "\\" in name or name.startswith(".mc-client-"):
            QMessageBox.warning(self.window, "Имя файла", "Введите допустимое имя без пути.")
            return False
        return True

    def properties(self):
        self.submit("Чтение свойств…", lambda: self.files.properties(self.path, directory=self.directory),
                    completed=self.show_properties)

    def show_properties(self, attrs):
        mode = stat.S_IMODE(attrs.st_mode)
        size = "—" if self.directory or attrs.st_size is None else str(attrs.st_size)
        stamp = datetime.fromtimestamp(attrs.st_mtime).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if attrs.st_mtime is not None else "—"
        prompt = (
            f"Размер, байт: {size}\nИзменён: {stamp}\n"
            f"Владелец (UID): {attrs.st_uid} · Группа (GID): {attrs.st_gid}\n"
            "Права доступа (восьмеричные):"
        )
        value = self.ask("Свойства", prompt, f"{mode:03o}")
        if value is None or value == f"{mode:03o}":
            return
        if any(c not in "01234567" for c in value) or len(value) not in (3, 4):
            QMessageBox.warning(self.window, "Свойства", "Введите три или четыре восьмеричные цифры.")
            return
        self.submit("Изменение прав…",
                    lambda: self.files.change_permissions(self.path, int(value, 8), directory=self.directory))
