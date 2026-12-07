from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QMouseEvent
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
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from dot.config.settings import Settings, save

WEB = Path(__file__).parent / "web"
ASSETS = frozenset(
    QUrl.fromLocalFile(str(WEB / name)).toString()
    for name in ("index.html", "shell.css", "shell.js")
)


class LocalRequests(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        url = info.requestUrl().toString()
        info.block(url not in ASSETS and url != "qrc:///qtwebchannel/qwebchannel.js")


class Bridge(QObject):
    connected = Signal()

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
        self.resize(960, 600)
        self.setMinimumSize(450, 280)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        title = TitleBar()
        controls = QHBoxLayout(title)
        controls.addWidget(QLabel("DOT   /   DESKTOP"))
        controls.addStretch()
        self.motion = QCheckBox("Reduce motion")
        self.motion.setChecked(settings.reduce_motion)
        self.motion.toggled.connect(self.save_motion)
        controls.addWidget(self.motion)
        for label, action in (("Minimize", self.showMinimized), ("Close", self.close)):
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        layout.addWidget(title)
        self.view = QWebEngineView()
        layout.addWidget(self.view, 1)
        layout.addWidget(QSizeGrip(root), alignment=Qt.AlignmentFlag.AlignRight)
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
        self.bridge = Bridge(self.channel)
        self.channel.registerObject("shell", self.bridge)
        self.page.setWebChannel(self.channel)

    def load_hud(self) -> None:
        self.view.setUrl(QUrl.fromLocalFile(str(WEB / "index.html")))

    def save_motion(self, checked: bool) -> None:
        try:
            save(self.path, Settings(reduce_motion=checked))
        except OSError:
            self.motion.blockSignals(True)
            self.motion.setChecked(not checked)
            self.motion.blockSignals(False)
            QMessageBox.warning(self, "DOT", "Could not save your preference.")
