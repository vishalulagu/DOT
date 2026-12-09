"use strict";
const byId = id => document.getElementById(id);
const globe = createGlobe(byId("globe"));
const states = byId("state"), model = byId("model"), transcript = byId("transcript");
let shell, reduced = false, minimized = false, gain = 1, accent = "amber", compactMode = false, stream = 0;
let sample = 0, tab = "Providers";
const eventTimes = [Date.now()];
const activity = ["Desktop initialized"];
function record(text) {
  eventTimes.push(Date.now());
  activity.unshift(text);
  activity.splice(12);
  byId("activity").replaceChildren(...activity.slice(0,3).map(message => {
    const row = document.createElement("li"); row.textContent = message; return row;
  }));
}
function chart(id, fraction, offset, fill) {
  const el = byId(id), ctx = el.getContext("2d");
  const w = el.clientWidth, h = el.clientHeight;
  if (el.width !== w || el.height !== h) { el.width = w; el.height = h; }
  ctx.clearRect(0,0,w,h);
  ctx.beginPath();
  for (let i = 0; i <= 60; i++) {
    const t = i+offset;
    const y = h*(0.5 - fraction*(Math.sin(t*0.24)*0.23+Math.cos(t*1.73)*0.17+Math.sin(t*0.09)*0.24));
    if (!i) ctx.moveTo(0,y); else ctx.lineTo(i*w/60,y);
  }
  ctx.strokeStyle = "#b0b8b2"; ctx.stroke();
  if (fill) { ctx.lineTo(w,h); ctx.lineTo(0,h); ctx.closePath(); ctx.fillStyle="#929b9426"; ctx.fill(); }
}
function updateClock() {
  if (minimized || document.hidden) return;
  const t = new Date();
  const time = t.toLocaleTimeString([], {hour12:false});
  byId("clock").textContent = time;
  byId("panelTime").textContent = time;
  byId("panelDate").textContent = t.toLocaleDateString([], {weekday:"short",year:"numeric",month:"short",day:"numeric"});
  if (!reduced) sample++;
  if (typeof drawVoiceWave === "function" && voice) drawVoiceWave();
  else chart("wave",states.value === "Listening" || states.value === "Speaking" ? 1 : 0, sample,false);
  const events = byId("eventsChart"), bars = events.getContext("2d");
  events.width = events.clientWidth; events.height = events.clientHeight;
  while (eventTimes.length && eventTimes[0] < Date.now()-60000) eventTimes.shift();
  const buckets = Array(24).fill(0);
  for (const timestamp of eventTimes) buckets[Math.max(0,23-Math.floor((Date.now()-timestamp)/2500))]++;
  bars.fillStyle="#939d94";
  buckets.forEach((count,i)=>{
    const bar = Math.min(events.height,1+count*8);
    bars.fillRect(i*events.width/24,events.height-bar,events.width/24-2,bar);
  });

}
function setState(value) {
  if (value !== "Speaking" && value !== "Listening" && globe.setAmplitude) globe.setAmplitude(null);
  states.value=value; globe.update(value,reduced,gain);
  if (byId("mic") && !voice) {
    const listening = value === "Listening";
    if (byId("micText")) byId("micText").textContent = listening ? "Mic ON" : "Mic OFF";
    else byId("mic").textContent = listening ? "Mic ON" : "Mic OFF";
    byId("mic").setAttribute("aria-pressed",String(listening));
  }
  updateClock();
}
function cancelStream() { clearInterval(stream); stream = 0; }
function appendInlineMarkdown(parent, text) {
  const token = /(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\n]+\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\))/g;
  let last = 0, m;
  while ((m = token.exec(text)) !== null) {
    if (m.index > last) parent.append(document.createTextNode(text.slice(last, m.index)));
    const raw = m[0];
    if (raw.startsWith("`")) {
      const code = document.createElement("code");
      code.textContent = raw.slice(1, -1);
      parent.append(code);
    } else if (raw.startsWith("**") || raw.startsWith("__")) {
      const strong = document.createElement("strong");
      appendInlineMarkdown(strong, raw.slice(2, -2));
      parent.append(strong);
    } else if (raw.startsWith("*")) {
      const em = document.createElement("em");
      appendInlineMarkdown(em, raw.slice(1, -1));
      parent.append(em);
    } else if (raw.startsWith("[")) {
      const split = raw.indexOf("](");
      const span = document.createElement("span");
      span.className = "mdLink";
      span.textContent = raw.slice(1, split);
      span.title = raw.slice(split + 2, -1);
      parent.append(span);
    }
    last = token.lastIndex;
  }
  if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
}
function renderMarkdown(container, source) {
  container.replaceChildren();
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith("```")) {
      const lang = line.trim().slice(3).trim();
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      if (lang) code.dataset.lang = lang;
      code.textContent = codeLines.join("\n");
      pre.append(code);
      container.append(pre);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    if (/^\s*[-*_]{3,}\s*$/.test(line)) {
      container.append(document.createElement("hr"));
      i++;
      continue;
    }
    const heading = line.match(/^\s*(#{1,4})\s+(.+)$/);
    if (heading) {
      const h = document.createElement("h" + Math.min(4, Math.max(3, heading[1].length + 1)));
      appendInlineMarkdown(h, heading[2]);
      container.append(h);
      i++;
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const bq = document.createElement("blockquote");
      const qLines = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      appendInlineMarkdown(bq, qLines.join("\n"));
      container.append(bq);
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line)) {
      const ul = document.createElement("ul");
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineMarkdown(li, lines[i].replace(/^\s*[-*+]\s+/, ""));
        ul.append(li);
        i++;
      }
      container.append(ul);
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const ol = document.createElement("ol");
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineMarkdown(li, lines[i].replace(/^\s*\d+[.)]\s+/, ""));
        ol.append(li);
        i++;
      }
      container.append(ol);
      continue;
    }
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith("```") &&
      !/^\s*(?:#{1,4}\s+|[-*+]\s+|\d+[.)]\s+|>\s?|[-*_]{3,}\s*$)/.test(lines[i])
    ) {
      pLines.push(lines[i]);
      i++;
    }
    const p = document.createElement("p");
    appendInlineMarkdown(p, pLines.join("\n"));
    container.append(p);
  }
}
function appendMessage(author,text) {
  byId("chatEmpty")?.remove();
  const row=document.createElement("div"); row.className="msg";
  const label=document.createElement("em"); label.className="msgAuthor";
  label.textContent=author;
  const body=document.createElement("div"); body.className="msgBody";
  renderMarkdown(body, text);
  row.append(label,body); transcript.append(row);
  while (transcript.children.length>80) transcript.firstElementChild.remove();
  transcript.scrollTop=transcript.scrollHeight;
  return body;
}
function setModel(name) {
  model.value=name; byId("activeModel").textContent=name;
}
function submitCommand(text) {
  if (!text) return;
  if (typeof liveActive !== "undefined" && liveActive && typeof voice !== "undefined" && voice) {
    voice.sendLiveText(text);
    return;
  }
  cancelStream(); cancelLive(true); appendMessage("YOU",text);
  if (desktopCommand(text)) { setState("Thinking"); desktop.submit(text); return; }
  desktop.cancelTurn();
  if (providerState.active) { startLive(text); return; }
  setState("Thinking"); record("Simulated response requested");
  const reply=model.selectedIndex ? "Preview received. Ready." :
    "Your command reached the local HUD. This simulated response shows how DOT will stream a reply.";
  let count=0, content;
  stream=setInterval(()=>{
    if (!content) { content=appendMessage("DOT", ""); setState("Speaking"); }
    renderMarkdown(content, reply.slice(0,++count*3)); transcript.scrollTop=transcript.scrollHeight;
    if (count*3>=reply.length) { cancelStream(); setState("Idle"); byId("notice").textContent=reply; }
  },100);
}
byId("command").onsubmit = event => {
  event.preventDefault();
  const input=byId("input"), text=input.value.trim();
  if (!text) return;
  input.value=""; input.focus();
  submitCommand(text);
};
states.onchange=()=>{cancelStream();setState(states.value);};
byId("mic").onclick=()=>{cancelStream(); if (voice) voice.toggleMic(); else setState(states.value==="Listening"?"Idle":"Listening");};
byId("ptt").onpointerdown=e=>{ if (voice) { try { e.currentTarget.setPointerCapture(e.pointerId); } catch {} voice.startPtt(); } };
byId("ptt").onpointerup=()=>{ if (voice) voice.stopPtt(); };
byId("ptt").onpointercancel=()=>{ if (voice) voice.stopPtt(); };
if (byId("toolsToggle")) {
  byId("toolsToggle").onclick = () => {
    toolsEnabled = !toolsEnabled;
    byId("toolsToggle").setAttribute("aria-pressed", String(toolsEnabled));
    byId("toolsToggle").textContent = toolsEnabled ? "Tools ON" : "Tools OFF";
  };
}
byId("stop").onclick=()=>{desktop.stop();};
model.onchange=()=>{const option=model.selectedOptions[0]; providers.activate(option.dataset.provider || "",option.text);};
const tabs = ["Providers","Voice","Email","Permissions","Skills","Memory","Appearance","General","Logs"];
function settingsGroup(parent, title) {
  const group = document.createElement("fieldset");
  group.className = "settingsGroup";
  const legend = document.createElement("legend");
  legend.textContent = title;
  group.append(legend);
  parent.append(group);
  return group;
}
function applyAppearance(cfg) {
  reduced = Boolean(cfg.reduce_motion);
  accent = cfg.accent || "amber";
  gain = Number(cfg.intensity) || 1;
  compactMode = Boolean(cfg.compact_mode);
  document.body.dataset.accent = accent;
  document.body.classList.toggle("compact", compactMode);
  setState(states.value);
  if (byId("reduce")) byId("reduce").checked = reduced;
  if (byId("accentSel")) byId("accentSel").value = accent;
  if (byId("intensitySel")) byId("intensitySel").value = String(gain);
  if (byId("compactCheck")) byId("compactCheck").checked = compactMode;
}
function renderGeneralSettings(root) {
  shell.generalState(raw => {
    if (tab !== "General" || !root.isConnected) return;
    const state = JSON.parse(raw);
    root.replaceChildren();
    const form = document.createElement("form"); form.className = "providerForm";
    let group = settingsGroup(form, "Window behavior");
    function addField(caption, el) {
      const wrap = document.createElement("label"); wrap.append(caption, el); group.append(wrap); return el;
    }
    const pin = document.createElement("input"); pin.type = "checkbox"; pin.checked = state.always_on_top;
    addField("Always on top", pin);
    const tray = document.createElement("input"); tray.type = "checkbox"; tray.checked = state.close_to_tray;
    addField("Close button minimizes to system tray", tray);
    group = settingsGroup(form, "Global shortcuts");
    const stopHk = document.createElement("input"); stopHk.type = "text"; stopHk.value = state.stop_hotkey;
    addField("Emergency STOP shortcut (e.g. Ctrl+Alt+Esc)", stopHk);
    const pttHk = document.createElement("input"); pttHk.type = "text"; pttHk.value = state.ptt_hotkey;
    addField("Push-to-Talk shortcut (e.g. Ctrl+Alt+Space)", pttHk);
    const actions = document.createElement("div"); actions.className = "providerActions"; form.append(actions);
    const saveBtn = document.createElement("button"); saveBtn.type = "submit"; saveBtn.textContent = "Save general settings";
    const clearBtn = document.createElement("button"); clearBtn.type = "button"; clearBtn.textContent = "Clear conversation history";
    clearBtn.onclick = () => shell.clearHistory();
    actions.append(saveBtn, clearBtn);
    const status = document.createElement("p"); status.id = "generalStatus"; status.setAttribute("role", "status");
    const paths = document.createElement("details");
    const summary = document.createElement("summary"); summary.textContent = "Local data locations";
    const locations = document.createElement("dl");
    for (const [name,path] of Object.entries(state.paths)) {
      const key = document.createElement("dt"); key.textContent = name;
      const value = document.createElement("dd"); value.textContent = path;
      locations.append(key,value);
    }
    paths.append(summary,locations);
    root.append(form, status, paths);
    form.onsubmit = e => {
      e.preventDefault();
      shell.configureGeneral(JSON.stringify({
        always_on_top: pin.checked,
        close_to_tray: tray.checked,
        stop_hotkey: stopHk.value.trim(),
        ptt_hotkey: pttHk.value.trim()
      }));
    };
  });
}
function showTab(name) {
  const changed = tab !== name;
  tab=name;
  byId("sectionTitle").textContent = name;
  if (changed) byId("options").parentElement.scrollTop = 0;
  for (const button of byId("tabs").children) button.setAttribute("aria-current",String(button.textContent===tab));
  const options=byId("options"); options.replaceChildren();
  if (name === "Appearance") {
    const layout = document.createElement("div"); layout.className = "fieldGrid"; options.append(layout);
    const saveApp = patch => shell.setAppearance(JSON.stringify({
      reduce_motion: reduced, accent, intensity: gain, compact_mode: compactMode, ...patch
    }));
    const label=document.createElement("label"), check=document.createElement("input");
    check.type="checkbox"; check.checked=reduced; check.id="reduce";
    check.onchange=()=>saveApp({reduce_motion:check.checked});
    label.append(check,"Reduce motion"); layout.append(label);
    const speed=document.createElement("select"); speed.id="intensitySel";
    for (const [value,text] of [[0.5,"Low"],[1,"Normal"],[2,"High"]]) speed.add(new Option(text,value));
    speed.value=String(gain); speed.onchange=()=>saveApp({intensity:Number(speed.value)});
    const speedLabel=document.createElement("label"); speedLabel.append("Animation intensity",speed);
    const accentSel=document.createElement("select"); accentSel.id="accentSel";
    for (const [value,text] of [["amber","Amber"],["teal","Teal"],["ice","Ice"]]) accentSel.add(new Option(text,value));
    accentSel.value=accent; accentSel.onchange=()=>saveApp({accent:accentSel.value});
    const accentLabel=document.createElement("label"); accentLabel.append("Accent color",accentSel);
    const compactLabel=document.createElement("label"), compactCheck=document.createElement("input");
    compactCheck.type="checkbox"; compactCheck.checked=compactMode; compactCheck.id="compactCheck";
    compactCheck.onchange=()=>saveApp({compact_mode:compactCheck.checked});
    compactLabel.append(compactCheck,"Compact orb mode"); layout.append(compactLabel,accentLabel,speedLabel);
  } else if (name === "Providers") {
    renderProviderSettings(options);
  } else if (name === "Voice") {
    renderVoiceSettings(options);
  } else if (name === "Email") {
    renderEmailSettings(options);
  } else if (name === "Skills") {
    renderSkillsSettings(options);
  } else if (name === "Memory") {
    renderMemorySettings(options);
  } else if (name === "General") {
    renderGeneralSettings(options);
  } else if (name === "Permissions" || name === "Logs") {
    desktopSettings(name,options);
  }
}
for (const name of tabs) {
  const button=document.createElement("button"); button.textContent=name;
  button.onclick=()=>showTab(name); byId("tabs").append(button);
}
byId("tabs").onkeydown = event => {
  const index = tabs.indexOf(event.target.textContent);
  if (index < 0) return;
  const next = {ArrowRight:(index+1)%tabs.length, ArrowDown:(index+1)%tabs.length,
    ArrowLeft:(index+tabs.length-1)%tabs.length, ArrowUp:(index+tabs.length-1)%tabs.length,
    Home:0, End:tabs.length-1}[event.key];
  if (next === undefined) return;
  event.preventDefault();
  byId("tabs").children[next].focus();
  showTab(tabs[next]);
};
byId("settings").onclick=()=>{showTab(tab);byId("overlay").showModal();};
byId("dismiss").onclick=()=>byId("overlay").close();
setModel(model.value); setState("Idle"); if (typeof initDashboard === "function") initDashboard(); setInterval(updateClock,1000);
new QWebChannel(qt.webChannelTransport, channel => {
  shell=channel.objects.shell;
  connectProviders(channel.objects.providers);
  connectDesktop(channel.objects.desktop);
  if (channel.objects.memory && typeof connectMemory === "function") connectMemory(channel.objects.memory);
  connectVoice(channel.objects.voice);
  function motion(value) {
    reduced=value; setState(states.value);
    if (byId("reduce")) byId("reduce").checked=value;
  }
  motion(shell.reduced); shell.reducedChanged.connect(motion);
  shell.appearanceState(raw=>applyAppearance(JSON.parse(raw)));
  shell.appearanceChanged.connect(raw=>applyAppearance(JSON.parse(raw)));
  shell.generalChanged.connect(raw=>{
    const msg=JSON.parse(raw);
    if(byId("generalStatus"))byId("generalStatus").textContent=msg.status||"";
    if(msg.state&&byId("stop")){
      byId("stop").textContent=msg.stopRegistered?"■ STOP · "+msg.state.stop_hotkey:"■ STOP";
      byId("stop").title=msg.stopRegistered?"Global emergency stop":"Global shortcut unavailable. Use STOP.";
    }
  });
  shell.historyCleared.connect(()=>{
    cancelStream(); cancelLive(true); setState("Idle");
    transcript.replaceChildren();
    appendMessage("DOT","Conversation history cleared.");
  });
  shell.pausedChanged.connect(value=>{minimized=value;globe.pause(value);});
  shell.ready();
});
