"""Profile and Workshop dialog. File and network work runs outside Qt."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from . import pz
from .environment import cache
from .profile import save_profile
from .workshop_install import install, read_plan


def manage(window):
    if not window.files.files:
        QMessageBox.warning(window, "Project Zomboid", "Сначала подключитесь к серверу.")
        return
    dialog = Manager(window)
    dialog.exec()
    window.refresh_tree()
    dialog.deleteLater()


class Manager(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.files = window.files.files
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.timer = QTimer(self, interval=80)
        self.timer.timeout.connect(self.poll)
        self.pending = self.doc = None
        self.setWindowTitle("Project Zomboid · Моды и профили")
        self.resize(990, 670)
        self.layout_box = QVBoxLayout(self)
        self.info = QLabel(wordWrap=True)
        self.layout_box.addWidget(self.info)
        row = QHBoxLayout()
        self.layout_box.addLayout(row)
        self.names = QComboBox()
        row.addWidget(self.names)
        self.names.activated.connect(self.switch)
        for label, func in (
            ("Для запуска", self.select),
            ("Создать", self.create),
            ("Копировать", lambda: self.create(True)),
            ("Удалить", self.remove),
            ("Из профиля…", self.sync),
            ("Откат…", self.restore),
        ):
            self.button(row, label, func)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(
            ["Mod ID", "Статус", "Workshop", "Название", "Ветка", "Зависимости", "Карты"]
        )
        self.tree.setColumnWidth(0, 210)
        self.tree.setColumnWidth(1, 180)
        self.tree.itemDoubleClicked.connect(self.toggle)
        self.layout_box.addWidget(self.tree, 1)
        self.fields = {}
        for key in pz.KEYS:
            row = QHBoxLayout()
            self.layout_box.addLayout(row)
            row.addWidget(QLabel(key))
            field = self.fields[key] = QLineEdit()
            field.setMaxLength(2 * 1024**2)
            row.addWidget(field)
            field.editingFinished.connect(self.render)
        self.notes = QPlainTextEdit(readOnly=True, maximumHeight=110)
        self.layout_box.addWidget(self.notes)
        row = QHBoxLayout()
        self.layout_box.addLayout(row)
        for label, func in (
            ("Вкл / выкл", self.toggle),
            ("Из WorkshopItems", self.suggest),
            ("Сохранить INI", self.save),
            ("Установить по INI", self.download),
            ("Обновить мод", lambda: self.download(True)),
            ("Перечитать", lambda: self.discard() and self.refresh(self.names.currentText())),
        ):
            self.button(row, label, func)
        self.refresh()

    def button(self, row, label, func):
        button = QPushButton(label, autoDefault=False)
        row.addWidget(button)
        button.clicked.connect(lambda: func())

    def work(self, job, done):
        self.info.setText("Выполняется операция. Дождитесь окончания…")
        self.setEnabled(False)
        self.pending = self.worker.submit(job), done
        self.timer.start()

    def poll(self):
        future, done = self.pending
        if future.done():
            self.pending = None
            self.timer.stop()
            self.setEnabled(True)
            try:
                done(future.result())
            except Exception as error:
                self.info.setText("Ошибка операции")
                QMessageBox.warning(self, "Project Zomboid", str(error) or type(error).__name__)

    def discard(self):
        if not self.doc or self.values() == self.original:
            return True
        return (
            QMessageBox.question(
                self,
                "Профиль",
                "Отменить несохранённые изменения списка?",
                defaultButton=QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def switch(self):
        if self.discard():
            self.load(self.names.currentText())
        else:
            self.names.setCurrentText(self.doc.filename)

    def reject(self):
        if not self.pending and self.discard():
            self.worker.shutdown(wait=False)
            super().reject()

    def refresh(self, name=""):
        def scan():
            names = [n for n, folder in self.files.list("") if not folder]
            build, inventory = self.files.mod_manifests()
            return names, build, inventory, cache(build)

        def loaded(result):
            self.all_names, self.build, self.inventory, self.cache = result
            self.names.clear()
            self.names.addItems([n for n in self.all_names if n.lower().endswith(".ini")])
            self.names.setCurrentText(
                name or (getattr(self.window.profile, "selected", "") or "servertest") + ".ini"
            )
            self.load(self.names.currentText())

        self.work(scan, loaded)

    def load(self, name):
        self.doc = None
        self.tree.clear()
        for field in self.fields.values():
            field.clear()
        if name:
            self.work(lambda: pz.Document.load(self.files, name), self.display)
        else:
            self.info.setText("Нет INI. Создайте профиль.")

    def display(self, doc):
        values = pz.options(doc.text.text)
        self.doc = doc
        self.original = {key: values.get(key, []) for key in pz.KEYS}
        self.fill(values)

    def fill(self, values):
        for key, field in self.fields.items():
            field.setText(";".join(values.get(key, [])))
        self.render()

    def values(self):
        return {
            key: [v.strip() for v in field.text().split(";") if v.strip()]
            for key, field in self.fields.items()
        }

    def render(self):
        if not self.doc:
            return
        values = self.values()
        ids = pz.identifiers(values)
        self.tree.clear()
        for name in dict.fromkeys([*ids, *self.inventory, *self.cache]):
            variants = self.inventory.get(name) or self.cache.get(name) or [("", {})]
            for branch, fields in variants:
                status = "установлен" if name in self.inventory else "только ПК" if fields else "нет файлов"
                item = QTreeWidgetItem(
                    [
                        name,
                        ("вкл · " if name in ids else "") + status,
                        fields.get("_item", ""),
                        fields.get("name", ""),
                        branch,
                        fields.get("require", ""),
                        ";".join(fields.get("_maps", [])),
                    ]
                )
                item.fields = fields
                item.setToolTip(0, fields.get("_folder", ""))
                self.tree.addTopLevelItem(item)
        p = self.window.profile
        self.info.setText(
            f"PZ {self.build or '?'} · запуск {getattr(p, 'selected', '') or 'servertest'} · "
            f"{getattr(p, 'install', '') or getattr(p, 'directory', '')} · "
            f"{getattr(p, 'data', '') or '~/Zomboid'} · двойной щелчок меняет Mods. "
            "При отключении проверьте общие карты и WorkshopItems."
        )
        notes = list(pz.issues(values, self.inventory))
        for name in ids:
            if name not in self.inventory and name in self.cache:
                for _, fields in self.cache[name]:
                    for dep in fields.get("require", "").split(","):
                        if dep.strip() and dep.strip().lstrip("\\") not in ids:
                            notes.append(f"{name} · требуется {dep}")
        if not any(f.get("_item") for variants in self.inventory.values() for _, f in variants):
            notes.append("На сервере нет файлов Workshop. Для NoSteam используйте «Установить по INI».")
        if not self.cache:
            notes.append("Workshop на ПК не найден. Проверьте библиотеки Steam или SteamCMD.")
        self.notes.setPlainText("\n".join(notes) or "Ошибок списка не обнаружено.")

    def suggest(self):
        if not self.doc:
            return
        values = self.values()
        by_item = {}
        for collection in (self.inventory, self.cache):
            for name, variants in collection.items():
                for _, fields in variants:
                    item = fields.get("_item")
                    if item:
                        by_item.setdefault(item, {}).setdefault(name, fields)
        skipped = []
        for item in values["WorkshopItems"]:
            candidates = by_item.get(item, {})
            if len(candidates) != 1:
                skipped.append(item + " · " + (", ".join(candidates) or "нет файлов"))
                continue
            name, fields = next(iter(candidates.items()))
            if name not in pz.identifiers(values):
                try:
                    pz.change(values, name, fields, True, self.build)
                except ValueError as error:
                    skipped.append(f"{item} · {error}")
        self.fill(values)
        if skipped:
            self.notes.setPlainText(
                "Выберите вручную или проверьте файлы\n"
                + "\n".join(skipped)
                + "\n"
                + self.notes.toPlainText()
            )

    def toggle(self, *_):
        item = self.tree.currentItem()
        if item:
            values = self.values()
            try:
                pz.change(
                    values, item.text(0), item.fields, item.text(0) not in pz.identifiers(values), self.build
                )
                self.fill(values)
            except ValueError as error:
                QMessageBox.warning(self, "Mod ID", str(error))

    def select(self):
        if not self.doc or not self.window.profile:
            return
        c = self.window.connection
        if not self.stopped():
            return
        try:
            p = replace(self.window.profile, selected=self.doc.filename[:-4])
            save_profile(p)
            self.window.profile = c.profile = self.files.session.profile = p
            c.update_controls()
            self.render()
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Профиль", str(error))

    def stopped(self):
        c = self.window.connection
        if c.idle() if hasattr(c, "idle") else c.server_state == "stopped" and not c.operation:
            return True
        QMessageBox.warning(self, "Project Zomboid", "Дождитесь остановки сервера.")
        return False

    def save(self):
        if self.doc:
            values = self.values()
            old = pz.options(self.doc.text.text)
            values = {k: v for k, v in values.items() if v or k in old}
            self.work(lambda: self.doc.save(self.files, values), lambda _: self.load(self.doc.filename))

    def create(self, copy=False):
        if not self.discard() or (copy and not self.doc):
            return
        name, ok = QInputDialog.getText(self, "Профиль", "Новое имя")
        if ok:
            self.work(
                lambda: pz.create(self.files, name, self.doc.filename if copy else None),
                lambda _: self.refresh(name + ".ini"),
            )

    def remove(self):
        if (
            self.doc
            and self.discard()
            and self.stopped()
            and QMessageBox.question(
                self,
                "Удалить профиль?",
                "Переместить " + self.doc.filename + " в .bak? Lua и мир останутся.",
                defaultButton=QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.work(
                lambda: pz.archive(self.files, self.doc.filename, self.doc.snapshot), lambda _: self.refresh()
            )

    def sync(self):
        choices = [n for n in self.all_names if n.endswith(".ini") and n != self.names.currentText()]
        if choices and self.doc:
            name, ok = QInputDialog.getItem(self, "Загрузить три поля", "Источник", choices, editable=False)
            if ok:
                self.work(
                    lambda: pz.options(self.files.read(name)[1].text), lambda v: self.fill(self.values() | v)
                )

    def restore(self):
        if not self.discard() or not self.stopped():
            return
        import re

        choices = [n for n in self.all_names if re.fullmatch(r".+\.ini\.[a-f0-9]{12}\.bak", n)]
        if not choices:
            QMessageBox.information(self, "Откат", "Резервных копий INI пока нет.")
            return
        name, ok = QInputDialog.getItem(self, "Восстановить весь INI", "Копия", choices, editable=False)
        if ok:
            target = name.rsplit(".", 2)[0]
            if target in self.all_names and (not self.doc or target != self.doc.filename):
                QMessageBox.warning(self, "Откат", "Сначала откройте профиль " + target)
                return
            expected = self.doc.snapshot if self.doc and self.doc.filename == target else None
            self.work(
                lambda: self.files.save(target, expected, self.files.read(name)[0].data),
                lambda _: self.refresh(target),
            )

    def download(self, update=False):
        if not self.doc or not self.stopped():
            return
        if self.values() != self.original:
            QMessageBox.warning(self, "Workshop", "Сначала сохраните изменения INI.")
            return
        item = self.tree.currentItem()
        if update and not item:
            return
        name = item.text(0) if update else ""
        if (
            QMessageBox.question(
                self,
                "Workshop",
                "Использовать сохранённый INI и файлы Steam на ПК? "
                "Для обновления сначала обновите подписку в Steam. " + name,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def run():
            plan = read_plan(self.files, self.doc.filename)
            if update:
                if name not in plan.mods or name not in self.inventory:
                    raise ValueError("Выберите установленный мод из сохранённого Mods.")
                plan = replace(plan, missing=(name,))
            return install(self.files, plan, Event(), update=update) if plan.missing else "Все моды найдены."

        def done(message):
            QMessageBox.information(self, "Workshop", message)
            self.refresh(self.doc.filename)

        self.work(run, done)
