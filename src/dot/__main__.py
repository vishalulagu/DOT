import argparse
import asyncio
import sqlite3
import sys

from platformdirs import user_config_path, user_log_path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from qasync import QEventLoop  # type: ignore[import-untyped]

from dot.config.settings import InvalidSettings, load
from dot.core.logs import configure
from dot.ui.main_window import MainWindow


def main() -> int:
    parser = argparse.ArgumentParser(description="DOT desktop assistant")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Open the window and exit after the local HUD connects.",
    )
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("DOT")
    path = user_config_path("DOT", appauthor=False) / "settings.json"
    try:
        logger = configure(user_log_path("DOT", appauthor=False))
        settings = load(path)
    except (OSError, InvalidSettings):
        message = f"Check access to the DOT log folder and verify settings at {path}."
        if args.smoke_test:
            print(message, file=sys.stderr)
        else:
            QMessageBox.critical(None, "DOT startup failed", message)
        return 1

    logger.info("startup")
    try:
        window = MainWindow(path, settings, smoke_test=args.smoke_test)
    except (OSError, sqlite3.Error):
        logger.error("config_error")
        message = f"Could not open the desktop database at {path.with_name('desktop.sqlite3')}."
        if args.smoke_test:
            print(message, file=sys.stderr)
        else:
            QMessageBox.critical(None, "DOT startup failed", message)
        return 1
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    timeout = QTimer(window)
    timeout.setSingleShot(True)
    connected = False

    def ready() -> None:
        nonlocal connected
        connected = True
        timeout.stop()
        logger.info("hud_ready")
        if args.smoke_test:
            QTimer.singleShot(150, window.close)

    def failed() -> None:
        logger.error("hud_error")
        if not args.smoke_test:
            QMessageBox.critical(window, "DOT", "The local HUD failed to initialize.")
        window.quit_app()

    window.bridge.connected.connect(ready)
    timeout.timeout.connect(failed)
    timeout.start(30000)
    window.show()
    window.load_hud()
    try:
        with loop:
            loop.run_forever()
            loop.run_until_complete(window.providers.shutdown())
    finally:
        asyncio.set_event_loop(None)
        logger.info("shutdown")
    return 0 if connected else 1


if __name__ == "__main__":
    raise SystemExit(main())
