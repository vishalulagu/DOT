"use strict";
let desktop, approvalId = "", toolsEnabled = true;
const cpuHistory = [], networkHistory = [];
function desktopCommand(text) {
  const t = text.trim();
  if (/^(?:open (?:notepad|calculator)[.!?]?$|(?:list files in|open folder|create folder|read file) .+|(?:delete|recycle) .+)/i.test(t) || t.startsWith("/tool ") || t.startsWith("/do ")) return true;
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
  });
  if(byId("permMode")){
    byId("permMode").onchange=()=>desktop.setAccessMode(byId("permMode").value,msg=>{
      record(msg);
      if(byId("voiceBanner"))byId("voiceBanner").textContent=msg;
    });
  }
  bridge.policyChanged.connect(mode=>{
    if(byId("permMode"))byId("permMode").value=mode;
    if(byId("overlay").open && tab==="Permissions")desktopSettings("Permissions",byId("options"));
  });
  bridge.snapshot.connect(raw=>{
    const {stats:s,timers}=JSON.parse(raw);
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
    byId("timerName").textContent=timers.length?timers[0][0]+(timers.length>1?" (+"+(timers.length-1)+")":""):"No pending reminders";
    byId("timer").textContent=timers.length?Math.max(0,timers[0][1]-Math.floor(Date.now()/1000))+" s":"—";
  });
  bridge.approval.connect((id,details)=>{
    approvalId=id;byId("actionDetails").textContent=details;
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
    if(kind==="result" || kind==="reminder"){
      appendMessage(kind==="result"?"DOT · Desktop":"Reminder",text);
      if(typeof voice!=="undefined"&&voice&&text&&text.length<=400)voice.speak(text);
    }
    if(kind==="idle")setState("Idle");
    if(kind==="stop"){cancelStream();cancelLive();setState("Idle");record(text);}
  });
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
    function field(title,control){
      const label=document.createElement("label");label.append(title,control);form.append(label);
    }
    const modeSel=document.createElement("select");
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
    for(const [tool,risk] of Object.entries(state.tools)){
      const select=document.createElement("select");
      for(const value of ["SAFE","CONFIRM","BLOCKED"].slice(risk==="SAFE"?0:1))select.add(new Option(value,value));
      select.value=state.policy.overrides[tool]||risk;
      selects[tool]=select;field(tool,select);
    }
    const save=document.createElement("button");save.textContent="Save permissions";form.append(save);
    const note=document.createElement("p");
    note.textContent="Python policy always protects DOT data/credentials and forces explicit approval before writing, moving, or deleting inside critical OS/Program/AppData folders even in Full Access mode.";
    const status=document.createElement("p");status.setAttribute("role","status");form.append(status);root.append(note,form);
    form.onsubmit=e=>{
      e.preventDefault();
      const overrides=Object.fromEntries(Object.entries(selects).map(([k,v])=>[k,v.value]));
      bridgeSave({mode:modeSel.value,ask:ask.checked,roots:roots.value.split("\n").map(s=>s.trim()).filter(Boolean),overrides});
    };
    function bridgeSave(policy){desktop.configure(JSON.stringify(policy),message=>status.textContent=message);}
  });
}
