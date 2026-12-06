/**
 * APEX-UI ApexOrb — Zero-dependency pure SVG + rAF geometric orb frame & inner particle lattice.
 * Vendored and adapted from /root/third-party-repos/apex-ui/components/ApexOrb.jsx & apex-orb.css.
 *
 * MIT License
 * Copyright (c) 2026 Ruben Mouradian (Reznikov Engineering)
 * See ./LICENSE and ./CREDITS.md for attribution.
 *
 * Adaptations for ArkBrain P2-C:
 * - Semantic cyan/blue/white palette (#60a5fa, #38bdf8, #e0f2fe) replacing brand gold.
 * - OrbitDot colored by ArkBrain 5 semantic domains (#34d399, #60a5fa, #a78bfa, #fbbf24, #fb7185).
 * - Split into static cached SVG layer (rings, ticks, restrained blur <= 2.0) and filter-free animated SVG layer.
 * - 28-bar Waveform rendered exclusively when state === "speaking".
 * - 48 interior low-frequency breathing particles clipped cleanly inside the orb rim.
 */

const NS = "http://www.w3.org/2000/svg";

const CYAN_PRIMARY = "#60a5fa";
const CYAN_BRIGHT = "#38bdf8";
const CYAN_WHITE = "#e0f2fe";
const CYAN_MINT = "#7dd3fc";

const ORBIT_DOMAIN_COLORS = [
  "#34d399", // 生产
  "#60a5fa", // 研发
  "#a78bfa", // 情报
  "#fbbf24", // 经营
  "#fb7185", // 风险
];

const PARTICLE_COLORS = [
  "#e0f2fe",
  "#bae6fd",
  "#7dd3fc",
  "#60a5fa",
  "#a7f3d0",
];

function mk(tag, attrs = {}) {
  const el = document.createElementNS(NS, tag);
  for (const k in attrs) {
    el.setAttribute(k, String(attrs[k]));
  }
  return el;
}

function seededRandomFactory(initial = 41) {
  let seed = initial;
  return () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
}

/**
 * Mount ApexOrb geometric frame + interior particle lattice + speaking-only Waveform.
 * @param {HTMLElement} containerEl
 * @param {object} [opts]
 */
export function mountApexOrb(containerEl, opts = {}) {
  if (!containerEl) return null;

  const W = 600;
  const H = 600;
  const cx = W / 2;
  const cy = H / 2;
  const orbScale = Number.isFinite(opts.orbScale) ? opts.orbScale : 0.68;
  const R = Math.round((W / 2) * orbScale); // 204 at 0.68
  const particleCount = Math.min(60, Math.max(30, Number.isFinite(opts.particleCount) ? opts.particleCount : 48));

  let state = opts.state || "idle";
  let inLevel = 0;
  let outLevel = 0;
  let phase = 0;
  let lastT = performance.now();
  let lastAnimWrite = 0;
  let destroyed = false;

  const uid = `apex_${Math.random().toString(36).slice(2, 8)}`;

  const makeLayerSvg = (ariaHidden = true) => {
    const el = mk("svg", {
      width: "100%",
      height: "100%",
      viewBox: `0 0 ${W} ${H}`,
      fill: "none",
      "aria-hidden": ariaHidden ? "true" : "false",
    });
    el.style.position = "absolute";
    el.style.inset = "0";
    el.style.width = "100%";
    el.style.height = "100%";
    el.style.display = "block";
    el.style.overflow = "hidden";
    el.style.pointerEvents = "none";
    return el;
  };

  // Static SVG (cached once by Chromium rasterizer; holds restrained stdDeviation=2.0 glow)
  const svgStatic = makeLayerSvg(true);
  // Animated SVG (zero SVG <filter> elements so 50ms attribute updates stay featherweight)
  const svgAnim = makeLayerSvg(true);
  svgAnim.setAttribute("data-state", state);

  // ── Static <defs> & layers ──
  const staticDefs = mk("defs");
  const ringFill = mk("radialGradient", { id: `${uid}_ringFill`, cx: "50%", cy: "50%", r: "50%" });
  [
    ["0%", CYAN_PRIMARY, "0"],
    ["76%", CYAN_PRIMARY, "0"],
    ["91%", CYAN_BRIGHT, "0.08"],
    ["100%", CYAN_WHITE, "0.26"],
  ].forEach(([offset, stopColor, stopOpacity]) => {
    ringFill.append(mk("stop", { offset, "stop-color": stopColor, "stop-opacity": stopOpacity }));
  });

  const ringGlow = mk("filter", { id: `${uid}_ringGlow`, x: "-20%", y: "-20%", width: "140%", height: "140%" });
  ringGlow.append(mk("feGaussianBlur", { stdDeviation: "2.0", result: "b" }));
  const mergeRing = mk("feMerge");
  mergeRing.append(mk("feMergeNode", { in: "b" }), mk("feMergeNode", { in: "SourceGraphic" }));
  ringGlow.append(mergeRing);
  staticDefs.append(ringFill, ringGlow);

  const outerRingsG = mk("g");
  const ticksG = mk("g");
  const mainRingG = mk("g");
  svgStatic.append(staticDefs, outerRingsG, ticksG, mainRingG);

  // ── Animated <defs> & layers (clipPath only, zero blur filters) ──
  const animDefs = mk("defs");
  const innerClip = mk("clipPath", { id: `${uid}_innerClip` });
  innerClip.append(mk("circle", { cx, cy, r: Math.max(20, R - 8) }));
  animDefs.append(innerClip);

  const soundWavesG = mk("g");
  const innerSwirlG = mk("g");
  const particlesG = mk("g", { "clip-path": `url(#${uid}_innerClip)` });
  const orbitDotsG = mk("g");
  const waveformG = mk("g", { class: "apex-waveform", "data-visible": "false" });
  waveformG.style.display = "none";
  svgAnim.append(animDefs, soundWavesG, innerSwirlG, particlesG, orbitDotsG, waveformG);

  // ── 1. Outer thin rings (from ApexOrb OUTER = [R+12, R+24, R+38, R+52], all < 290) ──
  const outerRadii = [R + 12, R + 24, R + 38, R + 52];
  outerRadii.forEach((r, i) => {
    outerRingsG.append(mk("circle", {
      cx,
      cy,
      r,
      stroke: i % 2 === 0 ? CYAN_PRIMARY : CYAN_BRIGHT,
      "stroke-width": i === 0 ? "0.95" : "0.55",
      "stroke-opacity": (0.34 - i * 0.05).toFixed(2),
      "stroke-dasharray": i % 2 ? "3 7" : "none",
      fill: "none",
    }));
  });

  // Thinking dashed orbit (animated, visible only in thinking state)
  const thinkingOrbit = mk("circle", {
    cx,
    cy,
    r: R + 18,
    stroke: CYAN_WHITE,
    "stroke-width": "1.1",
    "stroke-opacity": "0.52",
    "stroke-dasharray": "8 14",
    fill: "none",
  });
  thinkingOrbit.style.display = "none";
  innerSwirlG.append(thinkingOrbit);

  // ── 2. Crosshair ticks + 24 precision perimeter ticks ──
  const outermostR = outerRadii[outerRadii.length - 1];
  [
    [cx, cy - outermostR - 8, cx, cy - outermostR + 8],
    [cx, cy + outermostR - 8, cx, cy + outermostR + 8],
    [cx - outermostR - 8, cy, cx - outermostR + 8, cy],
    [cx + outermostR - 8, cy, cx + outermostR + 8, cy],
  ].forEach(([x1, y1, x2, y2]) => {
    ticksG.append(mk("line", {
      x1, y1, x2, y2,
      stroke: CYAN_PRIMARY,
      "stroke-width": "1.1",
      opacity: "0.42",
    }));
  });

  for (let i = 0; i < 24; i++) {
    const deg = i * 15;
    const rad = (deg * Math.PI) / 180;
    const isMajor = deg % 90 === 0;
    const isMid = deg % 45 === 0;
    const r0 = R + (isMajor ? 6 : 8);
    const r1 = R + (isMajor ? 16 : (isMid ? 14 : 12));
    ticksG.append(mk("line", {
      x1: (cx + Math.cos(rad) * r0).toFixed(2),
      y1: (cy + Math.sin(rad) * r0).toFixed(2),
      x2: (cx + Math.cos(rad) * r1).toFixed(2),
      y2: (cy + Math.sin(rad) * r1).toFixed(2),
      stroke: isMajor ? CYAN_WHITE : CYAN_PRIMARY,
      "stroke-width": isMajor ? "1.3" : "0.85",
      opacity: isMajor ? "0.70" : (isMid ? "0.48" : "0.28"),
    }));
  }

  // ── 3. Main crisp ring (static layer, restrained glow stdDeviation=2.0 + sharp 1.6px rim) ──
  const ringFillCircle = mk("circle", { cx, cy, r: R, fill: `url(#${uid}_ringFill)` });
  const ringGlowCircle = mk("circle", {
    cx,
    cy,
    r: R,
    stroke: CYAN_PRIMARY,
    "stroke-width": "3.2",
    "stroke-opacity": "0.34",
    fill: "none",
    filter: `url(#${uid}_ringGlow)`,
  });
  const ringSharpCircle = mk("circle", {
    cx,
    cy,
    r: R,
    stroke: CYAN_WHITE,
    "stroke-width": "1.6",
    "stroke-opacity": "0.92",
    fill: "none",
  });
  mainRingG.append(ringFillCircle, ringGlowCircle, ringSharpCircle);

  // ── 4. Sound waves (4 expanding subtle rings, rAF-driven) ──
  const waveRings = [0, 1, 2, 3].map((i) => {
    const el = mk("circle", {
      cx,
      cy,
      r: R,
      stroke: CYAN_BRIGHT,
      "stroke-width": "0.9",
      opacity: "0",
      fill: "none",
    });
    soundWavesG.append(el);
    return { el, offset: i / 4 };
  });

  // ── 5. Inner swirl arcs (low opacity so shader interior shines through) ──
  const swirlCW = mk("circle", {
    cx,
    cy,
    r: (R * 0.76).toFixed(1),
    stroke: CYAN_PRIMARY,
    "stroke-width": "1.0",
    "stroke-opacity": "0.20",
    "stroke-dasharray": "46 28",
    fill: "none",
  });
  const swirlCCW = mk("circle", {
    cx,
    cy,
    r: (R * 0.48).toFixed(1),
    stroke: CYAN_MINT,
    "stroke-width": "0.85",
    "stroke-opacity": "0.14",
    "stroke-dasharray": "24 20",
    fill: "none",
  });
  innerSwirlG.append(swirlCW, swirlCCW);

  // ── 6. Interior low-frequency particle lattice (48 dots, 1-2px, cyan-white, breathing) ──
  const rnd = seededRandomFactory(97);
  const particles = [];
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  const maxInnerR = R * 0.87;
  const minInnerR = R * 0.08;

  for (let i = 0; i < particleCount; i++) {
    const frac = (i + 0.5) / particleCount;
    const baseRadius = minInnerR + Math.sqrt(frac) * (maxInnerR - minInnerR);
    const baseAngle = i * goldenAngle + (rnd() - 0.5) * 0.25;
    const size = 1.05 + rnd() * 0.95; // 1.05 - 2.00 px
    const color = PARTICLE_COLORS[i % PARTICLE_COLORS.length];
    const x = cx + Math.cos(baseAngle) * baseRadius;
    const y = cy + Math.sin(baseAngle) * baseRadius;

    const el = mk("circle", {
      cx: x.toFixed(2),
      cy: y.toFixed(2),
      r: size.toFixed(2),
      fill: color,
      opacity: "0.52",
    });

    particles.push({
      el,
      baseRadius,
      baseAngle,
      size,
      depth: 0.55 + rnd() * 0.75,
      phase: rnd() * Math.PI * 2,
      breathSpeed: 0.7 + rnd() * 0.8,
      x,
      y,
    });
  }

  // Subtle constellation micro-links connecting 10 nearest interior particle pairs
  const particleLinks = [];
  for (let i = 0; i < particles.length && particleLinks.length < 10; i += 4) {
    const a = particles[i];
    let best = null;
    let bestD = 1e9;
    for (let j = i + 1; j < particles.length; j++) {
      const candidate = particles[j];
      const d = Math.hypot(candidate.x - a.x, candidate.y - a.y);
      if (d > 14 && d < 62 && d < bestD) {
        bestD = d;
        best = candidate;
      }
    }
    if (best) {
      const ln = mk("line", {
        x1: a.x.toFixed(2),
        y1: a.y.toFixed(2),
        x2: best.x.toFixed(2),
        y2: best.y.toFixed(2),
        stroke: CYAN_MINT,
        "stroke-width": "0.6",
        opacity: "0.14",
      });
      particlesG.append(ln);
      particleLinks.push({ ln, a, b: best });
    }
  }
  particles.forEach((p) => particlesG.append(p.el));

  // ── 7. OrbitDots (5 semantic domain dots orbiting along outer rings, zero blur filter) ──
  const orbitSpec = [
    { r: outerRadii[0], angleDeg: 28, speed: 0.24, color: ORBIT_DOMAIN_COLORS[0] },
    { r: outerRadii[1], angleDeg: 102, speed: -0.18, color: ORBIT_DOMAIN_COLORS[1] },
    { r: outerRadii[2], angleDeg: 176, speed: 0.14, color: ORBIT_DOMAIN_COLORS[2] },
    { r: outerRadii[1], angleDeg: 252, speed: -0.21, color: ORBIT_DOMAIN_COLORS[3] },
    { r: outerRadii[0], angleDeg: 324, speed: 0.27, color: ORBIT_DOMAIN_COLORS[4] },
  ];

  const orbitDots = orbitSpec.map((spec) => {
    const rad = (spec.angleDeg * Math.PI) / 180;
    const x = cx + spec.r * Math.cos(rad);
    const y = cy + spec.r * Math.sin(rad);

    const aura = mk("circle", {
      cx: x.toFixed(2),
      cy: y.toFixed(2),
      r: "6.4",
      fill: spec.color,
      opacity: "0.20",
    });
    const halo = mk("circle", {
      cx: x.toFixed(2),
      cy: y.toFixed(2),
      r: "4.8",
      stroke: spec.color,
      "stroke-width": "0.9",
      "stroke-opacity": "0.52",
      fill: "none",
    });
    const core = mk("circle", {
      cx: x.toFixed(2),
      cy: y.toFixed(2),
      r: "2.8",
      fill: spec.color,
      opacity: "0.96",
    });
    orbitDotsG.append(aura, halo, core);
    return { ...spec, rad, aura, halo, core };
  });

  // ── 8. Waveform (28 bars, ONLY visible in speaking state) ──
  const barCount = 28;
  const barW = 3;
  const wfWidth = 196;
  const wfGap = (wfWidth - barCount * barW) / (barCount - 1);
  const waveBars = [];

  for (let i = 0; i < barCount; i++) {
    const x = cx - wfWidth / 2 + i * (barW + wfGap);
    const h = 8 + Math.abs(Math.sin(i * 0.72)) * 22;
    const bar = mk("rect", {
      x: x.toFixed(2),
      y: (cy - h / 2).toFixed(2),
      width: barW,
      height: h.toFixed(2),
      rx: 1.5,
      fill: i % 3 === 0 ? CYAN_WHITE : (i % 2 === 0 ? "#34d399" : CYAN_BRIGHT),
      opacity: "0.88",
    });
    waveformG.append(bar);
    waveBars.push({ el: bar, idx: i });
  }

  containerEl.replaceChildren(svgStatic, svgAnim);

  function syncStateAppearance() {
    svgAnim.setAttribute("data-state", state);
    const isSpeaking = state === "speaking";
    const isThinking = state === "thinking";
    const isActive = state !== "idle";

    waveformG.style.display = isSpeaking ? "" : "none";
    waveformG.setAttribute("data-visible", isSpeaking ? "true" : "false");

    thinkingOrbit.style.display = isThinking ? "" : "none";
    swirlCW.setAttribute("stroke-opacity", isActive ? "0.36" : "0.20");
    swirlCCW.setAttribute("stroke-opacity", isActive ? "0.26" : "0.14");
    ringGlowCircle.setAttribute("stroke-opacity", isActive ? "0.48" : "0.34");
  }

  function updateFrame(nowPhase, isIdle) {
    // 1. Rotate inner swirl & thinking orbit
    const degCW = (nowPhase * 14) % 360;
    const degCCW = (-nowPhase * 21) % 360;
    swirlCW.setAttribute("transform", `rotate(${degCW.toFixed(2)} ${cx} ${cy})`);
    swirlCCW.setAttribute("transform", `rotate(${degCCW.toFixed(2)} ${cx} ${cy})`);
    if (state === "thinking") {
      thinkingOrbit.setAttribute("transform", `rotate(${(nowPhase * 32).toFixed(2)} ${cx} ${cy})`);
    }

    // 2. OrbitDots orbital motion
    const orbitMult = state === "thinking" ? 1.85 : (state === "idle" ? 0.65 : 1.25);
    for (let i = 0; i < orbitDots.length; i++) {
      const od = orbitDots[i];
      const ang = od.rad + nowPhase * od.speed * orbitMult;
      const x = cx + od.r * Math.cos(ang);
      const y = cy + od.r * Math.sin(ang);
      const xs = x.toFixed(2);
      const ys = y.toFixed(2);
      od.aura.setAttribute("cx", xs);
      od.aura.setAttribute("cy", ys);
      od.halo.setAttribute("cx", xs);
      od.halo.setAttribute("cy", ys);
      od.core.setAttribute("cx", xs);
      od.core.setAttribute("cy", ys);
    }

    // 3. Sound waves (kept strictly <= R + 60 = 264, never clipped)
    const waveSpeed = state === "listening" ? 0.45 : (state === "speaking" ? 0.52 : (state === "thinking" ? 0.38 : 0.22));
    const maxWaveOp = state === "idle" ? 0.16 : 0.46;
    for (let i = 0; i < waveRings.length; i++) {
      const w = waveRings[i];
      const prog = (nowPhase * waveSpeed + w.offset) % 1;
      const wr = R + prog * 60;
      const wop = maxWaveOp * Math.sin(prog * Math.PI) * (1 - prog * 0.45);
      w.el.setAttribute("r", wr.toFixed(2));
      w.el.setAttribute("opacity", wop.toFixed(3));
      w.el.setAttribute("stroke-width", (state === "idle" ? 0.75 : 1.25).toFixed(2));
    }

    // 4. Interior particle lattice (drifts slowly with sphere rotation + breathing opacity)
    const rotSpeed = state === "idle" ? 0.085 : 0.16;
    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      const ang = p.baseAngle + nowPhase * rotSpeed * p.depth;
      const wobble = Math.sin(nowPhase * 0.9 + p.phase) * 2.2;
      const px = cx + Math.cos(ang) * (p.baseRadius + wobble);
      const py = cy + Math.sin(ang) * (p.baseRadius + wobble * 0.6);
      p.x = px;
      p.y = py;
      const breath = 0.26 + 0.62 * ((Math.sin(nowPhase * p.breathSpeed + p.phase) + 1) * 0.5);
      p.el.setAttribute("cx", px.toFixed(2));
      p.el.setAttribute("cy", py.toFixed(2));
      p.el.setAttribute("opacity", (isIdle ? breath * 0.88 : Math.min(0.95, breath * 1.08)).toFixed(3));
    }
    for (let i = 0; i < particleLinks.length; i++) {
      const lk = particleLinks[i];
      lk.ln.setAttribute("x1", lk.a.x.toFixed(2));
      lk.ln.setAttribute("y1", lk.a.y.toFixed(2));
      lk.ln.setAttribute("x2", lk.b.x.toFixed(2));
      lk.ln.setAttribute("y2", lk.b.y.toFixed(2));
    }

    // 5. Speaking-only 28-bar Waveform animation
    if (state === "speaking") {
      const amp = 0.55 + 0.65 * Math.max(0.35, outLevel);
      for (let i = 0; i < waveBars.length; i++) {
        const b = waveBars[i];
        const env = 0.35 + 0.65 * Math.sin((i / (barCount - 1)) * Math.PI);
        const wave = 0.3 + 0.7 * Math.abs(Math.sin(nowPhase * 4.4 + i * 0.55));
        const bh = Math.max(4, (6 + 34 * wave * env) * amp);
        b.el.setAttribute("y", (cy - bh / 2).toFixed(2));
        b.el.setAttribute("height", bh.toFixed(2));
      }
    }
  }

  function step(t = performance.now(), stepOpts = {}) {
    if (destroyed) return;
    const dt = Math.min(Math.max(0, (t - lastT) / 1000), 0.05);
    lastT = t;
    const isIdle = stepOpts.idle !== undefined ? stepOpts.idle : state === "idle";
    const rate = state === "thinking" ? 1.55 : (state === "speaking" ? 1.45 : (state === "listening" ? 1.25 : 0.9));
    phase += dt * rate;

    if (t - lastAnimWrite >= 50) {
      lastAnimWrite = t;
      updateFrame(phase, isIdle);
    }
  }

  function renderStill() {
    if (destroyed) return;
    lastAnimWrite = 0;
    syncStateAppearance();
    updateFrame(1.4, state === "idle");
  }

  function setState(nextState) {
    if (destroyed) return;
    const normalized = nextState || "idle";
    if (normalized === state) return;
    state = normalized;
    lastAnimWrite = 0;
    syncStateAppearance();
    updateFrame(phase, state === "idle");
  }

  function setLevels(nextIn = 0, nextOut = 0) {
    inLevel = Number.isFinite(nextIn) ? Math.min(1, Math.max(0, nextIn)) : 0;
    outLevel = Number.isFinite(nextOut) ? Math.min(1, Math.max(0, nextOut)) : 0;
  }

  syncStateAppearance();
  updateFrame(0.6, state === "idle");

  return {
    svg: svgAnim,
    svgStatic,
    svgAnim,
    setState,
    setLevels,
    step,
    renderStill,
    getElementCount: () =>
      svgStatic.querySelectorAll("circle, line, rect").length
      + svgAnim.querySelectorAll("circle, line, rect").length,
    getOrbParticleCount: () => particles.length,
    isWaveformVisible: () => waveformG.style.display !== "none" && waveformG.getAttribute("data-visible") === "true",
    destroy() {
      destroyed = true;
      svgStatic.replaceChildren();
      svgAnim.replaceChildren();
      containerEl.replaceChildren();
    },
  };
}
