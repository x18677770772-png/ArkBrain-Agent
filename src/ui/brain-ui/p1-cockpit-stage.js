/**
 * P1 首屏驾驶舱舞台（中央主角区 · 活体控制核 + 临床拍板焦点板 + 12 岗位 + 最近 3 条事件）
 * 以及 P1.1 实测缺陷修复：同源遥测对齐、本地时区统一、内联 SVG 图标升级、首行防裁切与失败语义告警。
 */

import {
  friendlyStatusIcon,
  friendlyToolDomain,
  friendlyToolIcon,
} from "./thought-stream.js";

const DOMAINS = [
  { key: "prod", label: "生产", color: "#34d399", count: 3 },
  { key: "rd", label: "研发", color: "#60a5fa", count: 3 },
  { key: "intel", label: "情报", color: "#a78bfa", count: 2 },
  { key: "ops", label: "经营", color: "#fbbf24", count: 2 },
  { key: "risk", label: "风险", color: "#fb7185", count: 2 },
];

const ROLES = [
  { id: "plan-drafter", name: "方案起草员", domain: "prod", domainLabel: "生产", color: "#34d399" },
  { id: "followup-sched", name: "随访调度员", domain: "prod", domainLabel: "生产", color: "#34d399" },
  { id: "lab-reader", name: "检测解读员", domain: "prod", domainLabel: "生产", color: "#34d399" },
  { id: "lit-retriever", name: "文献检索员", domain: "rd", domainLabel: "研发", color: "#60a5fa" },
  { id: "traj-annotator", name: "轨迹标注员", domain: "rd", domainLabel: "研发", color: "#60a5fa" },
  { id: "model-eval", name: "模型评测员", domain: "rd", domainLabel: "研发", color: "#60a5fa" },
  { id: "frontier-scout", name: "前沿追踪员", domain: "intel", domainLabel: "情报", color: "#a78bfa" },
  { id: "case-archivist", name: "病例归档员", domain: "intel", domainLabel: "情报", color: "#a78bfa" },
  { id: "member-intake", name: "会员建档员", domain: "ops", domainLabel: "经营", color: "#fbbf24" },
  { id: "recheck-guard", name: "复检提醒员", domain: "ops", domainLabel: "经营", color: "#fbbf24" },
  { id: "compat-blocker", name: "配伍拦截员", domain: "risk", domainLabel: "风险", color: "#fb7185" },
  { id: "pii-shield", name: "合规脱敏员", domain: "risk", domainLabel: "风险", color: "#fb7185" },
];

const ICON_SVG = {
  voice: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/></svg>`,
  biz: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="3" width="8" height="8" rx="1.5"/><rect x="3" y="13" width="8" height="8" rx="1.5"/><rect x="13" y="13" width="8" height="8" rx="1.5"/></svg>`,
  settings: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>`,
  video: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="13" height="14" rx="2"/><path d="m16 10 5-3v10l-5-3"/></svg>`,
  music: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`,
};

const ACTION_TEXT_FALLBACKS = [
  [/热点模式|hotspot/i, "hotspot_mode"],
  [/朗读|speak/i, "speak"],
  [/完成自检|self[- ]?check/i, "complete_startup_self_check"],
  [/唤起记忆|recall/i, "recall_memory"],
  [/检索记忆|search memory/i, "search_memory"],
  [/写入记忆|upsert memory/i, "upsert_memory"],
  [/写入文件|write/i, "write_file"],
  [/读取文件|read/i, "read_file"],
  [/编辑文件|edit/i, "edit_file"],
  [/删除文件|delete/i, "delete_file"],
  [/执行命令|command/i, "run_command"],
  [/打开网页|navigate/i, "browser_navigate"],
  [/投影界面|project ui/i, "ui_set"],
  [/发送消息|send message/i, "send_message"],
  [/处理事务|find_tool|tool/i, "find_tool"],
];

function upgradeHeaderIcons() {
  const mapping = [
    ["voice-btn", ICON_SVG.voice],
    ["video-btn", ICON_SVG.video],
    ["music-btn", ICON_SVG.music],
    ["biz-btn", ICON_SVG.biz],
    ["settings-btn", ICON_SVG.settings],
  ];
  for (const [id, svg] of mapping) {
    const btn = document.getElementById(id);
    if (!btn || btn.dataset.p1Svg === "1") continue;
    btn.innerHTML = svg;
    btn.dataset.p1Svg = "1";
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatSec(sec) {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function resolveDisplayTimeZone(serverIsoHint = "") {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz && tz !== "Etc/Unknown") return tz;
  } catch {}
  const match = String(serverIsoHint || "").match(/([+-]\d{2}):?(\d{2})$/);
  if (match) {
    const offset = `${match[1]}:${match[2]}`;
    if (offset === "+08:00") return "Asia/Shanghai";
    if (offset === "+09:00") return "Asia/Tokyo";
    if (offset === "+00:00") return "UTC";
  }
  return "Asia/Shanghai";
}

function getDateParts(ms, timeZone) {
  if (!Number.isFinite(ms) || ms <= 0) return null;
  try {
    const fmt = new Intl.DateTimeFormat("zh-CN", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
      hourCycle: "h23",
    });
    const out = {};
    for (const part of fmt.formatToParts(new Date(ms))) {
      if (part.type !== "literal") out[part.type] = part.value;
    }
    if (out.hour === "24") out.hour = "00";
    return out;
  } catch {
    const d = new Date(ms);
    return {
      year: String(d.getFullYear()),
      month: String(d.getMonth() + 1).padStart(2, "0"),
      day: String(d.getDate()).padStart(2, "0"),
      hour: String(d.getHours()).padStart(2, "0"),
      minute: String(d.getMinutes()).padStart(2, "0"),
      second: String(d.getSeconds()).padStart(2, "0"),
    };
  }
}

function formatUnifiedTime(ms, timeZone, nowMs = Date.now()) {
  const parts = getDateParts(ms, timeZone);
  const nowParts = getDateParts(nowMs, timeZone);
  if (!parts) return "—";
  const sameDay = Boolean(
    nowParts
    && parts.year === nowParts.year
    && parts.month === nowParts.month
    && parts.day === nowParts.day,
  );
  if (sameDay) {
    return `${parts.hour}:${parts.minute}:${parts.second}`;
  }
  return `${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
}

function formatFullLocalDateTime(ms, timeZone) {
  const parts = getDateParts(ms, timeZone);
  if (!parts) return "";
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
}

function formatShortMonthDay(ms, timeZone) {
  const parts = getDateParts(ms, timeZone);
  if (!parts) return "—";
  return `${parts.month}-${parts.day}`;
}

function formatRelativeAge(ms, nowMs, isEn) {
  if (!Number.isFinite(ms) || ms <= 0) return isEn ? "—" : "—";
  const elapsed = Math.max(0, nowMs - ms);
  if (elapsed < 60_000) return isEn ? "Just now" : "刚刚";
  if (elapsed < 3_600_000) {
    const m = Math.floor(elapsed / 60_000);
    return isEn ? `${m}m ago` : `${m} 分钟前`;
  }
  if (elapsed < 86_400_000) {
    const h = Math.floor(elapsed / 3_600_000);
    return isEn ? `${h}h ago` : `${h} 小时前`;
  }
  const d = Math.floor(elapsed / 86_400_000);
  return isEn ? `${d}d ago` : `${d} 天前`;
}

function inferToolFromActionText(text) {
  const raw = String(text || "");
  for (const [re, tool] of ACTION_TEXT_FALLBACKS) {
    if (re.test(raw)) return tool;
  }
  return "list_tools";
}

function createStageMarkup() {
  const legendHtml = DOMAINS.map((d) => `
    <span class="p1-domain-chip">
      <span class="p1-domain-dot" style="background:${d.color}"></span>
      <span>${d.label} ${d.count}</span>
    </span>
  `).join("");

  const rolesHtml = ROLES.map((r) => `
    <div class="p1-role-item" data-role-id="${r.id}" data-domain="${r.domain}" data-state="standby" style="--role-color:${r.color}">
      <div class="p1-role-name">${r.name}</div>
      <div class="p1-role-meta">
        <span class="p1-role-domain">${r.domainLabel}</span>
        <span class="p1-role-state" data-role-state>待命</span>
      </div>
    </div>
  `).join("");

  return `
  <section id="p1-cockpit-stage" class="p1-stage" aria-label="方舟大脑首屏驾驶舱" data-i18n-ignore="true">
    <div class="p1-hero">
      <article class="p1-decision-plate">
        <div class="p1-plate-top">
          <span class="p1-plate-kicker">方舟大脑 · 临床值守驾驶舱</span>
          <span class="p1-conn-chip" id="p1-conn-chip" data-state="standby">
            <span class="p1-conn-dot" aria-hidden="true"></span>
            <span id="p1-conn-text">待机 · 等待实时流</span>
          </span>
        </div>

        <div class="p1-hero-metric-row">
          <div class="p1-hero-pill">
            <span class="p1-hero-metric-left">
              <span class="p1-hero-num" id="p1-pending-num">0</span>
              <span class="p1-hero-unit">项待拍板</span>
            </span>
            <span class="p1-hero-subcap">今日值守 · 无阻塞签发门</span>
          </div>
        </div>

        <p class="p1-conclusion" id="p1-conclusion">
          当前无阻塞签发项，12 个数字员工岗位处于值守待命；可进入方舟业务台审阅待签方案，或在下方直接下达指令。
        </p>

        <div class="p1-chain-grid">
          <div class="p1-chain-cell">
            <span class="p1-chain-label">依据来源</span>
            <span class="p1-chain-val" id="p1-evidence-val">记忆 0 节点 · 心跳 —</span>
          </div>
          <div class="p1-chain-cell">
            <span class="p1-chain-label">会话等待 / 心跳周期</span>
            <span class="p1-chain-val" id="p1-timer-val">等待 00:00 · 心跳周期未接入</span>
          </div>
          <div class="p1-chain-cell">
            <span class="p1-chain-label">下一步动作 / 门</span>
            <div class="p1-chain-actions">
              <button type="button" class="p1-btn-primary" id="p1-open-biz">打开方舟业务台 →</button>
              <button type="button" class="p1-btn-secondary" id="p1-focus-input">发起指令</button>
            </div>
          </div>
        </div>
      </article>

      <aside class="p1-core-card" data-p2-slot="living-core" aria-label="活体控制平面核">
        <div class="p1-core-head">
          <span class="p1-core-title">活体控制平面</span>
          <span class="p1-core-badge">5 域 · 12 席</span>
        </div>
        <div class="p1-core-visual">
          <div class="p1-core-aura" aria-hidden="true"></div>
          <canvas class="p1-core-canvas" id="p1-core-canvas" aria-label="活体控制平面状态拓扑"></canvas>
        </div>
        <div class="p1-core-foot">
          <span id="p1-core-mode">态：待命值守</span>
          <span id="p1-core-beat">累计 —</span>
          <span id="p1-core-next">周期 —</span>
        </div>
      </aside>
    </div>

    <section class="p1-roster-card" aria-label="12 个 AI 数字员工">
      <div class="p1-section-head">
        <h2 class="p1-section-title">12 个 AI 数字员工 · 岗位状态</h2>
        <div class="p1-domain-legend">${legendHtml}</div>
      </div>
      <div class="p1-roster-grid" id="p1-roster-grid">${rolesHtml}</div>
    </section>

    <section class="p1-events-card" aria-label="最近 3 条真实事件">
      <div class="p1-section-head">
        <h2 class="p1-section-title">最近 3 条事件</h2>
        <span class="p1-section-meta" id="p1-events-meta">实时镜像自行动日志（本地时区）</span>
      </div>
      <table class="p1-events-table">
        <thead>
          <tr>
            <th style="width: 24%;">时间</th>
            <th style="width: 54%;">事件与依据</th>
            <th style="width: 22%;">状态 / 门</th>
          </tr>
        </thead>
        <tbody id="p1-events-tbody"></tbody>
      </table>
      <div class="p1-compliance-foot">
        临床安全红线：AI 产出仅作参考并需医学顾问审核；涉诊断与处方签发权归属执业医师。
      </div>
    </section>
  </section>
  `;
}

function drawLivingCore(canvas, state) {
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round(rect.width * dpr);
  const h = Math.round(rect.height * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, rect.height);

  const cx = rect.width / 2;
  const cy = rect.height / 2;
  const maxR = Math.max(48, Math.min(cx, cy) - 10);
  const outerR = maxR * 0.92;
  const midR = maxR * 0.64;
  const coreR = maxR * 0.30;

  ctx.strokeStyle = "rgba(186, 206, 232, 0.14)";
  ctx.lineWidth = 1;
  for (const r of [outerR, midR]) {
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();
  }

  const arcGap = 0.08;
  const arcSpan = (Math.PI * 2) / DOMAINS.length - arcGap;
  DOMAINS.forEach((d, idx) => {
    const start = -Math.PI / 2 + idx * (arcSpan + arcGap);
    const end = start + arcSpan;
    ctx.beginPath();
    ctx.arc(cx, cy, outerR, start, end);
    ctx.strokeStyle = d.color;
    ctx.lineWidth = state.busy ? 3.2 : 2.2;
    ctx.globalAlpha = state.busy ? 0.92 : 0.72;
    ctx.stroke();
  });
  ctx.globalAlpha = 1;

  ROLES.forEach((role, idx) => {
    const angle = -Math.PI / 2 + (idx / ROLES.length) * Math.PI * 2;
    const nx = cx + Math.cos(angle) * midR;
    const ny = cy + Math.sin(angle) * midR;
    const ix = cx + Math.cos(angle) * (coreR + 5);
    const iy = cy + Math.sin(angle) * (coreR + 5);

    const isActive = state.activeRoleIndex === idx;
    ctx.beginPath();
    ctx.moveTo(ix, iy);
    ctx.lineTo(nx, ny);
    ctx.strokeStyle = isActive ? role.color : "rgba(186, 206, 232, 0.20)";
    ctx.lineWidth = isActive ? 1.8 : 1;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(nx, ny, isActive ? 5 : 3.5, 0, Math.PI * 2);
    ctx.fillStyle = role.color;
    ctx.globalAlpha = isActive ? 1 : 0.85;
    ctx.fill();
    ctx.globalAlpha = 1;
  });

  ctx.beginPath();
  ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
  ctx.fillStyle = state.live ? "rgba(110, 231, 183, 0.24)" : "rgba(191, 219, 254, 0.22)";
  ctx.fill();
  ctx.strokeStyle = state.live ? "#a7f3d0" : "#dbeafe";
  ctx.lineWidth = 2.6;
  ctx.stroke();

  if (typeof state.progress === "number") {
    const p = Math.max(0.04, Math.min(1, state.progress));
    ctx.beginPath();
    ctx.arc(cx, cy, coreR + 7, -Math.PI / 2, -Math.PI / 2 + p * Math.PI * 2);
    ctx.strokeStyle = state.busy ? "#fde68a" : "#6ee7b7";
    ctx.lineWidth = 2.6;
    ctx.stroke();
  }

  ctx.beginPath();
  ctx.arc(cx, cy, Math.max(8, coreR * 0.42), 0, Math.PI * 2);
  ctx.fillStyle = state.live ? "#d1fae5" : "#eff6ff";
  ctx.fill();

  ctx.restore();
}

function readExistingEvents() {
  const entries = [...document.querySelectorAll("#action-log .action-log-entry")];
  return entries.slice(-3).reverse().map((row) => {
    const kind = row.dataset.kind || "action";
    const text = row.querySelector(".action-log-text")?.textContent?.trim() || "—";
    const timeEl = row.querySelector(".action-log-time");
    const time = timeEl?.textContent?.trim() || "—";
    const titleTime = timeEl?.title || "";
    return { kind, text, time, titleTime };
  });
}

function parseRoundsFromHistory(events) {
  const l1Rounds = [];
  const l1All = (events || []).filter((e) => e?.path === "l1");
  let curL1 = null;
  for (const ev of l1All) {
    const ts = Date.parse(ev.ts);
    if (!Number.isFinite(ts)) continue;
    if (ev.type === "message_received") {
      curL1 = { msgTs: ts, doneTs: ts };
      l1Rounds.push(curL1);
    } else if (curL1) {
      curL1.doneTs = ts;
      if (["response", "processing_preempted", "message_dropped", "protocol_violation", "error"].includes(ev.type)) {
        curL1 = null;
      }
    }
  }

  const l2Rounds = [];
  const l2All = (events || []).filter((e) => !e?.path || e.path === "l2" || e.path === "l3");
  let curL2 = null;
  for (const ev of l2All) {
    const ts = Date.parse(ev.ts);
    if (!Number.isFinite(ts)) continue;
    if (ev.type === "tick" || ev.type === "scheduled_task") {
      curL2 = { startTs: ts, endTs: ts, type: ev.type };
      l2Rounds.push(curL2);
    } else if (curL2) {
      curL2.endTs = ts;
    }
  }

  const actionToolsByTs = new Map();
  for (const ev of events || []) {
    if (ev?.type === "tool_call" && ev?.data?.name && ev?.ts) {
      const ms = Date.parse(ev.ts);
      if (Number.isFinite(ms)) actionToolsByTs.set(ms, String(ev.data.name));
    }
  }

  return { l1Rounds, l2Rounds, actionToolsByTs };
}

export function mountP1CockpitStage() {
  if (document.getElementById("p1-cockpit-stage")) return;

  upgradeHeaderIcons();

  const viewport = document.querySelector(".app-viewport") || document.body;
  const host = document.createElement("div");
  host.innerHTML = createStageMarkup();
  const stageEl = host.firstElementChild;
  if (!stageEl) return;

  const consoleEl = document.querySelector(".console");
  if (consoleEl && consoleEl.parentElement === viewport) {
    viewport.insertBefore(stageEl, consoleEl);
  } else {
    viewport.appendChild(stageEl);
  }

  const connChip = document.getElementById("p1-conn-chip");
  const connText = document.getElementById("p1-conn-text");
  const conclusionEl = document.getElementById("p1-conclusion");
  const evidenceEl = document.getElementById("p1-evidence-val");
  const timerEl = document.getElementById("p1-timer-val");
  const eventsTbody = document.getElementById("p1-events-tbody");
  const coreModeEl = document.getElementById("p1-core-mode");
  const coreBeatEl = document.getElementById("p1-core-beat");
  const coreNextEl = document.getElementById("p1-core-next");
  const coreCanvas = document.getElementById("p1-core-canvas");

  document.getElementById("p1-open-biz")?.addEventListener("click", () => {
    document.getElementById("biz-btn")?.click();
  });
  document.getElementById("p1-focus-input")?.addEventListener("click", () => {
    const input = document.getElementById("msg-input");
    if (input) input.focus();
  });

  // A1: Keep Live Cognition (.cognition-stream) anchored at top until the user scrolls manually.
  const siL2 = document.getElementById("si-l2");
  const cogStream = siL2?.parentElement || null;
  if (cogStream) {
    cogStream.dataset.p1SnapTop = "1";
    cogStream.scrollTop = 0;
    const releaseSnapTop = () => {
      delete cogStream.dataset.p1SnapTop;
    };
    cogStream.addEventListener("wheel", releaseSnapTop, { passive: true, once: true });
    cogStream.addEventListener("pointerdown", releaseSnapTop, { passive: true, once: true });
    cogStream.addEventListener("touchstart", releaseSnapTop, { passive: true, once: true });
  }

  const actionLogEl = document.getElementById("action-log");
  if (actionLogEl) {
    const markUserScrolled = () => {
      actionLogEl.dataset.p1UserScrolled = "1";
    };
    actionLogEl.addEventListener("wheel", markUserScrolled, { passive: true });
    actionLogEl.addEventListener("pointerdown", markUserScrolled, { passive: true });
    actionLogEl.addEventListener("touchstart", markUserScrolled, { passive: true });
  }

  // A4: Ensure failure count badge exists in .cognition-state-group with aria-live="polite"
  const cogStateGroup = document.querySelector(".cognition-state-group");
  let failBadgeEl = document.getElementById("p1-cognition-fail-badge");
  if (cogStateGroup && !failBadgeEl) {
    failBadgeEl = document.createElement("span");
    failBadgeEl.id = "p1-cognition-fail-badge";
    failBadgeEl.className = "cognition-fail-badge";
    failBadgeEl.setAttribute("role", "status");
    failBadgeEl.setAttribute("aria-live", "polite");
    failBadgeEl.dataset.i18nIgnore = "true";
    failBadgeEl.hidden = true;
    cogStateGroup.appendChild(failBadgeEl);
  }

  const startedAt = Date.now();
  let isReconciling = false;
  let displayTimeZone = resolveDisplayTimeZone();
  let lastRefreshAt = 0;
  let refreshTimer = null;

  const telemetry = {
    loaded: false,
    available: false,
    enabled: false,
    intervalMinutes: null,
    intervalMs: 0,
    heartbeatCount: null,
    lastTickAt: 0,
    fetchedAt: 0,
    l1Rounds: [],
    l2Rounds: [],
    actionToolsByTs: new Map(),
  };

  function isEnglishUi() {
    return /^en/i.test(document.documentElement.lang || "");
  }

  function enforceCognitionTopSnap() {
    if (!cogStream || cogStream.dataset.p1SnapTop !== "1") return;
    cogStream.scrollTop = 0;
    requestAnimationFrame(() => {
      if (cogStream.dataset.p1SnapTop === "1") cogStream.scrollTop = 0;
      requestAnimationFrame(() => {
        if (cogStream.dataset.p1SnapTop === "1") cogStream.scrollTop = 0;
      });
    });
  }

  function setAttrIfChanged(el, attr, value) {
    if (!el) return;
    const str = String(value ?? "");
    if (el.getAttribute(attr) !== str) el.setAttribute(attr, str);
  }

  function setDatasetIfChanged(el, key, value) {
    if (!el) return;
    const str = String(value ?? "");
    if (el.dataset[key] !== str) el.dataset[key] = str;
  }

  function setTextIfChanged(el, value) {
    if (!el) return;
    const str = String(value ?? "");
    if (el.textContent !== str) el.textContent = str;
  }

  function setHtmlIfChanged(el, html) {
    if (!el) return;
    if (el.innerHTML !== html) el.innerHTML = html;
  }

  function ensureCountAffixes(hbCountEl, prefixText, suffixText) {
    const wrap = hbCountEl?.parentElement;
    if (!wrap) return;
    setDatasetIfChanged(wrap, "i18nIgnore", "true");
    setDatasetIfChanged(hbCountEl, "i18nIgnore", "true");
    for (const node of [...wrap.childNodes]) {
      if (node.nodeType === Node.TEXT_NODE) node.remove();
    }
    let prefixEl = wrap.querySelector(".hb-count-prefix");
    if (!prefixEl) {
      prefixEl = document.createElement("span");
      prefixEl.className = "hb-count-prefix";
      wrap.insertBefore(prefixEl, hbCountEl);
    }
    setTextIfChanged(prefixEl, prefixText);

    let suffixEl = wrap.querySelector(".hb-count-suffix");
    if (!suffixEl) {
      suffixEl = document.createElement("span");
      suffixEl.className = "hb-count-suffix";
      wrap.appendChild(suffixEl);
    }
    setTextIfChanged(suffixEl, suffixText);
  }

  function syncHeartbeatCard(nowMs) {
    const hbStateEl = document.getElementById("heartbeat-state");
    const hbStateLabelEl = document.getElementById("heartbeat-state-label");
    const hbCountEl = document.getElementById("heartbeat-count");
    const hbLastEl = document.getElementById("heartbeat-last");
    const isEn = isEnglishUi();

    setDatasetIfChanged(hbStateLabelEl, "i18nIgnore", "true");
    setDatasetIfChanged(hbLastEl, "i18nIgnore", "true");

    if (!telemetry.loaded) return;

    if (!telemetry.available) {
      setDatasetIfChanged(hbStateEl, "state", "offline");
      setAttrIfChanged(hbStateEl, "title", isEn ? "Heartbeat telemetry unavailable" : "意识心跳遥测未接入");
      setTextIfChanged(hbStateLabelEl, isEn ? "Unlinked · —" : "未接入 · —");
      if (hbCountEl) {
        setTextIfChanged(hbCountEl, "—");
        ensureCountAffixes(hbCountEl, isEn ? "Total " : "累计 ", isEn ? " (unlinked)" : "（未接入）");
      }
      setTextIfChanged(hbLastEl, isEn ? "Last — (unlinked)" : "最近 —（未接入）");
      return;
    }

    const intervalMin = telemetry.intervalMinutes;
    const countVal = telemetry.heartbeatCount;
    const hasLast = Number.isFinite(telemetry.lastTickAt) && telemetry.lastTickAt > 0;
    const shortDate = hasLast ? formatShortMonthDay(telemetry.lastTickAt, displayTimeZone) : "—";
    const relAge = hasLast ? formatRelativeAge(telemetry.lastTickAt, nowMs, isEn) : "—";
    const fullLastTitle = hasLast ? formatFullLocalDateTime(telemetry.lastTickAt, displayTimeZone) : "";

    if (!telemetry.enabled) {
      setDatasetIfChanged(hbStateEl, "state", "paused");
      setAttrIfChanged(
        hbStateEl,
        "title",
        isEn
          ? `Configured interval: ${intervalMin ?? "—"} min (heartbeat paused)`
          : `配置周期：${intervalMin ?? "—"} 分钟（当前已停用，历史统计停留在最近一次 Tick）`,
      );
      setTextIfChanged(
        hbStateLabelEl,
        intervalMin
          ? (isEn ? `Paused · ${intervalMin}m` : `周期 ${intervalMin}分 · 已停用`)
          : (isEn ? "Paused" : "已停用"),
      );
      if (hbCountEl) {
        const countStr = Number.isFinite(countVal) ? String(countVal) : "—";
        setTextIfChanged(hbCountEl, countStr);
        ensureCountAffixes(hbCountEl, isEn ? "History " : "历史累计 ", isEn ? " ticks" : " 次");
      }
      if (hbLastEl) {
        setTextIfChanged(
          hbLastEl,
          hasLast
            ? (isEn ? `Last ${shortDate} (${relAge})` : `最近 ${shortDate}（${relAge}）`)
            : (isEn ? "No tick yet" : "暂无记录"),
        );
        if (fullLastTitle) setAttrIfChanged(hbLastEl, "title", fullLastTitle);
      }
      return;
    }

    setDatasetIfChanged(hbStateEl, "state", "alive");
    setAttrIfChanged(
      hbStateEl,
      "title",
      isEn
        ? `Heartbeat active · Every ${intervalMin ?? "—"} min`
        : `实时周期：每 ${intervalMin ?? "—"} 分钟一次`,
    );
    setTextIfChanged(
      hbStateLabelEl,
      intervalMin
        ? (isEn ? `Every ${intervalMin} min` : `周期 ${intervalMin} 分钟`)
        : (isEn ? "Active" : "运行中"),
    );
    if (hbCountEl) {
      const countStr = Number.isFinite(countVal) ? String(countVal) : "—";
      setTextIfChanged(hbCountEl, countStr);
      ensureCountAffixes(hbCountEl, isEn ? "Total " : "累计 ", isEn ? " ticks" : " 次");
    }
    if (hbLastEl) {
      setTextIfChanged(
        hbLastEl,
        hasLast
          ? (isEn ? `Last ${relAge}` : `最近 ${relAge}`)
          : (isEn ? "— (unlinked)" : "—（未接入）"),
      );
      if (fullLastTitle) setAttrIfChanged(hbLastEl, "title", fullLastTitle);
    }
  }

  function reconcileActionLog(nowMs) {
    if (!actionLogEl) return;
    const entries = [...actionLogEl.querySelectorAll(".action-log-entry")];
    for (const entry of entries) {
      const textEl = entry.querySelector(".action-log-text");
      const dotEl = entry.querySelector(".action-log-dot");
      const timeEl = entry.querySelector(".action-log-time");

      let tsMs = NaN;
      if (timeEl?.dateTime) {
        tsMs = Date.parse(timeEl.dateTime);
        if (Number.isFinite(tsMs)) {
          const unified = formatUnifiedTime(tsMs, displayTimeZone, nowMs);
          if (timeEl.textContent !== unified) timeEl.textContent = unified;
          const fullDt = formatFullLocalDateTime(tsMs, displayTimeZone);
          if (fullDt && timeEl.title !== fullDt) timeEl.title = fullDt;
        }
      }

      if (dotEl) {
        const mappedTool = (Number.isFinite(tsMs) && telemetry.actionToolsByTs.get(tsMs))
          || inferToolFromActionText(textEl?.textContent || "");
        const kind = entry.dataset.kind || "action";
        const svgKey = `${mappedTool}:${kind}`;
        if (dotEl.dataset.p1SvgTool !== svgKey) {
          dotEl.classList.add("action-log-svg-icon");
          dotEl.dataset.domain = kind === "failed" ? "risk" : friendlyToolDomain(mappedTool);
          dotEl.innerHTML = friendlyToolIcon(mappedTool);
          dotEl.dataset.p1SvgTool = svgKey;
        }
      }
    }

    // Prevent Action Log top visible row from being sliced in half when scrolled to bottom.
    // Measure relative to actionLogEl (not offsetParent, which is .action-log-surface above the header).
    if (actionLogEl.dataset.p1UserScrolled !== "1" && entries.length > 0) {
      const avail = actionLogEl.clientHeight - 4;
      if (actionLogEl.scrollHeight > actionLogEl.clientHeight && avail > 20) {
        const containerTop = actionLogEl.getBoundingClientRect().top;
        const curScroll = actionLogEl.scrollTop;
        const entryTops = entries.map((el) => el.getBoundingClientRect().top - containerTop + curScroll);
        const lastRect = entries[entries.length - 1].getBoundingClientRect();
        const contentBottom = lastRect.bottom - containerTop + curScroll;
        let firstFitTop = entryTops[entries.length - 1];
        for (let i = entries.length - 1; i >= 0; i -= 1) {
          if (contentBottom - entryTops[i] <= avail) {
            firstFitTop = entryTops[i];
          } else {
            break;
          }
        }
        const neededBottomPad = Math.max(6, Math.ceil(firstFitTop + actionLogEl.clientHeight - contentBottom + 2));
        actionLogEl.style.paddingBottom = `${neededBottomPad}px`;
        actionLogEl.scrollTop = Math.max(0, Math.floor(firstFitTop));
      }
    }
  }

  function mergeDuplicateL1Lines(siL1) {
    const lines = [...siL1.querySelectorAll(":scope > .stream-line")];
    if (lines.length < 2) return;
    const isUserMsg = (line) => /user\s*message/i.test(line.querySelector(".line-type")?.textContent || "");
    for (let i = 1; i < lines.length; i += 1) {
      const prev = lines[i - 1];
      const curr = lines[i];
      if (!prev.parentElement || !curr.parentElement) continue;
      if (isUserMsg(prev) || isUserMsg(curr)) continue;

      // Two adjacent non-user-message stream-lines belong to the same turn (B2 duplicate THINKING COMPLETE).
      const prevHasEnd = prev.querySelector('[data-cycle-end="true"]');
      for (const child of [...curr.children]) {
        if (child.classList.contains("line-header")) continue;
        if (child.dataset?.cycleEnd === "true" && prevHasEnd) continue;
        prev.appendChild(child);
      }
      curr.remove();
      lines.splice(i, 1);
      i -= 1;
    }
  }

  function reconcileStreamLines(nowMs) {
    const siL1 = document.getElementById("si-l1");
    if (siL1) {
      mergeDuplicateL1Lines(siL1);
      const lines = [...siL1.querySelectorAll(":scope > .stream-line")];
      const rounds = telemetry.l1Rounds;
      if (rounds.length > 0 && lines.length > 0) {
        // Group consecutive DOM lines into logical L1 rounds: [userMsgLine, thinkingLine?]
        const domGroups = [];
        for (const line of lines) {
          const typeText = line.querySelector(".line-type")?.textContent || "";
          const isMsg = /user\s*message/i.test(typeText);
          if (isMsg || domGroups.length === 0) {
            domGroups.push({ msgLine: isMsg ? line : null, doneLine: isMsg ? null : line });
          } else if (!domGroups[domGroups.length - 1].doneLine) {
            domGroups[domGroups.length - 1].doneLine = line;
          }
        }
        const offset = Math.max(0, rounds.length - domGroups.length);
        domGroups.forEach((grp, idx) => {
          const round = rounds[offset + idx];
          if (!round) return;
          if (grp.msgLine) {
            const tEl = grp.msgLine.querySelector(".line-time");
            if (tEl) {
              setTextIfChanged(tEl, formatUnifiedTime(round.msgTs, displayTimeZone, nowMs));
              setAttrIfChanged(tEl, "title", formatFullLocalDateTime(round.msgTs, displayTimeZone));
            }
          }
          if (grp.doneLine) {
            const tEl = grp.doneLine.querySelector(".line-time");
            if (tEl) {
              setTextIfChanged(tEl, formatUnifiedTime(round.doneTs, displayTimeZone, nowMs));
              setAttrIfChanged(tEl, "title", formatFullLocalDateTime(round.doneTs, displayTimeZone));
            }
          }
        });
      }
    }

    if (siL2 && telemetry.l2Rounds.length > 0) {
      const l2Lines = [...siL2.querySelectorAll(":scope > .stream-line")];
      const rounds = telemetry.l2Rounds;
      const offset = Math.max(0, rounds.length - l2Lines.length);
      l2Lines.forEach((line, idx) => {
        const round = rounds[offset + idx];
        if (!round) return;
        const tEl = line.querySelector(".line-time");
        if (tEl) {
          setTextIfChanged(tEl, formatUnifiedTime(round.startTs, displayTimeZone, nowMs));
          setAttrIfChanged(tEl, "title", formatFullLocalDateTime(round.startTs, displayTimeZone));
        }
      });
    }
  }

  function syncCognitionFailureBadge() {
    if (!failBadgeEl) return;
    const failedRows = [...document.querySelectorAll('#si-l2 .line-tool.tool-failed:not([data-cycle-end="true"])')];
    const count = failedRows.length;
    if (count === 0) {
      if (!failBadgeEl.hidden) failBadgeEl.hidden = true;
      setTextIfChanged(failBadgeEl, "");
      return;
    }
    const isEn = isEnglishUi();
    const label = isEn ? `${count} failed` : `${count} 项失败`;
    const names = failedRows
      .map((el) => el.querySelector(".tool-name")?.textContent?.trim())
      .filter(Boolean);
    if (failBadgeEl.hidden) failBadgeEl.hidden = false;
    setAttrIfChanged(failBadgeEl, "title", names.length ? `${label}: ${names.join(" · ")}` : label);
    setHtmlIfChanged(failBadgeEl, `${friendlyStatusIcon("alert")}<span>${escapeHtml(label)}</span>`);
  }

  function getSnapshot() {
    const connRaw = document.getElementById("conn-state")?.textContent?.trim() || "";
    const hbDomCount = Number.parseInt(document.getElementById("heartbeat-count")?.textContent?.trim() || "", 10);
    const nodeCount = Number.parseInt(document.getElementById("node-count")?.textContent?.trim() || "0", 10) || 0;
    const linkCount = Number.parseInt(document.getElementById("link-count")?.textContent?.trim() || "0", 10) || 0;
    const aiActivityEl = document.getElementById("ai-activity");
    const aiLabel = document.getElementById("ai-activity-label")?.textContent?.trim() || "空闲";
    const aiDetail = document.getElementById("ai-activity-detail")?.textContent?.trim() || "";
    const busy = aiActivityEl?.dataset?.state === "busy";
    const sseLive = /live|token|在线|实时/i.test(connRaw);
    const hbCount = telemetry.loaded && telemetry.available
      ? telemetry.heartbeatCount
      : (Number.isFinite(hbDomCount) ? hbDomCount : null);
    return { connRaw, hbCount, nodeCount, linkCount, aiLabel, aiDetail, busy, sseLive };
  }

  function syncAll() {
    if (isReconciling) return;
    isReconciling = true;
    try {
      const nowMs = Date.now();
      syncHeartbeatCard(nowMs);
      reconcileStreamLines(nowMs);
      reconcileActionLog(nowMs);
      syncCognitionFailureBadge();
      enforceCognitionTopSnap();

      const snap = getSnapshot();
      const hbLive = telemetry.available && telemetry.enabled;

      if (connChip && connText) {
        connChip.dataset.state = snap.sseLive ? "live" : "standby";
        connText.textContent = snap.sseLive
          ? (hbLive ? "在线 · 实时值守" : "在线 · 心跳已停用")
          : "待机 · 等待实时流";
      }

      if (conclusionEl) {
        conclusionEl.textContent = snap.busy
          ? `正在执行「${snap.aiLabel}」${snap.aiDetail ? `（${snap.aiDetail}）` : ""}；完成后需医学顾问审核或医师拍板。`
          : snap.sseLive
            ? "系统实时流已连接，当前无阻塞签发项；可进入方舟业务台审阅待签方案或发起新指令。"
            : "当前无阻塞签发项，12 个数字员工岗位处于值守待命；可进入方舟业务台审阅待签方案，或在下方直接下达指令。";
      }

      const countText = Number.isFinite(snap.hbCount) ? `${snap.hbCount} 次` : "—（未接入）";
      if (evidenceEl) {
        evidenceEl.textContent = `记忆 ${snap.nodeCount} 节点 · 连线 ${snap.linkCount} · 累计心跳 ${countText}`;
      }

      const waitSec = Math.floor((nowMs - startedAt) / 1000);
      let progress = null;
      if (!telemetry.loaded || !telemetry.available) {
        if (timerEl) timerEl.textContent = `等待 ${formatSec(waitSec)} · 心跳周期 —（未接入）`;
        if (coreBeatEl) coreBeatEl.textContent = "累计 —";
        if (coreNextEl) coreNextEl.textContent = "周期 —（未接入）";
      } else if (!telemetry.enabled) {
        const minStr = telemetry.intervalMinutes ? `${telemetry.intervalMinutes} 分钟` : "—";
        const shortLast = telemetry.lastTickAt ? formatShortMonthDay(telemetry.lastTickAt, displayTimeZone) : "—";
        if (timerEl) timerEl.textContent = `等待 ${formatSec(waitSec)} · 周期 ${minStr}（已停用 · 最近 ${shortLast}）`;
        if (coreBeatEl) coreBeatEl.textContent = `累计 ${snap.hbCount ?? "—"} 次`;
        if (coreNextEl) coreNextEl.textContent = telemetry.intervalMinutes ? `周期 ${telemetry.intervalMinutes}分 · 已停用` : "已停用";
      } else {
        const intervalMs = telemetry.intervalMs || 20 * 60_000;
        const hasLast = telemetry.lastTickAt > 0;
        const remainSec = hasLast ? Math.max(0, Math.round((telemetry.lastTickAt + intervalMs - nowMs) / 1000)) : null;
        if (hasLast) {
          progress = Math.max(0.04, Math.min(1, (nowMs - telemetry.lastTickAt) / intervalMs));
        }
        if (timerEl) {
          timerEl.textContent = remainSec !== null
            ? `等待 ${formatSec(waitSec)} · 下次心跳 ${formatSec(remainSec)}`
            : `等待 ${formatSec(waitSec)} · 周期 ${telemetry.intervalMinutes ?? "—"} 分钟`;
        }
        if (coreBeatEl) coreBeatEl.textContent = `累计 ${snap.hbCount ?? "—"} 次`;
        if (coreNextEl) {
          coreNextEl.textContent = remainSec !== null
            ? `下次 ${formatSec(remainSec)}`
            : `周期 ${telemetry.intervalMinutes ?? "—"} 分钟`;
        }
      }

      if (coreModeEl) {
        coreModeEl.textContent = snap.busy
          ? `态：${snap.aiLabel}`
          : snap.sseLive
            ? "态：实时值守"
            : "态：待命值守";
      }

      const roleEls = stageEl.querySelectorAll(".p1-role-item");
      let activeRoleIndex = -1;
      if (snap.busy) activeRoleIndex = 0;
      roleEls.forEach((el, idx) => {
        const stateEl = el.querySelector("[data-role-state]");
        const active = idx === activeRoleIndex;
        el.dataset.state = active ? "active" : "standby";
        if (stateEl) stateEl.textContent = active ? (snap.aiDetail || snap.aiLabel || "执行中") : "待命";
      });

      if (eventsTbody) {
        const events = readExistingEvents();
        const nextRowsHtml = events.length === 0
          ? `
            <tr>
              <td class="p1-ev-time">--:--:--</td>
              <td class="p1-ev-empty">当前无运行事件 — 等待实时事件流接入或在下方输入指令，最近 3 条执行记录将按时间倒序呈现。</td>
              <td><span class="p1-ev-badge">空表就绪</span></td>
            </tr>
          `
          : events.map((ev) => {
              const badge = ev.kind === "failed" ? "失败" : ev.kind === "complete" ? "已完成" : "已执行";
              return `
                <tr>
                  <td class="p1-ev-time" title="${escapeHtml(ev.titleTime)}">${escapeHtml(ev.time)}</td>
                  <td class="p1-ev-text" title="${escapeHtml(ev.text)}">${escapeHtml(ev.text)}</td>
                  <td><span class="p1-ev-badge" data-kind="${escapeHtml(ev.kind)}">${badge}</span></td>
                </tr>
              `;
            }).join("");
        setHtmlIfChanged(eventsTbody, nextRowsHtml);
      }

      const chatHistory = document.getElementById("chat-history");
      document.body.classList.toggle("p1-chat-open", Boolean(chatHistory?.classList.contains("open")));

      drawLivingCore(coreCanvas, {
        live: snap.sseLive,
        busy: snap.busy,
        progress,
        activeRoleIndex,
      });
    } finally {
      mo?.takeRecords?.();
      isReconciling = false;
    }
  }

  async function refreshTelemetry() {
    lastRefreshAt = Date.now();
    try {
      const [settingsRes, historyRes] = await Promise.all([
        fetch("/settings/heartbeat", { cache: "no-store" }),
        fetch("/events/history?path=all&limit=240", { cache: "no-store" }),
      ]);
      const [settingsJson, historyJson] = await Promise.all([
        settingsRes.ok ? settingsRes.json() : null,
        historyRes.ok ? historyRes.json() : null,
      ]);
      if (!settingsJson?.ok || !historyJson?.ok || !Array.isArray(historyJson.events)) {
        throw new Error("heartbeat telemetry unavailable");
      }
      const hb = settingsJson.heartbeat || {};
      displayTimeZone = resolveDisplayTimeZone(hb.updatedAt || "");
      const parsed = parseRoundsFromHistory(historyJson.events);
      const ticks = historyJson.events.filter((e) => e?.type === "tick" && e?.ts);
      const latestTickMs = ticks.length ? Date.parse(ticks[ticks.length - 1].ts) : 0;

      telemetry.loaded = true;
      telemetry.available = true;
      telemetry.enabled = Boolean(hb.enabled);
      telemetry.intervalMinutes = Number.isFinite(Number(hb.defaultIntervalMinutes))
        ? Number(hb.defaultIntervalMinutes)
        : null;
      telemetry.intervalMs = Number.isFinite(Number(hb.defaultIntervalMs))
        ? Number(hb.defaultIntervalMs)
        : (telemetry.intervalMinutes ? telemetry.intervalMinutes * 60_000 : 0);
      telemetry.heartbeatCount = Math.max(0, Number(historyJson.heartbeatCount) || 0);
      telemetry.lastTickAt = Number.isFinite(latestTickMs) ? latestTickMs : 0;
      telemetry.fetchedAt = Date.now();
      telemetry.l1Rounds = parsed.l1Rounds;
      telemetry.l2Rounds = parsed.l2Rounds;
      telemetry.actionToolsByTs = parsed.actionToolsByTs;
    } catch {
      telemetry.loaded = true;
      telemetry.available = false;
    }
    syncAll();
  }

  function scheduleTelemetryRefresh() {
    if (refreshTimer) return;
    const wait = Math.max(250, 2000 - (Date.now() - lastRefreshAt));
    refreshTimer = setTimeout(() => {
      refreshTimer = null;
      refreshTelemetry();
    }, wait);
  }

  let syncFrame = 0;
  function scheduleSync() {
    if (syncFrame) return;
    syncFrame = requestAnimationFrame(() => {
      syncFrame = 0;
      syncAll();
    });
  }

  const mo = new MutationObserver((mutations) => {
    if (isReconciling) return;
    const hasHbCountChange = mutations.some((m) => m.target?.id === "heartbeat-count");
    if (hasHbCountChange && telemetry.loaded) {
      const domVal = Number.parseInt(document.getElementById("heartbeat-count")?.textContent?.trim() || "", 10);
      if (Number.isFinite(domVal) && domVal !== telemetry.heartbeatCount) {
        scheduleTelemetryRefresh();
      }
    }
    scheduleSync();
  });

  for (const id of [
    "conn-state",
    "node-count",
    "link-count",
    "heartbeat-state",
    "heartbeat-state-label",
    "heartbeat-count",
    "heartbeat-last",
    "ai-activity",
    "ai-activity-label",
    "ai-activity-detail",
    "action-log",
    "si-l1",
    "si-l2",
    "chat-history",
  ]) {
    const el = document.getElementById(id);
    if (el) {
      mo.observe(el, { childList: true, subtree: true, characterData: true, attributes: true });
    }
  }

  if (coreCanvas && typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(() => syncAll());
    ro.observe(coreCanvas);
  }

  syncAll();
  refreshTelemetry();

  const reducedMotionQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  setInterval(() => {
    if (document.hidden || reducedMotionQuery?.matches) return;
    syncAll();
  }, 1000);
}
