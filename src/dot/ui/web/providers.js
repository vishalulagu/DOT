"use strict";
let providers, providerState = {providers:[], active:"", fallback:false};
let editing = "openai", turn = "", responseNode = null, sourceLabel = "", replyBuffer = "", speechBuf = "", speechStreaming = false, speechStarted = false;
const discovered = new Map();
function cancelLive(stopVoice = false) {
  if (turn) providers.stop();
  if (stopVoice && typeof voice !== "undefined" && voice) voice.bargeIn();
  turn = ""; responseNode = null; replyBuffer = ""; speechBuf = ""; speechStreaming = false; speechStarted = false;
}
function flushSpeechBuffer(force) {
  if (!speechStreaming || typeof voice === "undefined" || !voice) return;
  while (true) {
    const match = speechBuf.match(/^([\s\S]*?(?:[.!?](?=\s|$)|\n+))\s*/);
    if (match && match[1].trim().length >= 8) {
      voice.pushSpeechChunk(match[1].trim());
      speechBuf = speechBuf.slice(match[0].length);
      continue;
    }
    if (!force && speechBuf.length >= 120) {
      const cut = speechBuf.lastIndexOf(" ", 120);
      if (cut > 30) {
        voice.pushSpeechChunk(speechBuf.slice(0, cut).trim());
        speechBuf = speechBuf.slice(cut + 1);
        continue;
      }
    }
    break;
  }
  if (force && speechBuf.trim()) {
    voice.pushSpeechChunk(speechBuf.trim());
    speechBuf = "";
  }
}
function startLive(text) {
  turn = crypto.randomUUID(); responseNode = null; sourceLabel = ""; replyBuffer = ""; speechBuf = ""; speechStarted = false;
  speechStreaming = Boolean(
    typeof voice !== "undefined" &&
    voice &&
    typeof voiceState !== "undefined" &&
    voiceState.settings.tts_enabled &&
    voiceState.settings.realtime_voice
  );
  setState("Thinking"); providers.submit(turn,text);
}
function syncQuickSwitch() {
  const selected = providerState.providers.find(p=>p.id===providerState.active);
  const preview = new Option("Preview / Standard",""), compact = new Option("Preview / Compact","compact");
  const old = model.value;
  model.replaceChildren(preview,compact);
  for (const p of providerState.providers.filter(p=>p.enabled)) {
    const group=document.createElement("optgroup"); group.label=p.name;
    for (const name of new Set([p.model,...p.models,...(discovered.get(p.id)||[])])) {
      if (!name) continue;
      const option=new Option(name,JSON.stringify([p.id,name]));
      option.dataset.provider=p.id; group.append(option);
    }
    model.append(group);
  }
  model.value=selected?JSON.stringify([selected.id,selected.model]):old==="compact"?"compact":"";
  byId("activeModel").textContent=selected?selected.name+" / "+selected.model:model.selectedOptions[0].text;
  byId("modeHint").textContent=selected?"Provider chat":"Local simulation";
  document.querySelector(".online").textContent=selected?"Provider chat":"Local preview";
}
function connectProviders(bridge) {
  providers=bridge;
  bridge.updated.connect(raw=>{
    const firstLoad = !providerState.providers.length;
    providerState=JSON.parse(raw);
    if (firstLoad && providerState.active) editing=providerState.active;
    syncQuickSwitch();
    if (byId("overlay").open && tab==="Providers") showTab(tab);
  });
  bridge.feedback.connect((id,kind,value)=>{
    if (kind==="models") {
      discovered.set(id,JSON.parse(value)); syncQuickSwitch();
      if (id===editing && byId("availableModels")) populateModels(id);
      value=discovered.get(id).length+" model names loaded.";
    }
    if (editing==="new" && kind==="status" && id) {
      editing=id;
      if (tab==="Providers" && byId("overlay").open) showTab(tab);
    }
    if ((!id || id===editing) && byId("providerStatus")) byId("providerStatus").textContent=value;
    record(value);
  });
  bridge.streamed.connect((id,kind,value)=>{
    if (id!==turn) return;
    if (kind==="source") { sourceLabel=value; record("Reply from "+value); }
    if (kind==="text") {
      if (!responseNode) responseNode=appendMessage(sourceLabel,"");
      replyBuffer += value;
      renderMarkdown(responseNode, replyBuffer);
      if (speechStreaming) {
        if (!speechStarted) { speechStarted = true; voice.startSpeechStream(); }
        speechBuf += value;
        flushSpeechBuffer(false);
      }
      transcript.scrollTop=transcript.scrollHeight;
    }
    if (kind==="done" || kind==="error") {
      if (kind==="error") {
        appendMessage("DOT",value);
        if (speechStarted && typeof voice !== "undefined" && voice) voice.bargeIn();
      }
      byId("notice").textContent=kind==="error"?value:"Reply complete.";
      const spoken = kind === "done" ? replyBuffer : "";
      if (kind === "done" && speechStreaming && typeof voice !== "undefined" && voice) {
        if (!speechStarted && spoken.trim()) { speechStarted = true; voice.startSpeechStream(); }
        flushSpeechBuffer(true);
        voice.endSpeechStream();
      } else {
        setState("Idle");
        if (spoken && typeof voice !== "undefined" && voice) voice.speak(spoken);
      }
      turn=""; replyBuffer=""; speechBuf=""; speechStreaming=false; speechStarted=false;
    }
  });
  bridge.refresh();
}
function populateModels(id) {
  byId("availableModels").replaceChildren(...(discovered.get(id)||[]).map(name=>new Option(name,name)));
}
function renderProviderSettings(root) {
  const current=providerState.providers.find(p=>p.id===editing) ||
    {id:"new",name:"",url:"",model:"",models:[],enabled:false,temperature:null,max_tokens:1024};
  const form=document.createElement("form"); form.className="providerForm"; root.append(form);
  let group=settingsGroup(form,"Connection");
  function labelField(label,el) {
    const wrap=document.createElement("label"); wrap.append(label,el); group.append(wrap); return el;
  }
  function input(label,type,value) {
    const el=document.createElement("input"); el.type=type; el.autocomplete="off";
    if(type==="checkbox") el.checked=value; else el.value=value;
    return labelField(label,el);
  }
  const picker=document.createElement("select");
  for(const p of providerState.providers) picker.add(new Option(p.name,p.id));
  picker.add(new Option("+ Custom provider","new")); picker.value=current.id;
  picker.onchange=()=>{editing=picker.value;showTab("Providers");};
  labelField("Provider",picker);
  const custom=current.id==="new" || current.id.startsWith("custom-");
  const name=custom?input("Name","text",current.name):null;
  const url=custom?input("Base URL","url",current.url):null;
  const key=input("API key · blank keeps saved key","password","");
  const headers=custom?input("Extra headers · JSON, stored in vault","password",""):null;
  group=settingsGroup(form,"Model settings");
  const modelName=input("Model name","text",current.model);
  const suggestions=document.createElement("datalist"); suggestions.id="availableModels";
  modelName.setAttribute("list",suggestions.id); form.append(suggestions); populateModels(current.id);
  const more=input("Other model names · comma-separated","text",current.models.join(", "));
  const temperature=input("Temperature","number",current.temperature);
  temperature.placeholder="Provider default"; temperature.min=0;temperature.max=1;temperature.step=0.05;
  const tokens=input("Max output tokens","number",current.max_tokens);tokens.min=1;tokens.max=131072;
  group=settingsGroup(form,"Availability");
  const enabled=input("Enabled","checkbox",current.enabled);
  const active=input("Make active","checkbox",providerState.active===current.id);
  active.onchange=()=>{if(active.checked)enabled.checked=true;};
  const fallback=input("On network failure, send chat to next enabled provider","checkbox",providerState.fallback);
  fallback.parentElement.className="wideField";
  const actions=document.createElement("div");actions.className="providerActions";form.append(actions);
  for(const [caption,action] of [["Save","save"],["Fetch models","models"],["Test connection","test"]]) {
    const btn=document.createElement("button");btn.textContent=caption;
    btn.type=action==="save"?"submit":"button";
    if(action!=="save") {
      btn.disabled=current.id==="new";
      btn.onclick=()=>{status.textContent="Checking saved provider…";providers.inspect(current.id,action);};
    }
    actions.append(btn);
  }
  const status=document.createElement("p");status.id="providerStatus";status.setAttribute("role","status");
  status.textContent="Save changes before fetching models or testing. Test sends a short prompt.";
  root.append(status);
  form.onsubmit=e=>{
    e.preventDefault();
    const profile={...current,name:name?name.value.trim():current.name,url:url?url.value.trim():current.url,
      model:modelName.value.trim(),models:more.value.split(",").map(s=>s.trim()).filter(Boolean),
      temperature:temperature.value===""?null:Number(temperature.value),max_tokens:Number(tokens.value),enabled:enabled.checked};
    providers.configure(JSON.stringify(profile),key.value,headers?.value||"",active.checked,fallback.checked);
    key.value="";if(headers)headers.value="";
  };
}
