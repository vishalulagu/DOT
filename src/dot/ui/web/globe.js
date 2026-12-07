// Counter-rotating concentric tech ring controller with Canvas 2D fallback.
function createGlobe(canvas) {
  const gpu = typeof globeRenderer === "function" ? globeRenderer(canvas) : null;
  const ctx = gpu ? null : canvas.getContext("2d");
  let angle = 0, last = 0, frame = 0, phase = 0;
  let state = "Idle", reduced = false, paused = false, intensity = 1, audioAmp = null;
  let width = 0, height = 0;

  function accentColor() {
    return getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#ffae56";
  }

  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (gpu) { gpu.resize(width, height); schedule(); return; }
    const dpr = Math.min(devicePixelRatio, 1.5);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    schedule();
  }

  function schedule() {
    if (!frame && !paused && !document.hidden) frame = requestAnimationFrame(draw);
  }

  function draw2d(amplitude) {
    const cx = width / 2, cy = height / 2;
    const radius = Math.min(width * 0.42, height * 0.415) *
      (state === "Listening" ? 1 + 0.03 * amplitude : 1);
    const accent = accentColor();
    const speedMul = state === "Thinking" ? 2.6 : state === "Listening" ? 1.45 : state === "Speaking" ? 1.85 : 1.0;

    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#090c0c";
    ctx.beginPath(); ctx.arc(cx, cy, radius * 1.03, 0, Math.PI * 2); ctx.fill();

    function arcs(r, segs, rot, color, lw) {
      ctx.strokeStyle = color; ctx.lineWidth = lw;
      for (const [s, span] of segs) {
        ctx.beginPath();
        ctx.arc(cx, cy, r, rot + s, rot + s + span);
        ctx.stroke();
      }
    }

    // Ring 1 clockwise ticks
    const r1 = -angle * 0.35 * speedMul;
    ctx.strokeStyle = "#3b423f"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, radius, 0, Math.PI * 2); ctx.stroke();
    for (let i = 0; i < 72; i++) {
      const a = r1 + (i / 72) * Math.PI * 2;
      const major = i % 6 === 0;
      ctx.strokeStyle = major ? "#d4dbd4" : "#565f5b";
      ctx.beginPath();
      ctx.moveTo(cx + radius * (major ? 0.92 : 0.955) * Math.cos(a), cy + radius * (major ? 0.92 : 0.955) * Math.sin(a));
      ctx.lineTo(cx + radius * (major ? 1.02 : 1.0) * Math.cos(a), cy + radius * (major ? 1.02 : 1.0) * Math.sin(a));
      ctx.stroke();
    }

    // Ring 2 counter-clockwise orbital arcs
    const r2 = angle * 0.72 * speedMul;
    arcs(radius * 0.86, [[0.18, 1.35], [2.1, 0.95], [3.65, 1.45], [5.4, 0.55]], r2, "#c3cbc4", 1.5);
    arcs(radius * 0.89, [[1.62, 0.36], [4.95, 0.28]], r2, "#a54f44", 1.2);

    // Ring 3 clockwise accent scanner + radial equalizer
    const r3 = -angle * 1.15 * speedMul;
    arcs(radius * 0.71, [[0, 1.15], [2.25, 0.85], [4.1, 1.3]], r3, accent, 1.6);
    ctx.strokeStyle = accent; ctx.lineWidth = 1.1;
    for (let i = 0; i < 48; i++) {
      const a = r3 + (i / 48) * Math.PI * 2;
      const wave = 0.5 + 0.5 * Math.sin(i * 0.65 - phase * 6.0);
      const ext = state === "Speaking" ? 0.025 + amplitude * (0.04 + 0.09 * wave) : 0.025 + 0.02 * wave;
      ctx.beginPath();
      ctx.moveTo(cx + radius * 0.58 * Math.cos(a), cy + radius * 0.58 * Math.sin(a));
      ctx.lineTo(cx + radius * (0.58 + ext) * Math.cos(a), cy + radius * (0.58 + ext) * Math.sin(a));
      ctx.stroke();
    }

    // Ring 4 counter-clockwise dashed ring
    const r4 = angle * 1.65 * speedMul;
    const dashes = Array.from({length: 16}, (_, i) => [i * (Math.PI / 8), Math.PI / 14]);
    arcs(radius * 0.49, dashes, r4, "#8f9991", 1.2);

    // Ring 5 clockwise core + pulsing center
    const r5 = -angle * 2.25 * speedMul;
    ctx.strokeStyle = "#474f4c"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, radius * 0.32, 0, Math.PI * 2); ctx.stroke();
    arcs(radius * 0.35, [[0.4, 1.2], [3.54, 1.2]], r5, accent, 1.6);

    const pulse = state === "Idle" ? 0.92 + 0.08 * Math.sin(phase * 1.8) : 0.95 + 0.35 * amplitude;
    ctx.strokeStyle = accent; ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.arc(cx, cy, radius * 0.18 * pulse, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = "#e3e6df";
    ctx.beginPath(); ctx.arc(cx, cy, radius * 0.055 * (state === "Speaking" ? 1 + 0.4 * amplitude : 1), 0, Math.PI * 2); ctx.fill();
  }

  function draw(now) {
    frame = 0;
    if (paused || document.hidden) return;
    const dt = last ? Math.min((now - last) / 1000, 0.05) : 0;
    last = now;
    if (!reduced) {
      phase += dt * intensity;
      angle += dt * 0.55 * intensity;
    }
    const amplitude = reduced
      ? 0
      : (audioAmp !== null && (state === "Speaking" || state === "Listening")
        ? audioAmp
        : (0.5 + 0.5 * Math.sin(phase * 7) * Math.cos(phase * 3)));
    if (gpu) {
      gpu.draw(angle, phase, amplitude, state);
      if (!reduced) schedule();
      return;
    }
    draw2d(amplitude);
    if (!reduced) schedule();
  }

  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange", schedule);
  return {
    update(next, motion, gain, amp = null) { state = next; reduced = motion; intensity = gain; audioAmp = amp; schedule(); },
    pause(value) {
      paused = value; cancelAnimationFrame(frame); frame = 0; last = 0; schedule();
    },
  };
}
