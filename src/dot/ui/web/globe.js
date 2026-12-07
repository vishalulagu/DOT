// Smooth 60fps multi-layer counter-rotating HUD core with offscreen layer caching.
function createGlobe(canvas) {
  const ctx = canvas.getContext("2d");
  let last = 0, frame = 0;
  let rot1 = 0, rot2 = 0, rot3 = 0, rot4 = 0, rot5 = 0, rotHex = 0, phase = 0;
  let state = "Idle", reduced = false, paused = false, intensity = 1;
  let targetAmp = null, smoothAmp = 0.25, smoothSpeed = 1.0;
  let width = 0, height = 0, dpr = 1;
  let cachedAccent = "", cachedCpu = "";
  let layers = null;

  function readAccent() {
    return getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#ffae56";
  }

  function makeLayer(size) {
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(size * dpr));
    c.height = Math.max(1, Math.round(size * dpr));
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    return {canvas: c, ctx: g, size};
  }

  function drawCurvedText(g, text, cx, cy, r, centerAngle, font, color, inward = false) {
    g.save();
    g.font = font;
    g.fillStyle = color;
    g.textAlign = "center";
    g.textBaseline = "middle";
    const totalWidth = g.measureText(text).width * 1.12;
    const totalAngle = totalWidth / Math.max(1, r);
    let cursor = centerAngle - (inward ? -totalAngle / 2 : totalAngle / 2);
    for (const ch of text) {
      const cw = (g.measureText(ch).width * 1.12) / Math.max(1, r);
      const a = cursor + (inward ? -cw / 2 : cw / 2);
      g.save();
      g.translate(cx + r * Math.cos(a), cy + r * Math.sin(a));
      g.rotate(a + (inward ? -Math.PI / 2 : Math.PI / 2));
      g.fillText(ch, 0, 0);
      g.restore();
      cursor += inward ? -cw : cw;
    }
    g.restore();
  }

  function buildLayers(R, accent, cpuLabel) {
    const box = Math.ceil(R * 2.24);
    const half = box / 2;
    const cyan = "#4fb4d1";

    // Static backing + Left wing frame
    const bg = makeLayer(box);
    const b = bg.ctx;
    b.fillStyle = "#06090a";
    b.beginPath(); b.arc(half, half, R * 0.94, 0, Math.PI * 2); b.fill();

    const wStart = Math.PI * 0.77, wEnd = Math.PI * 1.22;
    b.beginPath();
    b.arc(half, half, R * 1.01, wStart, wEnd);
    b.arc(half, half, R * 0.76, wEnd, wStart, true);
    b.closePath();
    b.fillStyle = "rgba(22, 28, 30, 0.52)"; b.fill();
    b.strokeStyle = "#7a8486"; b.lineWidth = 1.0; b.stroke();
    drawCurvedText(b, "DOT DIAGNOSTICS", half, half, R * 0.96, (wStart + wEnd) / 2,
      `600 ${Math.max(8, Math.round(R * 0.044))}px Rajdhani,sans-serif`, "#d3dada", false);

    // Layer 1: Outer compass bezel (slow full-360 subtle ticks + N + CPU CORE)
    const bezel = makeLayer(box);
    const bz = bezel.ctx;
    const bStart = -Math.PI * 0.78, bEnd = Math.PI * 0.14;
    bz.beginPath();
    bz.arc(half, half, R * 1.06, bStart, bEnd);
    bz.arc(half, half, R * 0.91, bEnd, bStart, true);
    bz.closePath();
    bz.fillStyle = "rgba(38, 44, 46, 0.42)"; bz.fill();
    bz.strokeStyle = "#cfd6d5"; bz.lineWidth = 1.2;
    bz.beginPath(); bz.arc(half, half, R * 1.06, bStart, bEnd); bz.stroke();
    bz.strokeStyle = "#6c7678"; bz.lineWidth = 1.0;
    bz.beginPath(); bz.arc(half, half, R * 0.91, bStart, bEnd); bz.stroke();
    for (let i = 0; i <= 64; i++) {
      const a = bStart + ((bEnd - bStart) * i) / 64;
      const major = i % 8 === 0;
      bz.strokeStyle = major ? "#e3e8e6" : "#6c7678";
      bz.lineWidth = major ? 1.3 : 0.8;
      const r0 = major ? R * 0.91 : R * 1.015;
      bz.beginPath();
      bz.moveTo(half + r0 * Math.cos(a), half + r0 * Math.sin(a));
      bz.lineTo(half + R * 1.06 * Math.cos(a), half + R * 1.06 * Math.sin(a));
      bz.stroke();
    }
    drawCurvedText(bz, "N", half, half, R * 0.985, -Math.PI * 0.5,
      `700 ${Math.max(10, Math.round(R * 0.068))}px Rajdhani,sans-serif`, "#eef2ef");

    // Layer 2: Heavy structural plates
    const platesLayer = makeLayer(box);
    const pl = platesLayer.ctx;
    for (const [s, span, col, lw] of [
      [-0.35, 1.05, "#8e9799", 10],
      [1.22, 0.85, "#3a4245", 12],
      [2.32, 1.45, "#a6afb0", 9],
      [4.12, 1.35, "#31383b", 11],
    ]) {
      pl.strokeStyle = col;
      pl.lineWidth = Math.max(4, (R * lw) / 140);
      pl.beginPath();
      pl.arc(half, half, R * 0.86, s, s + span);
      pl.stroke();
    }

    // Layer 3: 144 micro-ticks + spline callouts (batched!)
    const ticksLayer = makeLayer(box);
    const tk = ticksLayer.ctx;
    tk.strokeStyle = "#3f4749"; tk.lineWidth = 0.7;
    tk.beginPath();
    for (let i = 0; i < 144; i++) {
      if (i % 6 === 0) continue;
      const a = (i / 144) * Math.PI * 2;
      tk.moveTo(half + R * 0.68 * Math.cos(a), half + R * 0.68 * Math.sin(a));
      tk.lineTo(half + R * 0.712 * Math.cos(a), half + R * 0.712 * Math.sin(a));
    }
    tk.stroke();
    tk.strokeStyle = "#8e989a"; tk.lineWidth = 1.1;
    tk.beginPath();
    for (let i = 0; i < 144; i += 6) {
      const a = (i / 144) * Math.PI * 2;
      tk.moveTo(half + R * 0.68 * Math.cos(a), half + R * 0.68 * Math.sin(a));
      tk.lineTo(half + R * 0.712 * Math.cos(a), half + R * 0.712 * Math.sin(a));
    }
    tk.stroke();

    tk.strokeStyle = "rgba(182, 194, 196, 0.38)"; tk.lineWidth = 0.85;
    tk.beginPath();
    for (let i = 0; i < 52; i += 5) {
      const a = -Math.PI * 0.44 + (Math.PI * 1.16 * i) / 51;
      const innerA = a - 0.38;
      tk.moveTo(half + R * 0.36 * Math.cos(innerA), half + R * 0.36 * Math.sin(innerA));
      tk.quadraticCurveTo(
        half + R * 0.56 * Math.cos(a - 0.15), half + R * 0.56 * Math.sin(a - 0.15),
        half + R * 0.72 * Math.cos(a), half + R * 0.72 * Math.sin(a)
      );
    }
    tk.stroke();
    tk.fillStyle = "#e3e8e6";
    for (let i = 0; i < 52; i += 5) {
      const a = -Math.PI * 0.44 + (Math.PI * 1.16 * i) / 51;
      tk.beginPath();
      tk.arc(half + R * 0.72 * Math.cos(a), half + R * 0.72 * Math.sin(a), Math.max(1.4, R * 0.009), 0, Math.PI * 2);
      tk.fill();
    }

    // Layer 4: Inner numeric gauge (0..360)
    const gaugeLayer = makeLayer(box);
    const gg = gaugeLayer.ctx;
    gg.strokeStyle = "#525b5d"; gg.lineWidth = 1.1;
    gg.beginPath(); gg.arc(half, half, R * 0.525, Math.PI * 1.12, Math.PI * 1.98); gg.stroke();
    gg.strokeStyle = accent; gg.lineWidth = 1.8;
    gg.beginPath(); gg.arc(half, half, R * 0.505, -Math.PI * 0.42, Math.PI * 0.08); gg.stroke();
    const numFont = `600 ${Math.max(7, Math.round(R * 0.04))}px Share,monospace`;
    for (const [label, baseA] of [
      ["360", -2.35], ["240", -2.05], ["120", -1.78], ["0", -1.52], ["20", -1.22], ["40", -0.94], ["60", -0.66],
    ]) {
      drawCurvedText(gg, label, half, half, R * 0.57, baseA, numFont, "#bcc4c4");
    }

    // Layer 5: Sector tabs ("VOICE ENGINE", "FILE POLICY")
    const tabsLayer = makeLayer(box);
    const tb = tabsLayer.ctx;
    function drawSectorTab(rIn, rOut, a0, a1, label, bgCol, borderCol) {
      tb.beginPath();
      tb.arc(half, half, rOut, a0, a1);
      tb.arc(half, half, rIn, a1, a0, true);
      tb.closePath();
      tb.fillStyle = bgCol; tb.fill();
      tb.strokeStyle = borderCol; tb.lineWidth = 1.0; tb.stroke();
      drawCurvedText(tb, label, half, half, (rIn + rOut) * 0.5, (a0 + a1) * 0.5,
        `600 ${Math.max(7, Math.round(R * 0.038))}px Rajdhani,sans-serif`, "#e3e8e6");
    }
    drawSectorTab(R * 0.34, R * 0.455, -0.78, 0.24, "VOICE ENGINE", "rgba(74, 82, 85, 0.52)", "#8e989a");
    drawSectorTab(R * 0.34, R * 0.435, 0.32, 1.38, "FILE POLICY", "rgba(52, 60, 62, 0.52)", "#737d80");

    // Layer 6: Tri-sector reactor core (VOICE / TOOLS / MODEL)
    const coreLayer = makeLayer(box);
    const cr = coreLayer.ctx;
    cr.strokeStyle = "#8a9496"; cr.lineWidth = 2.0;
    cr.beginPath(); cr.arc(half, half, R * 0.295, 0, Math.PI * 2); cr.stroke();
    cr.strokeStyle = accent; cr.lineWidth = 2.2;
    cr.beginPath(); cr.arc(half, half, R * 0.315, -0.5, 0.55); cr.stroke();
    cr.beginPath(); cr.arc(half, half, R * 0.315, Math.PI - 0.5, Math.PI + 0.55); cr.stroke();
    cr.fillStyle = "#0b0f10";
    cr.beginPath(); cr.arc(half, half, R * 0.255, 0, Math.PI * 2); cr.fill();
    cr.strokeStyle = "#cfd6d5"; cr.lineWidth = 1.3; cr.stroke();
    cr.strokeStyle = "#9da7a9"; cr.lineWidth = 1.5;
    cr.beginPath();
    for (const sa of [-Math.PI / 6, Math.PI / 2, (7 * Math.PI) / 6]) {
      cr.moveTo(half + R * 0.068 * Math.cos(sa), half + R * 0.068 * Math.sin(sa));
      cr.lineTo(half + R * 0.252 * Math.cos(sa), half + R * 0.252 * Math.sin(sa));
    }
    cr.stroke();
    const coreFont = `600 ${Math.max(7, Math.round(R * 0.036))}px Rajdhani,sans-serif`;
    for (const [label, ca] of [["VOICE", -Math.PI / 2], ["TOOLS", Math.PI / 6], ["MODEL", (5 * Math.PI) / 6]]) {
      drawCurvedText(cr, label, half, half, R * 0.175, ca, coreFont, "#dce2e0");
    }

    cachedAccent = accent;
    cachedCpu = cpuLabel;
    return {R, half, box, cyan, bg, bezel, platesLayer, ticksLayer, gaugeLayer, tabsLayer, coreLayer};
  }

  function blitRotated(layer, cx, cy, rot) {
    ctx.save();
    ctx.translate(cx, cy);
    if (rot) ctx.rotate(rot);
    ctx.drawImage(layer.canvas, -layer.size / 2, -layer.size / 2, layer.size, layer.size);
    ctx.restore();
  }

  function drawHexBadge(x, y, size, kind, spin, accent) {
    ctx.save();
    ctx.translate(x, y);
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = (i * Math.PI) / 3 - Math.PI / 6;
      const px = size * Math.cos(a), py = size * Math.sin(a);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fillStyle = "#0e1214"; ctx.fill();
    ctx.strokeStyle = "#9aa4a6"; ctx.lineWidth = 1.4; ctx.stroke();

    ctx.rotate(spin);
    if (kind === 0) {
      ctx.strokeStyle = "#e3e8e6"; ctx.lineWidth = 2.0;
      ctx.beginPath(); ctx.arc(0, 0, size * 0.46, 0.2, Math.PI * 1.6); ctx.stroke();
      ctx.strokeStyle = "#8a9496"; ctx.lineWidth = 1.3;
      ctx.beginPath(); ctx.arc(0, 0, size * 0.31, -0.5, Math.PI * 1.1); ctx.stroke();
      ctx.fillStyle = "#e3e8e6";
      ctx.beginPath(); ctx.arc(0, 0, size * 0.14, 0, Math.PI * 2); ctx.fill();
    } else if (kind === 1) {
      ctx.fillStyle = accent;
      for (let i = 0; i < 4; i++) {
        ctx.save();
        ctx.rotate((i * Math.PI) / 2);
        ctx.beginPath();
        ctx.moveTo(0, -size * 0.56);
        ctx.lineTo(size * 0.14, -size * 0.22);
        ctx.lineTo(-size * 0.14, -size * 0.22);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      }
      ctx.strokeStyle = "#e3e8e6"; ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.arc(0, 0, size * 0.24, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = "#0e1214";
      ctx.beginPath(); ctx.arc(0, 0, size * 0.11, 0, Math.PI * 2); ctx.fill();
    } else {
      ctx.strokeStyle = "#b8c2c4"; ctx.lineWidth = 1.2;
      ctx.beginPath();
      for (let i = 0; i < 4; i++) {
        const a = (i * Math.PI) / 2 + Math.PI / 4;
        ctx.moveTo(size * 0.16 * Math.cos(a), size * 0.16 * Math.sin(a));
        ctx.lineTo(size * 0.48 * Math.cos(a), size * 0.48 * Math.sin(a));
      }
      ctx.stroke();
      ctx.fillStyle = "#e3e8e6";
      for (let i = 0; i < 4; i++) {
        const a = (i * Math.PI) / 2 + Math.PI / 4;
        ctx.beginPath();
        ctx.arc(size * 0.5 * Math.cos(a), size * 0.5 * Math.sin(a), size * 0.08, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = "#54b8d4";
      ctx.beginPath(); ctx.arc(0, 0, size * 0.12, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }

  function resize() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (w === width && h === height && layers) return;
    width = w; height = h;
    dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    layers = null;
    schedule();
  }

  function schedule() {
    if (!frame && !paused && !document.hidden) frame = requestAnimationFrame(draw);
  }

  function draw(now) {
    frame = 0;
    if (paused || document.hidden) return;
    const dt = last ? Math.min((now - last) / 1000, 0.05) : 0.016;
    last = now;

    const targetSpeed = state === "Thinking" ? 2.4 : state === "Speaking" ? 1.75 : state === "Listening" ? 1.4 : 1.0;
    smoothSpeed += (targetSpeed - smoothSpeed) * Math.min(1, dt * 6);

    if (!reduced) {
      const step = dt * 0.34 * intensity * smoothSpeed;
      phase += dt * intensity;
      // Monotonic unbounded angle integration: zero modulo wrap jumps.
      rot1 -= step * 0.42;
      rot2 += step * 0.65;
      rot3 -= step * 0.22;
      rot4 += step * 0.52;
      rot5 -= step * 1.15;
      rotHex += step * 0.95;
    }

    const rawAmp = reduced
      ? 0
      : (targetAmp !== null && (state === "Speaking" || state === "Listening")
        ? targetAmp
        : (0.42 + 0.38 * Math.sin(phase * 5.2) * Math.cos(phase * 2.3)));
    smoothAmp += (rawAmp - smoothAmp) * Math.min(1, dt * 14);

    const cx = width / 2, cy = height / 2;
    const R = Math.min(width * 0.415, height * 0.415);
    if (R < 20) {
      if (!reduced) schedule();
      return;
    }

    const accent = cachedAccent || readAccent();
    if (!layers || layers.R !== R || cachedAccent !== accent) {
      layers = buildLayers(R, accent, "");
    }

    ctx.clearRect(0, 0, width, height);

    // 1. Static dark backing + Left wing
    blitRotated(layers.bg, cx, cy, 0);
    // Gentle continuous oscillation on outer bezel (never wraps/teleports)
    const bezelDrift = 0.04 * Math.sin(phase * 0.35);
    blitRotated(layers.bezel, cx, cy, bezelDrift);
    const cpuLabel = (document.getElementById("cpu")?.textContent || "DOT").trim();
    drawCurvedText(ctx, `${cpuLabel}  CORE`, cx, cy, R * 0.985, -Math.PI * 0.5 - 0.42 + bezelDrift,
      `600 ${Math.max(8, Math.round(R * 0.048))}px Share,monospace`, "#cfd6d5");

    // Left wing dynamic waveform & ECG (batched!)
    const wStart = Math.PI * 0.77, wEnd = Math.PI * 1.22;
    ctx.lineWidth = 1.6;
    ctx.strokeStyle = "#235a6e";
    ctx.beginPath();
    for (let i = 0; i < 36; i++) {
      if (i % 3 === 0) continue;
      const a = wStart + 0.05 + ((wEnd - wStart - 0.1) * i) / 35;
      const val = 0.35 + 0.65 * Math.abs(Math.sin(i * 0.48 + phase * 4.2));
      const len = R * (0.018 + (state === "Idle" ? 0.018 : 0.045 * (0.3 + smoothAmp)) * val);
      ctx.moveTo(cx + R * 0.77 * Math.cos(a), cy + R * 0.77 * Math.sin(a));
      ctx.lineTo(cx + (R * 0.77 + len) * Math.cos(a), cy + (R * 0.77 + len) * Math.sin(a));
    }
    ctx.stroke();
    ctx.strokeStyle = layers.cyan;
    ctx.beginPath();
    for (let i = 0; i < 36; i += 3) {
      const a = wStart + 0.05 + ((wEnd - wStart - 0.1) * i) / 35;
      const val = 0.35 + 0.65 * Math.abs(Math.sin(i * 0.48 + phase * 4.2));
      const len = R * (0.018 + (state === "Idle" ? 0.018 : 0.045 * (0.3 + smoothAmp)) * val);
      ctx.moveTo(cx + R * 0.77 * Math.cos(a), cy + R * 0.77 * Math.sin(a));
      ctx.lineTo(cx + (R * 0.77 + len) * Math.cos(a), cy + (R * 0.77 + len) * Math.sin(a));
    }
    ctx.stroke();

    ctx.beginPath();
    for (let i = 0; i <= 72; i++) {
      const t = i / 72;
      const a = wStart + 0.05 + (wEnd - wStart - 0.1) * t;
      const spike = Math.sin(t * 28 - phase * 6.5) * Math.cos(t * 11 + phase * 2.1);
      const rTrace = R * (0.875 + spike * (state === "Speaking" || state === "Listening" ? 0.03 * (0.35 + smoothAmp) : 0.016));
      const px = cx + rTrace * Math.cos(a), py = cy + rTrace * Math.sin(a);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.strokeStyle = state === "Speaking" ? accent : "#9dd6e8";
    ctx.lineWidth = 1.15;
    ctx.stroke();

    // 2. Counter-rotating cached structural layers
    blitRotated(layers.platesLayer, cx, cy, rot1);
    blitRotated(layers.ticksLayer, cx, cy, rot2);

    // Dynamic radial spectrum bars on rot2 (batched into 3 color strokes)
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rot2);
    ctx.lineWidth = Math.max(2.2, R * 0.017);
    const barPaths = {accent: new Path2D(), bright: new Path2D(), dim: new Path2D()};
    for (let i = 0; i < 52; i++) {
      const a = -Math.PI * 0.44 + (Math.PI * 1.16 * i) / 51;
      const wave = 0.35 + 0.65 * Math.abs(Math.sin(i * 0.55 - phase * 4.5));
      const barLen = R * (0.025 + (state === "Speaking" ? 0.08 * (0.25 + smoothAmp) : 0.055) * wave);
      const p = i % 9 === 0 ? barPaths.accent : (wave > 0.72 ? barPaths.bright : barPaths.dim);
      p.moveTo(R * 0.73 * Math.cos(a), R * 0.73 * Math.sin(a));
      p.lineTo((R * 0.73 + barLen) * Math.cos(a), (R * 0.73 + barLen) * Math.sin(a));
    }
    ctx.strokeStyle = "#235a6e"; ctx.stroke(barPaths.dim);
    ctx.strokeStyle = layers.cyan; ctx.stroke(barPaths.bright);
    ctx.strokeStyle = accent; ctx.stroke(barPaths.accent);
    ctx.restore();

    blitRotated(layers.gaugeLayer, cx, cy, rot3);
    blitRotated(layers.tabsLayer, cx, cy, rot4);
    blitRotated(layers.coreLayer, cx, cy, rot5);

    // Pulsing central hub
    const hubPulse = state === "Idle" ? 1 + 0.1 * Math.sin(phase * 2.2) : 1 + 0.34 * smoothAmp;
    ctx.strokeStyle = state === "Idle" ? layers.cyan : accent;
    ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.072 * hubPulse, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = state === "Speaking" ? accent : "#e3e8e6";
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.032 * (0.9 + 0.25 * smoothAmp), 0, Math.PI * 2); ctx.fill();

    // 3. Bottom-right hexagonal badges
    const hexSize = Math.max(12, R * 0.105);
    const hexAngles = [Math.PI * 0.20, Math.PI * 0.305, Math.PI * 0.41];
    hexAngles.forEach((ha, idx) => {
      const hx = cx + R * 0.905 * Math.cos(ha);
      const hy = cy + R * 0.905 * Math.sin(ha);
      const spin = idx === 1 ? -rotHex * 1.45 : rotHex * 0.95;
      drawHexBadge(hx, hy, hexSize, idx, spin, accent);
    });

    if (!reduced) schedule();
  }

  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange", schedule);
  return {
    update(next, motion, gain) {
      state = next; reduced = motion; intensity = gain;
      const nextAccent = readAccent();
      if (nextAccent !== cachedAccent) {
        cachedAccent = nextAccent;
        layers = null;
      }
      schedule();
    },
    setAmplitude(amp) {
      targetAmp = amp;
    },
    pause(value) {
      paused = value; cancelAnimationFrame(frame); frame = 0; last = 0; schedule();
    },
  };
}
