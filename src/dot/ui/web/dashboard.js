"use strict";

const _DASH_ICONS = {
  idle: [
    ["circle", { cx: "12", cy: "12", r: "8", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-dasharray": "3 3" }],
    ["circle", { cx: "12", cy: "12", r: "2.4", fill: "currentColor" }],
  ],
  llm: [
    ["circle", { cx: "12", cy: "12", r: "9", fill: "none", stroke: "currentColor", "stroke-width": "1.3", "stroke-dasharray": "4 3", class: "opSpin" }],
    ["path", { d: "M12 5.5L13.7 10.3L18.5 12L13.7 13.7L12 18.5L10.3 13.7L5.5 12L10.3 10.3Z", fill: "currentColor", class: "opPulse" }],
  ],
  web: [
    ["circle", { cx: "12", cy: "12", r: "8.5", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["ellipse", { cx: "12", cy: "12", rx: "3.8", ry: "8.5", fill: "none", stroke: "currentColor", "stroke-width": "1.3" }],
    ["line", { x1: "3.5", y1: "12", x2: "20.5", y2: "12", stroke: "currentColor", "stroke-width": "1.3" }],
    ["circle", { cx: "12", cy: "12", r: "10.2", fill: "none", stroke: "currentColor", "stroke-width": "1", class: "opRadar" }],
  ],
  tool: [
    ["path", { d: "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.1-3.1a5.5 5.5 0 0 1-7.4 7.4l-6.3 6.3a1.5 1.5 0 0 1-2.1-2.1l6.3-6.3a5.5 5.5 0 0 1 7.4-7.4z", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linejoin": "round" }],
  ],
  file: [
    ["path", { d: "M3.5 6.5A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linejoin": "round" }],
    ["line", { x1: "8", y1: "13", x2: "16", y2: "13", stroke: "currentColor", "stroke-width": "1.4" }],
  ],
  approval: [
    ["path", { d: "M12 3l7 3v5c0 4.5-3 8.2-7 9.8C8 19.2 5 15.5 5 11V6z", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linejoin": "round" }],
    ["line", { x1: "12", y1: "8.5", x2: "12", y2: "13", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round" }],
    ["circle", { cx: "12", cy: "15.8", r: "0.9", fill: "currentColor" }],
  ],
  memory: [
    ["rect", { x: "6", y: "6", width: "12", height: "12", rx: "2.5", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["path", { d: "M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3", stroke: "currentColor", "stroke-width": "1.4", "stroke-linecap": "round" }],
    ["circle", { cx: "12", cy: "12", r: "2.2", fill: "currentColor", class: "opPulse" }],
  ],
  stop: [
    ["circle", { cx: "12", cy: "12", r: "9", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["rect", { x: "8.5", y: "8.5", width: "7", height: "7", rx: "1", fill: "currentColor" }],
  ],
  mouse: [
    ["path", { d: "M5.5 3.5l12.5 6.5-5.3 1.9-2.2 5.1z", fill: "currentColor", class: "opPulse" }],
    ["circle", { cx: "16.5", cy: "16.5", r: "3.2", fill: "none", stroke: "currentColor", "stroke-width": "1.3", class: "opRadar" }],
  ],
  keyboard: [
    ["rect", { x: "2.5", y: "6.5", width: "19", height: "11", rx: "2", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["path", { d: "M6 10h2M10 10h2M14 10h2M18 10h0.5M6 14h12", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round" }],
  ],
  screen: [
    ["rect", { x: "3", y: "4.5", width: "18", height: "12", rx: "1.8", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["path", { d: "M8.5 19.5h7M12 16.5v3", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round" }],
    ["circle", { cx: "12", cy: "10.5", r: "2.3", fill: "currentColor", class: "opPulse" }],
  ],
  mail: [
    ["rect", { x: "3", y: "5.5", width: "18", height: "13", rx: "2", fill: "none", stroke: "currentColor", "stroke-width": "1.5" }],
    ["path", { d: "M4 7l8 6 8-6", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linejoin": "round" }],
  ],
};

const _PHASE_BADGES = {
  idle: "IDLE",
  llm: "LLM",
  web: "WEB",
  tool: "TOOL",
  gui: "GUI",
  screen: "VIEW",
  approval: "WAIT",
  memory: "LEARN",
  reflect: "REFLECT",
  stop: "STOP",
};

let _stopResetTimer = 0;
let _flashTimer = 0;

function renderOpIcon(iconKey) {
  const host = byId("opIcon");
  if (!host) return;
  const spec = _DASH_ICONS[iconKey] || _DASH_ICONS.idle;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const [tag, attrs] of spec) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, v);
    }
    svg.append(el);
  }
  host.replaceChildren(svg);
}

function syncLearnSummary(snap) {
  const countEl = byId("learnCount");
  const textEl = byId("learnText");
  if (!countEl || !textEl || !snap) return;
  const lessons = Array.isArray(snap.lessons) ? snap.lessons : [];
  const memories = Array.isArray(snap.memories) ? snap.memories : [];
  countEl.textContent = `${lessons.length} lessons · ${memories.length} mem`;
  if (!textEl.dataset.pinnedLive) {
    if (lessons.length) {
      const top = lessons[0];
      textEl.textContent = `[${top.category}] ${top.situation} → ${top.improvement}`;
    } else if (memories.length) {
      textEl.textContent = `[${memories[0].kind}] ${memories[0].content}`;
    } else {
      textEl.textContent = "Self-improvement active · listening for lessons & facts.";
    }
  }
}

function flashMemoryLearn(kind, text) {
  const card = byId("learnCard");
  const textEl = byId("learnText");
  if (!card || !textEl) return;
  textEl.dataset.pinnedLive = "1";
  textEl.textContent = `[${kind || "learned"}] ${text || "Memory updated."}`;
  card.classList.remove("learnFlash");
  void card.offsetWidth;
  card.classList.add("learnFlash");
  clearTimeout(_flashTimer);
  _flashTimer = setTimeout(() => {
    card.classList.remove("learnFlash");
    delete textEl.dataset.pinnedLive;
    if (typeof memorySnapshot !== "undefined") syncLearnSummary(memorySnapshot);
  }, 4500);
  if (typeof memoryBridge !== "undefined" && memoryBridge) {
    memoryBridge.state(raw => {
      try {
        memorySnapshot = JSON.parse(raw);
        syncLearnSummary(memorySnapshot);
      } catch {}
    });
  }
}

function updateDashboard(stage) {
  if (!stage || typeof stage !== "object") return;
  clearTimeout(_stopResetTimer);
  const phase = stage.phase || "idle";
  const icon = stage.icon || phase;
  const opStage = byId("opStage");
  const opBadge = byId("opBadge");
  const opTitle = byId("opTitle");
  const opDetail = byId("opDetail");

  if (stage.memoryEvent) {
    flashMemoryLearn(stage.memoryKind, stage.memoryText || stage.detail);
  }

  if (opStage) opStage.dataset.phase = phase;
  if (opBadge) {
    opBadge.dataset.phase = phase;
    opBadge.textContent = _PHASE_BADGES[phase] || phase.toUpperCase();
  }
  if (opTitle) opTitle.textContent = stage.label || "Standby";
  if (opDetail) opDetail.textContent = stage.detail || "Ready for command";
  renderOpIcon(icon);

  if (phase !== "idle" && stage.label) {
    eventTimes.push(Date.now());
  }

  if (phase === "stop" || phase === "memory") {
    _stopResetTimer = setTimeout(() => {
      if (opStage && opStage.dataset.phase === phase) {
        updateDashboard({ phase: "idle", label: "Standby", detail: "Ready for command", icon: "idle" });
      }
    }, 1800);
  }
}

function initDashboard() {
  renderOpIcon("idle");
  if (byId("openMemoryBtn")) {
    byId("openMemoryBtn").onclick = () => {
      showTab("Memory");
      byId("overlay").showModal();
    };
  }
}
