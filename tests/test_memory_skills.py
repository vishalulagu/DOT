import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from dot.config.settings import MemorySettings, Settings, load, save
from dot.core.memory import MemoryManager, MemoryStore
from dot.core.skills import SkillStore
from dot.providers import runtime
from dot.providers.client import Chunk, HTTPProvider
from dot.providers.profiles import defaults
from dot.security.permissions import Blocked, Permissions
from dot.ui.desktop_bridge import DesktopBridge
from dot.ui.main_window import MainWindow
from dot.ui.memory_bridge import MemoryBridge
from dot.ui.provider_bridge import ProviderBridge


def test_skill_store_crud_matching_and_safety(tmp_path: Path) -> None:
    user_skills = tmp_path / "user_skills"
    extra_skills = tmp_path / "workspace_skills"
    extra_dir = extra_skills / "briefing"
    extra_dir.mkdir(parents=True)
    (extra_dir / "SKILL.md").write_text(
        "---\nname: briefing\ndescription: Daily status summary\ntriggers: daily status, morning check\n---\nCheck system_info first.\n",
        encoding="utf-8",
    )

    store = SkillStore(user_skills, extra_roots=(extra_skills,))
    saved = store.save_skill(
        "Code Review",
        "Review diffs carefully for bugs.",
        "1. Check edge cases.\n2. Verify tests.",
        triggers=["review diff", "bug check"],
    )
    assert saved.name == "code-review"
    assert (user_skills / "code-review" / "SKILL.md").is_file()

    all_skills = store.list_skills()
    assert [s.name for s in all_skills] == ["briefing", "code-review"]

    matched = store.match_skills("/skill code-review check this")
    assert matched and matched[0].name == "code-review"

    matched_trigger = store.match_skills("Can you do a daily status for me?")
    assert matched_trigger and matched_trigger[0].name == "briefing"

    section = store.format_prompt_section("please review diff")
    assert "AVAILABLE SKILLS" in section
    assert "### Skill: code-review" in section
    assert "1. Check edge cases." in section

    store.set_enabled("briefing", False)
    assert [s.name for s in store.list_skills()] == ["code-review"]
    assert store.delete_skill("briefing") is False
    assert store.delete_skill("code-review") is True
    assert store.get_skill("code-review") is None

    with pytest.raises(ValueError):
        store.save_skill("...", "bad", "body")


def test_memory_store_instructions_ltm_lessons_and_secrets(tmp_path: Path) -> None:
    db = tmp_path / "desktop.sqlite3"
    store = MemoryStore(db)

    # Instructions memory + scope filtering
    g_inst = store.add_instruction("Language", "Reply in Tanglish.", scope="global", priority=9)
    c_inst = store.add_instruction("Chat tone", "Keep chat playful.", scope="chat", priority=5)
    t_inst = store.add_instruction("Tool safety", "Summarize paths clearly.", scope="tools", priority=8)
    assert [i.title for i in store.list_instructions(include_disabled=False, scope="chat")] == [
        "Language",
        "Chat tone",
    ]
    assert [i.title for i in store.list_instructions(include_disabled=False, scope="tools")] == [
        "Language",
        "Tool safety",
    ]
    store.set_instruction_enabled(c_inst.id, False)
    assert len(store.list_instructions(include_disabled=False)) == 2
    assert store.delete_instruction(g_inst.id) is True
    assert store.delete_instruction(t_inst.id) is True

    # Long-term memory + deduplication + search
    m1 = store.remember(
        "User works on the DOT desktop assistant in Python.",
        kind="project",
        tags="dot,python",
        importance=5,
    )
    m2 = store.remember(
        "User works on the DOT desktop assistant in Python",
        kind="project",
        tags="dot,python",
        importance=4,
    )
    assert m1.id == m2.id
    assert m2.importance == 5
    hits = store.search_memories("python desktop assistant", touch=True)
    assert hits and hits[0].id == m1.id
    refreshed = store.get_memory(m1.id)
    assert refreshed is not None and refreshed.access_count == 1
    assert store.forget(m1.id) is True

    # Self-improvement lessons + confidence reinforcement
    l1 = store.record_lesson(
        "Opening Google Chrome",
        "Use 'Google Chrome' instead of 'chrome'.",
        mistake="open_app failed for chrome",
        category="tool_error",
        confidence=0.75,
    )
    l2 = store.record_lesson(
        "Opening Google Chrome",
        "Use 'Google Chrome' instead of 'chrome'.",
        category="tool_error",
        confidence=0.75,
    )
    assert l1.id == l2.id
    assert l2.confidence > 0.75
    lessons = store.search_lessons("open chrome", touch=True)
    assert lessons and lessons[0].applied_count == 0
    store.set_lesson_enabled(l1.id, False)
    assert store.list_lessons(include_disabled=False) == []
    assert store.delete_lesson(l1.id) is True

    # Secret protection
    for secret_text in (
        "api_key=sk-1234567890abcdef1234567890",
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
    ):
        with pytest.raises(ValueError):
            store.remember(secret_text)
        with pytest.raises(ValueError):
            store.add_instruction("secret", secret_text)
        with pytest.raises(ValueError):
            store.record_lesson("secret", secret_text)


def test_deterministic_auto_learn_hooks(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "desktop.sqlite3")
    res_name = store.observe_user_turn("My name is Vishal.")
    assert "memory" in res_name
    res_inst = store.observe_user_turn("From now on, keep replies under 3 bullets.")
    assert "instruction" in res_inst
    res_corr = store.observe_user_turn("Next time use winget instead of manual download.")
    assert "lesson" in res_corr

    err_lesson = store.observe_tool_outcome(
        "open_app",
        {"app": "chrome"},
        success=False,
        error="Windows couldn't find an installed app named chrome.",
    )
    assert err_lesson is not None
    assert "Google Chrome" not in err_lesson.improvement
    assert "Start menu display name" in err_lesson.improvement


@pytest.mark.asyncio
async def test_prompt_injection_reflection_and_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QCoreApplication.instance() or QCoreApplication([])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        profile = defaults()[0].model_copy(update={"enabled": True})
        settings = Settings(
            providers=[profile],
            active=profile.id,
            permissions=Permissions(roots=[folder]),
            memory=MemorySettings(skills_dir=str(root / "skills")),
        )
        save(root / "settings.json", settings)
        assert load(root / "settings.json").memory.skills_dir == str(root / "skills")

        provider = ProviderBridge(root / "settings.json", settings, app)
        desktop = DesktopBridge(provider, 0)
        desktop.timer.stop()
        desktop.approval.connect(lambda token, _: desktop.decide(token, True))

        provider.memory.store.add_instruction("Format", "Be crisp and accurate.")
        provider.memory.store.remember("User prefers Tamil/Tanglish.", kind="preference")
        provider.memory.store.record_lesson(
            "Checking system status",
            "Call system_info first.",
            category="workflow",
        )
        provider.memory.skills.save_skill(
            "hello-skill",
            "Greet warmly",
            "Always start with Vanakkam!",
            triggers=["greet me"],
        )

        captured_bodies: list[dict] = []

        def respond(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            captured_bodies.append(body)
            if "Extract" in json.dumps(body) or "Analyze the recent conversation" in json.dumps(body):
                payload = {
                    "memories": [
                        {
                            "kind": "project",
                            "content": "User builds DOT in Python.",
                            "tags": "dot,python",
                            "importance": 4,
                        }
                    ],
                    "instructions": [],
                    "lessons": [
                        {
                            "category": "workflow",
                            "situation": "Testing reflection",
                            "mistake": "none",
                            "improvement": "Verify persisted rows.",
                        }
                    ],
                }
                text = json.dumps(payload)
            else:
                text = "Vanakkam!"
            event = {
                "choices": [
                    {"delta": {"content": text}, "finish_reason": "stop"}
                ]
            }
            return httpx.Response(200, text=f"data: {json.dumps(event)}\n\n")

        @asynccontextmanager
        async def fake_provider(p):
            async with httpx.AsyncClient(
                base_url=p.url + "/", transport=httpx.MockTransport(respond)
            ) as client:
                yield HTTPProvider(p, client)

        monkeypatch.setattr(runtime, "open_provider", fake_provider)

        streamed: list[tuple[str, str]] = []
        await provider.run_graph(
            "Please greet me",
            lambda kind, value: streamed.append((kind, value)),
        )
        sys_msg = captured_bodies[0]["messages"][0]["content"]
        assert "USER INSTRUCTIONS MEMORY" in sys_msg
        assert "LONG-TERM MEMORY" in sys_msg
        assert "SELF-IMPROVEMENT MEMORY" in sys_msg
        assert "Always start with Vanakkam!" in sys_msg

        # Test reflection
        counts = await provider.memory.reflect_turn(
            [profile],
            [
                {"role": "user", "content": "I am building DOT in Python."},
                {"role": "assistant", "content": "Got it!"},
            ],
        )
        assert counts == {"memories": 1, "instructions": 0, "lessons": 1}

        # Test registered tools directly via DesktopBridge.perform
        rem_out = await desktop.perform(
            "remember",
            "remember",
            {
                "content": "User uses VS Code.",
                "kind": "preference",
                "tags": "editor",
                "importance": 4,
            },
            True,
        )
        assert "Remembered" in rem_out
        rec_out = await desktop.perform("recall", "recall", {"query": "VS Code"}, True)
        assert "VS Code" in rec_out

        skill_out = await desktop.perform(
            "save skill",
            "save_skill",
            {
                "name": "git-helper",
                "description": "Summarize git status",
                "triggers": "git check",
                "instructions": "Run git status.",
            },
            True,
        )
        assert "Saved skill 'git-helper'" in skill_out
        list_out = await desktop.perform("list skills", "list_skills", {}, True)
        assert "git-helper" in list_out
        read_out = await desktop.perform(
            "read skill", "read_skill", {"name": "git-helper"}, True
        )
        assert "Run git status." in read_out
        first_mem_id = provider.memory.store.list_memories()[0].id
        forget_out = await desktop.perform(
            "forget", "forget", {"memory_id": first_mem_id}, True
        )
        assert f"Deleted memory #{first_mem_id}" in forget_out

        # Tool error auto-learns a lesson
        with pytest.raises(Blocked):
            await desktop.perform("bad shell", "shell", {"command": "dir"}, True)
        assert any(
            "Scoped mode" in lesson.improvement
            for lesson in provider.memory.store.list_lessons()
        )

        # Test MemoryBridge slots
        bridge = MemoryBridge(provider, app)
        snap = json.loads(bridge.state())
        assert snap["skills"] and snap["instructions"] and snap["memories"] and snap["lessons"]
        bridge.saveInstruction(
            json.dumps({"title": "Concise", "content": "Short replies.", "scope": "global", "priority": 8})
        )
        bridge.saveMemory(
            json.dumps({"kind": "fact", "content": "Lives in Chennai.", "tags": "city", "importance": 4})
        )
        bridge.saveLesson(
            json.dumps({"category": "general", "situation": "Voice", "mistake": "Too long", "improvement": "Keep under 2 sentences."})
        )
        updated_snap = json.loads(bridge.state())
        assert any(i["title"] == "Concise" for i in updated_snap["instructions"])
        assert any("Chennai" in m["content"] for m in updated_snap["memories"])
        assert any("2 sentences" in l["improvement"] for l in updated_snap["lessons"])

        provider.deleteLater()


@pytest.mark.asyncio
async def test_react_multistep_feeds_observations_to_llm_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QCoreApplication.instance() or QCoreApplication([])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder)
        work = root / "work"
        work.mkdir()
        (work / "notes.txt").write_text("Project goal: Build ReAct DOT", encoding="utf-8")

        profile = defaults()[0].model_copy(update={"enabled": True})
        settings = Settings(
            providers=[profile],
            active=profile.id,
            permissions=Permissions(roots=[str(work)]),
            memory=MemorySettings(skills_dir=str(root / "skills")),
        )
        provider = ProviderBridge(root / "settings.json", settings, app)
        desktop = DesktopBridge(provider, 0)
        desktop.timer.stop()
        desktop.approval.connect(lambda token, _: desktop.decide(token, True))

        step = 0

        async def react_respond(profiles, messages, tools=None):
            nonlocal step
            step += 1
            last_msg = messages[-1]["content"]
            if step == 1:
                yield profiles[0], Chunk(
                    "tool", json.dumps({"path": str(work)}), 0, "c1", "list_files"
                )
            elif step == 2:
                assert "notes.txt" in last_msg
                yield profiles[0], Chunk(
                    "tool",
                    json.dumps({"path": str(work / "notes.txt")}),
                    0,
                    "c2",
                    "read_file",
                )
            elif step == 3:
                assert "Project goal: Build ReAct DOT" in last_msg
                yield profiles[0], Chunk(
                    "tool",
                    json.dumps(
                        {
                            "content": "Project goal is Build ReAct DOT.",
                            "kind": "project",
                            "tags": "dot,react",
                            "importance": 4,
                        }
                    ),
                    0,
                    "c3",
                    "remember",
                )
            else:
                assert "Remembered" in last_msg
                yield profiles[0], Chunk(
                    "text",
                    "Folder check panni notes.txt-la iruntha project goal-a summarize panni memory-la save pannitten.",
                )
            yield profiles[0], Chunk("done")

        monkeypatch.setattr(runtime, "conversation", react_respond)
        results: list[str] = []
        desktop.activity.connect(
            lambda kind, text: results.append(text) if kind == "result" else None
        )

        await desktop.run_turn("work folder check panni notes.txt read panni remember pannu")
        assert step == 4
        assert results == [
            "Folder check panni notes.txt-la iruntha project goal-a summarize panni memory-la save pannitten."
        ]
        assert "Project goal: Build ReAct DOT" not in str(results)
        assert any("ReAct DOT" in m.content for m in provider.memory.store.list_memories())
        provider.deleteLater()


@pytest.mark.asyncio
async def test_main_window_registers_memory_bridge() -> None:
    QApplication.instance() or QApplication([sys.argv[0]])
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        win = MainWindow(Path(folder) / "settings.json", Settings(), smoke_test=True)
        assert "memory" in win.channel.registeredObjects()
        assert isinstance(win.providers.memory, MemoryManager)
        win.quit_app()
        await win.providers.shutdown()
