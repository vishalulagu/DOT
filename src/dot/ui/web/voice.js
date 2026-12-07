"use strict";
let voice, voiceState = {
  settings: {
    input_device: "",
    output_device: "",
    stt_model: "small",
    language: "auto",
    wake_word: false,
    tts_enabled: true,
    tts_engine: "auto",
    tts_voice: "",
    tts_speed: 1.0,
    network_tts: false
  },
  devices: {inputs: [], outputs: []},
  models: {},
  voices: [],
  pttHotkey: false,
  wakeAvailable: false,
  wakeNote: "",
  listening: false,
  pttActive: false
};
let liveAmplitude = 0;
const ampHistory = [];

function drawVoiceWave() {
  const el = byId("wave"), ctx = el.getContext("2d");
  const w = el.clientWidth, h = el.clientHeight;
  if (el.width !== w || el.height !== h) { el.width = w; el.height = h; }
  ctx.clearRect(0, 0, w, h);
  ampHistory.push(liveAmplitude);
  if (ampHistory.length > 24) ampHistory.shift();
  const mid = h / 2;
  ctx.strokeStyle = states.value === "Speaking" ? "#ffae56" : "#b0b8b2";
  ctx.beginPath();
  for (let i = 0; i < ampHistory.length; i++) {
    const x = (i / 23) * w;
    const amp = ampHistory[i] * (h * 0.44);
    const y = i % 2 === 0 ? mid - amp : mid + amp;
    if (i === 0) ctx.moveTo(x, mid);
    ctx.lineTo(x, y);
  }
  ctx.stroke();
}

function connectVoice(bridge) {
  voice = bridge;
  bridge.updated.connect(raw => {
    voiceState = JSON.parse(raw);
    const ptt = byId("ptt");
    if (ptt) {
      ptt.textContent = voiceState.pttActive
        ? "Release to send"
        : (voiceState.pttHotkey ? "Talk · Ctrl+Alt+Space" : "Hold to talk");
      ptt.setAttribute("aria-pressed", String(voiceState.pttActive));
    }
    const mic = byId("mic");
    if (mic) {
      if (byId("micText")) byId("micText").textContent = voiceState.listening ? "Mic ON" : "Mic OFF";
      else mic.textContent = voiceState.listening ? "Mic ON" : "Mic OFF";
      mic.setAttribute("aria-pressed", String(voiceState.listening));
    }
    if (byId("overlay").open && tab === "Voice") renderVoiceSettings(byId("options"));
  });
  bridge.stateChanged.connect(value => {
    setState(value);
  });
  bridge.amplitudeChanged.connect(amp => {
    liveAmplitude = amp;
    globe.update(states.value, reduced, gain, amp);
    if (!minimized && !document.hidden) drawVoiceWave();
  });
  bridge.transcriptReady.connect((text, lang) => {
    if (text && text.trim()) submitCommand(text.trim());
  });
  bridge.statusChanged.connect(msg => {
    record(msg);
    if (byId("voiceStatus")) byId("voiceStatus").textContent = msg;
    if (byId("voiceBanner")) byId("voiceBanner").textContent = msg;
    if (/not downloaded|denied|disconnected|unavailable|failed/i.test(msg)) {
      appendMessage("DOT · Voice", msg);
    }
  });
  bridge.refresh();
}

function renderVoiceSettings(root) {
  root.replaceChildren();
  const cfg = voiceState.settings;
  const form = document.createElement("form");
  form.className = "providerForm";
  root.append(form);

  function addField(labelText, el) {
    const label = document.createElement("label");
    label.append(labelText, el);
    form.append(label);
    return el;
  }

  const inputSel = document.createElement("select");
  inputSel.add(new Option("System default microphone", ""));
  for (const name of voiceState.devices.inputs) inputSel.add(new Option(name, name));
  inputSel.value = cfg.input_device;
  addField("Input device", inputSel);

  const outputSel = document.createElement("select");
  outputSel.add(new Option("System default speaker", ""));
  for (const name of voiceState.devices.outputs) outputSel.add(new Option(name, name));
  outputSel.value = cfg.output_device;
  addField("Output device", outputSel);

  const modelSel = document.createElement("select");
  for (const size of ["tiny", "base", "small", "medium", "large-v3-turbo"]) {
    const ready = voiceState.models[size] ? "cached offline" : "download needed";
    modelSel.add(new Option(`${size} (${ready})`, size));
  }
  modelSel.value = cfg.stt_model;
  addField("Whisper model (local)", modelSel);

  const langSel = document.createElement("select");
  for (const [val, txt] of [["auto", "Auto-detect"], ["en", "English"], ["ta", "Tamil"]]) {
    langSel.add(new Option(txt, val));
  }
  langSel.value = cfg.language;
  addField("Speech language", langSel);

  const ttsEngineSel = document.createElement("select");
  for (const [val, txt] of [
    ["auto", "Auto (Piper → Edge → SAPI)"],
    ["piper", "Piper (local offline)"],
    ["edge", "Edge TTS (network)"],
    ["pyttsx3", "Windows SAPI / pyttsx3 (offline)"]
  ]) {
    ttsEngineSel.add(new Option(txt, val));
  }
  ttsEngineSel.value = cfg.tts_engine;
  addField("TTS engine", ttsEngineSel);

  const ttsVoiceSel = document.createElement("select");
  ttsVoiceSel.add(new Option("Auto (match language)", ""));
  for (const v of voiceState.voices) {
    ttsVoiceSel.add(new Option(v.label, v.id));
  }
  ttsVoiceSel.value = cfg.tts_voice;
  addField("TTS voice", ttsVoiceSel);

  const speedInput = document.createElement("input");
  speedInput.type = "number";
  speedInput.min = "0.5";
  speedInput.max = "2.0";
  speedInput.step = "0.1";
  speedInput.value = String(cfg.tts_speed);
  addField("Speech speed", speedInput);

  const wakeCheck = document.createElement("input");
  wakeCheck.type = "checkbox";
  wakeCheck.checked = cfg.wake_word;
  addField('Enable "Hey DOT" wake word', wakeCheck);

  const ttsCheck = document.createElement("input");
  ttsCheck.type = "checkbox";
  ttsCheck.checked = cfg.tts_enabled;
  addField("Speak replies aloud (TTS)", ttsCheck);

  const netTtsCheck = document.createElement("input");
  netTtsCheck.type = "checkbox";
  netTtsCheck.checked = cfg.network_tts;
  addField("Allow network Edge TTS (Tamil & neural voices)", netTtsCheck);

  const actions = document.createElement("div");
  actions.className = "providerActions";
  form.append(actions);

  const saveBtn = document.createElement("button");
  saveBtn.type = "submit";
  saveBtn.textContent = "Save voice settings";

  const dlBtn = document.createElement("button");
  dlBtn.type = "button";
  dlBtn.textContent = "Download Whisper model";
  dlBtn.onclick = () => voice.downloadModel(modelSel.value);

  const refreshBtn = document.createElement("button");
  refreshBtn.type = "button";
  refreshBtn.textContent = "Refresh devices";
  refreshBtn.onclick = () => voice.refresh();

  const testBtn = document.createElement("button");
  testBtn.type = "button";
  testBtn.textContent = "Test voice";
  testBtn.onclick = () => voice.speak(langSel.value === "ta" ? "வணக்கம், நான் டாட்." : "DOT voice output is ready.");

  actions.append(saveBtn, dlBtn, refreshBtn, testBtn);

  const note = document.createElement("p");
  note.textContent =
    (voiceState.wakeNote || "") +
    " Initial Whisper setup downloads the selected model once to your local cache for offline STT. Piper voices live in %LOCALAPPDATA%\\DOT\\voices\\piper.";
  const status = document.createElement("p");
  status.id = "voiceStatus";
  status.setAttribute("role", "status");
  root.append(note, status);

  form.onsubmit = e => {
    e.preventDefault();
    const updated = {
      input_device: inputSel.value,
      output_device: outputSel.value,
      stt_model: modelSel.value,
      language: langSel.value,
      wake_word: wakeCheck.checked,
      tts_enabled: ttsCheck.checked,
      tts_engine: ttsEngineSel.value,
      tts_voice: ttsVoiceSel.value,
      tts_speed: Number(speedInput.value) || 1.0,
      network_tts: netTtsCheck.checked
    };
    voice.configure(JSON.stringify(updated), msg => { status.textContent = msg; });
  };
}
