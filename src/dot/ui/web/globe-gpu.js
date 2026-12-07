// Counter-rotating concentric HUD ring core in WebGL.
function globeRenderer(canvas) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({canvas, alpha:true, antialias:true, powerPreference:"low-power"});
  } catch {
    return null;
  }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  const scene = new THREE.Scene();
  const root = new THREE.Group();
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
  camera.position.z = 4;
  scene.add(root);

  function accentHex() {
    const raw = getComputedStyle(document.body).getPropertyValue("--accent").trim();
    return raw ? new THREE.Color(raw) : new THREE.Color(0xffae56);
  }

  function makeCircle(radius, segments, color, start = 0, span = Math.PI * 2) {
    const pts = [];
    for (let i = 0; i <= segments; i++) {
      const a = start + (span * i) / segments;
      pts.push(new THREE.Vector3(radius * Math.cos(a), radius * Math.sin(a), 0));
    }
    const geo = new THREE.BufferGeometry().setFromPoints(pts);
    return new THREE.Line(geo, new THREE.LineBasicMaterial({color}));
  }

  function makeArcGroup(radius, arcs, color) {
    const verts = [];
    for (const [start, span] of arcs) {
      const steps = Math.max(8, Math.round((span / (Math.PI * 2)) * 96));
      for (let i = 0; i < steps; i++) {
        const a0 = start + (span * i) / steps;
        const a1 = start + (span * (i + 1)) / steps;
        verts.push(
          new THREE.Vector3(radius * Math.cos(a0), radius * Math.sin(a0), 0),
          new THREE.Vector3(radius * Math.cos(a1), radius * Math.sin(a1), 0)
        );
      }
    }
    return new THREE.LineSegments(
      new THREE.BufferGeometry().setFromPoints(verts),
      new THREE.LineBasicMaterial({color})
    );
  }

  function makeTicks(innerR, outerR, count, majorEvery, color, majorColor) {
    const minorVerts = [];
    const majorVerts = [];
    for (let i = 0; i < count; i++) {
      const a = (i / count) * Math.PI * 2;
      const major = majorEvery > 0 && i % majorEvery === 0;
      const r0 = major ? innerR - 0.035 : innerR;
      const r1 = major ? outerR + 0.02 : outerR;
      const target = major ? majorVerts : minorVerts;
      target.push(
        new THREE.Vector3(r0 * Math.cos(a), r0 * Math.sin(a), 0),
        new THREE.Vector3(r1 * Math.cos(a), r1 * Math.sin(a), 0)
      );
    }
    const group = new THREE.Group();
    if (minorVerts.length) {
      group.add(new THREE.LineSegments(
        new THREE.BufferGeometry().setFromPoints(minorVerts),
        new THREE.LineBasicMaterial({color})
      ));
    }
    if (majorVerts.length) {
      group.add(new THREE.LineSegments(
        new THREE.BufferGeometry().setFromPoints(majorVerts),
        new THREE.LineBasicMaterial({color:majorColor})
      ));
    }
    return group;
  }

  // Background disc + static reticle hairlines
  const bg = new THREE.Mesh(
    new THREE.CircleGeometry(1.03, 96),
    new THREE.MeshBasicMaterial({color:0x090c0c})
  );
  bg.position.z = -0.1;
  root.add(bg);

  const crossVerts = [
    new THREE.Vector3(-1.08, 0, 0), new THREE.Vector3(-0.92, 0, 0),
    new THREE.Vector3(0.92, 0, 0), new THREE.Vector3(1.08, 0, 0),
    new THREE.Vector3(0, -1.08, 0), new THREE.Vector3(0, -0.92, 0),
    new THREE.Vector3(0, 0.92, 0), new THREE.Vector3(0, 1.08, 0),
  ];
  root.add(new THREE.LineSegments(
    new THREE.BufferGeometry().setFromPoints(crossVerts),
    new THREE.LineBasicMaterial({color:0x4b534f})
  ));

  // Ring 1 (Clockwise): Outer precision bezel + 72 degree ticks
  const ring1 = new THREE.Group();
  ring1.add(makeCircle(1.0, 128, 0x3b423f));
  ring1.add(makeTicks(0.955, 1.0, 72, 6, 0x565f5b, 0xd4dbd4));
  root.add(ring1);

  // Ring 2 (Counter-clockwise): Segmented orbital arcs + subtle crimson telemetry arc
  const ring2 = new THREE.Group();
  ring2.add(makeArcGroup(0.86, [[0.18, 1.35], [2.1, 0.95], [3.65, 1.45], [5.4, 0.55]], 0xc3cbc4));
  const alertArc = makeArcGroup(0.89, [[1.62, 0.36], [4.95, 0.28]], 0xa54f44);
  ring2.add(alertArc);
  ring2.add(makeTicks(0.825, 0.855, 24, 0, 0x4b524e, 0x4b524e));
  root.add(ring2);

  // Ring 3 (Clockwise): Accent segmented scanner + radial equalizer bars
  const ring3 = new THREE.Group();
  const accentMat = new THREE.LineBasicMaterial({color:accentHex()});
  const scannerArcs = makeArcGroup(0.71, [[0.0, 1.15], [2.25, 0.85], [4.1, 1.3]], 0xffffff);
  scannerArcs.material = accentMat;
  ring3.add(scannerArcs);
  ring3.add(makeCircle(0.67, 96, 0x2f3533));

  const barCount = 48;
  const barVerts = [];
  for (let i = 0; i < barCount; i++) {
    const a = (i / barCount) * Math.PI * 2;
    barVerts.push(
      new THREE.Vector3(0.58 * Math.cos(a), 0.58 * Math.sin(a), 0),
      new THREE.Vector3(0.64 * Math.cos(a), 0.64 * Math.sin(a), 0)
    );
  }
  const bars = new THREE.LineSegments(
    new THREE.BufferGeometry().setFromPoints(barVerts),
    accentMat
  );
  ring3.add(bars);
  root.add(ring3);

  // Ring 4 (Counter-clockwise): Dashed inner data ring + quadrant notches
  const ring4 = new THREE.Group();
  const dashes = Array.from({length: 16}, (_, i) => [i * (Math.PI / 8), Math.PI / 14]);
  ring4.add(makeArcGroup(0.49, dashes, 0x8f9991));
  ring4.add(makeTicks(0.43, 0.49, 4, 1, 0xdde3dc, 0xdde3dc));
  root.add(ring4);

  // Ring 5 (Clockwise): Inner reactive core ring + dual sweep
  const ring5 = new THREE.Group();
  ring5.add(makeCircle(0.32, 72, 0x474f4c));
  const coreArcs = makeArcGroup(0.35, [[0.4, 1.2], [3.54, 1.2]], 0xffffff);
  coreArcs.material = accentMat;
  ring5.add(coreArcs);
  root.add(ring5);

  // Center core pulse ring + center hub dot
  const pulseRing = makeCircle(0.18, 64, 0xffffff);
  pulseRing.material = accentMat;
  root.add(pulseRing);

  const hub = new THREE.Mesh(
    new THREE.CircleGeometry(0.055, 32),
    new THREE.MeshBasicMaterial({color:0xe3e6df})
  );
  root.add(hub);

  let radius = 1;
  return {
    resize(w, h) {
      if (!w || !h) return;
      radius = Math.min(w * 0.42, h * 0.415);
      camera.left = -w / (2 * radius); camera.right = -camera.left;
      camera.top = h / (2 * radius); camera.bottom = -camera.top;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    },
    draw(angle, phase, amplitude, state) {
      accentMat.color.copy(accentHex());
      const speedMul = state === "Thinking" ? 2.6 : state === "Listening" ? 1.45 : state === "Speaking" ? 1.85 : 1.0;

      // Opposite-direction concentric rotations
      ring1.rotation.z = -angle * 0.35 * speedMul;
      ring2.rotation.z = angle * 0.72 * speedMul;
      ring3.rotation.z = -angle * 1.15 * speedMul;
      ring4.rotation.z = angle * 1.65 * speedMul;
      ring5.rotation.z = -angle * 2.25 * speedMul;

      const scaleBase = state === "Listening" ? 1 + 0.032 * amplitude : state === "Speaking" ? 1 + 0.018 * amplitude : 1;
      root.scale.setScalar(scaleBase);

      const pulse = state === "Idle"
        ? 0.92 + 0.08 * Math.sin(phase * 1.8)
        : 0.95 + 0.35 * amplitude;
      pulseRing.scale.setScalar(pulse);
      hub.scale.setScalar(state === "Speaking" ? 1 + 0.45 * amplitude : 1);

      const pos = bars.geometry.attributes.position;
      for (let i = 0; i < barCount; i++) {
        const a = (i / barCount) * Math.PI * 2;
        const wave = 0.5 + 0.5 * Math.sin(i * 0.65 - phase * 6.0);
        const ext = state === "Speaking"
          ? 0.025 + amplitude * (0.04 + 0.09 * wave)
          : state === "Listening"
            ? 0.02 + amplitude * 0.055 * wave
            : state === "Thinking"
              ? 0.02 + 0.04 * wave
              : 0.025 + 0.015 * wave;
        pos.setXYZ(i * 2 + 1, (0.58 + ext) * Math.cos(a), (0.58 + ext) * Math.sin(a), 0);
      }
      pos.needsUpdate = true;

      renderer.render(scene, camera);
    }
  };
}
