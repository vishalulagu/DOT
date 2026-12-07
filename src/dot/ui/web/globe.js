// Multi-layer counter-rotating HUD core inspired by precision avionics / JARVIS telemetry.
function createGlobe(canvas) {
  const ctx = canvas.getContext("2d");
  let angle = 0, last = 0, frame = 0, phase = 0;
  let state = "Idle", reduced = false, paused = false, intensity = 1, audioAmp = null;
  let width = 0, height = 0;

  function accentColor() {
    return getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#ffae56";
  }

  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    schedule();
  }

  function schedule() {
    if (!frame && !paused && !document.hidden) frame = requestAnimationFrame(draw);
  }

  function drawCurvedText(text, cx, cy, r, centerAngle, font, color, inward = false) {
    ctx.save();
    ctx.font = font;
    ctx.fillStyle = color;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const totalWidth = ctx.measureText(text).width * 1.12;
    const totalAngle = totalWidth / Math.max(1, r);
    let cursor = centerAngle - (inward ? -totalAngle / 2 : totalAngle / 2);
    for (const ch of text) {
      const cw = (ctx.measureText(ch).width * 1.12) / Math.max(1, r);
      const a = cursor + (inward ? -cw / 2 : cw / 2);
      ctx.save();
      ctx.translate(cx + r * Math.cos(a), cy + r * Math.sin(a));
      ctx.rotate(a + (inward ? -Math.PI / 2 : Math.PI / 2));
      ctx.fillText(ch, 0, 0);
      ctx.restore();
      cursor += inward ? -cw : cw;
    }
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
    ctx.fillStyle = "#0e1214";
    ctx.fill();
    ctx.strokeStyle = "#9aa4a6";
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = (i * Math.PI) / 3 - Math.PI / 6;
      const px = size * 0.84 * Math.cos(a), py = size * 0.84 * Math.sin(a);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fillStyle = kind === 1 ? "#1a1f21" : "#15191b";
    ctx.fill();
    ctx.strokeStyle = "#485154";
    ctx.lineWidth = 0.8;
    ctx.stroke();

    ctx.rotate(spin);
    if (kind === 0) {
      // Concentric target ring emblem (Voice / Audio)
      ctx.strokeStyle = "#e3e8e6"; ctx.lineWidth = 2.0;
      ctx.beginPath(); ctx.arc(0, 0, size * 0.46, 0.2, Math.PI * 1.6); ctx.stroke();
      ctx.strokeStyle = "#8a9496"; ctx.lineWidth = 1.3;
      ctx.beginPath(); ctx.arc(0, 0, size * 0.31, -0.5, Math.PI * 1.1); ctx.stroke();
      ctx.fillStyle = "#e3e8e6";
      ctx.beginPath(); ctx.arc(0, 0, size * 0.14, 0, Math.PI * 2); ctx.fill();
    } else if (kind === 1) {
      // Accent reticle star emblem (Tools / Policy)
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
      // Vector node cluster (Provider / Net)
      ctx.strokeStyle = "#b8c2c4"; ctx.lineWidth = 1.2;
      for (let i = 0; i < 4; i++) {
        const a = (i * Math.PI) / 2 + Math.PI / 4;
        ctx.beginPath();
        ctx.moveTo(size * 0.16 * Math.cos(a), size * 0.16 * Math.sin(a));
        ctx.lineTo(size * 0.48 * Math.cos(a), size * 0.48 * Math.sin(a));
        ctx.stroke();
        ctx.fillStyle = "#e3e8e6";
        ctx.beginPath();
        ctx.arc(size * 0.5 * Math.cos(a), size * 0.5 * Math.sin(a), size * 0.08, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = "#54b8d4";
      ctx.beginPath(); ctx.arc(0, 0, size * 0.12, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }

  function draw(now) {
    frame = 0;
    if (paused || document.hidden) return;
    const dt = last ? Math.min((now - last) / 1000, 0.05) : 0;
    last = now;
    if (!reduced) {
      phase += dt * intensity;
      angle += dt * 0.34 * intensity;
    }
    const amplitude = reduced
      ? 0
      : (audioAmp !== null && (state === "Speaking" || state === "Listening")
        ? audioAmp
        : (0.45 + 0.45 * Math.sin(phase * 6.5) * Math.cos(phase * 2.7)));

    const cx = width / 2, cy = height / 2;
    const R = Math.min(width * 0.415, height * 0.415) *
      (state === "Listening" ? 1 + 0.018 * amplitude : 1);
    const accent = accentColor();
    const cyan = "#4fb4d1";
    const cyanDim = "#235a6e";
    const speedMul = state === "Thinking" ? 2.4 : state === "Speaking" ? 1.75 : state === "Listening" ? 1.4 : 1.0;

    ctx.clearRect(0, 0, width, height);
    if (R < 20) {
      if (!reduced) schedule();
      return;
    }

    // Subtle dark disc backing
    ctx.fillStyle = "#06090a";
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.94, 0, Math.PI * 2); ctx.fill();

    // 1. OUTER TOP-RIGHT COMPASS BEZEL (slow clockwise drift)
    const bezelRot = angle * 0.16 * speedMul;
    const bStart = -Math.PI * 0.78 + bezelRot * 0.25;
    const bEnd = Math.PI * 0.14 + bezelRot * 0.25;
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.06, bStart, bEnd);
    ctx.arc(cx, cy, R * 0.91, bEnd, bStart, true);
    ctx.closePath();
    ctx.fillStyle = "rgba(38, 44, 46, 0.42)";
    ctx.fill();
    ctx.strokeStyle = "#cfd6d5"; ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.arc(cx, cy, R * 1.06, bStart, bEnd); ctx.stroke();
    ctx.strokeStyle = "#6c7678"; ctx.lineWidth = 1.0;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.91, bStart, bEnd); ctx.stroke();

    const bezelSteps = 64;
    for (let i = 0; i <= bezelSteps; i++) {
      const a = bStart + ((bEnd - bStart) * i) / bezelSteps;
      const major = i % 8 === 0;
      ctx.strokeStyle = major ? "#e3e8e6" : "#6c7678";
      ctx.lineWidth = major ? 1.3 : 0.8;
      const r0 = major ? R * 0.91 : R * 1.015;
      ctx.beginPath();
      ctx.moveTo(cx + r0 * Math.cos(a), cy + r0 * Math.sin(a));
      ctx.lineTo(cx + R * 1.06 * Math.cos(a), cy + R * 1.06 * Math.sin(a));
      ctx.stroke();
    }
    const cpuLabel = (document.getElementById("cpu")?.textContent || "DOT").trim();
    const topA = -Math.PI * 0.5 + bezelRot * 0.25;
    drawCurvedText("N", cx, cy, R * 0.985, topA, `700 ${Math.max(10, Math.round(R * 0.068))}px Rajdhani,sans-serif`, "#eef2ef");
    drawCurvedText(`${cpuLabel}  CORE`, cx, cy, R * 0.985, topA - 0.42, `600 ${Math.max(8, Math.round(R * 0.048))}px Share,monospace`, "#cfd6d5");
    ctx.restore();

    // 2. LEFT DIAGNOSTIC WING (curved frame + live ECG/audio trace)
    const wStart = Math.PI * 0.77, wEnd = Math.PI * 1.22;
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.01, wStart, wEnd);
    ctx.arc(cx, cy, R * 0.76, wEnd, wStart, true);
    ctx.closePath();
    ctx.fillStyle = "rgba(22, 28, 30, 0.52)";
    ctx.fill();
    ctx.strokeStyle = "#7a8486"; ctx.lineWidth = 1.0;
    ctx.stroke();
    drawCurvedText("DOT DIAGNOSTICS", cx, cy, R * 0.96, (wStart + wEnd) / 2, `600 ${Math.max(8, Math.round(R * 0.044))}px Rajdhani,sans-serif`, "#d3dada", false);

    // Curved radial waveform bars on left wing
    const wBars = 36;
    for (let i = 0; i < wBars; i++) {
      const a = wStart + 0.05 + ((wEnd - wStart - 0.1) * i) / (wBars - 1);
      const val = 0.35 + 0.65 * Math.abs(Math.sin(i * 0.48 + phase * 4.2));
      const len = R * (0.018 + (state === "Idle" ? 0.018 : 0.045 * (0.3 + amplitude)) * val);
      ctx.strokeStyle = i % 3 === 0 ? cyan : cyanDim;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(cx + R * 0.77 * Math.cos(a), cy + R * 0.77 * Math.sin(a));
      ctx.lineTo(cx + (R * 0.77 + len) * Math.cos(a), cy + (R * 0.77 + len) * Math.sin(a));
      ctx.stroke();
    }
    // Curved ECG trace line
    ctx.beginPath();
    const traceSteps = 72;
    for (let i = 0; i <= traceSteps; i++) {
      const t = i / traceSteps;
      const a = wStart + 0.05 + (wEnd - wStart - 0.1) * t;
      const spike = Math.sin(t * 28 - phase * 6.5) * Math.cos(t * 11 + phase * 2.1);
      const rTrace = R * (0.875 + spike * (state === "Speaking" || state === "Listening" ? 0.032 * (0.35 + amplitude) : 0.016));
      const px = cx + rTrace * Math.cos(a), py = cy + rTrace * Math.sin(a);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.strokeStyle = state === "Speaking" ? accent : "#9dd6e8";
    ctx.lineWidth = 1.15;
    ctx.stroke();
    ctx.restore();

    // 3. COUNTER-CLOCKWISE HEAVY STRUCTURAL PLATES (r = 0.855)
    const rPlate = -angle * 0.42 * speedMul;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rPlate);
    const plates = [
      [-0.35, 1.05, "#8e9799", 10],
      [1.22, 0.85, "#3a4245", 12],
      [2.32, 1.45, "#a6afb0", 9],
      [4.12, 1.35, "#31383b", 11],
    ];
    for (const [s, span, col, lw] of plates) {
      ctx.strokeStyle = col;
      ctx.lineWidth = Math.max(4, (R * lw) / 140);
      ctx.beginPath();
      ctx.arc(0, 0, R * 0.86, s, s + span);
      ctx.stroke();
    }
    ctx.restore();

    // 4. CLOCKWISE FINE MICRO-TICKS + RADIAL SPECTRUM BARS + SPLINE CALLOUTS
    const rSpec = angle * 0.65 * speedMul;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rSpec);
    // 144 fine radial ticks around r = 0.68..0.715
    for (let i = 0; i < 144; i++) {
      const a = (i / 144) * Math.PI * 2;
      ctx.strokeStyle = i % 6 === 0 ? "#8e989a" : "#3f4749";
      ctx.lineWidth = i % 6 === 0 ? 1.1 : 0.7;
      ctx.beginPath();
      ctx.moveTo(R * 0.68 * Math.cos(a), R * 0.68 * Math.sin(a));
      ctx.lineTo(R * 0.712 * Math.cos(a), R * 0.712 * Math.sin(a));
      ctx.stroke();
    }
    // Radial spectrum histogram bars (concentrated on right/bottom-right arcs)
    const barCount = 52;
    for (let i = 0; i < barCount; i++) {
      const a = -Math.PI * 0.44 + (Math.PI * 1.16 * i) / (barCount - 1);
      const wave = 0.35 + 0.65 * Math.abs(Math.sin(i * 0.55 - phase * 4.5));
      const barLen = R * (0.025 + (state === "Speaking" ? 0.085 * (0.25 + amplitude) : 0.058) * wave);
      ctx.strokeStyle = i % 9 === 0 ? accent : (wave > 0.72 ? cyan : cyanDim);
      ctx.lineWidth = Math.max(2.2, R * 0.017);
      ctx.beginPath();
      ctx.moveTo(R * 0.73 * Math.cos(a), R * 0.73 * Math.sin(a));
      ctx.lineTo((R * 0.73 + barLen) * Math.cos(a), (R * 0.73 + barLen) * Math.sin(a));
      ctx.stroke();

      // Callout curved leader splines from inner nodes to every 5th bar
      if (i % 5 === 0) {
        const innerA = a - 0.38;
        const x0 = R * 0.36 * Math.cos(innerA), y0 = R * 0.36 * Math.sin(innerA);
        const cx1 = R * 0.56 * Math.cos(a - 0.15), cy1 = R * 0.56 * Math.sin(a - 0.15);
        const x1 = R * 0.72 * Math.cos(a), y1 = R * 0.72 * Math.sin(a);
        ctx.strokeStyle = "rgba(182, 194, 196, 0.42)";
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        ctx.quadraticCurveTo(cx1, cy1, x1, y1);
        ctx.stroke();
        ctx.fillStyle = "#e3e8e6";
        ctx.beginPath(); ctx.arc(x1, y1, Math.max(1.4, R * 0.009), 0, Math.PI * 2); ctx.fill();
      }
    }
    ctx.restore();

    // 5. COUNTER-CLOCKWISE INNER NUMERIC GAUGE ARC (0, 20, 40, 60, 120, 240, 360)
    const rGauge = -angle * 0.9 * speedMul;
    ctx.save();
    ctx.strokeStyle = "#525b5d"; ctx.lineWidth = 1.1;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.525, Math.PI * 1.12 + rGauge * 0.25, Math.PI * 1.98 + rGauge * 0.25); ctx.stroke();
    ctx.strokeStyle = accent; ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.505, -Math.PI * 0.42 + rGauge * 0.4, Math.PI * 0.08 + rGauge * 0.4); ctx.stroke();
    const nums = [["360", -2.35], ["240", -2.05], ["120", -1.78], ["0", -1.52], ["20", -1.22], ["40", -0.94], ["60", -0.66]];
    const numFont = `600 ${Math.max(7, Math.round(R * 0.04))}px Share,monospace`;
    for (const [label, baseA] of nums) {
      drawCurvedText(label, cx, cy, R * 0.57, baseA + rGauge * 0.2, numFont, "#bcc4c4");
    }
    ctx.restore();

    // 6. CLOCKWISE CURVED SECTOR PLATES ("VOICE ENGINE", "FILE POLICY")
    const rTab = angle * 0.52 * speedMul;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rTab);
    function drawSectorTab(rIn, rOut, a0, a1, label, bg, border) {
      ctx.beginPath();
      ctx.arc(0, 0, rOut, a0, a1);
      ctx.arc(0, 0, rIn, a1, a0, true);
      ctx.closePath();
      ctx.fillStyle = bg; ctx.fill();
      ctx.strokeStyle = border; ctx.lineWidth = 1.0; ctx.stroke();
      drawCurvedText(label, 0, 0, (rIn + rOut) * 0.5, (a0 + a1) * 0.5, `600 ${Math.max(7, Math.round(R * 0.038))}px Rajdhani,sans-serif`, "#e3e8e6");
    }
    drawSectorTab(R * 0.34, R * 0.455, -0.78, 0.24, "VOICE ENGINE", "rgba(74, 82, 85, 0.52)", "#8e989a");
    drawSectorTab(R * 0.34, R * 0.435, 0.32, 1.38, "FILE POLICY", "rgba(52, 60, 62, 0.52)", "#737d80");
    ctx.restore();

    // 7. COUNTER-CLOCKWISE CENTRAL TRI-SECTOR REACTOR CORE (VOICE / TOOLS / MODEL)
    const rCore = -angle * 1.15 * speedMul;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rCore);
    // Stepped outer collar
    ctx.strokeStyle = "#8a9496"; ctx.lineWidth = 2.0;
    ctx.beginPath(); ctx.arc(0, 0, R * 0.295, 0, Math.PI * 2); ctx.stroke();
    ctx.strokeStyle = accent; ctx.lineWidth = 2.2;
    ctx.beginPath(); ctx.arc(0, 0, R * 0.315, -0.5, 0.55); ctx.stroke();
    ctx.beginPath(); ctx.arc(0, 0, R * 0.315, Math.PI - 0.5, Math.PI + 0.55); ctx.stroke();

    // Inner core circle + 3 Y-split sectors
    ctx.fillStyle = "#0b0f10";
    ctx.beginPath(); ctx.arc(0, 0, R * 0.255, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#cfd6d5"; ctx.lineWidth = 1.3; ctx.stroke();

    const sectors = [
      ["VOICE", -Math.PI / 2],
      ["TOOLS", Math.PI / 6],
      ["MODEL", (5 * Math.PI) / 6],
    ];
    const splitAngles = [-Math.PI / 6, Math.PI / 2, (7 * Math.PI) / 6];
    ctx.strokeStyle = "#9da7a9"; ctx.lineWidth = 1.5;
    for (const sa of splitAngles) {
      ctx.beginPath();
      ctx.moveTo(R * 0.068 * Math.cos(sa), R * 0.068 * Math.sin(sa));
      ctx.lineTo(R * 0.252 * Math.cos(sa), R * 0.252 * Math.sin(sa));
      ctx.stroke();
    }
    const coreFont = `600 ${Math.max(7, Math.round(R * 0.036))}px Rajdhani,sans-serif`;
    for (const [label, ca] of sectors) {
      drawCurvedText(label, 0, 0, R * 0.175, ca, coreFont, "#dce2e0");
    }
    // Central pulsing core hub
    const hubPulse = state === "Idle" ? 1 + 0.12 * Math.sin(phase * 2.2) : 1 + 0.38 * amplitude;
    ctx.strokeStyle = state === "Idle" ? cyan : accent;
    ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.arc(0, 0, R * 0.072 * hubPulse, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = state === "Speaking" ? accent : "#e3e8e6";
    ctx.beginPath(); ctx.arc(0, 0, R * 0.032 * (0.9 + 0.3 * amplitude), 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    // 8. BOTTOM-RIGHT 3 HEXAGONAL STATUS BADGES
    const hexSize = Math.max(12, R * 0.105);
    const hexAngles = [Math.PI * 0.20, Math.PI * 0.305, Math.PI * 0.41];
    hexAngles.forEach((ha, idx) => {
      const hx = cx + R * 0.905 * Math.cos(ha);
      const hy = cy + R * 0.905 * Math.sin(ha);
      const spin = idx === 1 ? -angle * 1.4 * speedMul : angle * 0.9 * speedMul;
      drawHexBadge(hx, hy, hexSize, idx, spin, accent);
    });

    if (!reduced) schedule();
  }

  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange", schedule);
  return {
    update(next, motion, gain, amp = null) {
      state = next; reduced = motion; intensity = gain; audioAmp = amp; schedule();
    },
    pause(value) {
      paused = value; cancelAnimationFrame(frame); frame = 0; last = 0; schedule();
    },
  };
}
