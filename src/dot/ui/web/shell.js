"use strict";
const byId = id => document.getElementById(id);
const globe = createGlobe(byId("globe"));
const states = byId("state"), model = byId("model"), transcript = byId("transcript");
let shell, reduced = false, minimized = false, gain = 1, stream = 0, deadline = 0, remaining = 300;
let sample = 0, tab = "Providers";
const eventTimes = [Date.now()];
const activity = ["Preview initialized"];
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
  byId("clock").textContent = t.toLocaleTimeString([], {hour12:false});
  if (!reduced) sample++;
  byId("cpu").textContent = Math.round(22+8*Math.sin(sample*0.24))+" %";
  byId("network").textContent = (2.4+Math.sin(sample*0.24)).toFixed(1)+" Mbps";
  chart("cpuChart",0.87,sample,true); chart("netChart",0.69,sample+31,true);
  chart("wave",states.value === "Listening" || states.value === "Speaking" ? 1 : 0, sample,false);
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
  if (deadline) {
    remaining = Math.max(0, Math.ceil((deadline-Date.now())/1000));
    if (!remaining) { deadline=0; byId("timerToggle").textContent="Restart timer"; record("Preview timer finished"); }
  }
  byId("timer").textContent = [Math.floor(remaining/60),remaining%60].map(n=>String(n).padStart(2,"0")).join(":");
}
function setState(value) {
  states.value=value; globe.update(value,reduced,gain);
  const listening = value === "Listening";
  byId("mic").textContent = listening ? "Mic preview on" : "Mic off";
  byId("mic").setAttribute("aria-pressed",String(listening)); updateClock();
}
function cancelStream() { clearInterval(stream); stream = 0; }
function appendMessage(author,text) {
  const row=document.createElement("p"), label=document.createElement("em");
  label.textContent=author; const content=document.createTextNode(text);
  row.append(label,content); transcript.append(row);
  while (transcript.children.length>80) transcript.firstElementChild.remove();
  transcript.scrollTop=transcript.scrollHeight;
  return content;
}
function setModel(name) {
  model.value=name; byId("activeModel").textContent=name;
}
byId("command").onsubmit = event => {
  event.preventDefault();
  const input=byId("input"), text=input.value.trim();
  if (!text) return;
  cancelStream(); cancelLive(); appendMessage("YOU",text); input.value=""; input.focus();
  if (providerState.active) { startLive(text); return; }
  setState("Thinking"); record("Simulated response requested");
  const reply=model.selectedIndex ? "Preview received. Ready." :
    "Your command reached the local HUD. This simulated response shows how DOT will stream a reply.";
  let count=0, content;
  stream=setInterval(()=>{
    if (!content) { content=appendMessage("DOT", ""); setState("Speaking"); }
    content.textContent=reply.slice(0,++count*3); transcript.scrollTop=transcript.scrollHeight;
    if (count*3>=reply.length) { cancelStream(); setState("Idle"); byId("notice").textContent=reply; }
  },100);
};
states.onchange=()=>{cancelStream();setState(states.value);};
byId("mic").onclick=()=>{cancelStream();setState(states.value==="Listening"?"Idle":"Listening");};
byId("stop").onclick=()=>{cancelStream();cancelLive();setState("Idle");record("Stopped");};
model.onchange=()=>{const option=model.selectedOptions[0]; providers.activate(option.dataset.provider || "",option.text);};
byId("timerToggle").onclick=()=>{
  if (deadline) { updateClock(); deadline=0; }
  else { remaining ||= 300; deadline=Date.now()+remaining*1000; }
  byId("timerToggle").textContent=deadline?"Pause timer":"Resume timer"; updateClock();
};
const tabs = ["Providers","Voice","Permissions","Appearance","General","Logs"];
const descriptions = {
  Voice:"Mic preview drives the listening animation. Audio capture is offline.",
  Permissions:"Desktop actions are unavailable in this preview.",
  General:"System telemetry is simulated. Provider chat sends messages to your selected endpoint.",
};
function showTab(name) {
  tab=name;
  for (const button of byId("tabs").children) button.setAttribute("aria-current",String(button.textContent===tab));
  const options=byId("options"); options.replaceChildren();
  if (name === "Appearance") {
    const label=document.createElement("label"), check=document.createElement("input");
    check.type="checkbox"; check.checked=reduced; check.id="reduce";
    check.onchange=()=>shell.setReduced(check.checked);
    label.append(check," Reduce motion"); options.append(label);
    const speed=document.createElement("select");
    for (const [value,text] of [[0.5,"Low"],[1,"Normal"],[2,"High"]]) speed.add(new Option(text,value));
    speed.value=String(gain); speed.onchange=()=>{gain=Number(speed.value);setState(states.value);};
    const speedLabel=document.createElement("label"); speedLabel.append("Preview intensity ",speed); options.append(speedLabel);
  } else if (name === "Providers") {
    renderProviderSettings(options);
  } else if (name === "Logs") {
    for (const text of activity) { const row=document.createElement("p"); row.textContent=text; options.append(row); }
  } else options.textContent=descriptions[name];
}
for (const name of tabs) {
  const button=document.createElement("button"); button.textContent=name;
  button.onclick=()=>showTab(name); byId("tabs").append(button);
}
byId("settings").onclick=()=>{showTab(tab);byId("overlay").showModal();};
byId("dismiss").onclick=()=>byId("overlay").close();
setModel(model.value); setState("Idle"); setInterval(updateClock,1000);
new QWebChannel(qt.webChannelTransport, channel => {
  shell=channel.objects.shell;
  connectProviders(channel.objects.providers);
  function motion(value) {
    reduced=value; setState(states.value);
    if (byId("reduce")) byId("reduce").checked=value;
  }
  motion(shell.reduced); shell.reducedChanged.connect(motion);
  shell.pausedChanged.connect(value=>{minimized=value;globe.pause(value);});
  shell.ready();
});
