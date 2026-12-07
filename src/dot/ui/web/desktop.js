"use strict";
let desktop, approvalId = "";
const cpuHistory = [], networkHistory = [];
function desktopCommand(text) {
  return /^(?:open (?:notepad|calculator)[.!?]?$|list files in downloads[.!?]?$|(?:delete|recycle) .+)/i.test(text.trim()) || text.startsWith("/tool ") || text.startsWith("/do ");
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
    const ask=document.createElement("input");ask.type="checkbox";ask.checked=state.policy.ask;
    field("Ask before every action",ask);
    const roots=document.createElement("textarea");roots.rows=3;roots.value=state.policy.roots.join("\n");
    field("Allowed working directories · one per line",roots);
    const selects={};
    for(const [tool,risk] of Object.entries(state.tools)){
      const select=document.createElement("select");
      for(const value of ["SAFE","CONFIRM","BLOCKED"].slice(risk==="SAFE"?0:1))select.add(new Option(value,value));
      select.value=state.policy.overrides[tool]||risk;
      selects[tool]=select;field(tool,select);
    }
    const save=document.createElement("button");save.textContent="Save permissions";form.append(save);
    const status=document.createElement("p");status.setAttribute("role","status");form.append(status);root.append(form);
    form.onsubmit=e=>{
      e.preventDefault();
      const overrides=Object.fromEntries(Object.entries(selects).map(([k,v])=>[k,v.value]));
      bridgeSave({ask:ask.checked,roots:roots.value.split("\n").map(s=>s.trim()).filter(Boolean),overrides});
    };
    function bridgeSave(policy){desktop.configure(JSON.stringify(policy),message=>status.textContent=message);}
  });
}
