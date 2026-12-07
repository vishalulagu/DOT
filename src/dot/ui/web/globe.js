// Orthographic projection keeps the instrument usable on software-rendered Qt sessions.
function createGlobe(canvas) {

  const rad = Math.PI / 180;
  function surface(lat, lon, radius = 1) {
    const phi = lat * rad, lambda = lon * rad;
    return new THREE.Vector3(Math.cos(phi) * Math.sin(lambda), Math.sin(phi),
      Math.cos(phi) * Math.cos(lambda)).multiplyScalar(radius);
  }
  const land = [];
  for (let i = 0; i < landCoordinates.length; i += 2)
    land.push(surface(landCoordinates[i], landCoordinates[i + 1]));
  const grid = [];
  for (let lat = -75; lat <= 75; lat += 15) {
    const line = [];
    for (let lon = -180; lon <= 180; lon += 3) line.push(surface(lat, lon));
    grid.push(line);
  }
  for (let lon = -180; lon < 180; lon += 20) {
    const line = [];
    for (let lat = -90; lat <= 90; lat += 3) line.push(surface(lat, lon));
    grid.push(line);
  }
  const hubs = [[13,80],[35,140],[50,8],[1,104],[25,55]];
  const spikes = hubs.flatMap(([lat,lon], h) => Array.from({length: h === 0 ? 38 : 10}, (_,i) => {
    const p = surface(lat + Math.sin(i*2.4)*Math.sqrt(i), lon + Math.cos(i*2.4)*Math.sqrt(i));
    return [p, p.clone().multiplyScalar(1.035 + (i%9)*0.016)];
  }));
  const arcs = hubs.slice(1).map(([lat,lon]) => Array.from({length: 65}, (_,i) =>
    surface(...hubs[0]).lerp(surface(lat,lon), i/64).normalize()
      .multiplyScalar(1 + 0.12*Math.sin(Math.PI*i/64))));
  const gpu = globeRenderer(canvas,land,grid,arcs,spikes);
  const ctx = gpu ? null : canvas.getContext("2d");
  let angle = -45 * rad, last = 0, frame = 0, phase = 0;
  let state = "Idle", reduced = false, paused = false, intensity = 1;
  const matrix = new THREE.Matrix4(), rotation = new THREE.Euler();
  let width = 0, height = 0;
  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (gpu) { gpu.resize(width,height); schedule(); return; }
    const dpr = Math.min(devicePixelRatio, 1.5);
    canvas.width = Math.round(width*dpr);
    canvas.height = Math.round(height*dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    schedule();
  }
  function schedule() {
    if (!frame && !paused && !document.hidden) frame = requestAnimationFrame(draw);
  }
  function draw(now) {
    frame = 0;
    if (paused || document.hidden) return;
    const dt = last ? Math.min((now-last)/1000,0.05) : 0;
    last = now;
    if (!reduced) {
      phase += dt * intensity;
      angle += dt * (state === "Thinking" ? 0.22 : 0.033) * intensity;
    }
    const amplitude = reduced ? 0 : (0.5 + 0.5*Math.sin(phase*8)*Math.cos(phase*3));
    if (gpu) {
      gpu.draw(angle,phase,amplitude,state);
      if (!reduced) schedule();
      return;
    }
    const radius = Math.min(width*0.425,height*0.421) *
      (state === "Listening" ? 1+0.024*amplitude : 1);
    const cx = width/2, cy = height/2;
    ctx.clearRect(0,0,width,height);
    const m = matrix.makeRotationFromEuler(rotation.set(0.21,angle,-0.09,"ZXY")).elements;
    const x = p => cx+radius*(m[0]*p.x+m[4]*p.y+m[8]*p.z);
    const y = p => cy-radius*(m[1]*p.x+m[5]*p.y+m[9]*p.z);
    const z = p => m[2]*p.x+m[6]*p.y+m[10]*p.z;
    ctx.fillStyle = "#090c0c";
    ctx.beginPath(); ctx.arc(cx,cy,radius,0,Math.PI*2); ctx.fill();
    ctx.strokeStyle = "#3b4040"; ctx.lineWidth = 0.7; ctx.stroke();
    function lines(paths, color) {
      ctx.beginPath();
      for (const path of paths) {
        let pen = false;
        for (const p of path) {
          if (z(p)<0) { pen=false; continue; }
          if (pen) ctx.lineTo(x(p),y(p)); else ctx.moveTo(x(p),y(p));
          pen = true;
        }
      }
      ctx.strokeStyle = color; ctx.stroke();
    }
    lines(grid,"#383d3d");
    ctx.fillStyle = "#bac0bb";
    const size = Math.max(0.85,radius*0.0068);
    for (const p of land) if (z(p)>0) ctx.fillRect(Math.round(x(p)),Math.round(y(p)),size,size);
    lines(arcs,"#9e5142");
    ctx.lineWidth = state === "Speaking" ? 1+amplitude : 1;
    for (const [p,tip] of spikes) {
      if (z(p)<0) continue;
      const gain = state === "Speaking" ? 1+amplitude*2 : 1;
      ctx.strokeStyle = "#e6a147"; ctx.beginPath(); ctx.moveTo(x(p),y(p));
      ctx.lineTo(x(p)+(x(tip)-x(p))*gain,y(p)+(y(tip)-y(p))*gain); ctx.stroke();
    }
    if (state === "Thinking") {
      ctx.strokeStyle="#b97a41"; ctx.beginPath();
      ctx.ellipse(cx,cy,radius*1.12,radius*0.32,phase*0.7,0,Math.PI*2); ctx.stroke();
    }
    if (!reduced) schedule();
  }
  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange",schedule);
  return {
    update(next, motion, gain) { state=next; reduced=motion; intensity=gain; schedule(); },
    pause(value) {
      paused=value; cancelAnimationFrame(frame); frame=0; last=0; schedule();
    },
  };
}
