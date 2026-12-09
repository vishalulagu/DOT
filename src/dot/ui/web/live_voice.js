"use strict";

let liveActive = false;
let liveState = "Idle";
let liveMuted = false;
let liveErrorSticky = false;
let liveUserNode = null;
let liveAssistantNode = null;
let liveUserAuthor = "YOU · Live";
let liveAssistantAuthor = "DOT · Live";

function setLiveHudActive(active, label) {
  liveActive = active;
  document.body.classList.toggle("liveActive", active);
  const btn = byId("liveVoiceBtn");
  if (btn) {
    btn.setAttribute("aria-pressed", String(active));
    const txt = byId("liveVoiceText");
    if (txt) txt.textContent = active ? "Live ON" : "Live Voice";
  }
  const pill = byId("livePill");
  if (pill) {
    pill.hidden = !active;
    if (label) pill.textContent = label;
  }
  const muteBtn = byId("liveMuteBtn");
  if (muteBtn) muteBtn.hidden = !active;
  const intBtn = byId("liveInterruptBtn");
  if (intBtn) {
    intBtn.hidden = !active;
    intBtn.disabled = !active || liveState !== "Speaking";
  }
  const silenceBar = byId("liveSilenceBar");
  if (silenceBar && !active) silenceBar.hidden = true;
}

function setLiveSilenceProgress(progress) {
  const bar = byId("liveSilenceBar");
  const fill = byId("liveSilenceFill");
  if (!bar || !fill) return;
  const pct = Math.max(0, Math.min(1, Number(progress) || 0));
  if (!liveActive || liveState !== "Listening" || pct <= 0.05) {
    bar.hidden = true;
    fill.style.width = "0%";
    return;
  }
  bar.hidden = false;
  fill.style.width = `${Math.round(pct * 100)}%`;
}

function streamLiveTranscript(role, text, isFinal) {
  if (!text) return;
  if (role === "user") {
    if (!liveUserNode) liveUserNode = appendMessage(liveUserAuthor, "");
    renderMarkdown(liveUserNode, text);
    transcript.scrollTop = transcript.scrollHeight;
    if (isFinal) {
      liveUserNode = null;
      liveAssistantNode = null;
    }
  } else {
    if (!liveAssistantNode) liveAssistantNode = appendMessage(liveAssistantAuthor, "");
    renderMarkdown(liveAssistantNode, text);
    transcript.scrollTop = transcript.scrollHeight;
    if (isFinal) {
      liveAssistantNode = null;
      byId("notice").textContent = "Live reply complete.";
    }
  }
}

function handleLiveEvent(raw) {
  let ev;
  try { ev = JSON.parse(raw); } catch { return; }
  if (!ev || typeof ev !== "object") return;

  if (ev.type === "started") {
    liveMuted = false;
    liveErrorSticky = false;
    liveState = ev.standby ? "Standby" : "Listening";
    liveUserNode = null;
    liveAssistantNode = null;
    liveAssistantAuthor = ev.label ? `DOT · ${ev.label}` : "DOT · Live";
    const muteBtn = byId("liveMuteBtn");
    if (muteBtn) {
      muteBtn.setAttribute("aria-pressed", "false");
      muteBtn.textContent = "Mute";
    }
    setLiveHudActive(true, ev.label || "LIVE");
    setLiveSilenceProgress(0);
    if (byId("modeHint") && ev.label) byId("modeHint").textContent = ev.label;
    record("Live Voice started · " + (ev.label || ""));
  } else if (ev.type === "state") {
    liveState = ev.state || "Idle";
    setLiveSilenceProgress(0);
    const intBtn = byId("liveInterruptBtn");
    if (intBtn) intBtn.disabled = !liveActive || liveState !== "Speaking";
    const pill = byId("livePill");
    if (pill && liveActive) {
      pill.dataset.state = liveState.toLowerCase();
    }
    if (typeof updateDashboard === "function") {
      if (liveState === "Standby") {
        const wake = voiceState?.settings?.wake_phrase || "Hey DOT";
        updateDashboard({ phase: "idle", label: "Wake Standby", detail: `Say "${wake}" to activate`, icon: "idle" });
      } else if (liveState === "Listening") {
        updateDashboard({ phase: "idle", label: "Live Listening", detail: "Speak naturally · 1.5s pause sends", icon: "idle" });
      } else if (liveState === "Thinking") {
        updateDashboard({ phase: "llm", label: "Live Thinking", detail: "Streaming to live model…", icon: "llm" });
      } else if (liveState === "Speaking") {
        updateDashboard({ phase: "llm", label: "Live Speaking", detail: "Speak anytime to interrupt", icon: "llm" });
      }
    }
  } else if (ev.type === "silence") {
    setLiveSilenceProgress(ev.progress);
  } else if (ev.type === "transcript") {
    streamLiveTranscript(ev.role, ev.text || "", Boolean(ev.final));
  } else if (ev.type === "tool") {
    const phase = ev.phase === "error" ? "stop" : "tool";
    if (typeof updateDashboard === "function") {
      updateDashboard({
        phase,
        label: (ev.name || "Tool").replace(/_/g, " "),
        detail: ev.detail || ev.phase,
        icon: "tool",
      });
    }
    if (ev.phase === "running") {
      record("Live tool · " + ev.name);
      if (byId("voiceBanner")) byId("voiceBanner").textContent = `Running ${ev.name}...`;
    } else if (ev.phase === "error") {
      appendMessage("DOT · Tool", `${ev.name}: ${ev.detail || "failed"}`);
    }
  } else if (ev.type === "status") {
    if (byId("voiceBanner")) byId("voiceBanner").textContent = ev.text || "";
  } else if (ev.type === "muted") {
    liveMuted = Boolean(ev.value);
    const muteBtn = byId("liveMuteBtn");
    if (muteBtn) {
      muteBtn.setAttribute("aria-pressed", String(liveMuted));
      muteBtn.textContent = liveMuted ? "Unmute" : "Mute";
    }
  } else if (ev.type === "error") {
    const msg = ev.text || "Live voice error.";
    liveErrorSticky = true;
    if (byId("voiceBanner")) byId("voiceBanner").textContent = msg;
    appendMessage("DOT · Live", msg);
  } else if (ev.type === "ended") {
    liveState = "Idle";
    liveUserNode = null;
    liveAssistantNode = null;
    setLiveSilenceProgress(0);
    setLiveHudActive(false);
    if (!liveErrorSticky && byId("voiceBanner")) byId("voiceBanner").textContent = "Voice activity";
    liveErrorSticky = false;
    if (typeof syncQuickSwitch === "function") syncQuickSwitch();
    if (typeof updateDashboard === "function") {
      updateDashboard({ phase: "idle", label: "Standby", detail: "Ready for command", icon: "idle" });
    }
    record("Live Voice ended");
  }
}

function initLiveVoiceControls() {
  const liveBtn = byId("liveVoiceBtn");
  if (liveBtn) {
    liveBtn.onclick = () => {
      if (!voice) return;
      if (liveActive) {
        voice.stopLive();
      } else {
        cancelStream();
        cancelLive(true);
        voice.startLive(false);
      }
    };
  }
  const muteBtn = byId("liveMuteBtn");
  if (muteBtn) {
    muteBtn.onclick = () => {
      if (voice && liveActive) voice.setLiveMuted(!liveMuted);
    };
  }
  const intBtn = byId("liveInterruptBtn");
  if (intBtn) {
    intBtn.onclick = () => {
      if (voice && liveActive) voice.interruptLive();
    };
  }
  const globeCanvas = byId("globe");
  if (globeCanvas) {
    globeCanvas.onclick = () => {
      if (voice && liveActive && liveState === "Speaking") voice.interruptLive();
    };
  }
}
