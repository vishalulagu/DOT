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
    network_tts: false,
    elevenlabs_model: "eleven_flash_v2_5",
    elevenlabs_voice_id: "",
    realtime_voice: true
  },
  devices: {inputs: [], outputs: []},
  models: {},
  voices: [],
  elevenlabsConfigured: false,
  elevenlabsModels: [
    {id: "eleven_v4_turbo", label: "Eleven v4 Turbo (low latency · 129 langs)"},
    {id: "eleven_v4", label: "Eleven v4 (flagship expressive · 129 langs)"},
    {id: "eleven_v3_conversational", label: "Eleven v3 Conversational (real-time · 74 langs)"},
    {id: "eleven_v3", label: "Eleven v3 (expressive · 74 langs)"},
    {id: "eleven_flash_v2_5", label: "Flash v2.5 (~75 ms · 32 langs)"},
    {id: "eleven_turbo_v2_5", label: "Turbo v2.5 (balanced · 32 langs)"},
    {id: "eleven_multilingual_v2", label: "Multilingual v2 (29 langs)"}
  ],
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
        : (voiceState.pttHotkey ? "Talk · " + voiceState.pttShortcut : "Hold to talk");
      ptt.setAttribute("aria-pressed", String(voiceState.pttActive));
    }
    const mic = byId("mic");
    if (mic) {
      if (byId("micText")) byId("micText").textContent = voiceState.listening ? "Mic ON" : "Mic OFF";
      else mic.textContent = voiceState.listening ? "Mic ON" : "Mic OFF";
      mic.setAttribute("aria-pressed", String(voiceState.listening));
    }
    if (byId("overlay").open && tab === "Voice") {
      byId("voiceForm")?.dispatchEvent(new Event("inventorychange"));
    }
  });
  bridge.stateChanged.connect(value => {
    if (value === "Idle" || value === "Thinking") {
      liveAmplitude = 0;
      if (globe.setAmplitude) globe.setAmplitude(null);
    }
    setState(value);
  });
  bridge.amplitudeChanged.connect(amp => {
    liveAmplitude = amp;
    if (globe.setAmplitude) globe.setAmplitude(amp);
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
  form.id = "voiceForm";
  form.className = "providerForm";
  root.append(form);
  let group = settingsGroup(form, "Audio devices");
  const devices = group;

  function addField(labelText, el) {
    const label = document.createElement("label");
    label.append(labelText, el);
    group.append(label);
    return el;
  }

  const inputSel = document.createElement("select");
  function selectSaved(select, value) {
    if (value && ![...select.options].some(option => option.value === value)) {
      select.add(new Option(value + " (unavailable)", value));
    }
    select.value = value;
  }
  inputSel.add(new Option("System default microphone", ""));
  for (const name of voiceState.devices.inputs) inputSel.add(new Option(name, name));
  selectSaved(inputSel, cfg.input_device);
  addField("Input device", inputSel);

  const outputSel = document.createElement("select");
  outputSel.add(new Option("System default speaker", ""));
  for (const name of voiceState.devices.outputs) outputSel.add(new Option(name, name));
  selectSaved(outputSel, cfg.output_device);
  addField("Output device", outputSel);

  group = settingsGroup(form, "Speech recognition");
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

  const recognition = group;
  group = settingsGroup(form, "Speech playback");
  const playback = group;
  const ttsEngineSel = document.createElement("select");
  for (const [val, txt] of [
    ["auto", "Auto (Piper → ElevenLabs → Edge → SAPI)"],
    ["elevenlabs", "ElevenLabs (real-time streaming)"],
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
  selectSaved(ttsVoiceSel, cfg.tts_voice);
  addField("TTS voice", ttsVoiceSel);

  group = settingsGroup(form, "ElevenLabs");
  const elevenLabs = group;
  const elModelSel = document.createElement("select");
  const elModels = (voiceState.elevenlabsModels && voiceState.elevenlabsModels.length)
    ? voiceState.elevenlabsModels
    : [
        {id: "eleven_v4_turbo", label: "Eleven v4 Turbo (low latency · 129 langs)"},
        {id: "eleven_v4", label: "Eleven v4 (flagship expressive · 129 langs)"},
        {id: "eleven_v3_conversational", label: "Eleven v3 Conversational (real-time · 74 langs)"},
        {id: "eleven_v3", label: "Eleven v3 (expressive · 74 langs)"},
        {id: "eleven_flash_v2_5", label: "Flash v2.5 (~75 ms · 32 langs)"},
        {id: "eleven_turbo_v2_5", label: "Turbo v2.5 (balanced · 32 langs)"},
        {id: "eleven_multilingual_v2", label: "Multilingual v2 (29 langs)"}
      ];
  for (const m of elModels) {
    elModelSel.add(new Option(m.label, m.id));
  }
  selectSaved(elModelSel, cfg.elevenlabs_model || "eleven_flash_v2_5");
  addField("ElevenLabs model", elModelSel);

  const elKeyInput = document.createElement("input");
  elKeyInput.type = "password";
  elKeyInput.autocomplete = "off";
  elKeyInput.placeholder = voiceState.elevenlabsConfigured
    ? "Saved in Windows Vault · blank keeps key"
    : "Enter ElevenLabs API key (xi-api-key)";
  addField(
    voiceState.elevenlabsConfigured ? "ElevenLabs API key (saved)" : "ElevenLabs API key",
    elKeyInput
  );

  const elVoiceIdInput = document.createElement("input");
  elVoiceIdInput.type = "text";
  elVoiceIdInput.autocomplete = "off";
  elVoiceIdInput.placeholder = "Optional · e.g. JBFqnCBsd6RMkjVDRZzb";
  elVoiceIdInput.value = cfg.elevenlabs_voice_id || "";
  addField("ElevenLabs Voice ID", elVoiceIdInput);

  group = playback;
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
  group = recognition;
  addField('Enable "Hey DOT" wake word', wakeCheck);
  group = playback;

  const ttsCheck = document.createElement("input");
  ttsCheck.type = "checkbox";
  ttsCheck.checked = cfg.tts_enabled;
  addField("Speak replies aloud (TTS)", ttsCheck);

  const netTtsCheck = document.createElement("input");
  netTtsCheck.type = "checkbox";
  netTtsCheck.checked = cfg.network_tts;
  addField("Allow network speech (ElevenLabs / Edge TTS)", netTtsCheck);

  const realtimeCheck = document.createElement("input");
  realtimeCheck.type = "checkbox";
  realtimeCheck.checked = cfg.realtime_voice !== false;
  addField("Real-time streaming voice chat (speak as AI replies)", realtimeCheck);

  ttsEngineSel.onchange = () => {
    if (ttsEngineSel.value === "elevenlabs" || ttsEngineSel.value === "edge") netTtsCheck.checked = true;
  };
  elKeyInput.oninput = () => {
    if (elKeyInput.value.trim()) netTtsCheck.checked = true;
  };

  const actions = document.createElement("div");
  actions.className = "providerActions";
  form.append(actions);

  const saveBtn = document.createElement("button");
  saveBtn.type = "submit";
  saveBtn.textContent = "Save voice settings";

  const fetchElBtn = document.createElement("button");
  fetchElBtn.type = "button";
  fetchElBtn.textContent = "Fetch ElevenLabs voices";
  fetchElBtn.onclick = () => voice.fetchElevenLabsVoices();

  const clearElBtn = document.createElement("button");
  clearElBtn.type = "button";
  clearElBtn.textContent = "Clear ElevenLabs key";
  clearElBtn.disabled = !voiceState.elevenlabsConfigured;
  clearElBtn.onclick = () => voice.clearElevenLabsKey(msg => { status.textContent = msg; });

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
  testBtn.onclick = () => voice.speak(langSel.value === "ta" ? "வணக்கம், நான் டாட்." : "DOT real-time voice output is ready.");

  for (const [parent, buttons] of [[devices,[refreshBtn]],[recognition,[dlBtn]],[elevenLabs,[fetchElBtn,clearElBtn]]]) {
    const row = document.createElement("div");
    row.className = "providerActions";
    row.append(...buttons);
    parent.append(row);
  }
  actions.append(saveBtn, testBtn);

  const note = document.createElement("p");
  note.textContent =
    (voiceState.wakeNote || "") + " Save voice settings before testing playback.";
  const status = document.createElement("p");
  status.id = "voiceStatus";
  status.setAttribute("role", "status");
  root.append(note, status);
  function refreshChoices(select, options) {
    const selected = select.value;
    if (options.length === select.length && options.every((o,i) =>
        o.value === select.options[i].value && o.text === select.options[i].text)) return;
    if (selected && !options.some(o => o.value === selected)) options.push(new Option(selected + " (unavailable)", selected));
    select.replaceChildren(...options);
    select.value = selected;
  }
  form.addEventListener("inventorychange", () => {
    refreshChoices(inputSel, [new Option("System default microphone",""), ...voiceState.devices.inputs.map(d => new Option(d,d))]);
    refreshChoices(outputSel, [new Option("System default speaker",""), ...voiceState.devices.outputs.map(d => new Option(d,d))]);
    refreshChoices(ttsVoiceSel, [new Option("Auto (match language)",""), ...voiceState.voices.map(v => new Option(v.label,v.id))]);
    if (voiceState.elevenlabsModels && voiceState.elevenlabsModels.length) {
      refreshChoices(elModelSel, voiceState.elevenlabsModels.map(m => new Option(m.label, m.id)));
    }
    for (const option of modelSel.options) option.text = option.value + (voiceState.models[option.value] ? " (cached offline)" : " (download needed)");
    clearElBtn.disabled = !voiceState.elevenlabsConfigured;
    elKeyInput.placeholder = voiceState.elevenlabsConfigured ? "Saved in Windows Vault · blank keeps key" : "Enter ElevenLabs API key";
    elKeyInput.parentElement.firstChild.textContent = voiceState.elevenlabsConfigured ? "ElevenLabs API key (saved)" : "ElevenLabs API key";
    note.textContent = (voiceState.wakeNote || "") + " Save voice settings before testing playback.";
  });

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
      network_tts: netTtsCheck.checked,
      elevenlabs_model: elModelSel.value,
      elevenlabs_voice_id: elVoiceIdInput.value.trim(),
      realtime_voice: realtimeCheck.checked
    };
    voice.configureWithKey(JSON.stringify(updated), elKeyInput.value, msg => {
      if (byId("voiceStatus")) byId("voiceStatus").textContent = msg;
      elKeyInput.value = "";
    });
  };
}
