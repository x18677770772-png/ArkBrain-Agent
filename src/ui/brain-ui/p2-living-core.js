/**
 * P2-B Living Core Orchestrator
 * Combines vendored AI-Orb (WebGL1 + Canvas2D fallback) and APEX ReasoningWeb (SVG + rAF)
 * behind a strict runtime toggle (?p2=off / localStorage['arkbrain-p2']='off').
 */

import { OrbRenderer, arkBrainPalettes } from "./vendor/ai-orb/ai-orb.js";
import { ARK_ROSTER, mountReasoningWeb } from "./vendor/apex/reasoning-web.js";
import { mountApexOrb } from "./vendor/apex/apex-orb.js";

const STORAGE_KEY = "arkbrain-p2";

const DOMAIN_LEGEND = [
  { key: "prod", label: "生产", color: "#34d399", count: 3 },
  { key: "rd", label: "研发", color: "#60a5fa", count: 3 },
  { key: "intel", label: "情报", color: "#a78bfa", count: 2 },
  { key: "ops", label: "经营", color: "#fbbf24", count: 2 },
  { key: "risk", label: "风险", color: "#fb7185", count: 2 },
];

const TOOL_TO_ROLE = {
  send_message: "plan-drafter",
  express: "plan-drafter",
  speak: "plan-drafter",
  open_doc_panel: "plan-drafter",
  ui_set: "plan-drafter",
  focus_banner: "plan-drafter",

  schedule_reminder: "followup-sched",
  manage_reminder: "followup-sched",
  set_task: "followup-sched",
  complete_task: "followup-sched",
  update_task_step: "followup-sched",

  person_card_mode: "lab-reader",
  generate_image: "lab-reader",
  media_mode: "lab-reader",
  music: "lab-reader",
  generate_music: "lab-reader",
  generate_lyrics: "lab-reader",

  read_file: "lit-retriever",
  list_dir: "lit-retriever",
  list_tools: "lit-retriever",
  find_tool: "lit-retriever",

  write_file: "traj-annotator",
  edit_file: "traj-annotator",
  make_dir: "traj-annotator",
  browser_console_messages: "traj-annotator",

  run_command: "model-eval",
  exec_command: "model-eval",
  exec_quick_command: "model-eval",
  exec_task_command: "model-eval",
  exec_background_command: "model-eval",
  install_tool: "model-eval",
  install_software: "model-eval",
  uninstall_tool: "model-eval",

  web_search: "frontier-scout",
  web_read: "frontier-scout",
  fetch_url: "frontier-scout",
  hotspot_mode: "frontier-scout",
  manage_prefetch_task: "frontier-scout",
  system_browser_open: "frontier-scout",

  search_memory: "case-archivist",
  probe_memory: "case-archivist",
  upsert_memory: "case-archivist",
  merge_memories: "case-archivist",
  recall_memory: "case-archivist",

  set_agent_name: "member-intake",
  set_location: "member-intake",
  connect_wechat: "member-intake",
  connect_feishu: "member-intake",
  delegate_to_agent: "member-intake",
  grant_agent_delegation: "member-intake",
  download_file: "member-intake",

  set_tick_interval: "recheck-guard",
  downgrade_memory: "recheck-guard",
  skip_recognition: "recheck-guard",
  skip_consolidation: "recheck-guard",
  complete_startup_self_check: "recheck-guard",

  delete_file: "compat-blocker",
  kill_process: "compat-blocker",
  browser_close: "compat-blocker",
  browser_clear_data: "compat-blocker",

  set_security: "pii-shield",
};

const TEXT_TO_ROLE = [
  [/发送消息|朗读|投影界面|文档|方案/, "plan-drafter"],
  [/提醒|随访|任务/, "followup-sched"],
  [/检测|画像|媒体|生成图片|音乐/, "lab-reader"],
  [/读取文件|处理事务|列出工具|查找工具|文献|检索工具/, "lit-retriever"],
  [/写入文件|编辑文件|创建目录|标注|轨迹/, "traj-annotator"],
  [/执行命令|安装|评测/, "model-eval"],
  [/热点|打开网页|网页|浏览器|搜索|前沿/, "frontier-scout"],
  [/唤起记忆|检索记忆|写入记忆|合并记忆|记忆|归档/, "case-archivist"],
  [/微信|飞书|建档|委派|下载|位置/, "member-intake"],
  [/自检|心跳|复检|跳过/, "recheck-guard"],
  [/删除文件|终止|关闭标签|清除|拦截/, "compat-blocker"],
  [/安全|脱敏|合规/, "pii-shield"],
];

const STATE_LABEL = {
  idle: "待命值守",
  listening: "语音聆听",
  thinking: "工具推理中",
  speaking: "语音播报中",
};

/**
 * Single runtime toggle gate. Checked before ANY DOM or CSS mutation.
 */
export function isP2Enabled() {
  try {
    const qs = new URLSearchParams(window.location.search).get("p2");
    if (qs !== null) {
      const v = qs.trim().toLowerCase();
      if (v === "off" || v === "0" || v === "false") return false;
      if (v === "on" || v === "1" || v === "true") return true;
    }
    const ls = window.localStorage?.getItem(STORAGE_KEY);
    if (ls !== null) {
      const v = ls.trim().toLowerCase();
      if (v === "off" || v === "0" || v === "false") return false;
    }
  } catch {}
  return true;
}

function mapToolToRoleId(toolName, fallbackText = "") {
  const raw = String(toolName || "").trim();
  const normalized = raw.startsWith("mcp__") ? (raw.split("__").at(-1) || raw) : raw;
  if (TOOL_TO_ROLE[normalized]) return TOOL_TO_ROLE[normalized];
  if (normalized.startsWith("browser_")) return "frontier-scout";

  const text = `${raw} ${fallbackText}`;
  for (const [re, roleId] of TEXT_TO_ROLE) {
    if (re.test(text)) return roleId;
  }
  return "lit-retriever";
}

function waitForCockpitStage(timeoutMs = 8000) {
  const existing = document.getElementById("p1-cockpit-stage");
  if (existing && existing.querySelector(".p1-core-visual")) {
    return Promise.resolve(existing);
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (el) => {
      if (settled) return;
      settled = true;
      observer?.disconnect();
      clearTimeout(timer);
      resolve(el);
    };

    const observer = new MutationObserver(() => {
      const el = document.getElementById("p1-cockpit-stage");
      if (el && el.querySelector(".p1-core-visual")) {
        finish(el);
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });

    const timer = setTimeout(() => {
      const el = document.getElementById("p1-cockpit-stage");
      finish(el && el.querySelector(".p1-core-visual") ? el : null);
    }, timeoutMs);
  });
}

export async function mountP2LivingCore() {
  // Gate #1: exit cleanly with ZERO side effects when P2 is disabled.
  if (!isP2Enabled()) return null;

  const stageEl = await waitForCockpitStage();
  if (!stageEl || !isP2Enabled()) return null;

  const coreCard = stageEl.querySelector(".p1-core-card");
  const coreHead = stageEl.querySelector(".p1-core-head");
  const coreVisual = stageEl.querySelector(".p1-core-visual");
  if (!coreCard || !coreVisual) return null;

  if (coreVisual.querySelector(".p2-living-stage")) {
    return window.arkbrainP2Core || null;
  }

  document.body.classList.add("p2-living-core-on");

  // Compact 5-domain legend inside the Living Core header
  let legendEl = coreHead?.querySelector(".p2-domain-legend");
  if (coreHead && !legendEl) {
    legendEl = document.createElement("div");
    legendEl.className = "p2-domain-legend";
    legendEl.innerHTML = DOMAIN_LEGEND.map((d) => `
      <span class="p2-domain-chip">
        <span class="p2-domain-dot" style="background:${d.color}"></span>
        <span>${d.label} ${d.count}</span>
      </span>
    `).join("");
    coreHead.appendChild(legendEl);
  }

  // Living Core stage layers: subtle CSS aura + AI-Orb WebGL canvas + ApexOrb SVG frame + APEX ReasoningWeb SVG
  const livingStage = document.createElement("div");
  livingStage.className = "p2-living-stage";
  livingStage.innerHTML = `
    <div class="p2-orb-glow" data-orb-state="idle" aria-hidden="true"></div>
    <div id="p2-web-host" class="p2-web-host"></div>
    <canvas id="p2-orb-canvas" class="p2-orb-canvas" aria-label="方舟大脑活体核心球体"></canvas>
    <div id="p2-apex-orb-host" class="p2-apex-orb-host" aria-hidden="true"></div>
  `;
  coreVisual.appendChild(livingStage);

  const glowEl = livingStage.querySelector(".p2-orb-glow");
  const orbCanvas = livingStage.querySelector("#p2-orb-canvas");
  const apexOrbHost = livingStage.querySelector("#p2-apex-orb-host");
  const webHost = livingStage.querySelector("#p2-web-host");
  const coreModeEl = document.getElementById("p1-core-mode");

  // External & audio state hooks (real signals, never faked)
  let manualStateOverride = null;
  let manualSpeaking = false;
  let extInLevel = 0;
  let extOutLevel = 0;
  let currentOrbState = "idle";
  let activeBurstUntil = 0;
  let destroyed = false;

  const orb = new OrbRenderer(
    orbCanvas,
    {
      finish: "aurora",
      field: "dark",
      colors: arkBrainPalettes.idle,
      state: "idle",
      grain: 0.028,
      seed: 1.7,
      speed: 0.85,
      scale: 0.68,
      minBackingPx: 1200,
      maxBackingPx: 1600,
      still: false,
      manualLoop: true,
    },
    {
      getInputLevel: () => {
        if (extInLevel > 0) return extInLevel;
        return currentOrbState === "listening" ? 0.52 : 0;
      },
      getOutputLevel: () => {
        if (extOutLevel > 0) return extOutLevel;
        return currentOrbState === "speaking" ? 0.62 : (currentOrbState === "thinking" ? 0.24 : 0);
      },
    },
  );

  const apexOrb = mountApexOrb(apexOrbHost, {
    state: "idle",
    orbScale: 0.68,
    particleCount: 48,
  });

  const web = mountReasoningWeb(webHost, {
    coreless: true,
    manualLoop: true,
    orbRadiusRatio: 0.34,
    state: "idle",
    onSelect: (emp) => {
      activeBurstUntil = performance.now() + 2400;
      web.fire([emp.id]);
      if (coreModeEl) {
        coreModeEl.textContent = `席位：${emp.name}（${emp.domainLabel}）`;
      }
    },
  });

  // Subtle pointer responsiveness for the central orb
  const onPointerMove = (ev) => {
    const rect = livingStage.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dx = ev.clientX - (rect.left + rect.width * 0.5);
    const dy = ev.clientY - (rect.top + rect.height * 0.5);
    orb.setPointer(dx, -dy, true);
  };
  const onPointerLeave = () => orb.setPointer(0, 0, false);
  livingStage.addEventListener("pointermove", onPointerMove, { passive: true });
  livingStage.addEventListener("pointerleave", onPointerLeave, { passive: true });

  function detectOrbState() {
    if (manualStateOverride) return manualStateOverride;
    const voiceStatus = document.getElementById("voice-status");
    const voiceBtn = document.getElementById("voice-btn");
    const aiActivity = document.getElementById("ai-activity");

    if (manualSpeaking || voiceStatus?.classList.contains("speaking")) {
      return "speaking";
    }
    if (
      voiceBtn?.classList.contains("active")
      || voiceStatus?.classList.contains("listening")
      || Boolean(window.arkbrainVoice?.isActive?.())
    ) {
      return "listening";
    }
    if (
      document.body.classList.contains("model-thinking")
      || aiActivity?.dataset?.state === "busy"
    ) {
      return "thinking";
    }
    return "idle";
  }

  function applyOrbState(nextState) {
    const valid = arkBrainPalettes[nextState] ? nextState : "idle";
    if (valid === currentOrbState) return;
    currentOrbState = valid;

    const speedByState = {
      idle: 0.85,
      listening: 1.15,
      thinking: 1.55,
      speaking: 1.35,
    };

    orb.update({
      state: valid,
      colors: arkBrainPalettes[valid],
      speed: speedByState[valid] ?? 0.85,
    });
    apexOrb?.setState(valid);
    web?.setState(valid);
    if (glowEl) glowEl.dataset.orbState = valid;
    if (coreModeEl && !coreModeEl.textContent?.startsWith("席位：")) {
      coreModeEl.textContent = `态：${STATE_LABEL[valid] || "待命值守"}`;
    }
  }

  const seenActionKeys = new Set();
  const seenToolKeys = new Set();
  let initialBurstDone = false;

  function syncNodesFromDom() {
    const failedRoles = new Set();
    const newFiredRoles = [];

    // 1. Live Cognition tool failures -> risk color (#fb7185) + dashed spoke
    const cogTools = [...document.querySelectorAll('#si-l2 .line-tool:not([data-cycle-end="true"])')];
    for (const row of cogTools) {
      const toolName = row.querySelector(".tool-name")?.textContent?.trim() || "";
      const roleId = mapToolToRoleId(toolName);
      const isFailed = row.classList.contains("tool-failed");
      if (isFailed) failedRoles.add(roleId);

      const sig = `${toolName}|${row.textContent?.slice(0, 48) || ""}`;
      if (initialBurstDone && !seenToolKeys.has(sig)) {
        seenToolKeys.add(sig);
        newFiredRoles.push({ roleId, failed: isFailed });
      } else {
        seenToolKeys.add(sig);
      }
    }

    // 2. Action Log entries -> fire matching employee nodes along Bezier spokes
    const actionEntries = [...document.querySelectorAll("#action-log .action-log-entry")];
    const recentInitial = [];
    actionEntries.forEach((entry, idx) => {
      const text = entry.querySelector(".action-log-text")?.textContent?.trim() || "";
      const dotToolAttr = entry.querySelector(".action-log-dot")?.dataset?.p1SvgTool || "";
      const toolName = dotToolAttr ? dotToolAttr.split(":")[0] : "";
      const timeStr = entry.querySelector(".action-log-time")?.getAttribute("datetime")
        || entry.querySelector(".action-log-time")?.textContent?.trim()
        || String(idx);
      const kind = entry.dataset.kind || "action";
      const roleId = mapToolToRoleId(toolName, text);

      if (kind === "failed") failedRoles.add(roleId);

      const key = `${timeStr}|${toolName}|${text}`;
      if (!seenActionKeys.has(key)) {
        seenActionKeys.add(key);
        if (initialBurstDone) {
          newFiredRoles.push({ roleId, failed: kind === "failed" });
        } else if (idx >= Math.max(0, actionEntries.length - 3)) {
          recentInitial.push(roleId);
        }
      }
    });

    // Apply failed statuses deterministically (don't overwrite transient active nodes unless failed)
    for (const r of ARK_ROSTER) {
      if (failedRoles.has(r.id)) {
        web?.setNodeState(r.id, "failed");
      }
    }

    if (!initialBurstDone) {
      initialBurstDone = true;
      const uniqueInit = [...new Set(recentInitial)];
      if (uniqueInit.length > 0) {
        activeBurstUntil = performance.now() + 2600;
        web?.fire(uniqueInit, { holdMs: 2200 });
      }
    } else if (newFiredRoles.length > 0) {
      const okIds = [...new Set(newFiredRoles.filter((x) => !x.failed).map((x) => x.roleId))];
      const failIds = [...new Set(newFiredRoles.filter((x) => x.failed).map((x) => x.roleId))];
      activeBurstUntil = performance.now() + 2600;
      if (okIds.length) web?.fire(okIds, { holdMs: 2200 });
      if (failIds.length) web?.fire(failIds, { failed: true });
    }
  }

  // Observe real DOM sources (Action Log, Cognition Stream, AI Activity, Voice)
  let domSyncRaf = 0;
  function scheduleDomSync() {
    if (domSyncRaf || destroyed) return;
    domSyncRaf = requestAnimationFrame(() => {
      domSyncRaf = 0;
      if (destroyed) return;
      applyOrbState(detectOrbState());
      syncNodesFromDom();
    });
  }

  const mo = new MutationObserver(scheduleDomSync);
  for (const id of ["action-log", "si-l2", "si-l1", "ai-activity", "voice-btn", "voice-status"]) {
    const el = document.getElementById(id);
    if (el) {
      mo.observe(el, { childList: true, subtree: true, attributes: true, characterData: true });
    }
  }
  mo.observe(document.body, { attributes: true, attributeFilter: ["class"] });

  // Unified rAF loop with reduced-motion, hidden-tab stop, and idle throttling
  const reducedMotionQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  let rafId = 0;
  let lastOrbDrawMs = 0;
  let rafCallbacksInWindow = 0;

  function renderStaticFrame() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    orb.renderStill(6);
    apexOrb?.renderStill();
    web?.renderStill();
  }

  function loop(now) {
    if (destroyed) return;
    if (document.hidden || reducedMotionQuery?.matches) {
      rafId = 0;
      return;
    }
    rafCallbacksInWindow += 1;

    const nextState = detectOrbState();
    if (nextState !== currentOrbState) applyOrbState(nextState);

    const isBusy = currentOrbState !== "idle" || now < activeBurstUntil;
    const orbIntervalMs = isBusy
      ? (orb.isSoftwareRenderer ? 950 : 0)
      : (orb.isSoftwareRenderer ? 950 : 500);
    const shouldDrawOrb = lastOrbDrawMs === 0 || (now - lastOrbDrawMs) >= orbIntervalMs;

    orb.step(now, { draw: shouldDrawOrb });
    if (shouldDrawOrb) lastOrbDrawMs = now;

    apexOrb?.setLevels(orb.inLevel, orb.outLevel);
    apexOrb?.step(now, { idle: !isBusy });
    web?.step(now, { idle: !isBusy });

    rafId = requestAnimationFrame(loop);
  }

  function startLoop() {
    if (destroyed) return;
    if (reducedMotionQuery?.matches) {
      renderStaticFrame();
      return;
    }
    if (document.hidden) return;
    if (!rafId) {
      rafId = requestAnimationFrame(loop);
    }
  }

  function stopLoop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  const onVisibilityChange = () => {
    if (document.hidden) {
      stopLoop();
    } else {
      lastOrbDrawMs = 0;
      startLoop();
    }
  };
  document.addEventListener("visibilitychange", onVisibilityChange);

  const onReducedMotionChange = () => {
    if (reducedMotionQuery?.matches) {
      renderStaticFrame();
    } else {
      startLoop();
    }
  };
  reducedMotionQuery?.addEventListener?.("change", onReducedMotionChange);

  // Initial sync & start
  applyOrbState(detectOrbState());
  syncNodesFromDom();
  startLoop();

  const api = {
    isEnabled: () => true,
    setState(st) {
      manualStateOverride = st || null;
      applyOrbState(detectOrbState());
      if (reducedMotionQuery?.matches) renderStaticFrame();
      else lastOrbDrawMs = 0;
    },
    setSpeaking(active) {
      manualSpeaking = Boolean(active);
      applyOrbState(detectOrbState());
      lastOrbDrawMs = 0;
    },
    setInputLevel(v) {
      extInLevel = Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0;
    },
    setOutputLevel(v) {
      extOutLevel = Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0;
    },
    fire(ids, opts = {}) {
      activeBurstUntil = performance.now() + 2600;
      web?.fire(ids, opts);
      lastOrbDrawMs = 0;
    },
    getState() {
      return {
        orbState: currentOrbState,
        reducedMotion: Boolean(reducedMotionQuery?.matches),
        hidden: document.hidden,
        rafActive: Boolean(rafId),
      };
    },
    getStats() {
      return {
        orb: orb.getStats(),
        svgElements: web?.getElementCount?.() ?? 0,
        apexOrbElements: apexOrb?.getElementCount?.() ?? 0,
        innerParticles: apexOrb?.getOrbParticleCount?.() ?? 0,
        waveformVisible: apexOrb?.isWaveformVisible?.() ?? false,
        rafCallbacksTotal: rafCallbacksInWindow,
      };
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      stopLoop();
      if (domSyncRaf) cancelAnimationFrame(domSyncRaf);
      mo.disconnect();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      reducedMotionQuery?.removeEventListener?.("change", onReducedMotionChange);
      livingStage.removeEventListener("pointermove", onPointerMove);
      livingStage.removeEventListener("pointerleave", onPointerLeave);
      web?.destroy();
      apexOrb?.destroy();
      orb.destroy();
      livingStage.remove();
      legendEl?.remove();
      document.body.classList.remove("p2-living-core-on");
      if (window.arkbrainP2Core === api) delete window.arkbrainP2Core;
    },
  };

  window.arkbrainP2Core = api;
  return api;
}
