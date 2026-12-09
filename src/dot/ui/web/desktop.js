"use strict";
let desktop, approvalId = "", toolsEnabled = true;
const cpuHistory = [], networkHistory = [];
function desktopCommand(text) {
  const t = text.trim();
  if (toolsEnabled && !providerState.active && /^open\s+\S/i.test(t)) return true;
  const appLaunch = /^(?:launch [\p{L}\p{N}_][\p{L}\p{N}_ .+()-]{0,79}|[\p{L}\p{M}\p{N}_ .+()-]{1,82} (?:open (?:pannu(?:nga)?|panu)|திற|திறக்கவும்|ஓபன் பண்ணு))[.!?]*$/iu;
  if (appLaunch.test(t) || /^(?:open (?:notepad|calculator|whatsapp)[.!?]?$|(?:list files in|open folder|create folder|read file) .+|(?:delete|recycle) .+)/i.test(t) || t.startsWith("/tool ") || t.startsWith("/do ")) return true;
  return Boolean(toolsEnabled && typeof providerState !== "undefined" && providerState.active);
}
function spark(id, history, value, maximum) {
  history.push(value);
  if (history.length>60) history.shift();
  const canvas=byId(id), ctx=canvas.getContext("2d");
  canvas.width=canvas.clientWidth; canvas.height=canvas.clientHeight;
  ctx.beginPath();
  history.forEach((n,i)=>{
    const x=(60-history.length+i)*canvas.width/60;
    const ratio=Math.min(1,Math.max(0,n/maximum));
    const y=canvas.height-2-(canvas.height-4)*ratio;
    if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y);
  });
  ctx.strokeStyle="#b0b8b2";ctx.stroke();
}
function renderApproval(raw) {
  let data;
  try { data = JSON.parse(raw); } catch { data = null; }
  const toolEl = byId("approvalTool"), warnEl = byId("approvalWarning"), details = byId("actionDetails");
  details.replaceChildren();
  if (!data || typeof data !== "object") {
    toolEl.textContent = "action";
    warnEl.hidden = true;
    warnEl.textContent = "";
    const row = document.createElement("div");
    row.className = "argRow argEmpty";
    row.textContent = String(raw || "Confirm action");
    details.append(row);
    return;
  }
  toolEl.textContent = data.tool || "tool";
  if (data.warning) {
    warnEl.textContent = data.warning;
    warnEl.hidden = false;
  } else {
    warnEl.textContent = "";
    warnEl.hidden = true;
  }
  const entries = Object.entries(data.arguments || {});
  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "argRow argEmpty";
    empty.textContent = "No arguments";
    details.append(empty);
    return;
  }
  for (const [key, val] of entries) {
    const row = document.createElement("div");
    row.className = "argRow";
    const k = document.createElement("span");
    k.className = "argKey";
    k.textContent = key;
    const v = document.createElement("code");
    v.className = "argVal";
    v.textContent = typeof val === "string" ? val : JSON.stringify(val, null, 2);
    row.append(k, v);
    details.append(row);
  }
}
function connectDesktop(bridge) {
  desktop=bridge;
  desktop.configuration(raw=>{
    const cfg=JSON.parse(raw);
    const registered=cfg.hotkey;
    const label=cfg.stopHotkey||"Ctrl+Alt+Esc";
    byId("stop").textContent=registered?"■ STOP · "+label:"■ STOP";
    byId("stop").title=registered?"Global emergency stop":"Global shortcut unavailable. Use STOP.";
    if(!registered)record("Global STOP shortcut unavailable");
    if(Array.isArray(cfg.history)&&cfg.history.length){
      transcript.replaceChildren();
      for(const msg of cfg.history)appendMessage(msg.author||msg.role,msg.content);
    }
    if(byId("permMode")&&cfg.policy&&cfg.policy.mode){
      byId("permMode").value=cfg.policy.mode;
    }
    if(byId("guiToggle")){
      const guiOn=Boolean(cfg.computerUse);
      byId("guiToggle").setAttribute("aria-pressed",String(guiOn));
      byId("guiToggle").textContent=guiOn?"GUI ON":"GUI OFF";
    }
  });
  if(byId("guiToggle")){
    byId("guiToggle").onclick=()=>{
      const next=byId("guiToggle").getAttribute("aria-pressed")!=="true";
      desktop.setComputerUse(next,msg=>{
        byId("guiToggle").setAttribute("aria-pressed",String(next));
        byId("guiToggle").textContent=next?"GUI ON":"GUI OFF";
        record(msg);
        if(byId("voiceBanner"))byId("voiceBanner").textContent=msg;
      });
    };
  }
  if(byId("permMode")){
    byId("permMode").onchange=()=>desktop.setAccessMode(byId("permMode").value,msg=>{
      record(msg);
      if(byId("voiceBanner"))byId("voiceBanner").textContent=msg;
    });
  }
  bridge.policyChanged.connect(mode=>{
    if(byId("permMode"))byId("permMode").value=mode;
    if(byId("policyMode"))byId("policyMode").value=mode;
  });
  bridge.snapshot.connect(raw=>{
    const {stats:s}=JSON.parse(raw);
    if(!minimized){
      byId("cpu").textContent=s.cpu.toFixed(0)+" %";
      byId("network").textContent=s.mbps.toFixed(2)+" Mbps";
      for(const name of ["memory","disk"]){
        const total=s[name+"Total"];
        byId(name).textContent=(s[name]/2**30).toFixed(1)+" / "+(total/2**30).toFixed(0)+" GiB";
        const meter=byId(name).closest(".metric").nextElementSibling;
        meter.max=total;meter.value=s[name];
      }
      spark("cpuChart",cpuHistory,s.cpu,100);
      spark("netChart",networkHistory,s.mbps,Math.max(1,s.mbps,...networkHistory));
    }
  });
  bridge.approval.connect((id,details)=>{
    approvalId=id;renderApproval(details);
    if(!byId("approval").open)byId("approval").showModal();
    byId("decline").focus();
  });
  bridge.dismiss.connect(id=>{
    if(approvalId===id){approvalId="";byId("approval").close();}
  });
  byId("approval").oncancel=e=>{e.preventDefault();bridge.decide(approvalId,false);};
  byId("decline").onclick=()=>bridge.decide(approvalId,false);
  byId("allow").onclick=()=>bridge.decide(approvalId,true);
  byId("abort").onclick=()=>bridge.stop();
  bridge.activity.connect((kind,text)=>{
    if(kind==="status")record(text);
    if(kind==="progress")appendMessage("DOT",text);
    if(kind==="result" || kind==="reminder"){
      appendMessage(kind==="result"?"DOT · Desktop":"Reminder",text);
    }
    if(kind==="idle"&&states.value!=="Speaking")setState(typeof voiceState!=="undefined"&&voiceState.listening?"Listening":"Idle");
    if(kind==="stop"){cancelStream();cancelLive(true);setState(typeof voiceState!=="undefined"&&voiceState.listening?"Listening":"Idle");record(text);}
  });
  if(bridge.emailFeedback){
    bridge.emailFeedback.connect((ok,msg)=>{
      if(tab==="Email"){
        const pane=byId("options");
        if(pane&&pane.isConnected){renderEmailSettings(pane,msg);return;}
      }
      if(byId("emailStatus"))byId("emailStatus").textContent=msg;
      record(msg);
    });
  }
}
function desktopSettings(name,root) {
  desktop.configuration(raw=>{
    if(tab!==name || !root.isConnected)return;
    const state=JSON.parse(raw);root.replaceChildren();
    if(name==="Logs"){
      const list=document.createElement("ol");
      let offset=0;
      const more=document.createElement("button"); more.textContent="Older actions";
      function appendRows(rows){
      for(const [timestamp,tool,args,result] of rows){
        const item=document.createElement("li");
        item.textContent=new Date(timestamp*1000).toLocaleString()+" · "+tool+" · "+args+" · "+result;
        list.append(item);
      }
      offset+=rows.length; more.hidden=rows.length<100;
      }
      appendRows(state.audit);
      more.onclick=()=>desktop.auditPage(offset,raw=>appendRows(JSON.parse(raw)));
      if(!list.children.length)list.textContent="No desktop actions recorded.";
      const session=document.createElement("p");session.textContent=activity.join(" · ");
      const eventsHeading=document.createElement("h3");eventsHeading.textContent="Application log (redacted events)";
      const eventsList=document.createElement("ul");eventsList.className="logEvents";
      root.append(session,list,more,eventsHeading,eventsList);
      if(shell&&shell.logEntries){
        shell.logEntries(rawEntries=>{
          const rows=JSON.parse(rawEntries);
          if(!rows.length){const li=document.createElement("li");li.textContent="No diagnostic events recorded.";eventsList.append(li);return;}
          for(const entry of rows){
            const li=document.createElement("li");
            li.textContent=`${entry.time} · ${entry.level} · ${entry.event}`;
            eventsList.append(li);
          }
        });
      }
      return;
    }
    const form=document.createElement("form");form.className="desktopPolicy";
    let group=settingsGroup(form,"File access");
    function field(title,control){
      const label=document.createElement("label");label.append(title,control);group.append(label);
    }
    const modeSel=document.createElement("select");
    modeSel.id="policyMode";
    for(const [val,label] of [
      ["scoped","Scoped folders (Allowed roots only)"],
      ["ask","Ask every time (All system drives, confirm each access)"],
      ["full","Full access (Critical system folders read-only; ask on write/delete)"]
    ]) modeSel.add(new Option(label,val));
    modeSel.value=state.policy.mode||"scoped";
    field("File & folder access mode",modeSel);
    const ask=document.createElement("input");ask.type="checkbox";ask.checked=state.policy.ask;
    field("Ask before every action",ask);
    const roots=document.createElement("textarea");roots.rows=3;roots.value=state.policy.roots.join("\n");
    field("Allowed working directories (Scoped mode) · one per line",roots);
    const selects={};
    const advanced=document.createElement("details"), summary=document.createElement("summary");
    summary.textContent="Per-tool permissions";advanced.append(summary);form.append(advanced);
    group=document.createElement("div");group.className="fieldGrid";advanced.append(group);
    for(const [tool,risk] of Object.entries(state.tools)){
      const select=document.createElement("select");
      select.add(new Option("Use mode default",""));
      for(const value of ["SAFE","CONFIRM","BLOCKED"].slice(risk==="SAFE"?0:1))select.add(new Option(value,value));
      const override=state.policy.overrides[tool];
      if(override==="SAFE" && risk!=="SAFE")select.add(new Option("SAFE","SAFE"));
      select.value=override||"";
      selects[tool]=select;field(tool,select);
    }
    const actions=document.createElement("div");actions.className="providerActions";form.append(actions);
    const save=document.createElement("button");save.type="submit";save.textContent="Save permissions";actions.append(save);
    const note=document.createElement("p");
    note.textContent="Python policy always protects DOT data/credentials and forces explicit approval before writing, moving, or deleting inside critical OS/Program/AppData folders even in Full Access mode.";
    const status=document.createElement("p");status.id="policyStatus";status.setAttribute("role","status");root.append(form,note,status);
    form.onsubmit=e=>{
      e.preventDefault();
      const overrides=Object.fromEntries(Object.entries(selects).filter(([,v])=>v.value).map(([k,v])=>[k,v.value]));
      bridgeSave({mode:modeSel.value,ask:ask.checked,roots:roots.value.split("\n").map(s=>s.trim()).filter(Boolean),overrides});
    };
    function bridgeSave(policy){desktop.configure(JSON.stringify(policy),message=>{if(byId("policyStatus"))byId("policyStatus").textContent=message;});}
  });
}
function renderEmailSettings(root, statusMsg = "") {
  desktop.emailState(raw => {
    if (tab !== "Email" || !root.isConnected) return;
    const data = JSON.parse(raw);
    root.replaceChildren();
    const form = document.createElement("form");
    form.className = "providerForm";
    root.append(form);

    let group = settingsGroup(form, "Gmail OAuth 2.0 Connection");
    const authBox = document.createElement("div");
    authBox.className = "authBox wideField";
    const authSummary = document.createElement("div");
    authSummary.className = "authSummary";
    const authBadge = document.createElement("span");
    authBadge.className = "memoryBadge";
    authBadge.textContent = data.status === "connected"
      ? "CONNECTED"
      : (data.status === "reauth_required" ? "SIGN-IN REQUIRED" : "DISCONNECTED");
    const authWho = document.createElement("strong");
    authWho.textContent = data.status === "connected"
      ? (data.email || "Gmail connected via OAuth 2.0")
      : "Sign in with Google to read, search, reply, and send Gmail";
    const authHint = document.createElement("small");
    authHint.textContent = data.status === "connected"
      ? "Tokens & OAuth client are encrypted locally via Windows DPAPI (%LOCALAPPDATA%\\DOT\\gmail-auth.bin)."
      : "Create a Desktop App OAuth Client ID in Google Cloud Console, save credentials below, and sign in via your browser.";
    authSummary.append(authBadge, authWho);

    const authBtns = document.createElement("div");
    authBtns.className = "providerActions";
    const signInBtn = document.createElement("button");
    signInBtn.type = "button";
    signInBtn.textContent = data.status === "connected" ? "Reconnect Gmail" : "Sign in with Google";
    signInBtn.disabled = !data.client_id;
    signInBtn.onclick = () => {
      if (byId("emailStatus")) byId("emailStatus").textContent = "Opening browser for Google sign-in…";
      desktop.gmailSignIn();
    };
    authBtns.append(signInBtn);

    if (data.status === "connected" || data.status === "reauth_required") {
      const testBtn = document.createElement("button");
      testBtn.type = "button";
      testBtn.textContent = "Send test email";
      testBtn.disabled = data.status !== "connected";
      testBtn.onclick = () => {
        if (byId("emailStatus")) byId("emailStatus").textContent = "Sending test email via Gmail API…";
        desktop.testEmail();
      };
      const signOutBtn = document.createElement("button");
      signOutBtn.type = "button";
      signOutBtn.textContent = "Disconnect";
      signOutBtn.onclick = () => desktop.gmailDisconnect(false);
      authBtns.append(testBtn, signOutBtn);
    } else {
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.textContent = "Cancel sign-in";
      cancelBtn.onclick = () => desktop.gmailCancelAuth();
      authBtns.append(cancelBtn);
    }

    authBox.append(authSummary, authHint, authBtns);
    group.append(authBox);

    group = settingsGroup(form, "Google Cloud OAuth Credentials (Local DPAPI Only)");
    function addField(caption, el) {
      const wrap = document.createElement("label");
      wrap.append(caption, el);
      group.append(wrap);
      return el;
    }

    const clientId = document.createElement("input");
    clientId.type = "text";
    clientId.autocomplete = "off";
    clientId.value = "";
    clientId.placeholder = data.client_id
      ? "Saved locally (DPAPI) · blank keeps saved Client ID"
      : "Paste Desktop app Client ID (*.apps.googleusercontent.com)";
    addField(data.client_id ? "Google Client ID (saved)" : "Google Client ID", clientId);

    const clientSecret = document.createElement("input");
    clientSecret.type = "password";
    clientSecret.autocomplete = "off";
    clientSecret.value = "";
    clientSecret.placeholder = data.has_secret
      ? "Saved locally (DPAPI) · blank keeps saved Secret"
      : "Paste Desktop app Client Secret";
    addField(data.has_secret ? "Google Client Secret (saved)" : "Google Client Secret", clientSecret);

    const actions = document.createElement("div");
    actions.className = "providerActions";
    form.append(actions);

    const saveBtn = document.createElement("button");
    saveBtn.type = "submit";
    saveBtn.textContent = "Save credentials";

    const jsonInput = document.createElement("input");
    jsonInput.type = "file";
    jsonInput.accept = ".json,application/json";
    jsonInput.hidden = true;
    jsonInput.onchange = () => {
      const file = jsonInput.files && jsonInput.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        desktop.importGmailCredentialsJson(String(reader.result || ""), msg => {
          jsonInput.value = "";
          renderEmailSettings(root, msg);
        });
      };
      reader.readAsText(file);
    };

    const importBtn = document.createElement("button");
    importBtn.type = "button";
    importBtn.textContent = "Import credentials.json";
    importBtn.onclick = () => jsonInput.click();

    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.textContent = "Clear credentials";
    clearBtn.disabled = !data.client_id && !data.has_secret && data.status === "disconnected";
    clearBtn.onclick = () => desktop.gmailDisconnect(true);

    actions.append(saveBtn, importBtn, clearBtn, jsonInput);

    const guide = document.createElement("details");
    const guideSummary = document.createElement("summary");
    guideSummary.textContent = "How to get a free Google Desktop OAuth Client ID";
    const guideSteps = document.createElement("p");
    guideSteps.textContent =
      "1. Open console.cloud.google.com and create/select a project. 2. Enable Gmail API. 3. Configure OAuth consent screen (External -> Testing) and add your Gmail under Test users. 4. Create Credentials -> OAuth client ID -> Desktop app, then paste Client ID & Client Secret (or import the downloaded JSON). Redirect URI uses automatic localhost loopback.";
    guide.append(guideSummary, guideSteps);

    const status = document.createElement("p");
    status.id = "emailStatus";
    status.setAttribute("role", "status");
    if (statusMsg) status.textContent = statusMsg;
    root.append(guide, status);

    form.onsubmit = e => {
      e.preventDefault();
      desktop.configureGmailAuth(clientId.value.trim(), clientSecret.value.trim(), msg => {
        clientId.value = "";
        clientSecret.value = "";
        renderEmailSettings(root, msg);
      });
    };
  });
}
