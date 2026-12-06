/**
 * APEX-UI ReasoningWeb — Zero-dependency pure SVG + rAF constellation engine.
 * Vendored and adapted from https://github.com/RubenM1990/APEX-UI (components/ReasoningWeb.jsx).
 *
 * MIT License
 * Copyright (c) 2026 Ruben Mouradian (Reznikov Engineering)
 * See ./LICENSE and ./CREDITS.md for attribution.
 */

const NS = "http://www.w3.org/2000/svg";

export const ARK_DOMAIN_COLORS = {
  prod: "#34d399",
  rd: "#60a5fa",
  intel: "#a78bfa",
  ops: "#fbbf24",
  risk: "#fb7185",
};

/**
 * 12 ArkBrain digital employees arranged cleanly into Left (0..5) and Right (6..11)
 * asymmetric arcs so every 5-character Chinese label stays readable with zero clipping.
 */
export const ARK_ROSTER = [
  { id: "plan-drafter", label: "方案起草员", domain: "prod", domainLabel: "生产", color: "#34d399", side: "left", slot: 0, bend: 20, r: 8 },
  { id: "followup-sched", label: "随访调度员", domain: "prod", domainLabel: "生产", color: "#34d399", side: "left", slot: 1, bend: 18, r: 7 },
  { id: "lab-reader", label: "检测解读员", domain: "prod", domainLabel: "生产", color: "#34d399", side: "left", slot: 2, bend: 14, r: 7 },
  { id: "lit-retriever", label: "文献检索员", domain: "rd", domainLabel: "研发", color: "#60a5fa", side: "left", slot: 3, bend: -14, r: 7 },
  { id: "traj-annotator", label: "轨迹标注员", domain: "rd", domainLabel: "研发", color: "#60a5fa", side: "left", slot: 4, bend: -18, r: 6.5 },
  { id: "model-eval", label: "模型评测员", domain: "rd", domainLabel: "研发", color: "#60a5fa", side: "left", slot: 5, bend: -20, r: 6.5 },
  { id: "frontier-scout", label: "前沿追踪员", domain: "intel", domainLabel: "情报", color: "#a78bfa", side: "right", slot: 0, bend: -20, r: 7 },
  { id: "case-archivist", label: "病例归档员", domain: "intel", domainLabel: "情报", color: "#a78bfa", side: "right", slot: 1, bend: -18, r: 7.5 },
  { id: "member-intake", label: "会员建档员", domain: "ops", domainLabel: "经营", color: "#fbbf24", side: "right", slot: 2, bend: -14, r: 6.5 },
  { id: "recheck-guard", label: "复检提醒员", domain: "ops", domainLabel: "经营", color: "#fbbf24", side: "right", slot: 3, bend: 14, r: 6.5 },
  { id: "compat-blocker", label: "配伍拦截员", domain: "risk", domainLabel: "风险", color: "#fb7185", side: "right", slot: 4, bend: 18, r: 7 },
  { id: "pii-shield", label: "合规脱敏员", domain: "risk", domainLabel: "风险", color: "#fb7185", side: "right", slot: 5, bend: 20, r: 7 },
];

const STATE_SPEED = {
  idle: 0.34,
  standby: 0.34,
  listening: 0.65,
  thinking: 0.96,
  speaking: 0.82,
};

const PALETTE_DARK = {
  ring: "#1b5f78",
  pcb: "#1c5f7a",
  pcbDot: "#37d6ef",
  fieldMesh: "#143f4f",
  fieldDot: "#2bd0e6",
  mesh: "#1a5468",
  spoke: "#286178",
  spokeHot: "#33eaff",
  spokeFail: "#fb7185",
  link: "#5eead4",
  label: "#e8f1fb",
  labelStandby: "#b8c9dc",
  statusStandby: "#7c94ad",
  mote: "#5fe0f2",
  moteHot: "#d4fbff",
};

function mk(tag, attrs = {}) {
  const el = document.createElementNS(NS, tag);
  for (const k in attrs) {
    el.setAttribute(k, String(attrs[k]));
  }
  return el;
}

/**
 * Mount APEX ReasoningWeb inside `containerEl`.
 * @param {HTMLElement} containerEl
 * @param {object} [opts]
 */
export function mountReasoningWeb(containerEl, opts = {}) {
  if (!containerEl) return null;

  const roster = Array.isArray(opts.roster) && opts.roster.length ? opts.roster : ARK_ROSTER;
  const coreless = opts.coreless !== false;
  const showTraces = opts.traces !== false;
  const manualLoop = Boolean(opts.manualLoop);
  const orbRadiusRatio = Number.isFinite(opts.orbRadiusRatio) ? opts.orbRadiusRatio : 0.30;
  const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : null;

  const svg = mk("svg", {
    width: "100%",
    height: "100%",
    preserveAspectRatio: "xMidYMid meet",
    role: "img",
    "aria-label": "方舟大脑 12 岗位推理辐射网",
  });
  svg.style.display = "block";
  svg.style.fontFamily = "inherit";
  svg.style.pointerEvents = "none";
  svg.style.overflow = "hidden";

  const defs = mk("defs");
  const pcbG = mk("g");
  const ringsG = mk("g");
  const fillG = mk("g");
  const meshG = mk("g");
  const spokesG = mk("g");
  const pulsesG = mk("g");
  const nodesG = mk("g");
  const coreG = mk("g");

  svg.append(defs, pcbG, ringsG, fillG, meshG, spokesG, pulsesG, nodesG, coreG);

  containerEl.replaceChildren(svg);

  let state = opts.state || "idle";
  let width = 0;
  let height = 0;
  let phase = 0;
  let lastT = performance.now();
  let lastHaloUpdate = 0;
  let nextAmbient = lastT + 300;
  let rafId = 0;
  let destroyed = false;

  const liveMotes = [];
  const bgTwinkles = [];
  const nodeMap = new Map();
  const nodes = [];
  const nodeStatus = new Map();
  const activeTimers = new Set();
  const coLinks = new Set();

  let coreEls = null;

  function clearParticlesAndTimers() {
    for (const tid of activeTimers) clearTimeout(tid);
    activeTimers.clear();
    for (const p of liveMotes) p.el.remove();
    liveMotes.length = 0;
    for (const ln of coLinks) ln.remove();
    coLinks.clear();
  }

  function scheduleTimeout(fn, ms) {
    const tid = setTimeout(() => {
      activeTimers.delete(tid);
      if (!destroyed) fn();
    }, ms);
    activeTimers.add(tid);
    return tid;
  }

  function seededRandomFactory(initial = 11) {
    let seed = initial;
    return () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
  }

  function computeLayout(W, H) {
    const AX = W * 0.5;
    const AY = H * 0.5;
    const compact = W < 860 || H < 430;
    const orbVisR = Math.min(W, H) * orbRadiusRatio;
    const moatR = orbVisR + (compact ? 26 : 44);

    // Safe vertical band keeps 12 employee nodes cleanly inside the stage
    const yMin = compact ? 50 : 66;
    const yMax = H - (compact ? 22 : 26);
    const leftCount = Math.max(1, roster.filter((r) => r.side === "left").length);
    const rightCount = Math.max(1, roster.filter((r) => r.side === "right").length);

    // Outer horizontal margins leave full room for 5-char Chinese names
    const outerPad = compact ? 104 : 148;
    const innerEdgeLeft = Math.max(outerPad + 16, AX - moatR);
    const innerEdgeRight = Math.min(W - outerPad - 16, AX + moatR);

    return {
      W,
      H,
      AX,
      AY,
      compact,
      orbVisR,
      moatR,
      yMin,
      yMax,
      leftCount,
      rightCount,
      outerPad,
      innerEdgeLeft,
      innerEdgeRight,
    };
  }

  function spokeCurve(ax, ay, bx, by, bend) {
    const mx = (ax + bx) * 0.5;
    const my = (ay + by) * 0.5;
    const dx = bx - ax;
    const dy = by - ay;
    const len = Math.hypot(dx, dy) || 1;
    const cpx = mx + (-dy / len) * bend;
    const cpy = my + (dx / len) * bend;
    return {
      ax,
      ay,
      cpx,
      cpy,
      bx,
      by,
      d: `M${ax.toFixed(1)} ${ay.toFixed(1)} Q${cpx.toFixed(1)} ${cpy.toFixed(1)} ${bx.toFixed(1)} ${by.toFixed(1)}`,
    };
  }

  function applyNodeVisual(n) {
    const status = nodeStatus.get(n.id) || "standby";
    const isActive = status === "active";
    const isFailed = status === "failed";
    const baseR = n.baseR;

    if (isFailed) {
      n.spoke.setAttribute("stroke", PALETTE_DARK.spokeFail);
      n.spoke.setAttribute("stroke-width", "1.7");
      n.spoke.setAttribute("stroke-dasharray", "5 5");
      n.spoke.setAttribute("opacity", "0.92");

      n.circ.setAttribute("stroke", PALETTE_DARK.spokeFail);
      n.circ.setAttribute("stroke-width", "2.4");
      n.circ.setAttribute("r", String(baseR + 1.5));
      n.circ.setAttribute("opacity", "1");
      n.circ.removeAttribute("stroke-dasharray");

      n.halo.setAttribute("fill", PALETTE_DARK.spokeFail);
      n.labelEl.setAttribute("fill", "#ffd2da");
      n.statusEl.textContent = "失败";
      n.statusEl.setAttribute("fill", PALETTE_DARK.spokeFail);
      return;
    }

    if (isActive) {
      n.spoke.setAttribute("stroke", n.color);
      n.spoke.setAttribute("stroke-width", "1.9");
      n.spoke.removeAttribute("stroke-dasharray");
      n.spoke.setAttribute("opacity", "0.92");

      n.circ.setAttribute("stroke", n.color);
      n.circ.setAttribute("stroke-width", "2.6");
      n.circ.setAttribute("r", String(baseR + 2.5));
      n.circ.setAttribute("opacity", "1");
      n.circ.removeAttribute("stroke-dasharray");

      n.halo.setAttribute("fill", n.color);
      n.labelEl.setAttribute("fill", "#ffffff");
      n.statusEl.textContent = "工作中";
      n.statusEl.setAttribute("fill", n.color);
      return;
    }

    // Standby
    n.spoke.setAttribute("stroke", PALETTE_DARK.spoke);
    n.spoke.setAttribute("stroke-width", "1.1");
    n.spoke.removeAttribute("stroke-dasharray");
    n.spoke.setAttribute("opacity", "0.55");

    n.circ.setAttribute("stroke", n.color);
    n.circ.setAttribute("stroke-width", "1.8");
    n.circ.setAttribute("r", String(baseR));
    n.circ.setAttribute("opacity", "0.86");
    n.circ.removeAttribute("stroke-dasharray");

    n.halo.setAttribute("fill", n.color);
    n.labelEl.setAttribute("fill", PALETTE_DARK.labelStandby);
    n.statusEl.textContent = "待命";
    n.statusEl.setAttribute("fill", PALETTE_DARK.statusStandby);
  }

  function rebuildGeometry(force = false) {
    const rect = containerEl.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width || containerEl.clientWidth || 960));
    const H = Math.max(240, Math.round(rect.height || containerEl.clientHeight || 520));
    if (!force && W === width && H === height) return;

    width = W;
    height = H;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);

    clearParticlesAndTimers();
    pcbG.replaceChildren();
    ringsG.replaceChildren();
    fillG.replaceChildren();
    meshG.replaceChildren();
    spokesG.replaceChildren();
    pulsesG.replaceChildren();
    nodesG.replaceChildren();
    coreG.replaceChildren();
    bgTwinkles.length = 0;
    nodes.length = 0;
    nodeMap.clear();
    coreEls = null;

    const L = computeLayout(W, H);
    const rnd = seededRandomFactory(17);

    // 1. Concentric dashed orbit rings around the AI-Orb (clamped inside viewBox)
    const maxRingR = Math.max(40, Math.floor(Math.min(L.W, L.H) * 0.5 - 4));
    const r1 = Math.min(maxRingR, Math.round(L.orbVisR + (L.compact ? 14 : 22)));
    const r2 = Math.min(maxRingR, Math.round(L.orbVisR + (L.compact ? 38 : 58)));
    const r3 = Math.min(maxRingR, Math.round(L.orbVisR + (L.compact ? 58 : 96)));
    [...new Set([r1, r2, r3])].forEach((r) => {
      ringsG.append(mk("circle", {
        cx: L.AX,
        cy: L.AY,
        r,
        fill: "none",
        stroke: PALETTE_DARK.ring,
        opacity: 0.34,
        "stroke-width": 1,
        "stroke-dasharray": "1 7",
      }));
    });

    // 2. PCB circuit traces fanning out to left/right edges
    if (showTraces) {
      [-1, 1].forEach((side) => {
        for (let i = 0; i < 5; i++) {
          const y = L.AY + (i - 2) * ((L.yMax - L.yMin) / 5.4) + (rnd() * 12 - 6);
          const startX = L.AX + side * (L.orbVisR + 18 + rnd() * 20);
          const spanX = L.W * 0.5 - L.orbVisR;
          const midX = side < 0 ? Math.max(24, startX - spanX * (0.45 + rnd() * 0.22)) : Math.min(L.W - 24, startX + spanX * (0.45 + rnd() * 0.22));
          const y2 = y + (rnd() * 20 - 10);
          const jogX = side < 0 ? (10 + rnd() * 14) : (L.W - 10 - rnd() * 14);
          pcbG.append(mk("path", {
            d: `M${startX.toFixed(1)} ${y.toFixed(1)} H${midX.toFixed(1)} V${y2.toFixed(1)} H${jogX.toFixed(1)}`,
            fill: "none",
            stroke: PALETTE_DARK.pcb,
            opacity: 0.42,
            "stroke-width": 1,
          }));
          pcbG.append(mk("circle", { cx: jogX.toFixed(1), cy: y2.toFixed(1), r: 2.1, fill: PALETTE_DARK.pcbDot, opacity: 0.72 }));
          pcbG.append(mk("circle", { cx: startX.toFixed(1), cy: y.toFixed(1), r: 1.2, fill: PALETTE_DARK.fieldDot, opacity: 0.42 }));
        }
      });
    }

    // 3. Sparse local neuron field dots & mesh lines
    const fieldPts = [];
    for (let i = 0; i < 16; i++) {
      const fx = 28 + rnd() * (L.W - 56);
      const fy = 26 + rnd() * (L.H - 52);
      if (Math.hypot(fx - L.AX, fy - L.AY) > L.orbVisR + 36) {
        fieldPts.push({ x: fx, y: fy });
      }
    }
    fieldPts.forEach((f) => {
      let near = null;
      let nd = 1e9;
      fieldPts.forEach((g) => {
        if (g !== f) {
          const d = Math.hypot(g.x - f.x, g.y - f.y);
          if (d < nd) {
            nd = d;
            near = g;
          }
        }
      });
      if (near && nd < 130) {
        meshG.append(mk("line", {
          x1: f.x.toFixed(1),
          y1: f.y.toFixed(1),
          x2: near.x.toFixed(1),
          y2: near.y.toFixed(1),
          stroke: PALETTE_DARK.fieldMesh,
          "stroke-width": 1,
          opacity: 0.45,
        }));
      }
      const c = mk("circle", { cx: f.x.toFixed(1), cy: f.y.toFixed(1), r: 1.15, fill: PALETTE_DARK.fieldDot, opacity: 0.22 });
      fillG.append(c);
      bgTwinkles.push({ el: c, phase: rnd() * Math.PI * 2 });
    });

    // 4. Optional core fallback (only when coreless=false)
    if (!coreless) {
      const halo = mk("circle", { cx: L.AX, cy: L.AY, r: 30, fill: "#0bd0ff", opacity: 0.16 });
      const ring = mk("circle", { cx: L.AX, cy: L.AY, r: 18, fill: "none", stroke: "#7df1ff", "stroke-width": 1.2, opacity: 0.65 });
      const gold = mk("circle", { cx: L.AX, cy: L.AY, r: 11, fill: "#ffcf6b" });
      const hot = mk("circle", { cx: L.AX, cy: L.AY, r: 4, fill: "#ffffff" });
      coreG.append(halo, ring, gold, hot);
      coreEls = { halo, ring, gold, hot };
    }

    // 5. Place the 12 digital employees on clean left/right arcs around the central orb
    const placed = roster.map((entry) => {
      const isLeft = entry.side === "left";
      const total = isLeft ? L.leftCount : L.rightCount;
      const frac = total > 1 ? entry.slot / (total - 1) : 0.5;
      const y = L.yMin + frac * (L.yMax - L.yMin);
      const dyNorm = (y - L.AY) / Math.max(1, (L.yMax - L.yMin) * 0.5);
      // Curved outward arc: middle nodes sit further out, top/bottom tuck subtly inward
      const arcCurve = Math.sqrt(Math.max(0.15, 1 - dyNorm * dyNorm * 0.68));
      const availableSpan = isLeft
        ? Math.max(24, L.innerEdgeLeft - L.outerPad)
        : Math.max(24, L.W - L.outerPad - L.innerEdgeRight);
      const radialOffset = availableSpan * (0.28 + 0.62 * arcCurve);
      let x = isLeft ? (L.innerEdgeLeft - radialOffset) : (L.innerEdgeRight + radialOffset);

      // Enforce moat around the central orb
      const dx = x - L.AX;
      const dy = y - L.AY;
      const dist = Math.hypot(dx, dy) || 1;
      if (dist < L.moatR) {
        const minDx = Math.sqrt(Math.max(100, L.moatR * L.moatR - dy * dy));
        x = isLeft ? Math.min(x, L.AX - minDx) : Math.max(x, L.AX + minDx);
      }
      x = isLeft ? Math.max(L.outerPad, x) : Math.min(L.W - L.outerPad, x);

      const baseR = L.compact ? Math.max(5.5, (entry.r || 7) * 0.86) : (entry.r || 7.5);
      return {
        ...entry,
        x,
        y,
        isLeft,
        baseR,
        haloR: baseR + 2.2,
        phase: rnd() * Math.PI * 2,
      };
    });

    // Nearest-neighbour faint network mesh within each hemisphere
    placed.forEach((n) => {
      const nearest = placed
        .filter((m) => m !== n && m.isLeft === n.isLeft)
        .map((m) => ({ m, d: Math.hypot(m.x - n.x, m.y - n.y) }))
        .sort((a, b) => a.d - b.d)[0];
      if (nearest && n.id < nearest.m.id && nearest.d < 165) {
        meshG.append(mk("line", {
          x1: n.x.toFixed(1),
          y1: n.y.toFixed(1),
          x2: nearest.m.x.toFixed(1),
          y2: nearest.m.y.toFixed(1),
          stroke: PALETTE_DARK.mesh,
          "stroke-width": 1,
          opacity: 0.48,
        }));
      }
    });

    // 6. Spokes, node rings, glowing halos, crisp 12-13px labels + status sub-label
    const nameFontSize = L.compact ? 12.5 : 13.5;
    const statusFontSize = 12;

    placed.forEach((n) => {
      const curve = spokeCurve(L.AX, L.AY, n.x, n.y, n.bend || 16);
      const spoke = mk("path", {
        d: curve.d,
        fill: "none",
        stroke: PALETTE_DARK.spoke,
        "stroke-width": 1.1,
        opacity: 0.55,
      });
      spokesG.append(spoke);

      const halo = mk("circle", {
        cx: n.x.toFixed(1),
        cy: n.y.toFixed(1),
        r: n.haloR + 3,
        fill: n.color,
        opacity: 0.20,
      });
      nodesG.append(halo);

      const circ = mk("circle", {
        cx: n.x.toFixed(1),
        cy: n.y.toFixed(1),
        r: n.baseR,
        fill: "rgba(10, 17, 28, 0.72)",
        stroke: n.color,
        "stroke-width": 1.8,
        opacity: 0.86,
      });
      nodesG.append(circ);

      const labelOffset = n.baseR + (L.compact ? 9 : 12);
      const textX = n.isLeft ? n.x - labelOffset : n.x + labelOffset;
      const anchor = n.isLeft ? "end" : "start";

      const labelEl = mk("text", {
        x: textX.toFixed(1),
        y: (n.y - 2).toFixed(1),
        "text-anchor": anchor,
        "font-size": nameFontSize,
        "font-weight": "600",
        "font-family": "inherit",
        fill: PALETTE_DARK.labelStandby,
      });
      labelEl.textContent = n.label;
      nodesG.append(labelEl);

      const statusEl = mk("text", {
        x: textX.toFixed(1),
        y: (n.y + (L.compact ? 12.5 : 14)).toFixed(1),
        "text-anchor": anchor,
        "font-size": statusFontSize,
        "font-weight": "500",
        "font-family": "inherit",
        fill: PALETTE_DARK.statusStandby,
      });
      statusEl.textContent = "待命";
      nodesG.append(statusEl);

      const hit = mk("circle", {
        cx: n.x.toFixed(1),
        cy: n.y.toFixed(1),
        r: Math.max(n.baseR + 14, 18),
        fill: "transparent",
      });
      hit.style.pointerEvents = "all";
      hit.style.cursor = "pointer";
      hit.addEventListener("click", () => {
        if (onSelect) {
          onSelect({ id: n.id, name: n.label, domain: n.domain, domainLabel: n.domainLabel, color: n.color });
        }
      });
      nodesG.append(hit);

      const nodeObj = {
        ...n,
        spoke,
        curve,
        halo,
        circ,
        labelEl,
        statusEl,
        _until: 0,
      };
      nodes.push(nodeObj);
      nodeMap.set(n.id, nodeObj);
      applyNodeVisual(nodeObj);
    });
  }

  function spawnMote(n, faint, overrideColor = null) {
    if (!n || !n.curve || destroyed) return;
    const fill = overrideColor || (faint ? PALETTE_DARK.mote : n.color || PALETTE_DARK.moteHot);
    const el = mk("circle", {
      r: faint ? 1.35 : 2.2,
      fill,
      opacity: faint ? 0.48 : 0.94,
    });
    pulsesG.append(el);
    liveMotes.push({
      el,
      born: performance.now(),
      curve: n.curve,
      faint,
    });
  }

  function fire(ids, fireOpts = {}) {
    if (destroyed || !Array.isArray(ids) || ids.length === 0) return;
    const isFailed = Boolean(fireOpts.failed);
    const holdMs = Number.isFinite(fireOpts.holdMs) ? fireOpts.holdMs : 2200;

    ids.forEach((id, idx) => {
      const n = nodeMap.get(id);
      if (!n) return;
      scheduleTimeout(() => {
        if (isFailed) {
          nodeStatus.set(id, "failed");
        } else if (nodeStatus.get(id) !== "failed") {
          nodeStatus.set(id, "active");
        }
        applyNodeVisual(n);

        n._until = performance.now() + 1150;
        const stream = () => {
          if (destroyed) return;
          if (performance.now() < n._until) {
            spawnMote(n, false, isFailed ? PALETTE_DARK.spokeFail : n.color);
            scheduleTimeout(stream, 115);
          }
        };
        stream();

        if (!isFailed && !fireOpts.keepActive) {
          scheduleTimeout(() => {
            if (nodeStatus.get(id) === "active") {
              nodeStatus.set(id, "standby");
              applyNodeVisual(n);
            }
          }, holdMs);
        }
      }, idx * 150);
    });

    // Transient collaboration links between co-fired employees
    const co = ids.map((id) => nodeMap.get(id)).filter(Boolean);
    for (let i = 0; i < co.length - 1; i++) {
      const a = co[i];
      const b = co[i + 1];
      const ln = mk("line", {
        x1: a.x.toFixed(1),
        y1: a.y.toFixed(1),
        x2: b.x.toFixed(1),
        y2: b.y.toFixed(1),
        stroke: isFailed ? PALETTE_DARK.spokeFail : PALETTE_DARK.link,
        "stroke-width": 1.35,
        opacity: 0,
      });
      pulsesG.append(ln);
      coLinks.add(ln);
      scheduleTimeout(() => ln.setAttribute("opacity", "0.58"), 480);
      scheduleTimeout(() => {
        ln.remove();
        coLinks.delete(ln);
      }, 2400);
    }
  }

  function step(t = performance.now(), stepOpts = {}) {
    if (destroyed) return;
    const dt = Math.min(Math.max(0, (t - lastT) / 1000), 0.05);
    lastT = t;

    const lvl = STATE_SPEED[state] ?? 0.4;
    const isIdle = stepOpts.idle !== undefined ? stepOpts.idle : (state === "idle" || state === "standby");
    const awake = !isIdle;

    phase += dt * (0.85 + 1.9 * lvl);
    const k = (Math.sin(phase) + 1) * 0.5;

    if (coreEls) {
      coreEls.gold.setAttribute("r", String((9 + 4 * lvl) + (1.4 + 1.8 * lvl) * k));
      coreEls.hot.setAttribute("r", String(3.4 + 1.2 * lvl + k));
      coreEls.halo.setAttribute("r", String(26 + 8 * lvl + 5 * k));
      coreEls.halo.setAttribute("opacity", String((0.08 + 0.1 * lvl) + 0.06 * k));
      coreEls.ring.setAttribute("r", String(18 + 2.4 * k));
      coreEls.ring.setAttribute("opacity", String((0.4 + 0.25 * lvl) + 0.18 * k));
    }

    // Throttle node halo & background dot SVG attribute writes to ~60ms
    if (t - lastHaloUpdate >= 60) {
      lastHaloUpdate = t;
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        const kk = (Math.sin(phase * 0.85 + n.phase) + 1) * 0.5;
        const st = nodeStatus.get(n.id) || "standby";
        const baseOp = st === "active" ? 0.24 : (st === "failed" ? 0.22 : 0.12);
        const ampOp = st === "active" ? 0.28 : (st === "failed" ? 0.22 : 0.16);
        n.halo.setAttribute("opacity", (baseOp + ampOp * kk).toFixed(3));
        n.halo.setAttribute("r", (n.haloR + 2.4 + (st === "active" ? 4.2 : 2.2) * kk).toFixed(2));
      }

      for (let i = 0; i < bgTwinkles.length; i++) {
        const tw = bgTwinkles[i];
        const op = 0.14 + 0.28 * ((Math.sin(phase * 0.65 + tw.phase) + 1) * 0.5);
        tw.el.setAttribute("opacity", op.toFixed(3));
      }
    }

    // Ambient flowing particles along Bezier spokes
    const maxAmbient = isIdle ? 5 : 18;
    if (t > nextAmbient && liveMotes.length < maxAmbient && nodes.length > 0) {
      spawnMote(nodes[(Math.random() * nodes.length) | 0], true);
      if (awake && Math.random() < 0.65) {
        spawnMote(nodes[(Math.random() * nodes.length) | 0], true);
      }
      const baseMs = isIdle ? 760 : (440 - 260 * lvl);
      nextAmbient = t + baseMs * (0.55 + Math.random() * 0.65);
    }

    for (let i = liveMotes.length - 1; i >= 0; i--) {
      const p = liveMotes[i];
      const pr = (t - p.born) / 680;
      if (pr >= 1) {
        p.el.remove();
        liveMotes.splice(i, 1);
        continue;
      }
      const { ax, ay, cpx, cpy, bx, by } = p.curve;
      const u = 1 - pr;
      const qx = u * u * ax + 2 * u * pr * cpx + pr * pr * bx;
      const qy = u * u * ay + 2 * u * pr * cpy + pr * pr * by;
      p.el.setAttribute("cx", qx.toFixed(2));
      p.el.setAttribute("cy", qy.toFixed(2));
      p.el.setAttribute("opacity", ((p.faint ? 0.58 : 0.96) * Math.sin(pr * Math.PI)).toFixed(3));
    }
  }

  function renderStill() {
    clearParticlesAndTimers();
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      n.halo.setAttribute("opacity", "0.24");
      n.halo.setAttribute("r", String(n.haloR + 1));
    }
  }

  function setState(nextState) {
    if (nextState) state = nextState;
  }

  function setNodeState(id, status) {
    if (!nodeMap.has(id)) return;
    nodeStatus.set(id, status || "standby");
    applyNodeVisual(nodeMap.get(id));
  }

  function setNodeStates(statusMap) {
    if (!statusMap) return;
    for (const n of nodes) {
      const next = statusMap[n.id] || "standby";
      if (nodeStatus.get(n.id) !== next) {
        nodeStatus.set(n.id, next);
        applyNodeVisual(n);
      }
    }
  }

  function getElementCount() {
    return svg.querySelectorAll("circle, path, line, text").length;
  }

  let ro = null;
  if (typeof ResizeObserver !== "undefined") {
    ro = new ResizeObserver(() => rebuildGeometry(false));
    ro.observe(containerEl);
  }

  rebuildGeometry(true);

  if (!manualLoop) {
    const loop = (t) => {
      if (destroyed) return;
      step(t);
      rafId = requestAnimationFrame(loop);
    };
    rafId = requestAnimationFrame(loop);
  }

  return {
    svg,
    nodes,
    fire,
    step,
    renderStill,
    setState,
    setNodeState,
    setNodeStates,
    resize: () => rebuildGeometry(false),
    getElementCount,
    destroy() {
      destroyed = true;
      if (rafId) cancelAnimationFrame(rafId);
      ro?.disconnect();
      clearParticlesAndTimers();
      svg.replaceChildren();
      containerEl.replaceChildren();
    },
  };
}
