import json
import sqlite3
from pathlib import Path
from typing import Any

from platformdirs import user_log_path
from PySide6.QtCore import Property, QEvent, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from dot.config.settings import Settings
from dot.platform.desktop import (
    is_ptt_message,
    is_stop_message,
    parse_hotkey,
    register_ptt,
    register_stop,
    unregister_ptt,
    unregister_stop,
)
from dot.ui.desktop_bridge import DesktopBridge
from dot.ui.memory_bridge import MemoryBridge
from dot.ui.provider_bridge import ProviderBridge
from dot.ui.voice_bridge import VoiceBridge

WEB = Path(__file__).parent / "web"
ASSETS = frozenset(
    QUrl.fromLocalFile(str(WEB / name)).toString()
    for name in (
        "index.html",
        "shell.css",
        "shell.js",
        "providers.js",
        "desktop.js",
        "dashboard.js",
        "memory.js",
        "voice.js",
        "live_voice.js",
        "globe.js",
        "globe-gpu.js",
        "land.js",
        "vendor/three.min.js",
        "fonts/Rajdhani-SemiBold.ttf",
        "fonts/ShareTechMono-Regular.ttf",
    )
)


class LocalRequests(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        url = info.requestUrl().toString()
        info.block(url not in ASSETS and url != "qrc:///qtwebchannel/qwebchannel.js")


class Bridge(QObject):
    connected = Signal()

    reducedChanged = Signal(bool)
    pausedChanged = Signal(bool)
    appearanceChanged = Signal(str)
    generalChanged = Signal(str)
    historyCleared = Signal()
    preferenceRequested = Signal(bool)
    appearanceRequested = Signal(str)
    generalRequested = Signal(str)
    historyClearRequested = Signal()

    def __init__(self, settings: Settings, path: Path, parent: QObject) -> None:
        super().__init__(parent)
        self.motion_reduced = settings.reduce_motion
        self._settings = settings
        self._path = path

    @Property(bool, notify=reducedChanged)
    def reduced(self) -> bool:
        return self.motion_reduced

    @Slot(bool)
    def setReduced(self, value: bool) -> None:
        self.preferenceRequested.emit(value)

    @Slot(result=str)
    def appearanceState(self) -> str:
        s = self._settings
        return json.dumps(
            {
                "reduce_motion": s.reduce_motion,
                "accent": s.accent,
                "intensity": s.intensity,
                "compact_mode": s.compact_mode,
            }
        )

    @Slot(str)
    def setAppearance(self, raw: str) -> None:
        self.appearanceRequested.emit(raw)

    @Slot(result=str)
    def generalState(self) -> str:
        s = self._settings
        log_file = user_log_path("DOT", appauthor=False) / "dot.log"
        return json.dumps(
            {
                "always_on_top": s.always_on_top,
                "close_to_tray": s.close_to_tray,
                "stop_hotkey": s.stop_hotkey,
                "ptt_hotkey": s.ptt_hotkey,
                "paths": {
                    "settings": str(self._path),
                    "database": str(self._path.with_name("desktop.sqlite3")),
                    "skills": str(self._path.parent / "skills"),
                    "logs": str(log_file),
                },
            }
        )

    @Slot(str)
    def configureGeneral(self, raw: str) -> None:
        self.generalRequested.emit(raw)

    @Slot()
    def clearHistory(self) -> None:
        self.historyClearRequested.emit()

    @Slot(result=str)
    def logEntries(self) -> str:
        log_file = user_log_path("DOT", appauthor=False) / "dot.log"
        if not log_file.is_file():
            return "[]"
        try:
            lines = log_file.read_text(encoding="utf-8").splitlines()[-60:]
            return json.dumps([json.loads(line) for line in reversed(lines) if line])
        except (OSError, ValueError):
            return "[]"

    @Slot()
    def ready(self) -> None:
        self.connected.emit()


def _tray_icon() -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(QColor("#000000"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#ffae56"), 3))
    painter.drawEllipse(6, 6, 20, 20)
    painter.setPen(QPen(QColor("#e3e6df"), 2))
    painter.drawPoint(16, 16)
    painter.end()
    return QIcon(pix)


class TitleBar(QWidget):
    def __init__(self, on_double_click: Any) -> None:
        super().__init__()
        self._on_double_click = on_double_click

    def mousePressEvent(self, event: QMouseEvent) -> None:
        handle = self.window().windowHandle()
        if handle and event.button() == Qt.MouseButton.LeftButton:
            handle.startSystemMove()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_double_click()
        else:
            super().mouseDoubleClickEvent(event)


class MainWindow(QMainWindow):
    def __init__(
        self, path: Path, settings: Settings, *, smoke_test: bool = False
    ) -> None:
        super().__init__()
        self.path = path
        self.smoke_test = smoke_test
        self._quitting = False
        self.setWindowTitle("DOT")
        flags = Qt.WindowType.FramelessWindowHint
        if settings.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.resize(1120, 700)
        self.setMinimumSize(450, 280)
        root = QWidget()
        self.setCentralWidget(root)
        self.setStyleSheet(
            "QWidget {background:#000000;color:#cbd2d3;font-family:'Segoe UI'}"
            "QPushButton {border:1px solid transparent;border-radius:3px;padding:2px 7px}"
            "QPushButton:hover,QPushButton:checked {background:#161a1c;color:#ffffff}"
            "QPushButton:focus {border-color:#ffae56}"
        )
        layout = QVBoxLayout(root)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        title = TitleBar(self.toggle_maximize)
        controls = QHBoxLayout(title)
        controls.setContentsMargins(10, 3, 4, 3)
        controls.setSpacing(2)
        controls.addWidget(QLabel("DOT Desktop"))
        controls.addStretch()
        self.compact_btn = QPushButton("Compact")
        self.compact_btn.setCheckable(True)
        self.compact_btn.setChecked(settings.compact_mode)
        self.compact_btn.clicked.connect(self.toggle_compact)
        self.pin_btn = QPushButton("Pin")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(settings.always_on_top)
        self.pin_btn.clicked.connect(self.toggle_pin)
        view_btn = QPushButton("View")
        view_menu = QMenu(view_btn)
        view_menu.addAction("Hide to tray", self.hide_to_tray)
        self.full_btn = view_menu.addAction("Full screen (F11)", self.toggle_fullscreen)
        view_btn.setMenu(view_menu)
        self.max_btn = QPushButton("□")
        self.max_btn.setFixedWidth(30)
        self.max_btn.setToolTip("Maximize or restore")
        self.max_btn.setAccessibleName("Maximize or restore")
        self.max_btn.clicked.connect(self.toggle_maximize)
        controls.addWidget(self.compact_btn)
        controls.addWidget(self.pin_btn)
        controls.addWidget(view_btn)
        minimize = QPushButton("−")
        minimize.setFixedWidth(30)
        minimize.setAccessibleName("Minimize")
        minimize.setToolTip("Minimize")
        minimize.clicked.connect(self.showMinimized)
        controls.addWidget(minimize)
        controls.addWidget(self.max_btn)
        close = QPushButton("×")
        close.setFixedWidth(30)
        close.setAccessibleName("Close")
        close.setToolTip("Close")
        close.clicked.connect(self.close)
        controls.addWidget(close)
        layout.addWidget(title)
        self.view = QWebEngineView()
        layout.addWidget(self.view, 1)
        controls.addWidget(QSizeGrip(root))
        self.profile = QWebEngineProfile(self)
        self.interceptor = LocalRequests(self.profile)
        self.profile.setUrlRequestInterceptor(self.interceptor)
        self.page = QWebEnginePage(self.profile, self.view)
        self.page.setBackgroundColor(QColor("#000000"))
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.view.setAcceptDrops(False)
        attrs = QWebEngineSettings.WebAttribute
        for attribute in (
            attrs.LocalContentCanAccessRemoteUrls,
            attrs.JavascriptCanOpenWindows,
            attrs.LocalStorageEnabled,
            attrs.HyperlinkAuditingEnabled,
        ):
            self.page.settings().setAttribute(attribute, False)
        self.channel = QWebChannel(self.page)
        self.bridge = Bridge(settings, path, self.channel)
        self.bridge.preferenceRequested.connect(self.save_motion)
        self.bridge.appearanceRequested.connect(self.save_appearance)
        self.bridge.generalRequested.connect(self.save_general)
        self.bridge.historyClearRequested.connect(self.clear_history)
        self.providers = ProviderBridge(path, settings, self.channel)
        self.desktop = DesktopBridge(self.providers, int(self.winId()))
        self.voice = VoiceBridge(self.providers, self.channel, desktop=self.desktop)
        self.memory_bridge = MemoryBridge(self.providers, self.channel)
        self.desktop.announce = self.voice.announce_action
        self.providers.turnStarted.connect(self.voice.bargeIn)
        self.desktop.hotkey = register_stop(int(self.winId()), settings.stop_hotkey)
        self.voice.ptt_hotkey = register_ptt(int(self.winId()), settings.ptt_hotkey)
        self.quit_timer = QTimer(self)
        self.quit_timer.setSingleShot(True)
        self.quit_timer.timeout.connect(self.quit_app)
        self.desktop.activity.connect(self.handle_activity)
        self.desktop.appControlRequested.connect(self.handle_app_control)
        self.channel.registerObject("desktop", self.desktop)
        self.channel.registerObject("providers", self.providers)
        self.channel.registerObject("voice", self.voice)
        self.channel.registerObject("memory", self.memory_bridge)
        self.channel.registerObject("shell", self.bridge)
        self.page.setWebChannel(self.channel)
        self._fullscreen_shortcut = QShortcut(QKeySequence("F11"), self)
        self._fullscreen_shortcut.activated.connect(self.toggle_fullscreen)
        self.tray = QSystemTrayIcon(_tray_icon(), self)
        self.tray.setToolTip("DOT Desktop Assistant")
        menu = QMenu(self)
        menu.addAction("Show DOT", self.restore_from_tray)
        menu.addAction("Hide to Tray", self.hide_to_tray)
        menu.addAction("Emergency STOP", self.desktop.stop)
        menu.addSeparator()
        menu.addAction("Quit DOT", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        if not smoke_test and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            if self.isVisible() and not self.isMinimized():
                self.hide_to_tray()
            else:
                self.restore_from_tray()

    def restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.bridge.pausedChanged.emit(False)

    def hide_to_tray(self) -> None:
        if self.tray.isVisible():
            self.hide()
            self.bridge.pausedChanged.emit(True)
        else:
            self.showMinimized()

    def quit_app(self) -> None:
        self._quitting = True
        self.close()

    def handle_activity(self, kind: str, message: str) -> None:
        if self.voice.is_live_active():
            if kind == "stop":
                self.quit_timer.stop()
                self.voice.stopAll(keep_mic=True)
            return
        if kind in {"result", "reminder"}:
            self.voice.say_result(message)
        elif kind == "idle":
            self.voice.finish_narration()
        elif kind == "stop":
            self.quit_timer.stop()
            self.voice.stopAll(keep_mic=True)

    def handle_app_control(self, action: str) -> None:
        if action == "quit":
            self.quit_timer.start(7000)
        elif action == "minimize":
            self.showMinimized()
        elif action == "tray":
            self.hide_to_tray()
        elif action == "restore":
            self.restore_from_tray()
        elif action == "compact":
            self.toggle_compact(not self.providers.settings.compact_mode)

    def toggle_maximize(self) -> None:
        if self.isFullScreen() or self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self.full_btn.setText("Full screen (F11)")
        else:
            self.showFullScreen()
            self.full_btn.setText("Exit full screen (F11)")

    def toggle_compact(self, checked: bool) -> None:
        s = self.providers.settings
        self.save_appearance(
            json.dumps(
                {
                    "reduce_motion": s.reduce_motion,
                    "accent": s.accent,
                    "intensity": s.intensity,
                    "compact_mode": checked,
                }
            )
        )

    def toggle_pin(self, checked: bool) -> None:
        s = self.providers.settings
        self.save_general(
            json.dumps(
                {
                    "always_on_top": checked,
                    "close_to_tray": s.close_to_tray,
                    "stop_hotkey": s.stop_hotkey,
                    "ptt_hotkey": s.ptt_hotkey,
                }
            )
        )

    def nativeEvent(self, eventType: Any, message: int) -> object:
        if hasattr(self, "desktop") and is_stop_message(int(message)):
            self.desktop.stop()
            return True, 0
        if hasattr(self, "voice") and is_ptt_message(int(message)):
            self.voice.togglePtt()
            return True, 0
        return super().nativeEvent(eventType, message)

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            self.providers.settings.close_to_tray
            and not self._quitting
            and not self.smoke_test
            and self.tray.isVisible()
        ):
            event.ignore()
            self.hide_to_tray()
            return
        self.desktop.cancel()
        self.desktop.timer.stop()
        if hasattr(self, "voice"):
            self.voice.shutdown_sync()
            if self.voice.ptt_hotkey:
                unregister_ptt(int(self.winId()))
        if self.desktop.hotkey:
            unregister_stop(int(self.winId()))
        if hasattr(self, "tray"):
            self.tray.hide()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def load_hud(self) -> None:
        self.view.setUrl(QUrl.fromLocalFile(str(WEB / "index.html")))

    def save_motion(self, checked: bool) -> None:
        s = self.providers.settings
        self.save_appearance(
            json.dumps(
                {
                    "reduce_motion": checked,
                    "accent": s.accent,
                    "intensity": s.intensity,
                    "compact_mode": s.compact_mode,
                }
            )
        )

    def save_appearance(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            self.providers.persist(
                reduce_motion=bool(fields["reduce_motion"]),
                accent=str(fields["accent"]),
                intensity=float(fields["intensity"]),
                compact_mode=bool(fields["compact_mode"]),
            )
        except (OSError, ValueError, KeyError, TypeError):
            self.bridge.reducedChanged.emit(self.bridge.motion_reduced)
            QMessageBox.warning(self, "DOT", "Could not save your appearance preference.")
            return
        s = self.providers.settings
        self.bridge._settings = s
        self.bridge.motion_reduced = s.reduce_motion
        self.compact_btn.setChecked(s.compact_mode)
        self.bridge.reducedChanged.emit(s.reduce_motion)
        self.bridge.appearanceChanged.emit(self.bridge.appearanceState())

    def save_general(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            stop_hk = str(fields["stop_hotkey"]).strip()
            ptt_hk = str(fields["ptt_hotkey"]).strip()
            if parse_hotkey(stop_hk) == parse_hotkey(ptt_hk):
                raise ValueError("Shortcuts must be distinct.")
            pin = bool(fields["always_on_top"])
            tray_close = bool(fields["close_to_tray"])
            self.providers.persist(
                always_on_top=pin,
                close_to_tray=tray_close,
                stop_hotkey=stop_hk,
                ptt_hotkey=ptt_hk,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.bridge.generalChanged.emit(
                json.dumps({"status": f"Invalid settings: {exc}"})
            )
            return
        s = self.providers.settings
        self.bridge._settings = s
        self.pin_btn.setChecked(s.always_on_top)
        if self.desktop.hotkey:
            unregister_stop(self.desktop.hwnd)
        if self.voice.ptt_hotkey:
            unregister_ptt(self.desktop.hwnd)
        if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != s.always_on_top:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, s.always_on_top)
            self.show()
        hwnd = int(self.winId())
        self.desktop.hwnd = hwnd
        self.desktop.hotkey = register_stop(hwnd, s.stop_hotkey)
        self.voice.ptt_hotkey = register_ptt(hwnd, s.ptt_hotkey)
        self.voice.refresh()
        self.bridge.generalChanged.emit(
            json.dumps(
                {
                    "status": "General settings saved.",
                    "stopRegistered": self.desktop.hotkey,
                    "state": json.loads(self.bridge.generalState()),
                }
            )
        )

    def clear_history(self) -> None:
        try:
            self.providers.journal.clear_messages()
        except sqlite3.Error:
            self.bridge.generalChanged.emit(
                json.dumps({"status": "Could not clear conversation history."})
            )
            return
        self.desktop.cancelTurn()
        self.providers.stop()
        self.bridge.historyCleared.emit()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "bridge"):
            self.bridge.pausedChanged.emit(self.isMinimized())
