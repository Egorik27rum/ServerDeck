"""Main Qt Widgets window for the server workspace."""

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QColor, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSizeGrip, QSplitter, QStackedLayout, QTabBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .log_styles import LOG_COLORS, split_log
from .qt_command import CommandLine
from .qt_demo import DIRECTORIES, FILES, LOG
from .qt_editor import Editor, EditorTabs, Minimap
from .qt_file_menu import FileMenu
from .qt_keyboard_help import show_keyboard_help
from .qt_glow import WorkspaceGlow
from .qt_quick_commands import QuickCommands
from .qt_search import TextSearch
from .qt_style import STYLE
from .qt_assistant import Assistant
from game_picker import switch_game

from qt_updates import UpdateCheck


def panel(name, layout_type, margins=(0, 0, 0, 0), spacing=0):
    widget = QWidget()
    widget.setObjectName(name)
    layout = layout_type(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return widget, layout


def label(text, *, name="", muted=False):
    widget = QLabel(text)
    widget.setObjectName(name)
    if muted:
        widget.setProperty("muted", True)
    return widget


def button(text, *, name="", flat=False):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setFlat(flat)
    return widget


class WindowHeader(QWidget):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().toggle_maximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class FileTree(QTreeWidget):
    open_clicked = Signal(QTreeWidgetItem, int)
    menu_requested = Signal(QTreeWidgetItem, QPoint)

    def mousePressEvent(self, event):
        self.pressed_item = (self.itemAt(event.position().toPoint())
                             if event.button() == Qt.MouseButton.LeftButton else None)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        pressed = getattr(self, "pressed_item", None)
        self.pressed_item = None
        super().mouseReleaseEvent(event)
        if item is not None and item is pressed and event.button() == Qt.MouseButton.LeftButton:
            self.open_clicked.emit(item, 0)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.open_clicked.emit(item, 0)
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            item = self.currentItem()
            position = self.viewport().mapToGlobal(self.visualItemRect(item).center()) if item else event.globalPos()
        else:
            item = self.itemAt(self.viewport().mapFromGlobal(event.globalPos()))
            position = event.globalPos()
        if item is not None:
            self.setCurrentItem(item)
            self.menu_requested.emit(item, position)
            event.accept()


class MainWindow(QMainWindow):
    def __init__(self, host, *, demo=False, conflict=False, profile=None):
        super().__init__()
        self.demo = demo
        self.conflict = conflict
        self.profile = profile
        self.host = host
        self.connection = None
        self.files = None
        self.copied_remote_file = None
        self.quick_commands = None
        self.quick_available = demo
        self._console_height = 220
        self.setWindowTitle("ServerDeck · Project Zomboid")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(720, 440)
        self.resize(1440, 860)
        self.setStyleSheet(STYLE)
        workspace, layout = panel("workspace", QVBoxLayout)
        layers = QWidget()
        overlay = QStackedLayout(layers)
        overlay.setStackingMode(QStackedLayout.StackingMode.StackAll)
        overlay.addWidget(workspace)
        glow = WorkspaceGlow(layers)
        overlay.addWidget(glow)
        overlay.setCurrentWidget(glow)
        self.setCentralWidget(layers)
        layout.addWidget(self.make_header())
        content, row = panel("content", QHBoxLayout)
        row.addWidget(self.make_sidebar())
        right, stack = panel("right", QVBoxLayout)
        row.addWidget(right, 1)
        stack.addWidget(self.make_console_header())
        self.text_search = TextSearch(self)
        stack.addWidget(self.text_search)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        self.console_body = self.make_console_body()
        self.splitter.addWidget(self.console_body)
        self.splitter.addWidget(self.make_editor())
        self.splitter.setStretchFactor(1, 1)
        stack.addWidget(self.splitter, 1)
        layout.addWidget(content, 1)
        layout.addWidget(self.make_status_bar())
        if demo:
            self.populate_demo()
            if not conflict:
                self.assistant.seed_demo()
        else:
            from .qt_connection import Connection
            from .qt_files import FileWorkspace

            self.files = FileWorkspace(self)
            if profile and profile.mode == "local":
                self.attach_local(profile)
            elif host:
                self.connection = Connection(self, host, profile=profile)
            else:
                self.connection_button.setText("Настроить")
                self.connection_button.clicked.connect(self.configure_profile)
                self.setProperty("localSettingsConnected", True)
                self.disable_console_commands()
        self.update_assistant_visibility()
        self.install_shortcuts()
        self.apply_width(self.width())

    def disable_console_commands(self):
        self.set_quick_available(False)
        self.send.setEnabled(False)
        self.command.setEnabled(False)
        for control in self.server_buttons.values():
            control.setEnabled(False)

    def configure_profile(self):
        if self.files.saving():
            return
        from .qt_connection import Connection
        from .qt_setup import Setup

        dialog = Setup(self, self.profile)
        if not dialog.exec():
            return
        if self.connection:
            self.connection.close()
            self.connection.deleteLater()
            self.connection = None
        self.profile = dialog.profile
        self.host = self.profile.host
        if self.profile.mode == "local":
            self.attach_local(self.profile)
        else:
            self.connection_button.clicked.disconnect(self.configure_profile)
            self.setProperty("localSettingsConnected", False)
            self.connection = Connection(self, self.host, profile=self.profile)

    def attach_local(self, profile):
        from .local_files import LocalFiles

        from .qt_local import LocalConnection
        from .environment import local
        problem = ""
        try:
            profile = local(profile)
        except (OSError, ValueError) as error:
            problem = str(error)
        self.profile = profile
        self.connection = LocalConnection(self, profile)
        self.connection_button.setText("Настроить")
        if not self.property("localSettingsConnected"):
            self.connection_button.clicked.connect(self.configure_profile)
            self.setProperty("localSettingsConnected", True)
        self.connection.update_controls()
        self.ssh_status.setStyleSheet("color: #d0b1fa")
        self.ssh_status.setToolTip(profile.install or profile.directory)
        self.output.clear()
        try:
            files = LocalFiles(profile.directory, profile)
        except (OSError, ValueError) as error:
            self.files.attach(None)
            self.files.set_status("Ошибка", str(error))
        else:
            self.files.attach(files.session, files=files)
            self.output.setPlainText(files.log_tail())
        if problem:
            self.connection.notice(problem)

    def install_shortcuts(self):
        self.text_search.bind(self, self.find_text)
        for shortcut, action in (
            ("Ctrl+P", self.focus_file_search),
            ("Ctrl+O", self.focus_file_search),
            ("Ctrl+G", self.go_to_line),
            ("Ctrl+H", self.replace_text),
            ("Ctrl+Shift+F", self.focus_file_search),
            ("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex())),
            ("Ctrl+Tab", lambda: self.cycle_tab(1)),
            ("Ctrl+Shift+Tab", lambda: self.cycle_tab(-1)),
            ("F5", self.refresh_tree),
            ("F1", lambda: show_keyboard_help(self)),
        ):
            QShortcut(QKeySequence(shortcut), self).activated.connect(action)

    def focus_file_search(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def find_text(self):
        focus = QApplication.focusWidget()
        if self.text_search.isVisible() and self.text_search.isAncestorOf(focus):
            self.text_search.start(self.text_search.target)
        elif focus is self.filter or focus is self.tree or self.tree.isAncestorOf(focus):
            self.focus_file_search()
        elif self.console_body.isVisible() and self.console_body.isAncestorOf(focus):
            self.text_search.start(self.output)
        elif page := self.tabs.currentWidget():
            self.text_search.start(page.editor)
        else:
            self.focus_file_search()

    def go_to_line(self):
        if page := self.tabs.currentWidget():
            editor = page.editor
            current = editor.textCursor().blockNumber() + 1
            line, accepted = QInputDialog.getInt(self, "Перейти к строке", "Номер строки",
                                                  current, 1, editor.document().blockCount())
            if accepted:
                editor.setTextCursor(QTextCursor(editor.document().findBlockByNumber(line - 1)))
                editor.ensureCursorVisible()
                editor.setFocus()

    def replace_text(self):
        if page := self.tabs.currentWidget():
            if not page.editor.isReadOnly():
                self.text_search.start(page.editor, replace=True)

    def cycle_tab(self, step):
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())
            self.tabs.currentWidget().editor.setFocus()

    def make_header(self):
        widget = WindowHeader()
        widget.setObjectName("header")
        row = QHBoxLayout(widget)
        row.setContentsMargins(12, 0, 8, 0)
        row.setSpacing(8)
        widget.setFixedHeight(36)
        row.addWidget(label("ServerDeck · Project Zomboid", name="title"))
        row.addStretch()
        self.ssh_status = label("")
        row.addWidget(self.ssh_status)
        self.update_button = button("Проверить обновления", flat=True)
        self.update_button.setAccessibleName("Проверить обновления")
        self.update_button.setToolTip("Проверить обновления")
        self.update_check = UpdateCheck(self, self.update_button)
        row.addWidget(self.update_button)
        if not self.demo:
            from .qt_profiles import manage
            profiles = button("Моды и профили")
            profiles.clicked.connect(lambda: manage(self))
            row.addWidget(profiles)
        self.connection_button = button("Подключить")
        row.addWidget(self.connection_button)
        self.game_button = button("Выбрать игру")
        self.game_button.setToolTip("Переключить игру")
        self.game_button.clicked.connect(lambda: switch_game(self, "zomboid", STYLE))
        row.addWidget(self.game_button)
        for symbol, title, action in (
            ("−", "Свернуть окно", self.showMinimized),
            ("□", "Развернуть окно", self.toggle_maximized),
            ("×", "Закрыть окно", self.close),
        ):
            control = button(symbol, name="windowControl", flat=True)
            control.setFixedSize(28, 28)
            control.setAccessibleName(title)
            control.setToolTip(title)
            control.clicked.connect(action)
            row.addWidget(control)
            if symbol == "□":
                self.maximize_button = control
        return widget

    def toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange and hasattr(self, "maximize_button"):
            maximized = self.isMaximized()
            title = "Восстановить размер" if maximized else "Развернуть окно"
            self.maximize_button.setText("❐" if maximized else "□")
            self.maximize_button.setAccessibleName(title)
            self.maximize_button.setToolTip(title)

    def make_sidebar(self):
        self.sidebar, column = panel("sidebar", QVBoxLayout, (8, 4, 8, 0), 6)
        top, row = panel("treeHeader", QHBoxLayout, (5, 0, 4, 0))
        row.addWidget(label("Файлы сервера", name="treeTitle"), 1)
        self.refresh_files = button("⟳", flat=True)
        self.refresh_files.setToolTip("Обновить дерево файлов")
        self.refresh_files.setAccessibleName("Обновить дерево файлов")
        self.refresh_files.setEnabled(self.demo)
        self.refresh_files.clicked.connect(self.refresh_tree)
        row.addWidget(self.refresh_files)
        column.addWidget(top)
        self.filter = QLineEdit(placeholderText="Имя или путь…")
        self.filter.setClearButtonEnabled(True)
        self.filter.setEnabled(self.demo)
        self.filter.textChanged.connect(self.filter_tree)
        query, row = panel("fileSearch", QHBoxLayout, spacing=4)
        row.addWidget(self.filter, 1)
        self.search_button = button("Найти")
        self.search_button.setToolTip("Искать по всем папкам сервера")
        self.search_button.clicked.connect(self.search_files)
        self.filter.returnPressed.connect(self.search_files)
        row.addWidget(self.search_button)
        column.addWidget(query)
        self.tree = FileTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.setUniformRowHeights(True)
        self.tree.open_clicked.connect(self.open_item)
        self.tree.menu_requested.connect(self.show_file_menu)
        column.addWidget(self.tree, 1)
        return self.sidebar

    def show_file_menu(self, item, position):
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if self.demo:
            directory = path is None
            if directory:
                node = item
                folders = []
                while node.parent() is not None:
                    folders.append(node.text(0))
                    node = node.parent()
                path = "/".join(reversed(folders))
        else:
            from .qt_files import DIRECTORY

            directory = item.data(0, DIRECTORY)
        if path is not None:
            FileMenu(self, item, path, directory).show(position)

    def make_console_header(self):
        widget, row = panel("consoleHeader", QHBoxLayout, (14, 0, 12, 0))
        widget.setFixedHeight(39)
        self.console_title = label("КОНСОЛЬ", name="consoleTitle")
        row.addWidget(self.console_title)
        row.addStretch(1)
        self.server_buttons = {}
        for action, title in (
            ("stop", "Остановить"), ("start", "Запустить"),
            ("restart", "Перезапустить"), ("players", "Игроки"), ("save", "Сохранить мир"),
        ):
            control = button(title, flat=True)
            self.server_buttons[action] = control
            row.addWidget(control)
        self.keyboard_help = button("Горячие клавиши", flat=True)
        self.keyboard_help.setAccessibleName("Горячие клавиши")
        self.keyboard_help.setToolTip("Горячие клавиши (F1)")
        self.keyboard_help.clicked.connect(lambda: show_keyboard_help(self))
        row.addWidget(self.keyboard_help)
        self.quick_button = button("Быстрые команды", flat=True)
        self.quick_button.clicked.connect(self.show_quick_commands)
        row.addWidget(self.quick_button)
        self.collapse_button = button("Свернуть ⌃", flat=True)
        self.collapse_button.clicked.connect(self.toggle_console)
        row.addWidget(self.collapse_button)
        for control in (*self.server_buttons.values(), self.keyboard_help, self.quick_button, self.collapse_button):
            control.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return widget

    def make_console_body(self):
        widget, column = panel("consoleBody", QVBoxLayout)
        widget.setMinimumHeight(98)
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setObjectName("log")
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setMaximumBlockCount(5000)
        self.output.document().setDocumentMargin(13)
        column.addWidget(self.output, 1)
        form, row = panel("consoleForm", QHBoxLayout, (10, 5, 10, 6), 8)
        row.addWidget(label("›", muted=True))
        self.command = CommandLine(widget)
        row.addWidget(self.command, 1)
        self.send = button("Отправить", name="send")
        row.addWidget(self.send)
        context = button("+ В чат", flat=True)
        context.setToolTip("Прикрепить выделенные строки или конец журнала к сообщению")
        context.clicked.connect(self.attach_console_context)
        row.addWidget(context)
        column.addWidget(form)
        return widget

    def set_quick_available(self, available):
        self.quick_available = available
        if self.quick_commands is not None:
            self.quick_commands.set_available(available)

    def show_quick_commands(self):
        if self.quick_commands is None:
            run = self.demo_command if self.demo else lambda command: self.connection.run("command", command)
            self.quick_commands = QuickCommands(self, run)
        self.quick_commands.set_available(self.quick_available)
        self.quick_commands.show()
        self.quick_commands.raise_()
        self.quick_commands.activateWindow()

    def search_files(self):
        query = self.filter.text().strip()
        if not query:
            self.filter.setFocus()
            return
        if self.demo:
            self.show_search_results(query, sorted(path for path in FILES if query.casefold() in path.casefold()),
                                     False)
        else:
            self.files.search(query)

    def show_search_results(self, query, paths, incomplete):
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Поиск файлов · {query}")
        dialog.resize(510, 340)
        layout = QVBoxLayout(dialog)
        status = f"Найдено: {len(paths)}" if paths else "Файлы не найдены"
        if incomplete:
            status += " · Поиск охватил часть папок или достиг лимита"
        layout.addWidget(label(status, muted=True))
        results = QListWidget()
        results.addItems(paths)
        layout.addWidget(results, 1)
        open_button = button("Открыть")
        open_button.setEnabled(bool(paths))
        open_button.clicked.connect(dialog.accept)
        results.itemActivated.connect(dialog.accept)
        layout.addWidget(open_button, alignment=Qt.AlignmentFlag.AlignRight)
        if paths:
            results.setCurrentRow(0)
            results.setFocus()
        if dialog.exec() == QDialog.DialogCode.Accepted and results.currentItem():
            path = results.currentItem().text()
            if self.demo:
                self.open_file(path, FILES[path].rstrip("\n"))
            else:
                self.files.open_path(path)

    def make_editor(self):
        widget, column = panel("editorPanel", QVBoxLayout)
        widget.setMinimumHeight(135)
        self.tabs = EditorTabs()
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.currentChanged.connect(self.update_editor_status)
        self.tabs.currentChanged.connect(lambda: self.text_search.dismiss(focus=False)
                                         if self.text_search.target is not self.output else None)
        self.editor_stack = QStackedLayout()
        column.addLayout(self.editor_stack, 1)
        self.editor_stack.addWidget(self.tabs)
        self.save = button("Сохранить")
        self.save.setShortcut(QKeySequence(QKeySequence.StandardKey.Save))
        self.save.setEnabled(False)
        self.save.setToolTip("Демонстрационные файлы хранятся в памяти" if self.demo
                             else "Сохранить на сервере (Ctrl+S)")
        corner, row = panel("editorToolbar", QHBoxLayout, (8, 0, 10, 0))
        context = button("+ В чат", flat=True)
        context.setToolTip("Добавить файл в контекст ассистента. Сверните консоль и закройте вкладки, чтобы открыть чат.")
        context.clicked.connect(self.attach_editor_context)
        row.addWidget(context)
        row.addWidget(self.save)
        self.tabs.setCornerWidget(corner)
        self.assistant = Assistant(self)
        self.assistant.setMinimumHeight(345)
        self.assistant.transcript.setMinimumHeight(92)
        self.assistant_scroll = QScrollArea()
        self.assistant_scroll.setObjectName("workspaceScroll")
        self.assistant_scroll.setWidgetResizable(True)
        self.assistant_scroll.setWidget(self.assistant)
        self.editor_stack.addWidget(self.assistant_scroll)
        self.tabs.currentChanged.connect(self.update_assistant_visibility)
        return widget

    def attach_console_context(self):
        text = self.output.textCursor().selectedText().replace("\u2029", "\n")
        self.assistant.attach_context("Консоль Project Zomboid", text or self.output.toPlainText()[-12000:])

    def attach_editor_context(self):
        page = self.tabs.currentWidget()
        if page is not None:
            text = page.editor.textCursor().selectedText().replace("\u2029", "\n")
            self.assistant.attach_context(page.path, text or page.editor.toPlainText())

    def make_status_bar(self):
        widget, row = panel("statusBar", QHBoxLayout, (12, 0, 12, 0), 13)
        widget.setFixedHeight(30)
        row.addWidget(label("Zomboid/Server", muted=True))
        self.filename_status = label("", muted=True)
        row.addWidget(self.filename_status)
        row.addStretch()
        self.position_status = label("", muted=True)
        row.addWidget(self.position_status)
        self.encoding_status = label("", muted=True)
        row.addWidget(self.encoding_status)
        self.transfer = label("")
        self.transfer.setStyleSheet("color: #d0b1fa" if self.demo else "color: #a1a1c6")
        row.addWidget(self.transfer)
        row.addWidget(QSizeGrip(widget))
        return widget

    def toggle_console(self):
        if self.console_body.isHidden():
            self.console_body.show()
            self.update_assistant_visibility()
            available = self.splitter.height() - self.splitter.handleWidth()
            self.splitter.setSizes([self._console_height, max(0, available - self._console_height)])
            self.collapse_button.setText("Свернуть ⌃")
        else:
            self._console_height = self.console_body.height()
            self.console_body.hide()
            self.collapse_button.setText("Развернуть ⌄")
            self.update_assistant_visibility()

    def update_assistant_visibility(self, _index=None):
        show_assistant = self.console_body.isHidden() and self.tabs.count() == 0
        self.editor_stack.setCurrentWidget(self.assistant_scroll if show_assistant else self.tabs)
        if not show_assistant:
            self.assistant.cancel_request()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_width(event.size().width())
        if event.oldSize().width() < 0:
            self._console_height = 163 if event.size().width() < 1150 else 181
            self.splitter.setSizes([self._console_height, self.height() - self._console_height - 105])

    def apply_width(self, width):
        self.update_button.setText("Проверить обновления" if width >= 980 else "Обновления")
        self.sidebar.setFixedWidth(235 if width >= 1100 else 185 if width >= 900 else 160)
        self.console_title.setVisible(width >= 900)
        self.keyboard_help.setText("Горячие клавиши" if width >= 980 else "⌨")
        self.quick_button.setText("Быстрые команды" if width >= 900 else "Команды")
        self.server_buttons["restart"].setText("Перезапуск" if width < 900 else "Перезапустить")
        self.server_buttons["save"].setText("Сохранить" if width < 900 else "Сохранить мир")
        self.quick_button.setAccessibleName("Быстрые команды")
        for index in range(self.tabs.count()):
            self.tabs.widget(index).minimap.setVisible(width >= 1150)

    def can_close(self):
        if hasattr(self.connection, "can_close") and not self.connection.can_close():
            return False
        if self.update_check.job is not None:
            return False
        if self.files is not None:
            pages = [self.tabs.widget(i) for i in range(self.tabs.count())]
            if self.files.saving():
                return False
            if any(page.editor.document().isModified() for page in pages):
                answer = QMessageBox.question(self, "Закрыть приложение?",
                                              "Есть несохранённые файлы. Закрыть приложение?",
                                              defaultButton=QMessageBox.StandardButton.No)
                return answer == QMessageBox.StandardButton.Yes
        return True

    def closeEvent(self, event):
        if not self.property("switchingGame") and not self.update_check.installing and not self.can_close():
            event.ignore()
            return
        if self.files is not None:
            self.files.close()
        self.assistant.shutdown()
        if self.connection is not None:
            self.connection.close()
        super().closeEvent(event)

    def refresh_tree(self):
        if self.demo:
            self.populate_tree()
        else:
            self.files.refresh_tree()

    def populate_demo(self):
        self.ssh_status.setText("●  SSH · Подключено (демо)")
        self.ssh_status.setStyleSheet("color: #d0b1fa")
        self.connection_button.setText("Отключить")
        self.connection_button.setEnabled(False)
        self.transfer.setText("●  SFTP · Демо")
        self.populate_tree()
        for stamp, level, message in LOG:
            self.write_log_parts(((f"{stamp}  ", "#a1a1c6"),
                                  (f"{level:7}", "#d0b1fa" if level == "SSH" else "#aaa8ff"),
                                  (message + "\n", "#b8b9d8")))
        self.open_file("servertest.ini", FILES["servertest.ini"].rstrip("\n"))
        self.open_file("servertest_SandboxVars.lua", FILES["servertest_SandboxVars.lua"].rstrip("\n"))
        self.tabs.setCurrentIndex(0)
        editor = self.tabs.widget(0).editor
        if self.conflict:
            cursor = QTextCursor(editor.document().findBlockByNumber(4))
            cursor.select(QTextCursor.SelectionType.LineUnderCursor)
            cursor.insertText("MaxPlayers=16")
            editor.setTextCursor(cursor)
        else:
            editor.setTextCursor(QTextCursor(editor.document().findBlockByNumber(2)))
        self.command.returnPressed.connect(self.demo_command)
        self.send.clicked.connect(self.demo_command)
        self.server_buttons["start"].setEnabled(False)
        self.server_buttons["stop"].setEnabled(False)
        self.server_buttons["restart"].setEnabled(False)
        self.server_buttons["players"].clicked.connect(lambda: self.demo_command("players"))
        self.server_buttons["save"].clicked.connect(lambda: self.demo_command("save"))

    def populate_tree(self):
        self.tree.clear()
        root = QTreeWidgetItem(self.tree, ["Zomboid/Server"])
        for path in FILES:
            if "/" not in path:
                self.add_file_item(root, path)
        for folder in DIRECTORIES:
            directory = QTreeWidgetItem(root, [folder])
            if folder in ("plugins", "world"):
                directory.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            for path in FILES:
                if path.startswith(folder + "/"):
                    self.add_file_item(directory, path)
            directory.setExpanded(folder in ("config", "logs"))
        root.setExpanded(True)
        self.tree.setCurrentItem(root.child(0))
        self.filter_tree(self.filter.text())

    def add_file_item(self, parent, path):
        item = QTreeWidgetItem(parent, ["·   " + path.rsplit("/", 1)[-1]])
        item.setData(0, Qt.ItemDataRole.UserRole, path)

    def filter_tree(self, text):
        root = self.tree.topLevelItem(0)
        if root is None:
            return

        def match(item):
            descendants = [match(item.child(index)) for index in range(item.childCount())]
            visible = text.casefold() in item.text(0).casefold() or any(descendants)
            item.setHidden(not visible)
            if text and any(descendants):
                item.setExpanded(True)
            return visible

        match(root)

    def open_item(self, item, _column):
        if self.demo:
            path = item.data(0, Qt.ItemDataRole.UserRole)
            if path:
                self.open_file(path, FILES[path].rstrip("\n"))
        else:
            self.files.open(item)

    def find_tab(self, path, host):
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if page.path == path and page.host == host:
                return index
        return -1

    def open_file(self, path, text, *, host=None):
        existing = self.find_tab(path, host)
        if existing >= 0:
            self.tabs.setCurrentIndex(existing)
            return self.tabs.widget(existing)
        page, column = panel("editorPage", QVBoxLayout)
        page.path = path
        page.host = host
        page.conflict = None
        page.resolve_button = None
        column.addWidget(label("Zomboid/Server  ›  " + path.replace("/", "  ›  "), muted=True))
        column.itemAt(0).widget().setContentsMargins(14, 0, 0, 0)
        column.itemAt(0).widget().setFixedHeight(32)
        if host is not None or (self.conflict and path == "servertest.ini"):
            banner, row = panel("conflictBar", QHBoxLayout, (14, 0, 10, 0))
            row.addWidget(label("Файл изменился на сервере. Твои правки остаются в редакторе.",
                                name="conflict"), 1)
            resolve = button("Решить конфликт", flat=True)
            if host is None:
                resolve.setEnabled(False)
                resolve.setToolTip("Демонстрация предупреждения")
            else:
                resolve.clicked.connect(lambda: self.files.resolve(page))
            row.addWidget(resolve)
            column.addWidget(banner)
            page.conflict_banner = banner
            page.resolve_button = resolve
            banner.setVisible(host is None)
        body, row = panel("document", QHBoxLayout)
        page.editor = Editor(text)
        page.minimap = Minimap()
        page.minimap.editor = page.editor
        page.minimap.setVisible(self.width() >= 1150)
        row.addWidget(page.editor, 1)
        row.addWidget(page.minimap)
        column.addWidget(body, 1)
        page.editor.cursorPositionChanged.connect(self.update_editor_status)
        page.editor.textChanged.connect(page.minimap.update)
        page.editor.document().modificationChanged.connect(
            lambda modified: self.update_tab_title(page, modified))
        index = self.tabs.addTab(page, path.rsplit("/", 1)[-1])
        if host:
            self.tabs.setTabToolTip(index, f"{host} · {path}")
        close = button("×", name="closeTab", flat=True)
        close.setAccessibleName("Закрыть " + path)
        close.clicked.connect(lambda: self.close_tab(self.tabs.indexOf(page)))
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
        self.tabs.setCurrentIndex(index)
        page.editor.setFocus()
        return page

    def update_tab_title(self, page, modified):
        name = page.path.rsplit("/", 1)[-1]
        self.tabs.setTabText(self.tabs.indexOf(page), name + ("  ●" if modified else ""))
        if self.files:
            self.files.update_controls()

    def close_tab(self, index):
        page = self.tabs.widget(index)
        if page is None or (self.files and self.files.saving_page(page)):
            return
        if page.editor.document().isModified():
            answer = QMessageBox.question(self, "Закрыть файл?", "Закрыть вкладку без сохранения?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.tabs.removeTab(index)
        page.deleteLater()

    def update_editor_status(self, _index=None):
        page = self.tabs.currentWidget()
        self.filename_status.setText(page.path.rsplit("/", 1)[-1] if page else "")
        self.filename_status.setToolTip(page.host if page and page.host else "")
        text_file = getattr(page, "text_file", None)
        encoding = "UTF-8 BOM" if text_file and text_file.bom else "UTF-8"
        newline = "CRLF" if text_file and text_file.newline == "\r\n" else "LF"
        self.encoding_status.setText(f"{encoding}    {newline}" if page else "")
        if page:
            cursor = page.editor.textCursor()
            self.position_status.setText(f"Стр {cursor.blockNumber() + 1}, стлб {cursor.positionInBlock() + 1}")
        else:
            self.position_status.clear()
        if self.files:
            self.files.update_controls()

    def append_server_log(self, text, prefix):
        segments, pending, correction = split_log(text, prefix)
        parts = ((segment, "#b8b9d8" if level == "neutral" else LOG_COLORS[level])
                 for segment, level in segments)
        self.write_log_parts(parts, correction)
        return pending

    def write_log_parts(self, parts, correction=None):
        bar = self.output.verticalScrollBar()
        follow = bar.value() >= bar.maximum()
        cursor = QTextCursor(self.output.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        if correction is not None:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(LOG_COLORS[correction]))
            cursor.mergeCharFormat(fmt)
            cursor.movePosition(QTextCursor.MoveOperation.End)
        for text, color in parts:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            cursor.insertText(text, fmt)
        excess = self.output.document().characterCount() - 1_000_000
        if excess > 0:
            cursor.setPosition(0)
            cursor.setPosition(excess, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        cursor.endEditBlock()
        if follow:
            bar.setValue(bar.maximum())

    def demo_command(self, saved_command=None):
        # QPushButton.clicked passes a boolean while Return passes no argument.
        from_input = not isinstance(saved_command, str)
        command = self.command.text().strip().removeprefix("/") if from_input else saved_command
        if not command:
            return
        self.write_log_parts(((f"ДЕМО    > {command}\n", "#aaa8ff"),))
        if command == "players":
            self.write_log_parts(((LOG[-1][-1] + "\n", "#b8b9d8"),))
        self.command.remember(command)
        if from_input:
            self.command.clear()
