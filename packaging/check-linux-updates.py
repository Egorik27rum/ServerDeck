"""Exercise both Linux update buttons against controlled GitHub metadata."""

import io
import json
import os
import time
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from qt_updates import UpdateCheck
from updates import APPIMAGE, FLATPAK, REPOSITORY

app = QApplication([])
for image, asset in (("/tmp/ServerDeck.AppImage", APPIMAGE), ("", FLATPAK)):
    window = QWidget()
    button = QPushButton(window)
    check = UpdateCheck(window, button)
    fixtures = {
        "tag_name": "v0.2.2",
        "draft": False,
        "prerelease": False,
        "assets": [{
            "name": asset,
            "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/v0.2.2/{asset}",
            "digest": "sha256:" + "0" * 64,
            "size": 1,
        }],
    }
    for version in ("0.2.1", "0.2.2"):
        with (
            patch.dict(os.environ, {"APPIMAGE": image}),
            patch("qt_updates.Path.is_file", return_value=not image),
            patch("qt_updates.linux_version", return_value=version),
            patch("updates.urlopen", return_value=io.BytesIO(json.dumps(fixtures).encode())),
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask,
            patch.object(QMessageBox, "information") as current,
            patch.object(QMessageBox, "warning") as warn,
        ):
            button.click()
            deadline = time.monotonic() + 5
            while check.job and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            assert check.job is None and not warn.called, warn.call_args
            if version == "0.2.1":
                assert ask.called and "v0.2.2" in ask.call_args.args[2]
            else:
                assert current.called and not ask.called
    print(f"Update button: {asset} selects the correct release asset")
    window.deleteLater()
    app.processEvents()
