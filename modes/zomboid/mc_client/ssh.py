"""OpenSSH transport and ownership of the session's local processes."""

from contextlib import contextmanager
from io import TextIOWrapper
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from threading import Event, Lock


from .host_tools import host_command

ACTIONS = {"status", "logs", "logs-live", "start", "stop", "restart", "command", "catalog", "suggest"}
OPERATION_TIMEOUT = 150
REQUEST_TIMEOUTS = {"status": 15, "catalog": 25, "suggest": 15}
HOST = re.compile(r"(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9_:\[][a-zA-Z0-9_.:\[\]%-]*")
PROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def validate_host(host):
    if not HOST.fullmatch(host):
        raise ValueError("Укажите алиас OpenSSH или адрес в формате пользователь@хост.")


def ssh_args(host, action):
    if action not in ACTIONS:
        raise ValueError("Неизвестное действие.")
    return ssh_options(host) + [host, 'bash "$HOME/pz-server/serverctl.sh" ' + action]


def ssh_options(host):
    validate_host(host)
    executable = "ssh"
    if os.name == "nt" and getattr(sys, "frozen", False):
        bundled_ssh = Path(sys.executable).parent / "openssh" / "ssh.exe"
        if bundled_ssh.is_file():
            executable = str(bundled_ssh)
    return [
        executable, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
    ]


class SshSession:
    def __init__(self, host, *, port=None, directory=None, identity=None):
        validate_host(host)
        self.host = host
        self.port = port
        self.directory = directory
        self.identity = identity
        self.closed = Event()
        self._lock = Lock()
        self._children = set()

    @property
    def file_scope(self):
        if self.directory is None:
            return self.host
        return f"{self.host} · {self.port or 22} · {self.directory}"

    def options(self):
        args = ssh_options(self.host)
        if self.port is not None:
            args += ["-p", str(self.port)]
        if self.identity:
            args += ["-i", self.identity, "-o", "IdentitiesOnly=yes"]
        return args

    @contextmanager
    def _open(self, action, *, stdin, stderr):
        args = ssh_args(self.host, action)
        if self.directory is not None:
            script = shlex.quote(self.directory.rstrip("/") + "/serverctl.sh")
            profile = getattr(self, "profile", None)
            prefix = ""
            if profile and profile.selected and action in ("start", "restart"):
                from .pz import profile_name
                profile_name(profile.selected)
                if profile.config and profile.data and profile.config != profile.data.rstrip("/") + "/Server":
                    raise ValueError("Запуск требует соответствия каталога INI пути данных/Server.")
                prefix = "PZ_PROFILE=" + shlex.quote(profile.selected) + " "
            if profile and profile.data:
                prefix += "PZ_DATA=" + shlex.quote(profile.data) + " "
            guard = ""
            if profile and profile.selected and action in ("start","restart"):
                guard = f"grep -q PZ_PROFILE -- {script} || {{ echo 'Обновите serverctl.sh' >&2; exit 1; }}; "
            args = self.options() + [self.host, f"{guard}{prefix}bash {script} {action}"]
        elif self.port is not None or self.identity:
            args = self.options() + args[-2:]
        with self.open_process(args, stdin=stdin, stderr=stderr) as child:
            yield child

    @contextmanager
    def open_process(self, args, *, stdin, stderr):
        with self._lock:
            if self.closed.is_set():
                raise RuntimeError("SSH-соединение закрыто.")
            child = subprocess.Popen(
                host_command(*args), stdin=stdin, stdout=subprocess.PIPE,
                stderr=stderr, creationflags=PROCESS_FLAGS,
            )
            self._children.add(child)
        try:
            with child:
                yield child
        finally:
            with self._lock:
                self._children.discard(child)

    def send(self, action, command=None, *, include_stderr=False):
        data = None
        if action in ("command", "suggest"):
            if not command or not command.strip() or any(
                ord(char) < 32 or ord(char) == 127 for char in command
            ):
                raise ValueError("Введите одну непустую команду Project Zomboid.")
            # Binary stdin preserves a single LF with native Windows OpenSSH.
            data = (command + "\n").encode("utf-8")
        stdin = subprocess.PIPE if data is not None else subprocess.DEVNULL
        with self._open(action, stdin=stdin, stderr=subprocess.PIPE) as child:
            try:
                output, error = child.communicate(
                    data, timeout=REQUEST_TIMEOUTS.get(action, OPERATION_TIMEOUT),
                )
            except subprocess.TimeoutExpired as exc:
                child.kill()
                child.communicate()
                raise RuntimeError("Истекло время ожидания ответа SSH.") from exc
            stdout = output.decode("utf-8", "replace").strip()
            stderr = error.decode("utf-8", "replace").strip()
            if child.returncode:
                failure = stderr or f"Код выхода SSH {child.returncode}"
                if include_stderr:
                    from assistant_errors import cli_failure
                    raise cli_failure(child.returncode, stderr)
                raise RuntimeError(failure)
        if include_stderr and stderr:
            return f"stdout:\n{stdout}\n\nstderr:\n{stderr}"
        return stdout

    def logs(self):
        with self._open("logs-live", stdin=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
            stream = TextIOWrapper(child.stdout, encoding="utf-8", errors="replace")
            while not self.closed.is_set():
                # Limit reads as well as queue depth so a single long line cannot stall Tk.
                chunk = stream.readline(4096)
                if not chunk:
                    break
                yield chunk
            # stdout can close before the process exits.
            if child.poll() is None:
                child.terminate()

    def close(self):
        with self._lock:
            self.closed.set()
            for child in self._children:
                if child.poll() is None:
                    try:
                        child.terminate()
                    except ProcessLookupError:
                        pass


def send_action(host, action, command=None):
    return SshSession(host).send(action, command)
