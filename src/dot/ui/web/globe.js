// Smooth 60fps 3D monochrome particle sphere with organic harmonic rim waves.
function createGlobe(canvas) {
  const ctx = canvas.getContext("2d", {alpha: false});
  let frame = 0, last = 0, phase = 0, rotY = 0, rotX = 0;
  let state = "Idle", reduced = false, paused = false, intensity = 1;
  let targetAmp = null, smoothAmp = 0.2, smoothSpeed = 1.0, smoothWave = 0.065;
  let width = 0, height = 0, dpr = 1;

  const SPHERE_COUNT = 2400;
  const HALO_COUNT = 320;
  const TOTAL = SPHERE_COUNT + HALO_COUNT;
  const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

  // Pre-allocated typed buffers for zero-GC 60fps animation.
  const bx = new Float32Array(TOTAL);
  const by = new Float32Array(TOTAL);
  const bz = new Float32Array(TOTAL);
  const baseRad = new Float32Array(TOTAL);
  const seed = new Float32Array(TOTAL);
  const isSparkle = new Uint8Array(TOTAL);

  function hash(n) {
    const s = Math.sin(n * 127.1 + 311.7) * 43758.5453123;
    return s - Math.floor(s);
  }

  for (let i = 0; i < SPHERE_COUNT; i++) {
    const y = 1 - ((i + 0.5) / SPHERE_COUNT) * 2;
    const rad = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = i * GOLDEN_ANGLE;
    bx[i] = Math.cos(theta) * rad;
    by[i] = y;
    bz[i] = Math.sin(theta) * rad;
    baseRad[i] = 0.985 + hash(i + 1) * 0.035;
    seed[i] = hash(i * 3 + 7) * Math.PI * 2;
    isSparkle[i] = hash(i * 11 + 3) > 0.972 ? 1 : 0;
  }

  for (let j = 0; j < HALO_COUNT; j++) {
    const idx = SPHERE_COUNT + j;
    const y = (hash(idx * 5 + 1) * 2 - 1) * 0.96;
    const rad = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = hash(idx * 9 + 2) * Math.PI * 2;
    bx[idx] = Math.cos(theta) * rad;
    by[idx] = y;
    bz[idx] = Math.sin(theta) * rad;
    baseRad[idx] = 1.02 + hash(idx * 13 + 5) * 0.14;
    seed[idx] = hash(idx * 17 + 11) * Math.PI * 2;
    isSparkle[idx] = hash(idx * 19 + 4) > 0.9 ? 1 : 0;
  }

  // Quantized brightness buckets rendered back-to-front via pre-allocated index pools.
  const BUCKETS = 8;
  const bucketX = Array.from({length: BUCKETS}, () => new Float32Array(TOTAL));
  const bucketY = Array.from({length: BUCKETS}, () => new Float32Array(TOTAL));
  const bucketCounts = new Int32Array(BUCKETS);
  const sparkleX = new Float32Array(TOTAL);
  const sparkleY = new Float32Array(TOTAL);

  const BUCKET_COLORS = [
    "rgba(128,136,144,0.11)",
    "rgba(154,162,170,0.20)",
    "rgba(176,184,192,0.31)",
    "rgba(198,205,212,0.44)",
    "rgba(216,223,229,0.58)",
    "rgba(232,237,242,0.74)",
    "rgba(244,248,252,0.88)",
    "rgba(255,255,255,0.97)",
  ];
  const BUCKET_SIZES = [1.05, 1.15, 1.25, 1.4, 1.55, 1.75, 1.95, 2.2];

  function resize() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const nextDpr = Math.min(devicePixelRatio || 1, 2);
    if (w === width && h === height && nextDpr === dpr) return;
    width = w;
    height = h;
    dpr = nextDpr;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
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

    const targetSpeed =
      state === "Thinking" ? 2.35 :
      state === "Speaking" ? 1.65 :
      state === "Listening" ? 1.35 : 0.9;
    smoothSpeed += (targetSpeed - smoothSpeed) * Math.min(1, dt * 5);

    const liveAmp =
      reduced ? 0 :
      (targetAmp !== null && (state === "Speaking" || state === "Listening"))
        ? targetAmp
        : (0.28 + 0.18 * Math.sin(phase * 1.7) * Math.cos(phase * 0.9));
    smoothAmp += (liveAmp - smoothAmp) * Math.min(1, dt * 10);

    const targetWave =
      state === "Speaking" ? 0.078 + 0.105 * smoothAmp :
      state === "Listening" ? 0.075 + 0.085 * smoothAmp :
      state === "Thinking" ? 0.105 + 0.03 * Math.sin(phase * 2.4) :
      0.068;
    smoothWave += (targetWave - smoothWave) * Math.min(1, dt * 5.5);

    if (!reduced) {
      const spin = dt * 0.22 * intensity * smoothSpeed;
      phase += dt * (0.9 + 0.45 * (smoothSpeed - 0.9)) * intensity;
      rotY += spin;
      rotX = 0.19 * Math.sin(phase * 0.29);
    }

    ctx.fillStyle = "#000000";
    ctx.fillRect(0, 0, width, height);

    const cx = width * 0.5;
    const cy = height * 0.5;
    const R = Math.min(width, height) * 0.385;
    if (R < 24) {
      if (!reduced) schedule();
      return;
    }

    // Subtle deep ambient corona on pure black.
    const breath = reduced ? 1 : (1 + 0.014 * Math.sin(phase * 1.15) + (state === "Speaking" ? 0.035 * smoothAmp : 0));
    const orbR = R * breath;
    const glow = ctx.createRadialGradient(cx, cy, orbR * 0.55, cx, cy, orbR * 1.24);
    glow.addColorStop(0, "rgba(255,255,255,0.015)");
    glow.addColorStop(0.78, "rgba(220,232,240,0.042)");
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(cx, cy, orbR * 1.24, 0, Math.PI * 2);
    ctx.fill();

    const cosY = Math.cos(rotY), sinY = Math.sin(rotY);
    const cosX = Math.cos(rotX), sinX = Math.sin(rotX);
    const scale = Math.max(0.75, R / 185);
    const p1 = phase * 1.35, p2 = phase * 1.85, p3 = phase * 2.45;
    const perspective = 2.95;

    bucketCounts.fill(0);
    let sparkleCount = 0;

    for (let i = 0; i < TOTAL; i++) {
      const x0 = bx[i], y0 = by[i], z0 = bz[i];
      // Rotate around Y then tilt X.
      const x1 = x0 * cosY + z0 * sinY;
      const z1 = -x0 * sinY + z0 * cosY;
      const ry = y0 * cosX - z1 * sinX;
      const rz = y0 * sinX + z1 * cosX;
      const rx = x1;

      const s = seed[i];
      const w1 = Math.sin(rx * 5.3 + p1) * Math.cos(ry * 4.9 - p1 * 0.78);
      const w2 = Math.sin(rz * 6.4 - p2 + rx * 2.6 + s * 0.35);
      const w3 = Math.cos((rx - ry) * 9.2 + p3 + s);

      const limb = Math.max(0, 1 - Math.abs(rz));
      const limbSq = limb * limb;
      const isHalo = i >= SPHERE_COUNT;
      const crest = (0.62 * w1 + 0.44 * w2 + 0.32 * w3);

      let radial;
      if (isHalo) {
        radial = baseRad[i] + smoothWave * (0.45 + 1.15 * limbSq) * crest;
      } else {
        radial = baseRad[i] + smoothWave * (0.24 + 1.08 * limbSq) * crest;
      }

      const depthFactor = perspective / (perspective - rz * 0.72);
      const px = cx + rx * radial * orbR * depthFactor;
      const py = cy + ry * radial * orbR * depthFactor;

      // Brightness: soft interior depth grid + intense glowing rim crests.
      const front = (rz + 1) * 0.5;
      const ridgeBoost = Math.max(0, crest) * 0.32;
      let lum = front * 0.34 + Math.pow(limb, 1.85) * 0.68 + ridgeBoost * limb;
      if (isHalo) lum = lum * 0.62 + Math.pow(limb, 2.6) * 0.42 - (baseRad[i] - 1.02) * 1.4;
      if (rz < -0.25 && limb < 0.55) lum *= 0.45;

      const clamped = lum < 0 ? 0 : (lum > 0.999 ? 0.999 : lum);
      const bi = (clamped * BUCKETS) | 0;
      const pos = bucketCounts[bi]++;
      bucketX[bi][pos] = px;
      bucketY[bi][pos] = py;

      if (isSparkle[i] && (rz > 0.15 || limb > 0.78) && (!isHalo || limb > 0.82)) {
        sparkleX[sparkleCount] = px;
        sparkleY[sparkleCount] = py;
        sparkleCount++;
      }
    }

    for (let b = 0; b < BUCKETS; b++) {
      const count = bucketCounts[b];
      if (!count) continue;
      const sz = BUCKET_SIZES[b] * scale;
      const half = sz * 0.5;
      const xs = bucketX[b], ys = bucketY[b];
      ctx.fillStyle = BUCKET_COLORS[b];
      ctx.beginPath();
      for (let k = 0; k < count; k++) {
        ctx.rect(xs[k] - half, ys[k] - half, sz, sz);
      }
      ctx.fill();
    }

    if (sparkleCount) {
      const coreSz = 2.45 * scale;
      const glowSz = 5.2 * scale;
      ctx.fillStyle = "rgba(255,255,255,0.20)";
      ctx.beginPath();
      for (let k = 0; k < sparkleCount; k++) {
        const sx = sparkleX[k], sy = sparkleY[k];
        ctx.moveTo(sx + glowSz * 0.5, sy);
        ctx.arc(sx, sy, glowSz * 0.5, 0, Math.PI * 2);
      }
      ctx.fill();

      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      for (let k = 0; k < sparkleCount; k++) {
        const sx = sparkleX[k], sy = sparkleY[k];
        ctx.moveTo(sx + coreSz * 0.5, sy);
        ctx.arc(sx, sy, coreSz * 0.5, 0, Math.PI * 2);
      }
      ctx.fill();
    }

    if (!reduced) schedule();
  }

  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange", schedule);
  return {
    update(next, motion, nextIntensity) {
      state = next;
      reduced = motion;
      intensity = nextIntensity ?? intensity;
      schedule();
    },
    setAmplitude(amp) {
      targetAmp = amp;
    },
    pause(value) {
      paused = value;
      cancelAnimationFrame(frame);
      frame = 0;
      last = 0;
      schedule();
    },
  };
}
