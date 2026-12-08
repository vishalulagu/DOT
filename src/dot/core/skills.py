"""File-based Skills folder loader, matcher, and manager for DOT."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TOKEN_RE = re.compile(r"[\w\u0b80-\u0bff]+", re.UNICODE)


def normalize_slug(raw: str) -> str:
    """Normalize a skill name into a safe directory/file slug."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().casefold()).strip("-_")
    if not slug or not _SLUG_RE.fullmatch(slug):
        raise ValueError(
            "Skill name must contain letters or digits (max 64 characters)."
        )
    return slug


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in (m.group(0).casefold() for m in _TOKEN_RE.finditer(text))
        if len(tok) >= 2
    }


def _parse_bool(raw: str, default: bool = True) -> bool:
    val = raw.strip().strip("\"'").casefold()
    if val in {"true", "yes", "1", "on"}:
        return True
    if val in {"false", "no", "0", "off"}:
        return False
    return default


def _parse_frontmatter(raw: str) -> tuple[dict[str, str | list[str]], str]:
    """Parse optional YAML-like frontmatter from a Markdown skill file."""
    text = raw.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text.strip()
    end = text.find("\n---\n", 4)
    if end == -1:
        if text.rstrip().endswith("\n---"):
            end = len(text.rstrip()) - 4
        else:
            return {}, text.strip()
    header = text[4:end]
    body = text[end + 5 :].strip() if end + 5 <= len(text) else ""
    meta: dict[str, str | list[str]] = {}
    current_list_key: str | None = None
    for line in header.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            existing = meta.get(current_list_key)
            if isinstance(existing, list):
                existing.append(stripped[2:].strip().strip("\"'"))
            continue
        current_list_key = None
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        k = key.strip().casefold()
        v = value.strip()
        if not v:
            meta[k] = []
            current_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            items = [
                item.strip().strip("\"'")
                for item in v[1:-1].split(",")
                if item.strip().strip("\"'")
            ]
            meta[k] = items
        else:
            meta[k] = v.strip("\"'")
    return meta, body


def _dump_frontmatter(
    name: str, description: str, triggers: Sequence[str], enabled: bool, body: str
) -> str:
    clean_triggers = ", ".join(t.strip() for t in triggers if t.strip())
    lines = [
        "---",
        f"name: {name}",
        f"description: {description.strip()}",
    ]
    if clean_triggers:
        lines.append(f"triggers: {clean_triggers}")
    lines.append(f"enabled: {'true' if enabled else 'false'}")
    lines.append("---")
    lines.append("")
    lines.append(body.strip())
    lines.append("")
    return "\n".join(lines)


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    triggers: tuple[str, ...]
    body: str
    path: Path
    enabled: bool = True
    source: str = "user"

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "triggers": list(self.triggers),
            "body": self.body,
            "path": str(self.path),
            "enabled": self.enabled,
            "source": self.source,
        }


class SkillStore:
    """Manages Markdown skills stored in DOT's user and optional workspace skills folders."""

    def __init__(
        self, root: Path, extra_roots: Sequence[Path] = ()
    ) -> None:
        self.root = root
        self.extra_roots = tuple(extra_roots)
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def _state_file(self) -> Path:
        return self.root / ".skill_states.json"

    def _load_states(self) -> dict[str, bool]:
        if not self._state_file.is_file():
            return {}
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            str(k): bool(v)
            for k, v in data.items()
            if isinstance(k, str) and isinstance(v, bool)
        }

    def _save_states(self, states: dict[str, bool]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._atomic_write(
            self._state_file, json.dumps(states, indent=2, sort_keys=True)
        )

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=path.parent, delete=False, suffix=".tmp"
        ) as handle:
            tmp = Path(handle.name)
        try:
            with tmp.open("wb") as out:
                out.write(text.encode("utf-8"))
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def _load_file(
        self, path: Path, default_name: str, source: str, states: dict[str, bool]
    ) -> Skill | None:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except OSError:
            return None
        if len(raw) > 65536:
            raw = raw[:65536]
        meta, body = _parse_frontmatter(raw)
        if not body and not meta:
            return None
        raw_name = meta.get("name", default_name)
        name = raw_name if isinstance(raw_name, str) and raw_name.strip() else default_name
        try:
            slug = normalize_slug(name)
        except ValueError:
            slug = normalize_slug(default_name)
        raw_desc = meta.get("description", "")
        if isinstance(raw_desc, str) and raw_desc.strip():
            description = raw_desc.strip()
        else:
            first_line = next(
                (ln.strip().lstrip("#").strip() for ln in body.splitlines() if ln.strip()),
                slug,
            )
            description = first_line[:220]
        raw_triggers = meta.get("triggers", ())
        if isinstance(raw_triggers, list):
            triggers = tuple(t.strip() for t in raw_triggers if t.strip())
        elif isinstance(raw_triggers, str):
            triggers = tuple(t.strip() for t in raw_triggers.split(",") if t.strip())
        else:
            triggers = ()
        raw_enabled = meta.get("enabled", "true")
        enabled = (
            _parse_bool(raw_enabled, True)
            if isinstance(raw_enabled, str)
            else True
        )
        if source != "user" and slug in states:
            enabled = states[slug]
        return Skill(
            name=slug,
            description=description,
            triggers=triggers,
            body=body,
            path=path,
            enabled=enabled,
            source=source,
        )

    def _scan_dir(
        self, directory: Path, source: str, states: dict[str, bool]
    ) -> list[Skill]:
        if not directory.is_dir():
            return []
        found: list[Skill] = []
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            return []
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                skill_file = entry / "SKILL.md"
                if skill_file.is_file():
                    skill = self._load_file(skill_file, entry.name, source, states)
                    if skill is not None:
                        found.append(skill)
            elif (
                entry.is_file()
                and entry.suffix.casefold() == ".md"
                and entry.name.casefold() != "readme.md"
            ):
                skill = self._load_file(entry, entry.stem, source, states)
                if skill is not None:
                    found.append(skill)
        return found

    def list_skills(self, *, include_disabled: bool = False) -> list[Skill]:
        """Return skills from user folder first, then extra workspace folders."""
        states = self._load_states()
        by_name: dict[str, Skill] = {}
        for extra in self.extra_roots:
            if extra.resolve() == self.root.resolve():
                continue
            for skill in self._scan_dir(extra, "workspace", states):
                by_name.setdefault(skill.name, skill)
        for skill in self._scan_dir(self.root, "user", states):
            by_name[skill.name] = skill
        skills = sorted(by_name.values(), key=lambda s: s.name)
        if include_disabled:
            return skills
        return [s for s in skills if s.enabled]

    def get_skill(self, name: str) -> Skill | None:
        try:
            slug = normalize_slug(name)
        except ValueError:
            return None
        return next(
            (s for s in self.list_skills(include_disabled=True) if s.name == slug),
            None,
        )

    def save_skill(
        self,
        name: str,
        description: str,
        body: str,
        triggers: Sequence[str] = (),
        *,
        enabled: bool = True,
    ) -> Skill:
        slug = normalize_slug(name)
        clean_desc = description.strip() or slug
        clean_body = body.strip()
        if not clean_body:
            raise ValueError("Skill instructions cannot be empty.")
        target_dir = (self.root / slug).resolve()
        root_resolved = self.root.resolve()
        if not target_dir.is_relative_to(root_resolved) or target_dir == root_resolved:
            raise ValueError("Invalid skill path.")
        target_file = target_dir / "SKILL.md"
        content = _dump_frontmatter(slug, clean_desc, triggers, enabled, clean_body)
        self._atomic_write(target_file, content)
        saved = self.get_skill(slug)
        assert saved is not None
        return saved

    def set_enabled(self, name: str, enabled: bool) -> Skill:
        skill = self.get_skill(name)
        if skill is None:
            raise FileNotFoundError(f"Skill '{name}' not found.")
        if skill.source == "user":
            content = _dump_frontmatter(
                skill.name, skill.description, skill.triggers, enabled, skill.body
            )
            self._atomic_write(skill.path, content)
        else:
            states = self._load_states()
            states[skill.name] = enabled
            self._save_states(states)
        updated = self.get_skill(skill.name)
        assert updated is not None
        return updated

    def delete_skill(self, name: str) -> bool:
        skill = self.get_skill(name)
        if skill is None or skill.source != "user":
            return False
        root_resolved = self.root.resolve()
        target = skill.path.resolve()
        if not target.is_relative_to(root_resolved):
            return False
        target.unlink(missing_ok=True)
        parent = target.parent
        if parent != root_resolved and parent.is_dir():
            try:
                next(parent.iterdir())
            except StopIteration:
                parent.rmdir()
        return True

    def match_skills(self, query: str, *, limit: int = 3) -> list[Skill]:
        """Find skills explicitly invoked or relevant to the user's request."""
        enabled_skills = self.list_skills(include_disabled=False)
        if not enabled_skills or not query.strip():
            return []
        folded = query.casefold()
        q_tokens = _tokenize(query)
        explicit_match = re.match(r"^\s*/skill\s+([a-z0-9_-]+)\b", folded)
        explicit_name = explicit_match.group(1) if explicit_match else ""
        scored: list[tuple[float, Skill]] = []
        for skill in enabled_skills:
            score = 0.0
            if explicit_name and skill.name == explicit_name:
                score += 100.0
            if skill.name in folded or skill.name.replace("-", " ") in folded:
                score += 12.0
            for trigger in skill.triggers:
                t = trigger.strip().casefold()
                if not t:
                    continue
                if t in folded:
                    score += 8.0
                else:
                    t_tokens = _tokenize(t)
                    overlap = len(q_tokens & t_tokens)
                    if overlap:
                        score += 3.0 * (overlap / max(1, len(t_tokens)))
            desc_tokens = _tokenize(skill.description)
            if q_tokens and desc_tokens:
                overlap = len(q_tokens & desc_tokens)
                if overlap >= 2:
                    score += 1.5 * overlap
            if score >= 3.0:
                scored.append((score, skill))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [skill for _, skill in scored[:limit]]

    def format_prompt_section(self, query: str, *, max_chars: int = 4500) -> str:
        """Render a compact catalog of enabled skills plus full matched skill bodies."""
        enabled = self.list_skills(include_disabled=False)
        if not enabled:
            return ""
        matched = self.match_skills(query, limit=3)
        matched_names = {s.name for s in matched}
        lines = ["AVAILABLE SKILLS (user/workspace skill folder):"]
        for skill in enabled[:20]:
            trig = f" [triggers: {', '.join(skill.triggers)}]" if skill.triggers else ""
            marker = " (ACTIVE)" if skill.name in matched_names else ""
            lines.append(f"- `{skill.name}`{marker}: {skill.description}{trig}")
        if matched:
            lines.append("\nACTIVE SKILL INSTRUCTIONS:")
            for skill in matched:
                block = f"### Skill: {skill.name}\n{skill.body.strip()}"
                if sum(len(x) for x in lines) + len(block) + 4 > max_chars:
                    remaining = max_chars - sum(len(x) for x in lines) - 32
                    if remaining > 120:
                        lines.append(block[:remaining] + "\n…")
                    break
                lines.append(block)
        return "\n".join(lines)[:max_chars]
