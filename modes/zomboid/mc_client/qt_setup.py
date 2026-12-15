"""Project Zomboid connection setup."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox,
)

from .profile import Profile, save_profile
from .sftp_files import ServerFiles
from .ssh import SshSession
from .qt_style import STYLE


def check_remote(profile):
    session = SshSession(profile.host, port=profile.port, directory=profile.directory,
                         identity=profile.identity)
    try:
        from .environment import remote
        files = ServerFiles(session)
        with files.open_files() as fs:
            profile = remote(fs, profile)
        session.directory = profile.directory
        session.profile = profile
        files.list("")
        session.send("status")
        return profile
    except FileNotFoundError as error:
        raise RuntimeError("Не найден каталог сервера, каталог INI или клиент OpenSSH. Проверьте пути.") from error
    finally:
        session.close()


class Setup(QDialog):
    def __init__(self, parent=None, profile=None):
        super().__init__(parent)
        palette = self.palette()
        for role, color in (
            (QPalette.ColorRole.Base, "#0d0e20"),
            (QPalette.ColorRole.Button, "#252744"),
            (QPalette.ColorRole.Text, "#eeedfa"),
            (QPalette.ColorRole.ButtonText, "#eeedfa"),
            (QPalette.ColorRole.Highlight, "#3e3a69"),
            (QPalette.ColorRole.HighlightedText, "#eeedfa"),
            (QPalette.ColorRole.Link, "#aaa8ff"),
        ):
            palette.setColor(role, QColor(color))
        self.setPalette(palette)
        self.setStyleSheet(STYLE + """
QComboBox, QSpinBox {
    background: #0d0e20;
    border: 1px solid #343454;
    border-radius: 4px;
    padding: 5px 8px;
}
QComboBox:focus, QSpinBox:focus { border-color: #8179bc; }
QComboBox QAbstractItemView {
    background: #252744;
    color: #eeedfa;
    selection-background-color: #3e3a69;
}
""")
        self.setWindowTitle("Настройка ServerDeck · Project Zomboid")
        self.resize(650, 400)
        self.original = profile
        self.profile = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.form = QFormLayout(self)
        self.mode = QComboBox()
        self.mode.addItems(["Termux ARM64", "Удалённый · Linux", "Локальный сервер"])
        self.form.addRow("Сценарий", self.mode)
        self.help = QLabel(wordWrap=True)
        self.help.setOpenExternalLinks(True)
        self.form.addRow(self.help)
        self.directory = QLineEdit()
        self.form.addRow("Каталог сервера", self.directory)
        self.paths = {}
        for key, label in (("install","Установка PZ (локально)"), ("data","Данные Zomboid"),
                           ("config","Каталог INI"), ("workshop","Workshop · папки 108600 через ;"),
                           ("extra","Доп. каталоги mods через ;")):
            field = QLineEdit(placeholderText="Автоматически")
            if profile:
                field.setText(getattr(profile, key))
            self.paths[key] = field
            self.form.addRow(label, field)
        self.loopback = QCheckBox("Только 127.0.0.1 · NoSteam")
        self.loopback.setChecked(bool(profile and profile.loopback))
        self.form.addRow(self.loopback)
        self.folder_browse = QPushButton("Выбрать каталог")
        self.folder_browse.clicked.connect(self.choose_folder)
        self.form.addRow(self.folder_browse)
        self.host = QLineEdit()
        self.form.addRow("SSH · алиас или пользователь@хост", self.host)
        self.port = QSpinBox(minimum=0, maximum=65535, value=0, specialValueText="Из OpenSSH")
        self.form.addRow("Порт SSH", self.port)
        self.identity = QLineEdit(placeholderText="Путь к ключу или оставьте пустым для OpenSSH")
        self.form.addRow("Приватный ключ SSH", self.identity)
        self.key_browse = QPushButton("Выбрать файл ключа")
        self.key_browse.clicked.connect(self.choose_key)
        self.form.addRow(self.key_browse)
        self.game = QLineEdit()
        self.game.setPlaceholderText("Например play.example.org:16261")
        self.form.addRow("Игровой адрес PZ", self.game)
        self.submit = QPushButton()
        self.submit.clicked.connect(self.apply)
        self.form.addRow(self.submit)
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.update_mode()
        if profile:
            if profile.mode == "local":
                self.mode.blockSignals(True)
                self.mode.setCurrentIndex(2)
                self.mode.blockSignals(False)
                self.update_mode()
            self.directory.setText(profile.directory)
            if profile.config == profile.directory:
                self.paths["config"].clear()
            self.host.setText(profile.host)
            self.port.setValue(profile.port or 0)
            self.game.setText(profile.game)
            self.identity.setText(profile.identity)

    def change_mode(self):
        self.directory.clear()
        for field in self.paths.values():
            field.clear()
        self.update_mode()

    def update_mode(self):
        local = self.mode.currentIndex() == 2
        for field in (self.host, self.port, self.identity, self.key_browse, self.game):
            self.form.setRowVisible(field, not local)
        self.form.setRowVisible(self.loopback, local)
        self.form.setRowVisible(self.folder_browse, local)
        self.form.setRowVisible(self.paths["install"], local)
        if local:
            self.directory.setPlaceholderText(str(Path.home() / "Zomboid" / "Server"))
            self.help.setText("Выберите каталог с INI и SandboxVars. "
                              "Запуск через Dedicated Server или ProjectZomboidServer.bat.")
            self.submit.setText("Подключить локальный сервер")
            return
        self.host.setPlaceholderText("pz-termux" if self.mode.currentIndex() == 0 else "admin@server.example.org")
        self.directory.setPlaceholderText("Автопоиск в HOME или абсолютный путь к серверу")
        self.help.setText(
            "Настройте OpenSSH и проверьте отпечаток ключа при первом входе. "
            "Поместите serverctl.sh и нативный start.sh в каталог сервера Build 42. "
            "Для NoSteam запускайте сервер и игру с -nosteam. Версии игры и сервера должны совпадать."
        )
        self.submit.setText("Проверить SSH/SFTP и сохранить")

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Каталог файлов конфигурации", self.directory.text())
        if path:
            self.directory.setText(path)

    def choose_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Приватный ключ SSH", str(Path.home() / ".ssh"))
        if path:
            self.identity.setText(path)

    def apply(self):
        try:
            from .environment import local
            paths = {k:v.text().strip() for k,v in self.paths.items() if v.isVisible()}
            if self.original and self.directory.text().strip() == self.original.directory and self.host.text().strip() == self.original.host:
                paths["selected"] = self.original.selected
            if self.mode.currentIndex() == 2:
                profile = Profile("local", self.directory.text().strip() or str(Path.home()/"Zomboid"/"Server"), "", loopback=self.loopback.isChecked(), **paths)
                self.work(lambda: local(profile), self.finish)
                return
            profile = Profile("remote", self.directory.text().strip() or "/", self.game.text().strip(),
                              self.host.text().strip(), self.port.value() or None,
                              self.identity.text().strip(), **paths)
            if profile.identity and not Path(profile.identity).is_file():
                raise ValueError("Файл приватного ключа SSH не найден.")
            self.work(lambda: check_remote(profile), self.finish)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Настройка сервера", str(error))

    def work(self, operation, done):
        self.pending = self.executor.submit(operation), done
        self.setEnabled(False)
        self.timer.start()

    def poll(self):
        future, done = self.pending
        if not future.done():
            return
        self.pending = None
        self.timer.stop()
        self.setEnabled(True)
        try:
            done(future.result())
        except Exception as error:
            QMessageBox.warning(self, "Настройка сервера", str(error))

    def reject(self):
        if self.pending is None:
            super().reject()

    def finish(self, profile):
        save_profile(profile)
        self.profile = profile
        self.accept()
