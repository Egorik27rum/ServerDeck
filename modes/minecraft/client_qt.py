"""Qt Widgets client for a Minecraft server managed over OpenSSH."""

import argparse
import sys
from pathlib import Path

from .mc_client.settings import load_host, settings_path
from updates import clear_downloads, installed_client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", help="SSH host alias or user@host")
    parser.add_argument("--setup", action="store_true", help="configure a server")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--demo", action="store_true", help="show local sample files and logs")
    preview.add_argument("--demo-conflict", action="store_true", help="preview a file conflict")
    args = parser.parse_args()

    if sys.platform == "win32":
        from ctypes import windll

        windll.shell32.SetCurrentProcessExplicitAppUserModelID("Egorik27rum.GameServerClient")

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from .mc_client.qt_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationDisplayName("ServerDeck")
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "mc_client" / "assets" / "app.ico")))
    from .mc_client.profile import load_profile
    from .mc_client.qt_setup import Setup

    demo = args.demo or args.demo_conflict
    profile = None if args.host or demo else load_profile()
    if not demo and args.setup:
        backdrop = MainWindow(None)
        backdrop.show()
        setup = Setup(backdrop, profile=profile)
        accepted = setup.exec()
        backdrop.close()
        if not accepted:
            return 0
        profile = setup.profile

    host = profile.host if profile else args.host
    if not demo and not profile and not host and settings_path().is_file():
        host = load_host()
    window = MainWindow(host, demo=demo, conflict=args.demo_conflict, profile=profile)
    if installed_client():
        from PySide6.QtCore import QTimer

        QTimer.singleShot(10000, clear_downloads)
    window.show()
    if not demo and profile is None and not host:
        window.configure_profile()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
