"use strict";
let memoryBridge;
let memorySnapshot = {
  settings: {
    skills_enabled: true,
    skills_dir: "",
    instructions_enabled: true,
    long_term_enabled: true,
    self_improve_enabled: true,
    auto_learn: true,
    auto_reflect: false,
  },
  skillsDir: "",
  extraSkillsDirs: [],
  skills: [],
  instructions: [],
  memories: [],
  lessons: [],
};
let memorySearchQuery = "";
let editingSkillName = "";

function connectMemory(bridge) {
  memoryBridge = bridge;
  bridge.updated.connect(raw => {
    memorySnapshot = JSON.parse(raw);
    if (typeof syncLearnSummary === "function") syncLearnSummary(memorySnapshot);
    if (byId("overlay").open && (tab === "Skills" || tab === "Memory")) {
      showTab(tab);
    }
  });
  bridge.feedback.connect(message => {
    if (byId("memoryStatus")) byId("memoryStatus").textContent = message;
    if (byId("skillsStatus")) byId("skillsStatus").textContent = message;
    record(message);
  });
  bridge.state(raw => {
    memorySnapshot = JSON.parse(raw);
    if (typeof syncLearnSummary === "function") syncLearnSummary(memorySnapshot);
  });
}

function makeMemoryField(group, caption, el) {
  const wrap = document.createElement("label");
  wrap.append(caption, el);
  group.append(wrap);
  return el;
}

function saveMemoryConfig(patch) {
  const next = { ...memorySnapshot.settings, ...patch };
  memoryBridge.configureSettings(JSON.stringify(next));
}

function renderSkillsSettings(root) {
  if (!memoryBridge) {
    const p = document.createElement("p");
    p.textContent = "Skills bridge is initializing…";
    root.append(p);
    return;
  }
  memoryBridge.state(raw => {
    if (tab !== "Skills" || !root.isConnected) return;
    memorySnapshot = JSON.parse(raw);
    root.replaceChildren();
    const cfg = memorySnapshot.settings;

    const settingsForm = document.createElement("form");
    settingsForm.className = "providerForm";
    const group = settingsGroup(settingsForm, "Skills folder");
    const enabledCheck = document.createElement("input");
    enabledCheck.type = "checkbox";
    enabledCheck.checked = Boolean(cfg.skills_enabled);
    enabledCheck.onchange = () => saveMemoryConfig({ skills_enabled: enabledCheck.checked });
    makeMemoryField(group, "Enable skills in assistant context", enabledCheck);

    const folderInput = document.createElement("input");
    folderInput.type = "text";
    folderInput.value = cfg.skills_dir || "";
    folderInput.placeholder = memorySnapshot.skillsDir || "Default DOT skills folder";
    makeMemoryField(group, "Custom skills folder path (optional)", folderInput);

    const actions = document.createElement("div");
    actions.className = "providerActions";
    const saveFolderBtn = document.createElement("button");
    saveFolderBtn.type = "submit";
    saveFolderBtn.textContent = "Save folder";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.textContent = "Open skills folder";
    openBtn.onclick = () => memoryBridge.openSkillsFolder();
    const reloadBtn = document.createElement("button");
    reloadBtn.type = "button";
    reloadBtn.textContent = "Reload skills";
    reloadBtn.onclick = () => memoryBridge.refresh();
    actions.append(saveFolderBtn, openBtn, reloadBtn);
    settingsForm.append(actions);
    settingsForm.onsubmit = e => {
      e.preventDefault();
      saveMemoryConfig({ skills_dir: folderInput.value.trim(), skills_enabled: enabledCheck.checked });
    };

    const pathInfo = document.createElement("p");
    const extras = (memorySnapshot.extraSkillsDirs || []).length
      ? " · Workspace skills: " + memorySnapshot.extraSkillsDirs.join(", ")
      : "";
    pathInfo.textContent = "User skills folder: " + (memorySnapshot.skillsDir || "—") + extras;

    const status = document.createElement("p");
    status.id = "skillsStatus";
    status.setAttribute("role", "status");

    const listTitle = document.createElement("h3");
    listTitle.textContent = `Installed skills (${memorySnapshot.skills.length})`;
    const list = document.createElement("div");
    list.className = "memoryList";
    if (!memorySnapshot.skills.length) {
      const empty = document.createElement("p");
      empty.textContent = "No skills found yet. Create one below or add <name>/SKILL.md to the skills folder.";
      list.append(empty);
    } else {
      for (const skill of memorySnapshot.skills) {
        const card = document.createElement("div");
        card.className = "memoryCard";
        const head = document.createElement("div");
        head.className = "memoryCardHead";
        const title = document.createElement("strong");
        title.textContent = skill.name;
        const badge = document.createElement("span");
        badge.className = "memoryBadge";
        badge.textContent = skill.source;
        const toggle = document.createElement("input");
        toggle.type = "checkbox";
        toggle.checked = Boolean(skill.enabled);
        toggle.title = "Enable or disable skill";
        toggle.onchange = () => memoryBridge.toggleSkill(skill.name, toggle.checked);
        head.append(toggle, title, badge);
        const desc = document.createElement("p");
        desc.textContent = skill.description;
        card.append(head, desc);
        if (skill.triggers && skill.triggers.length) {
          const trig = document.createElement("small");
          trig.textContent = "Triggers: " + skill.triggers.join(", ");
          card.append(trig);
        }
        const rowActions = document.createElement("div");
        rowActions.className = "memoryCardActions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.textContent = skill.source === "user" ? "Edit" : "Copy to user";
        editBtn.onclick = () => {
          editingSkillName = skill.name;
          if (byId("skillName")) byId("skillName").value = skill.name;
          if (byId("skillDesc")) byId("skillDesc").value = skill.description;
          if (byId("skillTriggers")) byId("skillTriggers").value = (skill.triggers || []).join(", ");
          if (byId("skillBody")) byId("skillBody").value = skill.body || "";
          byId("skillName")?.focus();
        };
        rowActions.append(editBtn);
        if (skill.source === "user") {
          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.textContent = "Delete";
          delBtn.onclick = () => memoryBridge.deleteSkill(skill.name);
          rowActions.append(delBtn);
        }
        card.append(rowActions);
        list.append(card);
      }
    }

    const editorForm = document.createElement("form");
    editorForm.className = "providerForm";
    const editorGroup = settingsGroup(editorForm, "Create or update user skill");
    const nameIn = document.createElement("input");
    nameIn.id = "skillName";
    nameIn.type = "text";
    nameIn.placeholder = "e.g. code-review";
    nameIn.required = true;
    makeMemoryField(editorGroup, "Skill name (slug)", nameIn);

    const trigIn = document.createElement("input");
    trigIn.id = "skillTriggers";
    trigIn.type = "text";
    trigIn.placeholder = "review code, check bug";
    makeMemoryField(editorGroup, "Trigger phrases (comma-separated)", trigIn);

    const descIn = document.createElement("input");
    descIn.id = "skillDesc";
    descIn.type = "text";
    descIn.placeholder = "When DOT should apply this skill";
    descIn.required = true;
    const descField = makeMemoryField(editorGroup, "Description", descIn);
    descField.parentElement.className = "wideField";

    const bodyIn = document.createElement("textarea");
    bodyIn.id = "skillBody";
    bodyIn.rows = 4;
    bodyIn.placeholder = "Step-by-step instructions for DOT…";
    bodyIn.required = true;
    makeMemoryField(editorGroup, "Instructions (Markdown)", bodyIn);

    if (editingSkillName) {
      const existing = memorySnapshot.skills.find(s => s.name === editingSkillName);
      if (existing) {
        nameIn.value = existing.name;
        descIn.value = existing.description;
        trigIn.value = (existing.triggers || []).join(", ");
        bodyIn.value = existing.body || "";
      }
    }

    const editorActions = document.createElement("div");
    editorActions.className = "providerActions";
    const saveSkillBtn = document.createElement("button");
    saveSkillBtn.type = "submit";
    saveSkillBtn.textContent = "Save skill";
    const clearSkillBtn = document.createElement("button");
    clearSkillBtn.type = "button";
    clearSkillBtn.textContent = "Clear form";
    clearSkillBtn.onclick = () => {
      editingSkillName = "";
      editorForm.reset();
    };
    editorActions.append(saveSkillBtn, clearSkillBtn);
    editorForm.append(editorActions);
    editorForm.onsubmit = e => {
      e.preventDefault();
      editingSkillName = "";
      memoryBridge.saveSkill(
        JSON.stringify({
          name: nameIn.value.trim(),
          description: descIn.value.trim(),
          triggers: trigIn.value.trim(),
          body: bodyIn.value.trim(),
          enabled: true,
        })
      );
    };

    root.append(settingsForm, pathInfo, status, listTitle, list, editorForm);
  });
}

function renderMemorySettings(root) {
  if (!memoryBridge) {
    const p = document.createElement("p");
    p.textContent = "Memory bridge is initializing…";
    root.append(p);
    return;
  }
  memoryBridge.state(raw => {
    if (tab !== "Memory" || !root.isConnected) return;
    memorySnapshot = JSON.parse(raw);
    root.replaceChildren();
    const cfg = memorySnapshot.settings;

    const status = document.createElement("p");
    status.id = "memoryStatus";
    status.setAttribute("role", "status");

    // 1. Memory Controls
    const cfgForm = document.createElement("form");
    cfgForm.className = "providerForm";
    const cfgGroup = settingsGroup(cfgForm, "Memory systems & learning");
    for (const [key, label] of [
      ["instructions_enabled", "Enable instructions memory"],
      ["long_term_enabled", "Enable long-term memory"],
      ["self_improve_enabled", "Enable self-improvement memory"],
      ["auto_learn", "Auto-learn from corrections & tool errors"],
      ["auto_reflect", "Auto-reflect after chats (uses active provider)"],
    ]) {
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(cfg[key]);
      chk.onchange = () => saveMemoryConfig({ [key]: chk.checked });
      makeMemoryField(cfgGroup, label, chk);
    }
    const cfgActions = document.createElement("div");
    cfgActions.className = "providerActions";
    const reflectBtn = document.createElement("button");
    reflectBtn.type = "button";
    reflectBtn.textContent = "Reflect & improve now";
    reflectBtn.onclick = () => memoryBridge.reflectNow();
    cfgActions.append(reflectBtn);
    cfgForm.append(cfgActions);

    // 2. Instructions Memory
    const instTitle = document.createElement("h3");
    instTitle.textContent = `Instructions memory (${memorySnapshot.instructions.length})`;
    const instList = document.createElement("div");
    instList.className = "memoryList";
    if (!memorySnapshot.instructions.length) {
      const empty = document.createElement("p");
      empty.textContent = "No standing instructions saved yet.";
      instList.append(empty);
    } else {
      for (const inst of memorySnapshot.instructions) {
        const card = document.createElement("div");
        card.className = "memoryCard";
        const head = document.createElement("div");
        head.className = "memoryCardHead";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(inst.enabled);
        chk.onchange = () => memoryBridge.toggleInstruction(inst.id, chk.checked);
        const title = document.createElement("strong");
        title.textContent = inst.title;
        const badge = document.createElement("span");
        badge.className = "memoryBadge";
        badge.textContent = `${inst.scope} · p${inst.priority}`;
        const del = document.createElement("button");
        del.type = "button";
        del.textContent = "Delete";
        del.onclick = () => memoryBridge.deleteInstruction(inst.id);
        head.append(chk, title, badge, del);
        const body = document.createElement("p");
        body.textContent = inst.content;
        card.append(head, body);
        instList.append(card);
      }
    }

    const instForm = document.createElement("form");
    instForm.className = "providerForm";
    const instGroup = settingsGroup(instForm, "Add standing instruction");
    const instTitleIn = document.createElement("input");
    instTitleIn.type = "text";
    instTitleIn.required = true;
    instTitleIn.placeholder = "e.g. Reply style";
    makeMemoryField(instGroup, "Title", instTitleIn);

    const instScopeIn = document.createElement("select");
    for (const [val, txt] of [["global", "Global"], ["chat", "Chat only"], ["tools", "Desktop tools only"]]) {
      instScopeIn.add(new Option(txt, val));
    }
    makeMemoryField(instGroup, "Scope", instScopeIn);

    const instPriorityIn = document.createElement("input");
    instPriorityIn.type = "number";
    instPriorityIn.min = 1;
    instPriorityIn.max = 10;
    instPriorityIn.value = "7";
    makeMemoryField(instGroup, "Priority (1–10)", instPriorityIn);

    const instBodyIn = document.createElement("textarea");
    instBodyIn.rows = 2;
    instBodyIn.required = true;
    instBodyIn.placeholder = "e.g. Always keep answers short and reply in Tanglish when I write in Tanglish.";
    makeMemoryField(instGroup, "Instruction", instBodyIn);

    const instActions = document.createElement("div");
    instActions.className = "providerActions";
    const instSave = document.createElement("button");
    instSave.type = "submit";
    instSave.textContent = "Save instruction";
    instActions.append(instSave);
    instForm.append(instActions);
    instForm.onsubmit = e => {
      e.preventDefault();
      memoryBridge.saveInstruction(
        JSON.stringify({
          title: instTitleIn.value.trim(),
          scope: instScopeIn.value,
          priority: Number(instPriorityIn.value) || 5,
          content: instBodyIn.value.trim(),
        })
      );
    };

    // 3. Long-Term Memory
    const ltmTitle = document.createElement("h3");
    ltmTitle.textContent = `Long-term memory (${memorySnapshot.memories.length})`;
    const searchInput = document.createElement("input");
    searchInput.type = "search";
    searchInput.placeholder = "Filter memories…";
    searchInput.value = memorySearchQuery;
    const ltmList = document.createElement("div");
    ltmList.className = "memoryList";

    function populateMemories() {
      ltmList.replaceChildren();
      const q = memorySearchQuery.trim().toLowerCase();
      const filtered = memorySnapshot.memories.filter(
        m => !q || `${m.kind} ${m.content} ${m.tags}`.toLowerCase().includes(q)
      );
      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.textContent = q ? "No memories match that filter." : "No long-term memories stored yet.";
        ltmList.append(empty);
        return;
      }
      for (const mem of filtered) {
        const card = document.createElement("div");
        card.className = "memoryCard";
        const head = document.createElement("div");
        head.className = "memoryCardHead";
        const kind = document.createElement("span");
        kind.className = "memoryBadge";
        kind.textContent = `#${mem.id} · ${mem.kind} · ★${mem.importance}`;
        const del = document.createElement("button");
        del.type = "button";
        del.textContent = "Forget";
        del.onclick = () => memoryBridge.deleteMemory(mem.id);
        head.append(kind, del);
        const body = document.createElement("p");
        body.textContent = mem.content;
        card.append(head, body);
        if (mem.tags) {
          const tags = document.createElement("small");
          tags.textContent = "Tags: " + mem.tags;
          card.append(tags);
        }
        ltmList.append(card);
      }
    }
    searchInput.oninput = () => {
      memorySearchQuery = searchInput.value;
      populateMemories();
    };
    populateMemories();

    const memForm = document.createElement("form");
    memForm.className = "providerForm";
    const memGroup = settingsGroup(memForm, "Add long-term memory");
    const memKind = document.createElement("select");
    for (const k of ["fact", "preference", "project", "person", "episode"]) {
      memKind.add(new Option(k, k));
    }
    makeMemoryField(memGroup, "Kind", memKind);

    const memImp = document.createElement("input");
    memImp.type = "number";
    memImp.min = 1;
    memImp.max = 5;
    memImp.value = "4";
    makeMemoryField(memGroup, "Importance (1–5)", memImp);

    const memTags = document.createElement("input");
    memTags.type = "text";
    memTags.placeholder = "work, python, preferences";
    makeMemoryField(memGroup, "Tags", memTags);

    const memContent = document.createElement("textarea");
    memContent.rows = 2;
    memContent.required = true;
    memContent.placeholder = "e.g. My main project workspace is C:\\Projects\\my-app";
    makeMemoryField(memGroup, "Memory fact", memContent);

    const memActions = document.createElement("div");
    memActions.className = "providerActions";
    const memSave = document.createElement("button");
    memSave.type = "submit";
    memSave.textContent = "Remember";
    memActions.append(memSave);
    memForm.append(memActions);
    memForm.onsubmit = e => {
      e.preventDefault();
      memoryBridge.saveMemory(
        JSON.stringify({
          kind: memKind.value,
          importance: Number(memImp.value) || 3,
          tags: memTags.value.trim(),
          content: memContent.value.trim(),
        })
      );
    };

    // 4. Self-Improvement Memory
    const lessonTitle = document.createElement("h3");
    lessonTitle.textContent = `Self-improvement memory (${memorySnapshot.lessons.length})`;
    const lessonList = document.createElement("div");
    lessonList.className = "memoryList";
    if (!memorySnapshot.lessons.length) {
      const empty = document.createElement("p");
      empty.textContent = "No self-improvement lessons recorded yet.";
      lessonList.append(empty);
    } else {
      for (const lesson of memorySnapshot.lessons) {
        const card = document.createElement("div");
        card.className = "memoryCard";
        const head = document.createElement("div");
        head.className = "memoryCardHead";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(lesson.enabled);
        chk.onchange = () => memoryBridge.toggleLesson(lesson.id, chk.checked);
        const badge = document.createElement("span");
        badge.className = "memoryBadge";
        badge.textContent = `${lesson.category} · ${(lesson.confidence * 100).toFixed(0)}%`;
        const del = document.createElement("button");
        del.type = "button";
        del.textContent = "Delete";
        del.onclick = () => memoryBridge.deleteLesson(lesson.id);
        head.append(chk, badge, del);
        const sit = document.createElement("p");
        sit.textContent = `When: ${lesson.situation}`;
        const imp = document.createElement("p");
        imp.textContent = `Apply: ${lesson.improvement}`;
        card.append(head, sit, imp);
        if (lesson.mistake) {
          const mis = document.createElement("small");
          mis.textContent = `Mistake avoided: ${lesson.mistake}`;
          card.append(mis);
        }
        lessonList.append(card);
      }
    }

    const lessonForm = document.createElement("form");
    lessonForm.className = "providerForm";
    const lessonGroup = settingsGroup(lessonForm, "Add self-improvement lesson");
    const lessonCat = document.createElement("select");
    for (const c of ["correction", "tool_error", "workflow", "preference", "general"]) {
      lessonCat.add(new Option(c, c));
    }
    makeMemoryField(lessonGroup, "Category", lessonCat);

    const lessonSit = document.createElement("input");
    lessonSit.type = "text";
    lessonSit.required = true;
    lessonSit.placeholder = "When launching browser apps";
    makeMemoryField(lessonGroup, "Situation", lessonSit);

    const lessonMis = document.createElement("input");
    lessonMis.type = "text";
    lessonMis.placeholder = "What failed or annoyed the user";
    const misField = makeMemoryField(lessonGroup, "Mistake (optional)", lessonMis);
    misField.parentElement.className = "wideField";

    const lessonImp = document.createElement("textarea");
    lessonImp.rows = 2;
    lessonImp.required = true;
    lessonImp.placeholder = "Use 'Google Chrome' instead of 'chrome' for open_app.";
    makeMemoryField(lessonGroup, "Improvement rule", lessonImp);

    const lessonActions = document.createElement("div");
    lessonActions.className = "providerActions";
    const lessonSave = document.createElement("button");
    lessonSave.type = "submit";
    lessonSave.textContent = "Save lesson";
    lessonActions.append(lessonSave);
    lessonForm.append(lessonActions);
    lessonForm.onsubmit = e => {
      e.preventDefault();
      memoryBridge.saveLesson(
        JSON.stringify({
          category: lessonCat.value,
          situation: lessonSit.value.trim(),
          mistake: lessonMis.value.trim(),
          improvement: lessonImp.value.trim(),
        })
      );
    };

    root.append(
      cfgForm,
      status,
      instTitle,
      instList,
      instForm,
      ltmTitle,
      searchInput,
      ltmList,
      memForm,
      lessonTitle,
      lessonList,
      lessonForm
    );
  });
}
