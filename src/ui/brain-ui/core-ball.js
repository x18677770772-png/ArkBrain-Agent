const BALL_URL = "./src/ui/brain-ui/refs/muse-ball-live.html";
const BALL_VER = "20261210a"; // 改球体/文案时递增，避免 iframe 缓存
const STYLE_ID = "core-ball-style";
const WRAP_ID = "core-ball-wrap";
const FRAME_ID = "core-ball-frame";
const SUPERSEDED_CLASS = "core-ball-superseded";

function isBallEnabled() {
  try {
    return new URLSearchParams(window.location.search).get("ball") !== "off";
  } catch {
    return true;
  }
}

function isP2Disabled() {
  try {
    return new URLSearchParams(window.location.search).get("p2") === "off"
      || window.localStorage?.getItem("arkbrain-p2") === "off";
  } catch {
    return false;
  }
}

function injectStyles() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = `
#${WRAP_ID} {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 5;
  pointer-events: auto;
  border-radius: 50%;
  overflow: visible;
  background: transparent;
}
#${FRAME_ID} {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: transparent;
  color-scheme: dark;
  overflow: hidden;
}
.${SUPERSEDED_CLASS} {
  opacity: 0 !important;
  pointer-events: none !important;
}
`;
  document.head.appendChild(style);
}

function removeStyles() {
  document.getElementById(STYLE_ID)?.remove();
}

function waitForElement(finder, timeoutMs) {
  const immediate = finder();
  if (immediate) return Promise.resolve(immediate);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (el) => {
      if (settled) return;
      settled = true;
      observer?.disconnect();
      clearTimeout(timer);
      resolve(el || null);
    };
    const observer = new MutationObserver(() => {
      const el = finder();
      if (el) finish(el);
    });
    observer.observe(document.body || document.documentElement, {
      childList: true,
      subtree: true,
    });
    const timer = setTimeout(() => finish(finder()), timeoutMs);
  });
}

function supersedeOldCore(stageEl) {
  const targets = stageEl.querySelectorAll(
    "#p2-orb-canvas, #p2-apex-orb-host, .p2-orb-glow, #p1-core-canvas, .p1-core-aura"
  );
  targets.forEach((el) => el.classList.add(SUPERSEDED_CLASS));
}

function waitForBallReady(iframe, timeoutMs = 10000) {
  return new Promise((resolve) => {
    let settled = false;
    let pollTimer = null;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      window.removeEventListener("message", onMsg);
      clearInterval(pollTimer);
      clearTimeout(timeout);
      resolve(ok);
    };
    const checkReady = () => {
      try {
        const api = iframe.contentWindow?.__ball;
        if (api?.getState?.().ready) {
          finish(true);
          return true;
        }
      } catch {
        /* ignore until same-origin ready */
      }
      return false;
    };
    const onMsg = (ev) => {
      if (ev.origin !== window.location.origin) return;
      if (ev.source === iframe.contentWindow && ev.data?.type === "core-ball:ready") {
        finish(true);
      }
    };
    window.addEventListener("message", onMsg);
    iframe.addEventListener("load", () => {
      if (!checkReady()) {
        pollTimer = setInterval(checkReady, 80);
      }
    }, { once: true });
    pollTimer = setInterval(checkReady, 100);
    const timeout = setTimeout(() => finish(checkReady()), timeoutMs);
  });
}

async function mountCoreBall() {
  if (!isBallEnabled()) return null;

  const stageEl = await waitForElement(
    () => document.getElementById("p1-cockpit-stage"),
    12000
  );
  if (!stageEl || !isBallEnabled()) return null;

  let hostEl = null;
  if (!isP2Disabled()) {
    hostEl = await waitForElement(
      () => stageEl.querySelector(".p2-living-stage"),
      3000
    );
  }
  if (!hostEl) {
    hostEl = stageEl.querySelector(".p2-living-stage") || stageEl.querySelector(".p1-core-visual");
  }
  if (!hostEl || !isBallEnabled()) return null;
  if (document.getElementById(WRAP_ID)) return window.__ball || null;

  injectStyles();

  const wrap = document.createElement("div");
  wrap.id = WRAP_ID;

  const iframe = document.createElement("iframe");
  iframe.id = FRAME_ID;
  iframe.src = `${BALL_URL}?v=${BALL_VER}`;
  iframe.setAttribute("allowtransparency", "true");
  iframe.setAttribute("scrolling", "no");
  iframe.title = "方舟大脑 12 衰老标志粒子球";
  wrap.appendChild(iframe);
  hostEl.appendChild(wrap);

  function updateBallSize() {
    const stageRect = stageEl.getBoundingClientRect();
    const visRect = hostEl.getBoundingClientRect();
    if (!stageRect.width || !stageRect.height || !visRect.width || !visRect.height) return;
    const zoom = hostEl.offsetHeight > 0 ? visRect.height / hostEl.offsetHeight : 1;
    const formula = Math.min(380, Math.round(0.36 * Math.min(stageRect.width, stageRect.height)));
    const clamped = Math.max(320, Math.min(380, formula));
    const maxFit = Math.floor(Math.min(visRect.width, visRect.height) - 16);
    const renderedPx = Math.max(240, Math.min(clamped, maxFit, 380));
    const cssPx = Math.round(renderedPx / zoom);
    wrap.style.width = `${cssPx}px`;
    wrap.style.height = `${cssPx}px`;
  }

  updateBallSize();
  const resizeObserver = typeof ResizeObserver === "function"
    ? new ResizeObserver(updateBallSize)
    : null;
  resizeObserver?.observe(stageEl);
  resizeObserver?.observe(hostEl);
  window.addEventListener("resize", updateBallSize, { passive: true });

  const getBallApi = () => {
    try {
      return iframe.contentWindow?.__ball || null;
    } catch {
      return null;
    }
  };

  window.__ball = {
    setFocus: (i) => getBallApi()?.setFocus(i) ?? false,
    setPaused: (b) => getBallApi()?.setPaused(b) ?? false,
    getState: () => getBallApi()?.getState() ?? { ready: false },
    getHallmarks: () => getBallApi()?.getHallmarks() ?? [],
    getTooltipData: () => getBallApi()?.getTooltipData() ?? null,
    refreshStats: () => getBallApi()?.refreshStats() ?? Promise.resolve(false),
  };

  document.addEventListener("visibilitychange", () => {
    getBallApi()?.setPaused(document.hidden);
  });

  const ready = await waitForBallReady(iframe, 10000);
  if (ready && isBallEnabled()) {
    supersedeOldCore(stageEl);
    if (document.hidden) {
      getBallApi()?.setPaused(true);
    }
  } else if (!isBallEnabled()) {
    wrap.remove();
    removeStyles();
  }

  return window.__ball;
}

if (isBallEnabled()) {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { mountCoreBall(); }, { once: true });
  } else {
    mountCoreBall();
  }
}
