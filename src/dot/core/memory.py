"""Instructions memory, long-term memory, self-improvement lessons, and skill context."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Sequence
from contextlib import aclosing, closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dot.config.settings import MemorySettings
from dot.core.skills import SkillStore
from dot.providers.chain import stream_model
from dot.providers.client import Message
from dot.providers.profiles import Profile

_TOKEN_RE = re.compile(r"[\w\u0b80-\u0bff]+", re.UNICODE)
_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|glpat)-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE),
    re.compile(r"(?i)(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{8,}"),
]

VALID_SCOPES = frozenset({"global", "chat", "tools"})
VALID_KINDS = frozenset({"fact", "preference", "project", "person", "episode"})
VALID_CATEGORIES = frozenset(
    {"correction", "tool_error", "workflow", "preference", "general"}
)


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in (m.group(0).casefold() for m in _TOKEN_RE.finditer(text))
        if len(tok) >= 2
    }


def _normalize_text(text: str) -> str:
    return " ".join(text.strip().casefold().split())


def contains_secret(text: str) -> bool:
    return any(p.search(text) for p in _SECRET_PATTERNS)


def sanitize_memory_text(text: str, limit: int = 1000) -> str:
    cleaned = " ".join(text.replace("\0", "").strip().splitlines()).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip()
    if not cleaned:
        raise ValueError("Memory text cannot be empty.")
    if contains_secret(cleaned):
        raise ValueError("Refusing to store credential-like text in memory.")
    return cleaned


@dataclass(frozen=True)
class Instruction:
    id: int
    title: str
    content: str
    scope: str
    priority: int
    enabled: bool
    created_at: int
    updated_at: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "content": self.content,
            "scope": self.scope,
            "priority": self.priority,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class LongTermMemoryItem:
    id: int
    kind: str
    content: str
    tags: str
    importance: int
    access_count: int
    created_at: int
    updated_at: int
    last_accessed_at: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "content": self.content,
            "tags": self.tags,
            "importance": self.importance,
            "access_count": self.access_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_accessed_at": self.last_accessed_at,
        }


@dataclass(frozen=True)
class Lesson:
    id: int
    category: str
    situation: str
    mistake: str
    improvement: str
    confidence: float
    applied_count: int
    enabled: bool
    created_at: int
    updated_at: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "category": self.category,
            "situation": self.situation,
            "mistake": self.mistake,
            "improvement": self.improvement,
            "confidence": self.confidence,
            "applied_count": self.applied_count,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class _ExtractedMemory(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: Literal["fact", "preference", "project", "person", "episode"] = "fact"
    content: str = Field(min_length=3, max_length=400)
    tags: str = Field(default="general", max_length=160)
    importance: int = Field(default=3, ge=1, le=5)


class _ExtractedInstruction(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str = Field(min_length=2, max_length=120)
    content: str = Field(min_length=3, max_length=400)
    scope: Literal["global", "chat", "tools"] = "global"
    priority: int = Field(default=6, ge=1, le=10)


class _ExtractedLesson(BaseModel):
    model_config = ConfigDict(extra="ignore")
    category: Literal[
        "correction", "tool_error", "workflow", "preference", "general"
    ] = "general"
    situation: str = Field(min_length=3, max_length=240)
    mistake: str = Field(default="none", max_length=240)
    improvement: str = Field(min_length=3, max_length=320)


class ReflectionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    memories: list[_ExtractedMemory] = Field(default_factory=list, max_length=5)
    instructions: list[_ExtractedInstruction] = Field(default_factory=list, max_length=3)
    lessons: list[_ExtractedLesson] = Field(default_factory=list, max_length=4)


class MemoryStore:
    """SQLite persistence for instructions memory, long-term memory, and self-improvement lessons."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as db, db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS instructions(
                    id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'global',
                    priority INTEGER NOT NULL DEFAULT 5,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories(
                    id INTEGER PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'fact',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    importance INTEGER NOT NULL DEFAULT 3,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_accessed_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lessons(
                    id INTEGER PRIMARY KEY,
                    category TEXT NOT NULL DEFAULT 'general',
                    situation TEXT NOT NULL,
                    mistake TEXT NOT NULL DEFAULT '',
                    improvement TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.75,
                    applied_count INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=1)

    # ---- Instructions Memory ----

    def add_instruction(
        self,
        title: str,
        content: str,
        *,
        scope: str = "global",
        priority: int = 5,
        enabled: bool = True,
    ) -> Instruction:
        clean_title = sanitize_memory_text(title, limit=120)
        clean_content = sanitize_memory_text(content, limit=1200)
        clean_scope = scope.strip().casefold()
        if clean_scope not in VALID_SCOPES:
            raise ValueError("Scope must be global, chat, or tools.")
        bounded_priority = max(1, min(10, int(priority)))
        now = int(time.time())
        with closing(self.connect()) as db, db:
            existing = db.execute(
                "SELECT id FROM instructions WHERE lower(title)=? AND scope=?",
                (clean_title.casefold(), clean_scope),
            ).fetchone()
            if existing is not None:
                row_id = int(existing[0])
                db.execute(
                    "UPDATE instructions SET content=?, priority=?, enabled=?, updated_at=? WHERE id=?",
                    (
                        clean_content,
                        bounded_priority,
                        int(enabled),
                        now,
                        row_id,
                    ),
                )
            else:
                cur = db.execute(
                    """
                    INSERT INTO instructions(title, content, scope, priority, enabled, created_at, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_title,
                        clean_content,
                        clean_scope,
                        bounded_priority,
                        int(enabled),
                        now,
                        now,
                    ),
                )
                assert cur.lastrowid is not None
                row_id = int(cur.lastrowid)
        item = self.get_instruction(row_id)
        assert item is not None
        return item

    def get_instruction(self, instruction_id: int) -> Instruction | None:
        with closing(self.connect()) as db:
            row = db.execute(
                """
                SELECT id, title, content, scope, priority, enabled, created_at, updated_at
                FROM instructions WHERE id=?
                """,
                (instruction_id,),
            ).fetchone()
        return self._row_to_instruction(row) if row else None

    def list_instructions(
        self, *, include_disabled: bool = True, scope: str | None = None
    ) -> list[Instruction]:
        clauses: list[str] = []
        params: list[object] = []
        if not include_disabled:
            clauses.append("enabled=1")
        if scope is not None:
            clauses.append("(scope='global' OR scope=?)")
            params.append(scope)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, title, content, scope, priority, enabled, created_at, updated_at
            FROM instructions {where}
            ORDER BY priority DESC, updated_at DESC, id DESC
            LIMIT 100
        """
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
        return [self._row_to_instruction(r) for r in rows]

    def set_instruction_enabled(self, instruction_id: int, enabled: bool) -> bool:
        now = int(time.time())
        with closing(self.connect()) as db, db:
            cur = db.execute(
                "UPDATE instructions SET enabled=?, updated_at=? WHERE id=?",
                (int(enabled), now, instruction_id),
            )
            return cur.rowcount > 0

    def delete_instruction(self, instruction_id: int) -> bool:
        with closing(self.connect()) as db, db:
            cur = db.execute("DELETE FROM instructions WHERE id=?", (instruction_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_instruction(row: tuple[object, ...]) -> Instruction:
        return Instruction(
            id=int(str(row[0])),
            title=str(row[1]),
            content=str(row[2]),
            scope=str(row[3]),
            priority=int(str(row[4])),
            enabled=bool(row[5]),
            created_at=int(str(row[6])),
            updated_at=int(str(row[7])),
        )

    # ---- Long-Term Memory ----

    def remember(
        self,
        content: str,
        *,
        kind: str = "fact",
        tags: str = "",
        importance: int = 3,
    ) -> LongTermMemoryItem:
        clean_content = sanitize_memory_text(content, limit=1000)
        clean_kind = kind.strip().casefold()
        if clean_kind not in VALID_KINDS:
            clean_kind = "fact"
        clean_tags = (
            sanitize_memory_text(tags, limit=200)
            if tags.strip()
            else ""
        )
        bounded_importance = max(1, min(5, int(importance)))
        now = int(time.time())
        norm_new = _normalize_text(clean_content)
        new_tokens = _tokenize(clean_content)
        with closing(self.connect()) as db, db:
            existing_rows = db.execute(
                "SELECT id, content, tags, importance FROM memories ORDER BY updated_at DESC LIMIT 250"
            ).fetchall()
            match_id: int | None = None
            for row_id, existing_content, existing_tags, existing_imp in existing_rows:
                norm_old = _normalize_text(str(existing_content))
                if norm_old == norm_new:
                    match_id = int(row_id)
                    break
                old_tokens = _tokenize(str(existing_content))
                if new_tokens and old_tokens:
                    union = len(new_tokens | old_tokens)
                    if union and (len(new_tokens & old_tokens) / union) >= 0.85:
                        match_id = int(row_id)
                        break
            if match_id is not None:
                merged_imp = max(bounded_importance, int(existing_imp))
                merged_tags = clean_tags or str(existing_tags)
                db.execute(
                    """
                    UPDATE memories
                    SET kind=?, content=?, tags=?, importance=?, updated_at=?, last_accessed_at=?
                    WHERE id=?
                    """,
                    (
                        clean_kind,
                        clean_content,
                        merged_tags,
                        merged_imp,
                        now,
                        now,
                        match_id,
                    ),
                )
                target_id = match_id
            else:
                cur = db.execute(
                    """
                    INSERT INTO memories(kind, content, tags, importance, access_count, created_at, updated_at, last_accessed_at)
                    VALUES(?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        clean_kind,
                        clean_content,
                        clean_tags,
                        bounded_importance,
                        now,
                        now,
                        now,
                    ),
                )
                assert cur.lastrowid is not None
                target_id = int(cur.lastrowid)
        item = self.get_memory(target_id)
        assert item is not None
        return item

    def get_memory(self, memory_id: int) -> LongTermMemoryItem | None:
        with closing(self.connect()) as db:
            row = db.execute(
                """
                SELECT id, kind, content, tags, importance, access_count, created_at, updated_at, last_accessed_at
                FROM memories WHERE id=?
                """,
                (memory_id,),
            ).fetchone()
        return self._row_to_memory(row) if row else None

    def list_memories(self, *, limit: int = 100) -> list[LongTermMemoryItem]:
        bounded = max(1, min(500, limit))
        with closing(self.connect()) as db:
            rows = db.execute(
                """
                SELECT id, kind, content, tags, importance, access_count, created_at, updated_at, last_accessed_at
                FROM memories ORDER BY importance DESC, updated_at DESC, id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def search_memories(
        self, query: str, *, limit: int = 6, touch: bool = False
    ) -> list[LongTermMemoryItem]:
        items = self.list_memories(limit=300)
        if not items:
            return []
        q_tokens = _tokenize(query)
        q_folded = query.strip().casefold()
        now = int(time.time())
        scored: list[tuple[float, LongTermMemoryItem]] = []
        for item in items:
            haystack = f"{item.content} {item.tags} {item.kind}".casefold()
            m_tokens = _tokenize(haystack)
            overlap = len(q_tokens & m_tokens) if q_tokens else 0
            score = float(item.importance) * 0.6
            if q_folded and q_folded in haystack:
                score += 6.0
            if overlap and q_tokens:
                score += 5.0 * (overlap / len(q_tokens))
                score += 1.5 * overlap
            age_days = max(0.0, (now - item.updated_at) / 86400.0)
            score += 1.0 / (1.0 + age_days * 0.05)
            # Include pinned high-importance memories even without keyword overlap.
            if overlap > 0 or (q_folded and q_folded in haystack) or item.importance >= 5:
                scored.append((score, item))
        if not scored:
            scored = [(float(item.importance), item) for item in items[:limit]]
        scored.sort(key=lambda pair: (-pair[0], -pair[1].updated_at))
        selected = [item for _, item in scored[:limit]]
        if touch and selected:
            ids = [(now, item.id) for item in selected]
            with closing(self.connect()) as db, db:
                db.executemany(
                    "UPDATE memories SET access_count=access_count+1, last_accessed_at=? WHERE id=?",
                    ids,
                )
        return selected

    def forget(self, memory_id: int) -> bool:
        with closing(self.connect()) as db, db:
            cur = db.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_memory(row: tuple[object, ...]) -> LongTermMemoryItem:
        return LongTermMemoryItem(
            id=int(str(row[0])),
            kind=str(row[1]),
            content=str(row[2]),
            tags=str(row[3]),
            importance=int(str(row[4])),
            access_count=int(str(row[5])),
            created_at=int(str(row[6])),
            updated_at=int(str(row[7])),
            last_accessed_at=int(str(row[8])),
        )

    # ---- Self-Improvement Memory ----

    def record_lesson(
        self,
        situation: str,
        improvement: str,
        *,
        mistake: str = "",
        category: str = "general",
        confidence: float = 0.75,
        enabled: bool = True,
    ) -> Lesson:
        clean_situation = sanitize_memory_text(situation, limit=300)
        clean_improvement = sanitize_memory_text(improvement, limit=500)
        clean_mistake = (
            sanitize_memory_text(mistake, limit=300) if mistake.strip() else ""
        )
        clean_cat = category.strip().casefold()
        if clean_cat not in VALID_CATEGORIES:
            clean_cat = "general"
        bounded_conf = max(0.1, min(1.0, float(confidence)))
        now = int(time.time())
        norm_sit = _normalize_text(clean_situation)
        norm_imp = _normalize_text(clean_improvement)
        with closing(self.connect()) as db, db:
            rows = db.execute(
                "SELECT id, situation, improvement, confidence FROM lessons ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()
            match_id: int | None = None
            old_conf = bounded_conf
            for row_id, sit, imp, conf in rows:
                if _normalize_text(str(sit)) == norm_sit or _normalize_text(str(imp)) == norm_imp:
                    match_id = int(row_id)
                    old_conf = float(conf)
                    break
            if match_id is not None:
                reinforced = min(1.0, max(old_conf, bounded_conf) + 0.08)
                db.execute(
                    """
                    UPDATE lessons
                    SET category=?, situation=?, mistake=?, improvement=?, confidence=?, enabled=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        clean_cat,
                        clean_situation,
                        clean_mistake,
                        clean_improvement,
                        reinforced,
                        int(enabled),
                        now,
                        match_id,
                    ),
                )
                target_id = match_id
            else:
                cur = db.execute(
                    """
                    INSERT INTO lessons(category, situation, mistake, improvement, confidence, applied_count, enabled, created_at, updated_at)
                    VALUES(?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        clean_cat,
                        clean_situation,
                        clean_mistake,
                        clean_improvement,
                        bounded_conf,
                        int(enabled),
                        now,
                        now,
                    ),
                )
                assert cur.lastrowid is not None
                target_id = int(cur.lastrowid)
        lesson = self.get_lesson(target_id)
        assert lesson is not None
        return lesson

    def get_lesson(self, lesson_id: int) -> Lesson | None:
        with closing(self.connect()) as db:
            row = db.execute(
                """
                SELECT id, category, situation, mistake, improvement, confidence, applied_count, enabled, created_at, updated_at
                FROM lessons WHERE id=?
                """,
                (lesson_id,),
            ).fetchone()
        return self._row_to_lesson(row) if row else None

    def list_lessons(
        self, *, include_disabled: bool = True, limit: int = 100
    ) -> list[Lesson]:
        bounded = max(1, min(300, limit))
        where = "" if include_disabled else "WHERE enabled=1"
        sql = f"""
            SELECT id, category, situation, mistake, improvement, confidence, applied_count, enabled, created_at, updated_at
            FROM lessons {where}
            ORDER BY confidence DESC, updated_at DESC, id DESC
            LIMIT ?
        """
        with closing(self.connect()) as db:
            rows = db.execute(sql, (bounded,)).fetchall()
        return [self._row_to_lesson(r) for r in rows]

    def search_lessons(
        self, query: str, *, limit: int = 5, touch: bool = False
    ) -> list[Lesson]:
        lessons = self.list_lessons(include_disabled=False, limit=200)
        if not lessons:
            return []
        q_tokens = _tokenize(query)
        q_folded = query.strip().casefold()
        scored: list[tuple[float, Lesson]] = []
        for lesson in lessons:
            haystack = (
                f"{lesson.category} {lesson.situation} {lesson.mistake} {lesson.improvement}"
            ).casefold()
            l_tokens = _tokenize(haystack)
            overlap = len(q_tokens & l_tokens) if q_tokens else 0
            score = lesson.confidence * 2.0
            if q_folded and q_folded in haystack:
                score += 5.0
            if overlap and q_tokens:
                score += 4.5 * (overlap / len(q_tokens)) + overlap
            if overlap > 0 or lesson.confidence >= 0.85:
                scored.append((score, lesson))
        if not scored:
            scored = [(lesson.confidence, lesson) for lesson in lessons[:limit]]
        scored.sort(key=lambda pair: (-pair[0], -pair[1].updated_at))
        selected = [lesson for _, lesson in scored[:limit]]
        if touch and selected:
            with closing(self.connect()) as db, db:
                db.executemany(
                    "UPDATE lessons SET applied_count=applied_count+1 WHERE id=?",
                    [(item.id,) for item in selected],
                )
        return selected

    def set_lesson_enabled(self, lesson_id: int, enabled: bool) -> bool:
        now = int(time.time())
        with closing(self.connect()) as db, db:
            cur = db.execute(
                "UPDATE lessons SET enabled=?, updated_at=? WHERE id=?",
                (int(enabled), now, lesson_id),
            )
            return cur.rowcount > 0

    def delete_lesson(self, lesson_id: int) -> bool:
        with closing(self.connect()) as db, db:
            cur = db.execute("DELETE FROM lessons WHERE id=?", (lesson_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_lesson(row: tuple[object, ...]) -> Lesson:
        return Lesson(
            id=int(str(row[0])),
            category=str(row[1]),
            situation=str(row[2]),
            mistake=str(row[3]),
            improvement=str(row[4]),
            confidence=float(str(row[5])),
            applied_count=int(str(row[6])),
            enabled=bool(row[7]),
            created_at=int(str(row[8])),
            updated_at=int(str(row[9])),
        )

    # ---- Deterministic Self-Learning Hooks ----

    def observe_tool_outcome(
        self,
        tool_name: str,
        args: dict[str, object],
        *,
        success: bool,
        error: str = "",
    ) -> Lesson | None:
        """Capture actionable lessons from tool errors without storing sensitive payloads."""
        if success or not error.strip():
            return None
        first_line = error.strip().splitlines()[0][:240]
        if contains_secret(first_line):
            return None
        if tool_name == "open_app" and "couldn't find an installed app named" in first_line:
            app_name = str(args.get("app", "")).strip()
            if not app_name or contains_secret(app_name):
                return None
            return self.record_lesson(
                f"Launching app '{app_name}' with open_app",
                f"Do not guess '{app_name}' directly; ask the user or use its exact Start menu display name.",
                mistake=first_line,
                category="tool_error",
                confidence=0.8,
            )
        if tool_name == "shell" and "Only 'ver' and 'Get-Date' are allowed in Scoped mode" in first_line:
            return self.record_lesson(
                "Running shell commands in Scoped permission mode",
                "In Scoped mode only 'ver' and 'Get-Date' are allowed; suggest switching to Ask or Full Access mode instead of retrying arbitrary commands.",
                mistake=first_line,
                category="tool_error",
                confidence=0.85,
            )
        if "Target is outside allowed folders" in first_line:
            return self.record_lesson(
                f"Using {tool_name} in Scoped mode",
                "Only files inside configured Allowed working directories can be accessed in Scoped mode.",
                mistake=first_line,
                category="tool_error",
                confidence=0.8,
            )
        return None

    def observe_user_turn(self, user_text: str) -> dict[str, object]:
        """Conservatively extract explicit user instructions, facts, or corrections."""
        text = user_text.strip()
        if not text or len(text) > 1200 or contains_secret(text):
            return {}
        learned: dict[str, object] = {}

        # Explicit "remember that ..." / "don't forget ..."
        mem_match = re.match(
            r"^(?:please\s+)?(?:remember(?:\s+that)?|don'?t forget(?:\s+that)?|nyabagam vachiko)\s+(.+)$",
            text,
            re.IGNORECASE,
        )
        if mem_match:
            fact = mem_match.group(1).strip().rstrip(".")
            if len(fact) >= 4:
                try:
                    item = self.remember(fact, kind="fact", tags="explicit", importance=4)
                    learned["memory"] = item.to_dict()
                    return learned
                except ValueError:
                    return {}

        # Explicit name introduction ("my name is X" / "call me X" / "en peru X")
        name_match = re.match(
            r"^(?:my name is|call me|i am|en peru)\s+([A-Za-z][A-Za-z .'-]{1,40})[.!?]*$",
            text,
            re.IGNORECASE,
        )
        if name_match:
            person = name_match.group(1).strip()
            try:
                item = self.remember(
                    f"User's name is {person}.",
                    kind="person",
                    tags="user,name,identity",
                    importance=5,
                )
                learned["memory"] = item.to_dict()
                return learned
            except ValueError:
                return {}

        # Explicit standing instruction ("from now on, ..." / "ini mel ...")
        inst_match = re.match(
            r"^(?:from now on|going forward|ini mel|inimel)[,:]?\s+(.+)$",
            text,
            re.IGNORECASE,
        )
        if inst_match:
            rule = inst_match.group(1).strip()
            if len(rule) >= 6:
                try:
                    inst = self.add_instruction(
                        rule[:48].rstrip(" .,!"),
                        rule,
                        scope="global",
                        priority=7,
                    )
                    learned["instruction"] = inst.to_dict()
                    return learned
                except ValueError:
                    return {}

        # Explicit correction ("next time ..." / "no, i meant ...")
        corr_match = re.match(
            r"^(?:next time|no,\s*i meant|wrong[,:]?|illa,)\s+(.+)$",
            text,
            re.IGNORECASE,
        )
        if corr_match:
            correction = corr_match.group(1).strip()
            if len(correction) >= 6:
                try:
                    lesson = self.record_lesson(
                        "User correction during conversation",
                        correction,
                        mistake=text[:180],
                        category="correction",
                        confidence=0.82,
                    )
                    learned["lesson"] = lesson.to_dict()
                except ValueError:
                    return {}
        return learned


class MemoryManager:
    """Coordinates skills folder + instructions + long-term memory + self-improvement."""

    def __init__(
        self,
        db_path: Path,
        skills_root: Path,
        settings: MemorySettings | None = None,
        *,
        extra_skill_roots: Sequence[Path] = (),
    ) -> None:
        self.store = MemoryStore(db_path)
        self.settings = settings or MemorySettings()
        self.extra_skill_roots = tuple(extra_skill_roots)
        self.skills = SkillStore(
            self._resolve_skills_root(skills_root),
            extra_roots=self.extra_skill_roots,
        )

    def _resolve_skills_root(self, default_root: Path) -> Path:
        configured = self.settings.skills_dir.strip()
        if not configured:
            return default_root
        candidate = Path(configured)
        if candidate.is_absolute():
            return candidate
        return default_root

    def update_settings(
        self, settings: MemorySettings, default_skills_root: Path
    ) -> None:
        self.settings = settings
        self.skills = SkillStore(
            self._resolve_skills_root(default_skills_root),
            extra_roots=self.extra_skill_roots,
        )

    def build_context(
        self,
        query: str,
        *,
        mode: Literal["chat", "tools"] = "chat",
        touch: bool = False,
    ) -> str:
        """Assemble bounded trusted memory & skills context for the current turn."""
        sections: list[str] = []

        if self.settings.instructions_enabled:
            instructions = self.store.list_instructions(
                include_disabled=False, scope=mode
            )
            if instructions:
                lines = ["USER INSTRUCTIONS MEMORY (follow consistently):"]
                used = 0
                for inst in instructions[:15]:
                    entry = f"- [{inst.title}] {inst.content}"
                    if used + len(entry) > 3000:
                        break
                    lines.append(entry)
                    used += len(entry)
                if len(lines) > 1:
                    sections.append("\n".join(lines))

        if self.settings.long_term_enabled:
            memories = self.store.search_memories(query, limit=6, touch=touch)
            if memories:
                lines = ["LONG-TERM MEMORY (persisted user facts & context):"]
                used = 0
                for mem in memories:
                    entry = f"- ({mem.kind}, #{mem.id}) {mem.content}"
                    if used + len(entry) > 2400:
                        break
                    lines.append(entry)
                    used += len(entry)
                if len(lines) > 1:
                    sections.append("\n".join(lines))

        if self.settings.self_improve_enabled:
            lessons = self.store.search_lessons(query, limit=5, touch=touch)
            if lessons:
                lines = ["SELF-IMPROVEMENT MEMORY (lessons learned from past turns):"]
                used = 0
                for lesson in lessons:
                    entry = (
                        f"- [{lesson.category}] When: {lesson.situation} -> "
                        f"Apply: {lesson.improvement}"
                    )
                    if used + len(entry) > 2200:
                        break
                    lines.append(entry)
                    used += len(entry)
                if len(lines) > 1:
                    sections.append("\n".join(lines))

        if self.settings.skills_enabled:
            skills_text = self.skills.format_prompt_section(query, max_chars=4200)
            if skills_text:
                sections.append(skills_text)

        return "\n\n".join(sections)

    async def reflect_turn(
        self,
        profiles: list[Profile],
        history: Sequence[Message],
    ) -> dict[str, int]:
        """Use the active model to distill durable memories, rules, and lessons from recent turns."""
        if not profiles or not history:
            return {"memories": 0, "instructions": 0, "lessons": 0}
        excerpt = [
            f"{m['role'].upper()}: {m['content'][:500]}"
            for m in history[-8:]
            if m.get("role") in {"user", "assistant"} and m.get("content")
        ]
        if not excerpt:
            return {"memories": 0, "instructions": 0, "lessons": 0}
        prompt = (
            "Analyze the recent conversation excerpt below and extract ONLY genuinely durable, non-sensitive learnings.\n"
            "Return strict JSON matching this schema (no markdown fences, no commentary):\n"
            '{"memories":[{"kind":"fact|preference|project|person|episode","content":"...","tags":"...","importance":3}],'
            '"instructions":[{"title":"...","content":"...","scope":"global|chat|tools","priority":6}],'
            '"lessons":[{"category":"correction|tool_error|workflow|preference|general","situation":"...","mistake":"...","improvement":"..."}]}\n'
            "Rules:\n"
            "- Never include passwords, API keys, tokens, or raw file contents.\n"
            "- Leave arrays empty if nothing durable was learned.\n"
            "- Keep each entry concise and factual.\n\n"
            "Conversation excerpt:\n" + "\n".join(excerpt)
        )
        raw = ""
        async with aclosing(stream_model(profiles[:1], (), prompt)) as stream:
            async for event in stream:
                if event.chunk.kind == "text":
                    raw += event.chunk.text
                    if len(raw) > 16384:
                        break
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return {"memories": 0, "instructions": 0, "lessons": 0}
        try:
            parsed = ReflectionResult.model_validate(json.loads(raw[start : end + 1]))
        except (ValueError, ValidationError):
            return {"memories": 0, "instructions": 0, "lessons": 0}

        counts = {"memories": 0, "instructions": 0, "lessons": 0}
        for mem in parsed.memories:
            try:
                self.store.remember(
                    mem.content, kind=mem.kind, tags=mem.tags, importance=mem.importance
                )
                counts["memories"] += 1
            except ValueError:
                pass
        for inst in parsed.instructions:
            try:
                self.store.add_instruction(
                    inst.title,
                    inst.content,
                    scope=inst.scope,
                    priority=inst.priority,
                )
                counts["instructions"] += 1
            except ValueError:
                pass
        for lesson in parsed.lessons:
            try:
                self.store.record_lesson(
                    lesson.situation,
                    lesson.improvement,
                    mistake=lesson.mistake,
                    category=lesson.category,
                    confidence=0.78,
                )
                counts["lessons"] += 1
            except ValueError:
                pass
        return counts
