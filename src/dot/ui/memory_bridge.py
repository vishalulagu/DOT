"""Qt WebChannel bridge for DOT's Skills, Instructions, Long-Term, and Self-Improvement Memory."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
from pydantic import ValidationError
from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from dot.config.secrets import CredentialUnavailable
from dot.config.settings import MemorySettings
from dot.providers.client import ProviderError
from dot.ui.provider_bridge import ProviderBridge


class MemoryBridge(QObject):
    updated = Signal(str)
    feedback = Signal(str)

    def __init__(self, providers: ProviderBridge, parent: QObject) -> None:
        super().__init__(parent)
        self.providers = providers

    @property
    def manager(self):
        return self.providers.memory

    def _snapshot(self) -> dict[str, object]:
        m = self.manager
        return {
            "settings": self.providers.settings.memory.model_dump(),
            "skillsDir": str(m.skills.root),
            "extraSkillsDirs": [str(p) for p in m.skills.extra_roots],
            "skills": [
                s.to_dict() for s in m.skills.list_skills(include_disabled=True)
            ],
            "instructions": [
                i.to_dict() for i in m.store.list_instructions(include_disabled=True)
            ],
            "memories": [
                item.to_dict() for item in m.store.list_memories(limit=150)
            ],
            "lessons": [
                lesson.to_dict()
                for lesson in m.store.list_lessons(include_disabled=True, limit=150)
            ],
        }

    @Slot(result=str)
    def state(self) -> str:
        return json.dumps(self._snapshot(), ensure_ascii=False)

    @Slot()
    def refresh(self) -> None:
        self.updated.emit(self.state())

    @Slot(str)
    def configureSettings(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            skills_dir = str(fields.get("skills_dir", "")).strip()
            if skills_dir:
                candidate = Path(skills_dir)
                if not candidate.is_absolute():
                    raise ValueError("Custom skills folder must be an absolute path.")
                candidate.mkdir(parents=True, exist_ok=True)
            parsed = MemorySettings.model_validate(
                {
                    "skills_enabled": bool(fields.get("skills_enabled", True)),
                    "skills_dir": skills_dir,
                    "instructions_enabled": bool(
                        fields.get("instructions_enabled", True)
                    ),
                    "long_term_enabled": bool(fields.get("long_term_enabled", True)),
                    "self_improve_enabled": bool(
                        fields.get("self_improve_enabled", True)
                    ),
                    "auto_learn": bool(fields.get("auto_learn", True)),
                    "auto_reflect": bool(fields.get("auto_reflect", False)),
                }
            )
            self.providers.persist(memory=parsed)
            self.refresh()
            self.feedback.emit("Memory & skills settings saved.")
        except (OSError, ValueError, TypeError, ValidationError) as exc:
            self.feedback.emit(f"Could not save memory settings: {exc}")

    @Slot()
    def openSkillsFolder(self) -> None:
        root = self.manager.skills.root
        root.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
            self.feedback.emit("Could not open the skills folder.")

    @Slot(str)
    def saveSkill(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            triggers_raw = str(fields.get("triggers", ""))
            triggers = [t.strip() for t in triggers_raw.split(",") if t.strip()]
            saved = self.manager.skills.save_skill(
                str(fields.get("name", "")),
                str(fields.get("description", "")),
                str(fields.get("body", "")),
                triggers=triggers,
                enabled=bool(fields.get("enabled", True)),
            )
            self.refresh()
            self.feedback.emit(f"Saved skill '{saved.name}'.")
        except (OSError, ValueError, TypeError) as exc:
            self.feedback.emit(f"Could not save skill: {exc}")

    @Slot(str, bool)
    def toggleSkill(self, name: str, enabled: bool) -> None:
        try:
            updated = self.manager.skills.set_enabled(name, enabled)
            self.refresh()
            self.feedback.emit(
                f"Skill '{updated.name}' {'enabled' if enabled else 'disabled'}."
            )
        except (OSError, FileNotFoundError, ValueError) as exc:
            self.feedback.emit(f"Could not update skill: {exc}")

    @Slot(str)
    def deleteSkill(self, name: str) -> None:
        try:
            if self.manager.skills.delete_skill(name):
                self.refresh()
                self.feedback.emit(f"Deleted user skill '{name}'.")
            else:
                self.feedback.emit(
                    "Only user-created skills in the user skills folder can be deleted."
                )
        except OSError as exc:
            self.feedback.emit(f"Could not delete skill: {exc}")

    @Slot(str)
    def saveInstruction(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            inst = self.manager.store.add_instruction(
                str(fields.get("title", "")),
                str(fields.get("content", "")),
                scope=str(fields.get("scope", "global")),
                priority=int(fields.get("priority", 5)),
            )
            self.refresh()
            self.feedback.emit(f"Saved instruction '{inst.title}'.")
        except (sqlite3.Error, ValueError, TypeError) as exc:
            self.feedback.emit(f"Could not save instruction: {exc}")

    @Slot(int, bool)
    def toggleInstruction(self, instruction_id: int, enabled: bool) -> None:
        try:
            self.manager.store.set_instruction_enabled(instruction_id, enabled)
            self.refresh()
        except sqlite3.Error:
            self.feedback.emit("Could not update instruction.")

    @Slot(int)
    def deleteInstruction(self, instruction_id: int) -> None:
        try:
            if self.manager.store.delete_instruction(instruction_id):
                self.refresh()
                self.feedback.emit("Instruction deleted.")
        except sqlite3.Error:
            self.feedback.emit("Could not delete instruction.")

    @Slot(str)
    def saveMemory(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            item = self.manager.store.remember(
                str(fields.get("content", "")),
                kind=str(fields.get("kind", "fact")),
                tags=str(fields.get("tags", "")),
                importance=int(fields.get("importance", 3)),
            )
            self.refresh()
            self.providers.emit_stage(
                {
                    "phase": "memory",
                    "label": "Long-Term Memory Saved",
                    "detail": item.content,
                    "icon": "memory",
                    "memoryEvent": True,
                    "memoryKind": "memory",
                    "memoryText": item.content,
                }
            )
            self.feedback.emit(f"Saved memory #{item.id}.")
        except (sqlite3.Error, ValueError, TypeError) as exc:
            self.feedback.emit(f"Could not save memory: {exc}")

    @Slot(int)
    def deleteMemory(self, memory_id: int) -> None:
        try:
            if self.manager.store.forget(memory_id):
                self.refresh()
                self.feedback.emit(f"Deleted memory #{memory_id}.")
        except sqlite3.Error:
            self.feedback.emit("Could not delete memory.")

    @Slot(str)
    def saveLesson(self, raw: str) -> None:
        try:
            fields = json.loads(raw)
            lesson = self.manager.store.record_lesson(
                str(fields.get("situation", "")),
                str(fields.get("improvement", "")),
                mistake=str(fields.get("mistake", "")),
                category=str(fields.get("category", "general")),
            )
            self.refresh()
            self.providers.emit_stage(
                {
                    "phase": "memory",
                    "label": "Self-Improvement Saved",
                    "detail": lesson.improvement,
                    "icon": "memory",
                    "memoryEvent": True,
                    "memoryKind": "lesson",
                    "memoryText": f"When: {lesson.situation} → {lesson.improvement}",
                }
            )
            self.feedback.emit(f"Saved self-improvement lesson #{lesson.id}.")
        except (sqlite3.Error, ValueError, TypeError) as exc:
            self.feedback.emit(f"Could not save lesson: {exc}")

    @Slot(int, bool)
    def toggleLesson(self, lesson_id: int, enabled: bool) -> None:
        try:
            self.manager.store.set_lesson_enabled(lesson_id, enabled)
            self.refresh()
        except sqlite3.Error:
            self.feedback.emit("Could not update lesson.")

    @Slot(int)
    def deleteLesson(self, lesson_id: int) -> None:
        try:
            if self.manager.store.delete_lesson(lesson_id):
                self.refresh()
                self.feedback.emit(f"Deleted lesson #{lesson_id}.")
        except sqlite3.Error:
            self.feedback.emit("Could not delete lesson.")

    @Slot()
    def reflectNow(self) -> None:
        profiles = self.providers.active_profiles()
        if not profiles:
            self.feedback.emit("Enable and select an active provider before reflecting.")
            return
        self.feedback.emit("Reflecting on recent conversation…")
        self.providers.emit_stage(
            {
                "phase": "reflect",
                "label": "Self-Reflection",
                "detail": "Analyzing recent conversation…",
                "icon": "memory",
            }
        )
        self.providers.launch(self._run_reflection())

    async def _run_reflection(self) -> None:
        try:
            counts = await self.manager.reflect_turn(
                self.providers.active_profiles(), self.providers.history
            )
            self.refresh()
            summary = (
                f"Reflection complete: +{counts['memories']} memories, "
                f"+{counts['instructions']} instructions, +{counts['lessons']} lessons."
            )
            if sum(counts.values()) > 0:
                self.providers.emit_stage(
                    {
                        "phase": "memory",
                        "label": "Self-Improvement Updated",
                        "detail": summary,
                        "icon": "memory",
                        "memoryEvent": True,
                        "memoryKind": "reflection",
                        "memoryText": summary,
                    }
                )
            self.feedback.emit(summary)
        except (
            ProviderError,
            CredentialUnavailable,
            httpx.HTTPError,
            OSError,
            sqlite3.Error,
            ValueError,
        ) as exc:
            self.feedback.emit(f"Reflection failed: {self.providers.safe_error(exc)}")
        finally:
            self.providers.emit_stage(
                {"phase": "idle", "label": "Standby", "detail": "Ready for command", "icon": "idle"}
            )
