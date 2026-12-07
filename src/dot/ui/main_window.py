from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QEvent, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QCloseEvent, QMouseEvent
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
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from dot.config.settings import Settings
from dot.platform.desktop import (
    is_ptt_message,
    is_stop_message,
    register_ptt,
    register_stop,
    unregister_ptt,
    unregister_stop,
)
from dot.ui.desktop_bridge import DesktopBridge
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
        "voice.js",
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
    preferenceRequested = Signal(bool)

    def __init__(self, initial: bool, parent: QObject) -> None:
        super().__init__(parent)
        self.motion_reduced = initial

    @Property(bool, notify=reducedChanged)
    def reduced(self) -> bool:
        return self.motion_reduced

    @Slot(bool)
    def setReduced(self, value: bool) -> None:
        self.preferenceRequested.emit(value)

    @Slot()
    def ready(self) -> None:
        self.connected.emit()


class TitleBar(QWidget):
    def mousePressEvent(self, event: QMouseEvent) -> None:
        handle = self.window().windowHandle()
        if handle and event.button() == Qt.MouseButton.LeftButton:
            handle.startSystemMove()
        else:
            super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, path: Path, settings: Settings) -> None:
        super().__init__()
        self.path = path
        self.setWindowTitle("DOT")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.resize(1120, 700)
        self.setMinimumSize(450, 280)
        root = QWidget()
        self.setCentralWidget(root)
        self.setStyleSheet(
            "QWidget {background:#101211;color:#c4ccc6} QPushButton {border:0;padding:2px 10px} QPushButton:focus {border:1px solid #ffae56}"
        )
        layout = QVBoxLayout(root)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        title = TitleBar()
        controls = QHBoxLayout(title)
        controls.addWidget(QLabel("DOT   /   DESKTOP"))
        controls.addStretch()
        for label, action in (("Minimize", self.showMinimized), ("Close", self.close)):
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        layout.addWidget(title)
        self.view = QWebEngineView()
        layout.addWidget(self.view, 1)
        controls.addWidget(QSizeGrip(root))
        self.profile = QWebEngineProfile(self)
        self.interceptor = LocalRequests(self.profile)
        self.profile.setUrlRequestInterceptor(self.interceptor)
        self.page = QWebEnginePage(self.profile, self.view)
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
        self.bridge = Bridge(settings.reduce_motion, self.channel)
        self.bridge.preferenceRequested.connect(self.save_motion)
        self.providers = ProviderBridge(path, settings, self.channel)
        self.desktop = DesktopBridge(self.providers, int(self.winId()))
        self.voice = VoiceBridge(self.providers, self.channel)
        self.desktop.hotkey = register_stop(int(self.winId()))
        self.voice.ptt_hotkey = register_ptt(int(self.winId()))
        self.desktop.activity.connect(
            lambda kind, _: self.voice.stopAll() if kind == "stop" else None
        )
        self.channel.registerObject("desktop", self.desktop)
        self.channel.registerObject("providers", self.providers)
        self.channel.registerObject("voice", self.voice)
        self.channel.registerObject("shell", self.bridge)
        self.page.setWebChannel(self.channel)

    def nativeEvent(self, eventType: Any, message: int) -> object:
        if hasattr(self, "desktop") and is_stop_message(int(message)):
            self.desktop.stop()
            return True, 0
        if hasattr(self, "voice") and is_ptt_message(int(message)):
            self.voice.togglePtt()
            return True, 0
        return super().nativeEvent(eventType, message)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.desktop.cancel()
        self.desktop.timer.stop()
        if hasattr(self, "voice"):
            self.voice.shutdown_sync()
            if self.voice.ptt_hotkey:
                unregister_ptt(int(self.winId()))
        if self.desktop.hotkey:
            unregister_stop(int(self.winId()))
        super().closeEvent(event)

    def load_hud(self) -> None:
        self.view.setUrl(QUrl.fromLocalFile(str(WEB / "index.html")))

    def save_motion(self, checked: bool) -> None:
        try:
            self.providers.persist(reduce_motion=checked)
        except OSError:
            self.bridge.reducedChanged.emit(self.bridge.motion_reduced)
            QMessageBox.warning(self, "DOT", "Could not save your preference.")
            return
        self.bridge.motion_reduced = checked
        self.bridge.reducedChanged.emit(checked)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "bridge"):
            self.bridge.pausedChanged.emit(self.isMinimized())
