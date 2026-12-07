import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import win32con
from PySide6.QtWidgets import QApplication

from dot.config.settings import Settings, load, save
from dot.platform.desktop import parse_hotkey
from dot.ui.main_window import MainWindow
from dot.ui.provider_bridge import ProviderBridge


def test_phase6_settings_and_hotkey_parser() -> None:
    assert parse_hotkey("Ctrl+Alt+Esc") == (
        0x4000 | win32con.MOD_CONTROL | win32con.MOD_ALT,
        win32con.VK_ESCAPE,
    )
    assert parse_hotkey("Ctrl+Shift+F9") == (
        0x4000 | win32con.MOD_CONTROL | win32con.MOD_SHIFT,
        win32con.VK_F9,
    )
    for bad in ["Esc", "Unknown+A", "Ctrl+UnknownKey"]:
        with pytest.raises(ValueError):
            parse_hotkey(bad)

    with TemporaryDirectory(dir=Path.cwd()) as folder:
        path = Path(folder) / "settings.json"
        s = Settings(
            accent="teal",
            intensity=1.5,
            compact_mode=True,
            always_on_top=True,
            close_to_tray=True,
            stop_hotkey="Ctrl+Shift+X",
            ptt_hotkey="Ctrl+Shift+Space",
        )
        save(path, s)
        loaded = load(path)
        assert loaded.accent == "teal"
        assert loaded.intensity == 1.5
        assert loaded.compact_mode is True
        assert loaded.always_on_top is True
        assert loaded.close_to_tray is True
        assert loaded.stop_hotkey == "Ctrl+Shift+X"
        assert loaded.ptt_hotkey == "Ctrl+Shift+Space"


def test_sqlite_history_persists_across_restarts() -> None:
    app = QApplication.instance() or QApplication([sys.argv[0]])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        settings_path = Path(folder) / "settings.json"
        first = ProviderBridge(settings_path, Settings(), app)
        first.journal.add_message("user", "YOU", "hello dot")
        first.journal.add_message("assistant", "OpenAI / gpt-4o-mini", "hi there")
        first.journal.add("buy coffee")
        first.deleteLater()

        second = ProviderBridge(settings_path, Settings(), app)
        assert second.history == [
            {"role": "user", "content": "hello dot"},
            {"role": "assistant", "content": "hi there"},
        ]
        assert second.journal.notes() == ["buy coffee"]
        second.journal.clear_messages()
        second.deleteLater()

        third = ProviderBridge(settings_path, Settings(), app)
        assert third.history == []
        third.deleteLater()


@pytest.mark.asyncio
async def test_window_appearance_general_tray_and_clean_exit() -> None:
    QApplication.instance() or QApplication([sys.argv[0]])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        settings_path = Path(folder) / "settings.json"
        win = MainWindow(settings_path, Settings(), smoke_test=True)
        win.save_appearance(
            json.dumps(
                {
                    "reduce_motion": True,
                    "accent": "ice",
                    "intensity": 2.0,
                    "compact_mode": True,
                }
            )
        )
        assert win.providers.settings.accent == "ice"
        assert win.providers.settings.compact_mode is True
        assert win.compact_btn.isChecked()

        win.save_general(
            json.dumps(
                {
                    "always_on_top": True,
                    "close_to_tray": False,
                    "stop_hotkey": "Ctrl+Alt+Esc",
                    "ptt_hotkey": "Ctrl+Alt+Space",
                }
            )
        )
        assert win.providers.settings.always_on_top is True
        assert win.pin_btn.isChecked()

        win.save_general(
            json.dumps(
                {
                    "always_on_top": True,
                    "close_to_tray": False,
                    "stop_hotkey": "Ctrl+Alt+Esc",
                    "ptt_hotkey": "Ctrl+Alt+Esc",
                }
            )
        )
        # Duplicate shortcut must not overwrite valid settings.
        assert win.providers.settings.ptt_hotkey == "Ctrl+Alt+Space"

        win.toggle_maximize()
        win.toggle_maximize()
        win.hide_to_tray()
        win.restore_from_tray()
        win.quit_app()
        await win.providers.shutdown()
        await asyncio.sleep(0.02)
