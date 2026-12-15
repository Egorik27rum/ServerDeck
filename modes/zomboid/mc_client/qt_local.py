"""Asynchronous local PZ process and console."""

import codecs
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
from PySide6.QtCore import QLockFile, QObject, QProcess, QTimer
from PySide6.QtWidgets import QMessageBox, QInputDialog, QLineEdit

from .environment import launcher
from .host_tools import host_command
from .pz import profile_name


def launch(profile):
    if not profile.install:
        raise ValueError("Укажите установку Dedicated Server в настройках.")
    root = Path(profile.install).resolve(strict=True)
    script = launcher(root)
    if not script:
        raise ValueError("Не найден скрипт запуска в " + str(root))
    with script.open("rb") as stream:
        body = stream.read(1024 * 1024)
    bundled = script.name == "ProjectZomboidServer.bat"
    if (
        os.name == "nt"
        and not bundled
        and b"%*" not in body
        and not all(s in body for s in (b"%1", b"%2", b"%3"))
    ):
        raise ValueError("Скрипт должен передавать параметры запуска через %*.")
    if os.name != "nt" and b"$@" not in body:
        raise ValueError('Скрипт должен передавать параметры запуска через "$@".')
    name = profile_name(profile.selected or "servertest")
    data = Path(profile.data).resolve(strict=True)
    config = Path(profile.directory).resolve(strict=True)
    if config != (data / "Server").resolve():
        raise ValueError("Для запуска PZ каталог INI должен соответствовать <данные>/Server.")
    ini = config / (name + ".ini")
    if not ini.is_file() or ini.is_symlink():
        raise ValueError(f"Выберите существующий профиль вместо {name}.")
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower().startswith(("java", "projectzomboid")):
            try:
                if bundled and proc.name().lower().startswith("projectzomboid"):
                    continue
                if Path(proc.cwd()).resolve() == root:
                    raise ValueError(f"В каталоге уже работает процесс PID {proc.pid}.")
            except psutil.Error:
                continue
    args = ["-servername", name, "-cachedir=" + str(data)]
    if profile.loopback:
        args += ["-nosteam", "-ip", "127.0.0.1"]
    if bundled:
        # The Steam client batch file runs GameServer without forwarding %* and ends in PAUSE.
        java = root / "jre64/bin/java.exe"
        if (
            not java.is_file()
            or not (root / "projectzomboid.jar").is_file()
            or b"zombie.network.GameServer" not in body
        ):
            raise ValueError("Установка не содержит Java или GameServer.")
        return [
            str(java),
            "--enable-native-access=ALL-UNNAMED",
            "--add-exports=java.base/jdk.internal.misc=ALL-UNNAMED",
            "-XX:+UseZGC",
            "-XX:-CreateCoredumpOnCrash",
            "-XX:-OmitStackTraceInFastThrow",
            "-Xmx3072m",
            "-Djava.library.path=./natives/;./natives/win64/;./",
            "-cp",
            "./;projectzomboid.jar",
            "zombie.network.GameServer",
            *args,
        ]
    if os.name == "nt":
        if re.search(r'[&|<>^%!"()\r\n]', str(data)):
            raise ValueError("Путь данных содержит специальные символы cmd.exe.")
        return [os.environ["COMSPEC"], "/d", "/v:off", "/c", script.name, *args]
    return host_command("bash", "./" + script.name, *args, directory=str(root))


class LocalConnection(QObject):
    def __init__(self, window, profile):
        super().__init__(window)
        self.window = window
        self.profile = profile
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.log_prefix = ""
        self.prompt_tail = ""
        self.stopping = None
        self.pending = self.lock = None
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.timer = QTimer(self, interval=80)
        self.timer.timeout.connect(self.poll)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_log)
        self.process.stateChanged.connect(self.update_controls)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.controls = [(window.send.clicked, self.send), (window.command.returnPressed, self.send)]
        for action, button in window.server_buttons.items():
            self.controls.append((button.clicked, lambda checked=False, name=action: self.run(name)))
        for signal, slot in self.controls:
            signal.connect(slot)
        self.update_controls()

    def idle(self):
        return not self.pending and self.process.state() == QProcess.ProcessState.NotRunning

    def update_controls(self):
        available = self.process.state() == QProcess.ProcessState.Running and not self.stopping
        w = self.window
        pid = self.process.processId()
        state = (
            "Остановка" if self.stopping else f"PID {pid}" if pid else "Готов" if self.idle() else "Запуск"
        )
        w.ssh_status.setText(f"● {self.profile.selected or 'servertest'} · {state}")
        w.ssh_status.setToolTip(self.profile.install or "Укажите каталог установки")
        w.connection_button.setEnabled(self.idle() and not w.files.saving())
        w.send.setEnabled(available)
        w.command.setEnabled(available)
        w.set_quick_available(available)
        for key, control in w.server_buttons.items():
            control.setEnabled(self.idle() if key == "start" else available)

    def notice(self, message, color="#f48771"):
        self.window.write_log_parts(((f"[PZ] {message}\n", color),))

    def run(self, action, command=None):
        if action == "start":
            if not self.idle():
                self.notice("Сервер уже запускается или работает.")
                return
            self.pending = self.worker.submit(launch, self.profile)
            self.timer.start()
        elif action in ("stop", "restart"):
            if not self.stopping and self.write("quit"):
                self.stopping = action
                if os.name == "nt":
                    self.process.write(b"\n")  # trailing PAUSE in Steam batch launchers
        else:
            self.write(command if action == "command" else action)
        self.update_controls()

    def poll(self):
        if not self.pending.done():
            return
        self.timer.stop()
        job, self.pending = self.pending, None
        try:
            program, *args = job.result()
            root = self.profile.install
            self.lock = QLockFile(str(Path(self.profile.data) / ".serverdeck.lock"))
            self.lock.setStaleLockTime(0)
            if not self.lock.tryLock(0):
                raise ValueError("Установка занята другим клиентом или нет прав на запись.")
            self.decoder.reset()
            self.prompt_tail = ""
            self.process.setWorkingDirectory(root)
            self.notice(" ".join([program, *args]))
            self.process.start(program, args)
        except Exception as error:
            self.lock = None
            self.notice(error)
        self.update_controls()

    def write(self, text):
        if text and not self.stopping and self.process.state() == QProcess.ProcessState.Running:
            if any(ord(c) < 32 for c in text):
                self.notice("Введите одну команду.")
                return False
            return self.process.write((text.removeprefix("/") + "\n").encode()) > 0
        return False

    def send(self):
        entry = self.window.command
        text = entry.text().strip()
        if self.write(text):
            entry.remember(text)
            entry.clear()

    def read_log(self, final=False):
        text = self.decoder.decode(bytes(self.process.readAllStandardOutput()), final=final)
        if text:
            self.log_prefix = self.window.append_server_log(text, self.log_prefix)
            self.prompt_tail = (self.prompt_tail + text)[-512:]
            if not final and re.search(
                r"> (Enter new administrator password|Confirm the password):\s*$", self.prompt_tail
            ):
                confirm = "Confirm the password" in self.prompt_tail.split(">")[-1]
                self.prompt_tail = ""
                QTimer.singleShot(0, self, lambda: self.password(confirm))

    def password(self, confirm):
        if self.idle() or self.stopping:
            return
        value, ok = QInputDialog.getText(
            self.window,
            "Project Zomboid",
            "Повторите пароль" if confirm else "Новый пароль администратора",
            QLineEdit.EchoMode.Password,
        )
        if ok and value and not self.idle() and not self.stopping:
            self.process.write((value + "\n").encode())
        elif not self.idle():
            self.notice("Ввод пароля отменён. Закрываю канал ввода.")
            self.process.closeWriteChannel()

    def finished(self, code, status):
        self.read_log(True)
        restart = self.stopping == "restart"
        if code or not self.stopping:
            self.notice(f"Процесс завершился, код {code}. Проверьте журнал запуска.")
        self.stopping = self.lock = None
        self.log_prefix = ""
        self.window.refresh_tree()
        if restart and code == 0:
            self.run("start")
        self.update_controls()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.lock = None
        self.notice(self.process.errorString())
        self.update_controls()

    def can_close(self):
        if self.idle():
            return True
        QMessageBox.information(
            self.window, "Project Zomboid", "Перед закрытием остановите сервер и дождитесь сохранения мира."
        )
        return False

    def close(self):
        for signal, slot in self.controls:
            signal.disconnect(slot)
        self.worker.shutdown(wait=False)
