"""Asynchronous local PZ process and console."""

import codecs
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
from PySide6.QtCore import QLockFile, QObject, QProcess, QTimer
from PySide6.QtWidgets import QMessageBox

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
                if Path(proc.cwd()).resolve() == root:
                    raise ValueError(f"В каталоге уже работает процесс PID {proc.pid}.")
            except psutil.Error:
                continue
    args = ["-servername", name, "-cachedir=" + str(data)]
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
        w.connection_button.setEnabled(self.idle())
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
            self.lock = QLockFile(str(Path(root) / ".serverdeck.lock"))
            self.lock.setStaleLockTime(0)
            if not self.lock.tryLock(0):
                raise ValueError("Установка занята другим клиентом или нет прав на запись.")
            self.decoder.reset()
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
